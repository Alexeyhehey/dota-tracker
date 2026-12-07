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

    def test_overlay_settings_are_saved_together_and_capture_is_opt_in(self):
        self.assertFalse(self.client.settings["capture"])
        panel = SimpleNamespace(client=self.client, capture=Mock(), winprob=Mock(), font=Mock(),
                                opacity=Mock(), overlay_label=Mock())
        panel.capture.get.return_value = True
        panel.winprob.get.return_value = False
        panel.font.get.return_value = "19"
        panel.opacity.get.return_value = "75,5"
        installed.Panel.save_overlay(panel)
        new_client = installed.Installed(self.root)
        self.assertEqual(new_client.settings, {**self.client.settings, "capture": True, "winprob": False,
                                              "font": 19, "alpha": 0.755, "gsi_port": 3011})
        panel.capture.get.return_value = False
        panel.font.get.return_value = "5"
        installed.Panel.save_overlay(panel)
        self.assertTrue(installed.Installed(self.root).settings["capture"])
        panel.font.get.return_value = "19"
        installed.Panel.save_overlay(panel)
        self.assertFalse(installed.Installed(self.root).settings["capture"])

    def test_downloaded_version_waits_until_idle(self):
        self.client.pending = "0.1.1"
        self.now = installed.HEALTHY_AFTER
        self.client.tick(idle=False)
        self.assertEqual(self.client.exit_code, 0)
        self.assertTrue((self.root / "versions" / self.version / ".healthy").exists())
        self.client.tick(idle=True)
        self.assertEqual(self.client.exit_code, launcher.RESTART)

    def test_panel_refreshes_dota_status_and_waits_for_steam_before_restart(self):
        self.client.pending = "0.1.1"
        self.now = installed.HEALTHY_AFTER
        panel = SimpleNamespace(client=self.client, poll=Mock(), close_requested=False,
                                idle=lambda: True, busy=True, gsi_status=lambda: "Dota подключена",
                                root=Mock(), check=Mock(), gsi_label=Mock(), tick=Mock())
        installed.Panel.tick(panel)
        panel.gsi_label.configure.assert_called_once_with(text="Dota подключена")
        self.assertEqual(self.client.exit_code, 0)
        panel.root.destroy.assert_not_called()
        panel.busy = False
        installed.Panel.tick(panel)
        self.assertEqual(self.client.exit_code, launcher.RESTART)
        panel.root.destroy.assert_called_once()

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
