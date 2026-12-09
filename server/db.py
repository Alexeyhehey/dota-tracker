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


def connect(path):
    """Новое соединение (одно на поток). Автокоммит: транзакции — явным BEGIN."""
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def migrate(db):
    """Применяет недостающие миграции; повторный запуск ничего не меняет."""
    done = db.execute("PRAGMA user_version").fetchone()[0]
    for n, script in enumerate(MIGRATIONS[done:], done + 1):
        db.executescript("BEGIN;" + script + "COMMIT;")
        db.execute(f"PRAGMA user_version={n}")
