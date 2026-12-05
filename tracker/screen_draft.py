"""Распознавание верхней панели драфта Dota 2 по снимку экрана, только стандартная библиотека.

Никакого доступа к процессу игры: ctypes лишь копирует пиксели видимого окна через GDI. Портреты Valve
скачиваются по одному в фоне и кэшируются; во время распознавания сеть не используется.
"""
import argparse
import ctypes
import glob
import json
import math
import os
import queue
import re
import struct
import sys
import threading
import time
import urllib.request
import zlib
from dataclasses import dataclass

try:
    from icons import CDN, CONST_PATH, TIMEOUT_SEC, load_const
except ImportError:
    from .icons import CDN, CONST_PATH, TIMEOUT_SEC, load_const

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, ".cache")
PORTRAIT_CACHE = os.path.join(CACHE_DIR, "portraits")
LAYOUT_PATH = os.path.join(CACHE_DIR, "topbar_layout.json")
TOPBAR_HEIGHT = 0.07
SAMPLE_W, SAMPLE_H = 20, 11
MAX_DISTANCE = 1200.0  # на настоящих снимках верные совпадения 230–960
MARGIN = 80.0          # минимальный отрыв верного героя на снимках 05.12 — 128
CAPTURE_SEC = 1.0
MAX_PORTRAIT_BYTES = 512 * 1024
RETRY_SEC = 600
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
KEY_RE = re.compile(r"[a-z0-9_]+")

# Доли ширины окна и высоты захваченной полосы: (x, y, ширина, высота), Radiant, затем Dire.
# Откалибровано 05.12 по снимкам клиента 2560×1440 (полоса 100 px): внутренняя часть слота без цветной полосы
# игрока, значка «i» и бейджа ранга. Две раскладки: экран выбора (крупные скошенные портреты) и игра (мелкие).
def _slots(xs, w, y, h, inset=(0.1, 0.1, 0.9, 0.75), base_w=2560.0, base_h=100.0):
    return tuple(((x + w * inset[0]) / base_w, (y + h * inset[1]) / base_h,
                  w * (inset[2] - inset[0]) / base_w, h * (inset[3] - inset[1]) / base_h) for x in xs)


LAYOUTS = {
    "pick": _slots((283, 447, 612, 777, 942, 1475, 1640, 1805, 1970, 2135), 142, 5, 90),
    "game": _slots((727, 808, 890, 972, 1054, 1418, 1500, 1582, 1664, 1746), 80, 5, 47),
}
SLOTS_16x9 = LAYOUTS["pick"]
# Та же часть горизонтального портрета 256×144 с CDN, что видна во внутренней части слота.
REF_CROP = (0.1, 0.1, 0.8, 0.65)  # (x, y, ширина, высота) долями, как в crop()
EMPTY_DEVIATION = 6.0  # разброс яркости ниже этого — пустой/однотонный слот, не герой
CALIBRATION_SHIFTS = tuple(-0.03 + i * 0.005 for i in range(13))
CALIBRATION_SCALES = (0.8, 0.9, 1.0, 1.1, 1.25)


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    rgb: bytes


# Per Monitor V2 включаем только на время захвата и только в потоке захвата (SetThreadDpiAwarenessContext):
# иначе при масштабе 125 % координаты виртуальные. Процесс целиком не трогаем — окно оверлея (tkinter)
# в том же процессе и его размеры/позиция не должны поменяться.
def _thread_dpi_aware():
    if os.name != "nt":
        return None
    try:
        fn = ctypes.windll.user32.SetThreadDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = ctypes.c_void_p
        return fn(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        return None


def _thread_dpi_restore(previous):
    if previous:
        try:
            ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))
        except (AttributeError, OSError):
            pass


