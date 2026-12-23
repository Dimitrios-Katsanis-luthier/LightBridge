"""Unified Multi-Brand Virtual COM <-> Wi-Fi Laser Bridge Controller.

Supports:
- Transports:
    1. ``tcp``        (Raw TCP / Telnet GRBL — Sculpfun, Ortur, Atomstack, FluidNC, USR-WIFI232)
    2. ``websocket``  (RFC 6455 WebSocket GRBL — MKS DLC32, FluidNC, ESP3D, TwoTrees, Longer, Creality WS)
    3. ``xtool_http`` (GRBL-to-HTTP translator — xTool D1 / D1 Pro / S1 Wi-Fi :8080)
- Virtual COM Backends:
    1. ``usbip``        (Built-in Virtual USB COM — Windows 10/11 Secure Boot safe via usbip-win2 + usbser.sys)
    2. ``com_pair``     (Existing COM Port Pair — com0com / SerialLoom / physical UART)
    3. ``remote_usbip`` (Direct Remote USB-over-WiFi — attaches a laser plugged into a remote usbipd host
                         such as a Raspberry Pi, giving 100% native USB compatibility for ANY brand
                         including Creality Falcon and xTool)
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from .brand_presets import TRANSPORT_TCP, TRANSPORT_WEBSOCKET, TRANSPORT_XTOOL_HTTP
from .config import (
    BACKEND_COM_PAIR,
    BACKEND_REMOTE_USBIP,
    BACKEND_USBIP,
    LaserProfile,
)
from .driver_manager import (
    attach_usbip_device,
    detach_all_our_usbip_ports,
    detach_usbip_device,
    find_our_virtual_com_port,
    list_remote_usbip_devices,
    list_serial_ports,
    wait_for_virtual_com,
)
from .tcp_client import BridgeStats, LaserTcpClient
from .usbip_cdc_server import UsbIpCdcServer
from .ws_client import WebSocketGrblClient
from .xtool_client import XToolHttpClient


@dataclass
class BridgeSnapshot:
    running: bool = False
    backend: str = BACKEND_USBIP
    virtual_com_port: str = ""
    com_status: str = "Stopped"
    tcp_status: str = "Disconnected"
    tcp_connected: bool = False
    host_open: bool = False
    stats: BridgeStats = None  # type: ignore

    def __post_init__(self) -> None:
        if self.stats is None:
            self.stats = BridgeStats()


class LaserWifiBridge:
    """Orchestrates the virtual COM backend and the selected Wi-Fi laser transport."""

    def __init__(
        self,
        profile: LaserProfile,
        on_log: Optional[Callable[[str, str], None]] = None,
        on_console_data: Optional[Callable[[str, bytes], None]] = None,
        on_state_change: Optional[Callable[[BridgeSnapshot], None]] = None,
    ) -> None:
        self.profile = profile
        self._on_log = on_log
        self._on_console_data = on_console_data
        self._on_state_change = on_state_change

        self._lock = threading.Lock()
        self._running = False
        self._virtual_com_port = ""
        self._com_status = "Stopped"
        self._tcp_status = "Disconnected"
        self._tcp_connected = False
        self._host_open = False

        self._transport = None
        self._usbip_server: Optional[UsbIpCdcServer] = None
        self._usbip_port_num: Optional[int] = None

        # COM-pair backend state
        self._serial_stop = threading.Event()
        self._serial_port = None
        self._serial_thread: Optional[threading.Thread] = None
        self._serial_write_lock = threading.Lock()
        self._last_dtr = False

        # Smart empty-line 'ok' guard (prevents Busy lock on controllers like
        # Sculpfun TS1 that ignore bare '\n' / '?\n' without sending 'ok\r\n').
        self._empty_ok_lock = threading.Lock()
        self._tx_line_has_content = False
        self._pending_empty_oks = 0
        self._empty_ok_timer: Optional[threading.Timer] = None
        self._rx_ok_tail = bytearray()

    def _create_transport(self):
        if self.profile.transport == TRANSPORT_WEBSOCKET:
            return WebSocketGrblClient(
                host=self.profile.host,
                port=self.profile.port,
                path=self.profile.ws_path,
                auto_reconnect=self.profile.auto_reconnect,
                connect_timeout_s=self.profile.connect_timeout_s,
                on_rx_data=self._handle_laser_rx,
                on_status=self._handle_tcp_status,
                on_log=self._log,
            )
        if self.profile.transport == TRANSPORT_XTOOL_HTTP:
            return XToolHttpClient(
                host=self.profile.host,
                port=self.profile.port,
                auto_reconnect=self.profile.auto_reconnect,
                connect_timeout_s=self.profile.connect_timeout_s,
                on_rx_data=self._handle_laser_rx,
                on_status=self._handle_tcp_status,
                on_log=self._log,
            )
        return LaserTcpClient(
            host=self.profile.host,
            port=self.profile.port,
            protocol=self.profile.protocol,
            auto_reconnect=self.profile.auto_reconnect,
            connect_timeout_s=self.profile.connect_timeout_s,
            on_rx_data=self._handle_laser_rx,
            on_status=self._handle_tcp_status,
            on_log=self._log,
        )

    def start(self) -> Tuple[bool, str]:
        """Start the selected virtual COM backend and laser transport."""
        with self._lock:
            if self._running:
                return True, "Bridge already running."
            self._running = True
            self._virtual_com_port = ""
            self._com_status = "Starting..."
            self._tcp_status = "Connecting..."
            self._tcp_connected = False
            self._host_open = False
        self._emit_state()

        # Remote USB-over-WiFi attaches the real USB hardware directly via usbip-win2
        if self.profile.backend == BACKEND_REMOTE_USBIP:
            ok, msg = self._start_remote_usbip_backend()
            if not ok:
                self.stop()
                return False, msg
            self._emit_state()
            return True, msg

        # Start network transport to the laser
        self._transport = self._create_transport()
        self._transport.start()

        if self.profile.backend == BACKEND_USBIP:
            ok, msg = self._start_usbip_backend()
        elif self.profile.backend == BACKEND_COM_PAIR:
            ok, msg = self._start_com_pair_backend()
        else:
            ok, msg = False, f"Unknown backend: {self.profile.backend}"

        if not ok:
            self.stop()
            return False, msg

        self._emit_state()
        return True, msg

    def stop(self) -> None:
        """Stop the bridge cleanly and detach any virtual COM / remote USB port."""
        with self._lock:
            self._running = False
            self._com_status = "Stopped"
            self._tcp_status = "Disconnected"
            self._tcp_connected = False
            self._host_open = False

        self._cancel_empty_ok_guard()
        if self._transport is not None:
            self._transport.stop()
            self._transport = None

        # Stop COM pair backend if active
        self._serial_stop.set()
        if self._serial_port is not None:
            try:
                self._serial_port.close()
            except Exception:
                pass
            self._serial_port = None
        if self._serial_thread and self._serial_thread.is_alive():
            self._serial_thread.join(timeout=2.0)
        self._serial_thread = None

        # Detach any local or remote USB/IP attachment
        if self._usbip_server is not None or self._usbip_port_num is not None:
            try:
                detach_usbip_device(self._usbip_port_num)
            except Exception:
                pass
            if self._usbip_server is not None:
                self._usbip_server.stop()
                self._usbip_server = None
            self._usbip_port_num = None

        with self._lock:
            self._virtual_com_port = ""
        self._emit_state()
        self._log("INFO", "Bridge stopped.")

    def send_manual_command(self, text: str) -> None:
        """Send a raw G-code / GRBL command directly to the laser (from built-in console)."""
        if self._transport is None:
            return
        payload = text.encode("ascii", errors="ignore")
        if payload and not payload.endswith(b"\n") and payload not in (b"?", b"!", b"~", b"\x18"):
            payload += b"\n"
        self._emit_console("TX", payload)
        self._transport.send(payload)

    def get_snapshot(self) -> BridgeSnapshot:
        stats = (
            self._transport.get_stats()
            if self._transport is not None
            else BridgeStats(
                tcp_connected=self._tcp_connected,
                tcp_endpoint=f"{self.profile.host}:{self.profile.port}",
            )
        )
        with self._lock:
            return BridgeSnapshot(
                running=self._running,
                backend=self.profile.backend,
                virtual_com_port=self._virtual_com_port,
                com_status=self._com_status,
                tcp_status=self._tcp_status,
                tcp_connected=self._tcp_connected,
                host_open=self._host_open,
                stats=stats,
            )

    # --- Backend A: Built-in Local USB/IP CDC-ACM Virtual COM ---

    def _start_usbip_backend(self) -> Tuple[bool, str]:
        # Sweep any orphaned virtual USB port left over from a prior session/crash
        cleaned = detach_all_our_usbip_ports()
        if cleaned:
            self._log("INFO", f"Cleaned up {cleaned} stale virtual USB port(s) before re-attaching.")
            time.sleep(0.35)

        before_ports = {p.device for p in list_serial_ports()}
        server = UsbIpCdcServer(
            bind_host="127.0.0.1",
            bind_port=self.profile.usbip_tcp_port,
            busid="1-1",
            on_tx_data=self._handle_host_tx,
            on_control_lines=self._handle_control_lines,
            on_attach_changed=self._handle_usbip_attach_changed,
            on_log=self._log,
        )
        try:
            bound_port = server.start()
        except OSError as exc:
            return (
                False,
                f"Could not bind local USB/IP port {self.profile.usbip_tcp_port}: {exc}",
            )
        self._usbip_server = server
        # Sync carrier state if laser TCP already connected while starting USB/IP
        if self._tcp_connected:
            server.notify_carrier_state(True)

        ok, msg, port_num = attach_usbip_device(tcp_port=bound_port, busid="1-1")
        if not ok:
            return False, msg
        self._usbip_port_num = port_num

        com_name = wait_for_virtual_com(before_ports, timeout_s=8.0)
        if com_name:
            if self._tcp_connected:
                server.notify_carrier_state(True)
            with self._lock:
                self._virtual_com_port = com_name
                self._com_status = f"{com_name} Ready — Select {com_name} in your laser software"
            self._log("INFO", f"Virtual COM port created: {com_name} (Microsoft usbser.sys)")
            return True, f"Virtual COM port {com_name} is ready!"

        fallback = find_our_virtual_com_port()
        with self._lock:
            self._virtual_com_port = fallback or "USB Serial"
            self._com_status = (
                f"{fallback} Ready"
                if fallback
                else "USB Device Attached (check Device Manager -> Ports)"
            )
        return True, "Virtual USB serial device attached."

    # --- Backend C: Remote USB-over-WiFi (Universal — Creality Falcon / xTool / ANY USB laser) ---

    def _start_remote_usbip_backend(self) -> Tuple[bool, str]:
        host = self.profile.host.strip()
        tcp_port = self.profile.port or 3240
        busid = self.profile.remote_usbip_busid.strip()

        if not busid:
            ok_list, msg_list, devs = list_remote_usbip_devices(host, tcp_port)
            if not ok_list:
                return False, msg_list
            if not devs:
                return False, f"No exported USB devices found on {host}:{tcp_port}."
            busid = devs[0][0]
            self._log("INFO", f"Auto-selected remote USB device {busid} ({devs[0][1]}) on {host}")

        before_ports = {p.device for p in list_serial_ports()}
        ok, msg, port_num = attach_usbip_device(tcp_port=tcp_port, busid=busid, host=host)
        if not ok:
            return False, msg
        self._usbip_port_num = port_num

        com_name = wait_for_virtual_com(before_ports, timeout_s=10.0)
        with self._lock:
            self._tcp_connected = True
            self._tcp_status = f"Remote USB attached ({host}:{tcp_port} bus {busid})"
            if com_name:
                self._virtual_com_port = com_name
                self._com_status = f"{com_name} Native USB Ready — Select {com_name} in your laser software"
            else:
                self._virtual_com_port = f"USB {busid}"
                self._com_status = f"Remote USB {busid} attached (check Device Manager -> Ports)"

        self._log("INFO", f"Attached remote USB laser {host} (bus {busid}) -> {self._virtual_com_port}")
        return True, f"Remote USB laser attached as {self._virtual_com_port}!"

    def _handle_usbip_attach_changed(self, attached: bool) -> None:
        with self._lock:
            if not attached and self._running:
                self._com_status = "Virtual USB detached"
        self._emit_state()

    def _handle_control_lines(self, dtr: bool, rts: bool) -> None:
        rising_dtr = dtr and not self._last_dtr
        self._last_dtr = dtr
        with self._lock:
            self._host_open = dtr or rts
            if self._virtual_com_port:
                if self._host_open:
                    self._com_status = f"{self._virtual_com_port} — Host App Connected"
                else:
                    self._com_status = f"{self._virtual_com_port} Ready — Waiting for Host App"
        self._emit_state()

        if rising_dtr and self.profile.reset_on_dtr and self._transport is not None:
            self._log("INFO", "DTR asserted — sending GRBL soft-reset (0x18) to laser.")
            self._transport.send(b"\x18")

    # --- Backend B: Existing Virtual COM Pair (com0com / SerialLoom) ---

    def _start_com_pair_backend(self) -> Tuple[bool, str]:
        com_name = self.profile.bridge_com_port.strip()
        if not com_name:
            return False, "Please choose a local COM port to bridge (the backend end of your COM pair)."
        try:
            import serial  # type: ignore

            ser = serial.Serial(
                port=com_name,
                baudrate=self.profile.baudrate,
                timeout=0.05,
                write_timeout=1.0,
            )
        except Exception as exc:
            return False, f"Could not open {com_name}: {exc}"

        self._serial_port = ser
        self._serial_stop.clear()
        self._serial_thread = threading.Thread(
            target=self._serial_read_loop, name="ComPairReader", daemon=True
        )
        self._serial_thread.start()

        with self._lock:
            self._virtual_com_port = com_name
            self._com_status = f"Bridging {com_name} (select its paired COM port in your laser software)"
        self._log("INFO", f"Opened {com_name} @ {self.profile.baudrate} baud in COM-Pair mode.")
        return True, f"Bridging {com_name} to {self.profile.host}:{self.profile.port}"

    def _serial_read_loop(self) -> None:
        while not self._serial_stop.is_set() and self._serial_port is not None:
            try:
                waiting = self._serial_port.in_waiting
                data = self._serial_port.read(max(1, min(waiting, 4096)))
                if data:
                    self._handle_host_tx(data)
            except Exception as exc:
                if not self._serial_stop.is_set():
                    self._log("WARN", f"Serial read error on {self.profile.bridge_com_port}: {exc}")
                    with self._lock:
                        self._com_status = f"Serial error: {exc}"
                    self._emit_state()
                break

    # --- Smart Empty-Line 'ok' Guard (Sculpfun TS1 / ESP32 compatibility) ---

    def _cancel_empty_ok_guard(self) -> None:
        with self._empty_ok_lock:
            timer = self._empty_ok_timer
            self._empty_ok_timer = None
            self._pending_empty_oks = 0
            self._tx_line_has_content = False
            self._rx_ok_tail.clear()
        if timer is not None:
            timer.cancel()

    def _track_outgoing_empty_lines(self, data: bytes) -> None:
        """Detect empty lines ('\\n', '\\r\\n', '?\\n') without touching real G-code."""
        empty_newlines = 0
        with self._empty_ok_lock:
            for b in data:
                # GRBL single-byte realtime commands do not enter GRBL's line buffer
                if b in (ord("?"), ord("!"), ord("~"), 0x18, 0x85):
                    continue
                if b == ord("\r"):
                    continue
                if b == ord("\n"):
                    if not self._tx_line_has_content:
                        empty_newlines += 1
                    self._tx_line_has_content = False
                elif b not in (ord(" "), ord("\t")):
                    self._tx_line_has_content = True

            if empty_newlines > 0:
                self._pending_empty_oks += empty_newlines
                if self._empty_ok_timer is not None:
                    self._empty_ok_timer.cancel()
                self._empty_ok_timer = threading.Timer(0.22, self._synthesize_missing_empty_oks)
                self._empty_ok_timer.daemon = True
                self._empty_ok_timer.start()

    def _consume_real_oks(self, data: bytes) -> None:
        """Cancel pending empty-line synthesis whenever the real controller replies 'ok'."""
        with self._empty_ok_lock:
            if self._pending_empty_oks <= 0:
                return
            self._rx_ok_tail.extend(data)
            if len(self._rx_ok_tail) > 512:
                del self._rx_ok_tail[: len(self._rx_ok_tail) - 256]
            while self._pending_empty_oks > 0:
                idx = self._rx_ok_tail.find(b"ok\r\n")
                step = 4
                if idx == -1:
                    idx = self._rx_ok_tail.find(b"ok\n")
                    step = 3
                if idx == -1:
                    break
                del self._rx_ok_tail[: idx + step]
                self._pending_empty_oks -= 1
            if self._pending_empty_oks <= 0 and self._empty_ok_timer is not None:
                self._empty_ok_timer.cancel()
                self._empty_ok_timer = None

    def _synthesize_missing_empty_oks(self) -> None:
        with self._empty_ok_lock:
            count = self._pending_empty_oks
            self._pending_empty_oks = 0
            self._empty_ok_timer = None
            self._rx_ok_tail.clear()
        if count <= 0 or not self._running or not self._tcp_connected:
            return
        payload = b"ok\r\n" * count
        self._log(
            "INFO",
            f"Controller ignored {count} empty line(s) (e.g. '?\\n') — sent 'ok' to prevent Busy lock.",
        )
        self._deliver_to_host(payload)

    def _deliver_to_host(self, data: bytes) -> None:
        if self._usbip_server is not None:
            self._usbip_server.push_rx_data(data)
        elif self._serial_port is not None:
            with self._serial_write_lock:
                try:
                    self._serial_port.write(data)
                except Exception as exc:
                    self._log("WARN", f"Serial write error: {exc}")

    # --- Shared Bidirectional Data Callbacks ---

    def _handle_host_tx(self, data: bytes) -> None:
        self._emit_console("TX", data)
        self._track_outgoing_empty_lines(data)
        if self._transport is not None:
            self._transport.send(data)

    def _handle_laser_rx(self, data: bytes) -> None:
        self._emit_console("RX", data)
        self._consume_real_oks(data)
        self._deliver_to_host(data)

    def _handle_tcp_status(self, text: str, connected: bool) -> None:
        with self._lock:
            self._tcp_status = text
            self._tcp_connected = connected
        if self._usbip_server is not None:
            self._usbip_server.notify_carrier_state(connected)
        self._emit_state()

    def _emit_console(self, direction: str, data: bytes) -> None:
        if self._on_console_data:
            try:
                self._on_console_data(direction, data)
            except Exception:
                pass

    def _log(self, level: str, message: str) -> None:
        if self._on_log:
            try:
                self._on_log(level, message)
            except Exception:
                pass

    def _emit_state(self) -> None:
        if self._on_state_change:
            try:
                self._on_state_change(self.get_snapshot())
            except Exception:
                pass
