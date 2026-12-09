import os
import random
import struct
import tempfile
import unittest
import zlib
from unittest import mock

from tracker import screen_draft as sd


def png_chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def make_png(width, height, rows, filter_mode=0):
    raw = bytearray()
    previous = bytes(width * 3)
    for row in rows:
        encoded = bytearray(len(row))
        for i, value in enumerate(row):
            left = row[i - 3] if i >= 3 else 0
            up = previous[i]
            upper_left = previous[i - 3] if i >= 3 else 0
            if filter_mode == 1:
                predictor = left
            elif filter_mode == 2:
                predictor = up
            elif filter_mode == 3:
                predictor = (left + up) // 2
            elif filter_mode == 4:
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                predictor = left if pa <= pb and pa <= pc else up if pb <= pc else upper_left
            else:
                predictor = 0
            encoded[i] = (value - predictor) & 255
        raw.append(filter_mode)
        raw += encoded
        previous = row
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return sd.PNG_MAGIC + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", zlib.compress(bytes(raw))) + png_chunk(b"IEND", b"")


def portrait(index):
    data = bytearray()
    for y in range(144):
        for x in range(256):
            block = ((x // 24) + 2 * (y // 18) + index) % 7
            data += bytes(((index * 37 + x // 2 + block * 29) % 256,
                           (index * 71 + y * 2 + block * 41) % 256,
                           (index * 53 + x // 3 + y // 2 + block * 17) % 256))
    return sd.Image(256, 144, bytes(data))


def references():
    return {"hero%02d" % i: portrait(i) for i in range(10)}


def synthetic_strip(refs, layout="pick"):
    strip = sd.Image(2048, 81, bytes((12, 14, 18)) * (2048 * 81))
    pixels = bytearray(strip.rgb)
    for index, slot in enumerate(sd.LAYOUTS[layout]):
        x, y, w, h = slot
        x0, y0 = round(x * strip.width), round(y * strip.height)
        x1, y1 = round((x + w) * strip.width), round((y + h) * strip.height)
        # во внутренней части слота видна та же часть портрета, что вырезает REF_CROP
        small = sd.resize_rgb(sd.crop(refs["hero%02d" % index], sd.REF_CROP), x1 - x0, y1 - y0)
        darkened = bytes(round(value * 0.8) for value in small.rgb)  # слегка темнее эталона, как в верхней полосе
        for row in range(y1 - y0):
            start = ((y0 + row) * strip.width + x0) * 3
            pixels[start:start + len(darkened) // (y1 - y0)] = darkened[row * (x1 - x0) * 3:(row + 1) * (x1 - x0) * 3]
    return sd.Image(strip.width, strip.height, bytes(pixels))


class PngTest(unittest.TestCase):
    def test_rgb_decoder_all_filters(self):
        rows = [bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 20, 40, 60)),
                bytes((10, 30, 50, 70, 90, 110, 130, 150, 170, 190, 210, 230))]
        for mode in range(5):
            with self.subTest(filter=mode):
                image = sd.decode_png(make_png(4, 2, rows, mode))
                self.assertEqual((image.width, image.height), (4, 2))
                self.assertEqual(image.rgb, b"".join(rows))

    def test_oversize_and_overlong_portrait_rejected(self):
        with self.assertRaisesRegex(ValueError, "размер PNG"):
            sd.decode_png(make_png(1025, 1, [bytes(1025 * 3)], 0))
        # Лишний байт распознаётся даже без конца потока zlib.
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        data = png_chunk(b"IDAT", zlib.compress(bytes(5))[:-4])
        with self.assertRaisesRegex(ValueError, "длина PNG"):
            sd.decode_png(sd.PNG_MAGIC + header + data + png_chunk(b"IEND", b""))

    def test_inflate_output_is_bounded(self):
        limits = []
        real = zlib.decompressobj

        class Spy:
            def __init__(self):
                self.inner = real()

            def decompress(self, data, max_length=0):
                limits.append(max_length)
                return self.inner.decompress(data, max_length)

            @property
            def eof(self):
                return self.inner.eof

        with mock.patch.object(sd.zlib, "decompressobj", Spy):
            sd.decode_png(make_png(4, 2, [bytes(12), bytes(12)]))
        self.assertEqual(limits, [2 * (4 * 3 + 1) + 1])  # ожидаемый размер и один байт на проверку переполнения


class RecognitionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = references()

    def test_darkened_portraits_recognize_all_ten(self):
        result = sd.recognize(synthetic_strip(self.refs), self.refs)
        self.assertEqual(result["radiant"], list(self.refs)[:5])
        self.assertEqual(result["dire"], list(self.refs)[5:])
        self.assertTrue(result["confident"])

    def test_dark_portrait_is_accepted_by_margin_as_on_live_shots(self):
        # lesha-pc 08.12: Shadow Fiend в слоте D5 не читался всю стадию стратегии — «ВРАГИ 4/5».
        from unittest.mock import patch
        live = {"shadow fiend, D5": (816.3, 828.2, True), "shadow fiend, R4": (597.6, 1227.3, True),
                "omniknight в чужой раскладке": (809.3, 243.3, False), "undying в чужой раскладке": (754.8, 229.2, False),
                "naga siren на экране перехода": (1047.8, 150.1, False), "очень далёкий": (1100.0, 900.0, False)}
        strip = synthetic_strip(self.refs)
        for name, (distance, margin, accepted) in live.items():
            with self.subTest(name), patch.object(sd, "_signature", return_value=(23.0, ())),                     patch.object(sd, "_best_by_features", return_value=("hero09", distance, margin)):
                rows = []
                sd._scan(strip, self.refs, sd.LAYOUTS["pick"][9:], sides=("radiant",), rows=rows)
                self.assertEqual(rows[0][2], "ok" if accepted else "dark")

    def test_far_match_needs_a_big_margin_as_on_live_shots(self):
        # lesha-pc 08.12, матч с людьми: все верные чтения не дальше 972; чтения дальше 1000 с малым отрывом — ложные.
        live = {"crystal maiden, верно": (972.1, 143.2, "ok"), "pudge, верно": (735.0, 96.0, "ok"),
                "warlock вместо oracle с косметикой": (1147.0, 143.0, "weak"),
                "winter wyvern в чужой раскладке": (1079.0, 121.0, "weak"), "slardar в чужой раскладке": (1014.0, 134.0, "weak"),
                "далёкий, но с большим отрывом": (1100.0, 900.0, "ok"), "за пределом": (1338.0, 70.0, "far")}
        strip = synthetic_strip(self.refs)
        for name, (distance, margin, verdict) in live.items():
            with self.subTest(name), mock.patch.object(sd, "_signature", return_value=(45.0, ())), \
                    mock.patch.object(sd, "_best_by_features", return_value=("hero09", distance, margin)):
                rows = []
                sd._scan(strip, self.refs, sd.LAYOUTS["pick"][9:], sides=("radiant",), rows=rows)
                self.assertEqual(rows[0][2], verdict)

    def feed(self, screen, shots):
        """Подать готовые чтения стороны Dire: [(слот → герой, слот → расстояние), ...]."""
        for slots, distances in shots:
            result = {"radiant": [], "dire": list(slots.values()), "confident": True,
                      "slots": {"radiant": {}, "dire": dict(slots)}, "distances": {"radiant": {}, "dire": dict(distances)}}
            with mock.patch.object(screen, "_process", return_value=result):
                screen.step()
        return screen.picks()["confirmed_slots"]["dire"]

    def reader(self):
        screen = sd.ScreenDraft(store=mock.Mock(spec=("prefetch", "features")),
                                capture=lambda **options: sd.Image(1, 1, bytes(3)), threaded=False)
        screen.start("1", "radiant")
        return screen

    def test_confirmed_pick_is_not_replaced_by_a_weaker_read(self):
        # Матч 08.12: Oracle подтверждён на выборе героев (680), на стадии стратегии Dota подгрузила косметику,
        # слот стал читаться как Warlock (1147) — оверлей показал Warlock, «главную угрозу» и процент по чужому герою.
        screen = self.reader()
        oracle, warlock = ({0: "oracle"}, {0: 680.0}), ({0: "warlock"}, {0: 1147.0})
        self.assertEqual(self.feed(screen, [oracle, oracle]), {0: "oracle"})
        for _ in range(4):
            self.assertEqual(self.feed(screen, [warlock]), {0: "oracle"})  # и ни на один снимок не пропадает
        self.assertEqual(screen.picks()["dire"], ["oracle"])

    def test_confirmed_pick_is_replaced_by_a_stronger_read(self):
        screen = self.reader()
        self.feed(screen, [({0: "wrong"}, {0: 900.0})] * 2)
        self.assertEqual(self.feed(screen, [({0: "right"}, {0: 400.0})] * 2), {0: "right"})

    def test_unconfirmed_read_is_replaced_by_any_next_read(self):
        # Кадр перехода (один снимок) не должен запирать слот, даже если совпал «лучше» настоящего героя.
        screen = self.reader()
        self.assertEqual(self.feed(screen, [({0: "transition"}, {0: 684.0})]), {})
        self.assertEqual(self.feed(screen, [({0: "shredder"}, {0: 891.0})] * 2), {0: "shredder"})

    def test_heroes_swapped_between_slots_follow_the_swap(self):
        screen = self.reader()
        self.feed(screen, [({0: "a", 1: "b"}, {0: 300.0, 1: 300.0})] * 2)
        swapped = ({0: "b", 1: "a"}, {0: 500.0, 1: 500.0})
        self.assertEqual(self.feed(screen, [swapped] * 2), {0: "b", 1: "a"})

    def test_low_contrast_portrait_requires_a_clear_match(self):
        # A dim portrait can have as little contrast as a textured empty slot.
        hero = self.refs["hero09"]
        darkened = sd.Image(hero.width, hero.height, bytes(round(value * 0.65) for value in hero.rgb))
        strip = synthetic_strip({**self.refs, "hero09": darkened})
        slot = sd.crop(strip, sd.LAYOUTS["pick"][9])
        deviation, _ = sd._signature(slot)
        self.assertGreaterEqual(deviation, sd.EMPTY_DEVIATION)
        self.assertLess(deviation, sd.LOW_CONTRAST_DEVIATION)
        prepared = {key: sd.ref_features(image) for key, image in self.refs.items()}
        result = sd.recognize(strip, prepared, sides=("dire",))
        self.assertEqual(result["dire"], list(self.refs)[5:])

        similar = tuple(0.7 * a + 0.3 * b for a, b in zip(prepared["hero09"], prepared["hero08"]))
        result = sd.recognize(strip, {**prepared, "similar": similar}, sides=("dire",))
        self.assertEqual(result["dire"], list(self.refs)[5:9])
        result = sd.recognize(strip, {"hero09": prepared["hero09"]}, sides=("dire",))
        self.assertEqual(result["dire"], [])

    def test_empty_slots_do_not_match(self):
        strip = sd.Image(2048, 81, bytes((12, 14, 18)) * (2048 * 81))
        result = sd.recognize(strip, self.refs)
        self.assertEqual(result, {"radiant": [], "dire": [], "confident": False})

    def test_same_hero_in_several_slots_is_dropped(self):
        # демо/тренировка 05.12: пустые слоты совпали с одним героем пять раз — такой «пик» не показываем
        copies = {"hero%02d" % i: self.refs["hero07"] for i in range(10)}
        strip = synthetic_strip(copies)
        result = sd.recognize(strip, self.refs, sides=("dire",))
        self.assertEqual(result["dire"], [])
        self.assertFalse(result["confident"])

    def test_dark_textured_slots_count_as_empty(self):
        dark = {"hero%02d" % i: sd.Image(256, 144, bytes(v % 9 for v in self.refs["hero%02d" % i].rgb))
                for i in range(10)}
        result = sd.recognize(synthetic_strip(dark), self.refs)
        self.assertEqual(result, {"radiant": [], "dire": [], "confident": False})

    def test_grey_low_contrast_slots_count_as_empty(self):
        # пустые слоты демо 05.12: разброс яркости 2.6–22.8 (здесь ~15), настоящие портреты — от 30.5
        grey = {"hero%02d" % i: sd.Image(256, 144, bytes(30 + v % 120 for v in self.refs["hero%02d" % i].rgb))
                for i in range(10)}
        result = sd.recognize(synthetic_strip(grey), self.refs)
        self.assertEqual(result, {"radiant": [], "dire": [], "confident": False})

    def test_standard_layouts_work_without_reading_calibration(self):
        with mock.patch("builtins.open", wraps=open) as opened:
            sd.ScreenDraft(store=object(), threaded=False)
        opened.assert_not_called()
        for layout in sd.LAYOUTS:
            result = sd.recognize(synthetic_strip(self.refs, layout), self.refs)
            self.assertEqual(result["radiant"] + result["dire"], list(self.refs))

    def test_capture_waits_for_both_confirmed_lineups(self):
        dark = sd.Image(256, 144, bytes((12, 14, 18)) * (256 * 144))
        enemies_only = synthetic_strip({key: dark if i < 5 else image
                                        for i, (key, image) in enumerate(self.refs.items())})
        full = synthetic_strip(self.refs)
        store = mock.Mock(spec=("prefetch", "features"))
        store.features.return_value = {key: sd.ref_features(image) for key, image in self.refs.items()}
        capture = mock.Mock(side_effect=[enemies_only, enemies_only, full, full])
        screen = sd.ScreenDraft(store=store, capture=capture, threaded=False)
        screen.start("1", "radiant")

        self.assertTrue(screen.step())
        self.assertEqual(screen.picks()["dire"], list(self.refs)[5:])
        self.assertEqual(screen.picks()["confirmed_slots"]["dire"], {})
        self.assertTrue(screen.step())
        self.assertEqual(list(screen.picks()["confirmed_slots"]["dire"].values()), list(self.refs)[5:])
        self.assertTrue(screen.step())
        self.assertEqual(screen.picks()["confirmed_slots"]["radiant"], {})
        self.assertFalse(screen.step())
        confirmed = screen.picks()["confirmed_slots"]
        self.assertEqual(list(confirmed["radiant"].values()) + list(confirmed["dire"].values()), list(self.refs))

    def test_cross_team_duplicate_does_not_confirm_or_finish_capture(self):
        duplicate = synthetic_strip({**self.refs, "hero00": self.refs["hero05"]})
        store = mock.Mock(spec=("prefetch", "features"))
        store.features.return_value = {key: sd.ref_features(image) for key, image in self.refs.items()}
        screen = sd.ScreenDraft(store=store, capture=lambda **options: duplicate, threaded=False)
        screen.start("1", "radiant")

        self.assertTrue(screen.step())
        self.assertTrue(screen.step())
        picks = screen.picks()
        self.assertEqual(len(picks["slots"]["radiant"]), 5)
        self.assertEqual(len(picks["slots"]["dire"]), 5)
        self.assertEqual(len(picks["confirmed_slots"]["radiant"]), 4)
        self.assertEqual(len(picks["confirmed_slots"]["dire"]), 4)
        self.assertNotIn("hero05", picks["confirmed_slots"]["radiant"].values())
        self.assertNotIn("hero05", picks["confirmed_slots"]["dire"].values())


class BmpTest(unittest.TestCase):
    def test_bmp_round_trip_with_row_padding(self):
        image = sd.Image(5, 3, bytes(channel for i in range(15) for channel in (i * 7 % 256, i * 11 % 256, i * 13 % 256)))
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "nested", "strip.bmp")
            sd.write_bmp(path, image)
            self.assertEqual(sd.read_bmp(path), image)


@unittest.skipUnless(os.name == "nt", "путь Win32")
class WinCaptureTest(unittest.TestCase):
    def fake_api(self, *, foreground=1, covering=False, exstyle=0):
        from unittest.mock import Mock
        from ctypes import Structure, c_long
        class Rect(Structure):
            _fields_ = [(field, c_long) for field in ("left", "top", "right", "bottom")]

        class Point(Structure):
            _fields_ = [("x", c_long), ("y", c_long)]

        class Info(Structure):
            _fields_ = [(field, c_long) for field in ("biSize", "biWidth", "biHeight", "biPlanes", "biBitCount")]

        def bounds(_, pointer):
            pointer._obj.right = 1000
            pointer._obj.bottom = 800
            return 1

        user32, gdi32 = Mock(), Mock()
        user32.FindWindowW.return_value = 1
        user32.GetForegroundWindow.return_value = foreground
        user32.IsIconic.return_value = False
        user32.GetClientRect.side_effect = bounds
        user32.ClientToScreen.return_value = True
        user32.GetWindow.side_effect = [2, 0] if covering else [0]
        user32.IsWindowVisible.return_value = True
        user32.GetWindowLongW.return_value = exstyle
        user32.GetWindowRect.side_effect = bounds
        gdi32.SelectObject.side_effect = [1, 2]
        gdi32.GetDIBits.side_effect = lambda dc, bitmap, start, height, buf, info, usage: height
        user32.PrintWindow.return_value = 0  # по умолчанию окно не отдаётся — проверяется запасной путь через экран
        return user32, gdi32, Rect, Point, Info

    def window_api(self, frame, **options):
        """Окно отдаётся через PrintWindow: frame(span, height) -> BGRA всей DIB-секции."""
        api = self.fake_api(**options)
        user32, gdi32 = api[0], api[1]
        user32.PrintWindow.return_value = 1
        size = {}

        def section(dc, info, usage, bits, handle, offset):
            header = info._obj
            size["span"], size["height"] = header.biWidth, -header.biHeight
            bits._obj.value = 4096
            return 77

        gdi32.CreateDIBSection.side_effect = section
        gdi32.SelectObject.side_effect = None
        gdi32.SelectObject.return_value = 5
        return api, lambda address, length: frame(size["span"], size["height"])[:length]

    def capture(self, api, read=None):
        from unittest.mock import patch
        with patch.object(sd, "_gdi", return_value=api):
            if read is None:
                return sd._capture_topbar((0.25, 0.5, 0.5))
            with patch.object(sd, "_read_bits", side_effect=read):
                return sd._capture_topbar((0.25, 0.5, 0.5))

    @staticmethod
    def column_frame(span, height):
        # синий канал = номер столбца % 256, зелёный = номер строки: по ним видно, какая часть окна попала в снимок
        return bytes(channel for y in range(height) for x in range(span) for channel in (x % 256, y, 200, 255))

    def test_window_shot_ignores_focus_and_windows_on_top(self):
        api, read = self.window_api(self.column_frame, foreground=2, covering=True)
        image = self.capture(api, read)
        self.assertEqual((image.width, image.height, image.ox, image.fw, image.fh), (250, 28, 250, 1000, 56))
        self.assertEqual(image.rgb[:6], bytes((200, 0, 250, 200, 0, 251)))  # первый пиксель — столбец 250, строка 0
        row = image.width * 3
        self.assertEqual(image.rgb[row:row + 3], bytes((200, 1, 250)))
        info = sd.last_capture_info()
        self.assertEqual(info["method"], "окно (PrintWindow)")
        self.assertIsInstance(info["ms"], float)
        user32, gdi32 = api[0], api[1]
        self.assertEqual(user32.PrintWindow.call_args[0][2], sd.PW_CLIENTONLY | sd.PW_RENDERFULLCONTENT)
        user32.GetDC.assert_not_called()
        user32.GetWindow.assert_not_called()
        gdi32.DeleteObject.assert_called_once_with(77)
        gdi32.DeleteDC.assert_called_once()

    def test_window_bitmap_covers_only_the_strip(self):
        api, read = self.window_api(self.column_frame)
        self.capture(api, read)
        header = api[1].CreateDIBSection.call_args[0][1]._obj
        self.assertEqual((header.biWidth, header.biHeight), (500, -28))  # до правого края области, не всё окно

    def test_full_strip_from_window_has_no_offset(self):
        from unittest.mock import patch
        api, read = self.window_api(self.column_frame)
        with patch.object(sd, "_gdi", return_value=api), patch.object(sd, "_read_bits", side_effect=read):
            image = sd._capture_topbar()
        self.assertEqual((image.width, image.height, image.ox, image.fw, image.fh), (1000, 56, 0, 0, 0))

    def test_black_window_frame_falls_back_to_screen(self):
        api, read = self.window_api(lambda span, height: bytes(span * height * 4))
        api[1].SelectObject.side_effect = [1, 2, 3, 4, 5]
        image = self.capture(api, read)
        self.assertEqual((image.width, image.height), (250, 28))
        info = sd.last_capture_info()
        self.assertEqual(info["method"], "экран (BitBlt)")
        self.assertIn("пустой кадр", info["window_failed"])
        api[0].GetDC.assert_called_once()
        api[1].DeleteObject.assert_any_call(77)  # DIB-секция неудачного пути освобождена

    def test_black_window_frame_and_background_dota_give_nothing(self):
        api, read = self.window_api(lambda span, height: bytes(span * height * 4), foreground=2)
        self.assertIsNone(self.capture(api, read))
        info = sd.last_capture_info()
        self.assertIn("не активное окно", info["failed"])
        self.assertIn("пустой кадр", info["window_failed"])
        api[0].GetDC.assert_not_called()

    def test_failed_print_window_falls_back_and_frees_section(self):
        api, read = self.window_api(self.column_frame, foreground=2)
        api[0].PrintWindow.return_value = 0
        self.assertIsNone(self.capture(api, read))
        self.assertIn("PrintWindow", sd.last_capture_info()["window_failed"])
        api[1].DeleteObject.assert_called_once_with(77)
        api[1].DeleteDC.assert_called_once()

    def test_window_capture_switched_off_goes_straight_to_screen(self):
        from unittest.mock import patch
        api, read = self.window_api(self.column_frame)
        api[1].SelectObject.side_effect = [1, 2]
        with patch.object(sd, "WINDOW_CAPTURE", False):
            image = self.capture(api, read)
        self.assertEqual((image.width, image.height), (250, 28))
        api[0].PrintWindow.assert_not_called()
        self.assertEqual(sd.last_capture_info()["method"], "экран (BitBlt)")
        self.assertIn("выключен", sd.last_capture_info()["window_failed"])

    def test_capture_window_setting_defaults_on_and_is_validated(self):
        from tracker import settings
        self.assertIs(settings.clean({})["capture_window"], True)
        self.assertIs(settings.clean({"capture_window": False})["capture_window"], False)
        self.assertIs(settings.clean({"capture_window": "no"})["capture_window"], True)

    def test_blank_frame_detection(self):
        self.assertTrue(sd._blank(bytes(400)))
        self.assertTrue(sd._blank(bytes((10, 20, 30, 255)) * 50 + bytes((15, 25, 35, 0)) * 50))
        self.assertFalse(sd._blank(bytes((0, 0, 0, 255)) * 99 + bytes((0, 0, 200, 255))))

    def test_blank_fast_path_gives_the_same_answer_as_the_full_check(self):
        def full(bgra):  # прежняя проверка без выборки — эталон
            return all(max(bgra[c::4]) - min(bgra[c::4]) <= sd.BLANK_SPREAD for c in range(3))

        rng = random.Random(7)
        step = sd.BLANK_PROBE
        frames = [bytes(4), bytes(4 * step * 10)]
        for n in (1, step - 1, step, step + 1, 5 * step + 3, 2000):
            base = bytearray(bytes((20, 30, 40, 255)) * n)
            frames.append(bytes(base))
            for pos in {0, n - 1, n // 2, step % n, (step + 1) % n}:  # одна точка — в выборке и мимо неё
                for value in (20 + sd.BLANK_SPREAD, 20 + sd.BLANK_SPREAD + 1, 255):
                    for channel in range(4):
                        frame = bytearray(base)
                        frame[4 * pos + channel] = value
                        frames.append(bytes(frame))
            frames.append(bytes(rng.randrange(256) for _ in range(4 * n)))
            frames.append(bytes(rng.randrange(20, 33) for _ in range(4 * n)))  # шум в пределах порога
        for frame in frames:
            self.assertEqual(sd._blank(frame), full(frame), len(frame))

    def test_skips_background_or_covered_window_without_acquiring_screen_dc(self):
        from unittest.mock import patch
        for api in (self.fake_api(foreground=2), self.fake_api(covering=True)):
            with patch.object(sd, "_gdi", return_value=api):
                self.assertIsNone(sd._capture_topbar((0.25, 0.5, 0.5)))
            api[0].GetDC.assert_not_called()

    def test_transparent_overlay_above_dota_does_not_cancel_the_shot(self):
        # Discord Overlay — прозрачное окно во весь экран поверх игры: из-за него пики оставались 0/5.
        from unittest.mock import patch
        for exstyle in (sd.WS_EX_LAYERED | sd.WS_EX_TRANSPARENT, sd.WS_EX_LAYERED | sd.WS_EX_NOACTIVATE):
            api = self.fake_api(covering=True, exstyle=exstyle)
            with patch.object(sd, "_gdi", return_value=api):
                image = sd._capture_topbar((0.25, 0.5, 0.5))
            self.assertEqual((image.width, image.height), (250, 28))
            self.assertEqual(len(sd.last_capture_info()["through"]), 1)

    def test_opaque_window_above_dota_cancels_the_shot_and_is_named(self):
        from unittest.mock import patch
        for exstyle in (0, sd.WS_EX_LAYERED, sd.WS_EX_TRANSPARENT):
            api = self.fake_api(covering=True, exstyle=exstyle)
            with patch.object(sd, "_gdi", return_value=api):
                self.assertIsNone(sd._capture_topbar((0.25, 0.5, 0.5)))
            info = sd.last_capture_info()
            self.assertIn("перекрывает другое окно", info["failed"])
            self.assertTrue(info["hint"].startswith("мешает окно"))

    def test_deselects_bitmap_before_getdibits(self):
        from unittest.mock import patch
        api = self.fake_api()
        with patch.object(sd, "_gdi", return_value=api):
            image = sd._capture_topbar((0.25, 0.5, 0.5))
        self.assertEqual((image.width, image.height), (250, 28))
        calls = [call[0] for call in api[1].mock_calls]
        selections = [i for i, method in enumerate(calls) if method == "SelectObject"]
        self.assertLess(selections[1], calls.index("GetDIBits"))


if __name__ == "__main__":
    unittest.main()