def decode_png(data):
    """PNG 8-bit RGB/RGBA без interlace -> Image. Фильтры строк 0–4, CRC обязателен."""
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(PNG_MAGIC):
        raise ValueError("не PNG")
    pos = len(PNG_MAGIC)
    header = None
    compressed = bytearray()
    while pos + 12 <= len(data):
        size = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + size
        if end > len(data):
            raise ValueError("обрезанный PNG")
        body = data[pos + 8:pos + 8 + size]
        crc = struct.unpack_from(">I", data, pos + 8 + size)[0]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise ValueError("CRC PNG")
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            compressed += body
        elif kind == b"IEND":
            break
        pos = end
    if header is None or len(header) != 13:
        raise ValueError("нет IHDR")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", header)
    if not width or not height or width * height > 16_000_000:
        raise ValueError("размер PNG")
    if depth != 8 or color not in (2, 6) or compression or filtering or interlace:
        raise ValueError("поддерживаются только RGB/RGBA 8 бит без interlace")
    channels = 3 if color == 2 else 4
    stride = width * channels
    raw = zlib.decompress(bytes(compressed))
    if len(raw) != height * (stride + 1):
        raise ValueError("длина PNG")
    rows = []
    previous = bytearray(stride)
    pos = 0
    for _ in range(height):
        mode = raw[pos]
        row = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if mode > 4:
            raise ValueError("фильтр PNG")
        for i in range(stride):
            left = row[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            if mode == 1:
                value = left
            elif mode == 2:
                value = up
            elif mode == 3:
                value = (left + up) // 2
            elif mode == 4:
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                value = left if pa <= pb and pa <= pc else up if pb <= pc else upper_left
            else:
                value = 0
            row[i] = (row[i] + value) & 255
        if channels == 4:
            rgb = bytearray(width * 3)
            rgb[0::3] = row[0::4]
            rgb[1::3] = row[1::4]
            rgb[2::3] = row[2::4]
            rows.append(bytes(rgb))
        else:
            rows.append(bytes(row))
        previous = row
    return Image(width, height, b"".join(rows))


def resize_rgb(image, width=SAMPLE_W, height=SAMPLE_H):
    """Усреднение исходных пикселей по прямоугольным блокам."""
    if width <= 0 or height <= 0 or not image.width or not image.height:
        raise ValueError("размер изображения")
    out = bytearray(width * height * 3)
    src, sw, sh = image.rgb, image.width, image.height
    for oy in range(height):
        y0 = oy * sh // height
        y1 = max(y0 + 1, (oy + 1) * sh // height)
        y1 = min(sh, y1)
        for ox in range(width):
            x0 = ox * sw // width
            x1 = max(x0 + 1, (ox + 1) * sw // width)
            x1 = min(sw, x1)
            count = (x1 - x0) * (y1 - y0)
            sums = [0, 0, 0]
            for y in range(y0, y1):
                pos = (y * sw + x0) * 3
                for _ in range(x0, x1):
                    sums[0] += src[pos]
                    sums[1] += src[pos + 1]
                    sums[2] += src[pos + 2]
                    pos += 3
            dst = (oy * width + ox) * 3
            out[dst:dst + 3] = bytes(round(v / count) for v in sums)
    return Image(width, height, bytes(out))


def features(image):
    small = resize_rgb(image)
    pixels = [small.rgb[i:i + 3] for i in range(0, len(small.rgb), 3)]
    lumas = [0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2] for p in pixels]
    mean = sum(lumas) / len(lumas)
    deviation = math.sqrt(sum((v - mean) ** 2 for v in lumas) / len(lumas))
    if deviation < 1e-6:
        return (0.0,) * (SAMPLE_W * SAMPLE_H * 3)
    return tuple((channel - mean) / deviation for pixel in pixels for channel in pixel)


def _deviation(image):
    small = resize_rgb(image)
    lumas = [0.299 * small.rgb[i] + 0.587 * small.rgb[i + 1] + 0.114 * small.rgb[i + 2]
             for i in range(0, len(small.rgb), 3)]
    mean = sum(lumas) / len(lumas)
    return math.sqrt(sum((v - mean) ** 2 for v in lumas) / len(lumas))


def crop(image, slot):
    x, y, w, h = slot
    x0, y0 = round(x * image.width), round(y * image.height)
    x1, y1 = round((x + w) * image.width), round((y + h) * image.height)
    if x0 < 0 or y0 < 0 or x1 > image.width or y1 > image.height or x1 <= x0 or y1 <= y0:
        return None
    stride = image.width * 3
    row_len = (x1 - x0) * 3
    data = b"".join(image.rgb[y * stride + x0 * 3:y * stride + x0 * 3 + row_len] for y in range(y0, y1))
    return Image(x1 - x0, y1 - y0, data)


def layout_slots(layout=None):
    layout = layout or {}
    dx, scale = float(layout.get("dx", 0.0)), float(layout.get("scale", 1.0))
    slots = LAYOUTS.get(layout.get("name"), SLOTS_16x9)
    return tuple(
        (0.5 + (x - 0.5) * scale + dx, y, w * scale, h * scale)
        for x, y, w, h in slots
    )


def ref_features(image):
    part = crop(image, REF_CROP)
    return features(part if part is not None else image)


def _prepare(references):
    return {key: ref_features(value) if isinstance(value, Image) else value for key, value in references.items()}


def best_match(candidate, references):
    """(герой, расстояние, отрыв от второго); references — {key: Image или готовые features}."""
    needle = features(candidate)
    rows = []
    for key, reference in references.items():
        target = ref_features(reference) if isinstance(reference, Image) else reference
        distance = 0.0
        for a, b in zip(needle, target):
            d = a - b
            distance += d * d
        rows.append((distance, key))
    if not rows:
        return None, math.inf, 0.0
    rows.sort()
    margin = rows[1][0] - rows[0][0] if len(rows) > 1 else math.inf
    return rows[0][1], rows[0][0], margin


def _scan(strip, references, layout, sides=("radiant", "dire")):
    prepared = _prepare(references)
    picks = {"radiant": [], "dire": []}
    count, total = 0, 0.0
    for index, slot in enumerate(layout_slots(layout)):
        if ("radiant" if index < 5 else "dire") not in sides:
            continue  # свою сторону не распознаём: вдвое меньше работы
        candidate = crop(strip, slot)
        if candidate is None or _deviation(candidate) < EMPTY_DEVIATION:
            continue
        key, distance, margin = best_match(candidate, prepared)
        if key is not None and distance <= MAX_DISTANCE and margin >= MARGIN:
            picks["radiant" if index < 5 else "dire"].append(key)
            count += 1
            total += distance
    result = {"radiant": picks["radiant"], "dire": picks["dire"], "confident": count > 0}
    return result, count, total


def recognize(strip, references, layout=None, sides=("radiant", "dire")):
    """Пробует обе раскладки (экран выбора и игра) с калибровочным сдвигом; побеждает больше уверенных слотов."""
    layout = layout or {"dx": 0.0, "scale": 1.0}
    prepared = _prepare(references)
    best = None
    for name in LAYOUTS:
        result, count, total = _scan(strip, prepared, dict(layout, name=name), sides)
        if best is None or (-count, total) < best[0]:
            best = ((-count, total), result)
    return best[1]


def calibrate(strip, references, cache_path=LAYOUT_PATH):
    """Общий сдвиг ±3% ширины и масштаб 0.8–1.25; побеждает число уверенных слотов, затем расстояние."""
    best = None
    prepared = _prepare(references)
    for name in LAYOUTS:
        for scale in CALIBRATION_SCALES:
            for dx in CALIBRATION_SHIFTS:
                _result, count, total = _scan(strip, prepared, {"dx": dx, "scale": scale, "name": name})
                score = (-count, total)
                if best is None or score < best[0]:
                    best = (score, {"dx": dx, "scale": scale})
    layout = best[1]
    if cache_path and -best[0][0] >= 3:
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(layout, fh)
            os.replace(tmp, cache_path)
        except OSError:
            pass
    return layout


def load_layout(path=LAYOUT_PATH):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        dx, scale = float(data["dx"]), float(data["scale"])
        if abs(dx) > 0.030001 or not 0.8 <= scale <= 1.25:
            return None
        return {"dx": dx, "scale": scale}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def write_bmp(path, image):
    """Несжатый bottom-up BMP, 24 бита."""
    row_size = (image.width * 3 + 3) & ~3
    pixel_size = row_size * image.height
    header = struct.pack("<2sIHHI", b"BM", 54 + pixel_size, 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, image.width, image.height, 1, 24, 0, pixel_size, 2835, 2835, 0, 0)
    rows = []
    padding = b"\0" * (row_size - image.width * 3)
    for y in range(image.height - 1, -1, -1):
        row = image.rgb[y * image.width * 3:(y + 1) * image.width * 3]
        bgr = bytearray(len(row))
        bgr[0::3], bgr[1::3], bgr[2::3] = row[2::3], row[1::3], row[0::3]
        rows.append(bytes(bgr) + padding)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(header + info + b"".join(rows))


def read_bmp(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("не BMP")
    offset = struct.unpack_from("<I", data, 10)[0]
    header_size = struct.unpack_from("<I", data, 14)[0]
    if header_size < 40:
        raise ValueError("заголовок BMP")
    width, height, planes, depth, compression = struct.unpack_from("<iiHHI", data, 18)
    if width <= 0 or not height or planes != 1 or depth not in (24, 32) or compression != 0:
        raise ValueError("поддерживается несжатый BMP 24/32 бита")
    top_down = height < 0
    height = abs(height)
    bytes_per_pixel = depth // 8
    row_size = (width * bytes_per_pixel + 3) & ~3
    if offset + row_size * height > len(data):
        raise ValueError("обрезанный BMP")
    rows = []
    for output_y in range(height):
        source_y = output_y if top_down else height - 1 - output_y
        row = data[offset + source_y * row_size:offset + source_y * row_size + width * bytes_per_pixel]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::bytes_per_pixel], row[1::bytes_per_pixel], row[0::bytes_per_pixel]
        rows.append(bytes(rgb))
    return Image(width, height, b"".join(rows))


class PortraitStore:
    """Горизонтальные портреты 256×144 из тех же путей const.json, что и icons.py, но без /icons/."""

    def __init__(self, const=None, cache_dir=PORTRAIT_CACHE, fetch=None, clock=time.monotonic, base=CDN):
        const = load_const(CONST_PATH) if const is None else const
        self.paths = {}
        for row in (const.get("heroes") or {}).values():
            if isinstance(row, list) and len(row) >= 2:
                key = os.path.splitext(os.path.basename(str(row[1])))[0]
                if KEY_RE.fullmatch(key):
                    self.paths[key] = row[1]
        self.cache_dir = cache_dir
        self.fetch = fetch or self._fetch
        self.clock = clock
        self.base = base
        self.failed = {}
        self.pending = set()
        self.queue = queue.Queue()
        self.worker = None
        self.lock = threading.Lock()
        self.images = {}

    def file_for(self, key):
        return os.path.join(self.cache_dir, key + ".png")

    def url_for(self, key):
        path = self.paths.get(key)
        if not path or not path.startswith("/apps/") or not path.endswith(".png") or ".." in path:
            return None
        return self.base + path

    def prefetch(self):
        for key in self.paths:
            self._schedule(key)

    def _schedule(self, key):
        with self.lock:
            if key in self.pending or not self.url_for(key):
                return
            if key in self.failed and self.clock() - self.failed[key] < RETRY_SEC:
                return
            self.pending.add(key)
            self.queue.put(key)
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._run, name="portraits", daemon=True)
                self.worker.start()

    def _run(self):
        while True:
            try:
                key = self.queue.get(timeout=30)
            except queue.Empty:
                return
            try:
                self._download(key)
            except Exception:  # noqa: BLE001 — офлайн: распознавание продолжается по имеющемуся кэшу
                self.failed[key] = self.clock()
            finally:
                with self.lock:
                    self.pending.discard(key)

    def _download(self, key):
        data = self.fetch(self.url_for(key))
        if not data or not data.startswith(PNG_MAGIC) or len(data) > MAX_PORTRAIT_BYTES:
            raise ValueError("не PNG")
        decode_png(data)
        os.makedirs(self.cache_dir, exist_ok=True)
        path = self.file_for(key)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        self.failed.pop(key, None)

    def references(self):
        """Уже декодированные эталоны; отсутствующие лишь ставятся в фоновую очередь."""
        out = {}
        for key in self.paths:
            path = self.file_for(key)
            if key in self.images:
                out[key] = self.images[key]
                continue
            if not os.path.isfile(path):
                self._schedule(key)
                continue
            try:
                with open(path, "rb") as fh:
                    image = decode_png(fh.read())
                self.images[key] = image
                out[key] = image
            except (OSError, ValueError, zlib.error):
                try:
                    os.remove(path)
                except OSError:
                    pass
                self.failed[key] = self.clock()
        return out

    @staticmethod
    def _fetch(url):
        req = urllib.request.Request(url, headers={"User-Agent": "dota-tracker-screen-draft"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as response:
            return response.read(MAX_PORTRAIT_BYTES + 1)


def capture_topbar():
    """Верхние 7% клиентской области Dota 2 через BitBlt экранного DC; нет окна/свёрнуто -> None."""
    if os.name != "nt":
        return None
    previous = _thread_dpi_aware()
    try:
        return _capture_topbar()
    finally:
        _thread_dpi_restore(previous)


def _capture_topbar():
    if os.name != "nt":
        return None
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_ulong), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", ctypes.c_ushort), ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_ulong),
                    ("biSizeImage", ctypes.c_ulong), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_ulong), ("biClrImportant", ctypes.c_ulong)]

    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = ctypes.c_bool
    user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.GetDC.restype = ctypes.c_void_p
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.BitBlt.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_void_p] + [ctypes.c_int] * 2 + [ctypes.c_ulong]
    gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteDC.argtypes = [ctypes.c_void_p]

    hwnd = user32.FindWindowW(None, "Dota 2")
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rect = RECT()
    origin = POINT(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)) or not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    width, height = rect.right - rect.left, round((rect.bottom - rect.top) * TOPBAR_HEIGHT)
    if width <= 0 or height <= 0:
        return None
    screen = memory = bitmap = old = None
    try:
        screen = user32.GetDC(None)
        memory = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
        if not screen or not memory or not bitmap:
            return None
        old = gdi32.SelectObject(memory, bitmap)
        if not gdi32.BitBlt(memory, 0, 0, width, height, screen, origin.x, origin.y, 0x00CC0020):
            return None
        info = BITMAPINFOHEADER()
        info.biSize = ctypes.sizeof(info)
        info.biWidth, info.biHeight = width, -height
        info.biPlanes, info.biBitCount = 1, 32
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(info), 0) != height:
            return None
        bgra = buffer.raw
        rgb = bytearray(width * height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
        return Image(width, height, bytes(rgb))
    finally:
        if memory and old:
            gdi32.SelectObject(memory, old)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)
        if screen:
            user32.ReleaseDC(None, screen)


