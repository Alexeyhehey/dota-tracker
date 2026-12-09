"""Страница оператора /admin: только сводки по неделям, без списков игроков и их действий."""
import html
import json
import statistics
import time

from . import backup, beta, budget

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
    mode = "открытый набор (до %d новых в сутки)" % conf["new_per_day"] if conf["open"] else "только по приглашениям"
    rows = "".join(
        "<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            html.escape(base_url + "/join/" + r["code"]), html.escape(r["note"] or ""),
            time.strftime("%d.%m %H:%M", time.gmtime(r["created"])),
            time.strftime("погашено %d.%m %H:%M", time.gmtime(r["used_at"])) if r["used_at"] else "свободно")
        for r in beta.invites(db))
    return ('<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>Места беты</h2>'
            '<p>Занято %d из %d. Режим: %s. Запросов к OpenDota за сутки: %d из %d.</p>'
            '<form method="post" action="/admin/invites"><input name="note" maxlength="200" placeholder="Кому">'
            ' <button>Создать приглашение</button></form>'
            '<table><thead><tr><th>Ссылка</th><th>Заметка</th><th>Создано</th><th>Состояние</th></tr></thead>'
            '<tbody>%s</tbody></table></section>'
            % (beta.seats_taken(db), conf["seats"], mode, budget.used(db, now), conf["opendota_day"], rows))


def page(db, now=None, base_url=""):
    """HTML-тело страницы (вставляется в общий шаблон сервера)."""
    m = metrics(db, now)
    weeks = m["weeks"]
    head = "".join("<th>%s</th>" % _date(w) for w in weeks)
    parts = ['<p class="muted">Только сводки по неделям (начало недели — понедельник). В очереди задач: %d.</p>'
             % m["queue"], "<p>%s</p>" % html.escape(backup_line(m["backup"]))]
    for title, rows in ROWS:
        body = "".join("<tr><th>%s</th>%s</tr>" % (html.escape(label), "".join(
            "<td>%s</td>" % html.escape(str(m[key].get(w, "—"))) for w in weeks)) for label, key in rows)
        parts.append('<section class="panel" style="margin-top:16px;overflow-x:auto"><h2>%s</h2>'
                     '<table><thead><tr><th></th>%s</tr></thead><tbody>%s</tbody></table></section>'
                     % (html.escape(title), head, body))
    parts.append(invites_section(db, base_url, now))
    return "<h2>Оператор</h2>" + "".join(parts)
