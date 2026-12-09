"""Распознавание драфта, когда оверлей рисуется внутри кадра игры (монитор производительности Steam, RTSS/Afterburner).

Настоящие полосы матчей 09.12 (2560×1440, 125 %) лежат ужатыми в tests/fixtures/occlusion (tools/occlusion_fixtures.py),
там же образцы портретов всех героев. Синтетика — плашки и текст поверх чистой настоящей полосы.
"""
import gzip
import lzma
import os
import random
import struct
import time
import unittest

from tracker import screen_draft as sd

FIXTURES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "occlusion")
# Матч 9129596070: Radiant по полосе, Dire по полосе (Sand King — по глазам: OpenDota ещё не отдал матч).
OSD_TRUTH = {"radiant": {0: "lion", 1: "sniper", 2: "warlock", 3: "razor", 4: "juggernaut"},
             "dire": {0: "spectre", 1: "bounty_hunter", 2: "sand_king", 3: "oracle", 4: "necrolyte"}}
CLEAN_TRUTH = {"radiant": {0: "chaos_knight", 1: "bloodseeker", 2: "nevermore", 3: "oracle", 4: "dazzle"},
               "dire": {0: "spectre", 1: "skeleton_king", 2: "crystal_maiden", 3: "necrolyte", 4: "jakiro"}}
# Лобби с ботами 09.12, клиент 0.1.11, стадия планирования: монитор производительности Steam (полный, левый верхний
# угол) закрывает верх всех пяти портретов Radiant — видно 64 %. Состав сверен по самой полосе и драфту без монитора.
STEAM_TRUTH = {"radiant": {0: "phantom_assassin", 1: "lina", 2: "vengefulspirit", 3: "omniknight", 4: "lion"},
               "dire": {0: "spectre", 1: "axe", 2: "death_prophet", 3: "zuus", 4: "jakiro"}}
# Портреты, которые и без оверлея читаются с отрывом меньше 400 (Spectre 289, Necrophos 360, Jakiro 151): при закрытой
# части их честно не узнаём («close»/«far»), ложными они не становятся — это проверяется для всех.
WEAK_WHEN_CLEAN = {"spectre", "necrolyte", "jakiro"}


def load_strip(name):
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        data = lzma.decompress(fh.read())
    width, height = struct.unpack_from("<HH", data)
    delta, row = data[4:], width * 3
    rgb = bytearray(delta)
    for i in range(row, len(rgb)):
        rgb[i] = (rgb[i] + rgb[i - row]) & 255
    return sd.Image(width, height, bytes(rgb))


def load_references():
    with open(os.path.join(FIXTURES, "portraits.bin.gz"), "rb") as fh:
        data = gzip.decompress(fh.read())
    refs, pos, size = {}, 0, sd.SAMPLE_W * sd.SAMPLE_H * 3
    while pos < len(data):
        length = data[pos]
        key = data[pos + 1:pos + 1 + length].decode()
        pos += 1 + length
        refs[key] = sd._signature_small(sd.Image(sd.SAMPLE_W, sd.SAMPLE_H, data[pos:pos + size]))[1]
        pos += size
    return refs


GLYPH_COLOURS = ((235, 235, 235), (214, 205, 120), (90, 200, 90), (170, 140, 210))


