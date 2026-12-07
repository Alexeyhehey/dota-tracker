"""Настройки клиента и автозапуск. Реестр подменён: настоящий ключ Run тесты не трогают."""
import json
import os
import tempfile
import unittest

from tracker import settings


class FakeRegistry:
    def __init__(self):
        self.values = {"Другое приложение": "other.exe"}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "data", "settings.json")

    def test_missing_or_broken_file_gives_defaults(self):
        self.assertEqual(settings.load(self.path), settings.DEFAULTS)
        os.makedirs(os.path.dirname(self.path))
        for text in ("не json", "[1, 2]", "null"):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(settings.load(self.path), settings.DEFAULTS)
        self.assertIs(settings.DEFAULTS["capture_debug"], False)  # полосу пиков на диск — только по явной правке файла
        self.assertIs(settings.clean({"capture_debug": True})["capture_debug"], True)
        self.assertIs(settings.DEFAULTS["capture"], False)  # распознавание драфта выключено, пока не включат

    def test_save_and_load_round_trip(self):
        want = dict(settings.DEFAULTS, x=-300, font=16, alpha=1, capture=True, channel="beta", gsi_port=3012)
        self.assertEqual(settings.save(self.path, want), want)
        self.assertEqual(settings.load(self.path), want)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_bad_values_fall_back_to_defaults_one_by_one(self):
        bad = {"x": "8", "y": 10 ** 6, "font": 2, "alpha": 0, "capture": 1, "live_events": "да", "winprob": None,
               "gsi_port": 80, "channel": "nightly", "лишнее": 1}
        self.assertEqual(settings.clean(bad), settings.DEFAULTS)
        self.assertEqual(settings.clean({**bad, "font": 20})["font"], 20)
        self.assertEqual(settings.clean({"x": True})["x"], settings.DEFAULTS["x"])  # bool — не число
        saved = settings.save(self.path, bad)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), saved)
        self.assertNotIn("лишнее", saved)

    def test_bounds_are_inclusive(self):
        edge = {"font": 8, "alpha": 0.2, "gsi_port": 65535, "x": -10000}
        self.assertEqual(settings.clean({"font": 40, "alpha": 1, "gsi_port": 1024, "x": 10000})["font"], 40)
        self.assertEqual({k: settings.clean(edge)[k] for k in edge}, edge)
        over = {"font": 41, "alpha": 1.01, "gsi_port": 65536, "x": -10001}
        self.assertEqual({k: settings.clean(over)[k] for k in over}, {k: settings.DEFAULTS[k] for k in over})


class AutostartTest(unittest.TestCase):
    def test_enable_and_disable_touch_only_own_value(self):
        reg = FakeRegistry()
        self.assertIsNone(settings.autostart(reg))
        root = os.path.join("C:\\", "Users", "u", "AppData", "Local", "Programs", "Dota Tracker")
        settings.set_autostart(True, root, reg)
        command = settings.autostart(reg)
        self.assertEqual(command, '"%s" "%s"' % (os.path.join(root, "runtime", "pythonw.exe"),
                                                 os.path.join(root, "launcher.pyw")))
        settings.set_autostart(False, root, reg)
        settings.set_autostart(False, root, reg)  # повторное выключение — не ошибка
        self.assertEqual(reg.values, {"Другое приложение": "other.exe"})


if __name__ == "__main__":
    unittest.main()
