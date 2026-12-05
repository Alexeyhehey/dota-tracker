"""Тонкий клиент публичного API OpenDota: пауза под лимит 60 запросов/мин, повторы, кэш по желанию."""
import json
import os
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


def get(path, ttl=0):
    fn = os.path.join(CACHE, urllib.parse.quote(path, safe="")[:150] + ".json")
    if ttl and os.path.exists(fn) and time.time() - os.path.getmtime(fn) < ttl:
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    data = _req(API + path)
    if ttl:
        os.makedirs(CACHE, exist_ok=True)
        with open(fn, "w", encoding="utf-8") as f:
            json.dump(data, f)
    return data


def post(path):
    return _req(API + path, "POST")


def explorer(sql):
    data = _req(API + "explorer?sql=" + urllib.parse.quote(sql), timeout=180)
    if data.get("err"):
        raise RuntimeError(data["err"])
    return data["rows"]