def _prune_debug(cache_dir=CACHE_DIR):
    files = glob.glob(os.path.join(cache_dir, "topbar_*.bmp"))
    for path in sorted(files, key=lambda p: os.path.getmtime(p), reverse=True)[5:]:
        try:
            os.remove(path)
        except OSError:
            pass


def save_debug(image, match_id, cache_dir=CACHE_DIR):
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", str(match_id or "unknown"))
    path = os.path.join(cache_dir, "topbar_%s.bmp" % safe)
    write_bmp(path, image)
    _prune_debug(cache_dir)
    return path


class ScreenDraft:
    def __init__(self, store=None, capture=capture_topbar, cache_dir=CACHE_DIR, layout_path=LAYOUT_PATH):
        self.store = store or PortraitStore()
        self.capture = capture
        self.cache_dir = cache_dir
        self.layout_path = layout_path
        self.layout = load_layout(layout_path)
        self.calibrated = self.layout is not None
        self.layout = self.layout or {"dx": 0.0, "scale": 1.0}
        self._prepared = None
        self.match_id = None
        self.own_team = None
        self.result = {"radiant": [], "dire": [], "confident": False}
        self.debug_match = None
        self.complete_count = 0
        self.asleep = False
        self.lock = threading.Lock()
        self.thread = None
        self.stop_event = None

    def reset(self, match_id=None):
        with self.lock:
            self.match_id = str(match_id or "")
            self.result = {"radiant": [], "dire": [], "confident": False}
            self.debug_match = None
            self.complete_count = 0
            self.asleep = False

    def start(self, match_id=None, own_team=None):
        match_id = str(match_id or "")
        with self.lock:
            if self.match_id != match_id:
                self.match_id = match_id
                self.result = {"radiant": [], "dire": [], "confident": False}
                self.debug_match = None
                self.complete_count = 0
                self.asleep = False
            if own_team:
                self.own_team = str(own_team).casefold()
            if self.thread and self.thread.is_alive():
                return
            self.stop_event = threading.Event()
            self.thread = threading.Thread(target=self._run, args=(self.stop_event,), name="screen-draft", daemon=True)
            self.thread.start()
        self.store.prefetch()

    def stop(self):
        with self.lock:
            thread, event = self.thread, self.stop_event
            self.thread, self.stop_event = None, None
        if event:
            event.set()
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2)

    def picks(self):
        with self.lock:
            return {"radiant": list(self.result["radiant"]), "dire": list(self.result["dire"]),
                    "confident": self.result["confident"]}

    def _save_first(self, image, match_id):
        if self.debug_match == match_id:
            return
        try:
            save_debug(image, match_id, self.cache_dir)
            self.debug_match = match_id
        except OSError:
            pass

    def _process(self, image, match_id):
        self._save_first(image, match_id)
        references = self.store.references()
        if not references:
            return {"radiant": [], "dire": [], "confident": False}
        # Раскладки откалиброваны по снимкам (LAYOUTS), поиск сдвига — только вручную через calibrate():
        # он стоит ~2 минуты процессора. Признаки эталонов считаем один раз на набор картинок.
        if self._prepared is None or self._prepared[0] != len(references):
            self._prepared = (len(references), _prepare(references))
        enemy = {"radiant": "dire", "dire": "radiant"}.get(self.own_team)
        return recognize(image, self._prepared[1], self.layout, (enemy,) if enemy else ("radiant", "dire"))

    def _run(self, stop_event):
        _idle_priority()
        while not stop_event.is_set():
            with self.lock:
                if self.asleep:
                    stop_event.wait(0.25)
                    continue
                match_id, own_team = self.match_id, self.own_team
            started = time.monotonic()
            try:
                image = self.capture()
                result = self._process(image, match_id) if image is not None else {
                    "radiant": [], "dire": [], "confident": False}
            except Exception:  # noqa: BLE001 — съёмка/битый кэш не должны ронять оверлей
                result = {"radiant": [], "dire": [], "confident": False}
            with self.lock:
                self.result = result
                enemy_side = {"radiant": "dire", "dire": "radiant"}.get(own_team)
                full = bool(enemy_side and result["confident"] and len(result[enemy_side]) == 5)
                self.complete_count = self.complete_count + 1 if full else 0
                if self.complete_count >= 2:
                    self.asleep = True
            stop_event.wait(max(0.0, CAPTURE_SEC - (time.monotonic() - started)))


