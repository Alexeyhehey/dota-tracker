import importlib.util
import os
import tempfile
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


if __name__ == "__main__":
    unittest.main()
