"""Automated tests for WebSocket GRBL, xTool HTTP translator, and Creality Falcon probe."""

import base64
import hashlib
import http.server
import json
import socket
import struct
import threading
import time
import unittest
import urllib.parse

from lightbridge.network_scanner import probe_creality_falcon
from lightbridge.usbip_cdc_server import (
    OP_REQ_IMPORT,
    USBIP_DIR_IN,
    USBIP_DIR_OUT,
    USBIP_VERSION,
    UsbIpCdcServer,
)
from lightbridge.ws_client import (
    OPCODE_PING,
    OPCODE_PONG,
    OPCODE_TEXT,
    WS_MAGIC_GUID,
    WebSocketGrblClient,
    test_websocket_connection,
)
from lightbridge.xtool_client import XToolHttpClient, test_xtool_connection
from tests.test_usbip_cdc import _read_ret_submit, _recv_exact, _send_submit


def _ws_server_send(sock: socket.socket, opcode: int, payload: bytes) -> None:
    hdr = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        hdr.append(n)
    elif n < 65536:
        hdr.append(126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(127)
        hdr.extend(struct.pack("!Q", n))
    sock.sendall(bytes(hdr) + payload)


def _ws_server_recv(sock: socket.socket) -> tuple[int, bytes]:
    hdr = _recv_exact(sock, 2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv_exact(sock, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _recv_exact(sock, 8))
    mask = _recv_exact(sock, 4) if masked else b""
    raw = _recv_exact(sock, length) if length else b""
    if masked:
        raw = bytes(b ^ mask[i & 3] for i, b in enumerate(raw))
    return opcode, raw


class MockFluidNCWebSocketServer:
    """Simulates a FluidNC / MKS DLC32 / ESP3D WebSocket GRBL server on port 81."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(4)
        self._srv.settimeout(0.2)
        self.port = self._srv.getsockname()[1]
        self.received_lines: list[str] = []
        self.pong_received = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> int:
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._stop.set()
        try:
            self._srv.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(2.0)
        try:
            req = bytearray()
            while b"\r\n\r\n" not in req:
                c = conn.recv(1024)
                if not c:
                    return
                req.extend(c)
            key = ""
            for ln in req.decode("latin-1").splitlines():
                if ln.lower().startswith("sec-websocket-key:"):
                    key = ln.split(":", 1)[1].strip()
            accept = base64.b64encode(
                hashlib.sha1((key + WS_MAGIC_GUID).encode("ascii")).digest()
            ).decode("ascii")
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
            )
            # Emit ESP3D session metadata + Ping to test protocol handling
            _ws_server_send(conn, OPCODE_TEXT, b"CURRENT_ID:1")
            _ws_server_send(conn, OPCODE_PING, b"hb")

            line_buf = bytearray()
            while not self._stop.is_set():
                op, payload = _ws_server_recv(conn)
                if op == 8:
                    break
                if op == OPCODE_PONG:
                    self.pong_received.set()
                    continue
                for b in payload:
                    if b == ord("?"):
                        _ws_server_send(conn, OPCODE_TEXT, b"<Idle|MPos:0.000,0.000,0.000|FS:0,0>\r\n")
                    elif b in (ord("\r"), ord("\n")):
                        if line_buf:
                            ln = line_buf.decode("ascii", errors="ignore").strip()
                            line_buf.clear()
                            if ln:
                                self.received_lines.append(ln)
                                if ln == "$I":
                                    _ws_server_send(
                                        conn, OPCODE_TEXT, b"[VER:3.7:FluidNC_MKS_DLC32]\r\nok\r\n"
                                    )
                                else:
                                    _ws_server_send(conn, OPCODE_TEXT, b"ok\r\n")
                    else:
                        line_buf.append(b)
        except (OSError, EOFError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


class TestMultiBrandTransports(unittest.TestCase):
    def test_websocket_grbl_e2e_with_usbip(self) -> None:
        ws_srv = MockFluidNCWebSocketServer()
        ws_port = ws_srv.start()
        try:
            ok, msg = test_websocket_connection("127.0.0.1", ws_port, "/")
            self.assertTrue(ok, msg)
            self.assertIn("FluidNC_MKS_DLC32", msg)

            usbip = UsbIpCdcServer(bind_host="127.0.0.1", bind_port=0)
            client = WebSocketGrblClient(
                host="127.0.0.1",
                port=ws_port,
                path="/",
                on_rx_data=usbip.push_rx_data,
            )
            usbip._on_tx_data = client.send
            usbip_port = usbip.start()
            client.start()
            try:
                deadline = time.monotonic() + 3.0
                while not client.is_connected() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(client.is_connected())
                self.assertTrue(ws_srv.pong_received.wait(timeout=2.0))

                with socket.create_connection(("127.0.0.1", usbip_port), timeout=3.0) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.sendall(struct.pack(">HHI32s", USBIP_VERSION, OP_REQ_IMPORT, 0, b"1-1"))
                    _recv_exact(sock, 320)

                    seq = 10
                    rx_acc = bytearray()
                    ok_count = 0
                    for i in range(100):
                        cmd = f"G1 X{i}.0 Y1.0 S300\n".encode("ascii")
                        seq += 1
                        _send_submit(sock, seq, USBIP_DIR_OUT, 2, len(cmd), payload=cmd)
                        _, st, act, _ = _read_ret_submit(sock, False)
                        self.assertEqual((st, act), (0, len(cmd)))

                        seq += 1
                        _send_submit(sock, seq, USBIP_DIR_IN, 2, 1024)
                        _, st, _, chunk = _read_ret_submit(sock, True)
                        self.assertEqual(st, 0)
                        self.assertNotIn(b"CURRENT_ID", chunk)
                        rx_acc.extend(chunk)
                        while b"ok\r\n" in rx_acc:
                            idx = rx_acc.index(b"ok\r\n")
                            del rx_acc[: idx + 4]
                            ok_count += 1
                    self.assertEqual(ok_count, 100)
            finally:
                client.stop()
                usbip.stop()
        finally:
            ws_srv.stop()

    def test_xtool_http_translator_and_creality_probe(self) -> None:
        recorded_cmds: list[str] = []
        recorded_actions: list[str] = []

        class _MockHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if parsed.path == "/ping":
                    self._send_json({"result": "ok"})
                elif parsed.path == "/getmachinetype":
                    self._send_json({"type": "xTool D1 Pro"})
                elif parsed.path == "/progress":
                    self._send_json({"state": "IDLE", "progress": 0})
                elif parsed.path == "/cmd":
                    recorded_cmds.append(qs.get("cmd", [""])[0])
                    self._send_json({"result": "ok"})
                elif parsed.path == "/cnc/data":
                    recorded_actions.append(qs.get("action", [""])[0])
                    self._send_json({"result": "ok"})
                elif parsed.path == "/system/getSN":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"FALCON-A1-SN123456")
                else:
                    self.send_response(404)
                    self.end_headers()

            def _send_json(self, obj: dict) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            # 1. Verify Creality Falcon probe
            cr_ok, cr_msg = probe_creality_falcon("127.0.0.1", port)
            self.assertTrue(cr_ok)
            self.assertIn("FALCON-A1-SN123456", cr_msg)

            # 2. Verify xTool probe
            xt_ok, xt_msg = test_xtool_connection("127.0.0.1", port)
            self.assertTrue(xt_ok)
            self.assertIn("xTool D1 Pro", xt_msg)

            # 3. Verify live GRBL -> xTool HTTP command translation
            rx_buf = bytearray()
            rx_ev = threading.Event()

            def _on_rx(b: bytes) -> None:
                rx_buf.extend(b)
                if rx_buf.count(b"ok\r\n") >= 3 and b"Grbl 1.1h" in rx_buf:
                    rx_ev.set()

            client = XToolHttpClient("127.0.0.1", port, on_rx_data=_on_rx)
            client.start()
            try:
                deadline = time.monotonic() + 3.0
                while not client.is_connected() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(client.is_connected())

                client.send(b"?$I\nG0 X10 Y20\nG1 X30 S500\n!~\x18")
                self.assertTrue(rx_ev.wait(timeout=3.0), f"RX so far: {rx_buf!r}")
                self.assertIn(b"<Idle|MPos:0.000,0.000,0.000|FS:0,0>", rx_buf)
                self.assertIn(b"xTool D1 Pro", rx_buf)
                self.assertEqual(recorded_cmds, ["G0 X10 Y20", "G1 X30 S500"])
                self.assertEqual(recorded_actions, ["pause", "resume", "stop"])
            finally:
                client.stop()
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
