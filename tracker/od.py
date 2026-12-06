"""Тонкий клиент публичного API OpenDota: пауза под лимит 60 запросов/мин, повторы, кэш по желанию."""
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.opendota.com/api/"
UA = {"User-Agent": "dota-tracker"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.environ.get("DOTA_OD_CACHE") or os.path.join(ROOT, ".cache")
_last = [0.0]


def _req(url, method="GET", timeout=60):
    for attempt in range(4):
        wait = 1.05 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, method=method, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(6 * (attempt + 1))
                continue
            body = e.read()[:300].decode("utf-8", "replace")
            raise RuntimeError("OpenDota %s: %s" % (e.code, body)) from None
        except (urllib.error.URLError, TimeoutError):
            time.sleep(6 * (attempt + 1))
    raise RuntimeError("OpenDota не отвечает: " + url.split("?")[0])


def atomic_write_json(path, data, *, ensure_ascii=True, separators=None):
    """Запись JSON через временный файл рядом: fsync до замены, чтобы после сбоя питания не остался файл из нулей."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", mode="w", encoding="utf-8",
                                         delete=False) as file:
            tmp = file.name
            json.dump(data, file, ensure_ascii=ensure_ascii, separators=separators)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    except BaseException:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
        raise


def get(path, ttl=0):
    fn = os.path.join(CACHE, urllib.parse.quote(path, safe="")[:150] + ".json")
    if ttl and os.path.exists(fn) and time.time() - os.path.getmtime(fn) < ttl:
        try:
            with open(fn, encoding="utf-8") as f:
                return json.load(f)
        except (ValueError, OSError):  # битый кэш (в т.ч. UnicodeDecodeError) — как промах: идём в сеть
            pass
    data = _req(API + path)
    if ttl:
        atomic_write_json(fn, data)
    return data


def post(path):
    return _req(API + path, "POST")


def explorer(sql):
    data = _req(API + "explorer?sql=" + urllib.parse.quote(sql), timeout=180)
    if data.get("err"):
        raise RuntimeError(data["err"])
    return data["rows"]
