"""Тонкий клиент публичного API OpenDota: пауза под лимит 60 запросов/мин, повторы, кэш по желанию."""
import email.utils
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


class OpenDotaLimit(RuntimeError):
    """Лимит запросов OpenDota исчерпан: до конца паузы (файл od-cooldown.json в кэше) запросов нет."""


COOLDOWN_FILE = "od-cooldown.json"
LIMIT_RETRIES = 2            # повторов после первого 429: вдруг это минутный лимит
LIMIT_PAUSE = 10             # секунд перед первым повтором, дальше вдвое дольше
COOLDOWN_BASE = 15 * 60      # первая пауза после упрямого 429; каждый следующий подряд — вдвое дольше
COOLDOWN_MAX = 4 * 3600
COOLDOWN_MIN = 60            # нижняя граница паузы по Retry-After: повторы 10 и 20 с уже были


def _cooldown_path():
    return os.path.join(CACHE, COOLDOWN_FILE)


def _read_cooldown():
    try:
        with open(_cooldown_path(), encoding="utf-8") as f:
            data = json.load(f)
        return float(data.get("until") or 0), int(data.get("strikes") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0, 0


def _check_cooldown():
    until, _ = _read_cooldown()
    if time.time() < until:
        raise OpenDotaLimit("OpenDota: лимит запросов исчерпан, пауза до %s UTC, запросов не делаю"
                            % time.strftime("%d.%m %H:%M", time.gmtime(until)))


def _day_left(headers):
    """Сколько запросов за сутки у OpenDota осталось по заголовку ответа; None — заголовка нет."""
    try:
        return int(headers.get("X-Rate-Limit-Remaining-Day"))
    except (AttributeError, TypeError, ValueError):
        return None


def _retry_after(headers):
    """Секунды из заголовка Retry-After (число или HTTP-дата); None — заголовка нет или он непонятен."""
    try:
        value = (headers.get("Retry-After") or "").strip()
    except AttributeError:
        return None
    if not value:
        return None
    if value.isascii() and value.isdigit():  # «²» тоже isdigit, но int() его не берёт
        return int(value)
    try:
        return email.utils.parsedate_to_datetime(value).timestamp() - time.time()  # HTTP-дата всегда в GMT
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _start_cooldown(headers):
    """Пауза после упрямого 429. Заголовок остатка за сутки равен нулю — до полуночи UTC (сброс суточного лимита);
    есть Retry-After — столько, сколько просит OpenDota (не меньше минуты и не дольше четырёх часов);
    иначе 15 минут, 30, 60… (не дольше четырёх часов), пока запрос не пройдёт."""
    now = time.time()
    _, strikes = _read_cooldown()
    until = now + min(COOLDOWN_BASE * 2 ** strikes, COOLDOWN_MAX)
    asked = _retry_after(headers)
    if asked is not None:
        until = now + min(max(asked, COOLDOWN_MIN), COOLDOWN_MAX)
    left = _day_left(headers)
    if left is not None and left <= 0:
        until = (now // 86400 + 1) * 86400 + 5
    try:
        atomic_write_json(_cooldown_path(), {"until": until, "strikes": strikes + 1})
    except OSError:
        pass
    raise OpenDotaLimit("OpenDota: лимит запросов исчерпан (429), пауза до %s UTC"
                        % time.strftime("%d.%m %H:%M", time.gmtime(until)))


def _req(url, method="GET", timeout=60, cooldown=True):
    """cooldown=False — упрямый 429 не ставит общую паузу (заказ разбора: у него свой лимит), только исключение."""
    _check_cooldown()
    limited = 0
    for attempt in range(4):
        wait = 1.05 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, method=method, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            if os.path.exists(_cooldown_path()):  # запрос прошёл: счётчик упрямых 429 обнуляется
                try:
                    os.unlink(_cooldown_path())
                except OSError:
                    pass
            return data
        except urllib.error.HTTPError as e:
            if e.code == 429:
                # Повторами лимит не обойти: после LIMIT_RETRIES неудач прогон останавливается одним исключением
                # (раньше каждый из 150 матчей тратил по 4 вызова и минуте пауз), а следующие прогоны выходят сразу.
                left = _day_left(e.headers)
                if limited >= LIMIT_RETRIES or (left is not None and left <= 0):
                    if not cooldown:
                        raise OpenDotaLimit("OpenDota: 429 на %s, общая пауза не ставится" % url.split("?")[0])
                    _start_cooldown(e.headers)
                time.sleep(LIMIT_PAUSE * 2 ** limited)
                limited += 1
                continue
            if e.code >= 500:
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
            # dumps, а не dump: dump идёт чистым Python-кодировщиком, dumps — быстрым C (в 2–3 раза), байты те же
            file.write(json.dumps(data, ensure_ascii=ensure_ascii, separators=separators))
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


def cached(path):
    """Последний ответ get(path, ttl) из кэша независимо от возраста; None — нет или битый. Без сети."""
    fn = os.path.join(CACHE, urllib.parse.quote(path, safe="")[:150] + ".json")
    try:
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError):
        return None


def post(path):
    return _req(API + path, "POST", cooldown=False)


def explorer(sql):
    data = _req(API + "explorer?sql=" + urllib.parse.quote(sql), timeout=180)
    if data.get("err"):
        raise RuntimeError(data["err"])
    return data["rows"]
