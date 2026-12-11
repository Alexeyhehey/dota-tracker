"""Главная гостя: «/» (язык — аккаунт, cookie lang, Accept-Language) и «/en» (всегда английская).

Главная показывает, а не рассказывает (решение владельца 09.12.2026): кадр игры с оверлеем, настоящие панели оверлея
и настоящие страницы сайта — снимки в docs/shots/*.webp (RU и EN, 2x от показа), их делает tools/landing_shots.py.
Размеры картинок читаются из заголовка WebP при отдаче, адрес несёт метку содержимого (?v=) — снимок можно
заменить файлом без правки кода. Нет файла — нет и блока: так живёт кадр игры game-<lang>.webp, который кладут руками.

Ссылка «Посмотреть пример разбора» ведёт на настоящий матч из открытого профиля разработчика — только если профиль
открыт гостю и матч есть в его файле на сервере (иначе ссылка вела бы в пустоту или в закрытое)."""
import hashlib
import html
import json
import os
import re
import struct
import urllib.parse

from . import accounts, beta, pipeline, texts

REPO = "https://github.com/Alexeyhehey/dota-tracker"
SETUP_URL = REPO + "/releases/download/stable/DotaImprove-Setup.exe"
CSP = ("default-src 'self'; img-src 'self' https://cdn.cloudflare.steamstatic.com; script-src 'none'; "
       "style-src 'self'; base-uri 'none'; form-action 'self'")


def _style_href():
    """Ссылка на style.css с тем же ?v=, что в docs/index.html: стили отдаются immutable на год, номер — один на сайт."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "index.html")
    with open(path, encoding="utf-8") as f:
        return "/" + re.search(r'href="(style\.css\?v=\d+)"', f.read()).group(1)


def _site_text(key):
    """Строка из словарей docs/app.js — {"ru": …, "en": …} (словарь ru в файле первый, en — второй). Подсказка об
    установщике одна на кабинет и главную: правят её в app.js, главная подхватывает при запуске сервера."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "app.js")
    with open(path, encoding="utf-8") as f:
        found = re.findall(r'^  "%s": ("(?:[^"\\]|\\.)*"),$' % re.escape(key), f.read(), re.M)
    if len(found) != 2:
        raise ValueError("app.js: %s найдено %d раз, ждём 2 (ru и en)" % (key, len(found)))
    return dict(zip(texts.LANGS, (json.loads(s) for s in found)))


STYLE = _style_href()
CSS = STYLE, "/landing.css?v=9"
SMART = _site_text("start.smart")  # браузер и SmartScreen ругаются на установщик без подписи — что нажать
OG_LOCALE = {"ru": "ru_RU", "en": "en_US"}

# Матч владельца 149662075 на снимках главной: Spectre, поражение 04.12 5/8/22 — тренер нашёл ошибки (8 смертей, у врага
# 3 героя с контролем, а BKB не было; крипы ниже медианы профи; Radiance на 23-й), цель «не больше 4 смертей».
# Пример должен показывать находку тренера, а не чистую победу (решение владельца 10.12).
EXAMPLE = {"account_id": 149662075, "match_id": 9117724250}
_cache = {}  # путь → (mtime, размер, данные): файл игрока 230 КБ и снимки не перечитывать на каждый заход


def webp_size(data):
    """Ширина и высота картинки WebP по заголовку (VP8X, VP8, VP8L); None — не WebP."""
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    kind = data[12:16]
    if kind == b"VP8X":
        return (int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1)
    if kind == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if kind == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def _cached(path, parse):
    try:
        st = os.stat(path)
    except OSError:
        return None
    hit = _cache.get(path)
    if hit and hit[:2] == (st.st_mtime, st.st_size):
        return hit[2]
    try:
        found = parse(path)
    except Exception:  # битый файл не должен ронять главную
        found = None
    _cache[path] = (st.st_mtime, st.st_size, found)
    return found


def _shot_file(path):
    with open(path, "rb") as f:
        data = f.read()
    size = webp_size(data)
    return size and {"w": size[0], "h": size[1], "v": hashlib.sha256(data).hexdigest()[:10]}


