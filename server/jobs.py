"""Очередь задач в SQLite: постановка без дублей, захват, повтор с задержкой, рабочий поток."""
import json
import sqlite3
import time

from . import db as dbm

RETRY = (60, 300, 1800)  # задержки повторов, секунды; дальше — последняя
MAX_ATTEMPTS = 5
STUCK = 15 * 60
KEEP_DONE = 7 * 86400


class Defer(Exception):
    """Обработчик откладывает задачу без попытки: снова queued с run_at, attempts не растёт (бюджет OpenDota)."""

    def __init__(self, run_at, reason):
        super().__init__(reason)
        self.run_at, self.reason = int(run_at), reason


def defer(db, job, run_at, reason):
    db.execute("UPDATE jobs SET state='queued', run_at=?, error=? WHERE id=?", (int(run_at), reason, job["id"]))


def enqueue(db, kind, key, payload=None, delay=0, now=None):
    """Ставит задачу; активная (queued/running) с тем же (kind, key) уже есть — возвращает её id."""
    now = int(now if now is not None else time.time())
    for _ in range(3):
        cur = db.execute(
            "INSERT INTO jobs(kind, key, payload, run_at, created) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(kind, key) WHERE state IN ('queued', 'running') DO NOTHING",
            (kind, key, json.dumps(payload), now + delay, now))
        if cur.rowcount:
            return cur.lastrowid
        row = db.execute("SELECT id FROM jobs WHERE kind=? AND key=? AND state IN ('queued', 'running')",
                         (kind, key)).fetchone()
        if row:
            return row[0]
    raise RuntimeError("не удалось поставить задачу %s:%s" % (kind, key))


def claim(db, now=None):
    """Атомарно берёт самую раннюю готовую задачу и помечает running; нет задач — None."""
    now = int(now if now is not None else time.time())
    db.execute("BEGIN IMMEDIATE")
    try:
        job = db.execute("SELECT * FROM jobs WHERE state='queued' AND run_at <= ? ORDER BY run_at, id LIMIT 1",
                         (now,)).fetchone()
        if job:
            db.execute("UPDATE jobs SET state='running', started=? WHERE id=?", (now, job["id"]))
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return job


def finish(db, job, error=None, now=None):
    """Успех -> done; ошибка -> повтор через 1, 5, 30 минут, после 5 попыток failed."""
    now = int(now if now is not None else time.time())
    if error is None:
        db.execute("UPDATE jobs SET state='done', finished=? WHERE id=?", (now, job["id"]))
        return
    attempts = job["attempts"] + 1
    if attempts >= MAX_ATTEMPTS:
        db.execute("UPDATE jobs SET state='failed', attempts=?, error=?, finished=? WHERE id=?",
                   (attempts, str(error)[:500], now, job["id"]))
    else:
        db.execute("UPDATE jobs SET state='queued', attempts=?, error=?, run_at=? WHERE id=?",
                   (attempts, str(error)[:500], now + RETRY[min(attempts, len(RETRY)) - 1], job["id"]))


def cleanup(db, now=None, stuck=STUCK):
    """Зависшие running возвращает в очередь, старые done удаляет."""
    now = int(now if now is not None else time.time())
    db.execute("UPDATE jobs SET state='queued' WHERE state='running' AND started <= ?", (now - stuck,))
    prune(db, now)


def prune(db, now=None):
    """Удаляет done старше KEEP_DONE; running, queued и failed не трогает. Зовётся и планировщиком: на живом
    сервере running не бывает «зависшим» (рабочий поток один, sync может идти дольше STUCK), а без этого done
    копились до перезапуска (3 задачи на каждый sync)."""
    now = int(now if now is not None else time.time())
    db.execute("DELETE FROM jobs WHERE state='done' AND finished < ?", (now - KEEP_DONE,))


def worker(db_path, handlers, stop):
    """Цикл единственного рабочего потока: handlers — {kind: функция(job)}; stop — threading.Event."""
    db = dbm.connect(db_path)
    try:
        cleanup(db, stuck=0)  # поток один: всё, что на старте числится running, осталось от прошлого запуска
        while not stop.is_set():
            try:
                job = claim(db)
            except sqlite3.OperationalError:
                stop.wait(1)
                continue
            if not job:
                stop.wait(1)
                continue
            try:
                handler = handlers.get(job["kind"])
                if handler is None:
                    raise LookupError("нет обработчика")
                handler(job)
            except Defer as d:
                try:
                    defer(db, job, d.run_at, d.reason)
                except sqlite3.OperationalError:
                    stop.wait(1)
            except Exception as e:  # noqa: BLE001 — обработчик не должен ронять поток
                try:
                    finish(db, job, error=f"{type(e).__name__}: {e}")
                except sqlite3.OperationalError:
                    stop.wait(1)
            else:
                try:
                    finish(db, job)
                except sqlite3.OperationalError:
                    stop.wait(1)
    finally:
        db.close()
