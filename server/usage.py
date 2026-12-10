"""Минимальная статистика: белый список событий, приём, проверка цели на следующую игру, ночная свёртка.
Собираем только перечисленное в KINDS. Никаких адресов, железа, процессов, снимков, чата и разрешения экрана."""
import json
import math
import os
import re
import time

from . import accounts, crm, jobs

DAY = 86400
KEEP_RAW_DAYS = 90
VERSION = re.compile(r"^[0-9A-Za-z.+-]{1,20}$")
RULE = re.compile(r"^R-[A-Z0-9-]{1,16}$")
CODE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,39}$")


def _int(v):
    return type(v) is int and 0 < v < 2 ** 53


def _enum(*values):
    return lambda v: v in values


def _match(pattern):
    return lambda v: type(v) is str and bool(pattern.fullmatch(v))  # fullmatch: «$» пропустил бы перевод строки в конце


def _bool(v):
    return type(v) is bool


# kind -> {поле: (проверка, обязательно)}. Всё, чего здесь нет, отбрасывается.
KINDS = {
    "visit": {"section": (_enum("home", "match", "hero", "draft", "account"), True),
              "mode": (_enum("simple", "detailed"), False)},
    "goal_shown": {"match_id": (_int, True), "rule_id": (_match(RULE), True)},
    "goal_result": {"match_id": (_int, True), "rule_id": (_match(RULE), True), "met": (_bool, True)},
    "overlay_match": {"match_id": (_int, True), "version": (_match(VERSION), False),
                      "picks": (_bool, False), "winprob": (_bool, False)},
    "client_error": {"version": (_match(VERSION), False), "place": (_enum("gsi", "capture", "draw", "update"), True),
                     "code": (_match(CODE), True)},
    "game_link": {"version": (_match(VERSION), False)},  # клиент получил данные игры: Dota настроена
    "client_update": {"from": (_match(VERSION), False), "to": (_match(VERSION), True), "ok": (_bool, True)},
}
SITE_KINDS = ("visit", "goal_shown")
CLIENT_KINDS = ("overlay_match", "client_error", "client_update", "game_link")


def clean(kind, data):
    """Свойства события только из белого списка или None: kind неизвестен либо нет обязательного поля."""
    spec = KINDS.get(kind)
    if spec is None or not isinstance(data, dict):
        return None
    props = {}
    for field, (ok, required) in spec.items():
        if field in data and ok(data[field]):
            props[field] = data[field]
        elif required:
            return None
    return props


