"""Fast parallel LAN scanner with multi-brand Wi-Fi laser fingerprinting.

Discovers:
- GRBL Raw TCP / Telnet bridges (ports 23, 8080, 8899, 2323)
- FluidNC / MKS DLC32 / ESP3D / ESP8266 WebSocket GRBL servers (port 81)
- Creality Falcon Wi-Fi controllers (HTTP :8080 /system/getSN + /ws)
- xTool D1 / D1 Pro / S1 Wi-Fi controllers (HTTP :8080 /getmachinetype, /ping)
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from .brand_presets import TRANSPORT_TCP, TRANSPORT_WEBSOCKET, TRANSPORT_XTOOL_HTTP
from .telnet_filter import TelnetStreamFilter
from .ws_client import OPCODE_CLOSE, OPCODE_TEXT, _build_client_frame, _read_server_frame, _ws_handshake

DEFAULT_LASER_PORTS: Tuple[int, ...] = (8080, 23, 81, 8899, 2323)

PORT_HINTS = {
    23: "Telnet / ESP8266-SerialTelnet / FluidNC / MKS DLC32",
    81: "WebSocket GRBL (FluidNC / MKS DLC32 / ESP3D)",
    8080: "HTTP / WebSocket / ESP-Link (Creality / xTool / MKS)",
    8899: "USR-WIFI232 / HLK-RM04",
    2323: "Custom Serial-over-TCP",
}


@dataclass
class DiscoveredLaser:
    """A network device discovered during a LAN scan."""

    ip: str
    port: int
    latency_ms: float
    transport: str = TRANSPORT_TCP
    ws_path: str = "/"
    brand_hint: str = ""
    banner: str = ""
    is_grbl: bool = False
    hint: str = ""

    @property
    def display_label(self) -> str:
        if self.brand_hint:
            tag = self.brand_hint
        elif self.is_grbl:
            tag = f"GRBL Confirmed ({self.transport.upper()})"
        else:
            tag = self.hint or "Open TCP Port"
        extra = f" — {self.banner}" if self.banner else ""
        return f"{self.ip}:{self.port} ({self.latency_ms:.0f} ms) [{tag}]{extra}"


def detect_local_ipv4() -> Optional[str]:
    """Detect the primary local LAN IPv4 address without sending internet traffic."""
    for target in ("192.168.1.1", "10.0.0.1", "172.16.0.1", "8.8.8.8"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((target, 9))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
        finally:
            sock.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return None


def default_subnet_cidr() -> str:
    """Return a /24 CIDR for the primary local IPv4 address."""
    ip = detect_local_ipv4() or "192.168.1.1"
    net = ipaddress.IPv4Network(f"{ip}/24", strict=False)
    return str(net)


def _quick_http_get(ip: str, port: int, path: str, timeout_s: float = 0.45) -> Tuple[int, str]:
    conn = http.client.HTTPConnection(ip, port, timeout=timeout_s)
    try:
        conn.request("GET", path, headers={"User-Agent": "LightBridge/2.0"})
        resp = conn.getresponse()
        body = resp.read(512).decode("utf-8", errors="ignore").strip()
        return resp.status, body
    except OSError:
        return 0, ""
    finally:
        try:
            conn.close()
        except Exception:
            pass


def probe_creality_falcon(ip: str, port: int = 8080, timeout_s: float = 2.0) -> Tuple[bool, str]:
    """Diagnostic probe for Creality Falcon Wi-Fi controllers (:8080/system/getSN + /ws)."""
    t0 = time.perf_counter()
    status, body = _quick_http_get(ip.strip(), int(port), "/system/getSN", timeout_s=timeout_s)
    rtt = (time.perf_counter() - t0) * 1000.0
    if status == 200 and body:
        ws_ok = False
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.2)
        try:
            sock.connect((ip.strip(), int(port)))
            ws_ok, _ = _ws_handshake(sock, ip.strip(), int(port), "/ws", timeout_s=1.2)
        except OSError:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass
        ws_note = "/ws open" if ws_ok else "/ws closed"
        return True, f"Creality Falcon detected ({rtt:.0f} ms, {ws_note}) — SN: {body[:80]}"
    return False, f"No Creality Falcon /system/getSN response at http://{ip}:{port}"


def _probe_websocket_endpoint(
    ip: str, port: int, path: str, timeout_s: float
) -> Tuple[bool, bool, str]:
    """Attempt WebSocket upgrade + GRBL '?' probe. Returns (ws_ok, is_grbl, banner)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    prebuf = bytearray()
    try:
        sock.connect((ip, port))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ok, _ = _ws_handshake(sock, ip, port, path, timeout_s=timeout_s, leftover_out=prebuf)
        if not ok:
            return False, False, ""
        sock.sendall(_build_client_frame(OPCODE_TEXT, b"?"))
        sock.settimeout(0.25)
        stop_ev = threading.Event()
        collected = bytearray()
        deadline = time.monotonic() + 0.45
        while time.monotonic() < deadline:
            frame = _read_server_frame(sock, stop_ev, prebuf)
            if frame is None:
                break
            _fin, op, payload = frame
            if op in (1, 2):
                if payload.startswith((b"CURRENT_ID:", b"ACTIVE_ID:", b"PING:")):
                    continue
                collected.extend(payload)
                if b">" in collected or b"\n" in collected:
                    break
            elif op == OPCODE_CLOSE:
                break
        text = collected.decode("ascii", errors="ignore").strip()
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        banner = lines[0][:80] if lines else ""
        upper = text.upper()
        is_grbl = (
            "GRBL" in upper
            or "FLUIDNC" in upper
            or ("<" in text and "|" in text and ">" in text)
            or "MPOS:" in upper
        )
        return True, is_grbl, banner
    except OSError:
        return False, False, ""
    finally:
        try:
            sock.close()
        except OSError:
            pass


