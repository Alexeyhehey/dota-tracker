"""Главная гостя: «/» (язык — аккаунт, cookie lang, Accept-Language) и «/en» (всегда английская).

Пример на главной — настоящий матч из открытого профиля разработчика (решение владельца 09.12.2026). Числа цели
читаются при отдаче из снимка игрока на сервере — тем же правилом, что у карточки цели в docs/app.js
(nextMatchGoal, ветка R-CS10..30): сейчас = lh5 на этой минуте, цель = ceil(ev.pro_p50). Так главная не расходится
со страницей разбора, на которую ссылается, даже когда пересчитаны ориентиры профи. Нет файла или матча (локальный
запуск, тесты) — снимок SNAPSHOT, снятый с живого сайта 09.12.2026 (правила r6). Ссылки на разбор — только пока
профиль открыт гостю: иначе карточка без ссылок, ведь чужой закрытый профиль отдаёт 404."""
import html
import json
import math
import os
import re

from . import accounts, pipeline, texts

REPO = "https://github.com/Alexeyhehey/dota-tracker"
SETUP_URL = REPO + "/releases/download/stable/DotaImprove-Setup.cmd"
HERO_IMG = "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/%s.png"
CSP = ("default-src 'self'; img-src 'self' https://cdn.cloudflare.steamstatic.com; script-src 'none'; "
       "style-src 'self'; base-uri 'none'; form-action 'self'")
CSS = "/style.css?v=19", "/landing.css?v=4"
OG_LOCALE = {"ru": "ru_RU", "en": "en_US"}