def shot(site, name):
    """Снимок docs/shots/<name>.webp: адрес с меткой содержимого и размер показа (файл — 2x). None — файла нет."""
    info = _cached(os.path.join(str(site), "shots", name + ".webp"), _shot_file)
    if not info:
        return None
    return {"src": "/shots/%s.webp?v=%s" % (name, info["v"]), "w": round(info["w"] / 2), "h": round(info["h"] / 2)}


def _has_match(path, match_id):
    with open(path, encoding="utf-8") as f:
        matches = json.load(f).get("matches")
    return any(isinstance(m, dict) and m.get("id") == match_id for m in matches)


def example_url(cfg, db):
    """Адрес настоящего разбора с главной — только открытый профиль, в файле которого есть этот матч."""
    aid = EXAMPLE["account_id"]
    owner = db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()
    if not accounts.can_read(owner):
        return None
    if not _cached(os.path.join(pipeline.player_dir(cfg, aid), "p%d.json" % aid),
                   lambda p: _has_match(p, EXAMPLE["match_id"])):
        return None
    return "/u/%d/#/match/%d" % (aid, EXAMPLE["match_id"])


def figure(site, lang, name, cls, lazy=True, mobile=False):
    """Снимок в <figure> с подписью; mobile — отдельный кадр для телефона (<name>-<lang>-m.webp). Нет файла — пусто."""
    def t(key):
        return texts.tr(lang, key)
    big = shot(site, "%s-%s" % (name, lang))
    if not big:
        return ""
    load = ' loading="lazy" decoding="async"' if lazy else ' fetchpriority="high"'
    img = '<img src="%s" width="%d" height="%d" alt="%s"%s>' % (big["src"], big["w"], big["h"],
                                                              html.escape(t("landing.alt." + name)), load)
    small = shot(site, "%s-%s-m" % (name, lang)) if mobile else None
    if small:
        img = ('<picture><source media="(max-width: 600px)" srcset="%s" width="%d" height="%d">%s</picture>'
               % (small["src"], small["w"], small["h"], img))
    cap = texts.STRINGS[lang].get("landing.cap." + name)
    caption = "<figcaption>%s</figcaption>" % cap if cap else ""
    return '<figure class="%s">%s%s</figure>' % (cls, img, caption)


def head(lang, base):
    def t(key):
        return texts.tr(lang, key)
    here = base + ("/en" if lang == "en" else "/")
    other = "en" if lang == "ru" else "ru"
    return f"""<meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{CSP}">
  <meta name="color-scheme" content="dark">
  <meta name="theme-color" content="#0c0f13">
  <title>{t("landing.title")}</title>
  <meta name="description" content="{t("landing.desc")}">
  <link rel="canonical" href="{here}">
  <link rel="alternate" hreflang="ru" href="{base}/">
  <link rel="alternate" hreflang="en" href="{base}/en">
  <link rel="alternate" hreflang="x-default" href="{base}/en">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="DotaImprove">
  <meta property="og:url" content="{here}">
  <meta property="og:title" content="{t("landing.title")}">
  <meta property="og:description" content="{t("landing.desc")}">
  <meta property="og:locale" content="{OG_LOCALE[lang]}">
  <meta property="og:locale:alternate" content="{OG_LOCALE[other]}">
  <meta property="og:image" content="{base}/og-{lang}.png">
  <meta property="og:image:width" content="1200">
  <meta property="og:image:height" content="630">
  <meta property="og:image:alt" content="{t("landing.og.alt")}">
  <meta name="twitter:card" content="summary_large_image">
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="{CSS[0]}">
  <link rel="stylesheet" href="{CSS[1]}">"""


def install(lang):
    """«Как установить» у кнопки скачивания: раскрывается без скрипта (<details>, на главной script-src 'none').
    Третий шаг — та же подсказка о предупреждениях браузера и Windows, что в кабинете (start.smart из app.js)."""
    def t(key):
        return texts.tr(lang, key)
    steps = (t("landing.install.1"), t("landing.install.2"), html.escape(SMART[lang]), t("landing.install.4"))
    items = "".join("<li>%s</li>" % s for s in steps)
    return f'<details class="install"><summary>{t("landing.install")}</summary><ol>{items}</ol></details>'


