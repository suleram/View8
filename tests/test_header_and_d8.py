import os
import stat
import tempfile
import unittest

from Parser.header import (
    decode_header,
    detect_and_print_version,
    find_version_info,
    parse_v8_version_tuple,
    read_header_from_file,
    v8_version_hashes,
)
from Parser.parse_v8cache import find_d8_binary


class TestHeaderAndD8(unittest.TestCase):
    def _make_modern(self, version_hash=0xDC338CFA, payload_len=128):
        return (
            (0xC0DE0689).to_bytes(4, "little")
            + version_hash.to_bytes(4, "little")
            + (100).to_bytes(4, "little")
            + (0x1C7C619B).to_bytes(4, "little")
            + (0x4BE86E94).to_bytes(4, "little")
            + payload_len.to_bytes(4, "little")
            + (0).to_bytes(4, "little")
            + b"\x00" * 4
            + b"\x00" * payload_len
        )

    def _make_legacy(self, version_hash=0x11223344, payload_len=64, checksum=0):
        return (
            (0xC0DE0100).to_bytes(4, "little")
            + version_hash.to_bytes(4, "little")
            + (50).to_bytes(4, "little")
            + (0x22334455).to_bytes(4, "little")
            + payload_len.to_bytes(4, "little")
            + checksum.to_bytes(4, "little")
            + b"\x00" * payload_len
        )

    def test_v8_version_hash_math(self):
        # Known real V8 13.6.233.17 hash (Node 24.x, 64-bit forward fold)
        self.assertIn(0xDC338CFA, v8_version_hashes(13, 6, 233, 17))
        # Tuple parsing handles Node/Electron suffixes and 3-part versions
        self.assertEqual(parse_v8_version_tuple("13.6.233.17-node.63"), (13, 6, 233, 17))
        self.assertEqual(parse_v8_version_tuple("12.4.254.20-electron.0"), (12, 4, 254, 20))
        self.assertEqual(parse_v8_version_tuple("11.8.172"), (11, 8, 172, 0))

    def test_decode_modern_header(self):
        h = decode_header(self._make_modern())
        self.assertEqual(h["layout"], "modern")
        self.assertEqual(h["header_size"], 32)
        self.assertEqual(h["payload_length"], 128)
        self.assertEqual(h["version_hash"], 0xDC338CFA)
        self.assertEqual(h["ro_snapshot_checksum"], 0x4BE86E94)
        self.assertEqual(h["trailing_bytes"], 0)

    def test_decode_legacy_not_misclassified_as_modern(self):
        # Even when legacy checksum == 0 (which is <= file_len - 32), exact
        # payload_length match must classify this as legacy, not modern.
        h = decode_header(self._make_legacy(payload_len=64, checksum=0))
        self.assertEqual(h["layout"], "legacy")
        self.assertEqual(h["header_size"], 24)
        self.assertEqual(h["payload_length"], 64)
        self.assertIsNone(h["ro_snapshot_checksum"])

    def test_rejects_invalid_magic(self):
        with self.assertRaises(ValueError):
            decode_header(b"\x00" * 64)

    def test_find_version_info_offline_exact_and_unknown(self):
        exact = find_version_info(decode_header(self._make_modern(0xDC338CFA)), online=False)
        self.assertEqual(exact["v8"], "13.6.233.17")
        self.assertEqual(exact["confidence"], "exact")

        unknown = find_version_info(decode_header(self._make_modern(0xDEADBEEF)), online=False)
        self.assertEqual(unknown["v8"], "Unknown")
        self.assertEqual(unknown["confidence"], "unknown")

    def test_read_and_detect_version_from_file(self):
        with tempfile.NamedTemporaryFile(suffix=".jsc", delete=False) as tf:
            tf.write(self._make_modern())
            path = tf.name
        try:
            h = read_header_from_file(path)
            self.assertEqual(h["layout"], "modern")
            self.assertTrue(detect_and_print_version(path, online=False))
        finally:
            os.unlink(path)

    def test_find_d8_binary_from_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_d8 = os.path.join(tmp, "d8-13.6")
            with open(fake_d8, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(fake_d8, os.stat(fake_d8).st_mode | stat.S_IXUSR)
            self.assertEqual(find_d8_binary(d8_dir=tmp), fake_d8)


if __name__ == "__main__":
    unittest.main()
