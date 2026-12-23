"""Pure-Python RFC 6455 WebSocket GRBL transport (zero third-party dependencies).

Supports:
- FluidNC / Grbl_ESP32 / ESP3D-WebUI (ws://<ip>:81/)
- MKS DLC32 / TwoTrees / Longer Ray5 / Atomstack / Ortur ESP32 WebSockets
- arkypita/ESP8266-SerialWebSocket (ws://<ip>:81/)
- Custom WebSocket paths (e.g., ws://<ip>:8080/ws for Creality Falcon / custom bridges)

Features:
- TCP_NODELAY for low-latency raster engraving
- Proper RFC 6455 client masking, fragmented frame reassembly, and Ping/Pong keepalive
- Automatic background reconnect without dropping the virtual COM port
"""

from __future__ import annotations

import base64
import hashlib
import os
import queue
import socket
import struct
import threading
import time
from typing import Callable, Optional, Tuple

from .tcp_client import BridgeStats, _enable_tcp_keepalive

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OPCODE_CONT = 0x0
OPCODE_TEXT = 0x1
OPCODE_BINARY = 0x2
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
OPCODE_PONG = 0xA


def _recv_exact(
    sock: socket.socket, n: int, stop_event: threading.Event, prebuf: Optional[bytearray] = None
) -> Optional[bytes]:
    buf = bytearray()
    if prebuf:
        take = min(n, len(prebuf))
        buf.extend(prebuf[:take])
        del prebuf[:take]
    while len(buf) < n and not stop_event.is_set():
        try:
            chunk = sock.recv(n - len(buf))
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf) if len(buf) == n else None


def _build_client_frame(opcode: int, payload: bytes) -> bytes:
    """Build an RFC 6455 masked client-to-server WebSocket frame."""
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))  # FIN=1
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)  # MASK=1
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))

    mask = os.urandom(4)
    header.extend(mask)
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return bytes(header) + masked


def _read_server_frame(
    sock: socket.socket, stop_event: threading.Event, prebuf: Optional[bytearray] = None
) -> Optional[Tuple[bool, int, bytes]]:
    """Read one RFC 6455 WebSocket frame from the server."""
    hdr = _recv_exact(sock, 2, stop_event, prebuf)
    if not hdr:
        return None
    b0, b1 = hdr[0], hdr[1]
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F

    if length == 126:
        ext = _recv_exact(sock, 2, stop_event, prebuf)
        if not ext:
            return None
        (length,) = struct.unpack("!H", ext)
    elif length == 127:
        ext = _recv_exact(sock, 8, stop_event, prebuf)
        if not ext:
            return None
        (length,) = struct.unpack("!Q", ext)

    mask_key = b""
    if masked:
        mask_key = _recv_exact(sock, 4, stop_event, prebuf) or b""
        if len(mask_key) != 4:
            return None

    payload = b""
    if length > 0:
        raw = _recv_exact(sock, length, stop_event, prebuf)
        if raw is None:
            return None
        if masked:
            payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(raw))
        else:
            payload = raw

    return fin, opcode, payload


def _ws_handshake(
    sock: socket.socket,
    host: str,
    port: int,
    path: str,
    timeout_s: float = 4.0,
    leftover_out: Optional[bytearray] = None,
) -> Tuple[bool, str]:
    """Perform HTTP/1.1 Upgrade to WebSocket handshake."""
    clean_path = path if path.startswith("/") else f"/{path}"
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(
        hashlib.sha1((key + WS_MAGIC_GUID).encode("ascii")).digest()
    ).decode("ascii")

    req = (
        f"GET {clean_path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"User-Agent: LightBridge/2.0\r\n\r\n"
    ).encode("ascii")

    sock.settimeout(timeout_s)
    sock.sendall(req)

    resp = bytearray()
    while b"\r\n\r\n" not in resp and len(resp) < 8192:
        chunk = sock.recv(1024)
        if not chunk:
            return False, "Connection closed during WebSocket handshake."
        resp.extend(chunk)

    raw_hdr, _, trailing = bytes(resp).partition(b"\r\n\r\n")
    if leftover_out is not None and trailing:
        leftover_out.extend(trailing)
    header_block = raw_hdr.decode("latin-1", errors="replace")
    lines = header_block.splitlines()
    if not lines or " 101 " not in lines[0]:
        first = lines[0] if lines else "Empty response"
        return False, f"WebSocket upgrade rejected ({first})"

    headers = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    if headers.get("sec-websocket-accept") != expected_accept:
        return False, "Invalid Sec-WebSocket-Accept from laser."
    return True, "OK"


