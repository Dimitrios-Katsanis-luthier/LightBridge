"""Stateful Raw TCP / Telnet IAC filter for GRBL serial-over-WiFi bridges.

Many ESP8266/ESP32 Wi-Fi serial bridges behave in one of two ways:
- Transparent Raw TCP (e.g., arkypita/ESP8266-SerialTelnet, USR-WIFI232, raw port 23/8899):
  all bytes are raw UART bytes passed straight through.
- Telnet (RFC 854, e.g., esp-link, FluidNC telnet, ser2net telnet):
  may emit 0xFF (IAC) negotiation sequences (WILL/WONT/DO/DONT + option byte,
  or SB ... IAC SE subnegotiations). If those binary bytes reach the host app,
  they can corrupt GRBL responses.

This filter supports:
- ``raw``:    Zero modification in either direction.
- ``telnet``: Strips incoming Telnet IAC sequences (generating polite WONT/DONT
              replies so the server stops negotiating) and escapes outgoing 0xFF
              as 0xFF 0xFF.
- ``auto``:   Transparently forwards normal ASCII/GRBL bytes; if incoming Telnet
              IAC command bytes (0xFF followed by 240..255) are seen, cleanly
              strips them and replies WONT/DONT without ever touching normal
              GRBL traffic (including real-time commands like 0x18, ?, !, ~).
"""

from __future__ import annotations

from typing import Tuple

IAC = 255  # 0xFF Interpret As Command
DONT = 254  # 0xFE
DO = 253  # 0xFD
WONT = 252  # 0xFC
WILL = 251  # 0xFB
SB = 250  # 0xFA Subnegotiation Begin
SE = 240  # 0xF0 Subnegotiation End
NOP = 241


class TelnetStreamFilter:
    """Stateful stream filter handling chunk boundaries cleanly."""

    _STATE_DATA = 0
    _STATE_IAC = 1
    _STATE_OPT = 2
    _STATE_SB = 3
    _STATE_SB_IAC = 4

    def __init__(self, mode: str = "auto") -> None:
        self.mode = mode if mode in ("auto", "raw", "telnet") else "auto"
        self._state = self._STATE_DATA
        self._pending_cmd = 0
        self.iac_detected = False

    def reset(self) -> None:
        self._state = self._STATE_DATA
        self._pending_cmd = 0
        self.iac_detected = False

    def process_from_laser(self, data: bytes) -> Tuple[bytes, bytes]:
        """Filter bytes received from the Wi-Fi laser.

        Returns ``(clean_serial_bytes, telnet_reply_bytes_to_send_back)``.
        """
        if not data or self.mode == "raw":
            return data, b""

        # Fast path when in DATA state and no 0xFF byte is present (99.99% of GRBL traffic)
        if self._state == self._STATE_DATA and IAC not in data:
            return data, b""

        out = bytearray()
        reply = bytearray()

        for b in data:
            if self._state == self._STATE_DATA:
                if b == IAC:
                    self._state = self._STATE_IAC
                else:
                    out.append(b)
            elif self._state == self._STATE_IAC:
                if b == IAC:
                    # Escaped literal 0xFF
                    out.append(IAC)
                    self._state = self._STATE_DATA
                elif b in (WILL, WONT, DO, DONT):
                    self.iac_detected = True
                    self._pending_cmd = b
                    self._state = self._STATE_OPT
                elif b == SB:
                    self.iac_detected = True
                    self._state = self._STATE_SB
                elif 240 <= b <= 249:
                    # 2-byte Telnet command (NOP, BRK, IP, AO, AYT, EC, EL, GA, etc.)
                    self.iac_detected = True
                    self._state = self._STATE_DATA
                else:
                    # Not a valid Telnet command; in auto mode, pass through safely
                    if self.mode == "auto":
                        out.append(IAC)
                        out.append(b)
                    self._state = self._STATE_DATA
            elif self._state == self._STATE_OPT:
                opt = b
                # Politely decline Telnet options so the bridge stays in raw mode
                if self._pending_cmd == DO:
                    reply.extend((IAC, WONT, opt))
                elif self._pending_cmd == WILL:
                    reply.extend((IAC, DONT, opt))
                self._state = self._STATE_DATA
            elif self._state == self._STATE_SB:
                if b == IAC:
                    self._state = self._STATE_SB_IAC
            elif self._state == self._STATE_SB_IAC:
                if b == SE:
                    self._state = self._STATE_DATA
                elif b != IAC:
                    self._state = self._STATE_SB

        return bytes(out), bytes(reply)

    def process_to_laser(self, data: bytes) -> bytes:
        """Transform outgoing bytes from host software to the Wi-Fi laser."""
        if not data:
            return b""
        if self.mode == "telnet" or (self.mode == "auto" and self.iac_detected):
            if IAC in data:
                return data.replace(b"\xff", b"\xff\xff")
        return data