def draw_overlay(image, x0, x1, y0, y1, background=True, seed=0):
    """Плашка счётчика FPS: тёмный полупрозрачный фон (как у RTSS) и строка «текста» — штрихи символов шириной 8 px.
    background=False — только текст, как у счётчиков без подложки."""
    rng = random.Random(seed)
    rgb = bytearray(image.rgb)
    w = image.width
    for y in range(max(0, y0), min(image.height, y1)):
        for x in range(max(0, x0), min(w, x1)):
            p = (y * w + x) * 3
            if background:
                rgb[p:p + 3] = bytes(round(v * 0.15 + 8) for v in rgb[p:p + 3])
    top, bottom = y0 + (y1 - y0) // 5, y1 - (y1 - y0) // 5
    x = x0 + 4
    while x + 8 < x1:
        colour = bytes(rng.choice(GLYPH_COLOURS))
        if rng.random() < 0.2:  # пробел
            x += 8
            continue
        strokes = [(x + rng.randrange(6), top, 2, bottom - top),
                   (x, top + rng.randrange(max(1, bottom - top - 1)), 7, 2),
                   (x + rng.randrange(6), top + (bottom - top) // 2, 2, (bottom - top) // 2)]
        for sx, sy, sw, sh in strokes:
            for yy in range(max(0, sy), min(image.height, sy + sh)):
                for xx in range(max(0, sx), min(w, sx + sw)):
                    p = (yy * w + xx) * 3
                    rgb[p:p + 3] = colour
        x += 9
    return sd.Image(image.width, image.height, bytes(rgb))


def covered_share(image, slot, y0, y1):
    """Доля строк внутренней части слота, которые закрывает плашка y0..y1."""
    _x0, top, _x1, bottom = sd._box(image, slot)
    return max(0, min(bottom, y1) - max(top, y0)) / (bottom - top)


def read(image, refs, **options):
    return sd.recognize(image, refs, with_slots=True, **options)


class RealStripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = load_references()

    def assert_no_false_heroes(self, slots, truth):
        for side in ("radiant", "dire"):
            for pos, key in slots[side].items():
                self.assertEqual(key, truth[side][pos], "%s слот %d: ложный герой" % (side, pos))

    def test_rtss_counter_over_radiant_portraits(self):
        # Живая игра 09.12, клиент 0.1.10: монитор Steam на строках 9–32 поверх верхней трети пяти портретов Radiant.
        # До правки Razor («far», 1230) и Juggernaut («close») не читались. Sand King (Dire, без оверлея) — «close»
        # против Invoker (379 и 430) и без оверлея: это не про перекрытие, ложным он стать не должен.
        result = read(load_strip("osd_9129596070.strip.xz"), self.refs)
        self.assertEqual(result["slots"]["radiant"], OSD_TRUTH["radiant"])
        self.assert_no_false_heroes(result["slots"], OSD_TRUTH)
        self.assertGreaterEqual(len(result["slots"]["dire"]), 4)
        self.assertEqual(set(result["masked"]["radiant"]), set(range(5)))
        self.assertEqual(result["masked"]["dire"], {})

    def test_live_steam_performance_monitor_over_radiant(self):
        # Живой кадр PrintWindow: монитор Steam рисуется внутри кадра Dota, съёмка окна его не убирает.
        result = read(load_strip("steam_9129668942.strip.xz"), self.refs)
        self.assertEqual(result["slots"], STEAM_TRUTH)
        self.assertEqual(set(result["masked"]["radiant"]), set(range(5)))
        self.assertEqual(result["masked"]["dire"], {})

    def test_rtss_counter_over_empty_slots_gives_no_heroes(self):
        # Тот же счётчик над пустыми слотами начала драфта: раньше часть слотов была «dark naga_siren 1156».
        report = []
        result = read(load_strip("osd_empty_9129596070.strip.xz"), self.refs, report=report)
        self.assertEqual(result["slots"], {"radiant": {}, "dire": {}})
        pick = next(entry for entry in report if entry["name"] == "pick")
        self.assertLessEqual(pick["band"][0], 14)  # внутренняя часть слота начинается со строки 14
        self.assertGreaterEqual(pick["band"][1], 32)

    def test_clean_strip_reads_as_before(self):
        result = read(load_strip("clean_9129593361.strip.xz"), self.refs)
        self.assertEqual(result["slots"], CLEAN_TRUTH)
        self.assertEqual(result["masked"], {"radiant": {}, "dire": {}})

    def test_confirmed_heroes_and_own_hero_are_not_offered_to_a_covered_slot(self):
        strip = load_strip("osd_9129596070.strip.xz")
        hints = {"confirmed": {"radiant": {0: "razor"}, "dire": {}}, "own": ("dire", "juggernaut")}
        result = read(strip, self.refs, hints=hints)
        # Razor подтверждён в R1 (так не бывает, но проверяем сужение), Juggernaut — свой герой игрока за Dire:
        # закрытые слоты R4 и R5 не могут стать ими и не становятся кем-то ещё.
        self.assertNotIn(3, result["slots"]["radiant"])
        self.assertNotIn(4, result["slots"]["radiant"])
        self.assertEqual(result["slots"]["radiant"][2], "warlock")


class SyntheticOverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = load_references()
        cls.clean = load_strip("clean_9129593361.strip.xz")

    def check(self, image, band, layout_slots=range(10), recognise_from=0.5):
        result = read(image, self.refs)
        for index in layout_slots:
            side, pos = ("radiant" if index < 5 else "dire"), index % 5
            got = result["slots"][side].get(pos)
            if got is not None:
                self.assertEqual(got, CLEAN_TRUTH[side][pos], "ложный герой в %s%d при %s" % (side, pos, band))
            if (band and CLEAN_TRUTH[side][pos] not in WEAK_WHEN_CLEAN
                    and 1 - covered_share(image, sd.LAYOUTS["pick"][index], *band) >= recognise_from):
                self.assertEqual(got, CLEAN_TRUTH[side][pos], "не прочитан %s%d (видно ≥ 50 %%) при %s" % (side, pos, band))
        return result

    def test_dark_band_of_different_heights_and_places(self):
        cases = [(8, 32, 270, 1300), (14, 30, 900, 1700), (40, 72, 270, 1100), (20, 44, 1400, 2300),
                 (5, 50, 600, 2000), (30, 62, 270, 2300), (14, 60, 1450, 2000)]
        for n, (y0, y1, x0, x1) in enumerate(cases):
            with self.subTest(rows=(y0, y1), cols=(x0, x1)):
                image = draw_overlay(self.clean, x0, x1, y0, y1, seed=n)
                inside = [i for i, slot in enumerate(sd.LAYOUTS["pick"])
                          if sd._box(image, slot)[0] < x1 and sd._box(image, slot)[2] > x0]
                self.check(image, (y0, y1), inside)
                self.check(image, None)

    def test_text_without_background_gives_no_false_heroes(self):
        for n, (y0, y1) in enumerate([(10, 26), (30, 46), (50, 70)]):
            with self.subTest(rows=(y0, y1)):
                self.check(draw_overlay(self.clean, 270, 2300, y0, y1, background=False, seed=n), None)

    def test_mostly_covered_portrait_is_reported_not_guessed(self):
        image = draw_overlay(self.clean, 270, 1100, 5, 66, seed=7)
        report = []
        result = read(image, self.refs, report=report)
        pick = next(entry for entry in report if entry["name"] == "pick")
        radiant = [row for row in pick["slots"] if row[0] == "radiant"]
        self.assertTrue(all(row[2] == "covered" for row in radiant), radiant)
        self.assertEqual(result["slots"]["radiant"], {})
        self.assertEqual(result["slots"]["dire"], CLEAN_TRUTH["dire"])

    def test_digits_that_change_between_frames_are_masked_over_the_draft(self):
        # Цифры FPS без подложки в одном углу портрета меняются от кадра к кадру — клетки копятся и закрываются.
        state = {}
        first = None
        for frame in range(4):
            image = draw_overlay(self.clean, 300, 330, 16, 30, background=False, seed=frame)
            result = read(image, self.refs, state=state)
            first = first or result
            self.assertEqual(result["slots"]["radiant"].get(0), "chaos_knight")
        self.assertEqual(first["masked"]["radiant"], {})
        self.assertLess(result["masked"]["radiant"][0], 1.0)


def solid_bar(image, y0, y1, colour):
    """Непрозрачная однотонная полоса во всю ширину (панель Xbox или NVIDIA, уведомление, фон счётчика без букв)."""
    rgb = bytearray(image.rgb)
    row = bytes(colour) * image.width
    for y in range(max(0, y0), min(image.height, y1)):
        rgb[y * image.width * 3:(y + 1) * image.width * 3] = row
    return sd.Image(image.width, image.height, bytes(rgb))


class AfterReviewTest(unittest.TestCase):
    """Рецензия 09.12 (reports/E-review-occlusion.md)."""

    @classmethod
    def setUpClass(cls):
        cls.refs = load_references()
        cls.clean = load_strip("clean_9129593361.strip.xz")

    def test_solid_bar_without_text_gives_no_false_heroes(self):
        # Было и в main: белая полоса y16–28 читала dire3 как Death Prophet; 35 ложных на 108 положений.
        read = 0
        for y0 in range(0, 70, 6):
            for colour in ((255, 255, 255), (20, 20, 20), (60, 60, 60)):
                with self.subTest(rows=(y0, y0 + 12), colour=colour):
                    result = sd.recognize(solid_bar(self.clean, y0, y0 + 12, colour), self.refs,
                                                       with_slots=True)["slots"]
                    for side in ("radiant", "dire"):
                        for pos, key in result[side].items():
                            self.assertEqual(key, CLEAN_TRUTH[side][pos], "ложный герой %s%d" % (side, pos))
                    read += sum(len(slots) for slots in result.values())
        self.assertGreater(read, 200)  # из 360 слотов — большая часть читается

    def test_excluded_hero_nearest_to_a_covered_slot_leaves_it_empty(self):
        # Исключённый (подтверждённый в другом слоте) ближе всех — отрыв отрицательный, а не отрыв до третьего.
        visible = [True] * sd.CELLS
        visible[:sd.SAMPLE_W * 4] = [False] * (sd.SAMPLE_W * 4)
        small = sd.resize_rgb(sd.crop(self.clean, sd.LAYOUTS["pick"][3]))  # Oracle
        verdict, key, _distance, margin, _deviation = sd._judge_partial(small, visible, self.refs, set())
        self.assertEqual((verdict, key), ("ok", "oracle"))
        verdict, key, _distance, margin, _deviation = sd._judge_partial(small, visible, self.refs, {"oracle"})
        self.assertIn(verdict, ("close", "far"))
        self.assertLess(margin, 0)

    def test_frame_with_a_mask_per_slot_is_not_much_slower_than_a_clean_one(self):
        # Мигание у каждого слота своё: было 133 мс против 50 у чистого кадра.
        rng = random.Random(1)

        def state():
            return {name: {i: {"key": "x", "lumas": [0.0] * sd.CELLS,
                               "hits": [sd.FLICKER_HITS if rng.random() < 0.3 else 0 for _ in range(sd.CELLS)]}
                           for i in range(10)} for name in sd.LAYOUTS}

        def median(make):
            times = []
            for _ in range(3):
                options = make()
                started = time.perf_counter()
                sd.recognize(self.clean, self.refs, with_slots=True, **options)
                times.append(time.perf_counter() - started)
            return sorted(times)[1]

        self.assertLess(median(lambda: {"state": state()}), 1.5 * median(dict))

    def test_flicker_of_a_previous_portrait_is_forgotten_when_the_slot_changes(self):
        memory = {}
        small = sd.resize_rgb(sd.crop(self.clean, sd.LAYOUTS["pick"][0]))
        sd._remember(memory, 0, None, small)
        memory[0]["hits"][5] = sd.FLICKER_HITS  # мигало, пока слот был пуст (анимация выбора)
        self.assertEqual(sd._flicker_cells(memory, 0), [5])
        sd._remember(memory, 0, "chaos_knight", small)  # выбран герой — другой портрет
        self.assertEqual(sd._flicker_cells(memory, 0), [])


class ScreenDraftOverlayTest(unittest.TestCase):
    def test_covered_enemy_slot_is_reported_and_overlay_remembered(self):
        refs = load_references()
        image = draw_overlay(load_strip("clean_9129593361.strip.xz"), 1400, 2300, 5, 66, seed=3)
        screen = sd.ScreenDraft(store=FakeStore(refs), capture=lambda **options: image, threaded=False)
        screen.start("1", "radiant", own_hero="chaos_knight")
        screen.step()
        self.assertFalse(screen.picks()["overlay"])  # один кадр — ещё не повод для совета
        screen.step()
        picks = screen.picks()
        self.assertEqual(picks["occluded"]["dire"], [0, 1, 2, 3, 4])
        self.assertEqual(picks["occluded"]["radiant"], [])
        self.assertTrue(picks["overlay"])
        screen.reset("2")
        self.assertTrue(screen.picks()["overlay"])  # совет в окне — на весь запуск, не на матч


class FakeStore:
    def __init__(self, refs):
        self.refs = refs

    def prefetch(self):
        pass

    def features(self):
        return self.refs


if __name__ == "__main__":
    unittest.main()


def resize_reference(image, width=sd.SAMPLE_W, height=sd.SAMPLE_H):
    """resize_rgb до 09.12 (срезы байтов) — эталон для сравнения бит в бит."""
    out = bytearray(width * height * 3)
    src, sw, sh = image.rgb, image.width, image.height
    columns = []
    for ox in range(width):
        x0 = ox * sw // width
        x1 = min(sw, max(x0 + 1, (ox + 1) * sw // width))
        columns.append((x0 * 3, (x1 - x0) * 3, x1 - x0))
    for oy in range(height):
        y0 = oy * sh // height
        y1 = max(y0 + 1, (oy + 1) * sh // height)
        y1 = min(sh, y1)
        starts = [y * sw * 3 for y in range(y0, y1)]
        dst = oy * width * 3
        for start, length, count in columns:
            r = g = b = 0
            for base in starts:
                segment = src[base + start:base + start + length]
                r += sum(segment[0::3])
                g += sum(segment[1::3])
                b += sum(segment[2::3])
            count *= y1 - y0
            out[dst] = round(r / count)
            out[dst + 1] = round(g / count)
            out[dst + 2] = round(b / count)
            dst += 3
    return sd.Image(width, height, bytes(out))


class ResizeTest(unittest.TestCase):
    def test_resize_matches_the_previous_implementation_bit_for_bit(self):
        images = []
        for name in ("clean_9129593361.strip.xz", "osd_9129596070.strip.xz", "osd_empty_9129596070.strip.xz",
                     "steam_9129668942.strip.xz"):
            strip = load_strip(name)
            images += [sd.crop(strip, slot) for layout in sd.LAYOUTS.values() for slot in layout
                       if sd._box(strip, slot)]
        self.assertEqual(len(images), 80)
        rng = random.Random(11)
        for _ in range(150):  # случайные размеры, в том числе меньше образца (растяжение) и 256×144 эталона
            w, h = rng.choice((rng.randrange(1, 40), rng.randrange(20, 260))), rng.randrange(1, 150)
            images.append(sd.Image(w, h, bytes(rng.randrange(256) for _ in range(w * h * 3))))
        images.append(sd.Image(256, 144, bytes((255,)) * (256 * 144 * 3)))  # предел полосы: всё белое
        for image in images:
            for size in ((sd.SAMPLE_W, sd.SAMPLE_H), (7, 3), (64, 36)):
                self.assertEqual(sd.resize_rgb(image, *size).rgb, resize_reference(image, *size).rgb,
                                 (image.width, image.height, size))

    def test_large_blocks_take_the_slice_path_and_match(self):
        rng = random.Random(12)
        image = sd.Image(1024, 600, bytes(rng.randrange(256) for _ in range(1024 * 600 * 3)))  # блок 51×54 > полосы
        self.assertGreaterEqual(255 * 54 * 51, sd._LANE_LIMIT)
        self.assertEqual(sd.resize_rgb(image).rgb, resize_reference(image).rgb)
        white = sd.Image(600, 300, bytes((255,)) * (600 * 300 * 3))
        self.assertEqual(sd.resize_rgb(white).rgb, bytes((255,)) * (sd.CELLS * 3))
