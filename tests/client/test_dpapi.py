"""Хранение токена устройства под DPAPI. Настоящий вызов Windows; на других ОС тесты пропускаются."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from tracker import dpapi


@unittest.skipUnless(sys.platform == "win32", "DPAPI есть только в Windows")
class DpapiTest(unittest.TestCase):
    def test_round_trip_and_ciphertext_hides_secret(self):
        secret = b"token-" + os.urandom(24).hex().encode()
        blob = dpapi.protect(secret)
        self.assertNotIn(secret, blob)
        self.assertNotEqual(dpapi.protect(secret), blob)  # каждый раз новый блоб
        self.assertEqual(dpapi.unprotect(blob), secret)
        self.assertEqual(dpapi.unprotect(dpapi.protect(b"")), b"")

    def test_tampered_or_foreign_blob_is_rejected(self):
        blob = bytearray(dpapi.protect(b"secret"))
        blob[-1] ^= 1
        with self.assertRaises(OSError):
            dpapi.unprotect(bytes(blob))
        with self.assertRaises(OSError):
            dpapi.unprotect(b"not a blob")
        good = dpapi.protect(b"secret")
        with patch.object(dpapi, "ENTROPY", b"other purpose"):  # блоб, выпущенный для другой цели
            with self.assertRaises(OSError):
                dpapi.unprotect(good)

    def test_token_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "token.bin")
            self.assertIsNone(dpapi.load_token(path))
            dpapi.save_token(path, "токен-123")
            with open(path, "rb") as f:
                raw = f.read()
            self.assertNotIn("токен-123".encode(), raw)
            self.assertEqual(dpapi.load_token(path), "токен-123")
            self.assertFalse(os.path.exists(path + ".tmp"))
            with open(path, "wb") as f:
                f.write(raw[:-3])
            self.assertIsNone(dpapi.load_token(path))


class OtherPlatformTest(unittest.TestCase):
    def test_clear_error_outside_windows(self):
        with patch.object(dpapi.sys, "platform", "linux"):
            with self.assertRaises(OSError):
                dpapi.protect(b"x")
            self.assertIsNone(dpapi.load_token(os.path.join(tempfile.gettempdir(), "нет-такого-файла.bin")))


if __name__ == "__main__":
    unittest.main()
