"""Бета: места, приглашения и согласие с условиями. Числа — в tools/beta.json (seats, new_per_day, open,
opendota_day); файл читается при каждом обращении, правка вступает в силу без перезапуска сервера.

Место (users.beta — время получения) дают: роль admin, код приглашения (/join/<код>), а при "open": true — вход,
пока занято меньше seats мест и за сутки UTC выдано меньше new_per_day. Без места аккаунт есть, но сбора нет:
игрок в листе ожидания. Без согласия с условиями (users.consent_version) сбора тоже нет."""
import json
import os
import re
import secrets
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "tools", "beta.json")
CONSENT_VERSION = "2026-12-10"  # версия условий и политики (docs/terms, docs/privacy); новая — новая дата
DEFAULTS = {"seats": 25, "new_per_day": 8, "open": False, "opendota_day": 2200}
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
        if type(value) is type(default) and (type(value) is bool or value >= 0):
            out[key] = value
    return out


def can_sync(user):
    """Можно ли собирать матчи игрока: есть место, есть согласие, аккаунт не удаляется."""
    return user is not None and not user["deleted"] and user["beta"] is not None and bool(user["consent_version"])


def queue_position(db, user):
    """Номер в листе ожидания (1 — следующий) или None, если место уже есть."""
    if user["beta"] is not None:
        return None
    return db.execute("SELECT COUNT(*) FROM users WHERE beta IS NULL AND deleted IS NULL AND "
                      "(created < ? OR (created = ? AND id <= ?))",
                      (user["created"], user["created"], user["id"])).fetchone()[0]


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
    conf = conf or settings()
    if not conf["open"]:
        return False
    db.execute("BEGIN IMMEDIATE")  # счёт мест и выдача — одной транзакцией: два входа не займут одно место
    try:
        taken = db.execute("SELECT COUNT(*) FROM users WHERE beta IS NOT NULL AND deleted IS NULL").fetchone()[0]
        today = db.execute("SELECT COUNT(*) FROM users WHERE beta >= ?", (now // DAY * DAY,)).fetchone()[0]
        ok = taken < conf["seats"] and today < conf["new_per_day"]
        if ok:
            db.execute("UPDATE users SET beta=? WHERE id=? AND beta IS NULL", (now, user_id))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return ok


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
