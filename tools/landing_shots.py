"""Снимки для главной гостя (docs/shots/*.webp): настоящие панели оверлея и настоящие страницы сайта, RU и EN.

    python tools/landing_shots.py --overlay <папка PNG от tools/overlay_shot.py> [--site http://127.0.0.1:8095]
                                  [--frame кадр-игры.png|jpg --frame-lang ru,en --crop x,y,w,h --crop-m x,y,w,h
                                   --blur x,y,w,h ...]

Сайт поднимай статикой из docs/ (`python -m http.server 8095 --bind 127.0.0.1`): данные — локальный docs/data/p149662075.json
(в репозитории его нет: личные данные; собери `python tracker/collect.py`),
матч 9117724250 (Spectre, поражение 5/8/22: цель «не больше 4 смертей»), герой 67
(тот же, что landing.EXAMPLE). Снимки — в 2x от показа на главной (WebP, quality 82): страница матча —
окно 1100 px, график и цели — 640 px (ровно колонка главной), телефон — 390 px. Кадр игры с оверлеем (--frame) —
обрезка до области с оверлеем (--crop; полосу счётчика FPS/RTSS сверху — отрезать), для телефона — отдельная
обрезка по самой панели (--crop-m → game-<lang>-m.webp); ники игроков при нужде размываются (--blur).
Нужны Pillow и Node 22+ (только для разработки)."""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "shots"
MATCH, HERO = 9117724250, 67  # = server/landing.py EXAMPLE
QUALITY = 82
# Панели оверлея: имя на главной → имя файла overlay_shot.py
PANELS = {"draft": "1-выбор-героев", "strategy": "2-стратегия", "midgame": "4-матч-25-минута"}
TITLES = {"ru": {"review": "Разбор матча", "chart": "Крипы по минутам", "goals": "Цели"},
          "en": {"review": "Match review", "chart": "Last hits by minute", "goals": "Goals"}}


def webp(im, name):
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / (name + ".webp")
    im.save(path, "WEBP", quality=QUALITY, method=6)
    print("%-22s %4dx%-4d %4d КБ" % (path.name, im.width, im.height, path.stat().st_size // 1024))


def run(cmd, out):
    cmd = list(cmd)
    cmd[3] = out
    for _ in range(3):  # headless Chrome иногда не успевает открыть порт отладки
        if subprocess.run(cmd).returncode == 0:
            return Image.open(out).convert("RGB")
    raise SystemExit("снимок не получился: " + " ".join(cmd))


def bottom_of(site, lang, w, title):
    """Нижний край раздела с заголовком title (CSS px) — докуда резать страницу матча."""
    probe = ("(()=>{const h=[...document.querySelectorAll('h2')].find(e=>e.textContent.trim()==%r);"
             "return Math.ceil(h.closest('section').getBoundingClientRect().bottom+scrollY)})()" % title)
    cmd = ["node", str(ROOT / "tools" / "cdp_shot.mjs"), site + "/#/match/%d" % MATCH, "-", "--w", str(w),
           "--ls", "dt_lang=" + lang, "--probe", probe]
    return int(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.split()[0])


def site_shots(site, lang, tmp):
    t = TITLES[lang]
    for suffix, w in (("", 1100), ("-m", 390)):
        end = bottom_of(site, lang, w, t["review"]) + 12
        cmd = ["node", str(ROOT / "tools" / "cdp_shot.mjs"), site + "/#/match/%d" % MATCH, "", "--w", str(w),
               "--h", "900", "--ls", "dt_lang=" + lang, "--clip", "0,0,%d,%d" % (w, end)]
        webp(run(cmd, str(tmp / "match.png")), "match-%s%s" % (lang, suffix))
        for name, path, ls in (("chart", "/#/match/%d" % MATCH, ["--ls", "dt_detail=1"]),
                               ("goals", "/#/hero/%d" % HERO, [])):
            cmd = ["node", str(ROOT / "tools" / "cdp_shot.mjs"), site + path, "", "--w", str(640 if suffix == "" else w),
                   "--ls", "dt_lang=" + lang, *ls, "--panel", t[name]]
            webp(run(cmd, str(tmp / (name + ".png"))), "%s-%s%s" % (name, lang, suffix))


def rounded(im, radius):
    """Панель оверлея без фона снимка: обрезать рамку в 1 px и скруглить углы прозрачностью (маска в 4x — ровный край)."""
    im = im.crop((1, 1, im.width - 1, im.height - 1)).convert("RGBA")
    k = 4
    mask = Image.new("L", (im.width * k, im.height * k), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), radius * k, fill=255)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), mask.resize(im.size, Image.LANCZOS)))
    return im


def overlay_shots(folder, lang):
    for name, stem in PANELS.items():
        webp(rounded(Image.open(Path(folder) / ("%s-%s.png" % (stem, lang))), 22), "%s-%s" % (name, lang))


def frame_shot(path, langs, crop, crop_m, blurs):
    im = Image.open(path).convert("RGB")
    for x, y, w, h in blurs:  # ники игроков: размыть до нечитаемого
        box = (x, y, x + w, y + h)
        im.paste(im.crop(box).filter(ImageFilter.GaussianBlur(10)).filter(ImageFilter.GaussianBlur(10)), box)
    for lang in langs:
        for suffix, area in (("", crop), ("-m", crop_m)):
            if area or not suffix:
                x, y, w, h = area or (0, 0, im.width, im.height)
                webp(im.crop((x, y, x + w, y + h)), "game-%s%s" % (lang, suffix))


def box(s):
    return tuple(int(v) for v in s.split(","))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="http://127.0.0.1:8095")
    ap.add_argument("--overlay", help="папка PNG от tools/overlay_shot.py")
    ap.add_argument("--lang", choices=("ru", "en", "both"), default="both")
    ap.add_argument("--no-site", action="store_true", help="не снимать страницы сайта")
    ap.add_argument("--frame", help="кадр игры с оверлеем (PNG)")
    ap.add_argument("--frame-lang", default="ru")
    ap.add_argument("--crop", type=box)
    ap.add_argument("--crop-m", type=box)
    ap.add_argument("--blur", type=box, action="append", default=[])
    a = ap.parse_args()
    langs = ("ru", "en") if a.lang == "both" else (a.lang,)
    with tempfile.TemporaryDirectory() as tmp:
        for lang in langs:
            if a.overlay:
                overlay_shots(a.overlay, lang)
            if not a.no_site:
                site_shots(a.site, lang, Path(tmp))
    if a.frame:
        frame_shot(a.frame, a.frame_lang.split(","), a.crop, a.crop_m, a.blur)
    total = sum(p.stat().st_size for p in OUT.glob("*.webp"))
    print("всего %d КБ в %s" % (total // 1024, os.path.relpath(OUT, ROOT)))


if __name__ == "__main__":
    main()
