"""Клиент сам сообщает серверу о конце матча: модель оверлея -> Reporter -> очередь -> сервер."""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from tracker import account, matchend, outbox, overlay

try:
    from client.test_account import AccountCase
    from client.test_overlay import BENCH, CONFIG, CONST, DRAFT_DATA, Clock, state
except ImportError:  # запуск как tests.test_matchend
    from tests.client.test_account import AccountCase
    from tests.client.test_overlay import BENCH, CONFIG, CONST, DRAFT_DATA, Clock, state

POST = overlay.POST_GAME
MATCH = "8123456789"


def inline(fn, *args):
    fn(*args)


def make_model(ender):
    return overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={67: {"10": 0, "20": 0, "30": 0}},
                                item_ru={}, last_goals={}, clock=Clock(), const=CONST, draft_data=DRAFT_DATA,
                                sample_path=None, ender=ender)


class LinkTest(unittest.TestCase):
    """«Данные игры пришли»: с первого пакета, без конца матча; пока не принято — повтор раз в минуту."""

    def model(self, answers):
        calls = []

        def linker():
            calls.append(1)
            return answers.pop(0)
        m = make_model(None)
        m.linker = linker
        return m, calls

    def test_first_packet_links_once(self):
        m, calls = self.model([True])
        for minute in (0, 1, 2):
            m.handle(state(minute, 0, match="0"))  # лобби с ботами: номера матча нет
        self.assertEqual(len(calls), 1)

    def test_retry_until_accepted_not_more_than_once_a_minute(self):
        m, calls = self.model([False, False, True])
        m.handle(state(1, 0))
        m.handle(state(2, 0))
        self.assertEqual(len(calls), 1)
        m.clock.t += overlay.LINK_RETRY_SEC
        m.handle(state(3, 0))
        m.clock.t += overlay.LINK_RETRY_SEC
        m.handle(state(4, 0))
        m.clock.t += overlay.LINK_RETRY_SEC
        m.handle(state(5, 0))
        self.assertEqual(len(calls), 3)

    def test_broken_linker_does_not_break_overlay(self):
        m = make_model(None)
        m.linker = lambda: 1 / 0
        with patch.object(overlay, "log_error") as log:
            m.handle(state(1, 0))
        self.assertEqual(log.call_count, 1)
        self.assertIsNotNone(m.seen_at)


class ModelTest(unittest.TestCase):
    """Когда модель просит сообщить о конце матча."""

    def setUp(self):
        self.sent = []
        self.m = make_model(self.sent.append)

    def play(self, match=MATCH, minutes=(5, 20)):
        for minute in minutes:
            self.m.handle(state(minute, minute * 5, match=match))

    def test_once_on_post_game(self):
        self.play()
        self.assertEqual(self.sent, [])
        for _ in range(3):
            self.m.handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertEqual(self.sent, [MATCH])

    def test_demo_zero_empty_and_custom_games_are_not_sent(self):
        for match in ("", "0", "demo", "12abc", "-5", str(2 ** 60)):
            self.m.handle(state(40, 200, game_state=POST, match=match))
        hero = state(40, 200, game_state=POST, match="77")
        hero["map"]["name"] = "hero_demo_main"
        self.m.handle(hero)
        custom = state(40, 200, game_state=POST, match="78")
        custom["map"]["customgamename"] = "x"
        self.m.handle(custom)
        self.assertEqual(self.sent, [])

    def test_no_ender_means_no_trouble(self):
        m = make_model(None)
        m.handle(state(5, 20, match=MATCH))
        m.handle({"provider": {}})
        m.handle(state(40, 200, game_state=POST, match=MATCH))

    def test_ender_error_does_not_break_the_overlay(self):
        def boom(match_id):
            raise OSError("диск")
        m = make_model(boom)
        with patch.object(overlay, "LOG_PATH", os.path.join(tempfile.mkdtemp(), "o.log")):
            m.handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertTrue(any(t.startswith("Игра окончена") for t, _ in m.frame()["lines"]))

    def test_leaving_to_the_menu_reports_the_unfinished_match_once(self):
        self.play()
        self.m.handle({"provider": {"timestamp": 1}})   # Dota в меню: карты в пакете нет
        self.m.handle({"provider": {"timestamp": 2}, "player": {"activity": "menu"}})
        self.assertEqual(self.sent, [MATCH])

    def test_next_match_reports_the_previous_unfinished_one(self):
        self.play()
        self.m.handle(state(3, 10, match="8123456800"))
        self.assertEqual(self.sent, [MATCH])
        self.m.handle(state(40, 200, game_state=POST, match="8123456800"))
        self.assertEqual(self.sent, [MATCH, "8123456800"])

    def test_finished_match_is_not_reported_again_as_left(self):
        self.play()
        self.m.handle(state(40, 200, game_state=POST, match=MATCH))
        self.m.handle({"provider": {"timestamp": 5}})
        self.m.handle(state(3, 10, match="8123456800"))
        self.assertEqual(self.sent, [MATCH])

    def test_reconnect_after_leaving_still_reports_the_real_end(self):
        self.play()
        self.m.handle({"provider": {"timestamp": 1}})
        self.play(minutes=(25,))
        self.m.handle({"provider": {"timestamp": 2}})   # вышел во второй раз: не дублируем
        self.play(minutes=(26,))
        self.m.handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertEqual(self.sent, [MATCH, MATCH])

    def test_pre_game_lobby_leave_with_demo_or_zero_id_is_ignored(self):
        self.m.handle(state(5, 10, match="0"))
        self.m.handle({"provider": {"timestamp": 1}})
        demo = state(5, 10, match="55")
        demo["map"]["name"] = "hero_demo_main"
        self.m.handle(demo)
        self.m.handle({"provider": {"timestamp": 2}})
        self.assertEqual(self.sent, [])


class ReporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = os.path.join(self.tmp.name, "outbox.jsonl")
        self.calls, self.online, self.fail, self.enabled, self.linked = [], True, None, True, True
        self.now = [0.0]
        p = patch.object(account, "linked", lambda path: self.linked)
        p.start()
        self.addCleanup(p.stop)
        self.r = matchend.Reporter("https://example.com", "token.bin", self.queue, "0.1.0",
                                   enabled=lambda: self.enabled, call=self.call, clock=lambda: self.now[0],
                                   spawn=inline)

    def call(self, base, token_path, api_path, body):
        if self.fail:
            raise self.fail
        self.calls.append((api_path, body["match_id"]))
        return self.reply

    reply = {"ok": True}

    def queued(self):
        return [i["body"]["match_id"] for i in outbox.read(self.queue, time.time())]

    def test_sent_and_status(self):
        self.assertIsNone(self.r.status())
        self.assertTrue(self.r.report(MATCH))
        self.assertEqual(self.calls, [("/api/v1/client/match_end", int(MATCH))])
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.r.status(), "Матч %s отправлен на разбор" % MATCH)

    def test_server_without_seat_or_consent_does_not_promise_analysis(self):
        """Сервер отвечает {"queued": false, "reason"}: матч дошёл, но «отправлен на разбор» было бы враньём."""
        for reason, text in (("seat", "бета по приглашениям, ты в очереди"), ("consent", "прими условия на сайте"),
                             ("later", "сервер не поставил его на разбор")):
            self.reply = {"ok": True, "queued": False, "reason": reason}
            self.r.report(MATCH)
            self.assertEqual(self.queued(), [])  # успех: в очереди не копится
            self.assertEqual(self.r.status(), "Матч %s не разобран: %s" % (MATCH, text) if reason != "later"
                             else "Матч %s получен, но %s" % (MATCH, text))
            self.assertNotIn("отправлен на разбор", self.r.status())
        self.reply = {"ok": True}  # место появилось — следующий матч снова «отправлен»
        self.r.report("8000000001")
        self.assertEqual(self.r.status(), "Матч 8000000001 отправлен на разбор")

    def test_reason_comes_also_from_a_later_flush(self):
        self.fail = OSError("нет сети")
        self.r.report(MATCH)
        self.fail, self.reply = None, {"ok": True, "queued": False, "reason": "consent"}
        self.r.flush()
        self.assertEqual(self.r.status(), "Матч %s не разобран: прими условия на сайте" % MATCH)

    def test_not_a_real_match_is_ignored(self):
        for bad in ("demo", "0", "", None, "7x", str(2 ** 60)):
            self.assertFalse(self.r.report(bad))
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(self.queue))

    def test_not_linked_or_switched_off_neither_sends_nor_queues(self):
        self.linked = False
        self.r.report(MATCH)
        self.enabled, self.linked = False, True
        self.r.report(MATCH)
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(self.queue))
        self.assertIsNone(self.r.status())

    def test_network_down_keeps_it_queued_then_flush_sends(self):
        self.fail = OSError("нет сети")
        self.r.report(MATCH)
        self.assertEqual(self.queued(), [int(MATCH)])
        self.assertEqual(self.r.status(), "Матч %s ждёт сети" % MATCH)
        self.fail = None
        self.r.flush()
        self.assertEqual(self.calls, [("/api/v1/client/match_end", int(MATCH))])
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.r.status(), "Матч %s отправлен на разбор" % MATCH)

    def test_flush_at_start_sends_what_the_previous_run_left(self):
        outbox.add(self.queue, matchend.MATCH_END, {"match_id": 5, "ended_at": 1, "client_version": "0"},
                   key="match:5")
        self.r.flush()
        self.assertEqual(self.calls, [(matchend.MATCH_END, 5)])
        self.assertEqual(self.queued(), [])

    def test_flush_with_empty_queue_does_nothing(self):
        self.r.flush()
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.r.status())

    def test_rate_limit_429_stays_queued_and_retries_later(self):
        self.fail = OSError("сервер ответил 429")
        self.r.report(MATCH)
        self.fail = None
        self.r.retry()                       # рано: ещё не прошло RETRY_SEC
        self.assertEqual(self.calls, [])
        self.now[0] += matchend.RETRY_SEC + 1
        self.r.retry()
        self.assertEqual(self.calls, [("/api/v1/client/match_end", int(MATCH))])
        self.r.retry()                       # всё ушло — повторов нет
        self.assertEqual(len(self.calls), 1)

    def test_unlinked_reply_keeps_the_message_and_does_not_raise(self):
        self.fail = account.Unlinked("отозвано")
        self.r.report(MATCH)
        self.assertEqual(self.queued(), [int(MATCH)])

    def test_same_match_twice_is_queued_once(self):
        self.fail = OSError("нет сети")
        self.r.report(MATCH)
        self.r.report(MATCH)
        self.assertEqual(self.queued(), [int(MATCH)])

    def test_unexpected_error_is_swallowed(self):
        self.fail = RuntimeError("что-то странное")
        self.assertTrue(self.r.report(MATCH))

    def test_default_spawn_runs_in_background(self):
        import threading
        done = threading.Event()
        r = matchend.Reporter("https://example.com", "token.bin", self.queue, "0.1.0",
                              call=lambda *a: done.set() or {"ok": True})
        r.report(MATCH)
        self.assertTrue(done.wait(5))
        for t in threading.enumerate():       # фоновый поток ещё дописывает очередь: дожидаемся до очистки папки
            if t.name == "match-end":
                t.join(5)


