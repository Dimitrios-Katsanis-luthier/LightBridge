"""Pure-Python USB/IP v1.1.1 Virtual USB CDC-ACM Serial Device Server.

Emulates a standard USB 2.0 Full-Speed CDC-ACM (Virtual COM Port) device over
the USB/IP protocol on 127.0.0.1. When attached via the open-source,
Microsoft-signed `usbip-win2` driver on Windows 10/11, Windows automatically
binds its inbox `usbser.sys` driver and exposes a genuine `USB Serial Device (COMx)`
— with Secure Boot enabled and zero unsigned kernel drivers.

Protocol reference: Linux kernel `Documentation/usb/usbip_protocol.rst` (v1.1.1).
"""

from __future__ import annotations

import socket
import struct
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Optional, Tuple

from .version import (
    VIRTUAL_USB_MANUFACTURER,
    VIRTUAL_USB_PID,
    VIRTUAL_USB_PRODUCT,
    VIRTUAL_USB_SERIAL,
    VIRTUAL_USB_VID,
)

# USB/IP protocol constants
USBIP_VERSION = 0x0111
OP_REQ_DEVLIST = 0x8005
OP_REP_DEVLIST = 0x0005
OP_REQ_IMPORT = 0x8003
OP_REP_IMPORT = 0x0003

USBIP_CMD_SUBMIT = 0x00000001
USBIP_CMD_UNLINK = 0x00000002
USBIP_RET_SUBMIT = 0x00000003
USBIP_RET_UNLINK = 0x00000004

USBIP_DIR_OUT = 0
USBIP_DIR_IN = 1

# USB/IP Linux errno codes (negated on wire)
USBIP_STATUS_OK = 0
USBIP_STATUS_EPIPE = -32
USBIP_STATUS_ECONNRESET = -104

# USB speeds
USB_SPEED_FULL = 2

# USB Standard Requests
USB_REQ_GET_STATUS = 0x00
USB_REQ_CLEAR_FEATURE = 0x01
USB_REQ_SET_FEATURE = 0x03
USB_REQ_SET_ADDRESS = 0x05
USB_REQ_GET_DESCRIPTOR = 0x06
USB_REQ_GET_CONFIGURATION = 0x08
USB_REQ_SET_CONFIGURATION = 0x09
USB_REQ_GET_INTERFACE = 0x0A
USB_REQ_SET_INTERFACE = 0x0B

# USB Descriptor Types
USB_DT_DEVICE = 0x01
USB_DT_CONFIG = 0x02
USB_DT_STRING = 0x03
USB_DT_INTERFACE = 0x04
USB_DT_ENDPOINT = 0x05
USB_DT_DEVICE_QUALIFIER = 0x06
USB_DT_BOS = 0x0F
USB_DT_CS_INTERFACE = 0x24

# CDC-ACM Class-Specific Requests
CDC_SET_LINE_CODING = 0x20
CDC_GET_LINE_CODING = 0x21
CDC_SET_CONTROL_LINE_STATE = 0x22
CDC_SEND_BREAK = 0x23

# Endpoints
EP_INT_IN = 0x81  # EP 1 IN (CDC Interrupt Notifications)
EP_BULK_OUT = 0x02  # EP 2 OUT (Host -> Laser)
EP_BULK_IN = 0x82  # EP 2 IN (Laser -> Host)


def _encode_usb_string(text: str) -> bytes:
    """Encode a Python str as a USB String Descriptor (UTF-16LE)."""
    encoded = text.encode("utf-16-le")
    length = 2 + len(encoded)
    return struct.pack("<BB", length, USB_DT_STRING) + encoded


def build_device_descriptor(
    vid: int = VIRTUAL_USB_VID,
    pid: int = VIRTUAL_USB_PID,
    bcd_device: int = 0x0100,
) -> bytes:
    """Build standard 18-byte USB 2.0 CDC-ACM Device Descriptor."""
    return struct.pack(
        "<BBHBBBBHHHBBBB",
        18,  # bLength
        USB_DT_DEVICE,  # bDescriptorType
        0x0200,  # bcdUSB (USB 2.0)
        0x02,  # bDeviceClass (CDC Communications)
        0x02,  # bDeviceSubClass (ACM — matches Windows usbser.inf directly)
        0x00,  # bDeviceProtocol
        64,  # bMaxPacketSize0
        vid,  # idVendor
        pid,  # idProduct
        bcd_device,  # bcdDevice
        1,  # iManufacturer
        2,  # iProduct
        3,  # iSerialNumber
        1,  # bNumConfigurations
    )


