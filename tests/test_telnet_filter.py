"""Unit tests for the stateful Raw / Telnet IAC stream filter."""

import unittest

from lightbridge.telnet_filter import DO, DONT, IAC, SB, SE, WILL, WONT, TelnetStreamFilter


class TestTelnetStreamFilter(unittest.TestCase):
    def test_raw_mode_passthrough(self) -> None:
        filt = TelnetStreamFilter("raw")
        payload = bytes([IAC, WILL, 1]) + b"Grbl 1.1h\r\n"
        clean, reply = filt.process_from_laser(payload)
        self.assertEqual(clean, payload)
        self.assertEqual(reply, b"")
        self.assertEqual(filt.process_to_laser(b"\xffabc"), b"\xffabc")

    def test_telnet_strips_iac_and_replies_wont_dont(self) -> None:
        filt = TelnetStreamFilter("telnet")
        incoming = bytes([IAC, WILL, 1, IAC, DO, 3]) + b"<Idle|MPos:0,0,0>\r\nok\r\n"
        clean, reply = filt.process_from_laser(incoming)
        self.assertEqual(clean, b"<Idle|MPos:0,0,0>\r\nok\r\n")
        self.assertEqual(reply, bytes([IAC, DONT, 1, IAC, WONT, 3]))

    def test_split_across_chunks_and_subnegotiation(self) -> None:
        filt = TelnetStreamFilter("auto")
        # Split IAC DO 24 and IAC SB 24 ... IAC SE across tiny chunks
        stream = (
            b"ok\r\n"
            + bytes([IAC, DO, 24])
            + bytes([IAC, SB, 24, 1, IAC, SE])
            + b"Grbl 1.1h\r\n"
        )
        out = bytearray()
        replies = bytearray()
        for idx in range(0, len(stream), 2):
            c, r = filt.process_from_laser(stream[idx : idx + 2])
            out.extend(c)
            replies.extend(r)

        self.assertEqual(bytes(out), b"ok\r\nGrbl 1.1h\r\n")
        self.assertEqual(bytes(replies), bytes([IAC, WONT, 24]))
        self.assertTrue(filt.iac_detected)
        # Escapes outgoing 0xFF once Telnet IAC was detected
        self.assertEqual(filt.process_to_laser(b"A\xffB"), b"A\xff\xffB")

    def test_grbl_realtime_commands_untouched(self) -> None:
        filt = TelnetStreamFilter("auto")
        for rt in (b"?", b"!", b"~", b"\x18"):
            self.assertEqual(filt.process_to_laser(rt), rt)
            clean, reply = filt.process_from_laser(rt)
            self.assertEqual(clean, rt)
            self.assertEqual(reply, b"")


if __name__ == "__main__":
    unittest.main()