class EndToEndTest(AccountCase):
    """Настоящий сервер: привязываем устройство, играем матч через модель — на сервере появляется followup."""

    def reporter(self):
        queue = os.path.join(self.tmp.name, "client", "outbox.jsonl")
        r = matchend.Reporter(self.base, self.token_path, queue, "0.1.0", spawn=inline)
        return r, queue

    def followups(self):
        return [row[0] for row in self.db.execute("SELECT key FROM jobs WHERE kind='followup' ORDER BY id")]

    def test_post_game_creates_followup_on_the_server(self):
        self.assertTrue(self.link())
        r, queue = self.reporter()
        m = make_model(r.report)
        for minute in (0, 10, 30):
            m.handle(state(minute, minute * 5, match=MATCH))
        self.assertEqual(self.followups(), [])
        m.handle(state(40, 200, game_state=POST, match=MATCH))
        aid = self.db.execute("SELECT account_id FROM users").fetchone()[0]
        self.assertEqual(self.followups(), ["%d:%s:0" % (aid, MATCH)])
        self.assertEqual(outbox.read(queue, time.time()), [])
        self.assertEqual(r.status(), "Матч %s отправлен на разбор" % MATCH)

    def test_leaving_early_creates_followup_too(self):
        self.assertTrue(self.link())
        r, _ = self.reporter()
        m = make_model(r.report)
        m.handle(state(10, 50, match=MATCH))
        m.handle({"provider": {"timestamp": 1}})
        self.assertEqual(len(self.followups()), 1)

    def test_match_played_before_linking_is_not_sent_but_later_ones_are(self):
        r, queue = self.reporter()
        m = make_model(r.report)
        m.handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertFalse(os.path.exists(queue))
        self.assertTrue(self.link())
        m.handle(state(40, 200, game_state=POST, match="8123456800"))
        self.assertEqual(len(self.followups()), 1)

    def test_server_down_then_flush_after_it_is_back(self):
        self.assertTrue(self.link())
        r, queue = self.reporter()
        r.server = "http://127.0.0.1:1"      # сервер недоступен
        make_model(r.report).handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertEqual(self.followups(), [])
        self.assertEqual(len(outbox.read(queue, time.time())), 1)
        self.assertTrue(r.status().endswith("ждёт сети"))
        r.server = self.base
        r.flush()
        self.assertEqual(len(self.followups()), 1)
        self.assertEqual(outbox.read(queue, time.time()), [])

    def test_revoked_token_keeps_the_message_and_unlinks(self):
        self.assertTrue(self.link())
        self.db.execute("UPDATE devices SET revoked=1")
        r, queue = self.reporter()
        make_model(r.report).handle(state(40, 200, game_state=POST, match=MATCH))
        self.assertEqual(self.followups(), [])
        self.assertFalse(account.linked(self.token_path))


if __name__ == "__main__":
    unittest.main()
