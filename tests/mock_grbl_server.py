"""Mock GRBL 1.1h Wi-Fi TCP/Telnet laser server for hardware-free testing."""

from __future__ import annotations

import socket
import threading
from typing import Optional


class MockGrblServer:
    """Simulates an ESP8266-SerialTelnet / FluidNC bridge attached to a Sculpfun S9."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, send_telnet_iac: bool = False) -> None:
        self.host = host
        self.port = port
        self.send_telnet_iac = send_telnet_iac
        self._stop = threading.Event()
        self._srv: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self.received_lines: list[str] = []
        self.reset_count = 0

    def start(self) -> int:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(4)
        srv.settimeout(0.2)
        self.port = srv.getsockname()[1]
        self._srv = srv
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._stop.set()
        if self._srv is not None:
            try:
                self._srv.close()
            except OSError:
                pass
            self._srv = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._srv is not None:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(0.25)
        try:
            if self.send_telnet_iac:
                # Emit typical Telnet negotiation preamble (IAC WILL ECHO, IAC DO SGA)
                conn.sendall(b"\xff\xfb\x01\xff\xfd\x03")

            line_buf = bytearray()
            while not self._stop.is_set():
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break

                # Strip client Telnet IAC replies if present
                i = 0
                while i < len(data):
                    b = data[i]
                    if b == 0xFF and i + 2 < len(data) and data[i + 1] in (0xFB, 0xFC, 0xFD, 0xFE):
                        i += 3
                        continue
                    if b == 0x18:  # GRBL Ctrl-X soft reset
                        self.reset_count += 1
                        conn.sendall(b"\r\nGrbl 1.1h ['$' for help]\r\n")
                    elif b == ord("?"):
                        conn.sendall(b"<Idle|MPos:0.000,0.000,0.000|FS:0,0>\r\n")
                    elif b in (ord("\r"), ord("\n")):
                        if line_buf:
                            line = line_buf.decode("ascii", errors="ignore").strip()
                            line_buf.clear()
                            if line:
                                self.received_lines.append(line)
                                if line == "$I":
                                    conn.sendall(b"[VER:1.1h.20190825:SCULPFUN_S9]\r\n[OPT:V,15,128]\r\nok\r\n")
                                else:
                                    conn.sendall(b"ok\r\n")
                    else:
                        line_buf.append(b)
                    i += 1
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
