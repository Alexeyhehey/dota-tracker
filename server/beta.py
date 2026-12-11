"""Бета: места, приглашения и согласие с условиями. Числа — в tools/beta.json (seats, new_per_day, open,
opendota_day); файл читается при каждом обращении, правка вступает в силу без перезапуска сервера.

Место (users.beta — время получения) дают: роль admin, код приглашения (/join/<код>), а в открытом наборе
(переключатель на /admin в kv beta_open, без него — "open" из файла) — первым в листе ожидания (beta.fill), пока
занято меньше seats мест и за сутки UTC выдано меньше new_per_day. Без места аккаунт есть, но сбора нет:
игрок в листе ожидания. Без согласия с условиями (users.consent_version) сбора тоже нет."""
import json
import os
import re
import secrets
import time

from . import jobs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "tools", "beta.json")
CONSENT_VERSION = "2026-12-10"  # версия условий и политики (docs/terms, docs/privacy); новая — новая дата
DEFAULTS = {"seats": 25, "new_per_day": 8, "open": False, "opendota_day": 2200, "account_day_share": 0.1}
CODE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
NOTE_MAX = 200
DAY = 86400


def settings(path=None):
    """Настройки беты из tools/beta.json поверх DEFAULTS; битое значение — значение по умолчанию."""
    try:
        with open(path or CONFIG, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        value = raw.get(key) if isinstance(raw, dict) else None
        if type(default) is float:  # доля: число в (0, 1]
            if type(value) in (int, float) and 0 < value <= 1:
                out[key] = float(value)
        elif type(value) is type(default) and (type(value) is bool or value >= 0):
            out[key] = value
    return out


def can_sync(user):
    """Можно ли собирать матчи игрока: есть место, есть согласие, аккаунт не удаляется."""
    return user is not None and not user["deleted"] and user["beta"] is not None and bool(user["consent_version"])


# Лист ожидания: без места, не удаляется, не заблокирован; порядок — с какого времени в очереди (queued, иначе
# время регистрации), при равенстве — id. Одно выражение на queue_position и fill, чтобы номер и выдача совпадали.
WAITING = "beta IS NULL AND deleted IS NULL AND banned IS NULL"
SINCE = "COALESCE(queued, created)"


def queue_position(db, user):
    """Номер в листе ожидания (1 — следующий) или None, если место уже есть."""
    if user["beta"] is not None:
        return None
    since = user["queued"] if user["queued"] is not None else user["created"]
    return db.execute("SELECT COUNT(*) FROM users WHERE " + WAITING + " AND (" + SINCE + " < ? OR ("
                      + SINCE + " = ? AND id <= ?))", (since, since, user["id"])).fetchone()[0]


def is_open(db, conf=None):
    """Открыт ли набор: переключатель администратора в базе (kv beta_open) перекрывает "open" из beta.json."""
    row = db.execute("SELECT value FROM kv WHERE key='beta_open'").fetchone()
    if row is not None:
        return row[0] == "1"
    return bool((conf or settings())["open"])


def set_open(db, value):
    db.execute("INSERT INTO kv(key, value) VALUES ('beta_open', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               ("1" if value else "0",))


def fill(db, now, conf=None):
    """Открытый набор: свободные места — первым в листе ожидания (FIFO), пока занято меньше seats и за сутки UTC
    выдано меньше new_per_day. Зовут вход, /api/me игрока без места и планировщик. Игрокам с согласием сразу
    ставится первый сбор. Возвращает account_id получивших место."""
    conf = conf or settings()
    if not is_open(db, conf):
        return []
    db.execute("BEGIN IMMEDIATE")  # счёт мест и выдача — одной транзакцией: два запроса не займут одно место
    try:
        taken = db.execute("SELECT COUNT(*) FROM users WHERE beta IS NOT NULL AND deleted IS NULL").fetchone()[0]
        today = db.execute("SELECT COUNT(*) FROM users WHERE beta >= ?",  # и удалённые: иначе удалить-войти обходит лимит
                           (now // DAY * DAY,)).fetchone()[0]
        free = min(conf["seats"] - taken, conf["new_per_day"] - today)
        rows = db.execute("SELECT id, account_id, consent_version FROM users WHERE " + WAITING + " ORDER BY "
                          + SINCE + ", id LIMIT ?", (max(0, free),)).fetchall() if free > 0 else []
        for r in rows:
            db.execute("UPDATE users SET beta=? WHERE id=? AND beta IS NULL", (now, r["id"]))
            if r["consent_version"]:
                jobs.enqueue(db, "sync", str(r["account_id"]), now=now)
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return [r["account_id"] for r in rows]


def state(db, user):
    """Поле beta ответа GET /api/me."""
    return {"seat": user["beta"] is not None, "queue": queue_position(db, user)}


def use_invite(db, user_id, code, now):
    """Погашает код приглашения за игроком и даёт ему место. Код чужой (уже погашен другим) или неизвестный —
    False. Своим же кодом можно войти повторно. Одна инструкция UPDATE — две вкладки не погасят код дважды."""
    if not code or not CODE.match(code):
        return False
    cur = db.execute("UPDATE invites SET used_by=?, used_at=COALESCE(used_at, ?) "
                     "WHERE code=? AND (used_by IS NULL OR used_by=?)", (user_id, now, code, user_id))
    if not cur.rowcount:
        return False
    db.execute("UPDATE users SET beta=? WHERE id=? AND beta IS NULL", (now, user_id))
    return True


def grant(db, user_id, now, admin=False, code=None, conf=None):
    """При входе: место игроку, если его ещё нет. Возвращает True, если место есть после вызова."""
    row = db.execute("SELECT beta FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return False
    if row["beta"] is not None:  # уже с местом: код приглашения не тратится
        return True
    if admin:
        db.execute("UPDATE users SET beta=? WHERE id=? AND beta IS NULL", (now, user_id))
        return True
    if use_invite(db, user_id, code, now):
        return True
    # открытый набор: место получает первый в очереди, а не тот, кто вошёл первым
    fill(db, now, conf)
    return db.execute("SELECT beta FROM users WHERE id=?", (user_id,)).fetchone()["beta"] is not None


def has_invite(db, user_id):
    return db.execute("SELECT 1 FROM invites WHERE used_by=?", (user_id,)).fetchone() is not None


def after_undelete(db, user_id, now, conf=None):
    """Восстановленный аккаунт сохраняет место, только если оно есть: пока он удалялся, его место могли отдать.
    Админ и игрок по приглашению место сохраняют (приглашение — сверх seats); иначе мест занято не меньше seats —
    место снимается, игрок встаёт в конец листа ожидания. True — место осталось."""
    conf = conf or settings()
    db.execute("BEGIN IMMEDIATE")
    try:
        u = db.execute("SELECT beta, role FROM users WHERE id=?", (user_id,)).fetchone()
        keep = u is not None and u["beta"] is not None
        if keep and u["role"] != "admin" and not has_invite(db, user_id):
            others = db.execute("SELECT COUNT(*) FROM users WHERE beta IS NOT NULL AND deleted IS NULL AND id<>?",
                                (user_id,)).fetchone()[0]
            if others >= conf["seats"]:
                db.execute("UPDATE users SET beta=NULL, queued=? WHERE id=?", (now, user_id))
                keep = False
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return keep


def take_seat(db, user_id, now):
    """Админ забирает место: игрок в конец листа ожидания, его ждущие сборы снимаются. True — место было."""
    row = db.execute("SELECT account_id FROM users WHERE id=? AND beta IS NOT NULL", (user_id,)).fetchone()
    if row is None:
        return False
    db.execute("UPDATE users SET beta=NULL, queued=? WHERE id=?", (now, user_id))
    _drop_jobs(db, row["account_id"])
    return True


def ban(db, user_id, now, banned=True):
    """Блокировка входа: место снимается, сессии и устройства закрываются, ждущие сборы снимаются. Снятие
    блокировки ставит игрока в конец листа ожидания. True — состояние изменилось."""
    db.execute("BEGIN IMMEDIATE")  # одним шагом: параллельный вход или выдача токена не проскочат между запросами
    try:
        row = db.execute("SELECT account_id, banned FROM users WHERE id=?", (user_id,)).fetchone()
        changed = row is not None and bool(row["banned"]) != banned
        if changed and banned:
            db.execute("UPDATE users SET banned=?, beta=NULL WHERE id=?", (now, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            db.execute("UPDATE devices SET revoked=1 WHERE user_id=? AND revoked=0", (user_id,))
            db.execute("DELETE FROM device_codes WHERE user_id=?", (user_id,))
            _drop_jobs(db, row["account_id"])
        elif changed:
            db.execute("UPDATE users SET banned=NULL, queued=? WHERE id=?", (now, user_id))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return changed


def _drop_jobs(db, account_id):
    db.execute("DELETE FROM jobs WHERE state='queued' AND ((kind IN ('sync', 'analyze', 'goal_check') AND key=?) "
               "OR (kind='followup' AND key GLOB ?))", (str(account_id), "%d:*" % account_id))


def create_invite(db, note, now=None):
    """Новый код приглашения (12 знаков); note — заметка оператора, до 200 знаков."""
    now = int(now if now is not None else time.time())
    note = note.strip()[:NOTE_MAX] if isinstance(note, str) else ""
    code = secrets.token_urlsafe(9)
    db.execute("INSERT INTO invites(code, created, note) VALUES (?, ?, ?)", (code, now, note or None))
    return code


def invites(db, limit=100):
    """Приглашения для /admin, новые сверху: код, заметка, когда создано и погашено (без того, кем)."""
    return [dict(r) for r in db.execute(
        "SELECT code, note, created, used_at FROM invites ORDER BY created DESC, code LIMIT ?", (limit,))]


def seats_taken(db):
    return db.execute("SELECT COUNT(*) FROM users WHERE beta IS NOT NULL AND deleted IS NULL").fetchone()[0]


def consent(db, user, version):
    """POST /api/me/consent: принимает только текущую версию условий. Текст ошибки или None."""
    if version != CONSENT_VERSION:
        return "bad consent version"
    db.execute("UPDATE users SET consent_version=? WHERE id=?", (version, user["id"]))
    return None
