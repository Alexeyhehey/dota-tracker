import base64
import copy
import json
import unittest
from datetime import datetime, timezone

from tracker import release

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()
CH = {"version": "0.5.0", "sha256": "a" * 64, "size": 1000, "urls": ["https://x.test/a.zip"],
      "rollout": 100, "min_version": "0.1.0"}
MAN = {"schema": 1, "seq": 5, "issued": "2026-12-10T12:00:00Z", "expires": "2027-01-09T00:00:00Z",
       "channels": {"stable": CH}, "flags": {"capture": True}}
STATE = {"install_id": "inst-1", "max_seq": 5, "bad": []}
TARGET = {k: CH[k] for k in ("version", "sha256", "size", "urls")}


def man(**kw):
    m = copy.deepcopy(MAN)
    m.update(kw)
    return m


def chan(**kw):
    return man(channels={"stable": {**CH, **kw}})


class DecideTest(unittest.TestCase):
    def go(self, m=MAN, state=STATE, channel="stable", now=NOW, current="0.4.0"):
        return release.decide(m, state, channel, now, current)

    def test_update(self):
        self.assertEqual(self.go(), TARGET)
        self.assertEqual(self.go(current="0.4.9"), TARGET)

    def test_not_newer(self):
        self.assertIsNone(self.go(current="0.5.0"))
        self.assertIsNone(self.go(current="0.5.1"))
        self.assertIsNone(self.go(current="0.10.0"))

    def test_version_compared_as_numbers(self):
        self.assertEqual(self.go(chan(version="0.10.0"), current="0.9.0")["version"], "0.10.0")

    def test_old_seq(self):
        self.assertIsNone(self.go(man(seq=4)))
        self.assertEqual(self.go(man(seq=6)), TARGET)

    def test_expired(self):
        exp = datetime(2027, 1, 9, tzinfo=timezone.utc).timestamp()
        self.assertEqual(self.go(now=exp - 1), TARGET)
        self.assertIsNone(self.go(now=exp))

    def test_issued_from_future(self):
        # Часы игрока могут отставать на сутки; манифест, выпущенный позже, — подделка или подпись «впрок».
        issued = datetime(2026, 12, 10, 12, tzinfo=timezone.utc).timestamp()
        self.assertEqual(self.go(now=issued - release.DAY), TARGET)
        self.assertIsNone(self.go(now=issued - release.DAY - 1))
        self.assertTrue(release.from_future(MAN, issued - release.DAY - 1))
        self.assertFalse(release.from_future(MAN, issued - release.DAY))

    def test_bad(self):
        self.assertIsNone(self.go(state={**STATE, "bad": ["0.5.0"]}))

    def test_rollout_buckets(self):
        b = release.bucket("inst-1", "0.5.0")
        self.assertIsNone(self.go(chan(rollout=0)))
        self.assertIsNone(self.go(chan(rollout=b)))
        self.assertEqual(self.go(chan(rollout=b + 1)), TARGET)
        self.assertEqual(self.go(chan(rollout=100)), TARGET)

    def test_unknown_channel(self):
        self.assertIsNone(self.go(channel="beta"))

    def test_min_version(self):
        self.assertIsNone(self.go(chan(min_version="0.4.1")))
        self.assertEqual(self.go(chan(min_version="0.4.0")), TARGET)


class ParseTest(unittest.TestCase):
    def ok(self, m):
        return release.parse(json.dumps(m).encode())

    def bad(self, m):
        with self.assertRaises(ValueError):
            self.ok(m)

    def test_valid(self):
        self.assertEqual(self.ok(MAN), MAN)

    def test_flags_optional(self):
        m = copy.deepcopy(MAN)
        del m["flags"]
        self.assertEqual(self.ok(m), m)

    def test_not_json(self):
        for raw in (b"{nope", b"[]", b"", b"\xff"):
            with self.assertRaises(ValueError):
                release.parse(raw)

    def test_schema(self):
        self.bad(man(schema=2))
        self.bad({k: v for k, v in MAN.items() if k != "schema"})

    def test_top_fields(self):
        for key in ("seq", "issued", "expires", "channels"):
            self.bad({k: v for k, v in MAN.items() if k != key})
        self.bad(man(seq=-1))
        self.bad(man(seq=True))
        self.bad(man(seq="5"))
        self.bad(man(issued="2026-12-10 12:00:00"))
        self.bad(man(expires="2027-01-09T00:00:00+03:00"))
        self.bad(man(channels=[]))
        self.bad(man(flags={"capture": 1}))
        self.bad(man(flags=[]))

    def test_channel_fields(self):
        for key in CH:
            self.bad(man(channels={"stable": {k: v for k, v in CH.items() if k != key}}))
        for kw in ({"version": "abc"}, {"version": 5}, {"min_version": "x"}, {"sha256": "a" * 63},
                   {"sha256": "g" * 64}, {"size": 0}, {"size": "9"}, {"size": 100 * 1024 * 1024 + 1},
                   {"rollout": -1}, {"rollout": 101}, {"rollout": 50.5}, {"urls": []},
                   {"urls": "https://x.test/a.zip"}, {"urls": ["http://x.test/a.zip"]},
                   {"urls": ["https://x.test/a.zip", 7]}):
            self.bad(chan(**kw))
        self.bad(man(channels={"stable": []}))

    def test_lifetime_at_most_60_days(self):
        self.assertEqual(release.MAX_LIFETIME, 60 * 24 * 60 * 60)
        self.ok(man(issued="2026-12-10T12:00:00Z", expires="2027-02-08T12:00:00Z"))  # ровно 60 суток
        self.bad(man(issued="2026-12-10T12:00:00Z", expires="2027-02-08T12:00:01Z"))  # на секунду больше
        self.bad(man(issued="2090-01-01T00:00:00Z", expires="2096-01-01T00:00:00Z"))  # «вечный» из аудита
        self.bad(man(issued="2026-12-10T12:00:00Z", expires="2026-12-10T12:00:00Z"))  # истёк в момент выпуска
        self.bad(man(issued="2026-12-10T12:00:00Z", expires="2026-12-01T00:00:00Z"))

    def test_current_stable_manifest_passes(self):
        # Шапка действующего манифеста stable (seq 13, выпущен 10.12.2026 на 30 дней).
        live = man(seq=13, issued="2026-12-10T13:52:43Z", expires="2027-01-09T13:52:43Z")
        self.assertEqual(self.ok(live), live)
        now = datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp()
        self.assertEqual(release.decide(live, STATE, "stable", now, "0.4.0"), TARGET)

    def test_max_size_allowed(self):
        self.ok(chan(size=100 * 1024 * 1024))


