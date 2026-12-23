"""Low-latency TCP/Telnet client for Wi-Fi GRBL laser controllers.

Features:
- TCP_NODELAY (disables Nagle algorithm to prevent raster engraving stalls)
- TCP keepalive probes to detect silent Wi-Fi drops quickly
- Automatic background reconnect without tearing down the virtual COM port
- Thread-safe TX queue and byte/rate statistics
- Quick GRBL health probe ('?' and '$I')
"""

from __future__ import annotations

import queue
import socket
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from .telnet_filter import TelnetStreamFilter


@dataclass
class BridgeStats:
    """Live telemetry counters for the UI."""

    tcp_connected: bool = False
    tcp_endpoint: str = ""
    latency_ms: Optional[float] = None
    tx_bytes: int = 0
    rx_bytes: int = 0
    tx_bps: float = 0.0
    rx_bps: float = 0.0
    reconnect_count: int = 0
    last_error: str = ""


def _enable_tcp_keepalive(sock: socket.socket) -> None:
    """Enable aggressive-but-safe TCP keepalive to catch Wi-Fi drops."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if sys.platform == "win32" and hasattr(socket, "SIO_KEEPALIVE_VALS"):
            # (onoff=1, keepalivetime=5000ms, keepaliveinterval=1000ms)
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 1000))
        else:
            if hasattr(socket, "TCP_KEEPIDLE"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5)
            if hasattr(socket, "TCP_KEEPINTVL"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 1)
            if hasattr(socket, "TCP_KEEPCNT"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
    except OSError:
        pass


class LaserTcpClient:
    """Managed persistent TCP connection to the Wi-Fi laser module."""

    def __init__(
        self,
        host: str,
        port: int,
        protocol: str = "auto",
        auto_reconnect: bool = True,
        connect_timeout_s: float = 4.0,
        on_rx_data: Optional[Callable[[bytes], None]] = None,
        on_status: Optional[Callable[[str, bool], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.protocol = protocol
        self.auto_reconnect = auto_reconnect
        self.connect_timeout_s = connect_timeout_s

        self._on_rx_data = on_rx_data
        self._on_status = on_status
        self._on_log = on_log

        self._filter = TelnetStreamFilter(mode=protocol)
        self._stop_event = threading.Event()
        self._sock_lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._tx_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=4096)

        self._rx_thread: Optional[threading.Thread] = None
        self._tx_thread: Optional[threading.Thread] = None

        self._stats_lock = threading.Lock()
        self._stats = BridgeStats(tcp_endpoint=f"{self.host}:{self.port}")
        self._rate_window_start = time.monotonic()
        self._rate_tx_acc = 0
        self._rate_rx_acc = 0

    def start(self) -> None:
        """Start background TCP connection and TX/RX worker threads."""
        self._stop_event.clear()
        self._rx_thread = threading.Thread(
            target=self._connection_loop, name="LaserTcpRx", daemon=True
        )
        self._tx_thread = threading.Thread(
            target=self._tx_loop, name="LaserTcpTx", daemon=True
        )
        self._rx_thread.start()
        self._tx_thread.start()

    def stop(self) -> None:
        """Cleanly shut down the TCP connection and worker threads."""
        self._stop_event.set()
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
        """Queue outgoing serial bytes to send to the laser."""
        if not data or self._stop_event.is_set():
            return
        transformed = self._filter.process_to_laser(data)
        try:
            self._tx_queue.put(transformed, timeout=1.0)
        except queue.Full:
            self._log("WARN", "TX buffer full — laser not keeping up or disconnected.")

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

    def _connection_loop(self) -> None:
        backoff_s = 0.5
        ever_connected = False

        while not self._stop_event.is_set():
            self._filter.reset()
            self._notify_status(f"Connecting to {self.host}:{self.port}...", False)
            self._log("INFO", f"Connecting to laser at {self.host}:{self.port} ({self.protocol})...")

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(self.connect_timeout_s)
            t0 = time.perf_counter()
            try:
                sock.connect((self.host, self.port))
                latency_ms = (time.perf_counter() - t0) * 1000.0
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                _enable_tcp_keepalive(sock)
                sock.settimeout(0.5)
            except OSError as exc:
                sock.close()
                msg = f"Cannot reach {self.host}:{self.port} ({exc})"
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

            self._notify_status(f"Connected ({latency_ms:.0f} ms)", True)
            self._log("INFO", f"Connected to laser {self.host}:{self.port} (RTT {latency_ms:.1f} ms)")

            # Receive loop
            while not self._stop_event.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError as exc:
                    if not self._stop_event.is_set():
                        self._log("WARN", f"Wi-Fi TCP read error: {exc}")
                    break

                if not chunk:
                    if not self._stop_event.is_set():
                        self._log("WARN", "Laser closed the Wi-Fi TCP connection.")
                    break

                clean, reply = self._filter.process_from_laser(chunk)
                if reply:
                    try:
                        sock.sendall(reply)
                    except OSError:
                        break
                if clean:
                    with self._stats_lock:
                        self._stats.rx_bytes += len(clean)
                        self._rate_rx_acc += len(clean)
                    if self._on_rx_data:
                        try:
                            self._on_rx_data(clean)
                        except Exception:
                            pass

            self._close_socket()
            if self._stop_event.is_set():
                break
            self._notify_status("Disconnected — reconnecting...", False)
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

            with self._sock_lock:
                sock = self._sock
            if sock is None:
                # Drop or wait briefly if disconnected
                continue

            try:
                sock.sendall(data)
                with self._stats_lock:
                    self._stats.tx_bytes += len(data)
                    self._rate_tx_acc += len(data)
            except OSError as exc:
                self._log("WARN", f"Wi-Fi TCP write error: {exc}")
                self._close_socket()


def test_grbl_connection(
    host: str,
    port: int,
    protocol: str = "auto",
    timeout_s: float = 2.5,
) -> Tuple[bool, str]:
    """One-shot diagnostic test: connect to laser and query GRBL status ('?') & build info ('$I')."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    t0 = time.perf_counter()
    try:
        sock.connect((host.strip(), int(port)))
        rtt = (time.perf_counter() - t0) * 1000.0
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError as exc:
        sock.close()
        return False, f"Connection failed to {host}:{port} — {exc}"

    filt = TelnetStreamFilter(mode=protocol)
    collected = bytearray()
    try:
        # Ask for real-time status '?' and build info '$I\n' (both are safe, zero-motion commands)
        sock.sendall(b"?\n$I\n")
        deadline = time.monotonic() + 1.2
        sock.settimeout(0.25)
        while time.monotonic() < deadline:
            try:
                chunk = sock.recv(1024)
            except socket.timeout:
                if collected:
                    break
                continue
            if not chunk:
                break
            clean, reply = filt.process_from_laser(chunk)
            if reply:
                try:
                    sock.sendall(reply)
                except OSError:
                    pass
            collected.extend(clean)
            if b"ok" in collected or b">" in collected:
                # Give a tiny grace period for remaining lines
                deadline = min(deadline, time.monotonic() + 0.15)
    except OSError:
        pass
    finally:
        sock.close()

    text = collected.decode("ascii", errors="replace").strip()
    if text:
        preview = " | ".join(ln.strip() for ln in text.splitlines() if ln.strip())[:180]
        return True, f"TCP OK ({rtt:.0f} ms) — Laser replied: {preview}"
    return (
        True,
        f"TCP OK ({rtt:.0f} ms) — Port {port} is open (no GRBL reply yet; check laser power & RX/TX wiring).",
    )
