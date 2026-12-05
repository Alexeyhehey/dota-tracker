import os
import struct
import tempfile
import unittest
import zlib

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


def synthetic_strip(refs, layout=None):
    strip = sd.Image(2048, 81, bytes((12, 14, 18)) * (2048 * 81))
    pixels = bytearray(strip.rgb)
    for index, slot in enumerate(sd.layout_slots(layout)):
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


class RecognitionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = references()

    def test_darkened_portraits_recognize_all_ten(self):
        result = sd.recognize(synthetic_strip(self.refs), self.refs)
        self.assertEqual(result["radiant"], list(self.refs)[:5])
        self.assertEqual(result["dire"], list(self.refs)[5:])
        self.assertTrue(result["confident"])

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

    def test_calibrate_finds_two_percent_shift_and_saves_layout(self):
        shifted = {"dx": 0.02, "scale": 1.0}
        strip = synthetic_strip(self.refs, shifted)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "cache", "layout.json")
            layout = sd.calibrate(strip, self.refs, path)
            self.assertAlmostEqual(layout["dx"], 0.02)
            self.assertEqual(sd.load_layout(path), layout)
            result = sd.recognize(strip, self.refs, layout)
            self.assertEqual(result["radiant"] + result["dire"], list(self.refs))


class BmpTest(unittest.TestCase):
    def test_bmp_round_trip_with_row_padding(self):
        image = sd.Image(5, 3, bytes(channel for i in range(15) for channel in (i * 7 % 256, i * 11 % 256, i * 13 % 256)))
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "nested", "strip.bmp")
            sd.write_bmp(path, image)
            self.assertEqual(sd.read_bmp(path), image)


if __name__ == "__main__":
    unittest.main()
