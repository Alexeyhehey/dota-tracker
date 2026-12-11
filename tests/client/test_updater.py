import base64
import http.server
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import zipfile
from datetime import datetime, timezone
from hashlib import sha256

from tracker import launcher, updater

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()
HOST = "https://x.test"


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class Server:
    """Локальный http.server: path -> тело (или код ошибки); self.hits — запрошенные пути."""

    def __init__(self):
        self.files, self.hits = {}, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                body = outer.files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def fetch(self, url, limit):
        return updater.fetch(url.replace(HOST, self.base), limit)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@unittest.skipUnless(Ed25519PrivateKey, "нужен пакет cryptography для настоящей подписи")
class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.srv = Server()
        self.priv = Ed25519PrivateKey.generate()
        raw = self.priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.keys = {"k1": raw}
        self.zip = make_zip({"tracker/overlay.py": "print(1)", "a.txt": "x"})
        launcher.save_state(self.root, {"current": "0.1.0", "previous": None, "pending": None, "bad": [],
                                        "max_seq": 3, "install_id": "inst"})
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(self.srv.close)

    def publish(self, zip_bytes=None, priv=None, seq=5, urls=("/r.zip",), expires="2027-01-09T00:00:00Z",
                issued="2026-12-10T12:00:00Z", **ch):
        zip_bytes = self.zip if zip_bytes is None else zip_bytes
        channel = {"version": "0.5.0", "min_version": "0.1.0", "rollout": 100, "size": len(zip_bytes),
                   "sha256": sha256(zip_bytes).hexdigest(), "urls": [HOST + u for u in urls], **ch}
        raw = json.dumps({"schema": 1, "seq": seq, "issued": issued, "expires": expires,
                          "channels": {"stable": channel}}).encode()
        sig = (priv or self.priv).sign(raw)
        self.srv.files["/m.json"] = raw
        self.srv.files["/m.json.sig"] = b"k1:" + base64.b64encode(sig)
        self.srv.files["/r.zip"] = zip_bytes

    def run_check(self, **kw):
        return updater.check_once(self.root, HOST + "/m.json", keys=self.keys, now=NOW, fetch=self.srv.fetch,
                                  current="0.1.0", **kw)

    def versions_dir(self):
        d = os.path.join(self.root, "versions")
        return os.listdir(d) if os.path.isdir(d) else []

    def test_update_sets_pending_and_unpacks(self):
        self.publish()
        self.assertEqual(self.run_check(), "0.5.0")
        state = launcher.load_state(self.root)
        self.assertEqual((state["pending"], state["max_seq"]), ("0.5.0", 5))
        path = os.path.join(self.root, "versions", "0.5.0")
        self.assertEqual(open(os.path.join(path, "tracker", "overlay.py")).read(), "print(1)")
        self.assertEqual(os.listdir(os.path.join(self.root, "versions")), ["0.5.0"])
        self.srv.hits.clear()
        launcher.save_state(self.root, dict(state, pending=None))  # проход оборвался до записи состояния
        self.assertEqual(self.run_check(), "0.5.0")  # версия уже лежит: zip повторно не качаем, pending ставим
        self.assertNotIn("/r.zip", self.srv.hits)
        self.assertEqual(launcher.load_state(self.root)["pending"], "0.5.0")

    def test_substituted_zip(self):
        self.publish()
        for evil in (make_zip({"evil.txt": "x"}),
                     make_zip({"tracker/overlay.py": "print(2)", "a.txt": "x"})):  # второй — того же размера
            self.srv.files["/r.zip"] = evil
            self.assertIsNone(self.run_check())
            self.assertEqual(self.versions_dir(), [])
        self.assertEqual(len(evil), len(self.zip))
        self.assertIsNone(launcher.load_state(self.root)["pending"])

    def test_foreign_key_does_not_download(self):
        self.publish(priv=Ed25519PrivateKey.generate())
        self.assertIsNone(self.run_check())
        self.assertNotIn("/r.zip", self.srv.hits)
        self.assertEqual(launcher.load_state(self.root)["max_seq"], 3)

    def test_downgrade(self):
        self.publish(version="0.0.9")
        self.assertIsNone(self.run_check())
        self.assertNotIn("/r.zip", self.srv.hits)

    def test_expired_manifest(self):
        self.publish(expires="2026-12-15T00:00:00Z")
        self.assertIsNone(self.run_check())
        self.assertEqual(self.versions_dir(), [])

    def test_manifest_from_future_is_ignored_and_does_not_lock_updates(self):
        # Подписанный «впрок» манифест (issued позже now + сутки) не ставит версию и не поднимает max_seq.
        self.publish(seq=99, issued="2027-01-01T00:00:00Z", expires="2027-01-30T00:00:00Z")
        self.assertIsNone(self.run_check())
        self.assertNotIn("/r.zip", self.srv.hits)
        self.assertEqual(launcher.load_state(self.root)["max_seq"], 3)

    def test_manifest_with_too_long_lifetime_is_ignored(self):
        self.publish(seq=99, expires="2030-01-01T00:00:00Z")
        self.assertIsNone(self.run_check())
        self.assertEqual(self.versions_dir(), [])
        self.assertEqual(launcher.load_state(self.root)["max_seq"], 3)

    def test_mirror_fallback(self):
        self.publish(urls=("/missing.zip", "/r.zip"))
        self.assertEqual(self.run_check(), "0.5.0")
        self.assertEqual(self.srv.hits.count("/missing.zip"), 1)

    def test_max_seq_updates_without_update(self):
        self.publish(seq=9, version="0.1.0")
        self.assertIsNone(self.run_check())
        self.assertEqual(launcher.load_state(self.root)["max_seq"], 9)
        self.assertIsNone(launcher.load_state(self.root)["pending"])

    def test_bad_archives_leave_nothing(self):
        many = {f"f{i}": "x" for i in range(updater.MAX_FILES + 1)}
        for files in ({"../x": "x"}, {"/abs.txt": "x"}, {"C:/x.txt": "x"}, many):
            with self.subTest(list(files)[0]):
                data = make_zip(files)
                with self.assertRaises(ValueError):
                    updater.unpack(data, os.path.join(self.root, "versions", "9.9.9"))
                self.publish(zip_bytes=data)
                self.assertIsNone(self.run_check())
                self.assertEqual(self.versions_dir(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "x")))

    def test_unpacked_size_limit(self):
        old = updater.MAX_UNPACKED
        updater.MAX_UNPACKED = 10
        self.addCleanup(setattr, updater, "MAX_UNPACKED", old)
        with self.assertRaises(ValueError):
            updater.unpack(make_zip({"a": "x" * 11}), os.path.join(self.root, "v"))
        self.assertEqual(os.listdir(self.root), ["state.json"])

    def test_fetch_limit(self):
        self.srv.files["/big"] = b"x" * 100
        self.assertEqual(len(updater.fetch(self.srv.base + "/big", 100)), 100)
        with self.assertRaises(ValueError):
            updater.fetch(self.srv.base + "/big", 99)

    def test_fetch_rejects_plain_http(self):
        with self.assertRaises(ValueError):
            updater.fetch("http://example.com/x", 10)


if __name__ == "__main__":
    unittest.main()
