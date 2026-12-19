"""SQLite: соединение, схема и миграции. Время везде — целые секунды Unix."""
import sqlite3

# Миграции: номер в PRAGMA user_version = число применённых скриптов.
MIGRATIONS = ["""
CREATE TABLE users (
    id INTEGER PRIMARY KEY, steam_id INTEGER NOT NULL UNIQUE, account_id INTEGER NOT NULL UNIQUE,
    name TEXT, avatar TEXT, created INTEGER NOT NULL, last_seen INTEGER NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL);
CREATE TABLE devices (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT, created INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE nonces (value TEXT PRIMARY KEY, seen INTEGER NOT NULL);
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT,
    state TEXT NOT NULL DEFAULT 'queued', run_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT, created INTEGER NOT NULL, started INTEGER, finished INTEGER);
CREATE UNIQUE INDEX jobs_active ON jobs(kind, key) WHERE state IN ('queued', 'running');
CREATE INDEX jobs_ready ON jobs(state, run_at);
CREATE TABLE events (
    id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, match_id INTEGER, t INTEGER NOT NULL,
    kind TEXT NOT NULL, payload TEXT);
CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);
""", """
CREATE TABLE device_codes (
    device_hash TEXT PRIMARY KEY, user_code TEXT NOT NULL UNIQUE, name TEXT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, expires INTEGER NOT NULL);
""", """
CREATE TABLE votes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, match_id INTEGER NOT NULL,
    exp TEXT NOT NULL, value TEXT NOT NULL, models TEXT, t INTEGER NOT NULL,
    PRIMARY KEY (user_id, match_id, exp));
""", """
ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'player';
ALTER TABLE users ADD COLUMN visibility TEXT NOT NULL DEFAULT 'public';
ALTER TABLE users ADD COLUMN share_token TEXT;
ALTER TABLE users ADD COLUMN lang TEXT NOT NULL DEFAULT 'ru';
ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free';
ALTER TABLE users ADD COLUMN plan_until INTEGER;
ALTER TABLE users ADD COLUMN email TEXT;
ALTER TABLE users ADD COLUMN consent_version TEXT;
ALTER TABLE users ADD COLUMN deleted INTEGER;
CREATE UNIQUE INDEX users_share ON users(share_token) WHERE share_token IS NOT NULL;
CREATE TABLE user_heroes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    hero_id INTEGER NOT NULL, role INTEGER, pos INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'auto',
    PRIMARY KEY (user_id, hero_id));
CREATE TABLE limits (key TEXT PRIMARY KEY, n INTEGER NOT NULL, reset INTEGER NOT NULL);
""", """
CREATE TABLE usage (id INTEGER PRIMARY KEY, user_id INTEGER, day INTEGER NOT NULL,
                    kind TEXT NOT NULL, props TEXT);
CREATE INDEX usage_day ON usage(day, kind);
CREATE TABLE usage_daily (day INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL DEFAULT '',
                          users INTEGER NOT NULL, events INTEGER NOT NULL, PRIMARY KEY (day, kind, key));
""", """
CREATE INDEX IF NOT EXISTS events_account ON events(account_id, kind, t);
CREATE INDEX IF NOT EXISTS jobs_kind_key ON jobs(kind, key);
"""]
# 6: индексы горячих запросов. Без них планировщик (pipeline.schedule) проходил всю events на каждого игрока —
# O(игроки × события): 0,3 с на 100 игроков и 42 с на 1000 каждые 10 минут; status, goal_check и nightly — полный
# проход events/jobs. Замер — reports/review-server.md оркестратора, тест — TestMigration6.


def _add_column(db, table, column, decl):
    """ALTER TABLE … ADD COLUMN, если столбца ещё нет: повтор миграции после сбоя не падает на дубле."""
    if column not in {r[1] for r in db.execute("PRAGMA table_info(%s)" % table)}:
        db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, decl))


def _migration7(db):
    """Бета: сборка героя в пуле, места (users.beta — время получения места) и приглашения. Все, кто вошёл до
    миграции, получают место сразу (время места = время регистрации)."""
    _add_column(db, "user_heroes", "build", "TEXT")
    _add_column(db, "users", "beta", "INTEGER")
    db.execute("CREATE TABLE IF NOT EXISTS invites (code TEXT PRIMARY KEY, created INTEGER NOT NULL, note TEXT, "
               "used_by INTEGER, used_at INTEGER)")
    db.execute("UPDATE users SET beta = created WHERE beta IS NULL")


MIGRATIONS.append(_migration7)  # тест — TestMigration7


