"""Распознавание верхней панели драфта Dota 2 по снимку экрана, только стандартная библиотека.

Никакого доступа к процессу игры: ctypes лишь просит у Windows картинку окна Dota 2 (PrintWindow — без окон и
оверлеев поверх него), а если не вышло — копирует пиксели экрана через GDI. Портреты Valve
скачиваются по одному в фоне и кэшируются; во время распознавания сеть не используется.

Оверлей разрешает захват по свежему GSI во время драфта и ограничивает съёмку до горна.
PrintWindow, GetDC(NULL) и BitBlt синхронизируются с композитором Windows, поэтому важно соблюдать паузу между кадрами.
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
from collections import Counter
from dataclasses import dataclass

try:
    from icons import CDN, CONST_PATH, TIMEOUT_SEC, load_const, lower_thread_priority
except ImportError:
    from .icons import CDN, CONST_PATH, TIMEOUT_SEC, load_const, lower_thread_priority

try:
    import i18n
    import overlay_trace
    import paths
except ImportError:
    from . import i18n, overlay_trace, paths

ROOT = paths.ROOT
CACHE_DIR = paths.CACHE_DIR
PORTRAIT_CACHE = os.path.join(CACHE_DIR, "portraits")
TOPBAR_HEIGHT = 0.07
SAMPLE_W, SAMPLE_H = 20, 11
MAX_DISTANCE = 1200.0  # на настоящих снимках верные совпадения 230–960
MARGIN = 80.0          # минимальный отрыв верного героя на снимках 05.12 — 128
CAPTURE_SEC = 2.0       # не чаще одного снимка в 2 с
CAPTURE_MIN_GAP = 1.0   # даже если распознавание затянулось, между снимками не меньше секунды
MAX_CAPTURES = 150      # жёсткий потолок снимков за матч (~5 минут драфта при 2 с)
PREGAME_CAPTURES = 3    # до горна, если составы не подтверждены на драфте: максимум 3 снимка
WEAK_DISTANCE = 1000.0  # дальше этого совпадение принимается только с большим отрывом (WEAK_MARGIN): на живых снимках
WEAK_MARGIN = 400.0     # 07–08.12 все верные чтения были не дальше 972, а все чтения 1014–1147 с отрывом 88–213 — ложные
CONFIRM = 2             # столько снимков подряд с полными составами — и съёмка для матча закончена
REGION_MARGIN = 0.01    # запас вокруг слотов при съёмке части полосы, доля ширины
MAX_PORTRAIT_BYTES = 512 * 1024
MAX_PORTRAIT_SIDE = 1024
RETRY_SEC = 600
MISSING_CHECK_SEC = 60  # как часто заново смотреть недостающие портреты (сами докачки — не чаще RETRY_SEC)
SAVE_FEATURES_SEC = 30  # кэш признаков на диск — не чаще (пока идёт докачка) или сразу, как очередь опустела
FEATURES_FILE = "features.json"  # признаки эталонов рядом с портретами, чтобы не декодировать PNG при каждом запуске
FEATURES_VERSION = "1"  # дополняется размером образца и кадрированием ниже: сменились — кэш признаков пересчитается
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
# Та же часть горизонтального портрета 256×144 с CDN, что видна во внутренней части слота.
REF_CROP = (0.1, 0.1, 0.8, 0.65)  # (x, y, ширина, высота) долями, как в crop()
FEATURES_VERSION += ":%dx%d:%s" % (SAMPLE_W, SAMPLE_H, ",".join(map(str, REF_CROP)))
EMPTY_DEVIATION = 20.0
LOW_CONTRAST_DEVIATION = 26.0  # в зоне пересечения пустых слотов и тёмных портретов требуем более уверенное совпадение
# Тёмный портрет отличает от пустого слота отрыв, а не расстояние. Живые снимки 08.12 (2560×1440): Shadow Fiend —
# расстояние 598 и 816 при отрыве 1227 и 828; ложные кандидаты в этой зоне — отрыв не больше 243 при 755–1519.
LOW_CONTRAST_DISTANCE = 1000.0
LOW_CONTRAST_MARGIN = 600.0
EMPTY_BRIGHTNESS = 18.0  # средняя яркость ниже этого — тёмный пустой слот (демо, тренировка), не портрет


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    rgb: bytes
    # снимок части полосы: смещение слева и полный размер полосы (0 — картинка и есть вся полоса).
    # Слоты заданы долями полной полосы, crop() пересчитывает их в пиксели этой части.
    ox: int = 0
    fw: int = 0
    fh: int = 0


def full_strip(image):
    """Часть полосы -> полная полоса (недостающее закрашено чёрным) для отладочного BMP."""
    if not image.fw and not image.fh:
        return image
    fw, fh = image.fw or image.width, image.fh or image.height
    out = bytearray(fw * fh * 3)
    row = image.width * 3
    for y in range(image.height):
        start = (y * fw + image.ox) * 3
        out[start:start + row] = image.rgb[y * row:(y + 1) * row]
    return Image(fw, fh, bytes(out))


# Per Monitor V2 включаем только в потоке захвата (SetThreadDpiAwarenessContext): иначе при масштабе 125 %
# координаты виртуальные. Процесс целиком не трогаем — окно оверлея (tkinter) в том же процессе и его
# размеры/позиция не должны поменяться. Фоновый поток ScreenDraft включает режим один раз при старте
# (prepare_capture_thread) и не переключает его на каждом снимке.
_tls = threading.local()


def prepare_capture_thread():
    """Поток съёмки: DPI-режим один раз на весь поток и пониженный приоритет."""
    if _thread_dpi_aware() is not None:
        _tls.dpi_aware = True
    lower_thread_priority()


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
    if not (0 < width <= MAX_PORTRAIT_SIDE and 0 < height <= MAX_PORTRAIT_SIDE):
        raise ValueError("размер PNG")
    if depth != 8 or color not in (2, 6) or compression or filtering or interlace:
        raise ValueError("поддерживаются только RGB/RGBA 8 бит без interlace")
    channels = 3 if color == 2 else 4
    stride = width * channels
    expected = height * (stride + 1)
    inflater = zlib.decompressobj()
    raw = inflater.decompress(compressed, expected + 1)
    if len(raw) != expected or not inflater.eof:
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


def _signature(image):
    """(разброс яркости, признаки) по одному уменьшению картинки."""
    small = resize_rgb(image)
    rgb = small.rgb
    lumas = [0.299 * rgb[i] + 0.587 * rgb[i + 1] + 0.114 * rgb[i + 2] for i in range(0, len(rgb), 3)]
    mean = sum(lumas) / len(lumas)
    deviation = math.sqrt(sum((v - mean) ** 2 for v in lumas) / len(lumas))
    if mean < EMPTY_BRIGHTNESS:
        return 0.0, (0.0,) * (SAMPLE_W * SAMPLE_H * 3)  # тёмный слот считаем пустым
    if deviation < 1e-6:
        return deviation, (0.0,) * (SAMPLE_W * SAMPLE_H * 3)
    return deviation, tuple((channel - mean) / deviation for channel in rgb)


def features(image):
    return _signature(image)[1]


def crop(image, slot):
    x, y, w, h = slot
    full_w, full_h = image.fw or image.width, image.fh or image.height
    x0, y0 = round(x * full_w) - image.ox, round(y * full_h)
    x1, y1 = round((x + w) * full_w) - image.ox, round((y + h) * full_h)
    if x0 < 0 or y0 < 0 or x1 > image.width or y1 > image.height or x1 <= x0 or y1 <= y0:
        return None
    stride = image.width * 3
    row_len = (x1 - x0) * 3
    data = b"".join(image.rgb[y * stride + x0 * 3:y * stride + x0 * 3 + row_len] for y in range(y0, y1))
    return Image(x1 - x0, y1 - y0, data)


def capture_region():
    """Доли полосы для снимка: (x0, x1, y1) — прямоугольник всех слотов обеих раскладок с запасом."""
    boxes = [box for layout in LAYOUTS.values() for box in layout]
    x0 = max(0.0, min(x for x, _y, _w, _h in boxes) - REGION_MARGIN)
    x1 = min(1.0, max(x + w for x, _y, w, _h in boxes) + REGION_MARGIN)
    y1 = min(1.0, max(y + h for _x, y, _w, h in boxes) + REGION_MARGIN)
    return x0, x1, y1


def ref_features(image):
    part = crop(image, REF_CROP)
    return features(part if part is not None else image)


def _prepare(references):
    return {key: ref_features(value) if isinstance(value, Image) else value for key, value in references.items()}


def _best_by_features(needle, references):
    # квадрат евклидова расстояния; math.dist считает в C — в ~20 раз быстрее цикла на Python
    best = second = math.inf
    best_key = None
    for key, reference in references.items():
        target = ref_features(reference) if isinstance(reference, Image) else reference
        distance = math.dist(needle, target) ** 2
        if distance < best:
            best, second, best_key = distance, best, key
        elif distance < second:
            second = distance
    if best_key is None:
        return None, math.inf, 0.0
    return best_key, best, second - best


def _round(value):
    return round(value, 1) if isinstance(value, (int, float)) and math.isfinite(value) else None


def _scan(strip, references, layout, sides=("radiant", "dire"), with_slots=False, rows=None):
    """rows — список для журнала: по строке на слот [сторона, слот, вердикт, лучший герой, расстояние, отрыв, контраст]."""
    prepared = _prepare(references)
    picks = {"radiant": [], "dire": []}
    count, total = 0, 0.0
    for index, slot in enumerate(layout):
        side = "radiant" if index < 5 else "dire"
        if side not in sides:
            continue
        candidate = crop(strip, slot)
        if candidate is None:
            if rows is not None:
                rows.append([side, index % 5, "out", None, None, None, None])
            continue
        deviation, needle = _signature(candidate)
        if deviation < EMPTY_DEVIATION:
            if rows is not None:
                rows.append([side, index % 5, "empty", None, None, None, _round(deviation)])
            continue
        key, distance, margin = _best_by_features(needle, prepared)
        if deviation < LOW_CONTRAST_DEVIATION and (
                distance > LOW_CONTRAST_DISTANCE or not LOW_CONTRAST_MARGIN <= margin < math.inf):
            verdict = "dark"
        elif key is None or distance > MAX_DISTANCE:
            verdict = "far"
        elif distance > WEAK_DISTANCE and margin < WEAK_MARGIN:
            verdict = "weak"
        elif margin < MARGIN:
            verdict = "close"
        else:
            verdict = "ok"
            picks[side].append((index % 5, key, distance))
        if rows is not None:
            rows.append([side, index % 5, verdict, key, _round(distance), _round(margin), _round(deviation)])
    slots, found_by_side = {}, {}
    for side, found in picks.items():
        found_by_side[side] = found
        # один герой в двух слотах одной стороны — это не пик, а ложное совпадение пустых слотов: выкидываем все копии
        keys = [key for _pos, key, _distance in found]
        kept = [item for item in found if keys.count(item[1]) == 1]
        for row in rows or ():
            if row[0] == side and row[2] == "ok" and keys.count(row[3]) > 1:
                row[2] = "dup"
        picks[side] = [key for _pos, key, _distance in kept]
        slots[side] = {pos: key for pos, key, _distance in kept}
        count += len(kept)
        total += sum(distance for _pos, _key, distance in kept)
    result = {"radiant": picks["radiant"], "dire": picks["dire"], "confident": count > 0}
    if with_slots:
        result["slots"] = slots  # номер слота 0–4 → герой: ScreenDraft копит пики между снимками
        result["distances"] = {side: {pos: distance for pos, key, distance in found if slots[side].get(pos) == key}
                               for side, found in found_by_side.items()}
    return result, count, total


def recognize(strip, references, sides=("radiant", "dire"), with_slots=False, report=None):
    """Пробует обе раскладки (экран выбора и игра); побеждает больше уверенных слотов.
    report — список для журнала: в него попадает разбор каждого слота обеих раскладок."""
    prepared = _prepare(references)
    best = None
    for name, layout in LAYOUTS.items():
        rows = None if report is None else []
        result, count, total = _scan(strip, prepared, layout, sides, with_slots, rows)
        if report is not None:
            report.append({"name": name, "slots": rows})
        if best is None or (-count, total) < best[0]:
            best = ((-count, total), result)
    return best[1]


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

    def __init__(self, const=None, cache_dir=PORTRAIT_CACHE, fetch=None, clock=time.monotonic, base=CDN,
                 features_path=None):
        const = load_const(CONST_PATH) if const is None else const
        self.paths = {}
        for row in (const.get("heroes") or {}).values():
            if isinstance(row, list) and len(row) >= 2:
                key = os.path.splitext(os.path.basename(str(row[1])))[0]
                if KEY_RE.fullmatch(key):
                    self.paths[key] = row[1]
        self.cache_dir = cache_dir
        self.features_path = features_path or os.path.join(cache_dir, FEATURES_FILE)
        self.fetch = fetch or self._fetch
        self.clock = clock
        self.base = base
        self.failed = {}
        self.pending = set()
        self.queue = queue.Queue()
        self.worker = None
        self.lock = threading.Lock()
        self.images = {}
        self.version = 0          # растёт после каждой докачки: признаки эталонов пересчитываются только тогда
        self._features = None     # (версия, {key: признаки})
        self._feature_cache = None
        self._missing_at = None   # когда последний раз собирали признаки при недостающих портретах
        self._unsaved = False     # кэш признаков изменился, но ещё не записан
        self._saved_at = None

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
        # уже скачанный портрет не качаем снова (раньше каждый пакет GSI заново ставил в очередь все портреты)
        if os.path.isfile(self.file_for(key)):
            return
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
        lower_thread_priority()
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
        self.version += 1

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

    def features(self):
        """{key: признаки эталона} для recognize(). Декодировать PNG на чистом Python дорого (~80 мс на портрет),
        поэтому признаки хранятся на диске (FEATURES_FILE, по размеру и mtime файла) и в памяти до следующей
        докачки. Отсутствующие портреты ставятся в фоновую очередь — и снова (не чаще RETRY_SEC на портрет), если докачка не удалась
        (иначе после неудачи без сети портрет не появился бы до перезапуска оверлея)."""
        cached = self._features is not None and self._features[0] == self.version
        if cached and (self._missing_at is None or self.clock() - self._missing_at < MISSING_CHECK_SEC):
            self._flush_feature_cache()
            return self._features[1]
        version = self.version
        if self._feature_cache is None:
            self._feature_cache = self._load_feature_cache()
        cache, out, missing = self._feature_cache, {}, False
        for key in self.paths:
            path = self.file_for(key)
            try:
                st = os.stat(path)
            except OSError:
                self._schedule(key)
                missing = True
                continue
            stamp = [st.st_size, int(st.st_mtime)]
            row = cache.get(key)
            if row and row[0] == stamp:
                out[key] = tuple(row[1])
                continue
            try:
                with open(path, "rb") as fh:
                    feats = ref_features(decode_png(fh.read()))
            except (OSError, ValueError, zlib.error):
                try:
                    os.remove(path)
                except OSError:
                    pass
                self.failed[key] = self.clock()
                missing = True
                continue
            cache[key] = [stamp, [round(v, 5) for v in feats]]
            out[key] = tuple(cache[key][1])
            self._unsaved = True
        self._missing_at = self.clock() if missing else None
        self._flush_feature_cache()
        self._features = (version, out)
        return out

    def _flush_feature_cache(self):
        """Пока докачиваются портреты, весь кэш (~0,5–1 МБ JSON) пишется не чаще раза в SAVE_FEATURES_SEC."""
        if not self._unsaved:
            return
        now = self.clock()
        if self.pending and self._saved_at is not None and now - self._saved_at < SAVE_FEATURES_SEC:
            return
        self._save_feature_cache(self._feature_cache)
        self._unsaved, self._saved_at = False, now

    def _load_feature_cache(self):
        try:
            with open(self.features_path, encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("v") == FEATURES_VERSION and isinstance(data.get("rows"), dict):
                return data["rows"]
        except (OSError, ValueError, AttributeError):
            pass
        return {}

    def _save_feature_cache(self, rows):
        try:
            os.makedirs(os.path.dirname(self.features_path), exist_ok=True)
            tmp = self.features_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"v": FEATURES_VERSION, "rows": rows}, fh, separators=(",", ":"))
            os.replace(tmp, self.features_path)
        except OSError:
            pass

    @staticmethod
    def _fetch(url):
        req = urllib.request.Request(url, headers={"User-Agent": "dota-tracker-screen-draft"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as response:
            return response.read(MAX_PORTRAIT_BYTES + 1)


def _fail(reason, **info):
    """Снимок не получился: запомнить причину для журнала (last_capture_info) и вернуть None."""
    _tls.info = {"failed": reason, **info}
    return None


def last_capture_info():
    """Что известно о последнем снимке в этом потоке: {"failed": причина, ...} или {"client": [ширина, высота]}."""
    return getattr(_tls, "info", None) or {}


WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x20, 0x80000, 0x08000000


def _see_through(user32, hwnd):
    """Прозрачный оверлей поверх игры (Discord, NVIDIA, Steam, наш собственный): слоёное окно, которое не берёт
    клики или фокус. Игрок видит Dota сквозь него, поэтому съёмке полосы оно не мешает. Обычное окно другой
    программы поверх полосы по-прежнему отменяет снимок: чужое содержимое не читаем."""
    try:
        style = int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20))  # GWL_EXSTYLE
    except (TypeError, ValueError):
        return False
    return bool(style & WS_EX_LAYERED and style & (WS_EX_TRANSPARENT | WS_EX_NOACTIVATE))


def _window_info(user32, hwnd, rect=None):
    """Чьё это окно: класс, заголовок, pid — чтобы в журнале было видно, что перекрыло полосу."""
    info = {}
    try:
        text = ctypes.create_unicode_buffer(160)
        user32.GetClassNameW(ctypes.c_void_p(hwnd), text, 160)
        info["class"] = text.value
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), text, 160)
        info["title"] = text.value
        if rect is not None:
            info["rect"] = [rect.left, rect.top, rect.right, rect.bottom]
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        info["exstyle"] = "0x%08x" % (int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)) & 0xFFFFFFFF)
        info["pid"] = pid.value  # имя программы по pid смотрит читатель журнала: чужие процессы клиент не открывает
    except Exception:  # noqa: BLE001 — сведения только для журнала
        pass
    return info


def capture_topbar(region=None):
    """Верхние 7% клиентской области Dota 2; нет окна/свёрнуто -> None.
    Сначала содержимое самого окна (PrintWindow: без чужих оверлеев поверх), не вышло — экран (BitBlt).
    region=(x0, x1, y1) долями полосы — снять только эту часть (Image.ox/fw/fh помнят, где она в полосе)."""
    _tls.info = None
    if os.name != "nt":
        return None
    if getattr(_tls, "dpi_aware", False):  # поток съёмки уже в нужном DPI-режиме: не переключаем на каждом снимке
        return _capture_topbar(region)
    previous = _thread_dpi_aware()
    try:
        return _capture_topbar(region)
    finally:
        _thread_dpi_restore(previous)


_GDI = None


def _gdi():
    """Прототипы user32/gdi32 один раз на процесс, а не на каждый снимок."""
    global _GDI
    if _GDI is not None:
        return _GDI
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
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindow.restype = ctypes.c_void_p
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = ctypes.c_bool
    user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.GetDC.restype = ctypes.c_void_p
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    user32.PrintWindow.restype = ctypes.c_bool
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
    gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_ulong]
    gdi32.CreateDIBSection.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.BitBlt.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_void_p] + [ctypes.c_int] * 2 + [ctypes.c_ulong]
    gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
    _GDI = (user32, gdi32, RECT, POINT, BITMAPINFOHEADER)
    return _GDI


PW_CLIENTONLY, PW_RENDERFULLCONTENT = 1, 2
# Снимок самого окна (PrintWindow). False — сразу экран, как до 0.1.10: выключатель на случай фризов в игре,
# ставится из profile\settings.json ключом "capture_window": false.
WINDOW_CAPTURE = True
BLANK_SPREAD = 12  # разброс каждого канала не больше этого — кадр одноцветный (чаще всего чёрный): окно не отдалось


def _blank(bgra):
    """Одноцветный кадр: PrintWindow не достал картинку игры (так бывает в исключительном полноэкранном режиме)."""
    for channel in range(3):
        values = bgra[channel::4]
        if max(values) - min(values) > BLANK_SPREAD:
            return False
    return True


def _to_image(bgra, width, height, ox, full_w, full_h):
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    if (ox, width, height) == (0, full_w, full_h):
        return Image(width, height, bytes(rgb))
    return Image(width, height, bytes(rgb), ox=ox, fw=full_w, fh=full_h)


def _read_bits(address, size):
    """Пиксели DIB-секции по адресу из CreateDIBSection (в тестах подменяется)."""
    return ctypes.string_at(address, size)


def _print_window(user32, gdi32, BITMAPINFOHEADER, hwnd, ox, width, height):
    """Содержимое самого окна Dota 2 через PrintWindow: композитор отдаёт картинку окна без окон поверх него
    (оверлеи Discord, NVIDIA, Steam, наш, любые программы). Возвращает BGRA полосы или причину неудачи строкой.
    Битмап — только от левого края клиентской области до правого края нужной полосы и высотой с полосу:
    остальное окно Windows обрезает, лишнего не копирует."""
    memory = section = old = None
    span = ox + width
    try:
        memory = gdi32.CreateCompatibleDC(None)
        if not memory:
            return "Windows не выделила память под снимок окна"
        info = BITMAPINFOHEADER()
        info.biSize = ctypes.sizeof(info)
        info.biWidth, info.biHeight = span, -height  # сверху вниз, как экран
        info.biPlanes, info.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        section = gdi32.CreateDIBSection(memory, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not section or not bits.value:
            return "Windows не выделила память под снимок окна (CreateDIBSection)"
        old = gdi32.SelectObject(memory, section)
        if not old:
            return "сбой подготовки снимка окна (SelectObject)"
        if not user32.PrintWindow(hwnd, memory, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            return "окно не отдало картинку (PrintWindow)"
        gdi32.GdiFlush()
        raw = _read_bits(bits.value, span * height * 4)
        if ox:
            row, skip = width * 4, ox * 4
            raw = b"".join(raw[y * span * 4 + skip:y * span * 4 + skip + row] for y in range(height))
        if _blank(raw):
            return "окно отдало пустой кадр (исключительный полноэкранный режим?)"
        return raw
    finally:
        if memory and old:
            gdi32.SelectObject(memory, old)
        if section:
            gdi32.DeleteObject(section)
        if memory:
            gdi32.DeleteDC(memory)


def _capture_topbar(region=None):
    if os.name != "nt":
        return None
    user32, gdi32, RECT, POINT, BITMAPINFOHEADER = _gdi()
    hwnd = user32.FindWindowW(None, "Dota 2")
    if not hwnd:
        return _fail("окно Dota 2 не найдено")
    if user32.IsIconic(hwnd):
        return _fail("окно Dota 2 свёрнуто")
    rect = RECT()
    origin = POINT(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)) or not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return _fail("не удалось узнать размер окна Dota 2")
    client = [rect.right - rect.left, rect.bottom - rect.top]
    full_w, full_h = rect.right - rect.left, round((rect.bottom - rect.top) * TOPBAR_HEIGHT)
    if full_w <= 0 or full_h <= 0:
        return _fail("окно Dota 2 нулевого размера", client=client)
    ox, width, height = 0, full_w, full_h
    if region:
        fx0, fx1, fy1 = region
        ox = max(0, math.floor(fx0 * full_w))
        width = min(full_w, math.ceil(fx1 * full_w)) - ox
        height = min(full_h, math.ceil(fy1 * full_h))
        if width <= 0 or height <= 0:
            return _fail("пустая область съёмки", client=client)
    # 1. Само окно: фокус не нужен, чужие окна и оверлеи поверх в кадр не попадают.
    started = time.perf_counter()
    raw = (_print_window(user32, gdi32, BITMAPINFOHEADER, hwnd, ox, width, height) if WINDOW_CAPTURE
           else "снимок окна выключен в настройках")
    ms = round((time.perf_counter() - started) * 1000, 1)
    if isinstance(raw, bytes):
        _tls.info = {"client": client, "through": [], "method": "окно (PrintWindow)", "ms": ms}
        return _to_image(raw, width, height, ox, full_w, full_h)
    # 2. Запасной путь — экран (BitBlt), как до 0.1.10: здесь в кадр попадает всё, что поверх игры.
    started = time.perf_counter()
    image = _capture_screen(user32, gdi32, RECT, BITMAPINFOHEADER, hwnd, origin, client, ox, width, height,
                            full_w, full_h)
    info = _tls.info or {}
    info.update(method="экран (BitBlt)", ms=round((time.perf_counter() - started) * 1000, 1),
                window_failed=raw, window_ms=ms)
    _tls.info = info
    return image


def _capture_screen(user32, gdi32, RECT, BITMAPINFOHEADER, hwnd, origin, client, ox, width, height, full_w, full_h):
    """Запасной путь: BitBlt экранного DC. Экран содержит всё поверх игры, поэтому Dota должна быть активным окном,
    а поверх полосы — только прозрачные оверлеи."""
    foreground = user32.GetForegroundWindow()
    if foreground != hwnd:
        return _fail("Dota 2 — не активное окно", window=_window_info(user32, foreground) if foreground else None)
    rect = RECT()
    left, top = origin.x + ox, origin.y
    current = hwnd
    through = []
    for _ in range(512):
        current = user32.GetWindow(current, 3)  # GW_HWNDPREV
        if not current:
            break
        if user32.IsWindowVisible(current):
            if not user32.GetWindowRect(current, ctypes.byref(rect)):
                return _fail("не удалось узнать размер окна поверх Dota 2", client=client)
            if rect.left < left + width and rect.right > left and rect.top < top + height and rect.bottom > top:
                window = _window_info(user32, current, rect)
                if _see_through(user32, current):
                    through.append(window.get("title") or window.get("class") or "?")
                    continue
                name = (window.get("title") or window.get("class") or "").strip()[:24]
                return _fail("полосу пиков перекрывает другое окно поверх Dota 2", client=client,
                             hint=i18n.t("ov.trouble.window", name=name) if name else i18n.t("ov.trouble.over"),
                             area=[left, top, left + width, top + height], window=window)
    else:
        return _fail("слишком много окон поверх Dota 2", client=client)
    screen = memory = bitmap = old = None
    try:
        screen = user32.GetDC(None)
        if not screen:
            return _fail("Windows не дала доступ к экрану (GetDC)", client=client)
        memory = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
        if not memory or not bitmap:
            return _fail("Windows не выделила память под снимок", client=client)
        old = gdi32.SelectObject(memory, bitmap)
        if not old:
            return _fail("сбой подготовки снимка (SelectObject)", client=client)
        if not gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, 0x00CC0020):  # SRCCOPY
            return _fail("Windows не отдала картинку экрана (BitBlt)", client=client)
        if user32.GetForegroundWindow() != hwnd or not gdi32.SelectObject(memory, old):
            return _fail("во время снимка Dota 2 перестала быть активным окном", client=client)
        old = None
        info = BITMAPINFOHEADER()
        info.biSize = ctypes.sizeof(info)
        info.biWidth, info.biHeight = width, -height
        info.biPlanes, info.biBitCount = 1, 32
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(info), 0) != height:
            return _fail("Windows не отдала пиксели снимка (GetDIBits)", client=client)
        _tls.info = {"client": client, "through": through}
        return _to_image(buffer.raw, width, height, ox, full_w, full_h)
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
    write_bmp(path, full_strip(image))  # полная полоса для CLI --file
    _prune_debug(cache_dir)
    return path


def _empty():
    return {"radiant": [], "dire": [], "confident": False, "slots": {"radiant": {}, "dire": {}},
            "confirmed_slots": {"radiant": {}, "dire": {}}}


class ScreenDraft:
    """Один поток захвата на матч. Каждый шаг проверяет разрешение и поколение состояния."""

    def __init__(self, store=None, capture=capture_topbar, cache_dir=CACHE_DIR, clock=time.monotonic,
                 threaded=True, debug=False, on_error=None):
        self.store = store or PortraitStore()
        self.capture = capture
        self.cache_dir = cache_dir
        self.region = capture_region()
        self.clock = clock
        self.threaded = threaded
        self.debug = debug
        self.on_error = on_error
        self._prepared = None
        self._prefetched = False
        self.lock = threading.Lock()
        self.thread = self.stop_event = self._retiring = None
        self.version = self.generation = 0
        self._new_match(None)

    def _new_match(self, match_id):
        self._stop()
        self.match_id = str(match_id or "")
        self.result = _empty()
        self.version += 1
        self.debug_first = False
        self.complete_count = 0
        self.last_complete = None
        self.captures = 0
        self.limit = MAX_CAPTURES
        self.pregame = False
        self.memory = {"radiant": {}, "dire": {}}
        self.evidence = {"radiant": {}, "dire": {}}  # слот → лучшее (наименьшее) расстояние героя из memory
        self.last_slots = {"radiant": {}, "dire": {}}
        self.last_image = None
        self.deadline = None
        self.trouble = None  # короткая причина для игрока, почему полосу пиков не удаётся снять
        self.done = self.closed = False

    def reset(self, match_id=None):
        with self.lock:
            self._new_match(match_id)

    def start(self, match_id=None, own_team=None, *, pregame=False, deadline=None):
        """Обновить разрешение на захват, фазу и лимит до запуска потока."""
        match_id = str(match_id or "")
        with self.lock:
            if self.match_id != match_id:
                if self.match_id in ("", "0") and not self.closed:
                    self.match_id = match_id
                else:
                    self._new_match(match_id)
            if self.closed or (self.pregame and not pregame):
                return
            if pregame and not self.pregame:
                self.generation += 1
                self.pregame = True
                self.limit = min(MAX_CAPTURES, self.captures + PREGAME_CAPTURES)
                self.done = self.complete_count >= CONFIRM or self.captures >= self.limit
            self.deadline = deadline
            if self.done:
                return
            self.running = True
            prefetch, self._prefetched = not self._prefetched, True
            if self.threaded and not (self.thread and self.thread.is_alive()):
                if not (self._retiring and self._retiring.is_alive()):
                    self._retiring = None
                    self.stop_event = threading.Event()
                    self.thread = threading.Thread(target=self._run, args=(self.stop_event,), name="screen-draft",
                                                   daemon=True)
                    self.thread.start()
        if prefetch:
            self.store.prefetch()

    def _stop(self):
        self.generation += 1
        if self.stop_event is not None:
            self.stop_event.set()
            self._retiring = self.thread
        self.thread = self.stop_event = None
        self.running = False

    def stop(self):
        with self.lock:
            self._stop()

    def finish(self):
        """Запретить дальнейший захват для текущего матча."""
        with self.lock:
            self.done = self.closed = True
            self._stop()
            image, match_id, self.last_image = self.last_image, self.match_id, None
        if image is not None:
            self._debug(image, "%s_last" % (match_id or "unknown"))

    def picks(self):
        with self.lock:
            return {"radiant": list(self.result["radiant"]), "dire": list(self.result["dire"]),
                    "confident": self.result["confident"], "trouble": self.trouble,
                    **{field: {side: dict(slots) for side, slots in self.result[field].items()}
                       for field in ("slots", "confirmed_slots")}}

    def _debug(self, image, match_id):
        try:
            save_debug(image, match_id, self.cache_dir)
        except OSError as exc:
            if self.on_error is not None:
                self.on_error("capture-debug", exc)

    def _references(self):
        getter = getattr(self.store, "features", None)
        if getter is not None:
            return getter()
        references = self.store.references()  # простое хранилище (тесты): признаки считаем сами
        if self._prepared is None or self._prepared[0] != len(references):
            self._prepared = (len(references), _prepare(references))
        return self._prepared[1]

    def _process(self, image, report=None):
        references = self._references()
        if report is not None:
            report.append(len(references))
        if not references:
            return _empty()
        return recognize(image, references, with_slots=True, report=report)

    def _allowed(self):
        return (self.running and not self.done
                and (self.deadline is None or self.clock() < self.deadline))

    def step(self):
        """Снять один кадр, если фаза матча и срок действия пакета GSI разрешают захват."""
        with self.lock:
            if not self._allowed() or self.captures >= self.limit:
                self.done = self.done or self.captures >= self.limit
                return False
            self.captures += 1
            generation = self.generation
            shot = {"n": self.captures, "limit": self.limit, "pregame": self.pregame, "match": self.match_id}
        image, result = None, _empty()
        report = [] if overlay_trace.enabled() else None
        try:
            _tls.info = None
            image = self.capture(region=self.region)
            info = last_capture_info()
            if image is not None:
                result = self._process(image, report)
        except Exception as exc:  # noqa: BLE001 — сбой захвата не должен останавливать поток
            info = {"failed": "ошибка: %s: %s" % (type(exc).__name__, exc)}
            if self.on_error is not None:
                self.on_error("capture", exc)
        if report is not None:
            if image is None:
                overlay_trace.emit("capture", **shot, **{"failed": "снимок пустой", **info})
            else:
                overlay_trace.emit("capture", **shot, client=info.get("client"), through=info.get("through") or [],
                                   method=info.get("method"), ms=info.get("ms"), window_failed=info.get("window_failed"),
                                   strip=[image.fw or image.width, image.fh or image.height],
                                   references=report[0] if report else 0, layouts=report[1:],
                                   picks={side: result[side] for side in ("radiant", "dire")})
        with self.lock:
            if generation != self.generation or not self._allowed():
                return self._allowed()
            trouble = info.get("hint") if image is None else None
            if trouble != self.trouble:
                self.trouble = trouble
                self.version += 1
            if self.debug and image is not None:
                self.last_image = image
                if not self.debug_first:
                    self._debug(image, self.match_id)
                    self.debug_first = True
            observed = result["slots"]
            counts = Counter(key for slots in observed.values() for key in slots.values())
            if self.debug and image is not None and 7 <= sum(counts.values()) < 10:
                # Почти полный драфт с непрочитанным слотом: по этому кадру видно, что мешает (оверлей, тёмный портрет).
                self._debug(image, "%s_partial" % (self.match_id or "unknown"))
            full = all(len(slots) == 5 for slots in observed.values()) and len(counts) == 10
            complete = tuple(tuple(sorted(slots.items())) for slots in observed.values()) if full else None
            self.complete_count = (self.complete_count + 1 if complete == self.last_complete else 1) if full else 0
            self.last_complete = complete
            merged = self._merge(observed, counts, result.get("distances"))
            if merged != self.result:
                self.result = merged
                self.version += 1
            if self.complete_count >= CONFIRM or self.captures >= self.limit:
                self.done = True
                # emit, а не changed: иначе следом в журнале повторилось бы «разрешена», будто съёмка продолжается.
                overlay_trace.emit("capture", decision="завершена", match=self.match_id,
                                   why="составы подтверждены %d снимками подряд" % CONFIRM
                                   if self.complete_count >= CONFIRM else
                                   "исчерпан лимит снимков (%d)" % self.limit)
            return self._allowed()

    def _merge(self, slots, counts, distances=None):
        """Копим пики по слотам между снимками: верный герой, распознанный раньше, не теряется, если в следующем
        снимке слот не прочитался (переход экранов, анимация). Если герой переехал в другой слот (обмен героями),
        старая запись удаляется. Пик в Dota не меняется, поэтому подтверждённого героя в слоте другой герой заменяет,
        только когда прочитан увереннее (расстояние меньше): после выбора Dota подгружает косметику, портрет в слоте
        становится другим и читается как чужой герой (матч 08.12: Oracle 680 → «Warlock» 1147). Под self.lock."""
        confirmed = {}
        for side in ("radiant", "dire"):
            memory, evidence = self.memory[side], self.evidence[side]
            known = self.result["confirmed_slots"][side]
            current = dict(slots[side])
            measured = (distances or {}).get(side) or {}
            for pos, key in list(current.items()):
                distance = measured.get(pos, math.inf)
                held = memory.get(pos)
                if (held is not None and held != key and known.get(pos) == held and key not in memory.values()
                        and distance >= evidence.get(pos, math.inf)):
                    del current[pos]
                    continue
                for old_pos in [p for p, k in memory.items() if k == key and p != pos]:
                    del memory[old_pos]
                    evidence.pop(old_pos, None)
                evidence[pos] = min(distance, evidence[pos]) if held == key and pos in evidence else distance
                memory[pos] = key
            previous = self.last_slots[side]
            self.last_slots[side] = {pos: key for pos, key in current.items() if counts[key] == 1}
            confirmed[side] = {pos: key for pos, key in memory.items() if counts[key] <= 1
                               and (known.get(pos) == key
                                    or previous.get(pos) == self.last_slots[side].get(pos) == key)}
        # Кадры разных фаз могут оставить одного героя в памяти на обеих сторонах.
        confirmed_counts = Counter(key for team in confirmed.values() for key in team.values())
        merged = {side: [self.memory[side][p] for p in sorted(self.memory[side])] for side in ("radiant", "dire")}
        return {"radiant": merged["radiant"], "dire": merged["dire"],
                "confident": bool(merged["radiant"] or merged["dire"]),
                "slots": {side: dict(slots) for side, slots in self.memory.items()},
                "confirmed_slots": {side: {pos: key for pos, key in team.items() if confirmed_counts[key] == 1}
                                    for side, team in confirmed.items()}}

    def _run(self, stop_event):
        try:
            prepare_capture_thread()
            while not stop_event.is_set():
                started = self.clock()
                if not self.step():
                    break
                stop_event.wait(max(CAPTURE_MIN_GAP, CAPTURE_SEC - (self.clock() - started)))
        finally:
            with self.lock:
                if self.stop_event is stop_event:
                    self.thread = self.stop_event = None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Пики Dota 2 по сохранённой верхней полосе экрана")
    parser.add_argument("--file", required=True, help="сохранённая полоса BMP")
    args = parser.parse_args(argv)
    image = read_bmp(args.file)
    store = PortraitStore()
    store.prefetch()
    deadline = time.monotonic() + 300
    while store.pending and time.monotonic() < deadline:  # CLI: докачать портреты, а не выйти с пустым набором
        time.sleep(0.5)
    references = store.references()
    started = time.monotonic()
    result = recognize(image, references)
    print(json.dumps(result, ensure_ascii=False))
    print(f"эталонов {len(references)}, распознавание {time.monotonic() - started:.2f} с", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
