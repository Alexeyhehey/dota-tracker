"""Журнал оверлея: по нему без экрана видно, что пришло от игры, что показано и почему пики не распознаны."""
import io
import json
import os
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from types import SimpleNamespace

from tracker import overlay
from tracker import screen_draft as sd

try:
    from client.test_overlay import draft_state
except ImportError:
    from tests.client.test_overlay import draft_state

TRACES = {overlay.overlay_trace, sd.overlay_trace}  # при запуске тестов модуль может быть загружен под двумя именами


class TraceCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "logs", "overlay-trace.jsonl")
        for module in TRACES:
            module.configure(self.path)
            self.addCleanup(module.configure, None)
        self.trace = overlay.overlay_trace

    def events(self, kind=None):
        return [e for e in self.trace.read(self.path) if kind is None or e["kind"] == kind]

    def text(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.trace.main(["--file", self.path, *args])
        return out.getvalue()


class TraceFileTest(TraceCase):
    def test_events_are_json_lines_and_repeat_is_written_once(self):
        self.trace.emit("error", where="gsi", error="ValueError: плохо")
        self.assertTrue(self.trace.changed("gsi", ("a",), game_state="A"))
        self.assertFalse(self.trace.changed("gsi", ("a",), game_state="A"))
        self.assertTrue(self.trace.changed("gsi", ("b",), game_state="B"))
        with open(self.path, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh]
        self.assertEqual([r["kind"] for r in rows], ["error", "gsi", "gsi"])
        self.assertRegex(rows[0]["t"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}$")

    def test_file_is_capped_and_previous_part_is_still_read(self):
        self.trace.emit("frame", visible=True, lines=["первый"])
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(" " * self.trace.MAX_BYTES + "\n")
        self.trace.emit("frame", visible=True, lines=["второй"])
        self.assertLess(os.path.getsize(self.path), 1000)
        self.assertEqual([e["lines"] for e in self.events("frame")], [["первый"], ["второй"]])

    def test_file_stays_open_and_rotates_by_its_own_writes(self):
        with unittest.mock.patch.object(self.trace, "MAX_BYTES", 2000):
            for n in range(60):
                self.trace.emit("frame", visible=True, lines=["строка %d" % n])
                if n == 5:
                    handle = self.trace._fh
                    self.assertIsNotNone(handle)  # файл не открывается заново на каждую строку
                    self.assertEqual([e["lines"] for e in self.events("frame")][-1], ["строка 5"])  # читается открытым
            self.assertTrue(os.path.exists(self.path + ".1"))
            self.assertLessEqual(os.path.getsize(self.path), 2000 + 200)
            self.assertLessEqual(os.path.getsize(self.path + ".1"), 2000 + 200)
        frames = [e["lines"][0] for e in self.events("frame")]
        self.assertEqual(frames[-1], "строка 59")
        self.assertEqual(frames, ["строка %d" % n for n in range(60 - len(frames), 60)])  # без пропусков в хвосте
        self.assertIn("строка 59", self.text("--all"))

    def test_write_error_reopens_the_file_on_the_next_event(self):
        self.trace.emit("frame", visible=True, lines=["до"])
        self.trace._fh.close()  # файл закрылся под журналом (сбой диска и т. п.)
        self.trace.emit("frame", visible=True, lines=["потеряна"])  # не падает
        self.trace.emit("frame", visible=True, lines=["после"])
        self.assertEqual([e["lines"] for e in self.events("frame")], [["до"], ["после"]])

    def test_reconfigure_closes_the_file(self):
        self.trace.emit("frame", visible=True, lines=["раз"])
        self.trace.configure(None)
        self.assertIsNone(self.trace._fh)
        os.replace(self.path, self.path + ".moved")  # в Windows открытый файл не переименовать
        self.trace.configure(self.path)

    def test_disabled_trace_writes_nothing(self):
        for module in TRACES:
            module.configure(None)
        self.trace.emit("error", where="x", error="y")
        self.assertFalse(os.path.exists(self.path))


class CaptureTraceTest(TraceCase):
    def screen(self, capture, refs, debug=False):
        store = SimpleNamespace(references=lambda: refs, prefetch=lambda: None, pending=0)
        screen = sd.ScreenDraft(store=store, capture=capture, cache_dir=os.path.dirname(self.path), threaded=False,
                                debug=debug)
        screen.start(match_id="77")
        return screen

    def test_failed_shot_says_why_and_which_window_is_in_the_way(self):
        def capture(region=None):
            return sd._fail("полосу пиков перекрывает другое окно поверх Dota 2", client=[1920, 1080],
                            window={"class": "CEF-OSC-WIDGET", "title": "NVIDIA GeForce Overlay", "pid": 4242})
        self.screen(capture, {}).step()
        shot = self.events("capture")[-1]
        self.assertEqual((shot["n"], shot["match"]), (1, "77"))
        self.assertIn("перекрывает другое окно", shot["failed"])
        self.assertEqual(shot["window"]["title"], "NVIDIA GeForce Overlay")
        text = self.text("--all")
        self.assertIn("НЕ ПОЛУЧИЛСЯ — полосу пиков перекрывает другое окно", text)
        self.assertIn("NVIDIA GeForce Overlay", text)

    def test_shot_without_a_reason_is_still_reported(self):
        self.screen(lambda region=None: None, {}).step()
        self.assertEqual(self.events("capture")[-1]["failed"], "снимок пустой")

    def test_good_shot_lists_every_slot_of_both_layouts(self):
        refs = overlay._bench_portraits(sd, n=20)
        keys = ["hero%02d" % k for k in range(9)] + [None]
        strip = overlay._bench_strip(sd, refs, keys)
        screen = self.screen(lambda region=None: strip, refs)
        screen.step()
        shot = self.events("capture")[-1]
        self.assertEqual((shot["strip"], shot["references"]), ([2560, 100], 20))
        pick = next(layout for layout in shot["layouts"] if layout["name"] == "pick")
        self.assertEqual(len(pick["slots"]), 10)
        self.assertEqual([row[2] for row in pick["slots"]], ["ok"] * 9 + ["empty"])
        self.assertEqual(pick["slots"][0][:4], ["radiant", 0, "ok", "hero00"])
        self.assertEqual(shot["picks"], screen.picks() and {s: screen.picks()[s] for s in ("radiant", "dire")})
        text = self.text("--all")
        self.assertIn("раскладка «pick»: R1 распознан (hero00", text)
        self.assertIn("D5 пусто", text)

    def test_shot_method_and_time_are_in_the_trace_and_now_block(self):
        refs = overlay._bench_portraits(sd, n=20)
        strip = overlay._bench_strip(sd, refs, ["hero%02d" % k for k in range(10)])

        def capture(region=None):
            sd._tls.info = {"client": [2560, 1440], "through": [], "method": "окно (PrintWindow)", "ms": 3.2}
            return strip
        self.screen(capture, refs).step()
        shot = self.events("capture")[-1]
        self.assertEqual((shot["method"], shot["ms"]), ("окно (PrintWindow)", 3.2))
        now = self.text("--all").split("=== СЕЙЧАС")[1]
        self.assertIn("способ: окно (PrintWindow), 3.2 мс", now)

    def test_screen_fallback_says_why_the_window_was_not_used(self):
        def capture(region=None):
            return sd._fail("Dota 2 — не активное окно", method="экран (BitBlt)", ms=0.1,
                            window_failed="окно отдало пустой кадр (исключительный полноэкранный режим?)", window_ms=4.0)
        self.screen(capture, {}).step()
        now = self.text("--all").split("=== СЕЙЧАС")[1]
        self.assertIn("НЕ ПОЛУЧИЛСЯ — Dota 2 — не активное окно · способ: экран (BitBlt), 0.1 мс", now)
        self.assertIn("само окно не снялось: окно отдало пустой кадр", now)

    def test_debug_keeps_the_strip_of_a_nearly_full_draft_with_an_unread_slot(self):
        refs = overlay._bench_portraits(sd, n=20)
        strip = overlay._bench_strip(sd, refs, ["hero%02d" % k for k in range(9)] + [None])
        folder = os.path.dirname(self.path)
        self.screen(lambda region=None: strip, refs).step()
        self.assertFalse(os.path.exists(os.path.join(folder, "topbar_77_partial.bmp")))  # без отладки на диск ничего
        self.screen(lambda region=None: strip, refs, debug=True).step()
        saved = sd.read_bmp(os.path.join(folder, "topbar_77_partial.bmp"))
        self.assertEqual((saved.width, saved.height), (strip.width, strip.height))

    def test_end_of_capture_is_explained(self):
        refs = overlay._bench_portraits(sd, n=20)
        strip = overlay._bench_strip(sd, refs, ["hero%02d" % k for k in range(10)])
        screen = self.screen(lambda region=None: strip, refs)
        allowed = ("разрешена", "фаза STRATEGY", "77")
        self.assertTrue(self.trace.changed("capture", allowed, decision="разрешена", why="фаза STRATEGY", match="77"))
        for _ in range(sd.CONFIRM + 2):
            screen.step()
        done = [e for e in self.events("capture") if e.get("decision") == "завершена"]
        self.assertEqual(len(done), 1)
        self.assertIn("подтверждены", done[0]["why"])
        # Оверлей повторяет своё решение на каждом пакете игры: после «завершена» оно не должно записаться снова.
        self.assertFalse(self.trace.changed("capture", allowed, decision="разрешена", why="фаза STRATEGY", match="77"))
        self.assertEqual(self.events("capture")[-1]["decision"], "завершена")


class ModelTraceTest(TraceCase):
    def test_game_phase_and_capture_decision_are_logged_once(self):
        screen = SimpleNamespace(version=0, start=lambda **kw: None, stop=lambda: None, finish=lambda: None,
                                 reset=lambda match_id=None: None,
                                 picks=lambda: {"slots": {"radiant": {}, "dire": {}}})
        model = overlay.OverlayModel(config={}, bench={}, levels={}, item_ru={}, last_goals={}, const={"heroes": {}},
                                     screen_draft=screen)
        first = draft_state(overlay.HERO_SELECTION, [])
        model.handle(first)
        model.handle(first)
        model.handle(draft_state(overlay.STRATEGY_TIME, []))
        phases = [e["game_state"] for e in self.events("gsi")]
        self.assertEqual(phases, [overlay.HERO_SELECTION, overlay.STRATEGY_TIME])
        event = self.events("gsi")[0]
        self.assertEqual((event["match"], event["team"], event["enemies_gsi"]), ("9", "radiant", 0))
        self.assertIn("map", event["sections"])
        decisions = [(e["decision"], e["why"]) for e in self.events("capture")]
        self.assertEqual(decisions[0], ("разрешена", "фаза " + overlay.HERO_SELECTION))
        self.assertIn("СЪЁМКА ПИКОВ: разрешена", self.text("--all"))

    def test_error_in_the_loop_reaches_the_trace(self):
        overlay._last_logged.pop("trace-test", None)
        with unittest.mock.patch.object(overlay, "LOG_PATH", os.path.join(os.path.dirname(self.path), "overlay.log")):
            overlay.log_error("trace-test", ValueError("сломалось"))
        self.assertEqual(self.events("error")[-1]["error"], "ValueError: сломалось")


class FrameTraceTest(TraceCase):
    def window(self):
        return SimpleNamespace(_traced=None, _traced_key=None, _traced_at=-1.0,
                               root=SimpleNamespace(winfo_geometry=lambda: "320x200+8+140"))

    def test_screen_text_is_logged_when_it_changes(self):
        win = self.window()
        frame = {"visible": True, "lines": [("Spectre · выбор героев", "#fff"), ("Пики врагов 0/5 · ждём данные", "#aaa")]}
        overlay.OverlayWindow._trace_frame(win, frame)
        overlay.OverlayWindow._trace_frame(win, dict(frame))  # тот же текст в новом объекте кадра
        win._traced_at = -1.0
        overlay.OverlayWindow._trace_frame(win, {"visible": False, "lines": []})
        frames = self.events("frame")
        self.assertEqual([f["visible"] for f in frames], [True, False])
        self.assertEqual(frames[0]["lines"][1], "Пики врагов 0/5 · ждём данные")
        self.assertEqual(frames[0]["geometry"], "320x200+8+140")
        text = self.text("--all")
        self.assertIn("    | Пики врагов 0/5 · ждём данные", text)
        self.assertIn("=== СЕЙЧАС", text)
        self.assertIn("ЭКРАН: оверлей спрятан", text.split("=== СЕЙЧАС")[1])

    def test_ticking_clock_alone_does_not_fill_the_trace(self):
        win = self.window()
        for second in range(38, 41):
            win._traced_at = -1.0
            overlay.OverlayWindow._trace_frame(win, {
                "visible": True, "header": {"hero": "Spectre", "clock": "0:%d" % second},
                "lines": [("Spectre · 0:%d" % second, "#fff"), ("Крипы 0 / 3 (−3)", "#fff")]})
        self.assertEqual([f["lines"][0] for f in self.events("frame")], ["Spectre · 0:38"])

    def test_frames_are_not_written_more_than_once_a_second(self):
        win = self.window()
        overlay.OverlayWindow._trace_frame(win, {"visible": True, "lines": [("Spectre · 5:00", "#fff"), ("Крипы 10", "#fff")]})
        later = {"visible": True, "lines": [("Spectre · 5:01", "#fff"), ("Крипы 11", "#fff")]}
        overlay.OverlayWindow._trace_frame(win, later)
        self.assertEqual(len(self.events("frame")), 1)
        win._traced_at -= 2  # прошла секунда: следующий такт дописывает последний кадр
        overlay.OverlayWindow._trace_frame(win, later)
        self.assertEqual(self.events("frame")[-1]["lines"][1], "Крипы 11")


if __name__ == "__main__":
    unittest.main()
