import os
import socket
import tempfile
import unittest
from unittest import mock

from tracker import gsi_setup


def make_steam(base, dota_in_second=True):
    """Корень Steam без Dota + вторая библиотека (с Dota). Возвращает (корень, библиотека)."""
    root = os.path.join(base, "Steam")
    lib = os.path.join(base, "SteamLibrary")
    os.makedirs(os.path.join(root, "steamapps"))
    os.makedirs(os.path.join(lib, "steamapps"))
    vdf = ('"libraryfolders"\n{\n  "0" { "path" "%s" }\n  // комментарий\n  "1" { "path" "%s" "apps" { "570" "1" } }\n}\n'
           % (root.replace("\\", "\\\\"), lib.replace("\\", "\\\\")))
    with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w", encoding="utf-8") as f:
        f.write(vdf)
    if dota_in_second:
        with open(os.path.join(lib, "steamapps", "appmanifest_570.acf"), "w", encoding="utf-8") as f:
            f.write('"AppState"\n{\n "appid" "570"\n "installdir" "dota 2 beta"\n}\n')
        os.makedirs(os.path.join(lib, "steamapps", "common", "dota 2 beta", "game", "dota"))
    return root, lib


def dota_of(lib):
    return os.path.normpath(os.path.join(lib, "steamapps", "common", "dota 2 beta", "game", "dota"))


class KeyValuesTest(unittest.TestCase):
    def test_nested_comments_escapes(self):
        text = '"a" "x"\n// c\n"b" { "c" "D:\\\\Lib \\"q\\"" "d" { "e" "1" } }\n'
        self.assertEqual(gsi_setup.parse_kv(text),
                         {"a": "x", "b": {"c": 'D:\\Lib "q"', "d": {"e": "1"}}})

    def test_windows_path_raw(self):
        self.assertEqual(gsi_setup.parse_kv(r'"path" "D:\\SteamLibrary"'), {"path": "D:\\SteamLibrary"})

    def test_broken_files_raise(self):
        for bad in ('"a" {', '"a" "b" }', '{ "a" "b" }', '"a" "b', '"a"', '"a" bare', '"a" { "b" }'):
            with self.assertRaises(ValueError, msg=bad):
                gsi_setup.parse_kv(bad)


class SteamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name

    def test_dota_in_second_library(self):
        root, lib = make_steam(self.base)
        self.assertEqual(gsi_setup.dota_dirs([root]), [dota_of(lib)])

    def test_duplicates_removed(self):
        root, lib = make_steam(self.base)
        self.assertEqual(gsi_setup.dota_dirs([root, root, lib]), [dota_of(lib)])

    def test_no_dota(self):
        root, _ = make_steam(self.base, dota_in_second=False)
        self.assertEqual(gsi_setup.dota_dirs([root]), [])

    def test_broken_vdf(self):
        root, _ = make_steam(self.base)
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w") as f:
            f.write('"libraryfolders" {')
        with self.assertRaises(ValueError):
            gsi_setup.dota_dirs([root])

    def test_old_vdf_format(self):
        root, lib = make_steam(self.base)
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w") as f:
            f.write('"libraryfolders" { "1" "%s" }' % lib.replace("\\", "\\\\"))
        self.assertEqual(gsi_setup.dota_dirs([root]), [dota_of(lib)])

    def test_env_overrides_registry(self):
        reg = mock.Mock(return_value=r"C:\Steam")
        with mock.patch.dict(os.environ, {gsi_setup.STEAM_ROOT_ENV: self.base}):
            self.assertEqual(gsi_setup.steam_roots(reg), [self.base])
        reg.assert_not_called()

    def test_registry_primary_and_fallback(self):
        values = {"SteamPath": "C:/Steam", "InstallPath": r"C:\Program Files (x86)\Steam"}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(gsi_setup.STEAM_ROOT_ENV, None)
            roots = gsi_setup.steam_roots(lambda hive, key, name: values.get(name))
            self.assertEqual(roots, [os.path.normpath("C:/Steam"), os.path.normpath(values["InstallPath"])])
            self.assertEqual(gsi_setup.steam_roots(lambda *a: None), [])


LOCALCONFIG = """"UserLocalConfigStore"
{
	"system"
	{
		"InGameOverlayShowFPSCorner"		"%s"
		"InGameOverlayShowFPSScaling"		"1.000000"
		"InGameOverlayShowFPSDetailLevel"		"4"
		"InGameOverlayShowFPSHotKey"		"KEY_F1"
	}
}
"""


