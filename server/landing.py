"""Главная гостя: «/» (язык — аккаунт, cookie lang, Accept-Language) и «/en» (всегда английская).

Пример на главной — настоящий матч из открытого профиля разработчика (решение владельца 09.12.2026). Числа цели
читаются при отдаче из снимка игрока на сервере тем же порядком, что карточка цели в docs/app.js (reviewOf +
nextMatchGoal): цель даёт первая проблема (сначала bad, потом warn), у которой есть числа. Так главная не расходится
со страницей разбора, на которую ссылается, даже когда пересчитаны ориентиры профи.
- Профиль закрыт гостю (или его нет на сервере: локальный запуск, тесты) — снимок SNAPSHOT, снятый с живого сайта
  09.12.2026 (правила r6), без ссылок: живой файл закрытого профиля не читаем.
- Файла нет, он битый или матча в нём нет — тот же снимок без ссылок: ссылка вела бы в пустоту.
- Матч есть, но цель у него теперь другая (правила поменялись) — карточка без цели и пары чисел, со ссылкой: свою
  настоящую цель покажет страница разбора. Чужую цель из снимка не подставляем."""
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


def _style_href():
    """Ссылка на style.css с тем же ?v=, что в docs/index.html: стили отдаются immutable на год, номер — один на сайт."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "index.html")
    with open(path, encoding="utf-8") as f:
        return "/" + re.search(r'href="(style\.css\?v=\d+)"', f.read()).group(1)


STYLE = _style_href()
CSS = STYLE, "/landing.css?v=5"
OG_LOCALE = {"ru": "ru_RU", "en": "en_US"}

# Матч владельца 149662075: Spectre, победа 10/4/24 за 51:21, к 10-й минуте 39 крипов при медиане профи 50.
EXAMPLE = {"account_id": 149662075, "match_id": 9040829911, "rule": "R-CS10", "hero": "Spectre", "slug": "spectre"}
SNAPSHOT = {"win": True, "k": 10, "d": 4, "a": 24, "dur": 3081, "goal": {"minute": 10, "now": 39, "target": 50}}
FARM = re.compile(r"^R-CS(10|20|30)$")
_cache = {}  # путь → (mtime, разобранный пример): файл игрока 230 КБ, не разбирать его на каждый заход


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _dict(x):
    return x if isinstance(x, dict) else {}


def _at(lh5, minute):
    i = minute // 5 - 1
    return lh5[i] if isinstance(lh5, list) and 0 <= i < len(lh5) else None


def goal_of(m):
    """Какое правило даст цель на странице матча и её числа (сейчас, цель) — порт reviewOf + nextMatchGoal из
    docs/app.js. Числа считаем только для крипов (их и показывает главная); для смертей, предметов и GPM важно лишь,
    что цель достанется им. None — цели по правилам нет (на сайте будет запасная фраза)."""
    lh5, buys = m.get("lh5"), _dict(m.get("buys"))
    farm = m.get("parsed") is True and isinstance(lh5, list) and any(_number(x) for x in lh5)
    purchases = m.get("parsed") is True and any(_number(x) for x in buys.values())

    def shown(f):
        rid, ev = f.get("id"), _dict(f.get("ev"))
        if rid == "R-DEATHS":
            return _number(m.get("d"))
        if rid == "R-GPM":
            return _number(m.get("gpm"))
        minute = FARM.match(rid) if isinstance(rid, str) else None
        if minute:
            return farm and _number(_at(lh5, int(minute.group(1))))
        return purchases and rid in ("R-CORE", "R-BOOTS") and _number(buys.get(ev.get("item")))

    flags = [f for f in m.get("flags") or [] if isinstance(f, dict) and f.get("text")
             and f.get("sev") in ("bad", "warn", "good") and shown(f)]
    for f in [f for f in flags if f["sev"] == "bad"] + [f for f in flags if f["sev"] == "warn"]:
        rid, ev = f.get("id"), _dict(f.get("ev"))
        if rid == "R-DEATHS" and m["d"] > 0:
            return rid, None
        minute = FARM.match(rid) if isinstance(rid, str) else None
        if minute and _number(ev.get("pro_p50")):
            minute = int(minute.group(1))
            return rid, {"minute": minute, "now": _at(lh5, minute), "target": math.ceil(ev["pro_p50"])}
        if rid in ("R-CORE", "R-BOOTS") and ev.get("item") and _number(ev.get("pro_median")):
            return rid, None
        if rid == "R-GPM" and _number(ev.get("baseline")):
            return rid, None
    return None


def from_match(m, rule):
    """Пример из записи матча. goal — числа цели, если цель матча по правилам app.js — именно rule, иначе None.
    Битая запись — исключение (его ловит read и остаётся снимок)."""
    shapes = (("win", bool), ("lh5", list), ("buys", dict), ("flags", list))
    if (not all(_number(m.get(k)) for k in "kda") or not all(isinstance(m.get(k), (t, type(None))) for k, t in shapes)
            or not (m.get("dur") is None or _number(m["dur"]))
            or not all(isinstance(f, dict) for f in m.get("flags") or [])):
        raise ValueError("битая запись матча")
    found = goal_of(m)
    return {"win": m.get("win"), "k": m["k"], "d": m["d"], "a": m["a"], "dur": m.get("dur"),
            "goal": found[1] if found and found[0] == rule else None}


def read(path, match_id, rule):
    """Пример из файла игрока; None — файла нет, он битый или матча в нём нет. Любой сбой — None, не ошибка 500."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            matches = json.load(f).get("matches")
        m = next(m for m in matches if isinstance(m, dict) and m.get("id") == match_id)
        found = from_match(m, rule)
    except Exception:  # битые данные игрока не должны ронять главную: остаётся снимок
        found = None
    _cache[path] = (mtime, found)
    return found


