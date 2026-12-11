import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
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

    def test_bytes_equal_to_json_dump_for_real_snapshot(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        # снимок того же вида, что p<id>.json; синтетический: снимков игроков в открытом репозитории нет
        with open(os.path.join(root, "tests", "fixtures", "synthetic_spectre.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["matches"][0]["name"] = "Ёж   😀 \"q\""  # не-ASCII, суррогатная пара, кавычки
        for ascii_only, seps in ((True, None), (False, (",", ":")), (False, None)):
            with self.subTest(ensure_ascii=ascii_only, separators=seps):
                od.atomic_write_json(self.path, data, ensure_ascii=ascii_only, separators=seps)
                reference = io.StringIO()
                json.dump(data, reference, ensure_ascii=ascii_only, separators=seps)  # прежняя реализация
                with open(self.path, "rb") as f:
                    self.assertEqual(reference.getvalue().encode("utf-8"), f.read())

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


def limit_error(url, left=None, retry_after=None):
    headers = {"X-Rate-Limit-Remaining-Day": str(left)} if left is not None else {}
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(url, 429, "Too Many Requests", headers, io.BytesIO(b'{"error":"limit"}'))


class LimitTest(unittest.TestCase):
    """429: прогон останавливается одним исключением, а следующие запросы до конца паузы не доходят до сети."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (patch.object(od, "CACHE", self.tmp.name), patch.object(od.time, "sleep"),
                        patch.object(od, "_last", [0.0])):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cooldown = os.path.join(self.tmp.name, od.COOLDOWN_FILE)

    def refuse(self, left=None, retry_after=None):
        return patch.object(od.urllib.request, "urlopen", side_effect=lambda req, timeout=0: (_ for _ in ()).throw(
            limit_error(req.full_url, left, retry_after)))

    def test_retry_after_sets_the_pause_within_bounds(self):
        import email.utils
        http_date = email.utils.formatdate(time.time() + 600, usegmt=True)
        for header, expect in (("300", 300), ("5", od.COOLDOWN_MIN), ("999999", od.COOLDOWN_MAX),
                               (http_date, 600), ("чепуха", od.COOLDOWN_BASE), ("²", od.COOLDOWN_BASE)):
            with self.subTest(header=header):
                if os.path.exists(self.cooldown):
                    os.unlink(self.cooldown)
                with self.refuse(retry_after=header):
                    with self.assertRaises(od.OpenDotaLimit):
                        od._req(od.API + "matches/1")
                with open(self.cooldown, encoding="utf-8") as f:
                    self.assertAlmostEqual(time.time() + expect, json.load(f)["until"], delta=5)

    def test_stubborn_429_raises_once_and_starts_cooldown(self):
        with self.refuse() as urlopen:
            with self.assertRaises(od.OpenDotaLimit) as caught:
                od._req(od.API + "matches/1")
        self.assertEqual(1 + od.LIMIT_RETRIES, urlopen.call_count)
        self.assertIn("лимит запросов исчерпан", str(caught.exception))
        self.assertNotIn("не отвечает", str(caught.exception))  # tools/catalog.retry такие тексты повторяет
        with open(self.cooldown, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(1, data["strikes"])
        self.assertAlmostEqual(time.time() + od.COOLDOWN_BASE, data["until"], delta=5)

    def test_429_on_parse_request_does_not_pause_everyone(self):
        with self.refuse():
            with self.assertRaises(od.OpenDotaLimit):
                od.post("request/1")
        self.assertFalse(os.path.exists(self.cooldown))  # заказ разбора не ставит общую паузу сбору всех игроков

    def test_cached_returns_last_answer_regardless_of_age(self):
        self.assertIsNone(od.cached("players/1"))
        with patch.object(od, "_req", return_value={"rank_tier": 55}):
            od.get("players/1", ttl=60)
        self.assertEqual({"rank_tier": 55}, od.cached("players/1"))

    def test_next_calls_exit_without_network_until_cooldown_ends(self):
        with self.refuse():
            with self.assertRaises(od.OpenDotaLimit):
                od._req(od.API + "matches/1")
        with patch.object(od.urllib.request, "urlopen") as urlopen:
            for url in ("matches/2", "players/1", "request/3"):
                with self.assertRaises(od.OpenDotaLimit):
                    od._req(od.API + url, "POST" if url.startswith("request") else "GET")
            urlopen.assert_not_called()

    def test_collect_style_loop_makes_one_burst_not_one_per_match(self):
        with self.refuse() as urlopen:
            for mid in range(150):
                with self.assertRaises(od.OpenDotaLimit):
                    od.get("matches/%d" % mid)
        self.assertEqual(1 + od.LIMIT_RETRIES, urlopen.call_count)  # было 4 вызова на каждый из 150 матчей

    def test_exhausted_day_header_sleeps_until_utc_midnight_without_retries(self):
        with self.refuse(left=0) as urlopen:
            with self.assertRaises(od.OpenDotaLimit):
                od._req(od.API + "matches/1")
        self.assertEqual(1, urlopen.call_count)
        with open(self.cooldown, encoding="utf-8") as f:
            until = json.load(f)["until"]
        self.assertEqual(5, until % 86400)
        self.assertTrue(time.time() < until <= time.time() + 86400 + 5)

    def test_cooldown_ends_then_request_goes_through_and_resets_strikes(self):
        od.atomic_write_json(self.cooldown, {"until": time.time() - 1, "strikes": 2})
        with patch.object(od.urllib.request, "urlopen", return_value=io.BytesIO(b'{"ok":1}')):
            self.assertEqual({"ok": 1}, od._req(od.API + "matches/1"))
        self.assertFalse(os.path.exists(self.cooldown))

    def test_repeated_refusals_double_the_pause_up_to_the_cap(self):
        od.atomic_write_json(self.cooldown, {"until": time.time() - 1, "strikes": 2})
        with self.refuse():
            with self.assertRaises(od.OpenDotaLimit):
                od._req(od.API + "matches/1")
        with open(self.cooldown, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(3, data["strikes"])
        self.assertAlmostEqual(time.time() + od.COOLDOWN_BASE * 4, data["until"], delta=5)
        od.atomic_write_json(self.cooldown, {"until": time.time() - 1, "strikes": 20})
        with self.refuse():
            with self.assertRaises(od.OpenDotaLimit):
                od._req(od.API + "matches/1")
        with open(self.cooldown, encoding="utf-8") as f:
            self.assertAlmostEqual(time.time() + od.COOLDOWN_MAX, json.load(f)["until"], delta=5)

    def test_one_minute_limit_recovers_after_a_retry(self):
        answers = [limit_error(od.API + "matches/1"), io.BytesIO(b'{"ok":2}')]

        def urlopen(req, timeout=0):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with patch.object(od.urllib.request, "urlopen", side_effect=urlopen):
            self.assertEqual({"ok": 2}, od._req(od.API + "matches/1"))
        self.assertFalse(os.path.exists(self.cooldown))

    def test_broken_cooldown_file_is_ignored(self):
        with open(self.cooldown, "w", encoding="utf-8") as f:
            f.write("{не json")
        with patch.object(od.urllib.request, "urlopen", return_value=io.BytesIO(b'[1]')):
            self.assertEqual([1], od._req(od.API + "matches/1"))


if __name__ == "__main__":
    unittest.main()
