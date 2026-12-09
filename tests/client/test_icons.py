import os
import tempfile
import threading
import time
import unittest

from tracker import icons

CONST = {"heroes": {"67": ["Spectre", "/apps/dota2/images/dota_react/heroes/spectre.png"],
                    "11": ["Shadow Fiend", "/apps/dota2/images/dota_react/heroes/nevermore.png"],
                    "bad": ["x", "/a/b.png"], "5": "oops"},
         "items": {"radiance": ["Radiance", "/apps/dota2/images/dota_react/items/radiance.png"],
                   "evil": ["Evil", "/etc/passwd"], "dots": ["D", "/apps/../x.png"]}}
PNG = icons.PNG_MAGIC + b"fake-body"


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class HeroesTest(unittest.TestCase):
    def test_id_key_name_mapping_from_image_filename(self):
        h = icons.Heroes(CONST)
        self.assertEqual(h.key_for_id(11), "nevermore")  # внутреннее имя берём из картинки, а не из названия
        self.assertEqual(h.key_for_id("67"), "spectre")
        self.assertEqual(h.id_for_key("nevermore"), 11)
        self.assertEqual(h.name_for_key("spectre"), "Spectre")
        self.assertIsNone(h.key_for_id(9999))
        self.assertIsNone(h.key_for_id(None))
        self.assertIsNone(h.id_for_key("nobody"))

    def test_real_const_has_spectre(self):
        h = icons.Heroes(icons.load_const())
        self.assertEqual(h.id_for_key("spectre"), 67)

    def test_load_const_missing_file(self):
        self.assertEqual(icons.load_const("/nonexistent/const.json"), {})


class IconStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.clock = Clock()
        self.calls = []

    def store(self, fetch):
        def wrapped(url):
            self.calls.append(url)
            return fetch(url)
        return icons.IconStore(const=CONST, cache_dir=self.dir.name, fetch=wrapped, clock=self.clock)

    def wait(self, store, key):
        for _ in range(200):
            if key not in store.pending:
                return
            time.sleep(0.01)
        self.fail("загрузка не закончилась")

    def test_path_is_none_at_once_then_file_after_background_download(self):
        gate = threading.Event()
        store = self.store(lambda url: gate.wait(2) and PNG)
        self.assertIsNone(store.path("heroes/spectre"))  # не блокирует: файла ещё нет
        self.assertIn("heroes/spectre", store.pending)
        gate.set()
        self.wait(store, "heroes/spectre")
        path = store.path("heroes/spectre")
        self.assertTrue(path and os.path.isfile(path))
        self.assertEqual(store.version, 1)
        self.assertEqual(self.calls, [icons.CDN + "/apps/dota2/images/dota_react/heroes/icons/spectre.png"])

    def test_item_and_hero_keys(self):
        store = self.store(lambda url: PNG)
        store.path("items/radiance")
        self.wait(store, "items/radiance")
        self.assertTrue(os.path.isfile(store.file_for("items/radiance")))
        self.assertTrue(store.file_for("items/radiance").endswith("items_radiance.png"))

    def test_offline_is_silent_and_retry_is_throttled(self):
        def boom(url):
            raise OSError("нет сети")
        store = self.store(boom)
        self.assertIsNone(store.path("heroes/spectre"))
        self.wait(store, "heroes/spectre")
        self.assertIsNone(store.path("heroes/spectre"))
        self.assertEqual(len(self.calls), 1)  # сразу повторно не стучимся
        self.assertEqual(store.version, 0)
        self.clock.t += icons.RETRY_SEC + 1
        store.path("heroes/spectre")
        self.wait(store, "heroes/spectre")
        self.assertEqual(len(self.calls), 2)

    def test_non_png_and_oversize_rejected(self):
        for body in (b"<html>captcha</html>", icons.PNG_MAGIC + b"x" * icons.MAX_BYTES, None):
            store = self.store(lambda url, b=body: b)
            store.path("heroes/spectre")
            self.wait(store, "heroes/spectre")
            self.assertFalse(os.path.exists(store.file_for("heroes/spectre")), body)
            self.assertEqual(os.listdir(self.dir.name), [])

    def test_bad_keys_and_paths_never_fetched(self):
        store = self.store(lambda url: PNG)
        for key in (None, "", "heroes/../x", "../heroes/spectre", "heroes/Spectre", "items/evil", "items/dots",
                    "heroes/unknown", "foo/bar"):
            self.assertIsNone(store.path(key), key)
        time.sleep(0.05)
        self.assertEqual(self.calls, [])

    def test_discard_blocks_immediate_refetch(self):
        store = self.store(lambda url: PNG)
        store.path("heroes/spectre")
        self.wait(store, "heroes/spectre")
        store.discard("heroes/spectre")
        self.assertFalse(os.path.exists(store.file_for("heroes/spectre")))
        self.assertIsNone(store.path("heroes/spectre"))
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
