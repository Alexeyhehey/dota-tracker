"""Страницы оператора: /admin — сводка (гости, игроки, клиенты, воронка, источники, удержание, недельная таблица),
/admin/players — таблица игроков, /admin/players/<account_id> — карточка игрока (мини-CRM). Только role=admin."""
import html
import json
import statistics
import time
import urllib.parse

from . import accounts, backup, beta, budget, crm, pipeline

DAY = 86400
WEEKS = 12


def week_start(day):
    """Понедельник недели дня (день — число дней от эпохи; день 0 — четверг)."""
    return day - (day + 3) % 7


def _date(day):
    return time.strftime("%d.%m", time.gmtime(day * DAY))


def _pct(part, whole):
    return "—" if not whole else "%d %% (%d из %d)" % (round(100 * part / whole), part, whole)


def _props(raw):
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def metrics(db, now=None):
    """Все цифры страницы: {"weeks": [начало недели, …] (новые сверху), имя метрики: {неделя: значение}}."""
    today = int(now if now is not None else time.time()) // DAY
    weeks = [week_start(today) - 7 * i for i in range(WEEKS)]
    first = weeks[-1]
    wk = lambda day: week_start(day)  # noqa: E731
    out = {"weeks": weeks}

    users = db.execute("SELECT id, account_id, created FROM users").fetchall()
    synced = {r[0]: r[1] for r in db.execute(
        "SELECT account_id, MIN(t) FROM events WHERE kind='synced' GROUP BY account_id")}
    visits = {}
    for r in db.execute("SELECT user_id, day FROM usage WHERE kind='visit' AND user_id IS NOT NULL"):
        visits.setdefault(r[0], set()).add(r[1])

    # воронка и возврат — по неделе входа
    signup, activated, d7, d28 = {}, {}, {}, {}
    for u in users:
        cday = u["created"] // DAY
        w = wk(cday)
        if w < first:
            continue
        signup[w] = signup.get(w, 0) + 1
        t = synced.get(u["account_id"])
        if t is not None and t <= u["created"] + DAY:
            activated[w] = activated.get(w, 0) + 1
        days = visits.get(u["id"], set())
        for target, lo, hi in ((d7, 7, 14), (d28, 28, 35)):
            if today >= cday + hi:  # окно уже прошло целиком
                bucket = target.setdefault(w, [0, 0])
                bucket[1] += 1
                bucket[0] += any(cday + lo <= d < cday + hi for d in days)
    out["signup"] = signup
    out["activation"] = {w: _pct(activated.get(w, 0), n) for w, n in signup.items()}
    out["d7"] = {w: _pct(*v) for w, v in d7.items()}
    out["d28"] = {w: _pct(*v) for w, v in d28.items()}

    # цель: показана, проверена, выполнена — по неделе события
    active = {}
    for r in db.execute("SELECT DISTINCT account_id, t / 86400 FROM events WHERE kind='synced' AND t >= ?",
                        (first * DAY,)):
        active.setdefault(wk(r[1]), set()).add(r[0])
    by_user = {u["id"]: u["account_id"] for u in users}
    shown, checked_users, results, met = {}, {}, {}, {}
    overlay = set()
    errors = {}
    for r in db.execute("SELECT user_id, day, kind, props FROM usage WHERE day >= ? AND kind IN "
                        "('goal_shown', 'goal_result', 'overlay_match', 'client_error')", (first,)):
        w, p = wk(r["day"]), _props(r["props"])
        if r["kind"] == "goal_shown":
            shown[w] = shown.get(w, 0) + 1
        elif r["kind"] == "goal_result":
            results[w] = results.get(w, 0) + 1
            met[w] = met.get(w, 0) + (p.get("met") is True)
            if r["user_id"] in by_user:
                checked_users.setdefault(w, set()).add(by_user[r["user_id"]])
        elif r["kind"] == "overlay_match":
            if r["user_id"] in by_user:
                overlay.add((by_user[r["user_id"]], p.get("match_id")))
        else:
            key = p.get("version") or "?"
            errors.setdefault(w, {}).setdefault(key, 0)
            errors[w][key] += 1
    out["goal_shown"] = shown
    out["goal_checked"] = {w: _pct(len(checked_users.get(w, ())), len(a)) for w, a in active.items()}
    out["goal_met"] = {w: _pct(met.get(w, 0), n) for w, n in results.items()}

    # клиент в деле и время «конец матча → матч на сайте»
    seen, delays = {}, {}
    for r in db.execute("SELECT account_id, match_id, t, payload FROM events WHERE kind='match_seen' AND t >= ?",
                        (first * DAY,)):
        w = wk(r["t"] // DAY)
        bucket = seen.setdefault(w, [0, 0])
        bucket[1] += 1
        bucket[0] += (r["account_id"], r["match_id"]) in overlay
        ended = _props(r["payload"]).get("ended")
        if type(ended) is int and 0 <= r["t"] - ended < 7 * DAY:
            delays.setdefault(w, []).append((r["t"] - ended) / 60)
    out["overlay"] = {w: _pct(*v) for w, v in seen.items()}
    out["delay"] = {w: "%d мин" % round(statistics.median(v)) for w, v in delays.items()}

    # здоровье очереди и клиента
    failed = {}
    for r in db.execute("SELECT kind, finished FROM jobs WHERE state='failed' AND finished >= ?", (first * DAY,)):
        f = failed.setdefault(wk(r[1] // DAY), {})
        f[r[0]] = f.get(r[0], 0) + 1
    fmt = lambda d: ", ".join("%s: %d" % (k, n) for k, n in sorted(d.items(), key=lambda x: (-x[1], x[0])))  # noqa: E731
    out["failed"] = {w: fmt(d) for w, d in failed.items()}
    out["client_errors"] = {w: fmt(d) for w, d in errors.items()}

    # длинная история из дневных сводок (сырые события живут 90 дней)
    daily = {}
    for r in db.execute("SELECT day, kind, events FROM usage_daily WHERE key='' AND day >= ?", (first,)):
        d = daily.setdefault(wk(r[0]), {})
        d[r[1]] = d.get(r[1], 0) + r[2]
    out["daily"] = {w: fmt(d) for w, d in daily.items()}
    queued = db.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0]
    out["queue"] = queued
    out["backup"] = backup.last_status(db)
    return out


def backup_line(st):
    """Строка «здоровья» про последнюю резервную копию."""
    if not st:
        return "Резервная копия: ещё не делалась."
    when = time.strftime("%d.%m %H:%M UTC", time.gmtime(st.get("t") or 0))
    done = [name for name, key in (("база", "db"), ("архив игроков", "tar")) if st.get(key)]
    text = "Резервная копия %s: %s." % (when, ", ".join(done) if done else "ничего не записано")
    if st.get("skipped"):
        text += " " + " ".join(st["skipped"]) + "."
    return text


ROWS = [
    ("Воронка (по неделе входа)", [("Вошли", "signup"), ("Первый разбор за 24 ч", "activation"),
                                   ("Возврат D7 (7–13-й день)", "d7"), ("Возврат D28 (28–34-й день)", "d28")]),
    ("Цель на игру (по неделе события)", [("Цель показана, раз", "goal_shown"),
                                          ("Цель проверена (игроки с проверкой из активных)", "goal_checked"),
                                          ("Цель выполнена", "goal_met")]),
    ("Клиент", [("Клиент в деле (матчи с оверлеем)", "overlay"), ("Ошибки клиента по версиям", "client_errors")]),
    ("Здоровье", [("Конец матча → матч на сайте, медиана", "delay"), ("Задачи с ошибкой", "failed"),
                  ("События из дневных сводок", "daily")]),
]


def invites_section(db, base_url="", now=None):
    """Места беты и приглашения: сколько занято, форма нового кода, последние коды (без того, кто погасил)."""
    conf = beta.settings()
    opened = beta.is_open(db, conf)
    mode = "открытый набор (до %d новых в сутки)" % conf["new_per_day"] if opened else "только по приглашениям"
    # переключатель набора: значение в базе перекрывает "open" из tools/beta.json, правка кода не нужна
    toggle = ('<form method="post" action="/admin/beta"><input type="hidden" name="open" value="%s">'
              '<button>%s</button></form>' % ("0" if opened else "1", "Закрыть набор" if opened else "Открыть набор"))
    rows = "".join(
        "<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            html.escape(base_url + "/join/" + r["code"]), html.escape(r["note"] or ""),
            time.strftime("%d.%m %H:%M", time.gmtime(r["created"])),
            time.strftime("погашено %d.%m %H:%M", time.gmtime(r["used_at"])) if r["used_at"] else "свободно")
        for r in beta.invites(db))
    return ('<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Места беты</h2>'
            '<p>Занято %d из %d. Режим: %s. Запросов к OpenDota за сутки: %d из %d.</p>%s'
            '<form method="post" action="/admin/invites"><input name="note" maxlength="200" placeholder="Кому">'
            ' <button>Создать приглашение</button></form>'
            '<table><thead><tr><th>Ссылка</th><th>Заметка</th><th>Создано</th><th>Состояние</th></tr></thead>'
            '<tbody>%s</tbody></table></section>'
            % (beta.seats_taken(db), conf["seats"], mode, budget.used(db, now), conf["opendota_day"], toggle, rows))


def page(db, now=None, base_url="", cfg=None):
    """HTML-тело страницы (вставляется в общий шаблон сервера)."""
    m = metrics(db, now)
    weeks = m["weeks"]
    head = "".join("<th>%s</th>" % _date(w) for w in weeks)
    parts = [overview_html(db, now, cfg), '<h2 style="margin-top:24px">По неделям</h2>'
             '<p class="muted">Начало недели — понедельник. В очереди задач: %d.</p>' % m["queue"],
             "<p>%s</p>" % html.escape(backup_line(m["backup"]))]
    for title, rows in ROWS:
        body = "".join("<tr><th>%s</th>%s</tr>" % (html.escape(label), "".join(
            "<td>%s</td>" % html.escape(str(m[key].get(w, "—"))) for w in weeks)) for label, key in rows)
        parts.append('<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>%s</h2>'
                     '<table><thead><tr><th></th>%s</tr></thead><tbody>%s</tbody></table></section>'
                     % (html.escape(title), head, body))
    parts.append(invites_section(db, base_url, now))
    return "<h2>Оператор</h2>" + "".join(parts)


# ---------- мини-CRM: сводка, игроки, карточка ----------

STAGES = (("login", "Вошёл"), ("consent", "Принял условия"), ("client", "Клиент привязан"),
          ("match", "Первый матч разобран"), ("overlay", "Dota настроена"), ("goal", "Цель выполнена"))
STAGE_NAMES = dict(STAGES)
STATUS_NAMES = {"new": "новый", "contacted": "написали", "active": "активный", "tester": "тестер",
                "churned": "ушёл"}
RETENTION_WEEKS = 8
COHORTS = 12
TOP = 10
GAME_MODES = {23: "Turbo", 18: "Ability Draft", 20: "All Random Deathmatch", 21: "1v1 Mid", 19: "Event"}
STEAM_PROFILE = "https://steamcommunity.com/profiles/%d"
OPENDOTA = "https://www.opendota.com/players/%d"
SORTS = ("name", "created", "last", "source", "stage", "client", "matches", "status")


def _e(v):
    return html.escape("" if v is None else str(v))


def _dt(t, fmt="%d.%m.%Y"):
    return time.strftime(fmt, time.gmtime(t)) if t else "—"


def _share(part, whole):
    return "—" if not whole else "%d %%" % round(100 * part / whole)


def traffic(db, today, days):
    """Гости за days суток по сегодня включительно: visits (хиты), uniques (сумма суточных уникальных — за неделю
    и месяц это оценка сверху: ключ меняется каждые сутки), разрезы section/ref/utm по уникальным."""
    out = {"visits": 0, "uniques": 0, "section": {}, "ref": {}, "utm": {}}

    def add(kind, key, visits, uniques):
        if kind == "all":
            out["visits"] += visits
            out["uniques"] += uniques
        elif kind in out:
            out[kind][key] = out[kind].get(key, 0) + uniques

    for r in db.execute("SELECT kind, key, visits, uniques FROM traffic_daily WHERE day >= ? AND day < ?",
                        (today - days + 1, today)):
        add(*r)
    row = db.execute("SELECT COALESCE(SUM(n), 0), COUNT(DISTINCT hash) FROM visits WHERE day=?", (today,)).fetchone()
    add("all", "", row[0], row[1])
    for kind in ("section", "ref", "utm"):
        for r in db.execute("SELECT %s, COUNT(DISTINCT hash) FROM visits WHERE day=? GROUP BY %s" % (kind, kind),
                            (today,)):
            if kind != "utm" or r[0]:
                add(kind, r[0], 0, r[1])
    return out


def _stage(steps):
    """Последний шаг воронки, пройденный подряд от входа."""
    reached = "login"
    for key, _ in STAGES:
        if not steps[key]:
            break
        reached = key
    return reached


def player_rows(cfg, db, now=None):
    """Строка на каждого игрока (без удалённых): всё для таблицы /admin/players и воронки. Запросы — по таблицам
    целиком, не по игроку; матчи — из users.matches (пишет sync), пусто — один раз из снимка."""
    now = int(now if now is not None else time.time())
    users = db.execute("SELECT * FROM users WHERE deleted IS NULL").fetchall()
    devs = {}
    for r in db.execute("SELECT user_id, revoked, last_seen, version, created FROM devices"):
        devs.setdefault(r["user_id"], []).append(r)
    overlay = {r[0] for r in db.execute("SELECT DISTINCT u.id FROM events e JOIN users u ON u.account_id = "
                                        "e.account_id WHERE e.kind='gsi_ok'")}
    overlay |= {r[0] for r in db.execute("SELECT DISTINCT user_id FROM usage WHERE kind='overlay_match' "
                                         "AND user_id IS NOT NULL")}
    # «цель выполнена» — разбором JSON (как в карточке), а не LIKE по тексту: не зависит от того, как записан props
    goal = {r[0] for r in db.execute("SELECT user_id, props FROM usage WHERE kind='goal_result' AND user_id IS NOT NULL")
            if _props(r[1]).get("met") is True}
    last_day = {r[0]: r[1] for r in db.execute("SELECT user_id, MAX(day) FROM user_days GROUP BY user_id")}
    rows = []
    for u in users:
        matches, new = u["matches"], u["new_matches"]
        if matches is None and cfg is not None:
            snap = pipeline.matches(cfg, u["account_id"])
            if snap is not None:
                matches, new = crm.match_counts(snap, u["created"])
                db.execute("UPDATE users SET matches=?, new_matches=? WHERE id=?", (matches, new, u["id"]))
        ds = devs.get(u["id"], [])
        live = [d for d in ds if not d["revoked"]]
        client = max(live, key=lambda d: (d["last_seen"] or 0, d["created"]), default=None)
        steps = {"login": True, "consent": bool(u["consent_version"]), "client": bool(ds), "match": (new or 0) > 0,
                 "overlay": u["id"] in overlay, "goal": u["id"] in goal}
        last = max(u["last_seen"], (last_day.get(u["id"]) or 0) * DAY)
        rows.append({"id": u["id"], "account_id": u["account_id"], "steam_id": u["steam_id"], "name": u["name"],
                     "avatar": u["avatar"], "created": u["created"], "last": last, "source": u["source"] or "",
                     "steps": steps, "stage": _stage(steps), "matches": matches, "new_matches": new,
                     "client_version": client["version"] if client else None,
                     "client_seen": client["last_seen"] if client else None, "status": u["crm_status"] or "new",
                     "seat": u["beta"] is not None})
    return rows


def overview(cfg, db, now=None):
    """Все цифры сводки /admin (тест — tests/backend/test_crm.py: каждая цифра на фикстурной базе)."""
    now = int(now if now is not None else time.time())
    today = now // DAY
    crm.prune(db, now)  # визиты прошлых суток — в traffic_daily, даже если гостей сегодня ещё не было
    out = {"guests": {n: traffic(db, today, n) for n in (1, 7, 30)}}
    rows = player_rows(cfg, db, now)
    out["players"] = len(rows)
    out["new"] = {n: sum(1 for r in rows if r["created"] // DAY > today - n) for n in (1, 7, 30)}
    # без аккаунтов, ждущих удаления: как и «Игроков всего»
    out["active"] = {n: db.execute("SELECT COUNT(DISTINCT d.user_id) FROM user_days d JOIN users u ON u.id = d.user_id "
                                   "WHERE d.day > ? AND u.deleted IS NULL", (today - n,)).fetchone()[0]
                     for n in (1, 7, 30)}
    out["seats"] = (beta.seats_taken(db), beta.settings()["seats"])
    live = db.execute("SELECT version, last_seen FROM devices WHERE revoked=0 AND last_seen >= ?",
                      (now - 7 * DAY,)).fetchall()
    out["clients"] = {"7d": len(live), "24h": sum(1 for r in live if r["last_seen"] >= now - DAY),
                      "versions": {}}
    for r in live:
        key = r["version"] or "?"
        out["clients"]["versions"][key] = out["clients"]["versions"].get(key, 0) + 1
    cohort = [r for r in rows if r["created"] >= now - 30 * DAY]
    order = [k for k, _ in STAGES]
    out["funnel"] = [("guests", out["guests"][30]["uniques"])] + [
        (key, sum(1 for r in cohort if order.index(r["stage"]) >= i)) for i, key in enumerate(order)]
    sources = {}
    for r in rows:
        key = r["source"] or "—"
        sources[key] = sources.get(key, 0) + 1
    out["signup_sources"] = sorted(sources.items(), key=lambda x: (-x[1], x[0]))[:TOP]
    g = out["guests"][30]
    out["guest_sources"] = sorted(((k, v) for k, v in g["ref"].items() if k != crm.INTERNAL),
                                  key=lambda x: (-x[1], x[0]))[:TOP]
    out["guest_utm"] = sorted(g["utm"].items(), key=lambda x: (-x[1], x[0]))[:TOP]
    out["guest_sections"] = sorted(g["section"].items(), key=lambda x: (-x[1], x[0]))
    out["retention"] = retention(db, rows, today)
    return out


def retention(db, rows, today):
    """Недельные когорты по неделе входа (последние 12): [(неделя, игроков, [ячейка недели 1..8])], ячейка —
    (активных, игроков, неделя закончилась) или None (ещё не началась). Активен — есть строка user_days (сайт или
    клиент) в ту неделю. Идущая неделя помечена: её доля ещё растёт."""
    first = week_start(today) - 7 * (COHORTS - 1)
    days = {}
    for r in db.execute("SELECT user_id, day FROM user_days WHERE day >= ?", (first,)):
        days.setdefault(r[0], set()).add(r[1])
    cohorts = {}
    for r in rows:
        w = week_start(r["created"] // DAY)
        if w >= first:
            cohorts.setdefault(w, []).append(r["id"])
    out = []
    for w in sorted(cohorts, reverse=True):
        ids, cells = cohorts[w], []
        for k in range(1, RETENTION_WEEKS + 1):
            lo = w + 7 * k
            if lo > today:
                cells.append(None)
                continue
            n = sum(1 for uid in ids if any(lo <= d < lo + 7 for d in days.get(uid, ())))
            cells.append((n, len(ids), lo + 7 <= today))
        out.append((w, len(ids), cells))
    return out


def _source_name(key):
    return "прямой заход" if key == "" else key


def _kv_table(title, items, empty="пока нет"):
    body = "".join("<tr><td>%s</td><td class=\"r\">%d</td></tr>" % (_e(k), v) for k, v in items)
    return ('<div><h3>%s</h3><table><tbody>%s</tbody></table></div>' % (_e(title), body or
                                                                       "<tr><td class=\"muted\">%s</td></tr>" % empty))


def overview_html(db, now=None, cfg=None):
    o = overview(cfg, db, now)
    g = o["guests"]
    c = o["clients"]
    versions = ", ".join("%s: %d" % (k, v) for k, v in sorted(c["versions"].items(), key=lambda x: (-x[1], x[0])))
    cards = [("Гости сегодня", "%d" % g[1]["uniques"], "хитов %d" % g[1]["visits"]),
             ("Гости за 7 дней", "%d" % g[7]["uniques"], "хитов %d" % g[7]["visits"]),
             ("Гости за 30 дней", "%d" % g[30]["uniques"], "хитов %d" % g[30]["visits"]),
             ("Новые входы", "%d / %d / %d" % (o["new"][1], o["new"][7], o["new"][30]), "сегодня / 7 д / 30 д"),
             ("Активные игроки", "%d / %d / %d" % (o["active"][1], o["active"][7], o["active"][30]),
              "сегодня / 7 д / 30 д"),
             ("Игроков всего", "%d" % o["players"], "места беты: %d из %d" % o["seats"]),
             ("Живые клиенты", "%d / %d" % (c["7d"], c["24h"]), "7 д / 24 ч; " + (versions or "версий нет"))]
    tiles = "".join('<tr><th>%s</th><td class="r"><b>%s</b></td><td class="muted">%s</td></tr>' % (_e(a), _e(b), _e(n))
                    for a, b, n in cards)
    names = dict(STAGES, guests="Гости (уникальные)")
    funnel, prev = [], None
    for key, n in o["funnel"]:
        funnel.append("<tr><th>%s</th><td class=\"r\">%d</td><td class=\"r\">%s</td></tr>" % (
            _e(names[key]), n, "" if prev is None else _share(n, prev)))
        prev = n
    head = "".join("<th class=\"r\">%d</th>" % k for k in range(1, RETENTION_WEEKS + 1))
    ret = "".join("<tr><th>%s</th><td class=\"r\">%d</td>%s</tr>" % (_date(w), n, "".join(
        "<td class=\"r\">%s</td>" % ("" if cell is None else "%s<span class=\"muted\"> %d%s</span>" % (
            _share(cell[0], cell[1]), cell[0], "" if cell[2] else " идёт")) for cell in cells))
        for w, n, cells in o["retention"])
    sources = "".join((
        _kv_table("Источники гостей, 30 д", [(_source_name(k), v) for k, v in o["guest_sources"]]),
        _kv_table("utm_source, 30 д", o["guest_utm"]),
        _kv_table("Разделы, 30 д", o["guest_sections"]),
        _kv_table("Источники регистраций", o["signup_sources"])))
    grid = 'style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px"'
    return ('<p><a class="btn" href="/admin/players">Игроки →</a></p>'
            '<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Сводка</h2><table><tbody>%s</tbody>'
            '</table><p class="muted">Гости — без cookie, по суточному ключу (не люди: за 7 и 30 дней это сумма '
            'суточных). «Не отслеживать», боты и вошедшие игроки не считаются.</p></section>'
            '<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Воронка за 30 дней</h2>'
            '<p class="muted">Игроки, вошедшие за 30 дней; шаг считается, если пройдены все прошлые. %% — от прошлого '
            'шага.</p><table><tbody>%s</tbody></table></section>'
            '<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Источники</h2><div %s>%s</div></section>'
            '<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Удержание по неделе входа</h2>'
            '<p class="muted">Доля игроков когорты, заходивших на сайт или в клиент на N-й неделе после недели '
            'входа. «идёт» — неделя ещё не закончилась.</p><table><thead><tr><th>Неделя</th><th class="r">Игроков</th>%s</tr></thead><tbody>%s</tbody>'
            '</table></section>' % (tiles, "".join(funnel), grid, sources, head, ret))


def _query(params, **over):
    q = {k: v for k, v in {**params, **over}.items() if v}
    return "?" + urllib.parse.urlencode(q) if q else ""


def players_html(cfg, db, params, now=None):
    """/admin/players: все игроки; сортировка ?sort=<колонка>&dir=asc|desc, фильтр ?stage= и ?status=."""
    rows = player_rows(cfg, db, now)
    stage, status = params.get("stage", ""), params.get("status", "")
    if stage in STAGE_NAMES:
        rows = [r for r in rows if r["stage"] == stage]
    if status in STATUS_NAMES:
        rows = [r for r in rows if r["status"] == status]
    sort = params.get("sort") if params.get("sort") in SORTS else "last"
    desc = params.get("dir", "desc") != "asc"
    order = [k for k, _ in STAGES]
    key = {"name": lambda r: (r["name"] or "").lower(), "created": lambda r: r["created"],
           "last": lambda r: r["last"], "source": lambda r: r["source"], "stage": lambda r: order.index(r["stage"]),
           "client": lambda r: r["client_seen"] or 0, "matches": lambda r: r["matches"] or 0,
           "status": lambda r: r["status"]}[sort]
    rows.sort(key=lambda r: (key(r), r["account_id"]), reverse=desc)
    base = {"stage": stage if stage in STAGE_NAMES else "", "status": status if status in STATUS_NAMES else ""}
    cols = (("name", "Игрок"), ("created", "Вход"), ("last", "Последний визит"), ("source", "Источник"),
            ("stage", "Стадия"), ("client", "Клиент"), ("matches", "Матчей"), ("status", "Статус"))
    head = "".join('<th><a href="/admin/players%s">%s%s</a></th>' % (
        _e(_query(base, sort=c, dir="asc" if c == sort and desc else "desc")), _e(t),
        (" ↓" if desc else " ↑") if c == sort else "") for c, t in cols)
    body = []
    for r in rows:
        avatar = ('<img src="%s" alt="" width="24" height="24" style="vertical-align:middle;border-radius:4px"> '
                  % _e(r["avatar"]) if (r["avatar"] or "").startswith(pipeline.AVATAR_PREFIX) else "")
        client = ("%s, %s" % (r["client_version"] or "?", _dt(r["client_seen"], "%d.%m %H:%M"))
                  if r["client_seen"] or r["client_version"] else ("отозван/не на связи" if r["steps"]["client"]
                                                                   else "—"))
        body.append('<tr><td>%s<a href="/admin/players/%d">%s</a> <a class="muted" href="%s">Steam</a> '
                    '<a class="muted" href="/u/%d/">сайт</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
                    '<td>%s</td><td class="r">%s</td><td>%s</td></tr>' % (
                        avatar, r["account_id"], _e(r["name"] or r["account_id"]),
                        STEAM_PROFILE % r["steam_id"], r["account_id"], _dt(r["created"]),
                        _dt(r["last"]), _e(r["source"] or "—"), _e(STAGE_NAMES[r["stage"]]),
                        _e(client), "—" if r["matches"] is None else r["matches"], _e(STATUS_NAMES[r["status"]])))
    options = lambda names, chosen: "".join('<option value="%s"%s>%s</option>' % (  # noqa: E731
        _e(k), " selected" if k == chosen else "", _e(v)) for k, v in [("", "все")] + list(names.items()))
    form = ('<form method="get" action="/admin/players"><input type="hidden" name="sort" value="%s">'
            '<input type="hidden" name="dir" value="%s"> Стадия <select name="stage">%s</select> '
            'Статус <select name="status">%s</select> <button>Показать</button></form>'
            % (_e(sort), "desc" if desc else "asc", options(STAGE_NAMES, stage), options(STATUS_NAMES, status)))
    return ('<p><a href="/admin">← Сводка</a></p><h2>Игроки: %d</h2>%s'
            '<section class="panel" style="margin-top:16px;overflow-x:auto"><table><thead><tr>%s</tr></thead>'
            '<tbody>%s</tbody></table></section>' % (len(rows), form, head, "".join(body)))


def _hero_names(cfg):
    index = accounts.catalog_index(cfg) or {}
    heroes = index.get("heroes") if isinstance(index.get("heroes"), dict) else {}
    return {k: v.get("name") for k, v in heroes.items() if isinstance(v, dict) and isinstance(v.get("name"), str)}


def card(cfg, db, account_id, now=None):
    """Данные карточки игрока или None (нет такого)."""
    now = int(now if now is not None else time.time())
    u = db.execute("SELECT * FROM users WHERE account_id=?", (account_id,)).fetchone()
    if u is None:
        return None
    uid, first = u["id"], now // DAY - crm.KEEP_DAYS
    out = {"user": dict(u)}
    out["invite"] = [dict(r) for r in db.execute("SELECT code, note, used_at FROM invites WHERE used_by=?", (uid,))]
    out["devices"] = [dict(r) for r in db.execute(
        "SELECT name, version, created, last_seen, revoked FROM devices WHERE user_id=? ORDER BY created DESC", (uid,))]
    out["pool"] = accounts.pool(db, uid)
    snap = pipeline.snapshot(cfg, account_id) or {}
    matches = [m for m in snap.get("matches") or [] if isinstance(m, dict) and type(m.get("t")) is int]
    matches.sort(key=lambda m: -m["t"])
    out["matches"] = {"total": len(matches), "new": sum(1 for m in matches if m["t"] >= u["created"]),
                      "special": sum(1 for m in matches if m.get("gm") is not None), "last": matches[:10]}
    usage_rows = db.execute("SELECT day, kind, props FROM usage WHERE user_id=? AND day >= ?", (uid, first)).fetchall()
    goals = {"shown": 0, "checked": 0, "met": 0}
    errors = []
    for r in usage_rows:
        p = _props(r["props"])
        if r["kind"] == "goal_shown":
            goals["shown"] += 1
        elif r["kind"] == "goal_result":
            goals["checked"] += 1
            goals["met"] += p.get("met") is True
        elif r["kind"] == "client_error":
            errors.append((r["day"], p))
    out["goals"] = goals
    out["errors"] = sorted(errors, key=lambda x: -x[0])[:20]
    from .app import status as sync_status  # app импортирует admin: здесь — поздно, без цикла при загрузке
    out["sync"] = sync_status(db, account_id)
    out["jobs"] = [dict(r) for r in db.execute(
        "SELECT kind, state, error, attempts, created, finished FROM jobs WHERE key=? OR key GLOB ? "
        "ORDER BY id DESC LIMIT 10", (str(account_id), "%d:*" % account_id))]
    out["failed"] = db.execute("SELECT COUNT(*) FROM jobs WHERE state='failed' AND (key=? OR key GLOB ?)",
                               (str(account_id), "%d:*" % account_id)).fetchone()[0]
    out["notes"] = [dict(r) for r in db.execute("SELECT t, text FROM admin_notes WHERE user_id=? ORDER BY t DESC, id DESC",
                                                (uid,))]
    out["timeline"] = timeline(db, u, usage_rows, out["devices"], out["notes"], first)
    return out


def timeline(db, u, usage_rows, devs, notes, first):
    """{день: [строки]} за 90 дней: вход, сайт/клиент, визиты по разделам, матчи с оверлеем, цели, ошибки,
    сборы, новые матчи, привязка клиента, заметки."""
    days = {}

    def add(day, text, n=1):
        if day >= first:
            bucket = days.setdefault(day, {})
            bucket[text] = bucket.get(text, 0) + n

    add(u["created"] // DAY, "вход (регистрация)")
    for r in db.execute("SELECT day, site, client FROM user_days WHERE user_id=? AND day >= ?", (u["id"], first)):
        if r["site"]:
            add(r["day"], "сайт")
        if r["client"]:
            add(r["day"], "клиент на связи")
    names = {"overlay_match": "матч с оверлеем", "goal_shown": "цель показана", "client_error": "ошибка клиента"}
    for r in usage_rows:
        p = _props(r["props"])
        if r["kind"] == "visit":
            add(r["day"], "раздел %s" % p.get("section", "?"))
        elif r["kind"] == "goal_result":
            add(r["day"], "цель выполнена" if p.get("met") is True else "цель не выполнена")
        elif r["kind"] == "client_update":
            add(r["day"], "обновление клиента → %s%s" % (p.get("to", "?"), "" if p.get("ok") else " (сбой)"))
        elif r["kind"] in names:
            add(r["day"], names[r["kind"]])
    ev = {"synced": "сбор матчей", "match_seen": "новый матч", "gsi_ok": "Dota настроена",
          "analyzed": "разбор"}
    for r in db.execute("SELECT t, kind FROM events WHERE account_id=? AND t >= ?", (u["account_id"], first * DAY)):
        if r["kind"] in ev:
            add(r["t"] // DAY, ev[r["kind"]])
    for d in devs:
        add(d["created"] // DAY, "привязан клиент «%s»" % (d["name"] or "?"))
    for n in notes:
        add(n["t"] // DAY, "заметка администратора")
    return {d: sorted(v.items()) for d, v in days.items()}


def actions(u):
    """Действия над игроком: забрать место (в конец листа ожидания) и заблокировать вход / снять блокировку."""
    seat = ('<form method="post" action="/admin/players/%d/seat" style="display:inline"><button>Забрать место</button>'
            '</form> ' % u["account_id"]) if u["beta"] else ""
    ban = ('<form method="post" action="/admin/players/%d/ban" style="display:inline"><input type="hidden" name="ban" '
           'value="%s"><button>%s</button></form>' % (u["account_id"], "0" if u["banned"] else "1",
                                                     "Снять блокировку" if u["banned"] else "Заблокировать вход"))
    state = " <b>Вход заблокирован с %s.</b>" % _dt(u["banned"]) if u["banned"] else ""
    return "<p>%s%s%s</p>" % (seat, ban, state)


def card_html(cfg, db, account_id, now=None):
    c = card(cfg, db, account_id, now)
    if c is None:
        return None
    u = c["user"]
    names = _hero_names(cfg)
    hero = lambda h: names.get(str(h)) or "герой %s" % h  # noqa: E731
    avatar = ('<img src="%s" alt="" width="64" height="64" style="border-radius:8px;float:left;margin-right:16px">'
              % _e(u["avatar"]) if (u["avatar"] or "").startswith(pipeline.AVATAR_PREFIX) else "")
    invite = "; ".join("%s (%s)" % (i["note"] or i["code"], _dt(i["used_at"])) for i in c["invite"]) or "—"
    status_opts = "".join('<option value="%s"%s>%s</option>' % (k, " selected" if k == u["crm_status"] else "", v)
                          for k, v in STATUS_NAMES.items())
    head = ('%s<h2>%s</h2><p><a href="%s">Steam</a> · <a href="%s">OpenDota</a> · <a href="/u/%d/">профиль на сайте</a>'
            ' · id %d</p><p>Вход %s · последний визит %s · место в бете: %s · согласие: %s · приглашение: %s · '
            'источник: %s · язык: %s · видимость: %s%s</p>'
            '<form method="post" action="/admin/players/%d/status">Статус <select name="status">%s</select> '
            '<button>Сохранить</button></form>%s' % (
                avatar, _e(u["name"] or u["account_id"]), STEAM_PROFILE % u["steam_id"], OPENDOTA % u["account_id"],
                u["account_id"], u["account_id"], _dt(u["created"]), _dt(u["last_seen"], "%d.%m.%Y %H:%M"),
                _dt(u["beta"]) if u["beta"] else "нет (лист ожидания)", _e(u["consent_version"] or "нет"), _e(invite),
                _e(u["source"] or "—"), _e(u["lang"]), _e(u["visibility"]),
                " · <b>удаляется с %s</b>" % _dt(u["deleted"]) if u["deleted"] else "", u["account_id"], status_opts,
                actions(u)))
    devs = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        _e(d["name"] or "—"), _e(d["version"] or "?"), _dt(d["created"]), _dt(d["last_seen"], "%d.%m.%Y %H:%M"),
        "отозвано" if d["revoked"] else "активно") for d in c["devices"])
    pool = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        _e(hero(p["hero_id"])), _e(p["pos"]), _e(p["source"]),
        _e(", ".join(p["build"]) if isinstance(p.get("build"), list) else p.get("build") or "авто")) for p in c["pool"])
    m = c["matches"]
    last = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        _dt(x["t"], "%d.%m %H:%M"), _e(hero(x.get("hero"))),
        {True: "победа", False: "поражение"}.get(x.get("win"), "—"),
        _e(GAME_MODES.get(x.get("gm"), "режим %s" % x.get("gm")) if x.get("gm") is not None else ""),
        '<a href="https://www.opendota.com/matches/%d">%d</a>' % (x["id"], x["id"]) if type(x.get("id")) is int else "")
        for x in m["last"])
    s, g = c["sync"], c["goals"]
    jobs_rows = "".join("<tr><td>%s</td><td>%s</td><td>%d</td><td>%s</td><td>%s</td></tr>" % (
        _e(j["kind"]), _e(j["state"]), j["attempts"], _dt(j["finished"] or j["created"], "%d.%m %H:%M"),
        _e((j["error"] or "")[:120])) for j in c["jobs"])
    errors = "".join("<li>%s: %s / %s / %s</li>" % (_date(d), _e(p.get("version", "?")), _e(p.get("place")),
                                                     _e(p.get("code"))) for d, p in c["errors"]) or "<li>нет</li>"
    tl = "".join("<tr><th>%s</th><td style=\"white-space:normal\">%s</td></tr>" % (
        time.strftime("%d.%m.%Y", time.gmtime(d * DAY)),
        _e(", ".join(t if n == 1 else "%s ×%d" % (t, n) for t, n in items)))
        for d, items in sorted(c["timeline"].items(), reverse=True))
    notes = "".join("<li><span class=\"muted\">%s</span> %s</li>" % (_dt(n["t"], "%d.%m.%Y %H:%M"),
                                                                      _e(n["text"]).replace("\n", "<br>"))
                    for n in c["notes"]) or "<li class=\"muted\">пока нет</li>"
    panel = '<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>%s</h2>%s</section>'
    return "".join((
        '<p><a href="/admin/players">← Игроки</a></p>', panel % ("Игрок", head),
        panel % ("Устройства", "<table><thead><tr><th>Имя</th><th>Версия</th><th>Создано</th><th>На связи</th>"
                 "<th></th></tr></thead><tbody>%s</tbody></table>" % (devs or "<tr><td>нет</td></tr>")),
        panel % ("Пул героев и сборки", "<table><thead><tr><th>Герой</th><th>Позиция</th><th>Пул</th>"
                 "<th>Сборка</th></tr></thead><tbody>%s</tbody></table>" % (pool or "<tr><td>пусто</td></tr>")),
        panel % ("Матчи", "<p>Всего в снимке %d, после входа %d, особых режимов %d.</p><table><tbody>%s</tbody>"
                 "</table>" % (m["total"], m["new"], m["special"], last)),
        panel % ("Цели (90 дней)", "<p>Показано %d, проверено %d, выполнено %d.</p>" % (
            g["shown"], g["checked"], g["met"])),
        panel % ("Сбор", "<p>Последний сбор: %s. В очереди: %s. Ошибка: %s. Задач с ошибкой: %d.</p><table><tbody>%s"
                 "</tbody></table>" % (_dt(s["synced"], "%d.%m.%Y %H:%M"), "да" if s["queued"] else "нет",
                                       _e(s["error"] or "нет"), c["failed"], jobs_rows)),
        panel % ("Ошибки клиента и обращения", "<ul>%s</ul><p class=\"muted\">«Сообщить о проблеме» в клиенте "
                 "открывает форму GitHub Issues — сервер эти обращения не получает.</p>" % errors),
        panel % ("Таймлайн за 90 дней", "<table><tbody>%s</tbody></table>" % tl),
        panel % ("Заметки администратора", "<ul>%s</ul><form method=\"post\" action=\"/admin/players/%d/note\">"
                 "<textarea name=\"text\" rows=\"3\" maxlength=\"%d\" style=\"width:100%%\"></textarea>"
                 "<p><button>Добавить заметку</button></p></form><p class=\"muted\">Игрок видит заметки в выгрузке "
                 "своих данных.</p>" % (notes, u["account_id"], crm.NOTE_MAX))))