def probe_laser_endpoint(
    ip: str,
    port: int,
    timeout_s: float = 0.45,
    send_grbl_query: bool = True,
) -> Optional[DiscoveredLaser]:
    """Test if ``ip:port`` accepts TCP connections and fingerprint its laser protocol."""
    t0 = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    try:
        sock.connect((ip, port))
        latency_ms = (time.perf_counter() - t0) * 1000.0
    except OSError:
        sock.close()
        return None

    # Port 81: FluidNC / MKS DLC32 / ESP3D / ESP8266-SerialWebSocket
    if port == 81:
        sock.close()
        ws_ok, is_grbl, banner = _probe_websocket_endpoint(ip, port, "/", timeout_s=max(0.5, timeout_s))
        if ws_ok:
            return DiscoveredLaser(
                ip=ip,
                port=port,
                latency_ms=latency_ms,
                transport=TRANSPORT_WEBSOCKET,
                ws_path="/",
                brand_hint=(
                    "FluidNC / MKS / ESP3D WebSocket"
                    if is_grbl
                    else "WebUI WS (:81 — try TCP :8080 for GRBL)"
                ),
                banner=banner,
                is_grbl=is_grbl,
                hint=PORT_HINTS[81],
            )
        return DiscoveredLaser(
            ip=ip, port=port, latency_ms=latency_ms, transport=TRANSPORT_TCP, hint=PORT_HINTS[81]
        )

    banner = ""
    is_grbl = False
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if send_grbl_query:
            filt = TelnetStreamFilter(mode="auto")
            collected = bytearray()
            try:
                sock.sendall(b"?")
            except OSError:
                pass
            deadline = time.monotonic() + 0.45
            sock.settimeout(0.15)
            while time.monotonic() < deadline:
                try:
                    raw = sock.recv(512)
                except socket.timeout:
                    if collected:
                        break
                    continue
                except OSError:
                    break
                if not raw:
                    break
                clean, reply = filt.process_from_laser(raw)
                if reply:
                    try:
                        sock.sendall(reply)
                    except OSError:
                        pass
                if clean:
                    collected.extend(clean)
                    if b"\n" in collected or b">" in collected:
                        break
            if collected:
                text = bytes(b for b in collected if 32 <= b < 127 or b in (10, 13)).decode(
                    "ascii", errors="ignore"
                )
                lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                if lines:
                    banner = lines[0][:80]
                upper = text.upper()
                if (
                    "GRBL" in upper
                    or "FLUIDNC" in upper
                    or ("<" in text and "|" in text and ">" in text)
                    or "MPOS:" in upper
                    or "WPOS:" in upper
                ):
                    is_grbl = True
    finally:
        try:
            sock.close()
        except OSError:
            pass

    if is_grbl:
        return DiscoveredLaser(
            ip=ip,
            port=port,
            latency_ms=latency_ms,
            transport=TRANSPORT_TCP,
            brand_hint="Sculpfun TS1 / GRBL TCP" if port == 8080 else "",
            banner=banner,
            is_grbl=True,
            hint=PORT_HINTS.get(port, "TCP Serial Bridge"),
        )

    # Port 8080 HTTP fallback: only probe Creality Falcon / xTool if it did NOT answer as GRBL TCP
    if port == 8080 and send_grbl_query:
        st_cr, body_cr = _quick_http_get(ip, port, "/system/getSN", timeout_s=0.45)
        if st_cr == 200 and body_cr and "<html" not in body_cr.lower():
            return DiscoveredLaser(
                ip=ip,
                port=port,
                latency_ms=latency_ms,
                transport=TRANSPORT_WEBSOCKET,
                ws_path="/ws",
                brand_hint="Creality Falcon Wi-Fi",
                banner=f"SN: {body_cr[:60]}",
                is_grbl=True,
                hint="Creality Falcon (:8080)",
            )
        st_xt, body_xt = _quick_http_get(ip, port, "/getmachinetype", timeout_s=0.45)
        if st_xt == 200 and body_xt and "<html" not in body_xt.lower():
            return DiscoveredLaser(
                ip=ip,
                port=port,
                latency_ms=latency_ms,
                transport=TRANSPORT_XTOOL_HTTP,
                brand_hint="xTool Wi-Fi HTTP",
                banner=body_xt[:60],
                is_grbl=True,
                hint="xTool HTTP API (:8080)",
            )

    return DiscoveredLaser(
        ip=ip,
        port=port,
        latency_ms=latency_ms,
        transport=TRANSPORT_TCP,
        banner=banner,
        is_grbl=False,
        hint=PORT_HINTS.get(port, "TCP Serial Bridge"),
    )