def example(cfg, db):
    """Числа примера и адрес его разбора (ссылка — только на открытый профиль с найденным матчем)."""
    aid = EXAMPLE["account_id"]
    owner = db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()
    live = None
    if accounts.can_read(owner):
        live = read(os.path.join(pipeline.player_dir(cfg, aid), "p%d.json" % aid), EXAMPLE["match_id"], EXAMPLE["rule"])
    ex = dict(live or SNAPSHOT)
    ex["url"] = "/u/%d/#/match/%d" % (aid, EXAMPLE["match_id"]) if live else None
    return ex


def closeness(now, target):
    """Доля пути до цели для полоски — как closeness() в docs/app.js."""
    lo, hi = min(now, target), max(now, target)
    return round(max(0, lo) / hi * 100) if hi > 0 else 100


def num(x):
    return "%d" % x if x == int(x) else "%.1f" % x


def clock(seconds):
    return "%d:%02d" % divmod(int(seconds), 60) if _number(seconds) else ""


def card(lang, ex):
    """Карточка примера той же разметкой, что goalCard в docs/app.js (.match-next-goal, .goal-pair, .goal-bar)."""
    def t(key, **kw):
        return texts.tr(lang, key).format(**kw)
    result = {True: ("win", t("landing.win")), False: ("loss", t("landing.loss"))}.get(ex["win"])
    meta = ['<span class="%s">%s</span>' % result] if result else []
    meta += ['<span class="num">%s / %s / %s</span>' % (num(ex["k"]), num(ex["d"]), num(ex["a"]))]
    if clock(ex["dur"]):
        meta.append('<span class="num">%s</span>' % clock(ex["dur"]))
    goal, block = ex["goal"], ""
    if goal:
        pair = ""
        if _number(goal["now"]) and goal["now"] != goal["target"]:
            pair = ('<div class="goal-pair num"><span><b>{now}</b><small>{this}</small></span>'
                    '<span class="goal-arrow" aria-hidden="true">→</span>'
                    '<span class="goal-target"><b>{target}</b><small>{word}</small></span></div>'
                    '<div class="bar goal-bar" aria-hidden="true"><svg width="100%" height="100%" focusable="false">'
                    '<rect width="{pct}%" height="100%"/></svg></div>').format(
                now=num(goal["now"]), target=num(goal["target"]), this=t("landing.inthis"),
                word=t("landing.goalword"), pct=closeness(goal["now"], goal["target"]))
        block = f"""
      <div class="match-next-goal">
        <h3>{t("landing.goaltitle")}</h3>
        <p class="goal-say">{t("landing.goaltext", n=num(goal["target"]), m=goal["minute"])}</p>
        {pair}
      </div>"""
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
      </div>{block}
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
                                                                                         ("en", "/en?lang=en")))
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
    <a href="/auth/steam?lang={lang}">{t("landing.signin")}</a>
  </nav>
</header>
<main class="landing">
  <section class="landing-hero" aria-labelledby="landing-title">
    <div class="hero-text">
      <h1 id="landing-title">{t("landing.h1")}</h1>
      <p class="landing-lead">{t("landing.lead")}</p>
      <div class="landing-actions">
        <a class="btn" href="/auth/steam?lang={lang}">{t("landing.login")}</a>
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