def _idle_priority():
    """Поток распознавания — с приоритетом «простой»: Дота всегда получает процессор первой."""
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.GetCurrentThread.restype = ctypes.c_void_p
            k32.SetThreadPriority(ctypes.c_void_p(k32.GetCurrentThread()), -15)  # THREAD_PRIORITY_IDLE
        except (AttributeError, OSError):
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Пики Dota 2 по верхней полосе экрана")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", help="сохранённая полоса BMP")
    group.add_argument("--grab", action="store_true", help="один захват Dota 2 в .cache/topbar_manual.bmp")
    args = parser.parse_args(argv)
    if args.grab:
        image = capture_topbar()
        if image is None:
            print("Окно Dota 2 не найдено или свёрнуто")
            return 1
        path = os.path.join(CACHE_DIR, "topbar_manual.bmp")
        write_bmp(path, image)
        print("Снимок: " + path)
    else:
        image = read_bmp(args.file)
    store = PortraitStore()
    store.prefetch()
    deadline = time.monotonic() + 300
    while store.pending and time.monotonic() < deadline:  # CLI: докачать портреты, а не выйти с пустым набором
        time.sleep(0.5)
    references = store.references()
    started = time.monotonic()
    result = recognize(image, references, load_layout() or {"dx": 0.0, "scale": 1.0})
    print(json.dumps(result, ensure_ascii=False))
    print(f"эталонов {len(references)}, распознавание {time.monotonic() - started:.2f} с", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
