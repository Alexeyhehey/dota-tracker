"""Дневной бюджет запросов к OpenDota на весь сервер (сутки UTC). Потолок — tools/beta.json → opendota_day.

Скрипты сбора идут отдельными процессами через server/od_meter.py: тот считает каждую попытку запроса к
api.opendota.com в файл-счётчик (байт на запрос) и не пускает запрос сверх разрешённого (od.OpenDotaLimit — сбор
сохраняет скачанное). После процесса pipeline.run переносит счётчик в kv (`od_used:<день>`).

Приоритеты: у каждого вида задачи свой порог — доля потолка, до которой она ещё запускается. Чем ниже приоритет,
тем раньше задача уходит на следующие сутки и оставляет запас задачам выше:
followup 100 % > первый sync 90 % > плановый sync 75 % > catalog_refresh 50 %.

Доля аккаунта: сборы одного игрока (sync, followup) за сутки тратят не больше account_day_share от opendota_day
(по умолчанию 10 %: первый сбор до MAX_FETCH 150 и проверки после 2–3 игр помещаются в сутки), счёт — kv `od_acc:<день>:<account_id>`. Сверх доли его задачи уходят на следующие сутки, общий
бюджет остаётся остальным игрокам."""
import threading
import time

from . import beta, jobs

DAY = 86400
SHARE = {"followup": 1.0, "first_sync": 0.9, "sync": 0.75, "catalog_refresh": 0.5}
# отложенные задачи начинаются после полуночи UTC в порядке приоритета (claim берёт по run_at)
OFFSET = {"followup": 60, "first_sync": 120, "sync": 300, "catalog_refresh": 600}
REASON = "budget"  # jobs.error отложенной задачи: status() показывает «обновим завтра»
_scope = threading.local()


def cap(conf=None):
    return (conf or beta.settings())["opendota_day"]


def _key(day):
    return "od_used:%d" % day


def _acc_key(day, account_id):
    return "od_acc:%d:%d" % (day, int(account_id))


def account_cap(conf=None):
    """Суточная доля одного аккаунта: account_day_share от opendota_day, не меньше 1 запроса."""
    conf = conf or beta.settings()
    return max(1, int(conf["opendota_day"] * conf["account_day_share"]))


def account_of(kind, key):
    """Чей сбор: account_id для sync и followup (ключ «acc:match:step»), иначе None."""
    try:
        if kind == "sync":
            return int(key)
        if kind == "followup":
            return int(str(key).split(":")[0])
    except ValueError:
        return None
    return None


def _read(db, key):
    row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    try:
        return int(row[0]) if row else 0
    except ValueError:
        return 0


def used_account(db, account_id, now=None):
    """Сколько запросов к OpenDota сделали сборы этого аккаунта за текущие сутки UTC."""
    day = int(now if now is not None else time.time()) // DAY
    return _read(db, _acc_key(day, account_id))


def used(db, now=None):
    """Сколько запросов к OpenDota сделано за текущие сутки UTC."""
    day = int(now if now is not None else time.time()) // DAY
    return _read(db, _key(day))


def add(db, n, now=None, account=None):
    """Прибавляет n запросов к счётчику суток (и к счётчику аккаунта, если account); счётчики прошлых суток
    (кроме вчерашних) удаляются."""
    if n <= 0:
        return
    day = int(now if now is not None else time.time()) // DAY
    keys = [_key(day)] + ([_acc_key(day, account)] if account is not None else [])
    db.execute("BEGIN IMMEDIATE")
    try:
        for key in keys:
            total = _read(db, key) + n
            db.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, str(total)))
        db.execute("DELETE FROM kv WHERE key LIKE 'od\\_used:%' ESCAPE '\\' AND key NOT IN (?, ?)",
                   (_key(day), _key(day - 1)))
        db.execute("DELETE FROM kv WHERE key LIKE 'od\\_acc:%' ESCAPE '\\' AND key NOT LIKE ? AND key NOT LIKE ?",
                   ("od_acc:%d:%%" % day, "od_acc:%d:%%" % (day - 1)))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def priority(db, kind, key):
    """Приоритет задачи для бюджета или None (задача не ходит в OpenDota или не ограничивается)."""
    if kind == "followup":
        return "followup"
    if kind == "catalog_refresh":
        return "catalog_refresh"
    if kind == "sync":
        first = db.execute("SELECT 1 FROM events WHERE account_id=? AND kind='synced' LIMIT 1",
                           (int(key),)).fetchone() is None
        return "first_sync" if first else "sync"
    return None


def ceiling(prio, conf=None):
    """Порог задачи этого приоритета: пока за сутки сделано меньше — задача запускается."""
    return int(cap(conf) * SHARE.get(prio, 1.0))


def next_day(prio, now=None):
    now = int(now if now is not None else time.time())
    return (now // DAY + 1) * DAY + OFFSET.get(prio, 900)


def check(db, kind, key, now=None, conf=None):
    """Перед задачей: бюджет её приоритета исчерпан — jobs.Defer на следующие сутки. Возвращает (порог,
    приоритет) для scope; задача без приоритета — (полный потолок, None)."""
    prio = priority(db, kind, key)
    if prio is None:
        return cap(conf), None
    limit = ceiling(prio, conf)
    if used(db, now) >= limit:
        raise jobs.Defer(next_day(prio, now), REASON)
    account = account_of(kind, key)
    if account is not None and used_account(db, account, now) >= account_cap(conf):
        raise jobs.Defer(next_day(prio, now), REASON)  # игрок выбрал свою долю суток — остальным не мешает
    return limit, prio


def allowance(db, now=None):
    """Сколько запросов ещё можно текущей задаче потока: до её порога и до доли её аккаунта."""
    limit, _prio = current()
    left = max(0, limit - used(db, now))
    account = current_account()
    if account is not None:
        left = min(left, max(0, account_cap() - used_account(db, account, now)))
    return left


class scope:
    """Порог текущей задачи для pipeline.run в этом потоке: with budget.scope(limit, prio): …"""

    def __init__(self, limit, prio=None, account=None):
        self.limit, self.prio, self.account = limit, prio, account

    def __enter__(self):
        self.saved = (getattr(_scope, "value", None), getattr(_scope, "account", None))
        _scope.value, _scope.account = (self.limit, self.prio), self.account
        return self

    def __exit__(self, *exc):
        _scope.value, _scope.account = self.saved


def current():
    """(порог, приоритет) текущей задачи потока; вне задачи — (полный потолок, None)."""
    return getattr(_scope, "value", None) or (cap(), None)


def current_account():
    """Аккаунт, чей сбор идёт в этом потоке (его доля суток), или None."""
    return getattr(_scope, "account", None)


def health(db, now=None):
    """Для /admin/health: сколько запросов сделано за сутки и потолок."""
    return {"budget_used": used(db, now), "budget_day": cap()}
