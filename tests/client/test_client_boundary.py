"""Граница клиента: всё, что импортирует оверлей, входит в список файлов клиента, серверные модули не грузятся."""
import json
import os
import subprocess
import sys
import unittest

from tracker import client_files

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROBE = ("import json, os, sys; sys.path.insert(0, 'tracker'); "
         "import account, coach, draft_core, gsi_setup, icons, installed, launcher, outbox, overlay, release, screen_draft, "
         "settings, updater, winprob; "
         "here = os.path.abspath('tracker'); "
         "print(json.dumps(sorted(os.path.basename(m.__file__) for m in list(sys.modules.values()) "
         "if getattr(m, '__file__', None) and os.path.dirname(os.path.abspath(m.__file__)) == here)))")


class BoundaryTest(unittest.TestCase):
    def loaded(self):
        out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        return json.loads(out.stdout)

    def test_client_imports_only_client_files(self):
        loaded = self.loaded()
        self.assertIn("overlay.py", loaded)
        self.assertIn("draft_core.py", loaded)
        self.assertEqual([name for name in loaded if name not in client_files.FILES], [])
        self.assertEqual([name for name in loaded if name in client_files.SERVER_ONLY], [])

    def test_lists_do_not_overlap_and_exist(self):
        self.assertEqual(set(client_files.FILES) & set(client_files.SERVER_ONLY), set())
        for name in client_files.FILES + client_files.SERVER_ONLY:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "tracker", name)), name)


if __name__ == "__main__":
    unittest.main()
