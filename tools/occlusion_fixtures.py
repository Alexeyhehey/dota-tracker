"""Ужатые настоящие полосы драфта и образцы портретов для tests/client/test_occlusion.py (только разработка).

Полоса: всё, кроме внутренних частей слотов экрана выбора (LAYOUTS["pick"]), закрашено чёрным; строки хранятся
разностью с предыдущей (как фильтр Up в PNG) и сжаты lzma — распознаванию нужны только эти части. Формат .strip.xz:
ширина и высота (<HH), затем разности RGB построчно. Читает tests/client/test_occlusion.py (load_strip).
Портреты: на героя — длина имени, имя и образец 20×11 RGB той части горизонтального портрета с CDN, что видна
в слоте (как ref_features), сжатые gzip, — чтобы тесты шли без сети и без PNG.

  python tools/occlusion_fixtures.py --strips <папка с topbar_*.bmp> --portraits <кэш portraits>
"""
import argparse
import gzip
import lzma
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tracker"))
import screen_draft as sd  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests", "fixtures", "occlusion")
STRIPS = {"topbar_9129596070_last.bmp": "osd_9129596070.strip.xz",   # монитор Steam поверх пяти портретов Radiant
          "topbar_9129596070.bmp": "osd_empty_9129596070.strip.xz",  # тот же счётчик над пустыми слотами
          "topbar_9129593361_last.bmp": "clean_9129593361.strip.xz",  # без оверлея: основа для синтетики
          "topbar_9129668942_steam-monitor_strategy.bmp": "steam_9129668942.strip.xz"}  # лобби 09.12, монитор Steam


def slots_only(image):
    keep = bytearray(len(image.rgb))
    for slot in sd.LAYOUTS["pick"]:
        x0, y0, x1, y1 = sd._box(image, slot)
        for y in range(y0, y1):
            start, end = (y * image.width + x0) * 3, (y * image.width + x1) * 3
            keep[start:end] = image.rgb[start:end]
    return sd.Image(image.width, image.height, bytes(keep))


def write_strip(source, target):
    image = slots_only(sd.read_bmp(source))
    row = image.width * 3
    rgb = image.rgb
    delta = bytes((rgb[i] - (rgb[i - row] if i >= row else 0)) & 255 for i in range(len(rgb)))
    with open(target, "wb") as fh:
        fh.write(lzma.compress(struct.pack("<HH", image.width, image.height) + delta))


def write_portraits(folder, target):
    parts = []
    for name in sorted(os.listdir(folder)):
        key, ext = os.path.splitext(name)
        if ext != ".png" or not sd.KEY_RE.fullmatch(key):
            continue
        with open(os.path.join(folder, name), "rb") as fh:
            image = sd.decode_png(fh.read())
        sample = sd.resize_rgb(sd.crop(image, sd.REF_CROP)).rgb
        parts.append(struct.pack("B", len(key)) + key.encode() + sample)
    with open(target, "wb") as fh:
        fh.write(gzip.compress(b"".join(parts), 9, mtime=0))
    return len(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strips", required=True)
    parser.add_argument("--portraits", required=True)
    args = parser.parse_args()
    os.makedirs(OUT, exist_ok=True)
    for source, target in STRIPS.items():
        write_strip(os.path.join(args.strips, source), os.path.join(OUT, target))
    count = write_portraits(args.portraits, os.path.join(OUT, "portraits.bin.gz"))
    total = sum(os.path.getsize(os.path.join(OUT, name)) for name in os.listdir(OUT))
    print("портретов %d, всего %.0f КБ" % (count, total / 1024))


if __name__ == "__main__":
    main()
