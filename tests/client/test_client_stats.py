"""Статистика клиента: настройка usage (бывшая live_events), очередь usage.jsonl, Stats, итоги обновлений,
строка в окне и путь до настоящего сервера."""
import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from tracker import account, installed, launcher, outbox, overlay, settings, stats

try:
    from client.test_account import AccountCase
except ImportError:  # запуск как tests.test_client_stats
    from tests.client.test_account import AccountCase


class TestSetting(unittest.TestCase):
    def test_old_key_is_kept_new_key_wins(self):
        self.assertIs(settings.clean({})["usage"], True)
        self.assertIs(settings.clean({"live_events": False})["usage"], False)
        self.assertIs(settings.clean({"live_events": False, "usage": True})["usage"], True)
        self.assertIs(settings.clean({"live_events": "нет"})["usage"], True)
        self.assertNotIn("live_events", settings.clean({"live_events": False}))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"live_events": False, "font": 20}, f)
            loaded = settings.load(path)
            self.assertEqual((loaded["usage"], loaded["font"]), (False, 20))
            self.assertIs(settings.load(settings.save(path, loaded) and path)["usage"], False)

    def test_window_row(self):
        form = {"capture": False, "winprob": True, "usage": False, "font": 13, "alpha": 0.87}
        view = installed.panel_view({"profile": None, "busy": False, "dota_ok": False, "gsi": "", "notes": {},
                                     "form": form, "restart": False, "idle": True, "checking": False,
                                     "pending": None, "version": "0.2.0"})
        row = next(r for r in view["rows"] if r["key"] == "usage")
        self.assertEqual((row["kind"], row["title"], row["on"]), ("toggle", "Отправлять обезличенную статистику", False))


    def test_one_switch_turns_off_match_end_too(self):
        """Одно согласие: usage=false выключает и статистику, и сообщение о конце матча."""
        with tempfile.TemporaryDirectory() as d:
            token = os.path.join(d, "token")
            with open(token, "w", encoding="utf-8") as f:
                f.write("t")
            client = SimpleNamespace(server="https://x", token_path=token, profile=Path(d),
                                     settings={"usage": False})
            reporter, usage, _ = overlay.server_senders(client, "0.2.0", False, False)
            with unittest.mock.patch.object(overlay.matchend.account, "linked", return_value=True):
                self.assertFalse(reporter._ready())
                self.assertFalse(usage.enabled())
                client.settings["usage"] = True
                self.assertTrue(reporter._ready())
                self.assertTrue(usage.enabled())


class TestQueue(unittest.TestCase):
    def test_call_rejected_is_oserror(self):
        def post(code):
            return lambda base, path, body, token: (code, {})
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(account.dpapi, "load_token",
                                                                            return_value="t"):
            for code in (400, 404):
                with self.assertRaises(account.Rejected) as cm:
                    account.call("https://x", os.path.join(d, "t"), "/p", {}, post=post(code))
                self.assertIsInstance(cm.exception, OSError)  # очередь конца матча ведёт себя как раньше
                self.assertEqual(cm.exception.code, code)
            for code in (429, 500):
                with self.assertRaises(OSError) as cm:
                    account.call("https://x", os.path.join(d, "t"), "/p", {}, post=post(code))
                self.assertNotIsInstance(cm.exception, account.Rejected)

    def test_flush_drops_rejected_and_keeps_offline(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "usage.jsonl")
            for n in (1, 2, 3):
                outbox.add(path, "/u", {"n": n}, now=100)
            sent = []

            def send(p, body):
                if body["n"] == 1:
                    raise account.Rejected(400)
                if body["n"] == 3:
                    raise OSError("нет сети")
                sent.append(body["n"])
            self.assertEqual(outbox.flush(path, send, now=100, drop=(account.Rejected,)), 2)
            self.assertEqual(sent, [2])
            self.assertEqual([i["body"]["n"] for i in outbox.read(path, 100)], [3])
            # без drop (очередь конца матча) отказ сервера оставляет сообщение, как раньше
            outbox.add(path, "/u", {"n": 1}, now=100)
            self.assertEqual(outbox.flush(path, send, now=100), 0)
            self.assertEqual(len(outbox.read(path, 100)), 2)