class SteamPerfMonitorTest(unittest.TestCase):
    """Монитор производительности Steam рисуется внутри кадра Dota: читаем его место из localconfig.vdf."""

    def make(self, root, account, corner):
        folder = os.path.join(root, "userdata", account, "config")
        os.makedirs(folder)
        with open(os.path.join(folder, "localconfig.vdf"), "w", encoding="utf-8") as f:
            f.write(LOCALCONFIG % corner)

    def test_reads_corner_level_and_hotkey(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(gsi_setup.steam_perf_monitor("149662075", [root]))  # Steam без userdata
            self.make(root, "149662075", 1)
            self.make(root, "277334988", 0)
            perf = gsi_setup.steam_perf_monitor("149662075", [root])
            self.assertEqual(perf, {"corner": 1, "level": 4, "hotkey": "F1"})
            self.assertTrue(gsi_setup.steam_perf_over_heroes(perf))
            self.assertIsNone(gsi_setup.steam_perf_monitor("277334988", [root]))  # выключен
            self.assertIsNone(gsi_setup.steam_perf_monitor("1", [root]))          # чужого аккаунта нет
            old = os.path.join(root, "userdata", "277334988", "config", "localconfig.vdf")
            os.utime(old, (1, 1))
            self.assertEqual(gsi_setup.steam_perf_monitor(None, [root])["corner"], 1)  # без аккаунта — свежий файл
            self.assertFalse(gsi_setup.steam_perf_over_heroes({"corner": 3, "level": 4, "hotkey": ""}))
            self.assertFalse(gsi_setup.steam_perf_over_heroes(None))


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dota = os.path.join(self.tmp.name, "game", "dota")
        os.makedirs(self.dota)
        self.cfg = gsi_setup.cfg_path(self.dota)

    def test_cfg_content_parses(self):
        self.assertEqual(gsi_setup.install([self.dota], 3012, "tok-en_1"), [self.cfg])
        with open(self.cfg, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.splitlines()[0], gsi_setup.MARKER)
        cfg = gsi_setup.parse_kv(text)["dota-tracker"]
        self.assertEqual(cfg["uri"], "http://127.0.0.1:3012/")
        self.assertEqual(cfg["auth"], {"token": "tok-en_1"})
        self.assertEqual((cfg["throttle"], cfg["heartbeat"]), ("0.25", "30.0"))
        self.assertEqual(cfg["data"]["draft"], "1")
        self.assertEqual(cfg["data"]["buildings"], "1")
        self.assertEqual(cfg["data"]["events"], "1")
        self.assertFalse(os.path.exists(self.cfg + ".tmp"))

    def test_reinstall_updates_own_file(self):
        gsi_setup.install([self.dota], 3010, "aaa")
        gsi_setup.install([self.dota], 3011, "bbb")
        with open(self.cfg, encoding="utf-8") as f:
            cfg = gsi_setup.parse_kv(f.read())["dota-tracker"]
        self.assertEqual((cfg["uri"], cfg["auth"]["token"]), ("http://127.0.0.1:3011/", "bbb"))

    def test_foreign_file_not_overwritten(self):
        os.makedirs(os.path.dirname(self.cfg))
        with open(self.cfg, "w") as f:
            f.write('"чужой" {}\n')
        with self.assertRaises(FileExistsError):
            gsi_setup.install([self.dota], 3010, "aaa")
        with open(self.cfg) as f:
            self.assertEqual(f.read(), '"чужой" {}\n')
        self.assertEqual(gsi_setup.uninstall([self.dota]), [])
        self.assertTrue(os.path.exists(self.cfg))

    def test_foreign_file_blocks_all_dirs(self):
        other = os.path.join(self.tmp.name, "g2", "dota")
        os.makedirs(os.path.dirname(gsi_setup.cfg_path(other)))
        with open(gsi_setup.cfg_path(other), "w") as f:
            f.write("x")
        with self.assertRaises(FileExistsError):
            gsi_setup.install([self.dota, other], 3010, "aaa")
        self.assertFalse(os.path.exists(self.cfg))

    def test_uninstall_removes_own_only(self):
        legacy = os.path.join(os.path.dirname(self.cfg), "gamestate_integration_tracker.cfg")
        gsi_setup.install([self.dota], 3010, "aaa")
        with open(legacy, "w") as f:
            f.write('"dota-tracker" {}')
        self.assertEqual(gsi_setup.uninstall([self.dota]), [self.cfg])
        self.assertFalse(os.path.exists(self.cfg))
        self.assertTrue(os.path.exists(legacy))

    def test_bad_token_rejected(self):
        with self.assertRaises(ValueError):
            gsi_setup.install([self.dota], 3010, 'a"b')


class PortTokenTest(unittest.TestCase):
    def test_free_port_skips_busy(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            busy = s.getsockname()[1]
            self.assertEqual(gsi_setup.free_port(busy, busy + 20) > busy, True)
            with self.assertRaises(OSError):
                gsi_setup.free_port(busy, busy)

    def test_new_token_unique_and_safe(self):
        a, b = gsi_setup.new_token(), gsi_setup.new_token()
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 40)


if __name__ == "__main__":
    unittest.main()
