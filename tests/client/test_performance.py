"""Оверлей не должен мешать FPS Доты: редкие перерисовки, редкая и ограниченная съёмка экрана, дешёвый GSI."""
import math
import os
import tempfile
import unittest
from unittest import mock

from tracker import overlay
from tracker import screen_draft as sd
from tests.client.test_overlay import BENCH, CONFIG, CONST, DRAFT_DATA, Clock, state
from tests.client.test_screen_draft import references, synthetic_strip


def model(clock, **kw):
    return overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={67: {"10": 0, "20": 0, "30": 0}},
                                item_ru={"radiance": "Radiance"}, last_goals={}, clock=clock, const=CONST,
                                draft_data=DRAFT_DATA, sample_path=None, **kw)


class ModelCostTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.m = model(self.clock)

    def test_irrelevant_changes_skip_recompute_but_keep_window_alive(self):
        st = state(10, 50)
        self.m.handle(st)
        f = self.m.frame()
        version = self.m.version
        for n in range(200):  # 50 секунд пакетов, где меняются только координаты и timestamp
            self.clock.t += 0.25
            noisy = dict(st, provider={"timestamp": n}, previously={"hero": {"xpos": n}},
                         hero=dict(st["hero"], xpos=n, health=900 - n))
            self.m.handle(noisy)
        self.assertEqual(self.m.version, version)
        self.assertIs(self.m.frame(), f)  # тот же объект из кэша — окну нечего делать
        self.assertTrue(self.m.frame()["visible"])  # отметка времени обновлялась: окно не спрятано как «нет данных»

    def test_relevant_change_rebuilds_frame(self):
        self.m.handle(state(10, 50))
        f = self.m.frame()
        self.m.handle(state(10, 51))
        self.assertIsNot(self.m.frame(), f)
        self.assertEqual(self.m.frame()["cs"]["lh"], 51)

    def test_cached_frame_still_hides_when_stale_and_after_post_game(self):
        self.m.handle(state(10, 50))
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += overlay.STALE_SEC + 1
        self.assertFalse(self.m.frame()["visible"])
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME))
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += overlay.POST_GAME_SEC - 5
        self.m.handle(dict(state(40, 200, game_state=overlay.POST_GAME), provider={"timestamp": 1}))
        self.clock.t += 6
        self.assertFalse(self.m.frame()["visible"])

    def test_core_item_time_tracked_on_packet(self):
        self.m.handle(state(21, 95, items={"slot2": {"name": "item_radiance"}}))
        self.assertEqual(self.m.core_done_at, 21)
        self.m.handle(state(25, 120))  # продал/положил в рюкзак — время сборки остаётся
        self.assertEqual(self.m.frame()["item"]["state"], "done")

    def test_broken_packet_is_logged_once_not_raised(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(overlay, "LOG_PATH", os.path.join(d, "o.log")):
            overlay._last_logged.clear()
            for _ in range(5):
                self.m.handle({"map": {"matchid": "1", "game_state": overlay.IN_GAME, "clock_time": "x"},
                               "hero": {"name": "npc_dota_hero_spectre"}, "player": {"last_hits": []}})
            with open(os.path.join(d, "o.log"), encoding="utf-8") as fh:
                self.assertEqual(len(fh.read().splitlines()), 1)
            overlay._last_logged.clear()


class RenderPlanTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.m = model(self.clock)

    def frame_at(self, *a, **kw):
        self.m.handle(state(*a, **kw))
        return self.m.frame()

    def test_plans(self):
        hidden = overlay.hidden_frame()
        f1 = self.frame_at(15, 70)
        self.assertEqual(overlay.render_plan(None, hidden), "hide")
        self.assertEqual(overlay.render_plan(None, f1), "full")
        self.assertEqual(overlay.render_plan(f1, f1), "none")
        self.assertEqual(overlay.render_plan(f1, f1, icons_same=False), "full")
        f2 = self.frame_at(15 + 1 / 60, 70)  # часы и таймер предмета ушли на секунду
        self.assertEqual(overlay.render_plan(f1, f2), "patch")
        f3 = self.frame_at(15 + 2 / 60, 74)  # крипы — тоже без перерисовки панели
        self.assertEqual(overlay.render_plan(f2, f3), "patch")
        f4 = self.frame_at(16, 74, deaths=4)  # появился блок смертей — меняется раскладка
        self.assertEqual(overlay.render_plan(f3, f4), "full")

    def test_whole_match_redraws_panel_rarely(self):
        """Минута за минутой с пакетом каждую секунду: панель целиком — единицы раз, остальное — тексты."""
        plans, last = {"none": 0, "patch": 0, "full": 0, "hide": 0}, None
        for sec in range(0, 35 * 60):
            self.clock.t += 1
            f = self.frame_at(sec / 60, int(sec / 60 * 5), deaths=sec // 600,
                              items={"slot0": {"name": "item_radiance"}} if sec > 1300 else None)
            plan = overlay.render_plan(last, f)
            plans[plan] += 1
            last = f if plan != "hide" else last
        self.assertLess(plans["full"], 15)
        self.assertGreater(plans["patch"], 1900)


class FakeStore:
    def __init__(self, refs):
        self.prepared = sd._prepare(refs)
        self.prefetches = 0

    def prefetch(self):
        self.prefetches += 1

    def features(self):
        return self.prepared


class CaptureScheduleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = references()
        cls.full = synthetic_strip(cls.refs)
        cls.empty = sd.Image(2048, 81, bytes((12, 14, 18)) * (2048 * 81))

    def screen(self, image):
        self.calls = []

        def capture(region=None):
            self.calls.append(region)
            return image
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = FakeStore(self.refs)
        return sd.ScreenDraft(store=self.store, capture=capture, cache_dir=tmp.name, threaded=False)

    def test_stops_for_good_once_enemies_confirmed(self):
        s = self.screen(self.full)
        s.start("1", "radiant")
        self.assertTrue(s.step())
        self.assertFalse(s.step())  # второй снимок подряд с 5 врагами — съёмка для матча закончена
        self.assertTrue(s.done)
        self.assertEqual(s.picks()["dire"], list(self.refs)[5:])
        for _ in range(50):  # GSI продолжает звать start — ничего не снимается
            s.start("1", "radiant")
            self.assertFalse(s.step())
        self.assertEqual(len(self.calls), sd.CONFIRM)
        s.reset("2")
        s.start("2", "radiant")
        self.assertTrue(s.step())  # новый матч — снова снимаем

    def partial(self, shown):
        flat = sd.Image(256, 144, bytes((12, 14, 18)) * (256 * 144))
        return synthetic_strip({"hero%02d" % i: self.refs["hero%02d" % i] if i in shown else flat for i in range(10)})

    def test_picks_accumulate_between_captures(self):
        # 05.12: на драфте часть слотов в одном снимке, часть в другом — раньше каждый снимок затирал прошлый
        frames = [self.partial({5, 6, 7}), self.partial({8, 9}), self.partial(set())]
        s = self.screen(None)
        s.capture = lambda region=None: frames.pop(0) if frames else self.empty
        s.start("1", "radiant")
        s.step()
        self.assertEqual(s.picks()["dire"], ["hero05", "hero06", "hero07"])
        s.step()
        self.assertEqual(s.picks()["dire"], list(self.refs)[5:])
        s.step()  # пустой снимок (смена экрана) не стирает уже найденных
        self.assertEqual(s.picks()["dire"], list(self.refs)[5:])

    def test_pregame_first_packet_without_match_id_has_small_budget(self):
        s = self.screen(self.empty)
        clock = Clock()
        s.clock = clock
        m = model(clock, screen_draft=s)
        m.handle(state(-1, game_state=overlay.PRE_GAME, match=""))
        # Одинаковые пакеты GSI не открывают новый бюджет.
        for _ in range(5):
            s.step()
            m.handle(state(-1, game_state=overlay.PRE_GAME, match=""))
        self.assertEqual(len(self.calls), sd.PREGAME_CAPTURES)

    def test_assigning_match_id_keeps_draft_capture_budget(self):
        s = self.screen(None)
        s.clock = Clock()
        m = model(s.clock, screen_draft=s)
        m.handle(state(0, game_state=overlay.HERO_SELECTION, match=""))
        for _ in range(sd.MAX_CAPTURES - 1):
            self.assertTrue(s.step())
        m.handle(state(0, game_state=overlay.STRATEGY_TIME, match="20"))
        self.assertFalse(s.step())  # последний разрешённый снимок сделан, дальше нельзя
        self.assertFalse(s.step())
        self.assertEqual(len(self.calls), 150)
        m.handle(state(0, game_state=overlay.HERO_SELECTION, match="21"))
        self.assertTrue(s.step())

    def test_capture_at_or_after_horn_is_blocked(self):
        clock = Clock()
        s = self.screen(None)
        s.clock = clock
        m = model(clock, screen_draft=s)
        m.handle(state(-0.05, game_state=overlay.PRE_GAME))
        clock.t += 3
        self.assertFalse(s.step())
        m.handle(state(0, game_state=overlay.PRE_GAME))
        m.handle(state(-0.05, game_state=overlay.PRE_GAME))
        self.assertFalse(s.step())
        self.assertEqual(self.calls, [])

    def test_capture_expires_without_gsi_and_at_horn(self):
        clock = Clock()
        s = self.screen(self.empty)
        s.clock = clock
        m = model(clock, screen_draft=s)
        m.handle(state(0, game_state=overlay.STRATEGY_TIME))
        self.assertTrue(s.step())
        clock.t += overlay.STALE_SEC + 1
        self.assertFalse(s.step())
        m.handle(state(-0.05, game_state=overlay.PRE_GAME))
        self.assertTrue(s.step())
        clock.t += 4
        m.handle(state(-0.05, game_state=overlay.PRE_GAME))
        self.assertFalse(s.step())
        m.handle(state(0, game_state=overlay.PRE_GAME))
        self.assertTrue(s.closed)
        self.assertEqual(len(self.calls), 2)

    def test_no_pregame_captures_once_confirmed(self):
        s = self.screen(self.full)
        s.start("1", "radiant")
        while s.step():
            pass
        s.start("1", "radiant", pregame=True)
        self.assertFalse(s.step())
        self.assertEqual(len(self.calls), sd.CONFIRM)

    def test_remembered_picks_do_not_count_as_confirmation(self):
        s = self.screen(self.full)
        s.start("1", "radiant")
        self.assertTrue(s.step())
        s.capture = lambda region: self.empty
        self.assertTrue(s.step())
        self.assertEqual(s.complete_count, 0)
        self.assertEqual(s.picks()["dire"], list(self.refs)[5:])

    def test_capture_error_clears_confirmation_and_can_retry(self):
        s = self.screen(self.full)
        capture = s.capture
        s.start("1", "radiant")
        s.step()
        with mock.patch.object(s, "capture", side_effect=OSError("capture")):
            self.assertTrue(s.step())
        self.assertEqual(s.complete_count, 0)
        self.assertEqual(s.picks()["dire"], list(self.refs)[5:])
        s.capture = capture
        self.assertTrue(s.step())
        self.assertFalse(s.step())

    def test_finish_saves_latest_frame_only_when_debug_enabled(self):
        s = self.screen(self.full)
        s.debug = True
        s.start("77", "radiant")
        s.step()
        s.capture = lambda region: self.empty
        s.step()
        s.finish()
        self.assertEqual(sd.read_bmp(os.path.join(s.cache_dir, "topbar_77.bmp")), self.full)
        self.assertEqual(sd.read_bmp(os.path.join(s.cache_dir, "topbar_77_last.bmp")), self.empty)

    def test_same_match_reset_and_finish_discard_capture_in_progress(self):
        for close in (False, True):
            with self.subTest(close=close):
                s = self.screen(self.full)
                s.debug = True
                s.start("1", "radiant")

                def capture(region):
                    if close:
                        s.finish()
                    else:
                        s.reset("1")
                        s.start("1", "radiant")
                    return self.full

                s.capture = capture
                s.step()
                self.assertEqual(s.picks()["dire"], [])
                self.assertIsNone(s.last_image)
                self.assertEqual(s.complete_count, 0)
                self.assertEqual(os.listdir(s.cache_dir), [])

    def test_hard_cap_per_match(self):
        s = self.screen(None)
        s.start("1", "radiant")
        steps = 0
        while s.step():
            steps += 1
            self.assertLess(steps, 10 * sd.MAX_CAPTURES)
        self.assertEqual(len(self.calls), 150)
        s.start("1", "radiant")
        self.assertFalse(s.step())
        self.assertEqual(len(self.calls), 150)

    def test_finish_blocks_restart_in_same_match(self):
        s = self.screen(self.empty)
        s.start("1", "radiant")
        s.finish()
        s.start("1", "radiant")
        self.assertFalse(s.running)
        self.assertFalse(s.step())
        self.assertEqual(self.calls, [])

    def test_prefetch_once_and_start_is_cheap(self):
        s = self.screen(self.empty)
        for n in range(400):
            s.start("1", "dire")
        self.assertEqual(self.store.prefetches, 1)

    def test_capture_asks_only_for_slot_region(self):
        s = self.screen(self.empty)
        s.start("1", "radiant")
        s.step()
        x0, x1, y1 = self.calls[0]
        self.assertTrue(0 < x0 < 0.15 and 0.85 < x1 < 1 and 0.6 < y1 < 0.8)
        self.assertLess((x1 - x0) * y1, 0.65)  # меньше двух третей полосы

    def test_capture_interval_and_gap_after_slow_recognition(self):
        s = self.screen(None)
        clock = s.clock = Clock()
        times, durations = [], iter((0.125, 2.125, 0))
        start = clock.t

        def capture(region=None):
            times.append(clock.t - start)
            clock.t += next(durations)

        def wait(delay):
            clock.t += delay

        s.capture = capture
        s.start("1", "radiant")
        event = mock.Mock()
        event.is_set.side_effect = lambda: len(times) >= 3
        event.wait.side_effect = wait
        s._run(event)
        self.assertEqual(times, [0, 2, 5.125])

    def test_threaded_loop_ends_by_itself_and_respects_interval(self):
        s = self.screen(self.full)
        times = []
        real = s.capture
        s.capture = lambda region=None: (times.append(s.clock()), real(region))[1]
        with mock.patch.object(sd, "CAPTURE_SEC", 0.05), mock.patch.object(sd, "CAPTURE_MIN_GAP", 0.04):
            s.threaded = True
            s.start("1", "radiant")
            thread = s.thread
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(times), sd.CONFIRM)
        self.assertGreaterEqual(times[1] - times[0], 0.039)


