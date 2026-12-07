import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tracker import installed, launcher


class InstalledUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "client.json").write_text(json.dumps({
            "server": "https://example.com",
            "manifest": "https://example.com/manifest.json",
            "release_keys": {"test": "01" * 32},
        }), encoding="utf-8")
        self.version = installed.VERSION
        (self.root / "versions" / self.version).mkdir(parents=True)
        self.now = 0
        self.client = installed.Installed(self.root, clock=lambda: self.now)
        self.state = launcher.load_state(self.root)
        self.client.check_updates = lambda: None

    def test_capture_toggle_is_opt_in_and_persists(self):
        self.assertFalse(self.client.settings["capture"])
        selected = Mock()
        selected.get.return_value = True
        panel = SimpleNamespace(client=self.client, capture=selected, capture_label=Mock())
        installed.Panel.save_capture(panel)
        new_client = installed.Installed(self.root)
        self.assertTrue(new_client.settings["capture"])
        self.assertEqual(new_client.settings["gsi_port"], 3011)
        selected.get.return_value = False
        installed.Panel.save_capture(panel)
        self.assertFalse(installed.Installed(self.root).settings["capture"])

    def test_downloaded_version_waits_until_idle(self):
        self.client.pending = "0.1.1"
        self.now = installed.HEALTHY_AFTER
        self.client.tick(idle=False)
        self.assertEqual(self.client.exit_code, 0)
        self.assertTrue((self.root / "versions" / self.version / ".healthy").exists())
        self.client.tick(idle=True)
        self.assertEqual(self.client.exit_code, launcher.RESTART)

    def test_healthy_candidate_is_promoted_without_waiting_for_next_shutdown(self):
        previous = "0.0.9"
        (self.root / "versions" / previous).mkdir()
        launcher.save_state(self.root, dict(self.state, current=previous, pending=self.version))
        self.now = installed.HEALTHY_AFTER
        self.client.tick(idle=True)
        state = launcher.load_state(self.root)
        self.assertEqual(state["current"], self.version)
        self.assertEqual(state["previous"], previous)
        self.assertIsNone(state["pending"])
