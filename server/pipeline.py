"""Конвейер игрока: те же скрипты tracker/, но с каталогом данных и конфигом этого игрока."""
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time

from . import accounts, backup, beta, budget, crm, jobs, usage
from . import db as dbm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_KEYS = ("GROQ_API_KEY", "GEMINI_API_KEY")
# Дочернему процессу достаётся только это из окружения сервера: никаких токенов и ключей по умолчанию.
PASS_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "HTTPS_PROXY", "HTTP_PROXY",
            "NO_PROXY", "SSL_CERT_FILE")
FOLLOWUP = (120, 300, 600, 1200, 2700)  # повторы после сигнала о конце матча, секунды
SYNC_EVERY = 3 * 3600
ACTIVE = 7 * 86400
CATALOG_EVERY = 7 * 86400
CATALOG_FORMAT = 2  # = tools/catalog.FORMAT: каталог старого формата пересобирается сразу, не дожидаясь недели
AVATAR_PREFIX = "https://avatars.steamstatic.com/"
ANCHOR = ("mmr_anchor", "anchor_time", "mmr_per_game", "mmr_target")
FIRST_FETCH = 60  # первый sync нового игрока качает подробности не больше стольких матчей (config.json → max_fetch)
EVENTS_KEEP = 90 * 86400  # synced/analyzed старше — удаляются ночью (последнее событие игрока остаётся)
METER = os.path.join(ROOT, "server", "od_meter.py")
OD_COOLDOWN = "od-cooldown.json"  # = tracker/od.COOLDOWN_FILE: пауза после упрямого 429, {"until": unix, ...}
PAUSE_MARGIN = 30  # задача после паузы OpenDota встаёт в очередь чуть позже её конца


player_dir = accounts.player_dir  # один на весь сервер; имя здесь — для старых вызовов pipeline.player_dir


def matches(cfg, account_id):
    """Матчи из снимка игрока; None — снимка ещё нет."""
    try:
        with open(os.path.join(player_dir(cfg, account_id), "p%d.json" % int(account_id)), encoding="utf-8") as f:
            return json.load(f).get("matches", [])
    except FileNotFoundError:
        return None


