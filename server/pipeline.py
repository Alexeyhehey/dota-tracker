"""Конвейер игрока: те же скрипты tracker/, но с каталогом данных и конфигом этого игрока."""
import json
import os
import subprocess
import sys
import time

from . import accounts, backup, jobs, usage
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
AVATAR_PREFIX = "https://avatars.steamstatic.com/"
ANCHOR = ("mmr_anchor", "anchor_time", "mmr_per_game", "mmr_target")


player_dir = accounts.player_dir  # один на весь сервер; имя здесь — для старых вызовов pipeline.player_dir


def matches(cfg, account_id):
    """Матчи из снимка игрока; None — снимка ещё нет."""
    try:
        with open(os.path.join(player_dir(cfg, account_id), "p%d.json" % int(account_id)), encoding="utf-8") as f:
            return json.load(f).get("matches", [])
    except FileNotFoundError:
        return None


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


def write_config(cfg, user, pool=None):
    """config.json игрока: герои и цели из корневого конфига, players — только этот игрок.
    С каталогом героев выбирает collect.py: pool — свой список игрока, без него — топ его героев."""
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        conf = json.load(f)
    own = json.loads(user["config_json"] or "{}")
    player = {"account_id": user["account_id"], "name": user["name"] or "Игрок", "anchor_time": user["created"]}
    player.update({k: own[k] for k in ANCHOR if k in own})
    conf["players"] = [player]
    lang = user["lang"] if "lang" in user.keys() else "ru"
    conf["lang"] = lang if lang in ("ru", "en") else "ru"  # язык разбора ai.py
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


def run(cfg, account_id, script, args=(), timeout=900, keys=False):
    """python tracker/<script> отдельным процессом в каталоге игрока; ключи моделей — только при keys=True."""
    folder = player_dir(cfg, account_id)
    env = {k: os.environ[k] for k in PASS_ENV + (MODEL_KEYS if keys else ()) if os.environ.get(k)}
    env.update(DOTA_DATA=folder, DOTA_CONFIG=os.path.join(folder, "config.json"),
               DOTA_OD_CACHE=os.path.join(cfg.data, "_cache"), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tracker", script), *args], env=env, cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode:
        raise RuntimeError("%s: %s" % (script, (r.stderr or r.stdout).strip()[-400:]))
    return r.stdout


def event(db, account_id, kind, match_id=None, payload=None, now=None):
    db.execute("INSERT INTO events(account_id, match_id, t, kind, payload) VALUES (?, ?, ?, ?, ?)",
               (account_id, match_id, int(now or time.time()), kind, json.dumps(payload)))


def sync(cfg, db, account_id, run=run, *, refetch=None):
    """Сбор матчей игрока и таблиц драфта; новые матчи отмечаются в events, разбор ставится в очередь."""
    user = db.execute("SELECT * FROM users WHERE account_id=?", (account_id,)).fetchone()
    if user is None or user["deleted"]:
        return
    write_config(cfg, user, accounts.manual_pool(db, user["id"]))
    before = matches(cfg, account_id)
    args = ["--refetch", str(refetch)] if refetch is not None else ()
    run(cfg, account_id, "collect.py", args)
    save_profile(cfg, db, account_id)
    accounts.save_auto_pool(cfg, db, account_id)
    run(cfg, account_id, "draft.py", ["build"])
    if before is not None:  # первая синхронизация приносит историю, а не новые матчи
        known = {m["id"] for m in before}
        for m in matches(cfg, account_id) or []:
            if m["id"] not in known:
                event(db, account_id, "match_seen", m["id"], {"ended": m["t"] + (m.get("dur") or 0)})
    event(db, account_id, "synced")
    jobs.enqueue(db, "analyze", str(account_id))
    jobs.enqueue(db, "goal_check", str(account_id))  # цель прошлого матча против нового на том же герое


def analyze(cfg, db, account_id, run=run):
    """Разбор ключом сервиса; без ключей ai.py сам готовит факты для разбора в браузере ключом игрока.

    Сбой провайдера ai.py возвращает ошибкой: сделанное уже сохранено, остальное повторит очередь."""
    run(cfg, account_id, "ai.py", ["--limit", "5", "--fail-on-provider-error"], keys=True)
    event(db, account_id, "analyzed")


def followup(cfg, db, key, run=run):
    """После сигнала о конце матча: сбор сейчас и повторы, пока матча с разобранным реплеем нет в снимке."""
    account_id, match_id, step = (int(x) for x in key.split(":"))
    sync(cfg, db, account_id, run, refetch=match_id)
    m = next((m for m in matches(cfg, account_id) or [] if m["id"] == match_id), None)
    if (m is None or not m.get("parsed")) and step + 1 < len(FOLLOWUP):
        jobs.enqueue(db, "followup", "%d:%d:%d" % (account_id, match_id, step + 1), delay=FOLLOWUP[step + 1])


def match_ended(db, account_id, match_id):
    """Планирует первую проверку через две минуты. Повтор сигнала сохраняет текущую цепочку."""
    prefix = "%d:%d:" % (account_id, match_id)
    db.execute("BEGIN IMMEDIATE")
    try:
        latest = db.execute(
            "SELECT id, state FROM jobs WHERE kind='followup' AND key GLOB ? ORDER BY id DESC LIMIT 1",
            (prefix + "*",),
        ).fetchone()
        if latest is None or latest["state"] == "failed":
            task_id = jobs.enqueue(db, "followup", prefix + "0", delay=FOLLOWUP[0])
        else:
            task_id = latest["id"]
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return task_id


def run_catalog(cfg, timeout=3600):
    """python tools/catalog.py build отдельным процессом: каталог героев в <data>/_catalog."""
    env = {k: os.environ[k] for k in PASS_ENV if os.environ.get(k)}
    env.update(DOTA_OD_CACHE=os.path.join(cfg.data, "_cache"), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "catalog.py"), "build",
                        "--root", os.path.join(cfg.data, "_catalog")], env=env, cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode:
        raise RuntimeError("catalog.py: %s" % (r.stderr or r.stdout).strip()[-400:])
    return r.stdout