class VerifyTest(unittest.TestCase):
    RAW = b'{"schema": 1}'
    KEYS = {"k1": b"\x01" * 32}

    @staticmethod
    def fake(key, msg, sig):
        return key == b"\x01" * 32 and sig == b"sig:" + msg

    def sig(self, msg=RAW, key_id="k1"):
        return key_id + ":" + base64.b64encode(b"sig:" + msg).decode()

    def check(self, raw, sig, keys=KEYS):
        return release.verify_manifest(raw, sig, keys, self.fake)

    def test_ok(self):
        self.assertTrue(self.check(self.RAW, self.sig()))

    def test_other_message(self):
        self.assertFalse(self.check(self.RAW, self.sig(b"other")))

    def test_unknown_key_id(self):
        self.assertFalse(self.check(self.RAW, self.sig(key_id="k2")))

    def test_bad_base64(self):
        self.assertFalse(self.check(self.RAW, "k1:***не base64***"))
        self.assertFalse(self.check(self.RAW, "k1:"))

    def test_no_keys(self):
        self.assertFalse(self.check(self.RAW, self.sig(), {}))

    def test_no_colon(self):
        self.assertFalse(self.check(self.RAW, base64.b64encode(b"sig:" + self.RAW).decode()))
        self.assertFalse(self.check(self.RAW, ""))

    def test_verify_error_is_false(self):
        def boom(*a):
            raise ValueError("x")
        self.assertFalse(release.verify_manifest(self.RAW, self.sig(), self.KEYS, boom))


class SmallTest(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(release.parse_version("0.5.0"), (0, 5, 0))
        self.assertEqual(release.parse_version("1.10"), (1, 10))
        for s in ("", "a.b", "1..2", "1.2.", "v1.0", "-1", None, 5):
            with self.assertRaises(ValueError):
                release.parse_version(s)

    def test_bucket(self):
        vals = {release.bucket(f"id{i}", "0.5.0") for i in range(300)}
        self.assertTrue(all(0 <= v < 100 for v in vals))
        self.assertGreater(len(vals), 50)
        self.assertEqual(release.bucket("a", "0.5.0"), release.bucket("a", "0.5.0"))
        self.assertEqual(release.bucket("a", "0.5.0"), 54)

    def test_flags(self):
        self.assertEqual(release.flags(MAN), {"capture": True})
        self.assertEqual(release.flags({}), {})
        expired = man(expires="2020-01-01T00:00:00Z")
        self.assertEqual(release.flags(expired), {"capture": True})


if __name__ == "__main__":
    unittest.main()


class RealSignatureTest(unittest.TestCase):
    """Путь по умолчанию: настоящая проверка Ed25519 (вектор RFC 8032, TEST 2: сообщение — один байт 0x72)."""
    KEY = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    SIG = bytes.fromhex("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c"
                        "387b2eaeb4302aeeb00d291612bb0c00")

    def test_default_verify_is_ed25519(self):
        import base64
        sig = "k1:" + base64.b64encode(self.SIG).decode()
        self.assertTrue(release.verify_manifest(b"r", sig, {"k1": self.KEY}))
        self.assertFalse(release.verify_manifest(b"s", sig, {"k1": self.KEY}))
        self.assertFalse(release.verify_manifest(b"r", sig, {"k1": self.KEY[::-1]}))