class TestStats(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.queue = os.path.join(tmp.name, "usage.jsonl")
        self.sent, self.on, self.linked = [], [True], [True]
        self.now = [86400 * 100]
        p = unittest.mock.patch.object(stats.account, "linked", lambda path: self.linked[0])
        p.start()
        self.addCleanup(p.stop)

        def call(base, token, path, body):
            self.sent.append((path, body))
            return {"ok": True}
        self.s = stats.Stats("https://x", "tok", self.queue, "0.2.1", enabled=lambda: self.on[0], call=call,
                             spawn=lambda fn, *a: fn(*a), clock=lambda: self.now[0])

    def bodies(self):
        return [b for _, b in self.sent]

    def test_game_link_once_per_run_and_retries_until_accepted(self):
        self.linked[0] = False  # клиент ещё не привязан: не принято, повторить позже
        self.assertFalse(self.s.game_link())
        self.assertEqual(self.sent, [])
        self.linked[0] = True
        self.assertTrue(self.s.game_link())
        self.assertTrue(self.s.game_link())
        self.assertEqual(self.sent, [(stats.USAGE, {"kind": "game_link", "version": "0.2.1"})])

    def test_overlay_match_once_and_fields(self):
        self.assertTrue(self.s.overlay_match(77, True, False))
        self.assertFalse(self.s.overlay_match(77, True, False))
        self.assertEqual(self.sent, [(stats.USAGE, {"kind": "overlay_match", "match_id": 77, "version": "0.2.1",
                                                    "picks": True, "winprob": False})])
        self.assertEqual(outbox.read(self.queue, time.time()), [])

    def test_error_code_without_text_and_daily_cap(self):
        exc = FileNotFoundError(2, "нет файла", "C:\\Users\\remi\\cache\\topbar.bmp")
        self.s.error("render", exc)
        self.assertEqual(self.bodies(), [{"kind": "client_error", "version": "0.2.1", "place": "draw",
                                          "code": "FileNotFoundError"}])
        self.assertNotIn("Users", json.dumps(self.sent))
        self.assertFalse(self.s.error("capture-debug", exc))  # не из списка мест
        self.assertFalse(self.s.error("publish", exc))
        for _ in range(30):
            self.s.error("gsi", KeyError("x"))
        self.assertEqual(len(self.sent), 20)
        self.now[0] += 86400
        self.assertTrue(self.s.error("capture", ValueError()))

    def test_switch_off_or_unlinked_sends_nothing(self):
        self.on[0] = False
        self.assertFalse(self.s.overlay_match(1, True, True))
        self.assertFalse(self.s.update("0.2.0", "0.2.1", True))
        self.on[0], self.linked[0] = True, False
        self.assertFalse(self.s.error("gsi", KeyError()))
        self.assertEqual(self.sent, [])
        self.assertFalse(os.path.exists(self.queue))

    def test_rejected_event_does_not_block_queue(self):
        def reject(base, token, path, body):
            raise account.Rejected(404)  # старый сервер без /api/v1/client/usage
        self.s.call = reject
        self.s.overlay_match(5, True, True)
        self.assertEqual(outbox.read(self.queue, time.time()), [])

        def offline(base, token, path, body):
            raise OSError("нет сети")
        self.s.call = offline
        self.s.update("0.2.0", "0.2.1", True)
        self.assertEqual(len(outbox.read(self.queue, time.time())), 1)  # подождёт сети

    def test_log_error_feeds_sink(self):
        got = []
        old = overlay.ERROR_SINK
        overlay.ERROR_SINK = lambda where, exc: got.append((where, type(exc).__name__))
        try:
            overlay._last_logged.pop("gsi-test", None)
            overlay.log_error("gsi-test", KeyError("k"))
        finally:
            overlay.ERROR_SINK = old
        self.assertEqual(got, [("gsi-test", "KeyError")])


class TestUpdateEvents(unittest.TestCase):
    def test_success_and_rollback_reported_once(self):
        v = installed.VERSION
        events, seen = installed.update_events({"pending": v, "current": "0.0.9", "bad": []}, [])
        self.assertEqual((events, seen), ([("0.0.9", v, True)], []))
        events, seen = installed.update_events({"pending": None, "current": v, "bad": ["9.9.9"]}, [])
        self.assertEqual((events, seen), ([(v, "9.9.9", False)], ["9.9.9"]))
        self.assertEqual(installed.update_events({"current": v, "bad": ["9.9.9"]}, seen)[0], [])
        self.assertEqual(installed.update_events({"current": v, "pending": None}, [])[0], [])

    def test_installed_reports_after_healthy(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "client.json").write_text(json.dumps({"server": "https://example.com",
                                                          "manifest": "https://example.com/m.json",
                                                          "release_keys": {"t": "01" * 32}}), encoding="utf-8")
            (root / "versions" / installed.VERSION).mkdir(parents=True)
            now = [0]
            client = installed.Installed(root, clock=lambda: now[0])
            client.check_updates = lambda: None
            state = launcher.load_state(root)
            state.update(current="0.0.1", pending=installed.VERSION)
            launcher.save_state(root, state)
            got = []
            client.stats = SimpleNamespace(update=lambda *a: got.append(a))
            now[0] = installed.HEALTHY_AFTER + 1
            client.tick(idle=False)
            self.assertEqual(got, [("0.0.1", installed.VERSION, True)])


class TestEndToEnd(AccountCase):
    """Клиентская Stats против настоящего сервера на 127.0.0.1: событие доходит и пишется по белому списку."""

    def test_overlay_match_reaches_server(self):
        self.assertTrue(self.link())
        queue = os.path.join(self.tmp.name, "usage.jsonl")
        s = stats.Stats(self.base, self.token_path, queue, "0.2.1", spawn=lambda fn, *a: fn(*a))
        s.overlay_match(8123456789, True, True)
        s.error("capture", OSError("C:\\Users\\remi\\x"))
        rows = [(r["kind"], json.loads(r["props"])) for r in self.db.execute("SELECT kind, props FROM usage")]
        self.assertEqual(rows, [("overlay_match", {"match_id": 8123456789, "version": "0.2.1", "picks": True,
                                                   "winprob": True}),
                                ("client_error", {"version": "0.2.1", "place": "capture", "code": "OSError"})])
        self.assertEqual(outbox.read(queue, time.time()), [])


if __name__ == "__main__":
    unittest.main()