def handlers(cfg, run=run, run_catalog=run_catalog):
    """Обработчики для jobs.worker; у каждой задачи своё соединение с базой."""
    def wrap(fn, arg):
        def handler(job):
            db = dbm.connect(cfg.db)
            try:
                fn(cfg, db, arg(job["key"]), run)
            finally:
                db.close()
        return handler
    return {"sync": wrap(sync, int), "analyze": wrap(analyze, int), "followup": wrap(followup, str),
            "catalog_refresh": lambda job: run_catalog(cfg),
            "export": wrap(accounts.export, int), "purge": wrap(accounts.purge, int),
            "goal_check": wrap(usage.goal_check, int), "usage_rollup": wrap(usage.rollup, str),
            "backup": wrap(backup.make, str)}


def schedule(db, now=None, cfg=None):
    """Ставит sync игрокам, которые заходили за 7 дней и не собирались 3 часа; возвращает их число.
    С cfg ещё ставит catalog_refresh, если каталога нет или ему больше 7 дней, чистит старые выгрузки и
    done-задачи старше 7 дней и ставит purge удалениям, у которых вышел срок."""
    now = int(now or time.time())
    rows = db.execute(
        "SELECT account_id FROM users u WHERE last_seen > ? AND deleted IS NULL AND NOT EXISTS (SELECT 1 FROM events e "
        "WHERE e.account_id = u.account_id AND e.kind = 'synced' AND e.t > ?)", (now - ACTIVE, now - SYNC_EVERY))
    ids = [r[0] for r in rows]
    for account_id in ids:
        jobs.enqueue(db, "sync", str(account_id), now=now)
    if cfg is not None:
        accounts.cleanup(cfg, db, now)
        jobs.prune(db, now)
        try:
            with open(os.path.join(cfg.data, "_catalog", "current.json"), encoding="utf-8") as f:
                age = now - int(json.load(f)["built"])
        except (OSError, ValueError, KeyError, TypeError):
            age = None
        if age is None or age > CATALOG_EVERY:
            jobs.enqueue(db, "catalog_refresh", "weekly", now=now)
    return len(ids)