def _migration8(db):
    """Мини-CRM /admin: источник регистрации и статус игрока, матчи из снимка, версия и связь клиента, дни
    активности игрока (user_days), заметки администратора, обезличенный счёт гостей (visits живёт ≤ 2 суток,
    дальше только traffic_daily). user_days заполняется из прошлой статистики usage и дня регистрации."""
    _add_column(db, "users", "source", "TEXT")
    _add_column(db, "users", "crm_status", "TEXT NOT NULL DEFAULT 'new'")
    _add_column(db, "users", "matches", "INTEGER")       # матчей в снимке после последнего сбора
    _add_column(db, "users", "new_matches", "INTEGER")   # из них сыгранных после входа
    _add_column(db, "devices", "last_seen", "INTEGER")
    _add_column(db, "devices", "version", "TEXT")
    db.execute("CREATE TABLE IF NOT EXISTS user_days (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
               "day INTEGER NOT NULL, site INTEGER NOT NULL DEFAULT 0, client INTEGER NOT NULL DEFAULT 0, "
               "PRIMARY KEY (user_id, day))")
    db.execute("CREATE INDEX IF NOT EXISTS user_days_day ON user_days(day)")
    db.execute("CREATE TABLE IF NOT EXISTS admin_notes (id INTEGER PRIMARY KEY, "
               "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, t INTEGER NOT NULL, text TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS admin_notes_user ON admin_notes(user_id, t)")
    db.execute("CREATE TABLE IF NOT EXISTS visits (day INTEGER NOT NULL, hash TEXT NOT NULL, section TEXT NOT NULL, "
               "ref TEXT NOT NULL DEFAULT '', utm TEXT NOT NULL DEFAULT '', n INTEGER NOT NULL DEFAULT 1, "
               "PRIMARY KEY (day, hash, section))")
    db.execute("CREATE TABLE IF NOT EXISTS traffic_daily (day INTEGER NOT NULL, kind TEXT NOT NULL, "
               "key TEXT NOT NULL DEFAULT '', visits INTEGER NOT NULL, uniques INTEGER NOT NULL, "
               "PRIMARY KEY (day, kind, key))")
    db.execute("INSERT INTO user_days(user_id, day, site, client) "
               "SELECT user_id, day, MAX(CASE WHEN kind IN ('visit', 'goal_shown') THEN 1 ELSE 0 END), "
               "MAX(CASE WHEN kind IN ('overlay_match', 'client_error', 'client_update') THEN 1 ELSE 0 END) "
               "FROM usage WHERE user_id IN (SELECT id FROM users) GROUP BY user_id, day "
               "ON CONFLICT(user_id, day) DO NOTHING")
    db.execute("INSERT INTO user_days(user_id, day, site) SELECT id, created / 86400, 1 FROM users WHERE 1 = 1 "
               "ON CONFLICT(user_id, day) DO UPDATE SET site=1")


MIGRATIONS.append(_migration8)  # тест — tests/backend/test_crm.py TestMigration8


def _migration9(db):
    """Лист ожидания и блокировка: users.queued — с какого времени игрок в очереди (NULL — с регистрации; у кого
    админ забрал место или кто восстановился без свободного места — в конец), users.banned — время блокировки
    входа администратором (NULL — не заблокирован)."""
    _add_column(db, "users", "queued", "INTEGER")
    _add_column(db, "users", "banned", "INTEGER")


MIGRATIONS.append(_migration9)  # тест — tests/backend/test_quota.py TestMigration9


def _migration10(db):
    """device_codes.addr — ключ лимита адреса (HMAC, IPv6 — /64), чтобы считать ждущие коды на адрес: общий потолок
    один на всех забивался с пары сотен адресов. Живёт, пока жив код (CODE_TTL)."""
    _add_column(db, "device_codes", "addr", "TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS device_codes_addr ON device_codes(addr)")


MIGRATIONS.append(_migration10)  # тест — tests/backend/test_sec_web.py TestMigration10


def _migration11(db):
    """Профиль закрыт по умолчанию (решение владельца 11.12.2026): 'public' всем ставился умолчанием столбца, его
    никто не выбирал, — переводим в 'private'. 'link' выбран игроком сам и остаётся. DEFAULT столбца в SQLite без
    пересборки таблицы не поменять: значение для новых строк задаёт INSERT в app.login (accounts.DEFAULT_VISIBILITY);
    при переезде на PostgreSQL — ALTER COLUMN visibility SET DEFAULT 'private'."""
    db.execute("UPDATE users SET visibility=? WHERE visibility=? AND account_id IS NOT ?",
               ("private", "public", OWNER_PUBLIC_ACCOUNT))


# Владелец оставил свой профиль открытым (11.12.2026): это пример разбора с главной (landing.EXAMPLE).
OWNER_PUBLIC_ACCOUNT = 149662075


MIGRATIONS.append(_migration11)  # тест — tests/backend/test_accounts.py TestMigration11


def connect(path):
    """Новое соединение (одно на поток). Автокоммит: транзакции — явным BEGIN."""
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def migrate(db):
    """Применяет недостающие миграции; повторный запуск ничего не меняет. Номер версии пишется в той же
    транзакции, что и миграция (с проверкой user_version внутри BEGIN IMMEDIATE)."""
    done = db.execute("PRAGMA user_version").fetchone()[0]
    for n, step in enumerate(MIGRATIONS[done:], done + 1):
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] >= n:
                db.execute("ROLLBACK")
                continue
            if callable(step):
                step(db)
            else:
                for stmt in step.split(";"):
                    if stmt.strip():
                        db.execute(stmt)
            db.execute("PRAGMA user_version=%d" % n)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
