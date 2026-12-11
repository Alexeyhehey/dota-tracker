"""Потолки одного аккаунта, которые берегут общий бюджет OpenDota (аудит 11.12.2026, находки 1 и 2).

- match_end: MATCH_END_PER_HOUR сигналов в час на аккаунт (не на устройство), цепочка followup у аккаунта одна
  (pipeline.match_ended).
- Устройств у аккаунта не больше MAX_DEVICES: новое привязанное вытесняет самое старое.
- Ручные сборы (PUT /api/me/heroes и /api/sync): второй не ставится, пока у игрока есть сбор в очереди (sync или
  followup); всего не больше MANUAL_PER_DAY в сутки.
- Суточная доля аккаунта в бюджете OpenDota — budget.account_cap (account_day_share в tools/beta.json)."""
MATCH_END_PER_HOUR = 10
MAX_DEVICES = 5
MANUAL_PER_DAY = 30


def match_end_key(account_id):
    return "match_end:%d" % int(account_id)


def sync_pending(db, account_id):
    """Есть ли у игрока сбор в очереди или в работе: sync или звено цепочки followup."""
    return db.execute("SELECT 1 FROM jobs WHERE state IN ('queued', 'running') AND ((kind='sync' AND key=?) "
                      "OR (kind='followup' AND key GLOB ?)) LIMIT 1",
                      (str(int(account_id)), "%d:*" % int(account_id))).fetchone() is not None


def manual_key(account_id):
    return "sync_day:%d" % int(account_id)


def trim_devices(db, token_hash):
    """После выдачи токена: у владельца этого устройства остаются MAX_DEVICES самых новых, старые отзываются."""
    row = db.execute("SELECT user_id FROM devices WHERE token_hash=?", (token_hash,)).fetchone()
    if row is None:
        return 0
    return db.execute("UPDATE devices SET revoked=1 WHERE user_id=? AND revoked=0 AND rowid NOT IN ("
                      "SELECT rowid FROM devices WHERE user_id=? AND revoked=0 ORDER BY created DESC, rowid DESC "
                      "LIMIT ?)", (row["user_id"], row["user_id"], MAX_DEVICES)).rowcount
