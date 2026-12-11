"""Обновление: проверка манифеста, скачивание и безопасная распаковка новой версии. Без потоков: один проход check_once."""
import glob
import io
import os
import shutil
import stat
import sys
import time
import urllib.request
import zipfile
from hashlib import sha256
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import launcher  # noqa: E402
import release  # noqa: E402
import release_keys  # noqa: E402

MAX_FILES, MAX_UNPACKED = 2000, 200 * 1024 * 1024
MAX_MANIFEST = 1024 * 1024
MAX_SIG = 4096


def fetch(url, limit, opener=None):
    """Тело ответа по https (http — только для 127.0.0.1, в тестах); больше limit байт — ValueError."""
    u = urlparse(url)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname == "127.0.0.1"):
        raise ValueError(f"только https: {url}")
    with (opener or urllib.request.urlopen)(url, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"ответ больше {limit} байт")
    return data


def unpack(zip_bytes, target_dir):
    """Распаковка во временную <target_dir>.tmp, затем переименование; нарушение правил — ValueError."""
    tmp = target_dir + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_FILES:
                raise ValueError("слишком много файлов в архиве")
            total = 0
            for i in infos:
                name = i.orig_filename  # filename на Windows уже заменяет \ на /
                parts = name.split("/")
                if ("\\" in name or ":" in name or name.startswith("/") or ".." in parts
                        or stat.S_ISLNK(i.external_attr >> 16)):
                    raise ValueError(f"опасный путь в архиве: {name!r}")
                dest = os.path.join(tmp, *parts)
                if i.is_dir():
                    os.makedirs(dest, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(i) as src, open(dest, "wb") as out:
                    while chunk := src.read(65536):
                        total += len(chunk)
                        if total > MAX_UNPACKED:
                            raise ValueError("архив слишком большой после распаковки")
                        out.write(chunk)
        os.rename(tmp, target_dir)
    except zipfile.BadZipFile:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError("битый zip") from None
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _download(target, fetch):
    """Первый зеркальный адрес, отдавший zip с нужным размером и SHA-256, иначе None."""
    for url in target["urls"]:
        try:
            data = fetch(url, target["size"])
        except (OSError, ValueError):
            continue
        if len(data) == target["size"] and sha256(data).hexdigest() == target["sha256"]:
            return data
    return None


def check_once(root, manifest_url, channel="stable", keys=None, now=None, fetch=fetch, current=None):
    """Один проход: манифест -> подпись -> решение -> zip -> распаковка -> pending. Версия или None."""
    versions_dir = os.path.join(root, "versions")
    for tmp in glob.glob(os.path.join(versions_dir, "*.tmp")):
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        raw = fetch(manifest_url, MAX_MANIFEST)
        sig = fetch(manifest_url + ".sig", MAX_SIG).decode("ascii")
        if not release.verify_manifest(raw, sig, release_keys.KEYS if keys is None else keys):
            return None
        manifest = release.parse(raw)
    except (OSError, ValueError):
        return None
    now = time.time() if now is None else now
    if release.from_future(manifest, now):
        return None  # и max_seq не поднимаем: манифест «из будущего» не должен запирать обновления
    state = launcher.load_state(root)
    kw = {} if current is None else {"current": current}
    target = release.decide(manifest, state, channel, now, **kw)
    if target is None:
        if manifest["seq"] > state.get("max_seq", 0):
            launcher.save_state(root, dict(state, max_seq=manifest["seq"]))
        return None
    # Папка версии появляется только после полной проверки и распаковки (переименованием), поэтому готовую
    # не качаем снова: так доводится до конца проход, оборванный между распаковкой и записью состояния.
    if not os.path.isdir(os.path.join(versions_dir, target["version"])):
        data = _download(target, fetch)
        if data is None:
            return None
        try:
            os.makedirs(versions_dir, exist_ok=True)
            unpack(data, os.path.join(versions_dir, target["version"]))
        except (OSError, ValueError):
            return None
    launcher.save_state(root, dict(state, pending=target["version"], max_seq=manifest["seq"]))
    return target["version"]
