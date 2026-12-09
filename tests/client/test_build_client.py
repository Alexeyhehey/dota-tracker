import functools
import http.server
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import unittest
import zipfile

from tracker import client_files

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("build_client", os.path.join(ROOT, "tools", "build_client.py"))
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)

FORBIDDEN = ("OpenProcess", "ReadProcessMemory", "WriteProcessMemory", "CreateRemoteThread",
             "SetWindowsHookEx", "SendInput", "keybd_event")
TEMP = ("collect.py", "od.py")  # временно, до разделения draft
CATALOG = os.path.join(ROOT, "tests", "fixtures", "catalog_v1")
fspec = importlib.util.spec_from_file_location("fetch_catalog", os.path.join(ROOT, "tools", "fetch_catalog.py"))
fc = importlib.util.module_from_spec(fspec)
fspec.loader.exec_module(fc)


class BuildClientTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b = os.path.join(tmp.name, "a.zip"), os.path.join(tmp.name, "b.zip")

    def test_reproducible(self):
        self.assertEqual(bc.build(ROOT, self.a), bc.build(ROOT, self.b))
        with open(self.a, "rb") as fa, open(self.b, "rb") as fb:
            self.assertEqual(fa.read(), fb.read())

    def test_contents(self):
        bc.build(ROOT, self.a)
        with zipfile.ZipFile(self.a) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            self.assertEqual(names, sorted(names))
            for i in infos:
                self.assertEqual(i.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertIn(i.filename[len("tracker/"):], client_files.FILES)
                self.assertTrue(i.filename.startswith("tracker/") and i.filename.count("/") == 1)
                with open(os.path.join(ROOT, i.filename), "rb") as f:
                    self.assertEqual(z.read(i), f.read())
        for bad in client_files.SERVER_ONLY:
            self.assertNotIn("tracker/" + bad, names)
        for bad in ("__pycache__", ".cache", "test_"):
            self.assertFalse([n for n in names if bad in n], bad)

    def test_files_exist(self):
        for n in client_files.FILES:
            if n not in client_files.OPTIONAL:
                self.assertTrue(os.path.exists(os.path.join(ROOT, "tracker", n)), n)
        extra = set(client_files.FILES) - set(TEMP) - {"updater.py"}
        self.assertFalse(extra & set(client_files.SERVER_ONLY))

    def test_no_forbidden_api(self):
        for n in client_files.FILES:
            p = os.path.join(ROOT, "tracker", n)
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8") as f:
                text = f.read()
            for w in FORBIDDEN:
                self.assertNotIn(w, text, f"{n}: {w}")


class PayloadCatalogTest(unittest.TestCase):
    """Полный пакет обновления несёт каталог героев: catalog/index.json и пакеты всех героев индекса."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.out = os.path.join(tmp.name, "p.zip")

    def names(self):
        with zipfile.ZipFile(self.out) as z:
            return z.namelist()

    def test_payload_has_catalog_and_old_files(self):
        bc.build(ROOT, self.out, beta_payload=True, catalog=CATALOG)
        names = self.names()
        with open(os.path.join(CATALOG, "index.json"), encoding="utf-8") as f:
            heroes = json.load(f)["heroes"]
        self.assertEqual(sorted(n for n in names if n.startswith("catalog/")),
                         sorted(["catalog/index.json"] + ["catalog/heroes/%s.json" % h for h in heroes]))
        for keep in ("config.json", "docs/data/const.json", "docs/data/bench.json", "docs/data/draft.json",
                     "docs/data/winprob.json", "tracker/overlay.py", "tracker/hero_catalog.py",
                     "tracker/client_me.py", "tracker/problem_report.py"):
            self.assertIn(keep, names)
        self.assertEqual(bc.build(ROOT, self.out, beta_payload=True, catalog=CATALOG),
                         bc.build(ROOT, os.path.join(self.tmp, "q.zip"), beta_payload=True, catalog=CATALOG))

    def test_catalog_root_with_current_json(self):
        root = os.path.join(self.tmp, "_catalog")
        shutil.copytree(CATALOG, os.path.join(root, "v1"))
        with open(os.path.join(root, "current.json"), "w", encoding="utf-8") as f:
            json.dump({"version": "v1"}, f)
        bc.build(ROOT, self.out, beta_payload=True, catalog=root)
        self.assertIn("catalog/heroes/114.json", self.names())

    def test_payload_without_catalog_fails(self):
        with self.assertRaisesRegex(ValueError, "fetch_catalog"):
            bc.build(ROOT, self.out, beta_payload=True, catalog=os.path.join(self.tmp, "none"))

    def test_missing_hero_pack_fails(self):
        broken = os.path.join(self.tmp, "broken")
        shutil.copytree(CATALOG, broken)
        os.remove(os.path.join(broken, "heroes", "93.json"))
        with self.assertRaises(OSError):
            bc.build(ROOT, self.out, beta_payload=True, catalog=broken)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class FetchCatalogTest(unittest.TestCase):
    """tools/fetch_catalog.py против сервера по контракту: /api/catalog и /catalog/<версия>/…"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        site = os.path.join(tmp.name, "site")
        shutil.copytree(CATALOG, os.path.join(site, "catalog", "v1"))
        os.makedirs(os.path.join(site, "api"))
        with open(os.path.join(site, "api", "catalog"), "w", encoding="utf-8") as f:
            json.dump({"version": "v1", "heroes": {}}, f)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=site))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:%d" % server.server_address[1]
        self.folder = os.path.join(tmp.name, "dist", "catalog")
        self.tmp = tmp.name

    def test_fetch_then_build(self):
        version, n = fc.fetch(self.base, self.folder, log=lambda *_: None)
        self.assertEqual((version, n), ("v1", 6))
        out = os.path.join(self.tmp, "p.zip")
        bc.build(ROOT, out, beta_payload=True, catalog=self.folder)
        with zipfile.ZipFile(out) as z, open(os.path.join(CATALOG, "heroes", "67.json"), "rb") as f:
            self.assertEqual(z.read("catalog/heroes/67.json"), f.read())

    def test_only_https(self):
        with self.assertRaises(ValueError):
            fc.fetch("http://example.com", self.folder, log=lambda *_: None)


if __name__ == "__main__":
    unittest.main()
