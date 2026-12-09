"""Пути оверлея: по умолчанию как в клоне, переменные TRACKER_* переносят данные, кэш, логи и настройки."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROBE = ("import json, sys; sys.path.insert(0, 'tracker'); import coach, icons, overlay, paths, screen_draft, winprob; "
         "print(json.dumps({'data': paths.DATA_DIR, 'config': paths.CONFIG_PATH, 'coach_log': coach.LOG_PATH, "
         "'overlay_log': overlay.LOG_PATH, 'sample': overlay.SAMPLE_PATH, 'const': icons.CONST_PATH, "
         "'icons': icons.CACHE_DIR, 'portraits': screen_draft.PORTRAIT_CACHE, 'winprob': winprob.PATH}))")


def probe(extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRACKER_")}
    out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env={**env, **extra}, capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    return json.loads(out.stdout)


class PathsTest(unittest.TestCase):
    def test_defaults_are_the_clone_layout(self):
        j = os.path.join
        self.assertEqual(probe({}), {
            "data": j(ROOT, "docs", "data"), "config": j(ROOT, "config.json"),
            "coach_log": j(ROOT, ".cache", "coach.log"), "overlay_log": j(ROOT, ".cache", "overlay.log"),
            "sample": j(ROOT, ".cache", "gsi_draft_sample.json"), "const": j(ROOT, "docs", "data", "const.json"),
            "icons": j(ROOT, ".cache", "icons"), "portraits": j(ROOT, ".cache", "portraits"),
            "winprob": j(ROOT, "docs", "data", "winprob.json")})

    def test_environment_moves_everything_out_of_the_clone(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = os.path.join
            got = probe({"TRACKER_DATA_DIR": j(tmp, "d"), "TRACKER_CACHE_DIR": j(tmp, "c"),
                         "TRACKER_LOG_DIR": j(tmp, "l"), "TRACKER_CONFIG": j(tmp, "s.json")})
            self.assertEqual(got, {
                "data": j(tmp, "d"), "config": j(tmp, "s.json"), "coach_log": j(tmp, "l", "coach.log"),
                "overlay_log": j(tmp, "l", "overlay.log"), "sample": j(tmp, "c", "gsi_draft_sample.json"),
                "const": j(tmp, "d", "const.json"), "icons": j(tmp, "c", "icons"),
                "portraits": j(tmp, "c", "portraits"), "winprob": j(tmp, "d", "winprob.json")})
            for path in got.values():
                self.assertFalse(path.startswith(ROOT), path)

    def test_logs_follow_the_cache_unless_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = probe({"TRACKER_CACHE_DIR": tmp})
            self.assertEqual(got["overlay_log"], os.path.join(tmp, "overlay.log"))


if __name__ == "__main__":
    unittest.main()