def scan_subnet(
    subnet_cidr: Optional[str] = None,
    ports: Sequence[int] = DEFAULT_LASER_PORTS,
    timeout_s: float = 0.65,
    max_workers: int = 96,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> List[DiscoveredLaser]:
    """Scan a /24 (or custom) subnet in parallel, probing ports sequentially per host.

    Sequential per-host probing avoids saturating small ESP8266/ESP32 lwIP TCP
    backlogs while still scanning up to 96 hosts concurrently.
    """
    cidr = subnet_cidr or default_subnet_cidr()
    network = ipaddress.IPv4Network(cidr, strict=False)
    hosts = [str(h) for h in network.hosts()]
    local_ip = detect_local_ipv4()
    if local_ip in hosts:
        hosts.remove(local_ip)

    total = len(hosts)
    done = 0
    results: List[DiscoveredLaser] = []

    def _scan_one_host(ip: str) -> List[DiscoveredLaser]:
        found: List[DiscoveredLaser] = []
        for p in ports:
            if cancel_check and cancel_check():
                break
            hit = probe_laser_endpoint(ip, p, timeout_s, True)
            if hit is not None:
                found.append(hit)
        return found

    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, total))) as pool:
        future_map = {pool.submit(_scan_one_host, ip): ip for ip in hosts}
        for fut in as_completed(future_map):
            if cancel_check and cancel_check():
                for pending in future_map:
                    pending.cancel()
                break
            done += 1
            try:
                results.extend(fut.result())
            except Exception:
                pass
            if progress_cb and (done % 4 == 0 or done == total):
                progress_cb(done, total)

    results.sort(key=lambda r: (not r.is_grbl, r.port not in (8080, 23, 81), ipaddress.IPv4Address(r.ip)))
    return results