class WebSocketGrblClient:
    """Persistent WebSocket GRBL bridge client (compatible with FluidNC, ESP3D, MKS DLC32)."""

    def __init__(
        self,
        host: str,
        port: int = 81,
        path: str = "/",
        auto_reconnect: bool = True,
        connect_timeout_s: float = 4.0,
        on_rx_data: Optional[Callable[[bytes], None]] = None,
        on_status: Optional[Callable[[str, bool], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.path = path if path.startswith("/") else f"/{path}"
        self.auto_reconnect = auto_reconnect
        self.connect_timeout_s = connect_timeout_s

        self._on_rx_data = on_rx_data
        self._on_status = on_status
        self._on_log = on_log

        self._stop_event = threading.Event()
        self._sock_lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._tx_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=4096)

        self._rx_thread: Optional[threading.Thread] = None
        self._tx_thread: Optional[threading.Thread] = None

        self._stats_lock = threading.Lock()
        self._stats = BridgeStats(tcp_endpoint=f"ws://{self.host}:{self.port}{self.path}")
        self._rate_window_start = time.monotonic()
        self._rate_tx_acc = 0
        self._rate_rx_acc = 0

    def start(self) -> None:
        self._stop_event.clear()
        self._rx_thread = threading.Thread(
            target=self._connection_loop, name="LaserWsRx", daemon=True
        )
        self._tx_thread = threading.Thread(
            target=self._tx_loop, name="LaserWsTx", daemon=True
        )
        self._rx_thread.start()
        self._tx_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._send_raw_frame(OPCODE_CLOSE, b"")
        self._close_socket()
        try:
            self._tx_queue.put_nowait(b"")
        except queue.Full:
            pass
        if self._rx_thread and self._rx_thread.is_alive():
            self._rx_thread.join(timeout=2.0)
        if self._tx_thread and self._tx_thread.is_alive():
            self._tx_thread.join(timeout=2.0)
        with self._stats_lock:
            self._stats.tcp_connected = False

    def send(self, data: bytes) -> None:
        if not data or self._stop_event.is_set():
            return
        try:
            self._tx_queue.put(data, timeout=1.0)
        except queue.Full:
            self._log("WARN", "WebSocket TX queue full — laser not keeping up.")

    def flush_tx(self) -> int:
        dropped = 0
        while True:
            try:
                self._tx_queue.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        return dropped

    def send_realtime(self, data: bytes) -> None:
        if not data or self._stop_event.is_set():
            return
        if 0x18 in data or 0x85 in data:
            self.flush_tx()
        if self._send_raw_frame(OPCODE_TEXT, data):
            with self._stats_lock:
                self._stats.tx_bytes += len(data)
                self._rate_tx_acc += len(data)
        else:
            self.send(data)

    def is_connected(self) -> bool:
        with self._stats_lock:
            return self._stats.tcp_connected

    def get_stats(self) -> BridgeStats:
        now = time.monotonic()
        with self._stats_lock:
            dt = now - self._rate_window_start
            if dt >= 0.5:
                self._stats.tx_bps = self._rate_tx_acc / dt
                self._stats.rx_bps = self._rate_rx_acc / dt
                self._rate_tx_acc = 0
                self._rate_rx_acc = 0
                self._rate_window_start = now
            return BridgeStats(**self._stats.__dict__)

    def _log(self, level: str, message: str) -> None:
        if self._on_log:
            try:
                self._on_log(level, message)
            except Exception:
                pass

    def _notify_status(self, text: str, connected: bool) -> None:
        with self._stats_lock:
            self._stats.tcp_connected = connected
            if not connected:
                self._stats.last_error = text
        if self._on_status:
            try:
                self._on_status(text, connected)
            except Exception:
                pass

    def _close_socket(self) -> None:
        with self._sock_lock:
            sock = self._sock
            self._sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _send_raw_frame(self, opcode: int, payload: bytes) -> bool:
        frame = _build_client_frame(opcode, payload)
        with self._sock_lock:
            sock = self._sock
            if sock is None:
                return False
            try:
                sock.sendall(frame)
                return True
            except OSError:
                return False

    def _connection_loop(self) -> None:
        backoff_s = 0.5
        ever_connected = False

        while not self._stop_event.is_set():
            url = f"ws://{self.host}:{self.port}{self.path}"
            self._notify_status(f"Connecting to {url}...", False)
            self._log("INFO", f"Connecting WebSocket to {url}...")

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(self.connect_timeout_s)
            t0 = time.perf_counter()
            prebuf = bytearray()
            try:
                sock.connect((self.host, self.port))
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                _enable_tcp_keepalive(sock)
                ok, reason = _ws_handshake(
                    sock, self.host, self.port, self.path, self.connect_timeout_s, prebuf
                )
                if not ok:
                    raise OSError(reason)
                latency_ms = (time.perf_counter() - t0) * 1000.0
                sock.settimeout(0.5)
            except OSError as exc:
                sock.close()
                msg = f"WebSocket connect failed ({url}): {exc}"
                self._notify_status(msg, False)
                self._log("WARN", msg)
                if not self.auto_reconnect:
                    return
                if self._stop_event.wait(backoff_s):
                    return
                backoff_s = min(5.0, backoff_s * 1.5)
                continue

            with self._sock_lock:
                self._sock = sock
            with self._stats_lock:
                self._stats.latency_ms = latency_ms
                self._stats.last_error = ""
                if ever_connected:
                    self._stats.reconnect_count += 1
            ever_connected = True
            backoff_s = 0.5

            self._notify_status(f"WS Connected ({latency_ms:.0f} ms)", True)
            self._log("INFO", f"Connected to {url} (RTT {latency_ms:.1f} ms)")

            frag_buf = bytearray()
            while not self._stop_event.is_set():
                frame = _read_server_frame(sock, self._stop_event, prebuf)
                if frame is None:
                    break
                fin, opcode, payload = frame

                if opcode == OPCODE_PING:
                    self._send_raw_frame(OPCODE_PONG, payload)
                    continue
                if opcode == OPCODE_PONG:
                    continue
                if opcode == OPCODE_CLOSE:
                    self._log("WARN", "Laser closed WebSocket session.")
                    break

                if opcode in (OPCODE_TEXT, OPCODE_BINARY, OPCODE_CONT):
                    frag_buf.extend(payload)
                    if fin:
                        data = bytes(frag_buf)
                        frag_buf.clear()
                        # Ignore ESP3D metadata text frames like "CURRENT_ID:1" or "ACTIVE_ID:1"
                        if data.startswith((b"CURRENT_ID:", b"ACTIVE_ID:", b"PING:")):
                            continue
                        if data:
                            with self._stats_lock:
                                self._stats.rx_bytes += len(data)
                                self._rate_rx_acc += len(data)
                            if self._on_rx_data:
                                try:
                                    self._on_rx_data(data)
                                except Exception:
                                    pass

            self._close_socket()
            if self._stop_event.is_set():
                break
            self._notify_status("WS Disconnected — reconnecting...", False)
            if not self.auto_reconnect:
                break
            if self._stop_event.wait(backoff_s):
                break

    def _tx_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                data = self._tx_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if not data or self._stop_event.is_set():
                continue

            # FluidNC/ESP3D accepts Text frames for UTF-8/ASCII GRBL and Binary for raw bytes
            try:
                data.decode("utf-8")
                op = OPCODE_TEXT
            except UnicodeDecodeError:
                op = OPCODE_BINARY

            if self._send_raw_frame(op, data):
                with self._stats_lock:
                    self._stats.tx_bytes += len(data)
                    self._rate_tx_acc += len(data)
            else:
                self._close_socket()


def test_websocket_connection(
    host: str, port: int = 81, path: str = "/", timeout_s: float = 2.5
) -> Tuple[bool, str]:
    """Quick WebSocket GRBL diagnostic probe."""
    clean_path = path if path.startswith("/") else f"/{path}"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    t0 = time.perf_counter()
    prebuf = bytearray()
    try:
        sock.connect((host.strip(), int(port)))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ok, reason = _ws_handshake(sock, host.strip(), int(port), clean_path, timeout_s, prebuf)
        if not ok:
            sock.close()
            return False, f"WebSocket handshake failed at ws://{host}:{port}{clean_path} — {reason}"
        rtt = (time.perf_counter() - t0) * 1000.0
    except OSError as exc:
        sock.close()
        return False, f"Connection failed to ws://{host}:{port}{clean_path} — {exc}"

    stop_ev = threading.Event()
    collected = bytearray()
    try:
        sock.sendall(_build_client_frame(OPCODE_TEXT, b"?\n$I\n"))
        sock.settimeout(0.35)
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            try:
                frame = _read_server_frame(sock, stop_ev, prebuf)
            except socket.timeout:
                if collected:
                    break
                continue
            if frame is None:
                break
            _fin, op, payload = frame
            if op in (OPCODE_TEXT, OPCODE_BINARY):
                if payload.startswith((b"CURRENT_ID:", b"ACTIVE_ID:", b"PING:")):
                    continue
                collected.extend(payload)
                if b"ok" in collected:
                    break
                if b">" in collected:
                    deadline = min(deadline, time.monotonic() + 0.15)
            elif op == OPCODE_CLOSE:
                break
    except OSError:
        pass
    finally:
        try:
            sock.sendall(_build_client_frame(OPCODE_CLOSE, b""))
        except OSError:
            pass
        sock.close()

    text = collected.decode("ascii", errors="replace").strip()
    if text:
        preview = " | ".join(ln.strip() for ln in text.splitlines() if ln.strip())[:180]
        return True, f"WebSocket OK ({rtt:.0f} ms) — Laser replied: {preview}"
    return (
        True,
        f"WebSocket OK ({rtt:.0f} ms) at ws://{host}:{port}{clean_path} (connected, awaiting GRBL reply).",
    )