def snapshot(cfg, account_id):
    """Снимок игрока p<id>.json целиком или None (нет или битый)."""
    try:
        with open(os.path.join(player_dir(cfg, account_id), "p%d.json" % int(account_id)), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_profile(cfg, db, account_id):
    """Имя и аватар из снимка игрока (ключ profile) в users; аватар — только со Steam CDN, имя до 60 символов."""
    try:
        with open(os.path.join(player_dir(cfg, account_id), "p%d.json" % int(account_id)), encoding="utf-8") as f:
            prof = json.load(f).get("profile")
    except FileNotFoundError:
        return
    if not isinstance(prof, dict):
        return
    name, avatar = prof.get("name"), prof.get("avatar")
    name = name.strip()[:60] if isinstance(name, str) else ""
    avatar = avatar if isinstance(avatar, str) and avatar.startswith(AVATAR_PREFIX) else ""
    if name:
        db.execute("UPDATE users SET name=? WHERE account_id=?", (name, account_id))
    db.execute("UPDATE users SET avatar=? WHERE account_id=?", (avatar or None, account_id))


def write_config(cfg, user, pool=None, first=False):
    """config.json игрока: герои и цели из корневого конфига, players — только этот игрок.
    С каталогом героев выбирает collect.py: pool — свой список игрока, без него — топ его героев.
    first — первый сбор нового игрока: max_fetch ограничивает докачку подробностей (бюджет OpenDota)."""
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        conf = json.load(f)
    own = json.loads(user["config_json"] or "{}")
    player = {"account_id": user["account_id"], "name": user["name"] or "Игрок", "anchor_time": user["created"]}
    player.update({k: own[k] for k in ANCHOR if k in own})
    conf["players"] = [player]
    lang = user["lang"] if "lang" in user.keys() else "ru"
    conf["lang"] = lang if lang in ("ru", "en") else "ru"  # язык разбора ai.py
    if first:
        conf["max_fetch"] = FIRST_FETCH
    root = os.path.join(cfg.data, "_catalog")
    if os.path.exists(os.path.join(root, "current.json")):  # героев и эталоны collect.py берёт из каталога
        conf["heroes"] = {}
        conf["catalog"] = root
        if pool:
            conf["pool"] = pool
    folder = player_dir(cfg, user["account_id"])
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "config.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(conf, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    return path


def drop(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def take_count(path):
    """Счёт файла od_meter (байт на запрос) и удаление файла; размер берётся отдельно от удаления, чтобы сбой
    unlink не обнулял счёт (файл тогда досчитает orphan_counts при следующем старте)."""
    try:
        n = os.path.getsize(path)
    except OSError:
        return 0
    try:
        os.unlink(path)
    except OSError:
        return 0  # остался на диске — его посчитает orphan_counts, дважды не считаем
    return n


def orphan_counts(cfg, db):
    """На старте сервера: файлы-счётчики od-count-*, оставшиеся от убитого посреди задачи процесса, досчитываются
    в бюджет текущих суток. Пока сервер не запустил рабочий поток, своих живых счётчиков нет."""
    cache = os.path.join(cfg.data, "_cache")
    try:
        names = [n for n in os.listdir(cache) if n.startswith("od-count-")]
    except OSError:
        return 0
    total = 0
    for name in names:
        path = os.path.join(cache, name)
        if name.endswith(".limit"):
            drop(path)
        else:
            total += take_count(path)
    budget.add(db, total)
    return total


def spawn(cfg, path, args, env, timeout):
    """Скрипт отдельным процессом через od_meter: запросы к OpenDota считаются в бюджет суток, сверх порога
    текущей задачи (budget.scope) не уходят. Сбой на исчерпанном пороге — jobs.Defer на следующие сутки."""
    cache = os.path.join(cfg.data, "_cache")
    os.makedirs(cache, exist_ok=True)
    count = os.path.join(cache, "od-count-%d-%s" % (os.getpid(), secrets.token_hex(4)))
    _limit, prio = budget.current()
    account = budget.current_account()  # чей сбор: запросы идут и в его долю суток
    db = dbm.connect(cfg.db)
    try:
        allow = budget.allowance(db)
        env = dict(env, DT_OD_COUNT=count, DT_OD_ALLOW=str(allow), DOTA_OD_CACHE=cache)
        try:
            r = subprocess.run([sys.executable, METER, path, *args], env=env, cwd=ROOT, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout)
        finally:
            budget.add(db, take_count(count), account=account)
        refused = os.path.exists(count + ".limit")
        drop(count + ".limit")
    finally:
        db.close()
    if r.returncode:
        if refused and prio is not None:  # упал на бюджете (признак od_meter), а не на чём-то ещё
            raise jobs.Defer(budget.next_day(prio), budget.REASON)
        until = od_pause(cache)
        if until and "OpenDota" in (r.stderr or "") + (r.stdout or ""):
            # 429 и пауза OpenDota — не сбой скрипта: задача ждёт конца паузы без попытки очереди (раньше пять
            # таких «попыток» за час переводили catalog_refresh в failed); сделанное скрипт сохранил сам
            raise jobs.Defer(until + PAUSE_MARGIN, "пауза OpenDota до %s UTC"
                             % time.strftime("%d.%m %H:%M", time.gmtime(until)))
        raise RuntimeError("%s: %s" % (os.path.basename(path), (r.stderr or r.stdout).strip()[-400:]))
    return r.stdout


def od_pause(cache, now=None):
    """Конец идущей паузы OpenDota по файлу tracker/od в кэше сервера; паузы нет или файл битый — None."""
    try:
        with open(os.path.join(cache, OD_COOLDOWN), encoding="utf-8") as f:
            until = float(json.load(f).get("until") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return int(until) if until > (now if now is not None else time.time()) else None


def run(cfg, account_id, script, args=(), timeout=900, keys=False):
    """python tracker/<script> отдельным процессом в каталоге игрока; ключи моделей — только при keys=True."""
    folder = player_dir(cfg, account_id)
    env = {k: os.environ[k] for k in PASS_ENV + (MODEL_KEYS if keys else ()) if os.environ.get(k)}
    env.update(DOTA_DATA=folder, DOTA_CONFIG=os.path.join(folder, "config.json"), PYTHONIOENCODING="utf-8")
    return spawn(cfg, os.path.join(ROOT, "tracker", script), args, env, timeout)


def event(db, account_id, kind, match_id=None, payload=None, now=None):
    db.execute("INSERT INTO events(account_id, match_id, t, kind, payload) VALUES (?, ?, ?, ?, ?)",
               (account_id, match_id, int(now or time.time()), kind, json.dumps(payload)))


def sync(cfg, db, account_id, run=run, *, refetch=None):
    """Сбор матчей игрока и таблиц драфта; новые матчи отмечаются в events, разбор ставится в очередь."""
    user = db.execute("SELECT * FROM users WHERE account_id=?", (account_id,)).fetchone()
    if not beta.can_sync(user):  # нет места в бете, нет согласия или аккаунт удаляется — OpenDota не трогаем
        return
    first = db.execute("SELECT 1 FROM events WHERE account_id=? AND kind='synced' LIMIT 1",
                       (account_id,)).fetchone() is None
    write_config(cfg, user, accounts.manual_pool(db, user["id"]), first=first)
    before = matches(cfg, account_id)
    args = ["--refetch", str(refetch)] if refetch is not None else ()
    try:
        run(cfg, account_id, "collect.py", args)
    finally:
        # новые матчи отмечаются сразу после collect, даже если он упал (бюджет, лимит OpenDota): скачанное уже в
        # снимке, и при следующем сборе оно было бы «старым» — match_seen для него терялся бы
        if before is not None:  # первая синхронизация приносит историю, а не новые матчи
            known = {m["id"] for m in before}
            for m in matches(cfg, account_id) or []:
                if m["id"] not in known:
                    event(db, account_id, "match_seen", m["id"], {"ended": m["t"] + (m.get("dur") or 0)})
    save_profile(cfg, db, account_id)
    crm.save_match_counts(db, account_id, matches(cfg, account_id))  # матчи для /admin без чтения снимков
    accounts.save_auto_pool(cfg, db, account_id)
    run(cfg, account_id, "draft.py", ["build"])
    event(db, account_id, "synced")
    jobs.enqueue(db, "analyze", str(account_id))
    jobs.enqueue(db, "goal_check", str(account_id))  # цель прошлого матча против нового на том же герое


def analyze(cfg, db, account_id, run=run):
    """Разбор ключом сервиса; без ключей ai.py сам готовит факты для разбора в браузере ключом игрока.

    Сбой провайдера ai.py возвращает ошибкой: сделанное уже сохранено, остальное повторит очередь."""
    run(cfg, account_id, "ai.py", ["--limit", "5", "--fail-on-provider-error"], keys=True)
    event(db, account_id, "analyzed")


def followup(cfg, db, key, run=run):
    """После сигнала о конце матча: сбор сейчас и повторы, пока матча с разобранным реплеем нет в снимке.

    Пока шёл сбор, игрок мог закончить следующую катку: match_ended тогда уже поставил цепочку нового матча, и
    эта цепочка не продолжается — у аккаунта одна цепочка, а её сбор приносит и этот матч."""
    account_id, match_id, step = (int(x) for x in key.split(":"))
    sync(cfg, db, account_id, run, refetch=match_id)
    m = next((m for m in matches(cfg, account_id) or [] if m["id"] == match_id), None)
    if (m is None or not m.get("parsed")) and step + 1 < len(FOLLOWUP):
        db.execute("BEGIN IMMEDIATE")  # проверка и постановка — одним шагом против параллельного match_ended
        try:
            newer = db.execute(
                "SELECT 1 FROM jobs WHERE kind='followup' AND state='queued' AND key GLOB ? AND key NOT GLOB ? "
                "LIMIT 1", ("%d:*" % account_id, "%d:%d:*" % (account_id, match_id))).fetchone()
            if newer is None:
                jobs.enqueue(db, "followup", "%d:%d:%d" % (account_id, match_id, step + 1), delay=FOLLOWUP[step + 1])
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


def match_ended(db, account_id, match_id):
    """Планирует первую проверку через две минуты. Цепочка у аккаунта одна: повтор сигнала того же матча её не
    размножает, а сигнал более нового матча заменяет ждущую цепочку цепочкой нового (свежая катка важнее; её сбор
    приносит и прошлую, а лимит 10 сигналов в час на аккаунт держит подделку). Идущий шаг старой цепочки
    дорабатывает, но следующего не ставит (followup). Цепочка этого же матча уже отработала — повтор её не
    перезапускает (после failed — заново)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        prefix = "%d:%d:" % (account_id, match_id)
        active = db.execute(
            "SELECT id, key, state FROM jobs WHERE kind='followup' AND key GLOB ? AND state IN ('queued', 'running') "
            "ORDER BY id DESC LIMIT 1", ("%d:*" % int(account_id),)).fetchone()
        last = active or db.execute("SELECT id, key, state FROM jobs WHERE kind='followup' AND key GLOB ? "
                                    "ORDER BY id DESC LIMIT 1", ("%d:*" % int(account_id),)).fetchone()
        if last is not None and int(last["key"].split(":")[1]) >= int(match_id) and last["state"] != "failed":
            task_id = last["id"]  # тот же матч (идёт или отработал) или запоздавший сигнал старого: номера растут
        else:
            if active is not None and active["state"] == "queued":  # ждущая цепочка другого матча уступает место
                db.execute("DELETE FROM jobs WHERE id=? AND state='queued'", (active["id"],))
            task_id = jobs.enqueue(db, "followup", prefix + "0", delay=FOLLOWUP[0])
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return task_id


def authored_digest(directory=os.path.join(ROOT, "catalog", "authored")):
    """Отпечаток авторских частей каталога — тот же расчёт, что tools/catalog.authored_digest (тест сверяет)."""
    h = hashlib.sha256()
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if name.endswith(".json"):
                with open(os.path.join(directory, name), "rb") as f:
                    h.update(name.encode("utf-8") + b"\0" + f.read() + b"\0")
    return h.hexdigest()[:16]


def run_catalog(cfg, timeout=3600):
    """python tools/catalog.py build отдельным процессом: каталог героев в <data>/_catalog."""
    env = {k: os.environ[k] for k in PASS_ENV if os.environ.get(k)}
    env.update(PYTHONIOENCODING="utf-8")
    return spawn(cfg, os.path.join(ROOT, "tools", "catalog.py"),
                 ["build", "--root", os.path.join(cfg.data, "_catalog")], env, timeout)


def prune_events(cfg, db, key=None, run=None, now=None):
    """Ночная задача events_prune: synced и analyzed старше 90 дней удаляются, но последнее событие каждого вида
    у игрока остаётся (по нему планировщик и status судят о сборе). /admin смотрит 12 недель — их это не задевает."""
    now = int(now if now is not None else time.time())
    db.execute("DELETE FROM events WHERE kind IN ('synced', 'analyzed') AND t < ? AND id NOT IN ("
               "SELECT MAX(id) FROM events WHERE kind IN ('synced', 'analyzed') GROUP BY account_id, kind)",
               (now - EVENTS_KEEP,))


def handlers(cfg, run=run, run_catalog=run_catalog):
    """Обработчики для jobs.worker; у каждой задачи своё соединение с базой."""
    def wrap(fn, arg, kind=None):
        def handler(job):
            db = dbm.connect(cfg.db)
            try:
                # порог задачи по приоритету (sync, followup); исчерпан — jobs.Defer на следующие сутки
                with budget.scope(*budget.check(db, kind, job["key"]), account=budget.account_of(kind, job["key"])):
                    fn(cfg, db, arg(job["key"]), run)
            finally:
                db.close()
        return handler

    def catalog(job):
        limits = (budget.cap(), None)
        if getattr(cfg, "db", None):  # заглушки cfg в тестах каталога — без базы и без бюджета
            db = dbm.connect(cfg.db)
            try:
                limits = budget.check(db, "catalog_refresh", job["key"])
            finally:
                db.close()
        with budget.scope(*limits):
            run_catalog(cfg)

    return {"sync": wrap(sync, int, "sync"), "analyze": wrap(analyze, int),
            "followup": wrap(followup, str, "followup"),
            "catalog_refresh": catalog, "events_prune": wrap(prune_events, str),
            "export": wrap(accounts.export, int), "purge": wrap(accounts.purge, int),
            "goal_check": wrap(usage.goal_check, int), "usage_rollup": wrap(usage.rollup, str),
            "backup": wrap(backup.make, str)}


def schedule(db, now=None, cfg=None):
    """Ставит sync игрокам, которые заходили за 7 дней и не собирались 3 часа; возвращает их число.
    С cfg ещё ставит catalog_refresh, если каталога нет, ему больше 7 дней или изменились авторские тексты, чистит старые выгрузки и
    done-задачи старше 7 дней и ставит purge удалениям, у которых вышел срок."""
    now = int(now or time.time())
    beta.fill(db, now)  # освободившиеся места — первым в листе ожидания, даже если они не заходят на сайт
    rows = db.execute(
        "SELECT account_id FROM users u WHERE last_seen > ? AND deleted IS NULL AND beta IS NOT NULL "
        "AND consent_version IS NOT NULL AND NOT EXISTS (SELECT 1 FROM events e "
        "WHERE e.account_id = u.account_id AND e.kind = 'synced' AND e.t > ?)", (now - ACTIVE, now - SYNC_EVERY))
    ids = [r[0] for r in rows]
    for account_id in ids:
        jobs.enqueue(db, "sync", str(account_id), now=now)
    if cfg is not None:
        accounts.cleanup(cfg, db, now)
        jobs.prune(db, now)
        try:
            with open(os.path.join(cfg.data, "_catalog", "current.json"), encoding="utf-8") as f:
                current = json.load(f)
            age = now - int(current["built"])
            # одобренные тексты героев изменились (или каталог собран до этой отметки) — пересборка сразу
            stale = int(current.get("format") or 1) < CATALOG_FORMAT or current.get("authored") != authored_digest()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            age, stale = None, False
        if age is None or age > CATALOG_EVERY or stale:
            jobs.enqueue(db, "catalog_refresh", "weekly", now=now)
    return len(ids)
