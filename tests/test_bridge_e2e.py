"""End-to-end streaming, discovery, and config persistence tests using MockGrblServer."""

import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from lightbridge.com_bridge import LaserWifiBridge
from lightbridge.config import AppConfig, LaserProfile, load_config, save_config
from lightbridge.network_scanner import probe_laser_endpoint
from lightbridge.tcp_client import LaserTcpClient, test_grbl_connection
from lightbridge.usbip_cdc_server import (
    OP_REQ_IMPORT,
    USBIP_DIR_IN,
    USBIP_DIR_OUT,
    USBIP_VERSION,
    UsbIpCdcServer,
)
from tests.mock_grbl_server import MockGrblServer
from tests.test_usbip_cdc import _read_ret_submit, _recv_exact, _send_submit


class TestEndToEndBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_laser = MockGrblServer(send_telnet_iac=True)
        self.laser_port = self.mock_laser.start()

    def tearDown(self) -> None:
        self.mock_laser.stop()

    def test_probe_and_grbl_test_helper(self) -> None:
        hit = probe_laser_endpoint("127.0.0.1", self.laser_port, timeout_s=1.0)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertTrue(hit.is_grbl)
        self.assertIn("Idle", hit.banner)

        ok, msg = test_grbl_connection("127.0.0.1", self.laser_port, protocol="auto")
        self.assertTrue(ok)
        self.assertIn("SCULPFUN_S9", msg)

    def test_high_speed_500_line_gcode_stream_through_usbip_and_tcp(self) -> None:
        usbip = UsbIpCdcServer(bind_host="127.0.0.1", bind_port=0)
        tcp = LaserTcpClient(
            host="127.0.0.1",
            port=self.laser_port,
            protocol="auto",
            on_rx_data=usbip.push_rx_data,
        )
        usbip._on_tx_data = tcp.send

        usbip_port = usbip.start()
        tcp.start()
        try:
            # Wait for TCP bridge to connect to mock laser
            deadline = time.monotonic() + 3.0
            while not tcp.is_connected() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(tcp.is_connected())

            with socket.create_connection(("127.0.0.1", usbip_port), timeout=3.0) as sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.sendall(struct.pack(">HHI32s", USBIP_VERSION, OP_REQ_IMPORT, 0, b"1-1"))
                _recv_exact(sock, 320)

                # Stream 500 G-code moves like an engraving job
                seq = 100
                total_ok = 0
                rx_acc = bytearray()
                num_lines = 500

                for i in range(num_lines):
                    gcode = f"G1 X{i * 0.2:.2f} Y{(i % 20) * 0.5:.2f} S500 F3000\n".encode("ascii")
                    seq += 1
                    _send_submit(sock, seq, USBIP_DIR_OUT, 2, len(gcode), payload=gcode)
                    _, st, act, _ = _read_ret_submit(sock, False)
                    self.assertEqual((st, act), (0, len(gcode)))

                    # Read back 'ok\r\n'
                    seq += 1
                    _send_submit(sock, seq, USBIP_DIR_IN, 2, 1024)
                    _, st, _, chunk = _read_ret_submit(sock, True)
                    self.assertEqual(st, 0)
                    # Ensure Telnet IAC bytes were cleanly stripped and never leaked to host app
                    self.assertNotIn(0xFF, chunk)
                    rx_acc.extend(chunk)
                    while b"ok\r\n" in rx_acc:
                        idx = rx_acc.index(b"ok\r\n")
                        del rx_acc[: idx + 4]
                        total_ok += 1

                self.assertEqual(total_ok, num_lines)
                self.assertEqual(len(self.mock_laser.received_lines), num_lines)
                stats = tcp.get_stats()
                self.assertGreater(stats.tx_bytes, 10000)
                self.assertGreaterEqual(stats.rx_bytes, num_lines * 4)
        finally:
            tcp.stop()
            usbip.stop()

    def test_tx_preserved_while_connecting(self) -> None:
        # Queue a command immediately on start() before TCP finishes connecting — must not be dropped
        rx_buf = bytearray()
        rx_done = threading.Event()

        def _on_rx(b: bytes) -> None:
            rx_buf.extend(b)
            if b"ok\r\n" in rx_buf:
                rx_done.set()

        tcp = LaserTcpClient("127.0.0.1", self.laser_port, protocol="auto", on_rx_data=_on_rx)
        tcp.start()
        try:
            tcp.send(b"G0 X5\n")
            self.assertTrue(rx_done.wait(timeout=3.0), f"Command dropped! rx={rx_buf!r}")
            self.assertIn("G0 X5", self.mock_laser.received_lines)
        finally:
            tcp.stop()

    def test_empty_line_ok_guard_ts1_vs_standard_grbl(self) -> None:
        # Case 1: Sculpfun TS1 behavior — replies '<Idle|...>' to '?\n' and ignores '\n' (no ok)
        delivered = bytearray()
        bridge = LaserWifiBridge(LaserProfile(host="127.0.0.1", port=8080))
        bridge._running = True
        bridge._tcp_connected = True
        bridge._deliver_to_host = lambda d: delivered.extend(d)  # type: ignore[method-assign]
        try:
            bridge._handle_host_tx(b"?\n")
            bridge._handle_laser_rx(b"<Idle|WPos:0.000,0.000,0.000|FS:0,0>\r\n")
            time.sleep(0.32)
            self.assertEqual(delivered.count(b"ok\r\n"), 1)

            # Case 2: Standard GRBL — DOES reply 'ok\r\n' to '?\n' -> must NOT double-send 'ok'
            delivered.clear()
            bridge._handle_host_tx(b"?\n")
            bridge._handle_laser_rx(b"<Idle|MPos:0.000,0.000,0.000|FS:0,0>\r\nok\r\n")
            time.sleep(0.32)
            self.assertEqual(delivered.count(b"ok\r\n"), 1)

            # Case 3: Real G-code command ('G1 X10\n') must NEVER synthesize fake 'ok'
            delivered.clear()
            bridge._handle_host_tx(b"G1 X10\n")
            time.sleep(0.32)
            self.assertEqual(bytes(delivered), b"")

            # Case 4: Bare '?' (no newline) must NEVER synthesize 'ok'
            delivered.clear()
            bridge._handle_host_tx(b"?")
            bridge._handle_laser_rx(b"<Idle|WPos:0.000,0.000,0.000|FS:0,0>\r\n")
            time.sleep(0.32)
            self.assertEqual(delivered.count(b"ok\r\n"), 0)
        finally:
            bridge._cancel_empty_ok_guard()

    def test_continuous_framing_sync_holds_closing_g90_until_idle(self) -> None:
        """Exact Sculpfun TS1 Continuous Framing sequence (buffered + synchronous)."""
        sent_normal: list[bytes] = []
        sent_rt: list[bytes] = []
        delivered = bytearray()

        class _FakeTransport:
            def send(self, d: bytes) -> None:
                sent_normal.append(d)

            def send_realtime(self, d: bytes) -> None:
                sent_rt.append(d)

        bridge = LaserWifiBridge(LaserProfile(host="127.0.0.1", port=8080, sync_frame_loops=True))
        bridge.FRAME_SYNC_INITIAL_DELAY_S = 0.03
        bridge.FRAME_SYNC_POLL_INTERVAL_S = 0.03
        bridge.FRAME_SYNC_NO_REPLY_TIMEOUT_S = 0.25
        bridge._running = True
        bridge._tcp_connected = True
        bridge._transport = _FakeTransport()
        bridge._deliver_to_host = lambda d: delivered.extend(d)  # type: ignore[method-assign]

        try:
            # Send full 7-line buffered frame pass (exact sequence from Sculpfun TS1 log)
            frame_pass = (
                b"G00 G17 G40 G21 G54\n"
                b"G90\n"
                b"G1 X107Y469S0F6000\n"
                b"G1 Y365\n"
                b"G1 X253\n"
                b"G1 Y469\n"
                b"G90\n"
            )
            bridge._handle_host_tx(frame_pass)

            # All 4 motion lines must be forwarded immediately; closing G90 must be held!
            forwarded = b"".join(sent_normal)
            self.assertIn(b"G1 X107Y469S0F6000\n", forwarded)
            self.assertIn(b"G1 Y469\n", forwarded)
            self.assertEqual(forwarded.count(b"G90\n"), 1)  # Opening G90 only
            self.assertTrue(bridge._frame_sync_holding)

            # Wait for internal '?' poll
            deadline = time.monotonic() + 0.5
            while b"?" not in sent_rt and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIn(b"?", sent_rt)

            # Controller replies ok for moves + <Run|...> to internal poll -> still held, <Run> suppressed
            bridge._handle_laser_rx(b"ok\r\n<Run|WPos:247.375,469.000,0.000|FS:6000,0>\r\n")
            self.assertTrue(bridge._frame_sync_holding)
            self.assertIn(b"ok\r\n", delivered)
            self.assertNotIn(b"<Run|", delivered)

            # Controller finishes physical frame and replies <Idle|...> -> closing G90 released!
            bridge._handle_laser_rx(b"<Idle|WPos:253.000,469.000,0.000|FS:0,0>\r\n")
            self.assertFalse(bridge._frame_sync_holding)
            self.assertEqual(b"".join(sent_normal).count(b"G90\n"), 2)
        finally:
            bridge._abort_frame_sync(discard_held=True)
            bridge._cancel_empty_ok_guard()

    def test_continuous_framing_sync_bypassed_for_jobs_and_aborted_on_ctrl_x(self) -> None:
        sent_normal: list[bytes] = []
        sent_rt: list[bytes] = []

        class _FakeTransport:
            def send(self, d: bytes) -> None:
                sent_normal.append(d)

            def send_realtime(self, d: bytes) -> None:
                sent_rt.append(d)

        bridge = LaserWifiBridge(LaserProfile(host="127.0.0.1", port=8080, sync_frame_loops=True))
        bridge.FRAME_SYNC_INITIAL_DELAY_S = 0.03
        bridge.FRAME_SYNC_POLL_INTERVAL_S = 0.03
        bridge._running = True
        bridge._tcp_connected = True
        bridge._transport = _FakeTransport()

        try:
            # 1. Normal job ending with G90 + M2 in same chunk must NEVER be held
            job = b"G00 G17 G40 G21 G54\nG90\nG1 X50 Y50 S500 F3000\nM5\nG90\nM2\n"
            bridge._handle_host_tx(job)
            self.assertFalse(bridge._frame_sync_holding)
            self.assertEqual(b"".join(sent_normal), job)

            # 2. Large engraving job (>120 motion lines) must NEVER hold a mid-job G90
            sent_normal.clear()
            big_job = [b"G00 G17 G40 G21 G54\n", b"G90\n", b"G91\n"]
            big_job.extend(f"G1 X1 S500\n".encode() for _ in range(130))
            big_job.append(b"G90\n")
            bridge._handle_host_tx(b"".join(big_job))
            self.assertFalse(bridge._frame_sync_holding)

            # 3. Ctrl-X (0x18) while holding a frame pass must immediately abort and flush
            sent_normal.clear()
            sent_rt.clear()
            bridge._handle_host_tx(b"G00 G17 G40 G21 G54\nG90\nG1 X10 Y10 S0 F6000\nG90\n")
            self.assertTrue(bridge._frame_sync_holding)
            bridge._handle_host_tx(b"\x18")
            self.assertFalse(bridge._frame_sync_holding)
            self.assertIn(b"\x18", sent_rt)
            # Held closing G90 was discarded, never sent after Ctrl-X
            self.assertEqual(b"".join(sent_normal).count(b"G90\n"), 1)
        finally:
            bridge._abort_frame_sync(discard_held=True)
            bridge._cancel_empty_ok_guard()

    def test_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = AppConfig(
                profiles=[
                    LaserProfile(name="Sculpfun S9", host="192.168.1.77", port=23, protocol="raw"),
                    LaserProfile(name="K40 Workshop", host="192.168.1.88", port=8080, protocol="telnet"),
                ],
                active_profile_index=1,
                show_console=True,
            )
            save_config(cfg, path)
            loaded = load_config(path)
            self.assertEqual(len(loaded.profiles), 2)
            self.assertEqual(loaded.active_profile().name, "K40 Workshop")
            self.assertEqual(loaded.active_profile().port, 8080)
            self.assertTrue(loaded.show_console)


if __name__ == "__main__":
    unittest.main()
