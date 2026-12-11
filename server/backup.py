"""Ночная резервная копия в <DT_DATA>/../backups, бережно к диску (на бесплатной площадке весь диск 1 ГБ):
копия базы (VACUUM INTO) — каждую ночь, хранятся 7; tar.gz папок игроков — раз в неделю, хранятся 2.
Перед записью считается место: после копии должно остаться не меньше DT_BACKUP_MIN_FREE_MB свободного, а папка
копий — не больше DT_BACKUP_MAX_MB. Не влезает — удаляются старейшие копии сверх минимума (1 база + 1 архив);
и так не влезает — копия пропускается, причина пишется в kv (видна на /admin) и в журнал сервера."""
import calendar
import json
import os
import re
import shutil
import sqlite3
import tarfile
import time

KEEP = {"db": 7, "tar.gz": 2}
TAR_EVERY = 7 * 86400
MB = 1024 * 1024
TAR_RATIO = 0.3     # оценка сжатия JSON игроков в tar.gz, пока прошлого архива нет (на деле в 5–8 раз)
TAR_MARGIN = 1.2    # прошлый архив + 20 % на рост данных
STAMP = re.compile(r"^dota-(\d{8}-\d{6})\.(db|tar\.gz)$")


def folder(cfg):
    return os.path.join(os.path.dirname(os.path.abspath(cfg.data)), "backups")


def limits(env=os.environ):
    """(минимум свободного, максимум папки копий) в байтах из DT_BACKUP_MIN_FREE_MB и DT_BACKUP_MAX_MB."""
    def mb(name, default):
        try:
            return max(0, int(env.get(name, default))) * MB
        except ValueError:
            return default * MB
    return mb("DT_BACKUP_MIN_FREE_MB", 200), mb("DT_BACKUP_MAX_MB", 300)


def copies(out, ext):
    """Имена копий вида ext от старых к новым."""
    return sorted(n for n in os.listdir(out) if STAMP.match(n) and STAMP.match(n).group(2) == ext)


def _size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def _remove(out, name):
    try:
        os.unlink(os.path.join(out, name))
    except OSError:
        pass


def player_dirs(cfg):
    if not os.path.isdir(cfg.data):
        return []
    return [os.path.join(cfg.data, n) for n in sorted(os.listdir(cfg.data))
            if n.isdigit() and os.path.isdir(os.path.join(cfg.data, n))]


def make_room(out, ext, need, min_free, max_bytes, disk_usage=shutil.disk_usage):
    """Освобождает место под новую копию вида ext размером need. Сначала — ротация (новая займёт одно место из
    KEEP), потом старейшие сверх минимума (1 база + 1 архив). True — влезает."""
    for name in copies(out, ext)[:-(KEEP[ext] - 1) or None]:
        _remove(out, name)

    def fits():
        return disk_usage(out).free - need >= min_free and _size(out) + need <= max_bytes
    while not fits():
        spare = [n for e in ("db", "tar.gz") for n in copies(out, e)[:-1]]
        if not spare:
            return False
        _remove(out, min(spare, key=lambda n: (STAMP.match(n).group(1), n)))
    return True


def clean_tmp(out):
    """Недописанные копии (сбой посреди записи, перезапуск) удаляются: иначе их не видит ротация, а место они
    занимают и могут навсегда вытолкнуть папку за предел."""
    for name in os.listdir(out):
        # спутники SQLite (-journal, -wal, -shm) убитой посреди очистки копии держат те же страницы
        if name.endswith(".tmp") or ".tmp-" in name:
            _remove(out, name)


def tar_estimate(out, dirs):
    """Сколько места займёт новый архив: прошлый архив с запасом, а без него — доля несжатого."""
    tars = copies(out, "tar.gz")
    if tars:
        return int(os.path.getsize(os.path.join(out, tars[-1])) * TAR_MARGIN)
    return int(sum(_size(d) for d in dirs) * TAR_RATIO)


