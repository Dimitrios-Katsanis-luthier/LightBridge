"""Wire-level USB/IP v1.1.1 CDC-ACM protocol & URB tests."""

import socket
import struct
import threading
import time
import unittest

from lightbridge.usbip_cdc_server import (
    CDC_GET_LINE_CODING,
    CDC_SET_CONTROL_LINE_STATE,
    CDC_SET_LINE_CODING,
    OP_REP_DEVLIST,
    OP_REP_IMPORT,
    OP_REQ_DEVLIST,
    OP_REQ_IMPORT,
    USB_DT_CONFIG,
    USB_DT_DEVICE,
    USB_DT_STRING,
    USB_REQ_GET_DESCRIPTOR,
    USB_REQ_SET_CONFIGURATION,
    USBIP_CMD_SUBMIT,
    USBIP_CMD_UNLINK,
    USBIP_DIR_IN,
    USBIP_DIR_OUT,
    USBIP_RET_SUBMIT,
    USBIP_RET_UNLINK,
    USBIP_STATUS_ECONNRESET,
    USBIP_STATUS_OK,
    USBIP_VERSION,
    UsbIpCdcServer,
)
from lightbridge.version import VIRTUAL_USB_PID, VIRTUAL_USB_VID


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Socket closed early")
        buf.extend(chunk)
    return bytes(buf)


def _send_submit(
    sock: socket.socket,
    seqnum: int,
    direction: int,
    ep: int,
    buf_len: int,
    setup: bytes = b"\x00" * 8,
    payload: bytes = b"",
) -> None:
    hdr = struct.pack(
        ">IIIIIIIIII8s",
        USBIP_CMD_SUBMIT,
        seqnum,
        0x00010001,
        direction,
        ep,
        0,
        buf_len,
        0,
        0,
        0,
        setup,
    )
    sock.sendall(hdr + payload)


def _read_ret_submit(sock: socket.socket, expect_in: bool) -> tuple[int, int, int, bytes]:
    hdr = _recv_exact(sock, 48)
    cmd, seqnum, _, _, _ = struct.unpack(">IIIII", hdr[:20])
    assert cmd == USBIP_RET_SUBMIT, f"Expected RET_SUBMIT, got {cmd}"
    status, actual_len, _, _, _ = struct.unpack(">iiiii", hdr[20:40])
    data = _recv_exact(sock, actual_len) if (expect_in and actual_len > 0) else b""
    return seqnum, status, actual_len, data


class TestUsbIpCdcServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tx_received = bytearray()
        self.control_events: list[tuple[bool, bool]] = []
        self.server = UsbIpCdcServer(
            bind_host="127.0.0.1",
            bind_port=0,
            on_tx_data=lambda b: self.tx_received.extend(b),
            on_control_lines=lambda dtr, rts: self.control_events.append((dtr, rts)),
        )
        self.port = self.server.start()

    def tearDown(self) -> None:
        self.server.stop()

    def test_devlist_exact_wire_format(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=2.0) as sock:
            sock.sendall(struct.pack(">HHI", USBIP_VERSION, OP_REQ_DEVLIST, 0))
            hdr = _recv_exact(sock, 12)
            ver, code, status, ndevs = struct.unpack(">HHII", hdr)
            self.assertEqual((ver, code, status, ndevs), (USBIP_VERSION, OP_REP_DEVLIST, 0, 1))
            dev_info = _recv_exact(sock, 312)
            intfs = _recv_exact(sock, 8)
            busid = dev_info[256:288].split(b"\x00", 1)[0].decode("ascii")
            vid, pid = struct.unpack(">HH", dev_info[300:304])
            self.assertEqual(busid, "1-1")
            self.assertEqual(vid, VIRTUAL_USB_VID)
            self.assertEqual(pid, VIRTUAL_USB_PID)
            # Interface 0: CDC ACM (02/02/01), Interface 1: CDC Data (0A/00/00)
            self.assertEqual(intfs, bytes([0x02, 0x02, 0x01, 0x00, 0x0A, 0x00, 0x00, 0x00]))

    def test_import_enumeration_cdc_bulk_and_unlink(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=2.0) as sock:
            # 1. OP_REQ_IMPORT
            sock.sendall(struct.pack(">HHI32s", USBIP_VERSION, OP_REQ_IMPORT, 0, b"1-1"))
            rep = _recv_exact(sock, 320)
            ver, code, status = struct.unpack(">HHI", rep[:8])
            self.assertEqual((ver, code, status), (USBIP_VERSION, OP_REP_IMPORT, 0))

            # 2. GET_DESCRIPTOR (Device)
            setup = struct.pack("<BBHHH", 0x80, USB_REQ_GET_DESCRIPTOR, USB_DT_DEVICE << 8, 0, 18)
            _send_submit(sock, 1, USBIP_DIR_IN, 0, 18, setup)
            seq, st, act, dev_desc = _read_ret_submit(sock, True)
            self.assertEqual((seq, st, act), (1, USBIP_STATUS_OK, 18))
            self.assertEqual(dev_desc[4], 0x02)  # bDeviceClass = CDC
            self.assertEqual(dev_desc[5], 0x02)  # bDeviceSubClass = ACM

            # 3. GET_DESCRIPTOR (Config)
            setup = struct.pack("<BBHHH", 0x80, USB_REQ_GET_DESCRIPTOR, USB_DT_CONFIG << 8, 0, 255)
            _send_submit(sock, 2, USBIP_DIR_IN, 0, 255, setup)
            seq, st, act, cfg_desc = _read_ret_submit(sock, True)
            self.assertEqual((seq, st, act), (2, USBIP_STATUS_OK, 67))
            self.assertEqual(struct.unpack("<H", cfg_desc[2:4])[0], 67)

            # 4. GET_DESCRIPTOR (String 2 = Product)
            setup = struct.pack("<BBHHH", 0x80, USB_REQ_GET_DESCRIPTOR, (USB_DT_STRING << 8) | 2, 0x0409, 128)
            _send_submit(sock, 3, USBIP_DIR_IN, 0, 128, setup)
            seq, st, act, str_desc = _read_ret_submit(sock, True)
            self.assertEqual(st, USBIP_STATUS_OK)
            self.assertIn("LightBridge", str_desc[2:].decode("utf-16-le"))

            # 5. SET_CONFIGURATION(1)
            setup = struct.pack("<BBHHH", 0x00, USB_REQ_SET_CONFIGURATION, 1, 0, 0)
            _send_submit(sock, 4, USBIP_DIR_OUT, 0, 0, setup)
            seq, st, act, _ = _read_ret_submit(sock, False)
            self.assertEqual((seq, st), (4, USBIP_STATUS_OK))

            # 6. SET_LINE_CODING (250000 8N1) + GET_LINE_CODING roundtrip
            coding = struct.pack("<IBBB", 250000, 0, 0, 8)
            setup = struct.pack("<BBHHH", 0x21, CDC_SET_LINE_CODING, 0, 0, 7)
            _send_submit(sock, 5, USBIP_DIR_OUT, 0, 7, setup, coding)
            seq, st, act, _ = _read_ret_submit(sock, False)
            self.assertEqual((seq, st, act), (5, USBIP_STATUS_OK, 7))

            setup = struct.pack("<BBHHH", 0xA1, CDC_GET_LINE_CODING, 0, 0, 7)
            _send_submit(sock, 6, USBIP_DIR_IN, 0, 7, setup)
            seq, st, act, got_coding = _read_ret_submit(sock, True)
            self.assertEqual(got_coding, coding)

            # 7. SET_CONTROL_LINE_STATE (DTR=1, RTS=1)
            setup = struct.pack("<BBHHH", 0x21, CDC_SET_CONTROL_LINE_STATE, 0x0003, 0, 0)
            _send_submit(sock, 7, USBIP_DIR_OUT, 0, 0, setup)
            seq, st, act, _ = _read_ret_submit(sock, False)
            self.assertEqual((seq, st), (7, USBIP_STATUS_OK))
            self.assertEqual(self.control_events[-1], (True, True))

            # 8. Bulk OUT (Host -> Laser)
            _send_submit(sock, 8, USBIP_DIR_OUT, 2, 7, payload=b"G0 X10\n")
            seq, st, act, _ = _read_ret_submit(sock, False)
            self.assertEqual((seq, st, act), (8, USBIP_STATUS_OK, 7))
            self.assertEqual(bytes(self.tx_received), b"G0 X10\n")

            # 9. Parked Bulk IN completes immediately when laser RX arrives
            _send_submit(sock, 9, USBIP_DIR_IN, 2, 4096)

            def _push_later() -> None:
                time.sleep(0.05)
                self.server.push_rx_data(b"ok\r\n")

            threading.Thread(target=_push_later, daemon=True).start()
            seq, st, act, rx_data = _read_ret_submit(sock, True)
            self.assertEqual((seq, st, act, rx_data), (9, USBIP_STATUS_OK, 4, b"ok\r\n"))

            # 10. Parked Bulk IN cancelled cleanly via USBIP_CMD_UNLINK
            _send_submit(sock, 10, USBIP_DIR_IN, 2, 4096)
            time.sleep(0.03)
            unlink_pkt = struct.pack(">IIIIII24s", USBIP_CMD_UNLINK, 11, 0x00010001, 0, 0, 10, b"\x00" * 24)
            sock.sendall(unlink_pkt)
            ret_u = _recv_exact(sock, 48)
            u_cmd, u_seq, _, _, _ = struct.unpack(">IIIII", ret_u[:20])
            (u_status,) = struct.unpack(">i", ret_u[20:24])
            self.assertEqual((u_cmd, u_seq, u_status), (USBIP_RET_UNLINK, 11, USBIP_STATUS_ECONNRESET))

            # 11. Carrier state queued before Interrupt IN arrives once, then 2nd EP 1 IN parks cleanly
            self.server.notify_carrier_state(True)
            _send_submit(sock, 12, USBIP_DIR_IN, 1, 16)
            seq, st, act, notif = _read_ret_submit(sock, True)
            self.assertEqual((seq, st, act), (12, USBIP_STATUS_OK, 10))
            self.assertEqual(notif[8:10], b"\x03\x00")  # DCD | DSR asserted

            # 2nd EP 1 IN must park (not loop!) until explicitly unlinked
            _send_submit(sock, 13, USBIP_DIR_IN, 1, 16)
            time.sleep(0.03)
            unlink_pkt = struct.pack(">IIIIII24s", USBIP_CMD_UNLINK, 14, 0x00010001, 0, 0, 13, b"\x00" * 24)
            sock.sendall(unlink_pkt)
            ret_u2 = _recv_exact(sock, 48)
            u_cmd, u_seq, _, _, _ = struct.unpack(">IIIII", ret_u2[:20])
            (u_status,) = struct.unpack(">i", ret_u2[20:24])
            self.assertEqual((u_cmd, u_seq, u_status), (USBIP_RET_UNLINK, 14, USBIP_STATUS_ECONNRESET))


if __name__ == "__main__":
    unittest.main()
