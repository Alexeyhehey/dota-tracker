"""Проверка подписи Ed25519: векторы RFC 8032 §7.1, отказы и сверка с пакетом cryptography (если он есть)."""
import os
import time
import unittest

from tracker import ed25519

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:  # пакет нужен только для сверки
    Ed25519PrivateKey = None

# RFC 8032 §7.1: (публичный ключ, сообщение, подпись) — TEST 1, TEST 2, TEST 3.
VECTORS = [
    ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46b"
     "d25bf5f0595bbe24655141438e7a100b"),
    ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c"
     "387b2eaeb4302aeeb00d291612bb0c00"),
    ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc659"
     "4a7c15e9716ed28dc027beceea1ec40a"),
]


def raw(vector):
    return tuple(bytes.fromhex(x) for x in vector)


class VerifyTest(unittest.TestCase):
    def test_rfc_vectors(self):
        for vector in VECTORS:
            key, message, signature = raw(vector)
            self.assertTrue(ed25519.verify(key, message, signature), vector[0])

    def test_any_changed_bit_is_rejected(self):
        key, message, signature = raw(VECTORS[2])
        for part, data in enumerate((key, message, signature)):
            for i in range(len(data) * 8):
                bad = bytearray(data)
                bad[i // 8] ^= 1 << (i % 8)
                args = [key, message, signature]
                args[part] = bytes(bad)
                self.assertFalse(ed25519.verify(*args), (part, i))

    def test_s_plus_group_order_is_rejected(self):
        key, message, signature = raw(VECTORS[1])
        s = int.from_bytes(signature[32:], "little") + ed25519.L
        self.assertFalse(ed25519.verify(key, message, signature[:32] + s.to_bytes(32, "little")))

    def test_bad_input_returns_false(self):
        key, message, signature = raw(VECTORS[0])
        big_y = (ed25519.P + 1).to_bytes(32, "little")  # y вне поля
        for args in ((key[:31], message, signature), (key, message, signature[:63]), (key, message, signature + b"\0"),
                     ("x" * 32, message, signature), (key, "текст", signature), (key, message, None),
                     (big_y, message, signature), (key, message, big_y + signature[32:]), (b"", b"", b"")):
            self.assertIs(ed25519.verify(*args), False, args)

    @unittest.skipUnless(Ed25519PrivateKey, "нет пакета cryptography")
    def test_matches_cryptography(self):
        for n in range(60):
            private = Ed25519PrivateKey.generate()
            key = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            message = os.urandom(n * 7)
            signature = private.sign(message)
            self.assertTrue(ed25519.verify(key, message, signature))
            self.assertFalse(ed25519.verify(key, message + b"x", signature))
            other = Ed25519PrivateKey.generate().sign(message)
            self.assertFalse(ed25519.verify(key, message, other))

    def test_fast_enough(self):
        key, message, signature = raw(VECTORS[0])
        t = time.perf_counter()
        ed25519.verify(key, message, signature)
        self.assertLess(time.perf_counter() - t, 1.0)  # проверка раз в несколько часов; с запасом на медленный ПК


if __name__ == "__main__":
    unittest.main()