def _write(tmp, path, fn):
    """fn(tmp) пишет копию во временный файл; сбой стирает его и пробрасывает ошибку, успех — переименовывает."""
    try:
        fn(tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def tar_due(out, now):
    """Архив игроков нужен раз в неделю: свежего (моложе TAR_EVERY без часа запаса) нет."""
    tars = copies(out, "tar.gz")
    if not tars:
        return True
    last = calendar.timegm(time.strptime(STAMP.match(tars[-1]).group(1), "%Y%m%d-%H%M%S"))
    return now - last >= TAR_EVERY - 3600


def make(cfg, db=None, key=None, run=None, now=None, env=os.environ, disk_usage=shutil.disk_usage):
    """Задача backup. Возвращает итог {"db": путь|None, "tar": путь|None, "skipped": [причины]}; он же пишется в
    kv backup_status. Сбой записи — исключение: очередь повторит, сервер работает дальше."""
    now = int(now if now is not None else time.time())
    out = folder(cfg)
    os.makedirs(out, exist_ok=True)
    clean_tmp(out)
    min_free, max_bytes = limits(env)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    status = {"t": now, "db": None, "tar": None, "skipped": []}

    def skip(what, need):
        status["skipped"].append("%s пропущен: нужно %.0f МБ, свободно %.0f МБ, папка копий %.0f МБ (пределы: "
                                 "свободно не меньше %d МБ, папка не больше %d МБ)" % (what, need / MB, disk_usage(out).free / MB,
                                                                     _size(out) / MB, min_free // MB, max_bytes // MB))

    need = sum(_size(p) for p in (cfg.db, cfg.db + "-wal") if os.path.exists(p))
    if make_room(out, "db", need, min_free, max_bytes, disk_usage):
        path = os.path.join(out, "dota-%s.db" % stamp)
        if os.path.exists(path):
            os.unlink(path)

        def vacuum(tmp):
            src = sqlite3.connect(cfg.db, timeout=30)
            try:
                src.execute("VACUUM INTO ?", (tmp,))
            finally:
                src.close()
            # суточные ключи гостей живут ≤ 48 ч (политика) — в копию на 7 дней они не идут; secure_delete затирает
            # освобождённые страницы. Без журнала и без VACUUM: копия временная, а журнал отката хранил бы
            # стираемое рядом с ней и вместе с VACUUM утраивал место на диске
            copy = sqlite3.connect(tmp, isolation_level=None)
            try:
                copy.execute("PRAGMA journal_mode=OFF")
                copy.execute("PRAGMA secure_delete=ON")
                if copy.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='visits'").fetchone():
                    copy.execute("DELETE FROM visits")
                copy.execute("DELETE FROM kv WHERE key='visit_salt'")
                # ключи лимитов по адресу (HMAC) живут до конца окна, коды устройств — 10 мин: в копию на 7 дней не идут
                for table in ("limits", "device_codes"):
                    if copy.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                        copy.execute("DELETE FROM " + table)  # имя из константы выше
            finally:
                copy.close()
        _write(path + ".tmp", path, vacuum)
        status["db"] = path
    else:
        skip("копия базы", need)
    if tar_due(out, now):
        dirs = player_dirs(cfg)
        need = tar_estimate(out, dirs)
        if make_room(out, "tar.gz", need, min_free, max_bytes, disk_usage):
            path = os.path.join(out, "dota-%s.tar.gz" % stamp)

            def pack(tmp):
                with tarfile.open(tmp, "w:gz") as tar:
                    for d in dirs:
                        tar.add(d, arcname=os.path.basename(d))
            _write(path + ".tmp", path, pack)
            # оценка могла ошибиться: проверяем по факту, не влез — удаляем новый архив, прежний остаётся
            if disk_usage(out).free < min_free or _size(out) > max_bytes:
                real = os.path.getsize(path)
                _remove(out, os.path.basename(path))
                skip("архив папок игроков", real)
            else:
                status["tar"] = path
        else:
            skip("архив папок игроков", need)
    if status["skipped"]:
        try:  # журнал сервера; консоль Windows может не знать кириллицу — копия из-за этого не падает
            print("backup:", "; ".join(status["skipped"]), flush=True)
        except (OSError, UnicodeError):
            pass
    if db is not None:
        db.execute("INSERT INTO kv(key, value) VALUES ('backup_status', ?) ON CONFLICT(key) DO UPDATE SET "
                   "value=excluded.value", (json.dumps(status, ensure_ascii=False),))
    return status


def last_status(db):
    """Итог последней копии для /admin или None."""
    row = db.execute("SELECT value FROM kv WHERE key='backup_status'").fetchone()
    try:
        return json.loads(row[0]) if row else None
    except ValueError:
        return None


def restore(db_copy, tar_copy, db_path, data_dir):
    """Восстановление (вручную, при остановленном сервере): база из копии и каталоги игроков из архива."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    src = sqlite3.connect(db_copy)
    try:
        dst = sqlite3.connect(db_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    os.makedirs(data_dir, exist_ok=True)
    with tarfile.open(tar_copy, "r:gz") as tar:
        try:
            tar.extractall(data_dir, filter="data")  # без путей наружу и ссылок
        except TypeError:  # Python до 3.12: фильтра нет, проверяем пути сами
            base = os.path.realpath(data_dir)
            for m in tar.getmembers():
                target = os.path.realpath(os.path.join(base, m.name))
                if os.path.commonpath([base, target]) != base or m.issym() or m.islnk():
                    raise ValueError("подозрительный путь в архиве: %s" % m.name)
            tar.extractall(data_dir)
