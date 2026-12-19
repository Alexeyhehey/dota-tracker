"""Очередь неотправленных сообщений: перезапуск, отсутствие сети, срок хранения, лимит размера."""
import os
import tempfile
import unittest

from tracker import account, outbox


class OutboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "data", "outbox.jsonl")
        self.sent = []

    def send(self, api_path, body):
        self.sent.append((api_path, body))

    def test_survives_restart_and_sends_in_order(self):
        outbox.add(self.path, "/a", {"n": 1}, now=100)
        outbox.add(self.path, "/b", {"n": 2}, now=101)
        self.assertEqual(outbox.flush(self.path, self.send, now=102), 2)  # читает с диска: это и есть «после перезапуска»
        self.assertEqual(self.sent, [("/a", {"n": 1}), ("/b", {"n": 2})])
        self.assertEqual(outbox.read(self.path, 102), [])
        self.assertEqual(outbox.flush(self.path, self.send, now=103), 0)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_network_failure_keeps_the_rest(self):
        for n in (1, 2, 3):
            outbox.add(self.path, "/a", {"n": n}, now=100)

        def flaky(api_path, body):
            if body["n"] == 2:
                raise OSError("нет сети")
            self.send(api_path, body)

        self.assertEqual(outbox.flush(self.path, flaky, now=101), 1)
        self.assertEqual([i["body"]["n"] for i in outbox.read(self.path, 101)], [2, 3])
        self.assertEqual(outbox.flush(self.path, self.send, now=102), 2)
        self.assertEqual([b["n"] for _, b in self.sent], [1, 2, 3])

    def test_unlinked_device_keeps_messages_for_later(self):
        outbox.add(self.path, "/a", {"n": 1}, now=100)

        def unlinked(api_path, body):
            raise account.Unlinked("нет привязки")

        self.assertEqual(outbox.flush(self.path, unlinked, now=101), 0)
        self.assertEqual(len(outbox.read(self.path, 101)), 1)

    def test_old_messages_are_dropped(self):
        outbox.add(self.path, "/a", {"n": 1}, now=0)
        outbox.add(self.path, "/a", {"n": 2}, now=outbox.TTL - 10)
        self.assertEqual(outbox.flush(self.path, self.send, now=outbox.TTL + 1), 1)
        self.assertEqual(self.sent, [("/a", {"n": 2})])
        outbox.add(self.path, "/a", {"n": 3}, now=0)
        self.assertEqual(outbox.flush(self.path, self.send, now=outbox.TTL), 0)  # ровно срок — уже просрочено
        self.assertEqual(os.path.getsize(self.path), 0)

    def test_size_limit_drops_oldest(self):
        items = [{"t": 1, "path": "/a", "body": {"n": n, "pad": "x" * 100}, "key": None} for n in range(50)]
        outbox.write(self.path, items, max_bytes=1000)
        kept = outbox.read(self.path, 2)
        self.assertLessEqual(os.path.getsize(self.path), 1000)
        self.assertGreater(len(kept), 3)
        self.assertEqual(kept[-1]["body"]["n"], 49)
        self.assertEqual([i["body"]["n"] for i in kept], list(range(50 - len(kept), 50)))

    def test_broken_lines_are_skipped(self):
        outbox.add(self.path, "/a", {"n": 1}, now=100)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("{оборванная строка\n[1, 2]\n{\"t\": \"вчера\"}\n")
        outbox.add(self.path, "/a", {"n": 2}, now=100)
        self.assertEqual([i["body"]["n"] for i in outbox.read(self.path, 100)], [1, 2])

    def test_match_end_is_queued_once_and_sent_when_possible(self):
        calls = []

        def offline(base, token_path, api_path, body):
            raise OSError("нет сети")

        def online(base, token_path, api_path, body):
            calls.append((base, token_path, api_path, body))

        args = (self.path, "https://example.com", "token.bin", 8123456789, "0.1.0")
        self.assertEqual(outbox.match_end(*args, now=100, call=offline), 0)
        self.assertEqual(outbox.match_end(*args, now=130, call=offline), 0)  # тот же матч второй раз не добавляется
        self.assertEqual(len(outbox.read(self.path, 130)), 1)
        self.assertEqual(outbox.match_end(self.path, "https://example.com", "token.bin", 8123456790, "0.1.0",
                                          now=200, call=online), 2)
        self.assertEqual([c[3]["match_id"] for c in calls], [8123456789, 8123456790])
        self.assertEqual(calls[0], ("https://example.com", "token.bin", "/api/v1/client/match_end",
                                    {"match_id": 8123456789, "ended_at": 100, "client_version": "0.1.0"}))

    def test_match_end_drops_rejected_and_keeps_429(self):
        calls = []

        def call_400(base, token_path, api_path, body):
            calls.append(("400", body["match_id"]))
            if body["match_id"] == 1001:
                raise account.Rejected(400)
            return {"ok": True}

        self.assertEqual(outbox.match_end(self.path, "https://example.com", "token.bin", 1001, "0.1.0",
                                          now=100, call=call_400), 1)
        self.assertEqual(outbox.read(self.path, 101), [])
        self.assertEqual(outbox.match_end(self.path, "https://example.com", "token.bin", 1002, "0.1.0",
                                          now=102, call=call_400), 1)
        self.assertEqual(calls, [("400", 1001), ("400", 1002)])

        def call_429(base, token_path, path, body, token=None):
            return 429, {}

        with tempfile.TemporaryDirectory() as t:
            tp = os.path.join(t, "tok")
            with open(tp, "wb") as f:
                f.write(b"x")
            orig_load = account.dpapi.load_token
            account.dpapi.load_token = lambda p: "t"
            try:
                with self.assertRaises(OSError) as cm:
                    account.call("https://example.com", tp, "/api/v1/client/usage", {}, post=call_429)
                self.assertNotIsInstance(cm.exception, account.Rejected)
                def call_400_resp(base, token_path, path, body, token=None):
                    return 400, {}
                with self.assertRaises(account.Rejected):
                    account.call("https://example.com", tp, "/api/v1/client/usage", {}, post=call_400_resp)
            finally:
                account.dpapi.load_token = orig_load


if __name__ == "__main__":
    unittest.main()
