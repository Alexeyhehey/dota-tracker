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
import operator
from collections import Counter
from dataclasses import dataclass
from itertools import compress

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


_LANE_LIMIT = 65536  # 16-битная полоса на байт в resize_rgb: сумма блока должна быть меньше


def resize_rgb(image, width=SAMPLE_W, height=SAMPLE_H):
    """Усреднение исходных пикселей по прямоугольным блокам (результат бит в бит как у _resize_slices, ~3× быстрее).
    Каждый байт строки — 16-битная полоса большого целого: строки блока складываются одним сложением целых, а
    столбцы блока — сдвигами того же целого на пиксель (48 бит): полоса суммы S_n = Σ acc >> 48k, k < n, в пикселе x0
    — сумма канала по пикселям x0..x0+n-1. Переноса между полосами нет, пока 255 · строк · столбцов блока < 65536
    (слоты полосы и эталоны 256×144 — с запасом); иначе — прежний путь срезами."""
    if width <= 0 or height <= 0 or not image.width or not image.height:
        raise ValueError("размер изображения")
    src, sw, sh = image.rgb, image.width, image.height
    columns = []
    for ox in range(width):
        x0 = ox * sw // width
        x1 = min(sw, max(x0 + 1, (ox + 1) * sw // width))
        columns.append((x0 * 3, x1 - x0))
    widths = sorted({n for _start, n in columns})
    tallest = max(min(sh, max(oy * sh // height + 1, (oy + 1) * sh // height)) - oy * sh // height
                  for oy in range(height))
    if 255 * tallest * widths[-1] >= _LANE_LIMIT:
        return _resize_slices(image, width, height)
    row_len = sw * 3
    size = row_len * 2 + 8
    out = bytearray(width * height * 3)
    wide = bytearray(row_len * 2)
    dst = 0
    for oy in range(height):
        y0 = oy * sh // height
        y1 = min(sh, max(y0 + 1, (oy + 1) * sh // height))
        acc = 0
        for y in range(y0, y1):
            wide[0::2] = src[y * row_len:(y + 1) * row_len]
            acc += int.from_bytes(wide, "little")
        sums, total, k = {}, 0, 0
        for n in widths:
            while k < n:
                total += acc >> (48 * k)
                k += 1
            sums[n] = memoryview(total.to_bytes(size, "little")).cast("H")
        rows = y1 - y0
        for start, n in columns:
            lanes, count = sums[n], n * rows
            out[dst] = round(lanes[start] / count)
            out[dst + 1] = round(lanes[start + 1] / count)
            out[dst + 2] = round(lanes[start + 2] / count)
            dst += 3
    return Image(width, height, bytes(out))


def _resize_slices(image, width=SAMPLE_W, height=SAMPLE_H):
    """Прежний resize_rgb: суммы по каналам срезами байтов с шагом 3. Запасной путь для крупных блоков."""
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
    return Image(width, height, bytes(out))


def _signature(image, small=None):
    """(разброс яркости, признаки) по одному уменьшению картинки (small — уже уменьшенная, если есть)."""
    return _signature_small(small if small is not None else resize_rgb(image))


def _signature_small(small):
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


def _box(image, slot):
    """Слот (доли полной полосы) -> (x0, y0, x1, y1) в пикселях этой картинки или None, если слот не влез."""
    x, y, w, h = slot
    full_w, full_h = image.fw or image.width, image.fh or image.height
    x0, y0 = round(x * full_w) - image.ox, round(y * full_h)
    x1, y1 = round((x + w) * full_w) - image.ox, round((y + h) * full_h)
    if x0 < 0 or y0 < 0 or x1 > image.width or y1 > image.height or x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def crop(image, slot):
    box = _box(image, slot)
    if box is None:
        return None
    x0, y0, x1, y1 = box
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


# --- Оверлеи внутри кадра ---
# Счётчик FPS RivaTuner/Afterburner, Steam FPS, статистика NVIDIA, внедряемые Discord и Overwolf рисуются в сам кадр
# Dota: их не убирает ни PrintWindow, ни снимок экрана. Матч 09.12 (2560×1440, 125 %): плашка RTSS — тёмная полоса
# с текстом на строках 9–32 полосы поверх верхней трети пяти портретов Radiant; Razor не читался (1230, «far»),
# Juggernaut — «close». В каждом кадре ищем такую плашку (и клетки, где мигают цифры), портрет сравниваем только по
# незакрытым клеткам образца 20×11, а пороги для частичного совпадения строже.
BAND_FLAT = 0.35      # строка слота с текстом плашки: доля пикселей самого частого цвета (фон) не меньше этой...
BAND_EDGE = 12.0      # ...и средний перепад соседних пикселей (буквы) не меньше этого; у портретов 5–11, у плашки 16–31
BAND_PAD_FLAT = 0.6   # гладкие строки фона плашки над и под текстом (у плашки 0.6–1.0, у портретов до 0.35)
BAND_MIN_ROWS = 3     # меньше строк с текстом в слоте — не плашка
SOLID_FLAT = 0.9      # сплошная полоса: один цвет в такой доле строки слота...
SOLID_EDGE = 0.8      # ...и перепад меньше этого (у портретов 5–11, у травы карты 1.1–2, у залитой полосы 0)
SOLID_REACH = 6       # однотонные строки ищутся и на столько строк выше и ниже внутренней части слота
SOLID_MIN_ROWS = 3    # отрезок однотонных строк не короче этого
SOLID_EMPTY = 0.6     # однотонных строк больше этой доли слота — это пустой слот, а не плашка
BAND_SINGLE_ROWS = 3  # плашка над одним слотом: столько чётных строк с текстом (у портретов матчей 07–09.12 — 0–1)
BAND_QUANT = 32       # цвета сравниваются с точностью до 32 уровней на канал (8 ступеней): полупрозрачный фон над
#                       ярким портретом (Razor) при 24 рассыпался на два-три цвета
MIN_VISIBLE = 0.35    # видно меньше этой доли портрета — слот «закрыт», не угадываем
PARTIAL_DISTANCE = 900.0  # частичное совпадение: на живой полосе 09.12 верные — 161–387, у пустых слотов — 1135+
PARTIAL_MARGIN = 170.0    # нужный отрыв = PARTIAL_MARGIN / доля видимого (при 64 % — 266; у верных было 534–980;
#                           у ложных на синтетике и полосах рецензии — до 164 и 343 при 45 % видимого)
FLICKER_DELTA = 10.0  # клетка «мигает», если яркость сменилась больше чем на это при том же герое в слоте
#                       (кадры PrintWindow неподвижного портрета совпадают до бита: Dire 09.12 — 379.1 все 20 кадров)...
FLICKER_SHARE = 0.25  # ...и сменилось не больше этой доли клеток (иначе сменился сам портрет)
FLICKER_HITS = 2      # клетка закрывается после стольких миганий за драфт
MAX_MASKS = 4         # разных масок мигания на раскладку, больше — объединяются по сторонам (скорость)
CELLS = SAMPLE_W * SAMPLE_H

_QUANT = bytes(v // BAND_QUANT for v in range(256))
_sumprod = getattr(math, "sumprod", None) or (lambda a, b: sum(map(operator.mul, a, b)))
_LUMAS = {}  # герой -> (признаки, яркость по клеткам): для частичного сравнения, считается один раз на эталон


def _row_stats(image, y, x0, x1):
    """(доля самого частого цвета, средний перепад зелёного канала соседних пикселей, этот цвет) строки слота."""
    start = (y * image.width + x0) * 3
    row = image.rgb[start:start + (x1 - x0) * 3]
    q = row.translate(_QUANT)
    colours = Counter(zip(q[0::6], q[1::6], q[2::6]))  # каждый второй пиксель — цвет фона виден и так
    colour, count = colours.most_common(1)[0]
    flat = count / max(1, sum(colours.values()))
    green = row[1::3]
    edge = sum(map(abs, map(operator.sub, green[1:], green[:-1]))) / max(1, len(green) - 1)
    return flat, edge, colour


def overlay_band(strip, layout):
    """Закрытые оверлеем строки полосы по слотам раскладки: {номер слота: [(верх, низ), ...]}, низ не входит.
    Плашка с текстом (счётчик FPS) и сплошная однотонная полоса без текста."""
    boxes = [_box(strip, slot) for slot in layout]
    cache = {}

    def row(i, y):
        """(доля фона, перепад, цвет) строки y в столбцах слота i (строка может быть и вне слота) или None."""
        box = boxes[i]
        if box is None or not 0 <= y < strip.height:
            return None
        if (i, y) not in cache:
            cache[i, y] = _row_stats(strip, y, box[0], box[2])
        return cache[i, y]

    def stats(i, y):
        box = boxes[i]
        return row(i, y) if box is not None and box[1] <= y < box[3] else None

    out = {}
    for i, rows in _text_band(strip, boxes, stats).items():
        out.setdefault(i, []).append(rows)
    for i, runs in _solid_band(boxes, row).items():
        out.setdefault(i, []).extend(runs)
    return out


def _solid_band(boxes, row):
    """Сплошная однотонная полоса без текста (подложка счётчика между строками, панель NVIDIA или Xbox, уведомление):
    строки, где один цвет занимает почти всю строку слота и перепада почти нет, — отрезок от SOLID_MIN_ROWS строк, и на
    тех же строках тем же цветом минимум в соседнем слоте. Строки ищутся и чуть выше и ниже внутренней части слота:
    полоса, задевшая её краем, видна там целиком. Слот, однотонный почти целиком, — пустой слот, а не плашка.
    Рецензия 09.12: белая или тёмная полоса 12 px давала ложных героев (35 на 108 положений) и в main. Трава карты
    под раскладкой выбора в игре однотонна, но с перепадом 1.1–2, — поэтому порог перепада такой низкий.
    Ради скорости смотрим чётные строки, края отрезка уточняем по соседним нечётным."""
    def solid(i, y):
        stats = row(i, y)
        return stats[2] if stats is not None and stats[0] >= SOLID_FLAT and stats[1] < SOLID_EDGE else None

    runs = []
    for i, box in enumerate(boxes):
        found = []
        if box is not None:
            first = box[1] - SOLID_REACH
            even = {y: solid(i, y) for y in range(first + (first & 1), box[3] + SOLID_REACH, 2)}
            inside = sum(1 for y, colour in even.items() if colour is not None and box[1] <= y < box[3])
            if 2 * inside <= SOLID_EMPTY * (box[3] - box[1]):
                y = first + (first & 1)
                while y < box[3] + SOLID_REACH:
                    colour = even.get(y)
                    if colour is None:
                        y += 2
                        continue
                    top = bottom = y
                    while even.get(bottom + 2) == colour:
                        bottom += 2
                    top -= solid(i, top - 1) == colour
                    bottom += solid(i, bottom + 1) == colour
                    if bottom + 1 - top >= SOLID_MIN_ROWS and top < box[3] and bottom >= box[1]:
                        found.append((top, bottom + 1, colour))
                    y = bottom + 2 - (bottom & 1)
        runs.append(found)
    out = {}
    for i, found in enumerate(runs):
        for top, bottom, colour in found:
            for j in (i - 1, i + 1):
                if 0 <= j < len(runs) and any(c == colour and min(bottom, b) - max(top, t) >= SOLID_MIN_ROWS
                                              for t, b, c in runs[j]):
                    out.setdefault(i, []).append((top - 1, bottom + 1))
                    break
    return out


def _text_band(strip, boxes, stats):
    """Плашка оверлея с текстом поверх слотов: {номер слота: (верх, низ)} — закрытые строки полосы, низ не входит.
    Плашка — прямоугольник: строки с текстом на одной высоте минимум в двух слотах (внутри — в большинстве слотов) или
    много строк текста в одном слоте. Ради скорости текст ищется по чётным строкам, а края плашки уточняются
    построчно. Половины строк отдельно не проверяем: на настоящих чистых полосах 07–09.12 половины портретов давали
    до 8 «строк текста» и ложные плашки."""
    def is_text(i, y):
        row = stats(i, y)
        return row is not None and row[0] >= BAND_FLAT and row[1] >= BAND_EDGE

    def is_smooth(i, y):
        row = stats(i, y)
        return row is not None and row[0] >= BAND_PAD_FLAT

    text = [set() if box is None else {y for y in range(box[1] + (box[1] & 1), box[3], 2) if is_text(i, y)}
            for i, box in enumerate(boxes)]
    has = [i for i, rows in enumerate(text) if 2 * len(rows) >= BAND_MIN_ROWS]
    # Плашка — один кусок: соседние слоты с текстом (между ними не больше одного слота без текста). Берём кусок, где
    # больше всего строк с текстом, — случайная строка в далёком портрете не растягивает плашку на всю полосу.
    groups = []
    for i in has:
        if groups and i - groups[-1][-1] <= 2:
            groups[-1].append(i)
        else:
            groups.append([i])
    has = max(groups, key=lambda group: sum(len(text[i]) for i in group)) if groups else []
    if len(has) == 1 and len(text[has[0]]) >= BAND_SINGLE_ROWS:
        core = sorted(text[has[0]])  # счётчик над одним портретом: у настоящих портретов таких строк 0–1
    elif len(has) >= 2:
        counts = Counter(y for i in has for y in text[i])
        core = sorted(y for y, n in counts.items() if n >= 2)
    else:
        return {}
    if 2 * len(core) < BAND_MIN_ROWS:
        return {}
    top, bottom = core[0], core[-1]
    span = [i for i in range(has[0], has[-1] + 1) if boxes[i] is not None]
    touched = [i for i in span if any(top <= y <= bottom for y in text[i])]
    if 3 * len(touched) < 2 * len(span):
        return {}

    def edge(y):
        flags = [is_text(i, y) for i in span if stats(i, y) is not None]
        smooth = [is_smooth(i, y) for i in span if stats(i, y) is not None]
        return bool(flags) and (sum(flags) >= min(2, len(span)) or 2 * sum(smooth) > len(smooth))

    while edge(top - 1):
        top -= 1
    while edge(bottom + 1):
        bottom += 1
    # Край плашки посреди соседнего слота: текст лишь в части слота, а без маски такой слот на синтетике читался
    # чужим героем (Crystal Maiden -> Queen of Pain). Смотрим четверть соседа со стороны плашки.
    for i, facing_left in ((span[0] - 1, False), (span[-1] + 1, True)):
        box = boxes[i] if 0 <= i < len(boxes) else None
        if box is None:
            continue
        quarter = max(2, (box[2] - box[0]) // 4)
        x0, x1 = (box[0], box[0] + quarter) if facing_left else (box[2] - quarter, box[2])
        rows = range(max(top, box[1]), min(bottom + 1, box[3]))
        hits = 0
        for y in rows:
            flat, edge_value, _colour = _row_stats(strip, y, x0, x1)
            hits += flat >= BAND_FLAT and edge_value >= BAND_EDGE
        if rows and hits >= max(BAND_MIN_ROWS, len(rows) / 3):
            span.append(i)
    return {i: (top - 1, bottom + 2) for i in span}  # строка запаса сверху и снизу: края букв и сглаживание


def _visible_cells(y0, y1, band=(), hidden=()):
    """Видимые клетки образца 20×11 слота со строками полосы y0..y1: клетку закрывает любая задевшая её строка
    плашки (разбиение то же, что в resize_rgb) и мигающие клетки hidden."""
    visible = [True] * CELLS
    height = y1 - y0
    for top, bottom in band or ():
        for oy in range(SAMPLE_H):
            a = oy * height // SAMPLE_H
            b = min(height, max(a + 1, (oy + 1) * height // SAMPLE_H))
            if y0 + a < bottom and y0 + b > top:
                visible[oy * SAMPLE_W:(oy + 1) * SAMPLE_W] = [False] * SAMPLE_W
    for cell in hidden:
        visible[cell] = False
    return visible


def _cell_lumas(rgb):
    return [0.299 * rgb[i] + 0.587 * rgb[i + 1] + 0.114 * rgb[i + 2] for i in range(0, len(rgb), 3)]


def _ref_parts(key, features):
    """По клеткам эталона: яркость, её квадрат, сумма трёх каналов признаков и сумма их квадратов — один раз на
    эталон. Суммы по видимым клеткам потом — одно скалярное произведение с маской 0/1 длиной 220, без списков."""
    held = _LUMAS.get(key)
    if held is None or held[0] is not features:
        lumas = _cell_lumas(features)
        sums = [features[i] + features[i + 1] + features[i + 2] for i in range(0, len(features), 3)]
        squares = [features[i] ** 2 + features[i + 1] ** 2 + features[i + 2] ** 2 for i in range(0, len(features), 3)]
        held = (features, lumas, [v * v for v in lumas], sums, squares, sum(squares))
        _LUMAS[key] = held
    return held[1:]


def _masked_references(visible, references, cache=None):
    """Эталоны, заново нормированные по видимым клеткам: [(герой, признаки, средняя, 1/разброс, константа, сумма
    квадратов всех признаков)]. Подготовка маски — четыре суммы длиной 220 на эталон (~1,5 мс на все эталоны). Кэш на
    кадр: у соседних слотов под одной плашкой маска одна."""
    token = (tuple(visible), id(references))
    if cache is not None and token in cache:
        return cache[token]
    n = sum(visible)
    k = 3 * n
    out = []
    for key, features in references.items():
        lumas, lumas2, sums, squares, total = _ref_parts(key, features)
        mean = sum(compress(lumas, visible)) / n
        var = sum(compress(lumas2, visible)) / n - mean * mean
        if var <= 1e-9:
            continue
        out.append((key, features, mean, 1 / math.sqrt(var),
                    (sum(compress(squares, visible)) - 2 * mean * sum(compress(sums, visible)) + k * mean * mean) / var,
                    total))
    if cache is not None:
        cache[token] = out
    return out


def _best_partial(needle, visible, references, exclude=(), cache=None):
    """Лучший герой по видимым клеткам: эталон заново нормируется по тем же клеткам, что и портрет (иначе тёмная
    плашка сдвигает среднюю яркость). needle — признаки портрета по всем 660 каналам, у закрытых клеток 0, поэтому
    скалярное произведение с полными признаками эталона берёт только видимое. Расстояние приведено к полному образцу (× все клетки / видимые), чтобы его можно было сравнивать с обычными
    порогами. Сумма квадратов разности раскрыта через суммы и скалярное произведение — на эталон одно произведение.
    Исключённые (exclude) лучшим не становятся, но в отрыве участвуют: если исключённый ближе всех или почти так же
    близок, отрыв мал и слот остаётся пустым — сужение снимает сомнение, но не выдаёт нового героя (рецензия 09.12)."""
    scale = CELLS / sum(visible)
    sn, sn2 = sum(needle), _sumprod(needle, needle)
    best = rival = math.inf
    best_key = None
    for key, features, mean, inv, const, total in _masked_references(visible, references, cache):
        # скалярное произведение через math.dist (вдвое быстрее sumprod): |n−f|² = |n|² + |f|² − 2·n·f
        dot = (sn2 + total - math.dist(needle, features) ** 2) / 2
        distance = scale * (sn2 - 2 * (dot - mean * sn) * inv + const)
        if key not in exclude and distance < best:
            best, rival, best_key = distance, min(rival, best), key
        else:
            rival = min(rival, distance)
    if best_key is None:
        return None, math.inf, 0.0
    return best_key, best, rival - best


def _judge_partial(small, visible, references, exclude, cache=None):
    """Вердикт по незакрытой части слота: (вердикт, герой, расстояние, отрыв, контраст)."""
    share = sum(visible) / CELLS
    if share < MIN_VISIBLE:
        return "covered", None, None, None, None
    lumas = list(compress(_cell_lumas(small.rgb), visible))
    mean = sum(lumas) / len(lumas)
    deviation = math.sqrt(sum((v - mean) ** 2 for v in lumas) / len(lumas))
    if mean < EMPTY_BRIGHTNESS or deviation < EMPTY_DEVIATION:
        return "empty", None, None, None, deviation
    needle = [(c - mean) / deviation if visible[i // 3] else 0.0 for i, c in enumerate(small.rgb)]
    key, distance, margin = _best_partial(needle, visible, references, exclude, cache)
    if deviation < LOW_CONTRAST_DEVIATION and (
            distance > LOW_CONTRAST_DISTANCE or not LOW_CONTRAST_MARGIN <= margin < math.inf):
        verdict = "dark"
    elif key is None or distance > PARTIAL_DISTANCE:
        verdict = "far"
    elif margin < PARTIAL_MARGIN / share:
        verdict = "close"
    elif key not in _nearest(_signature_small(small)[1], references, 2):
        # По всему слоту (с оверлеем) этот герой не среди двух ближайших — значит, совпала только видимая часть
        # чего-то другого: раскладка игры над экраном выбора дала «Gyrocopter» 764/364 (рецензия 09.12, мигание).
        # Под настоящей плашкой RTSS 09.12 все пять верных героев были первыми и по всему слоту.
        verdict = "unlike"
    else:
        verdict = "ok"
    return verdict, key, distance, margin, deviation


def _nearest(needle, references, count):
    """count ближайших героев по полным признакам."""
    return {key for _distance, key in sorted((math.dist(needle, target), key) for key, target in references.items())
            [:count]}


def _excluded(hints, side, pos):
    """Кого не предлагать слоту при частичном сравнении: героев, подтверждённых в других слотах, и своего героя из
    GSI — для слотов чужой команды. Обычное (полное) сравнение не сужаем: обмен героями должен читаться как раньше."""
    if not hints:
        return frozenset()
    out = {key for team, slots in (hints.get("confirmed") or {}).items() for p, key in slots.items()
           if (team, p) != (side, pos)}
    team, hero = hints.get("own") or (None, None)
    if hero and team in ("radiant", "dire") and side != team:
        out.add(hero)
    return out


def _flicker_cells(memory, index):
    held = (memory or {}).get(index)
    return [cell for cell, hits in enumerate(held["hits"]) if hits >= FLICKER_HITS] if held else []


def _remember(memory, index, key, small):
    """Клетки, где яркость меняется от кадра к кадру при том же герое в слоте (цифры FPS, температуры), копятся
    за драфт и потом закрываются, как плашка."""
    if memory is None:
        return
    lumas = _cell_lumas(small.rgb)
    held = memory.get(index)
    if held is not None and held["key"] == key:
        changed = [cell for cell, (a, b) in enumerate(zip(held["lumas"], lumas)) if abs(a - b) > FLICKER_DELTA]
        if 0 < len(changed) <= FLICKER_SHARE * CELLS:
            for cell in changed:
                held["hits"][cell] += 1
        held["lumas"] = lumas
    else:
        # В слоте другой портрет (выбрали героя, сменился лучший кандидат) — мигания прежнего не переносим: иначе
        # анимация выбора в начале драфта закрыла бы клетки и для героя, выбранного позже (рецензия 09.12).
        memory[index] = {"key": key, "lumas": lumas, "hits": [0] * CELLS}


def _scan(strip, references, layout, sides=("radiant", "dire"), with_slots=False, rows=None, hints=None, memory=None,
          bands=None, cache=None):
    """rows — список для журнала: по строке на слот [сторона, слот, вердикт, лучший герой, расстояние, отрыв, контраст]
    и доля видимого, если слот частично закрыт оверлеем. memory — копилка мигающих клеток раскладки за драфт."""
    prepared = _prepare(references)
    band = overlay_band(strip, layout)
    if bands is not None and band:
        bands.append(next(iter(band.values()))[0])
    # Своя маска у слота — подготовка эталонов заново (~1,5 мс). Если разных масок мигания в раскладке больше
    # MAX_MASKS, мигающие клетки объединяются по сторонам (две маски): предел времени на кадр в худшем случае.
    # Лишние закрытые клетки делают чтение только строже, не ложнее.
    flicker = {index: _flicker_cells(memory, index) for index in range(len(layout))}
    if len({tuple(cells) for cells in flicker.values() if cells}) > MAX_MASKS:
        half = len(layout) // 2
        unions = [sorted({cell for i, cells in flicker.items() if (i < half) == left for cell in cells})
                  for left in (True, False)]
        flicker = {i: unions[0 if i < half else 1] if cells else cells for i, cells in flicker.items()}
    picks = {"radiant": [], "dire": []}
    masked = {"radiant": {}, "dire": {}}
    count, total = 0, 0.0
    for index, slot in enumerate(layout):
        side = "radiant" if index < 5 else "dire"
        if side not in sides:
            continue
        box = _box(strip, slot)
        if box is None:
            if rows is not None:
                rows.append([side, index % 5, "out", None, None, None, None])
            continue
        candidate = crop(strip, slot)
        small = resize_rgb(candidate)
        hidden = flicker[index]
        visible = _visible_cells(box[1], box[3], band.get(index), hidden) if index in band or hidden else None
        share = None
        if visible is not None and not all(visible):
            share = sum(visible) / CELLS
            verdict, key, distance, margin, deviation = _judge_partial(small, visible, prepared,
                                                                       _excluded(hints, side, index % 5), cache)
            if verdict != "empty":
                masked[side][index % 5] = round(share, 2)
        else:
            deviation, needle = _signature(candidate, small)
            key = distance = margin = None
            if deviation < EMPTY_DEVIATION:
                verdict = "empty"
            else:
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
        _remember(memory, index, key, small)
        if verdict == "ok":
            picks[side].append((index % 5, key, distance))
        if rows is not None:
            row = [side, index % 5, verdict, key, _round(distance), _round(margin), _round(deviation)]
            rows.append(row + [round(share, 2)] if share is not None else row)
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
        result["masked"] = masked  # непустой слот → доля видимого, если его частично закрывает оверлей
    return result, count, total


def recognize(strip, references, sides=("radiant", "dire"), with_slots=False, report=None, hints=None, state=None):
    """Пробует обе раскладки (экран выбора и игра); побеждает больше уверенных слотов.
    report — список для журнала: в него попадает разбор каждого слота обеих раскладок.
    hints — {"confirmed": {сторона: {слот: герой}}, "own": (своя сторона, свой герой)} для частично закрытых слотов;
    state — словарь, живущий весь драфт (мигающие клетки по раскладкам)."""
    prepared = _prepare(references)
    best = None
    cache = {}
    for name, layout in LAYOUTS.items():
        rows = None if report is None else []
        bands = []
        memory = None if state is None else state.setdefault(name, {})
        result, count, total = _scan(strip, prepared, layout, sides, with_slots, rows, hints, memory, bands, cache)
        if report is not None:
            entry = {"name": name, "slots": rows}
            if bands:
                entry["band"] = list(bands[0])
            report.append(entry)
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


BLANK_PROBE = 61  # шаг выборки пикселей для быстрого отказа в _blank


def _blank(bgra):
    """Одноцветный кадр: PrintWindow не достал картинку игры (так бывает в исключительном полноэкранном режиме).
    Сначала выборка каждого BLANK_PROBE-го пикселя по всему кадру: разброс выборки не больше разброса кадра, поэтому
    если уже она пестрее BLANK_SPREAD — кадр не пустой (настоящая полоса: ~0,1 мс вместо ~6). Иначе — полная проверка,
    ответ тот же."""
    for channel in range(3):
        values = bgra[channel::4 * BLANK_PROBE]
        if values and max(values) - min(values) > BLANK_SPREAD:
            return False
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
        self.overlay_seen = False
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
        self.occlusion = {}  # мигающие клетки по раскладкам за драфт (recognize, state)
        self.masked = {"radiant": {}, "dire": {}}  # слоты последнего снимка, частично закрытые оверлеем в кадре
        self.masked_streak = 0
        self.own = (None, None)  # (своя сторона, свой герой) из GSI — сужают кандидатов закрытых слотов
        self.done = self.closed = False

    def reset(self, match_id=None):
        with self.lock:
            self._new_match(match_id)

    def start(self, match_id=None, own_team=None, *, pregame=False, deadline=None, own_hero=None):
        """Обновить разрешение на захват, фазу и лимит до запуска потока."""
        match_id = str(match_id or "")
        with self.lock:
            if self.match_id != match_id:
                if self.match_id in ("", "0") and not self.closed:
                    self.match_id = match_id
                else:
                    self._new_match(match_id)
            team = str(own_team or "").casefold()
            self.own = (team if team in ("radiant", "dire") else None, own_hero or None)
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
        """occluded — слоты без героя, закрытые оверлеем внутри кадра (счётчик FPS и т. п.) на последнем снимке;
        overlay — оверлей поверх полосы героев замечен хоть раз за этот запуск (для совета в окне клиента)."""
        with self.lock:
            occluded = {side: sorted(pos for pos in self.masked[side] if pos not in self.memory[side])
                        for side in ("radiant", "dire")}
            return {"radiant": list(self.result["radiant"]), "dire": list(self.result["dire"]),
                    "confident": self.result["confident"], "trouble": self.trouble, "occluded": occluded,
                    "overlay": self.overlay_seen,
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

    def _process(self, image, report=None, hints=None):
        references = self._references()
        if report is not None:
            report.append(len(references))
        if not references:
            return _empty()
        return recognize(image, references, with_slots=True, report=report, hints=hints, state=self.occlusion)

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
            hints = {"confirmed": {side: dict(slots) for side, slots in self.result["confirmed_slots"].items()},
                     "own": self.own}
        image, result = None, _empty()
        report = [] if overlay_trace.enabled() else None
        masked = {}
        try:
            _tls.info = None
            image = self.capture(region=self.region)
            info = last_capture_info()
            if image is not None:
                result = self._process(image, report, hints)
                masked = result.get("masked") or {}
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
                                   picks={side: result[side] for side in ("radiant", "dire")},
                                   **({"masked": masked} if any(masked.values()) else {}))
        with self.lock:
            if generation != self.generation or not self._allowed():
                return self._allowed()
            trouble = info.get("hint") if image is None else None
            if trouble != self.trouble:
                self.trouble = trouble
                self.version += 1
            masked = {side: dict(masked.get(side) or {}) for side in ("radiant", "dire")}
            if masked != self.masked:
                self.masked = masked
                self.version += 1
            # Совет в окне клиента — после двух снимков подряд с оверлеем (один кадр мог ошибиться) и на весь запуск.
            self.masked_streak = self.masked_streak + 1 if any(masked.values()) else 0
            if self.masked_streak >= CONFIRM:
                self.overlay_seen = True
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