def record(db, user_id, kind, props, now=None):
    now = int(now if now is not None else time.time())
    db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (?, ?, ?, ?)",
               (user_id, now // DAY, kind, json.dumps(props, sort_keys=True)))


# ---------- цель на следующую игру: та же логика, что nextMatchGoal/reviewOf в docs/app.js ----------

FARM = re.compile(r"^R-CS(10|20|30)$")
# флаги поддержки (позиции 4–5): правило -> (вид цели, поле ev с числом матча, порог без личной нормы); SUPPORT_GOAL в app.js
SUPPORT = {"R-KP": ("kp", "kp", 50), "R-WARDS": ("wards", "wards", 4), "R-STACKS": ("stacks", "stacks", 3)}


def _num(v):
    return type(v) in (int, float) and math.isfinite(v)


def _lh_at(m, minute):
    lh5 = m.get("lh5") or []
    i = int(minute) // 5 - 1
    return lh5[i] if 0 <= i < len(lh5) and _num(lh5[i]) else None


def goal_of(m, personal_deaths=None):
    """Цель, которую сайт показал после матча m: {rule_id, kind, target, item?} или None (цель без правила)."""
    farm = m.get("parsed") is True and any(_num(v) for v in m.get("lh5") or [])
    buys = m.get("buys") or {}
    purchases = m.get("parsed") is True and any(_num(v) for v in buys.values())

    def shown(f):
        rid, ev = f.get("id"), f.get("ev") or {}
        if not f.get("text") or f.get("sev") not in ("bad", "warn", "good"):
            return False
        if rid == "R-DEATHS":
            return _num(m.get("d"))
        if rid == "R-GPM":
            return _num(m.get("gpm"))
        if rid == "R-KP":
            return _num(m.get("kp"))
        if rid in SUPPORT:
            return _num(ev.get(SUPPORT[rid][1]))
        minute = FARM.fullmatch(rid or "")
        if minute:
            return farm and _lh_at(m, minute.group(1)) is not None
        return purchases and rid in ("R-CORE", "R-BOOTS") and _num(buys.get(ev.get("item")))

    flags = [f for f in m.get("flags") or [] if isinstance(f, dict) and shown(f)]
    concerns = [f for f in flags if f["sev"] == "bad"] + [f for f in flags if f["sev"] == "warn"]
    for f in concerns:
        rid, ev = f["id"], f.get("ev") or {}
        if rid == "R-DEATHS" and _num(m.get("d")) and m["d"] > 0:
            ok = type(personal_deaths) is int and 0 <= personal_deaths < m["d"]
            return {"rule_id": rid, "kind": "d", "target": personal_deaths if ok else m["d"] - 1}
        if rid in SUPPORT:
            kind, field, default = SUPPORT[rid]
            if _num(m.get("kp") if rid == "R-KP" else ev.get(field)):
                return {"rule_id": rid, "kind": kind,
                        "target": math.ceil(ev["baseline"] if _num(ev.get("baseline")) else default)}
        minute = FARM.fullmatch(rid)
        if minute and _num(ev.get("pro_p50")):
            return {"rule_id": rid, "kind": "lh", "minute": int(minute.group(1)), "target": math.ceil(ev["pro_p50"])}
        if rid in ("R-CORE", "R-BOOTS") and ev.get("item") and _num(ev.get("pro_median")):
            return {"rule_id": rid, "kind": "item", "item": ev["item"], "target": ev["pro_median"]}
        if rid == "R-GPM" and _num(ev.get("baseline")):
            return {"rule_id": rid, "kind": "gpm", "target": math.ceil(ev["baseline"])}
    return None


def goal_met(goal, nxt):
    """Выполнена ли цель в следующем матче: True/False, None — данных следующего матча для проверки нет."""
    kind, target = goal["kind"], goal["target"]
    if kind == "d":
        return nxt["d"] <= target if _num(nxt.get("d")) else None
    if kind == "gpm":
        return nxt["gpm"] >= target if _num(nxt.get("gpm")) else None
    if kind == "kp":
        return nxt["kp"] >= target if _num(nxt.get("kp")) else None
    if kind in ("wards", "stacks"):  # только разобранный реплей: obs/sen/stk (как wards_of/stacks_of в collect.py)
        if nxt.get("parsed") is not True:
            return None
        if kind == "stacks":
            return nxt["stk"] >= target if _num(nxt.get("stk")) else None
        if not (_num(nxt.get("obs")) or _num(nxt.get("sen"))):
            return None
        return (nxt.get("obs") or 0) + (nxt.get("sen") or 0) >= target
    if kind == "lh":
        if nxt.get("parsed") is not True:
            return None
        value = _lh_at(nxt, goal["minute"])
        return value >= target if value is not None else None
    if nxt.get("parsed") is not True:  # item: без разобранного реплея покупок не видно
        return None
    t = (nxt.get("buys") or {}).get(goal["item"])
    return _num(t) and t <= target


# Режимы игры с обычным темпом (копия rules.ORDINARY_MODES тренера; тест следит за совпадением). Матч особого режима
# (Turbo и др.) хранится в снимке с ключом gm и целей не даёт: ни как «прошлая игра», ни как «следующая».
ORDINARY_MODES = frozenset({0, 1, 2, 3, 4, 5, 8, 12, 13, 14, 16, 17, 22})


def ordinary(m):
    gm = m.get("gm")
    return gm is None or gm in ORDINARY_MODES


def goal_check(cfg, db, account_id, run=None, now=None):
    """Задача goal_check: для каждой пары «матч с целью → следующий матч на том же герое», сыгранной после
    регистрации и ещё не проверенной, пишет goal_result. Проверенные пары отмечаются в events (goal_checked)."""
    user = db.execute("SELECT id, created FROM users WHERE account_id=? AND deleted IS NULL", (account_id,)).fetchone()
    if user is None:
        return 0
    try:
        with open(os.path.join(accounts.player_dir(cfg, account_id), "p%d.json" % int(account_id)), encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return 0
    matches = [m for m in snap.get("matches") or [] if isinstance(m, dict) and _int(m.get("id")) and _num(m.get("t"))
               and ordinary(m)]
    matches.sort(key=lambda m: m["t"])
    done = {r[0] for r in db.execute("SELECT match_id FROM events WHERE account_id=? AND kind='goal_checked'",
                                     (account_id,))}
    heroes = snap.get("heroes") or {}
    written = 0
    for i, m in enumerate(matches):
        if m["id"] in done:
            continue
        nxt = next((x for x in matches[i + 1:] if x.get("hero") == m.get("hero")), None)
        if nxt is None or nxt["t"] < user["created"]:
            continue
        personal = next((g.get("target") for g in (heroes.get(str(m.get("hero"))) or {}).get("goals") or []
                         if isinstance(g, dict) and g.get("key") == "d"), None)
        goal = goal_of(m, personal)
        met = goal_met(goal, nxt) if goal else None
        if goal and met is None and nxt.get("parsed") is not True and goal["kind"] in ("lh", "item", "wards", "stacks"):
            continue  # реплей следующего матча ещё может разобраться: проверим при следующем сборе
        if goal and met is not None:
            record(db, user["id"], "goal_result", {"match_id": m["id"], "rule_id": goal["rule_id"], "met": bool(met)},
                   now)
            written += 1
        db.execute("INSERT INTO events(account_id, match_id, t, kind) VALUES (?, ?, ?, 'goal_checked')",
                   (account_id, m["id"], int(now if now is not None else time.time())))
    return written


# ---------- ночная свёртка ----------

def _key(kind, props):
    """Разрез дневной сводки по виду события (без идентификаторов матчей и игроков)."""
    if kind == "visit":
        return props.get("section", "")
    if kind in ("goal_shown",):
        return props.get("rule_id", "")
    if kind == "goal_result":
        return "met" if props.get("met") else "miss"
    if kind == "overlay_match":
        return props.get("version", "")
    if kind == "client_error":
        return "%s:%s:%s" % (props.get("version", ""), props.get("place", ""), props.get("code", ""))
    if kind == "client_update":
        return "%s:%s" % (props.get("to", ""), "ok" if props.get("ok") else "fail")
    return ""


def rollup_day(db, day):
    """Сворачивает события дня в usage_daily (по виду целиком — key '' — и по разрезу); повтор перезаписывает."""
    groups = {}
    for r in db.execute("SELECT user_id, kind, props FROM usage WHERE day=?", (day,)):
        try:
            props = json.loads(r["props"] or "{}")
        except ValueError:
            props = {}
        for key in {"", _key(r["kind"], props)}:
            users, n = groups.setdefault((r["kind"], key), (set(), [0]))
            if r["user_id"] is not None:
                users.add(r["user_id"])
            n[0] += 1
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM usage_daily WHERE day=?", (day,))
        db.executemany("INSERT INTO usage_daily(day, kind, key, users, events) VALUES (?, ?, ?, ?, ?)",
                       [(day, kind, key, len(users), n[0]) for (kind, key), (users, n) in groups.items()])
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def rollup(cfg, db, key=None, run=None, now=None):
    """Задача usage_rollup: все ещё не свёрнутые дни до вчерашнего включительно, затем удаление сырых событий
    старше 90 дней. Последний свёрнутый день хранится в kv."""
    today = int(now if now is not None else time.time()) // DAY
    row = db.execute("SELECT value FROM kv WHERE key='usage_rollup_day'").fetchone()
    last = int(row[0]) if row else today - KEEP_RAW_DAYS - 1
    for day in range(max(last + 1, today - KEEP_RAW_DAYS), today):
        rollup_day(db, day)
    db.execute("INSERT INTO kv(key, value) VALUES ('usage_rollup_day', ?) ON CONFLICT(key) DO UPDATE SET "
               "value=excluded.value", (str(today - 1),))
    db.execute("DELETE FROM usage WHERE day < ?", (today - KEEP_RAW_DAYS,))
    crm.prune(db, now)  # визиты гостей прошлых суток — в traffic_daily, старая соль и user_days старше 90 дней


def nightly(db, now=None, hour=2):
    """Для планировщика: после hour часов UTC раз в сутки ставит usage_rollup, backup и events_prune."""
    now = int(now if now is not None else time.time())
    if time.gmtime(now).tm_hour < hour:
        return
    day = str(now // DAY)
    for kind in ("usage_rollup", "backup", "events_prune"):
        if db.execute("SELECT 1 FROM jobs WHERE kind=? AND key=?", (kind, day)).fetchone() is None:
            jobs.enqueue(db, kind, day, now=now)