class RegionCropTest(unittest.TestCase):
    def test_partial_strip_gives_identical_slots_and_result(self):
        refs = references()
        full = synthetic_strip(refs)
        x0, x1, y1 = sd.capture_region()
        ox = math.floor(x0 * full.width)
        w, h = math.ceil(x1 * full.width) - ox, math.ceil(y1 * full.height)
        rgb = b"".join(full.rgb[(y * full.width + ox) * 3:(y * full.width + ox + w) * 3] for y in range(h))
        part = sd.Image(w, h, rgb, ox=ox, fw=full.width, fh=full.height)
        for name in sd.LAYOUTS:
            for slot in sd.LAYOUTS[name]:
                self.assertEqual(sd.crop(part, slot), sd.crop(full, slot))
        self.assertEqual(sd.recognize(part, refs), sd.recognize(full, refs))
        padded = sd.full_strip(part)
        self.assertEqual((padded.width, padded.height), (full.width, full.height))
        row = full.width * 3
        self.assertEqual(padded.rgb[row * 5 + ox * 3:row * 5 + (ox + w) * 3], full.rgb[row * 5 + ox * 3:row * 5 + (ox + w) * 3])


class PortraitStoreCostTest(unittest.TestCase):
    def test_downloaded_portraits_are_not_requeued(self):
        with tempfile.TemporaryDirectory() as d:
            const = {"heroes": {"1": ["A", "/apps/dota2/images/dota_react/heroes/axe.png"]}}
            fetched = []
            store = sd.PortraitStore(const=const, cache_dir=d, fetch=lambda url: fetched.append(url))
            with open(store.file_for("axe"), "wb") as fh:
                fh.write(b"x")
            for _ in range(100):
                store.prefetch()
            self.assertEqual(store.pending, set())
            self.assertEqual(fetched, [])

    def test_features_cached_on_disk(self):
        from tests.client.test_screen_draft import make_png
        with tempfile.TemporaryDirectory() as d:
            const = {"heroes": {"1": ["A", "/apps/dota2/images/dota_react/heroes/axe.png"]}}
            rows = [b"".join(bytes((x * 9 % 256, y * 17 % 256, (x * y) % 256)) for x in range(40)) for y in range(24)]
            store = sd.PortraitStore(const=const, cache_dir=d, fetch=lambda url: None)
            with open(store.file_for("axe"), "wb") as fh:
                fh.write(make_png(40, 24, rows))
            first = store.features()
            self.assertEqual(set(first), {"axe"})
            self.assertIs(store.features(), first)  # без докачек — тот же словарь, без чтения файлов
            again = sd.PortraitStore(const=const, cache_dir=d, fetch=lambda url: None)
            with mock.patch.object(sd, "decode_png", side_effect=AssertionError("PNG не должен декодироваться")):
                self.assertEqual(again.features()["axe"], first["axe"])

    def test_failed_portrait_is_retried_without_restart(self):
        from tests.client.test_screen_draft import make_png
        rows = [b"".join(bytes((x * 9 % 256, y * 17 % 256, (x * y) % 256)) for x in range(40)) for y in range(24)]
        png = make_png(40, 24, rows)
        online = []
        now = [1000.0]

        def fetch(url):
            if not online:
                raise OSError("нет сети")
            return png

        with tempfile.TemporaryDirectory() as d:
            const = {"heroes": {"1": ["A", "/apps/dota2/images/dota_react/heroes/axe.png"]}}
            store = sd.PortraitStore(const=const, cache_dir=d, fetch=fetch, clock=lambda: now[0])
            self.assertEqual(store.features(), {})
            wait_idle(store)
            self.assertIn("axe", store.failed)
            online.append(True)
            now[0] += sd.RETRY_SEC + sd.MISSING_CHECK_SEC + 1
            store.features()  # недостающий портрет снова в очереди
            wait_idle(store)
            self.assertEqual(set(store.features()), {"axe"})

    def test_feature_cache_saved_rarely_while_downloading(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as d:
            store = sd.PortraitStore(const={"heroes": {}}, cache_dir=d, fetch=lambda url: None, clock=lambda: now[0])
            store._feature_cache, store._unsaved = {"axe": [[1, 1], [0.0]]}, True
            saves = []
            with mock.patch.object(store, "_save_feature_cache", side_effect=saves.append):
                store.pending = {"lion"}
                store._flush_feature_cache()   # первая запись — сразу
                store._unsaved = True
                store._flush_feature_cache()   # идёт докачка, 30 с не прошло — не пишем
                self.assertEqual(len(saves), 1)
                store.pending = set()
                store._flush_feature_cache()   # очередь опустела — дописываем
                self.assertEqual(len(saves), 2)


def wait_idle(store, timeout=5):
    import time
    deadline = time.monotonic() + timeout
    while store.pending and time.monotonic() < deadline:
        time.sleep(0.01)


class CaptureThreadTest(unittest.TestCase):
    def test_restart_right_after_stop_does_not_start_second_thread(self):
        import threading
        entered, release = threading.Event(), threading.Event()

        def capture(region=None):
            entered.set()
            release.wait(5)
            return None

        store = mock.Mock()
        store.features.return_value = {}
        with tempfile.TemporaryDirectory() as d:
            draft = sd.ScreenDraft(store=store, capture=capture, cache_dir=d)
            draft.start("1", "radiant")
            self.assertTrue(entered.wait(5))
            old = draft.thread
            draft.stop()
            draft.start("1", "radiant")  # старый поток ещё снимает — второй не заводим
            self.assertIsNone(draft.thread)
            release.set()
            old.join(5)
            draft.start("1", "radiant")
            self.assertIsNotNone(draft.thread)
            draft.stop()


class BenchSmokeTest(unittest.TestCase):
    def test_short_bench_counts(self):
        report = overlay.bench(minutes=3, recognized=True, out=lambda s: None)
        self.assertEqual(report["captures"], sd.CONFIRM)
        self.assertLess(report["plans"]["full"], 15)
        self.assertEqual(report["show_hide"], 2)


def tk_available():
    try:
        import tkinter
        root = tkinter.Tk()
        root.destroy()
        return True
    except Exception:  # noqa: BLE001 — нет tkinter или дисплея
        return False


@unittest.skipUnless(tk_available(), "нужен tkinter и дисплей")
class WindowPatchTest(unittest.TestCase):
    def test_seconds_tick_without_full_redraw_or_geometry(self):
        clock = Clock()
        m = model(clock)
        temp = self.enterContext(tempfile.TemporaryDirectory())
        icons = overlay.IconStore(const={}, cache_dir=temp, fetch=lambda u: None)
        win = overlay.OverlayWindow(m, x=10, y=10, icons=icons, backdrop="#334455")
        self.addCleanup(win.root.destroy)
        m.handle(state(15, 70))
        win.update(m.frame())
        self.assertEqual((win.stats["full"], win.stats["geometry"]), (1, 1))
        for sec in range(1, 30):
            clock.t += 1
            m.handle(state(15 + sec / 60, 70 + sec // 10))
            win.update(m.frame())
        self.assertEqual((win.stats["full"], win.stats["geometry"]), (1, 1))
        self.assertEqual(win.stats["patch"], 29)
        self.assertEqual(win.canvas.itemcget(win._live["clock"], "text"), "15:29")
        self.assertEqual(win.canvas.itemcget(win._live["cs_now"], "text"), "72")
        m.handle(state(16, 72, deaths=4))  # новый блок — полная перерисовка и новая высота
        win.update(m.frame())
        self.assertEqual((win.stats["full"], win.stats["geometry"]), (2, 2))


class StagePlanTest(unittest.TestCase):
    def test_stage_timer_patches_and_stage_change_redraws(self):
        from tracker import overlay
        stages = [{"until": 18, "mode": "пассивно", "goal": "a", "items": ["radiance"]},
                  {"until": None, "mode": "агрессивно", "goal": "b", "items": ["manta"]}]
        base = overlay.hidden_frame()
        base.update(visible=True, header={"hero": "Spectre", "hero_icon": None, "clock": "10:00"})
        f1 = dict(base, stage=overlay.stage_frame(stages, 19, set(), {"radiance": 18.2}, {}))
        f2 = dict(base, stage=overlay.stage_frame(stages, 20, set(), {"radiance": 18.2}, {}))
        f3 = dict(base, stage=overlay.stage_frame(stages, 20, {"radiance"}, {"manta": 24.8}, {}))
        self.assertEqual(overlay.render_plan(f1, f2), "patch")
        self.assertIn("stage_next", overlay.live_texts(f2))
        self.assertEqual(overlay.render_plan(f2, f3), "full")


if __name__ == "__main__":
    unittest.main()
