"""Ночная резервная копия: VACUUM INTO базы и tar.gz каталогов игроков в <DT_DATA>/../backups, 7 последних."""
import os
import re
import sqlite3
import tarfile
import time

KEEP = 7
STAMP = re.compile(r"^dota-(\d{8}-\d{6})\.(db|tar\.gz)$")


def folder(cfg):
    return os.path.join(os.path.dirname(os.path.abspath(cfg.data)), "backups")


def make(cfg, db=None, key=None, run=None, now=None):
    """Задача backup: копия базы и архив каталогов игроков (папки с числовыми именами); старые копии сверх KEEP
    удаляются. Возвращает (путь базы, путь архива). Сбой — исключение: очередь повторит, сервер работает дальше."""
    out = folder(cfg)
    os.makedirs(out, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now if now is not None else time.time()))
    db_path = os.path.join(out, "dota-%s.db" % stamp)
    tar_path = os.path.join(out, "dota-%s.tar.gz" % stamp)
    for p in (db_path, db_path + ".tmp"):
        if os.path.exists(p):
            os.unlink(p)
    src = sqlite3.connect(cfg.db, timeout=30)
    try:
        src.execute("VACUUM INTO ?", (db_path + ".tmp",))
    finally:
        src.close()
    os.replace(db_path + ".tmp", db_path)
    with tarfile.open(tar_path + ".tmp", "w:gz") as tar:
        if os.path.isdir(cfg.data):
            for name in sorted(os.listdir(cfg.data)):
                full = os.path.join(cfg.data, name)
                if name.isdigit() and os.path.isdir(full):
                    tar.add(full, arcname=name)
    os.replace(tar_path + ".tmp", tar_path)
    rotate(out)
    return db_path, tar_path


def rotate(out, keep=KEEP):
    """Оставляет keep самых свежих копий каждого вида."""
    for ext in ("db", "tar.gz"):
        names = sorted(n for n in os.listdir(out) if STAMP.match(n) and STAMP.match(n).group(2) == ext)
        for name in names[:-keep]:
            try:
                os.unlink(os.path.join(out, name))
            except OSError:
                pass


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
