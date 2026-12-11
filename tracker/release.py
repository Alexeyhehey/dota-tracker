"""Манифест релиза: проверка подписи, разбор и решение об обновлении. Чистые функции, без сети и файлов."""
import base64
import binascii
import json
import os
import re
import sys
from datetime import datetime, timezone
from hashlib import sha256

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import VERSION  # noqa: E402

MAX_SIZE = 100 * 1024 * 1024
DAY = 24 * 60 * 60
# Срок жизни манифеста: release_sign выпускает на 30 дней. Больше 60 — не наш выпуск (или украденный ключ,
# которым хотят подписать «вечный» манифест), такой не принимаем.
MAX_LIFETIME = 60 * DAY
# Часы игрока могут отставать: манифест «из будущего» терпим не дальше суток.
MAX_CLOCK_SKEW = DAY


def parse_version(text):
    if not isinstance(text, str) or not re.fullmatch(r"\d+(\.\d+)*", text):
        raise ValueError(f"плохая версия: {text!r}")
    return tuple(int(x) for x in text.split("."))


def verify_manifest(raw, signature, keys, verify=None):
    """signature = "<id ключа>:<base64>"; подписаны сырые байты манифеста. Любой сбой -> False."""
    try:
        key_id, _, b64 = signature.strip().partition(":")
        key = keys.get(key_id)
        if key is None or not b64:
            return False
        sig = base64.b64decode(b64, validate=True)
        if verify is None:
            from ed25519 import verify
        return bool(verify(key, raw, sig))
    except (ValueError, TypeError, AttributeError, binascii.Error):
        return False


def _ts(text, name):
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, TypeError):
        raise ValueError(f"{name}: нужно время ISO-8601 UTC вида 2026-12-10T12:00:00Z") from None


def _int(obj, key, lo, hi, where):
    v = obj.get(key)
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{where}{key}: нужно целое от {lo} до {hi}")
    return v


def parse(raw):
    try:
        m = json.loads(raw)
    except ValueError:
        raise ValueError("манифест не JSON") from None
    if not isinstance(m, dict):
        raise ValueError("манифест должен быть объектом")
    if m.get("schema") != 1:
        raise ValueError(f"неизвестная schema: {m.get('schema')!r}")
    _int(m, "seq", 0, 2 ** 63, "")
    issued = _ts(m.get("issued"), "issued")
    expires = _ts(m.get("expires"), "expires")
    if not issued < expires <= issued + MAX_LIFETIME:
        raise ValueError(f"expires: срок манифеста — от 1 с до {MAX_LIFETIME // DAY} суток после issued")
    flags = m.get("flags", {})
    if not isinstance(flags, dict) or not all(type(v) is bool for v in flags.values()):
        raise ValueError("flags: нужен словарь булевых")
    if not isinstance(m.get("channels"), dict):
        raise ValueError("channels: нужен словарь")
    for name, ch in m["channels"].items():
        where = f"channels.{name}."
        if not isinstance(ch, dict):
            raise ValueError(f"channels.{name}: нужен словарь")
        parse_version(ch.get("version"))
        parse_version(ch.get("min_version"))
        if not re.fullmatch(r"[0-9a-f]{64}", str(ch.get("sha256"))):
            raise ValueError(f"{where}sha256: нужны 64 hex-символа")
        _int(ch, "size", 1, MAX_SIZE, where)
        _int(ch, "rollout", 0, 100, where)
        urls = ch.get("urls")
        if not isinstance(urls, list) or not urls or not all(
                isinstance(u, str) and u.startswith("https://") for u in urls):
            raise ValueError(f"{where}urls: нужен непустой список https-адресов")
    return m


def bucket(install_id, version):
    return int(sha256((install_id + version).encode()).hexdigest()[:8], 16) % 100


def from_future(manifest, now):
    """Манифест выпущен больше чем на сутки позже now: часы подделаны или манифест подписан «впрок»."""
    return _ts(manifest["issued"], "issued") > now + MAX_CLOCK_SKEW


def decide(manifest, state, channel, now, current=VERSION):
    """Цель обновления {"version", "sha256", "size", "urls"} или None."""
    if manifest["seq"] < state.get("max_seq", 0) or now >= _ts(manifest["expires"], "expires"):
        return None
    if from_future(manifest, now):
        return None
    ch = manifest["channels"].get(channel)
    if ch is None:
        return None
    ver = parse_version(ch["version"])
    cur = parse_version(current)
    if ver <= cur or ch["version"] in state.get("bad", []) or cur < parse_version(ch["min_version"]):
        return None
    if bucket(state["install_id"], ch["version"]) >= ch["rollout"]:
        return None
    return {k: ch[k] for k in ("version", "sha256", "size", "urls")}


def flags(manifest):
    return dict(manifest.get("flags") or {})
