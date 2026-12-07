"""Конфигурация сборки беты: tools/beta.json годится клиенту, сборка и подпись берут адреса из неё."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from tracker import installed

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_beta, release_sign = load("build_beta"), load("release_sign")


class BetaConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config = json.loads(build_beta.CONFIG.read_text(encoding="utf-8"))

    def test_checked_in_config_is_a_valid_https_client_config(self):
        (self.tmp / "client.json").write_text(json.dumps(build_beta.client_config(build_beta.CONFIG)),
                                              encoding="utf-8")
        server, manifest, keys = installed.read_config(self.tmp)
        self.assertTrue(server.startswith("https://") and manifest.startswith("https://"))
        self.assertEqual(server, self.config["server"])
        self.assertEqual(set(keys), set(self.config["release_keys"]))
        self.assertTrue(self.config["payload_url"].startswith("https://"))

    def test_command_line_overrides_config(self):
        got = build_beta.client_config(build_beta.CONFIG, "http://127.0.0.1:8080",
                                       "http://127.0.0.1:8081/manifest.json", ["test:" + "01" * 32])
        self.assertEqual(got, {"server": "http://127.0.0.1:8080", "manifest": "http://127.0.0.1:8081/manifest.json",
                               "release_keys": {"test": "01" * 32}})

    def test_config_holds_only_public_keys(self):
        text = build_beta.CONFIG.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE", text)
        self.assertEqual(sorted(self.config), ["manifest", "payload_url", "release_keys", "server"])

    def test_payload_url_takes_version_from_package(self):
        payload = self.tmp / "p.zip"
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("tracker/version.py", 'VERSION = "1.2.3"\n')
        config = self.tmp / "beta.json"
        config.write_text(json.dumps({"payload_url": "https://example.com/dl/app-{version}.zip"}), encoding="utf-8")
        self.assertEqual(release_sign.payload_url(payload, config), "https://example.com/dl/app-1.2.3.zip")
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("tracker/version.py", "import os\n")
        with self.assertRaises(ValueError):
            release_sign.payload_url(payload, config)


if __name__ == "__main__":
    unittest.main()