def build_configuration_descriptor() -> bytes:
    """Build full 67-byte USB CDC-ACM Configuration Descriptor tree."""
    # Interface 0: CDC Communication Class (ACM)
    intf0 = struct.pack(
        "<BBBBBBBBB",
        9,
        USB_DT_INTERFACE,
        0,  # bInterfaceNumber
        0,  # bAlternateSetting
        1,  # bNumEndpoints (EP1 Interrupt IN)
        0x02,  # bInterfaceClass (CDC)
        0x02,  # bInterfaceSubClass (ACM)
        0x01,  # bInterfaceProtocol (AT commands V.250)
        0,  # iInterface
    )
    # CDC Header Functional Descriptor (5 bytes)
    cdc_header = struct.pack("<BBBH", 5, USB_DT_CS_INTERFACE, 0x00, 0x0110)
    # CDC Call Management Functional Descriptor (5 bytes)
    cdc_call_mgmt = struct.pack("<BBBBB", 5, USB_DT_CS_INTERFACE, 0x01, 0x00, 1)
    # CDC ACM Functional Descriptor (4 bytes) — bit1: LineCoding + ControlLineState + SerialState
    cdc_acm = struct.pack("<BBBB", 4, USB_DT_CS_INTERFACE, 0x02, 0x02)
    # CDC Union Functional Descriptor (5 bytes) — Control=0, Data=1
    cdc_union = struct.pack("<BBBBB", 5, USB_DT_CS_INTERFACE, 0x06, 0, 1)
    # Endpoint 1 IN (Interrupt, 16 bytes)
    ep_int_in = struct.pack(
        "<BBBBHB",
        7,
        USB_DT_ENDPOINT,
        EP_INT_IN,
        0x03,  # Interrupt
        16,  # wMaxPacketSize
        16,  # bInterval (ms)
    )

    # Interface 1: CDC Data Class
    intf1 = struct.pack(
        "<BBBBBBBBB",
        9,
        USB_DT_INTERFACE,
        1,  # bInterfaceNumber
        0,  # bAlternateSetting
        2,  # bNumEndpoints (Bulk OUT + Bulk IN)
        0x0A,  # bInterfaceClass (CDC-Data)
        0x00,
        0x00,
        0,
    )
    # Endpoint 2 OUT (Bulk, 64 bytes)
    ep_bulk_out = struct.pack(
        "<BBBBHB",
        7,
        USB_DT_ENDPOINT,
        EP_BULK_OUT,
        0x02,  # Bulk
        64,  # wMaxPacketSize (Full-Speed Bulk max)
        0,
    )
    # Endpoint 2 IN (Bulk, 64 bytes)
    ep_bulk_in = struct.pack(
        "<BBBBHB",
        7,
        USB_DT_ENDPOINT,
        EP_BULK_IN,
        0x02,  # Bulk
        64,
        0,
    )

    body = (
        intf0
        + cdc_header
        + cdc_call_mgmt
        + cdc_acm
        + cdc_union
        + ep_int_in
        + intf1
        + ep_bulk_out
        + ep_bulk_in
    )
    total_len = 9 + len(body)
    cfg = struct.pack(
        "<BBHBBBBB",
        9,
        USB_DT_CONFIG,
        total_len,
        2,  # bNumInterfaces
        1,  # bConfigurationValue
        0,  # iConfiguration
        0x80,  # bmAttributes (Bus powered)
        50,  # bMaxPower (100 mA)
    )
    return cfg + body


def pack_usbip_device_info(
    busid: str = "1-1",
    vid: int = VIRTUAL_USB_VID,
    pid: int = VIRTUAL_USB_PID,
    busnum: int = 1,
    devnum: int = 1,
) -> bytes:
    """Pack the 312-byte ``usbip_usb_device`` metadata structure."""
    path_bytes = f"/sys/devices/pci0000:00/0000:00:01.2/usb{busnum}/{busid}".encode("ascii")
    busid_bytes = busid.encode("ascii")
    return struct.pack(
        ">256s32sIIIHHHBBBBBB",
        path_bytes,
        busid_bytes,
        busnum,
        devnum,
        USB_SPEED_FULL,
        vid,
        pid,
        0x0100,  # bcdDevice
        0x02,  # bDeviceClass
        0x02,  # bDeviceSubClass
        0x00,  # bDeviceProtocol
        1,  # bConfigurationValue
        1,  # bNumConfigurations
        2,  # bNumInterfaces
    )