def page(lang, base, url, site, src="", beta_open=None):
    """Главная на языке lang; url — адрес настоящего разбора (или None), site — папка docs/ со снимками;
    src — источник захода (crm.source_of: utm:… / ref:…): едет в ссылке входа, чтобы записать источник
    регистрации без cookie. beta_open — набор в бету открыт (beta.json "open"; None — прочитать файл): строка у
    входа честно говорит, что без места игрок попадёт в лист ожидания."""
    def t(key):
        return texts.tr(lang, key)
    if beta_open is None:
        beta_open = beta.settings()["open"]
    seats = '<p class="landing-need">%s</p>' % t("landing.beta.open" if beta_open else "landing.beta.closed")
    auth = "/auth/steam?lang=%s" % lang + ("&amp;src=" + html.escape(urllib.parse.quote(src, safe=":")) if src else "")
    current = ' aria-current="page"'
    switch = "".join('<a href="%s" hreflang="%s" lang="%s"%s>%s</a>' % (
        href, code, code, current if code == lang else "", code.upper()) for code, href in (("ru", "/?lang=ru"),
                                                                                         ("en", "/en?lang=en")))
    login = f'<a class="btn" href="{auth}">{t("landing.login")}</a>'
    look = f'<a class="btn-quiet" href="{html.escape(url)}">{t("landing.look")}</a>' if url else ""
    game = figure(site, lang, "game", "shot-game", lazy=False, mobile=True)
    panels = "".join(figure(site, lang, name, "shot-panel") for name in ("draft", "strategy", "midgame"))
    match = figure(site, lang, "match", "shot-page", mobile=True)
    pair = "".join(figure(site, lang, name, "shot-card", mobile=True) for name in ("chart", "goals"))
    steps = "".join(f'<li>{t("landing.step%d" % i)}</li>' for i in (1, 2, 3))
    return f"""<!doctype html>
<html lang="{lang}">
<head>
  {head(lang, base)}
</head>
<body class="landing-page">
<header class="top">
  <a class="brand" href="{"/en" if lang == "en" else "/"}">DotaImprove</a>
  <nav class="landing-nav" aria-label="{t("landing.nav")}">
    <span class="lang-switch">{switch}</span>
    <a href="{auth}">{t("landing.signin")}</a>
  </nav>
</header>
<main class="landing">
  <section class="landing-hero" aria-labelledby="landing-title">
    <h1 id="landing-title">{t("landing.h1")}</h1>
    <div class="hero-side">
      <p class="landing-lead">{t("landing.lead")}</p>
      <div class="landing-actions">
        {login}
        {look}
      </div>
      <p class="landing-need">{t("landing.need")}</p>
      {seats}
    </div>
    {game}
  </section>
  <section class="landing-show" aria-labelledby="ingame-title">
    <div class="show-head">
      <h2 id="ingame-title">{t("landing.ingame")}</h2>
      <p>{t("landing.ingame.note")}</p>
    </div>
    <div class="shots-panels">{panels}</div>
    <div class="overlay-actions">
      <a class="btn-quiet" href="{SETUP_URL}">{t("landing.download")}</a>
      <span class="muted">{t("landing.borderless")}</span>
      <a href="{REPO}">{t("landing.code")}</a>
    </div>
    {install(lang)}
  </section>
  <section class="landing-show" aria-labelledby="after-title">
    <div class="show-head">
      <h2 id="after-title">{t("landing.after")}</h2>
      <p>{t("landing.after.note")}</p>
    </div>
    {match}
    <div class="shots-pair">{pair}</div>
  </section>
  <section class="landing-start" aria-labelledby="steps-title">
    <h2 id="steps-title">{t("landing.steps")}</h2>
    <ol>{steps}</ol>
    <div class="landing-actions">{login}</div>
    {seats}
    <p class="landing-need">{t("landing.public")}</p>
  </section>
</main>
<footer class="landing-foot">
  <p>{t("landing.foot")}</p>
  <p><a href="{REPO}">GitHub</a> <span aria-hidden="true">·</span> <a href="/terms">{t("landing.terms")}</a>
  <span aria-hidden="true">·</span> <a href="/privacy">{t("landing.privacy")}</a>
  <span aria-hidden="true">·</span> {t("landing.valve")}</p>
</footer>
</body>
</html>"""
