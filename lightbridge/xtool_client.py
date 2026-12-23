"""xTool Wi-Fi HTTP-to-GRBL translator transport (xTool D1 / D1 Pro / S1 V1 firmware).

Translates standard GRBL serial commands into verified xTool local HTTP API
endpoints on port 8080 (documented by community reverse-engineering such as
1RandomDev/xTool-Connect):
  - GET /ping                       -> connectivity check
  - GET /getmachinetype             -> hardware model identification
  - GET /cmd?cmd=<gcode>            -> execute single G-code command
  - GET /cnc/data?action=pause|resume|stop -> feed hold / resume / soft reset
  - GET /progress                   -> status query for GRBL '?'
"""

from __future__ import annotations

import http.client
import json
import queue
import threading
import time
import urllib.parse
from typing import Callable, Optional, Tuple

from .tcp_client import BridgeStats


def _http_get_json(
    host: str, port: int, path: str, timeout_s: float = 2.5
) -> Tuple[bool, int, str]:
    conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
    try:
        conn.request("GET", path, headers={"User-Agent": "LightBridge/2.0"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return 200 <= resp.status < 300, resp.status, body
    except OSError as exc:
        return False, 0, str(exc)
    finally:
        try:
            conn.close()
        except Exception:
            pass


class XToolHttpClient:
    """Translates GRBL serial commands from host software into xTool Wi-Fi HTTP API calls."""

    def __init__(
        self,
        host: str,
        port: int = 8080,
        auto_reconnect: bool = True,
        connect_timeout_s: float = 4.0,
        on_rx_data: Optional[Callable[[bytes], None]] = None,
        on_status: Optional[Callable[[str, bool], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.auto_reconnect = auto_reconnect
        self.connect_timeout_s = connect_timeout_s

        self._on_rx_data = on_rx_data
        self._on_status = on_status
        self._on_log = on_log

        self._stop_event = threading.Event()
        self._tx_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=4096)
        self._worker: Optional[threading.Thread] = None
        self._line_buf = bytearray()
        self._machine_info = "xTool"

        self._stats_lock = threading.Lock()
        self._stats = BridgeStats(tcp_endpoint=f"http://{self.host}:{self.port}")
        self._rate_window_start = time.monotonic()
        self._rate_tx_acc = 0
        self._rate_rx_acc = 0

    def start(self) -> None:
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._run_loop, name="XToolHttpBridge", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._tx_queue.put_nowait(b"")
        except queue.Full:
            pass
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        with self._stats_lock:
            self._stats.tcp_connected = False

    def send(self, data: bytes) -> None:
        if not data or self._stop_event.is_set():
            return
        with self._stats_lock:
            self._stats.tx_bytes += len(data)
            self._rate_tx_acc += len(data)
        try:
            self._tx_queue.put(data, timeout=1.0)
        except queue.Full:
            self._log("WARN", "xTool command queue full.")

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

    def _emit_rx(self, payload: bytes) -> None:
        if not payload:
            return
        with self._stats_lock:
            self._stats.rx_bytes += len(payload)
            self._rate_rx_acc += len(payload)
        if self._on_rx_data:
            try:
                self._on_rx_data(payload)
            except Exception:
                pass

    def _log(self, level: str, msg: str) -> None:
        if self._on_log:
            try:
                self._on_log(level, msg)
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

    def _run_loop(self) -> None:
        # 1. Verify connectivity via /ping or /getmachinetype
        while not self._stop_event.is_set():
            self._notify_status(f"Probing xTool at {self.host}:{self.port}...", False)
            t0 = time.perf_counter()
            ok, _code, body = _http_get_json(self.host, self.port, "/ping", self.connect_timeout_s)
            if not ok:
                ok, _code, body = _http_get_json(
                    self.host, self.port, "/getmachinetype", self.connect_timeout_s
                )
            if ok:
                rtt = (time.perf_counter() - t0) * 1000.0
                ok_m, _, m_body = _http_get_json(self.host, self.port, "/getmachinetype", 1.5)
                if ok_m and m_body.strip():
                    self._machine_info = m_body.strip()[:60]
                with self._stats_lock:
                    self._stats.latency_ms = rtt
                self._notify_status(f"xTool Connected ({rtt:.0f} ms)", True)
                self._log("INFO", f"xTool HTTP API ready at http://{self.host}:{self.port} ({self._machine_info})")
                break
            self._notify_status(f"Waiting for xTool at {self.host}:{self.port}...", False)
            if not self.auto_reconnect:
                return
            if self._stop_event.wait(1.5):
                return

        # 2. Process incoming GRBL serial bytes
        while not self._stop_event.is_set():
            try:
                chunk = self._tx_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if not chunk or self._stop_event.is_set():
                continue

            for b in chunk:
                if b == 0x18:  # Ctrl-X soft reset
                    _http_get_json(self.host, self.port, "/cnc/data?action=stop", 2.0)
                    self._line_buf.clear()
                    self._emit_rx(b"\r\nGrbl 1.1h ['$' for help]\r\n")
                elif b == ord("?"):
                    self._handle_status_query()
                elif b == ord("!"):
                    _http_get_json(self.host, self.port, "/cnc/data?action=pause", 2.0)
                elif b == ord("~"):
                    _http_get_json(self.host, self.port, "/cnc/data?action=resume", 2.0)
                elif b in (ord("\r"), ord("\n")):
                    if self._line_buf:
                        line = self._line_buf.decode("ascii", errors="ignore").strip()
                        self._line_buf.clear()
                        if line:
                            self._handle_gcode_line(line)
                else:
                    self._line_buf.append(b)

    def _handle_status_query(self) -> None:
        ok, _code, body = _http_get_json(self.host, self.port, "/progress", 1.5)
        state = "Idle"
        if ok:
            upper = body.upper()
            if "WORK" in upper or "RUN" in upper:
                state = "Run"
            elif "PAUSE" in upper:
                state = "Hold:0"
        self._emit_rx(f"<{state}|MPos:0.000,0.000,0.000|FS:0,0>\r\n".encode("ascii"))

    def _handle_gcode_line(self, line: str) -> None:
        if line == "$I":
            self._emit_rx(
                f"[VER:1.1h.xTool:{self._machine_info}]\r\n[OPT:V,15,128]\r\nok\r\n".encode("ascii")
            )
            return
        if line == "$$":
            # Minimal safe GRBL settings stub so host software device queries succeed cleanly
            self._emit_rx(b"$110=6000.000\r\n$111=6000.000\r\n$30=1000\r\n$32=1\r\nok\r\n")
            return

        encoded = urllib.parse.quote(line, safe="")
        ok, _code, body = _http_get_json(
            self.host, self.port, f"/cmd?cmd={encoded}", self.connect_timeout_s
        )
        if not ok:
            self._notify_status(f"xTool HTTP error sending '{line}'", False)
            self._emit_rx(b"error:9\r\n")
            return

        try:
            parsed = json.loads(body)
            if str(parsed.get("result", "")).lower() == "fail":
                self._emit_rx(b"error:20\r\n")
                return
        except Exception:
            pass
        self._emit_rx(b"ok\r\n")


def test_xtool_connection(host: str, port: int = 8080, timeout_s: float = 2.5) -> Tuple[bool, str]:
    """Quick xTool HTTP API diagnostic test."""
    t0 = time.perf_counter()
    ok, code, body = _http_get_json(host.strip(), int(port), "/getmachinetype", timeout_s)
    if not ok:
        ok, code, body = _http_get_json(host.strip(), int(port), "/ping", timeout_s)
    if ok:
        rtt = (time.perf_counter() - t0) * 1000.0
        preview = body.strip().replace("\n", " ")[:120]
        return True, f"xTool HTTP OK ({rtt:.0f} ms) — Replied: {preview or f'HTTP {code}'}"
    return False, f"No xTool HTTP API response at http://{host}:{port} ({body})"
