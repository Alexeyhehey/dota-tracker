"""Привязка настольного клиента к аккаунту по коду устройства (как в RFC 8628) и токены устройств.
Клиент получает пару кодов, человек вводит короткий код на сайте под своим входом, клиент забирает токен.
В базе лежит только SHA-256 токена и кода устройства."""
import hashlib
import secrets

CODE_TTL = 600        # столько секунд живёт код
INTERVAL = 5          # клиент опрашивает не чаще
MAX_PENDING = 20000   # предохранитель размера таблицы; настоящий потолок — PER_ADDR (общий 1000 забивался с 200 адресов)
PER_ADDR = 5          # столько ждущих кодов на один адрес (ключ лимита: HMAC адреса, IPv6 — /64)
POLL_PER_MIN = 20     # опросов одного кода в минуту (клиент — раз в INTERVAL, то есть 12)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # без похожих 0/O, 1/I


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def normalize(code):
    """Код, как его ввёл человек: без пробелов и дефисов, заглавными."""
    return "".join(ch for ch in str(code).upper() if ch.isalnum())


def start(db, name, now, addr=""):
    """Новая пара кодов или None, если их уже слишком много: у этого адреса (addr — ключ лимита, не сам адрес;
    живёт вместе с кодом CODE_TTL) или всего. Имя от клиента хранится для списка устройств, но на странице
    привязки не показывается (фишинг: имя выбирает тот, кто запустил start)."""
    db.execute("DELETE FROM device_codes WHERE expires <= ?", (now,))
    if addr and db.execute("SELECT COUNT(*) FROM device_codes WHERE addr=? AND user_id IS NULL",
                           (addr,)).fetchone()[0] >= PER_ADDR:
        return None
    if db.execute("SELECT COUNT(*) FROM device_codes").fetchone()[0] >= MAX_PENDING:
        return None
    device_code = secrets.token_urlsafe(32)
    user_code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    db.execute("INSERT INTO device_codes(device_hash, user_code, name, expires, addr) VALUES (?, ?, ?, ?, ?)",
               (_hash(device_code), user_code, str(name or "")[:60], now + CODE_TTL, addr or None))
    return {"device_code": device_code, "user_code": user_code[:4] + "-" + user_code[4:],
            "interval": INTERVAL, "expires_in": CODE_TTL}


def pending(db, user_code, now):
    """Строка ожидающего кода (ещё никем не подтверждён) или None."""
    return db.execute("SELECT * FROM device_codes WHERE user_code=? AND expires > ? AND user_id IS NULL",
                      (normalize(user_code), now)).fetchone()


def approve(db, user_code, user_id, now):
    """Человек под своим входом подтверждает код. True, если код был живым и ничьим."""
    cur = db.execute("UPDATE device_codes SET user_id=? WHERE user_code=? AND expires > ? AND user_id IS NULL",
                     (user_id, normalize(user_code), now))
    return cur.rowcount == 1


def poll(db, device_code, now):
    """("pending", None) | ("expired", None) | ("ok", токен). Токен выдаётся один раз: код после этого удаляется."""
    key = _hash(str(device_code))
    row = db.execute("SELECT * FROM device_codes WHERE device_hash=? AND expires > ?", (key, now)).fetchone()
    if row is None:
        return "expired", None
    if row["user_id"] is None:
        return "pending", None
    if db.execute("DELETE FROM device_codes WHERE device_hash=?", (key,)).rowcount != 1:
        return "expired", None  # токен уже забрал параллельный запрос
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO devices(token_hash, user_id, name, created, last_seen) VALUES (?, ?, ?, ?, ?)",
               (_hash(token), row["user_id"], row["name"], now, now))
    return "ok", token


def user_of(db, token):
    """Пользователь по токену устройства или None (нет токена, неверный, отозван, игрок заблокирован: токен мог
    выйти из poll в момент бана, уже после отзыва устройств)."""
    if not token:
        return None
    return db.execute("SELECT u.* FROM devices d JOIN users u ON u.id = d.user_id "
                      "WHERE d.token_hash=? AND d.revoked=0 AND u.banned IS NULL AND u.deleted IS NULL",
                      (_hash(token),)).fetchone()


def revoke(db, token):
    return db.execute("UPDATE devices SET revoked=1 WHERE token_hash=? AND revoked=0", (_hash(token),)).rowcount == 1


def revoke_own(db, device_id, user_id):
    """Отзыв устройства из кабинета: только своё и ещё не отозванное."""
    return db.execute("UPDATE devices SET revoked=1 WHERE rowid=? AND user_id=? AND revoked=0",
                      (device_id, user_id)).rowcount == 1