def pack_usbip_interfaces() -> bytes:
    """Pack the two 4-byte ``usbip_usb_interface`` entries for OP_REP_DEVLIST."""
    return struct.pack(">BBBBBBBB", 0x02, 0x02, 0x01, 0x00, 0x0A, 0x00, 0x00, 0x00)


def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
    """Read exactly ``n`` bytes from ``sock``, returning None on clean EOF."""
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except socket.timeout:
            return None
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


@dataclass
class PendingUrb:
    seqnum: int
    max_len: int


class UsbIpCdcServer:
    """Localhost USB/IP server exposing a single virtual USB CDC-ACM serial port."""

    def __init__(
        self,
        bind_host: str = "127.0.0.1",
        bind_port: int = 3240,
        busid: str = "1-1",
        vid: int = VIRTUAL_USB_VID,
        pid: int = VIRTUAL_USB_PID,
        manufacturer: str = VIRTUAL_USB_MANUFACTURER,
        product: str = VIRTUAL_USB_PRODUCT,
        serial_number: str = VIRTUAL_USB_SERIAL,
        on_tx_data: Optional[Callable[[bytes], None]] = None,
        on_control_lines: Optional[Callable[[bool, bool], None]] = None,
        on_attach_changed: Optional[Callable[[bool], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.bind_host = bind_host
        self.bind_port = int(bind_port)
        self.busid = busid
        self.vid = vid
        self.pid = pid

        self._device_desc = build_device_descriptor(vid=vid, pid=pid)
        self._config_desc = build_configuration_descriptor()
        self._string_descs = {
            0: struct.pack("<BBH", 4, USB_DT_STRING, 0x0409),  # English (US)
            1: _encode_usb_string(manufacturer),
            2: _encode_usb_string(product),
            3: _encode_usb_string(serial_number),
        }

        self._on_tx_data = on_tx_data
        self._on_control_lines = on_control_lines
        self._on_attach_changed = on_attach_changed
        self._on_log = on_log

        self._stop_event = threading.Event()
        self._server_sock: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None

        # Active attached session state
        self._session_lock = threading.Lock()
        self._active_sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._rx_buf = bytearray()
        self._pending_bulk_in: Deque[PendingUrb] = deque()
        self._pending_int_in: Deque[PendingUrb] = deque()
        self._attached = False

        # CDC-ACM line coding state (default 115200 8N1)
        self._line_coding = struct.pack("<IBBB", 115200, 0, 0, 8)
        self._dtr = False
        self._rts = False
        self._configuration = 1
        self._carrier_online = False
        self._carrier_dirty = False

    @property
    def is_attached(self) -> bool:
        with self._session_lock:
            return self._attached

    @property
    def dtr_active(self) -> bool:
        return self._dtr

    @property
    def line_coding(self) -> Tuple[int, int, int, int]:
        return struct.unpack("<IBBB", self._line_coding)

    def start(self) -> int:
        """Bind and start listening on ``bind_host:bind_port``. Returns bound port."""
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.bind_host, self.bind_port))
        srv.listen(8)
        srv.settimeout(0.4)
        self.bind_port = srv.getsockname()[1]
        self._server_sock = srv

        self._accept_thread = threading.Thread(
            target=self._accept_loop, name="UsbIpAccept", daemon=True
        )
        self._accept_thread.start()
        self._log("INFO", f"USB/IP virtual CDC-ACM server listening on {self.bind_host}:{self.bind_port}")
        return self.bind_port

    def stop(self) -> None:
        """Stop listening and cleanly close any attached USB/IP client session."""
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None

        with self._session_lock:
            sock = self._active_sock
            self._active_sock = None
            self._attached = False
            self._pending_bulk_in.clear()
            self._pending_int_in.clear()
            self._rx_buf.clear()

        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

        if self._accept_thread and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=2.0)

    def push_rx_data(self, data: bytes) -> None:
        """Deliver bytes received from the Wi-Fi laser into the virtual COM port."""
        if not data:
            return
        to_send: list[Tuple[socket.socket, int, bytes]] = []
        with self._session_lock:
            if not self._attached or self._active_sock is None:
                return
            # Cap buffer at 256 KB so stalled host doesn't leak memory
            if len(self._rx_buf) > 262144:
                del self._rx_buf[: len(self._rx_buf) - 131072]
            self._rx_buf.extend(data)
            while self._pending_bulk_in and self._rx_buf:
                urb = self._pending_bulk_in.popleft()
                take = min(urb.max_len, len(self._rx_buf))
                chunk = bytes(self._rx_buf[:take])
                del self._rx_buf[:take]
                to_send.append((self._active_sock, urb.seqnum, chunk))

        for sock, seqnum, chunk in to_send:
            self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, chunk)

    def notify_carrier_state(self, connected: bool, force: bool = False) -> None:
        """Send a USB CDC SERIAL_STATE interrupt notification (DCD + DSR) on state change."""
        state_bits = 0x0003 if connected else 0x0000  # bRxCarrier | bTxCarrier
        payload = struct.pack("<BBHHHH", 0xA1, 0x20, 0x0000, 0x0000, 0x0002, state_bits)
        target: Optional[Tuple[socket.socket, int, bytes]] = None
        with self._session_lock:
            changed = force or (connected != self._carrier_online)
            self._carrier_online = connected
            if not changed:
                return
            if self._attached and self._active_sock is not None and self._pending_int_in:
                urb = self._pending_int_in.popleft()
                self._carrier_dirty = False
                target = (self._active_sock, urb.seqnum, payload[: urb.max_len])
            else:
                self._carrier_dirty = True
        if target is not None:
            self._send_ret_submit(*target)

    def _log(self, level: str, msg: str) -> None:
        if self._on_log:
            try:
                self._on_log(level, msg)
            except Exception:
                pass

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set() and self._server_sock is not None:
            try:
                client_sock, _addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle_client,
                args=(client_sock,),
                name="UsbIpClient",
                daemon=True,
            ).start()

    def _handle_client(self, sock: socket.socket) -> None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(5.0)
            hdr = _recv_exact(sock, 8)
            if not hdr:
                return
            version, code, _status = struct.unpack(">HHI", hdr)
            if version != USBIP_VERSION:
                self._log("WARN", f"Unexpected USB/IP version 0x{version:04x}")
                return

            if code == OP_REQ_DEVLIST:
                self._handle_devlist(sock)
                return

            if code == OP_REQ_IMPORT:
                busid_raw = _recv_exact(sock, 32)
                if not busid_raw:
                    return
                req_busid = busid_raw.split(b"\x00", 1)[0].decode("ascii", errors="ignore")
                if req_busid != self.busid:
                    # Return error status = 1
                    sock.sendall(struct.pack(">HHI", USBIP_VERSION, OP_REP_IMPORT, 1))
                    return
                self._handle_import_session(sock)
                return
        except OSError:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _handle_devlist(self, sock: socket.socket) -> None:
        with self._session_lock:
            n_devices = 0 if self._attached else 1
        reply = struct.pack(">HHII", USBIP_VERSION, OP_REP_DEVLIST, 0, n_devices)
        if n_devices == 1:
            reply += pack_usbip_device_info(self.busid, self.vid, self.pid)
            reply += pack_usbip_interfaces()
        sock.sendall(reply)

    def _handle_import_session(self, sock: socket.socket) -> None:
        with self._session_lock:
            if self._attached:
                sock.sendall(struct.pack(">HHI", USBIP_VERSION, OP_REP_IMPORT, 1))
                return
            self._active_sock = sock
            self._attached = True
            self._rx_buf.clear()
            self._pending_bulk_in.clear()
            self._pending_int_in.clear()

        # Send OP_REP_IMPORT (8 + 312 = 320 bytes)
        reply = struct.pack(">HHI", USBIP_VERSION, OP_REP_IMPORT, 0) + pack_usbip_device_info(
            self.busid, self.vid, self.pid
        )
        sock.sendall(reply)
        self._log("INFO", f"Windows attached virtual USB serial device (busid {self.busid}).")
        if self._on_attach_changed:
            try:
                self._on_attach_changed(True)
            except Exception:
                pass

        # Switch to URB loop
        sock.settimeout(None)
        try:
            while not self._stop_event.is_set():
                hdr = _recv_exact(sock, 48)
                if not hdr:
                    break
                command, seqnum, _devid, direction, ep = struct.unpack(">IIIII", hdr[:20])
                if command == USBIP_CMD_SUBMIT:
                    (
                        _transfer_flags,
                        transfer_buffer_length,
                        _start_frame,
                        _num_packets,
                        _interval,
                        setup,
                    ) = struct.unpack(">IIIII8s", hdr[20:48])
                    out_data = b""
                    if direction == USBIP_DIR_OUT and transfer_buffer_length > 0:
                        out_data = _recv_exact(sock, transfer_buffer_length)
                        if out_data is None:
                            break
                    self._handle_submit(
                        sock, seqnum, direction, ep, transfer_buffer_length, setup, out_data
                    )
                elif command == USBIP_CMD_UNLINK:
                    (unlink_seqnum,) = struct.unpack(">I", hdr[20:24])
                    self._handle_unlink(sock, seqnum, unlink_seqnum)
                else:
                    self._log("WARN", f"Unknown USB/IP command 0x{command:08x}")
                    break
        finally:
            with self._session_lock:
                if self._active_sock is sock:
                    self._active_sock = None
                    self._attached = False
                    self._pending_bulk_in.clear()
                    self._pending_int_in.clear()
                    self._rx_buf.clear()
            self._dtr = False
            self._rts = False
            self._log("INFO", "Virtual USB serial device detached.")
            if self._on_attach_changed:
                try:
                    self._on_attach_changed(False)
                except Exception:
                    pass

    def _send_ret_submit(
        self,
        sock: socket.socket,
        seqnum: int,
        status: int,
        in_data: bytes = b"",
        actual_length: Optional[int] = None,
    ) -> None:
        act_len = len(in_data) if actual_length is None else actual_length
        pkt = (
            struct.pack(
                ">IIIIIiiiii8s",
                USBIP_RET_SUBMIT,
                seqnum,
                0,
                0,
                0,
                status,
                act_len,
                0,
                0,
                0,
                b"\x00" * 8,
            )
            + in_data
        )
        with self._send_lock:
            try:
                sock.sendall(pkt)
            except OSError:
                pass

    def _send_ret_unlink(self, sock: socket.socket, seqnum: int, status: int) -> None:
        pkt = struct.pack(
            ">IIIIIi24s",
            USBIP_RET_UNLINK,
            seqnum,
            0,
            0,
            0,
            status,
            b"\x00" * 24,
        )
        with self._send_lock:
            try:
                sock.sendall(pkt)
            except OSError:
                pass

    def _handle_unlink(self, sock: socket.socket, seqnum: int, unlink_seqnum: int) -> None:
        found = False
        with self._session_lock:
            for q in (self._pending_bulk_in, self._pending_int_in):
                for item in list(q):
                    if item.seqnum == unlink_seqnum:
                        q.remove(item)
                        found = True
                        break
                if found:
                    break
        status = USBIP_STATUS_ECONNRESET if found else USBIP_STATUS_OK
        self._send_ret_unlink(sock, seqnum, status)

    def _handle_submit(
        self,
        sock: socket.socket,
        seqnum: int,
        direction: int,
        ep: int,
        transfer_buffer_length: int,
        setup: bytes,
        out_data: bytes,
    ) -> None:
        # Endpoint 0: USB Control Transfers (Enumeration + CDC-ACM Class Requests)
        if ep == 0:
            self._handle_ep0_control(sock, seqnum, direction, transfer_buffer_length, setup, out_data)
            return

        # Endpoint 1 IN: CDC Interrupt Notification pipe (only complete on state change!)
        if ep == (EP_INT_IN & 0x0F) and direction == USBIP_DIR_IN:
            immediate_state: Optional[bytes] = None
            with self._session_lock:
                if self._carrier_dirty:
                    state_bits = 0x0003 if self._carrier_online else 0x0000
                    payload = struct.pack("<BBHHHH", 0xA1, 0x20, 0x0000, 0x0000, 0x0002, state_bits)
                    immediate_state = payload[:transfer_buffer_length]
                    self._carrier_dirty = False
                else:
                    self._pending_int_in.append(PendingUrb(seqnum, transfer_buffer_length))
            if immediate_state is not None:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, immediate_state)
            return

        # Endpoint 2 OUT: Serial bytes from Host -> Wi-Fi Laser
        if ep == (EP_BULK_OUT & 0x0F) and direction == USBIP_DIR_OUT:
            if out_data and self._on_tx_data:
                try:
                    self._on_tx_data(out_data)
                except Exception:
                    pass
            self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=len(out_data))
            return

        # Endpoint 2 IN: Serial bytes from Wi-Fi Laser -> Host
        if ep == (EP_BULK_IN & 0x0F) and direction == USBIP_DIR_IN:
            immediate: Optional[bytes] = None
            with self._session_lock:
                if self._rx_buf:
                    take = min(transfer_buffer_length, len(self._rx_buf))
                    immediate = bytes(self._rx_buf[:take])
                    del self._rx_buf[:take]
                else:
                    self._pending_bulk_in.append(PendingUrb(seqnum, transfer_buffer_length))
            if immediate is not None:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, immediate)
            return

        # Unsupported endpoint -> STALL cleanly
        self._send_ret_submit(sock, seqnum, USBIP_STATUS_EPIPE, b"", actual_length=0)

    def _handle_ep0_control(
        self,
        sock: socket.socket,
        seqnum: int,
        direction: int,
        transfer_buffer_length: int,
        setup: bytes,
        out_data: bytes,
    ) -> None:
        bm_req_type, b_request, w_value, w_index, w_length = struct.unpack("<BBHHH", setup)
        req_type = (bm_req_type >> 5) & 0x03  # 0=Standard, 1=Class, 2=Vendor

        # Standard USB Device / Interface / Endpoint requests
        if req_type == 0:
            if b_request == USB_REQ_GET_DESCRIPTOR:
                desc_type = (w_value >> 8) & 0xFF
                desc_idx = w_value & 0xFF
                payload: Optional[bytes] = None
                if desc_type == USB_DT_DEVICE:
                    payload = self._device_desc
                elif desc_type == USB_DT_CONFIG:
                    payload = self._config_desc
                elif desc_type == USB_DT_STRING:
                    payload = self._string_descs.get(desc_idx)
                elif desc_type in (USB_DT_DEVICE_QUALIFIER, USB_DT_BOS):
                    # Full-Speed USB 2.0 device cleanly STALLs qualifier/BOS requests
                    self._send_ret_submit(sock, seqnum, USBIP_STATUS_EPIPE, b"", actual_length=0)
                    return

                if payload is not None:
                    max_n = min(w_length, transfer_buffer_length) if transfer_buffer_length else w_length
                    self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, payload[:max_n])
                    return
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_EPIPE, b"", actual_length=0)
                return

            if b_request == USB_REQ_SET_CONFIGURATION:
                self._configuration = w_value & 0xFF
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=0)
                return

            if b_request == USB_REQ_GET_CONFIGURATION:
                self._send_ret_submit(
                    sock, seqnum, USBIP_STATUS_OK, bytes([self._configuration])[:w_length]
                )
                return

            if b_request == USB_REQ_SET_INTERFACE:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=0)
                return

            if b_request == USB_REQ_GET_INTERFACE:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"\x00"[:w_length])
                return

            if b_request == USB_REQ_GET_STATUS:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"\x00\x00"[:w_length])
                return

            if b_request in (USB_REQ_CLEAR_FEATURE, USB_REQ_SET_FEATURE, USB_REQ_SET_ADDRESS):
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=0)
                return

        # CDC-ACM Class Requests
        if req_type == 1:
            if b_request == CDC_SET_LINE_CODING:
                if len(out_data) >= 7:
                    self._line_coding = out_data[:7]
                    baud, stop_bits, parity, data_bits = self.line_coding
                    self._log("INFO", f"Host configured COM port: {baud} baud ({data_bits}N{stop_bits + 1})")
                self._send_ret_submit(
                    sock, seqnum, USBIP_STATUS_OK, b"", actual_length=len(out_data)
                )
                return

            if b_request == CDC_GET_LINE_CODING:
                self._send_ret_submit(
                    sock, seqnum, USBIP_STATUS_OK, self._line_coding[:w_length]
                )
                return

            if b_request == CDC_SET_CONTROL_LINE_STATE:
                prev_dtr = self._dtr
                self._dtr = bool(w_value & 0x01)
                self._rts = bool(w_value & 0x02)
                if self._dtr and not prev_dtr:
                    # Fresh COM port open: clear stale pre-open RX leftovers if no read was active
                    with self._session_lock:
                        if not self._pending_bulk_in:
                            self._rx_buf.clear()
                    self._log(
                        "INFO",
                        f"Host software opened virtual COM port (DTR={int(self._dtr)}, RTS={int(self._rts)}).",
                    )
                elif not self._dtr and prev_dtr:
                    self._log("INFO", "Host software closed virtual COM port (DTR=0).")
                if self._on_control_lines:
                    try:
                        self._on_control_lines(self._dtr, self._rts)
                    except Exception:
                        pass
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=0)
                if self._dtr and not prev_dtr and self._carrier_online:
                    self.notify_carrier_state(True, force=True)
                return

            if b_request == CDC_SEND_BREAK:
                self._send_ret_submit(sock, seqnum, USBIP_STATUS_OK, b"", actual_length=0)
                return

        # Unknown request -> STALL cleanly
        self._send_ret_submit(sock, seqnum, USBIP_STATUS_EPIPE, b"", actual_length=0)