# Матч владельца 149662075: Spectre, победа 10/4/24 за 51:21, к 10-й минуте 39 крипов при медиане профи 50.
EXAMPLE = {"account_id": 149662075, "match_id": 9040829911, "rule": "R-CS10", "hero": "Spectre", "slug": "spectre"}
SNAPSHOT = {"win": True, "k": 10, "d": 4, "a": 24, "dur": 3081, "minute": 10, "now": 39, "target": 50}
FARM = re.compile(r"^R-CS(10|20|30)$")
_cache = {}  # путь → (mtime, разобранный пример): файл игрока 230 КБ, не разбирать его на каждый заход


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def from_match(m, rule):
    """Пример из записи матча; None — если у матча нет нужных чисел (тогда остаётся снимок)."""
    minute = FARM.match(rule)
    flag = next((f for f in m.get("flags") or [] if f.get("id") == rule), None)
    if not minute or not flag or m.get("parsed") is not True:
        return None
    minute = int(minute.group(1))
    lh5, ev = m.get("lh5") or [], flag.get("ev") or {}
    now = lh5[minute // 5 - 1] if len(lh5) >= minute // 5 else None
    if not _number(now) or not _number(ev.get("pro_p50")) or not all(_number(m.get(k)) for k in "kda"):
        return None
    return {"win": m.get("win"), "k": m["k"], "d": m["d"], "a": m["a"], "dur": m.get("dur"),
            "minute": minute, "now": now, "target": math.ceil(ev["pro_p50"])}


def read(path, match_id, rule):
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            matches = json.load(f).get("matches") or []
        found = next((from_match(m, rule) for m in matches if m.get("id") == match_id), None)
    except (OSError, ValueError, AttributeError, TypeError):
        found = None
    _cache[path] = (mtime, found)
    return found


def example(cfg, db):
    """Числа примера и адрес его разбора (None, если профиль гостю не открыт)."""
    aid = EXAMPLE["account_id"]
    owner = db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()
    live = read(os.path.join(pipeline.player_dir(cfg, aid), "p%d.json" % aid), EXAMPLE["match_id"], EXAMPLE["rule"])
    ex = dict(SNAPSHOT, **(live or {}))
    ex["url"] = "/u/%d/#/match/%d" % (aid, EXAMPLE["match_id"]) if accounts.can_read(owner) else None
    return ex


def closeness(now, target):
    """Доля пути до цели для полоски — как closeness() в docs/app.js."""
    lo, hi = min(now, target), max(now, target)
    return round(max(0, lo) / hi * 100) if hi > 0 else 100


def clock(seconds):
    return "%d:%02d" % divmod(int(seconds), 60) if _number(seconds) else ""


def card(lang, ex):
    """Карточка примера той же разметкой, что goalCard в docs/app.js (.match-next-goal, .goal-pair, .goal-bar)."""
    def t(key, **kw):
        return texts.tr(lang, key).format(**kw)
    result = {True: ("win", t("landing.win")), False: ("loss", t("landing.loss"))}.get(ex["win"])
    meta = ['<span class="%s">%s</span>' % result] if result else []
    meta += ['<span class="num">%d / %d / %d</span>' % (ex["k"], ex["d"], ex["a"])]
    if clock(ex["dur"]):
        meta.append('<span class="num">%s</span>' % clock(ex["dur"]))
    pair = ""
    if ex["now"] != ex["target"]:
        pair = ('<div class="goal-pair num"><span><b>{now}</b><small>{this}</small></span>'
                '<span class="goal-arrow" aria-hidden="true">→</span>'
                '<span class="goal-target"><b>{target}</b><small>{goal}</small></span></div>'
                '<div class="bar goal-bar" aria-hidden="true"><svg width="100%" height="100%" focusable="false">'
                '<rect width="{pct}%" height="100%"/></svg></div>').format(
            now=ex["now"], target=ex["target"], this=t("landing.inthis"), goal=t("landing.goalword"),
            pct=closeness(ex["now"], ex["target"]))
    note = t("landing.example.note")
    if ex["url"]:
        note += ' <a href="%s">%s</a>' % (html.escape(ex["url"]), t("landing.example.open"))
    return f"""<article class="landing-example" aria-labelledby="example-title">
      <div class="example-head">
        <img src="{HERO_IMG % EXAMPLE["slug"]}" width="128" height="72" alt="">
        <div>
          <h2 id="example-title">{EXAMPLE["hero"]}</h2>
          <p class="example-meta">{' <span aria-hidden="true">·</span> '.join(meta)}</p>
        </div>
      </div>
      <div class="match-next-goal">
        <h3>{t("landing.goaltitle")}</h3>
        <p class="goal-say">{t("landing.goaltext", n=ex["target"], m=ex["minute"])}</p>
        {pair}
      </div>
    </article>
    <p class="example-note">{note}</p>"""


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


def page(lang, base, ex):
    def t(key):
        return texts.tr(lang, key)
    current = ' aria-current="page"'
    switch = "".join('<a href="%s" hreflang="%s" lang="%s"%s>%s</a>' % (
        href, code, code, current if code == lang else "", code.upper()) for code, href in (("ru", "/?lang=ru"),
                                                                                         ("en", "/en")))
    look = f'<a class="btn-quiet" href="{html.escape(ex["url"])}">{t("landing.look")}</a>' if ex["url"] else ""
    steps = "".join(f'<li><h3>{t("landing.step%d" % i)}</h3><p>{t("landing.step%d.text" % i)}</p></li>'
                    for i in (1, 2, 3))
    facts = "".join(f'<div><dt>{t("landing.fact%d" % i)}</dt><dd>{t("landing.fact%d.text" % i)}</dd></div>'
                    for i in (1, 2, 3, 4))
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
    <a href="/auth/steam">{t("landing.signin")}</a>
  </nav>
</header>
<main class="landing">
  <section class="landing-hero" aria-labelledby="landing-title">
    <div class="hero-text">
      <h1 id="landing-title">{t("landing.h1")}</h1>
      <p class="landing-lead">{t("landing.lead")}</p>
      <div class="landing-actions">
        <a class="btn" href="/auth/steam">{t("landing.login")}</a>
        {look}
      </div>
      <p class="landing-need">{t("landing.need")}</p>
    </div>
    <div class="hero-example">
    {card(lang, ex)}
    </div>
  </section>
  <section class="landing-steps" aria-labelledby="steps-title">
    <h2 id="steps-title">{t("landing.steps")}</h2>
    <ol>{steps}</ol>
  </section>
  <section class="landing-facts" aria-labelledby="facts-title">
    <h2 id="facts-title">{t("landing.facts")}</h2>
    <dl>{facts}</dl>
  </section>
  <section class="landing-overlay" aria-labelledby="overlay-title">
    <div>
      <h2 id="overlay-title">{t("landing.overlay")}</h2>
      <p>{t("landing.overlay.what")}</p>
      <p>{t("landing.overlay.safe")}</p>
      <p class="muted">{t("landing.overlay.setup")}</p>
    </div>
    <div class="overlay-actions">
      <a class="btn-quiet" href="{SETUP_URL}">{t("landing.download")}</a>
      <a href="{REPO}">{t("landing.code")}</a>
    </div>
  </section>
</main>
<footer class="landing-foot">
  <p>{t("landing.foot")}</p>
  <p><a href="{REPO}">GitHub</a> <span aria-hidden="true">·</span> {t("landing.valve")}</p>
</footer>
</body>
</html>"""
