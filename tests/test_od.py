import json
import os
import tempfile
import unittest
from unittest.mock import patch

from tracker import od


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "data.json")

    def test_fsync_before_replace_and_no_tmp_left(self):
        calls = []
        real_fsync, real_replace = os.fsync, os.replace
        with patch.object(od.os, "fsync", side_effect=lambda fd: (calls.append("fsync"), real_fsync(fd))[1]), \
                patch.object(od.os, "replace", side_effect=lambda a, b: (calls.append("replace"),
                                                                         real_replace(a, b))[1]):
            od.atomic_write_json(self.path, {"a": "я"}, ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(["fsync", "replace"], calls)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual('{"a":"я"}', f.read())
        self.assertEqual(["data.json"], os.listdir(self.tmp.name))

    def test_failure_keeps_old_content_and_leaves_no_tmp(self):
        od.atomic_write_json(self.path, {"old": 1})
        with self.assertRaises(TypeError):
            od.atomic_write_json(self.path, {"bad": object()})
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual({"old": 1}, json.load(f))
        self.assertEqual(["data.json"], os.listdir(self.tmp.name))


class CacheTest(unittest.TestCase):
    def test_corrupt_cache_is_a_miss(self):
        for raw in (b"\0" * 32, b'{"a": [1, 2'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as tmp:
                with patch.object(od, "CACHE", tmp), patch.object(od, "_req", return_value={"fresh": 1}) as req:
                    fn = os.path.join(tmp, "constants%2Fheroes.json")
                    with open(fn, "wb") as f:
                        f.write(raw)
                    self.assertEqual({"fresh": 1}, od.get("constants/heroes", ttl=86400))
                    req.assert_called_once()
                    with open(fn, encoding="utf-8") as f:
                        self.assertEqual({"fresh": 1}, json.load(f))

    def test_cache_is_written_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.join(tmp, "od")  # папки ещё нет: запись создаёт её сама
            with patch.object(od, "CACHE", cache), patch.object(od, "_req", return_value={"fresh": 1}), \
                    patch.object(od.os, "fsync", wraps=os.fsync) as fsync:
                self.assertEqual({"fresh": 1}, od.get("constants/heroes", ttl=86400))
            fsync.assert_called_once()
            self.assertEqual(["constants%2Fheroes.json"], os.listdir(cache))

    def test_no_cache_without_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(od, "CACHE", tmp), patch.object(od, "_req", return_value=[1]):
                self.assertEqual([1], od.get("players/1/recentMatches"))
            self.assertEqual([], os.listdir(tmp))


if __name__ == "__main__":
    unittest.main()
