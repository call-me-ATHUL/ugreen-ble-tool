import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ugreen_ble as u  # noqa: E402


class TestCodec(unittest.TestCase):
    def test_hexdump(self):
        self.assertEqual(u.hexdump(b"Version1.0"),
                         "56 65 72 73 69 6f 6e 31 2e 30")

    def test_ascii_preview(self):
        self.assertEqual(u.ascii_preview(b"AB\x00C\xff"), "AB.C.")

    def test_decode_hex_prefix(self):
        self.assertEqual(u.decode_payload("hex:56 65"), b"Ve")

    def test_decode_0x_forms(self):
        self.assertEqual(u.decode_payload("0x56 0x65"), b"Ve")
        self.assertEqual(u.decode_payload("0x56,0x65"), b"Ve")

    def test_decode_text(self):
        self.assertEqual(u.decode_payload("Version1.0"), b"Version1.0")

    def test_aliases_cover_observed_chars(self):
        self.assertTrue(u.ALIASES["vendor-info"].startswith("00000003"))
        self.assertEqual(len(u.ALIASES["dfu-ctrl"]), 36)
        self.assertEqual(len(u.ALIASES["dfu-pkt"]), 36)


if __name__ == "__main__":
    unittest.main()
