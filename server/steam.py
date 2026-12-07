"""Вход через Steam OpenID 2.0: адрес входа и проверка ответа."""
import calendar
import re
import sqlite3
import time
import urllib.parse
import urllib.request

PROVIDER = "https://steamcommunity.com/openid/login"
CLAIMED = re.compile(r"^https://steamcommunity\.com/openid/id/(\d{17})$")
NONCE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
SIGNED = {"signed", "op_endpoint", "claimed_id", "identity", "return_to", "response_nonce", "assoc_handle"}
IDENTIFIER_SELECT = "http://specs.openid.net/auth/2.0/identifier_select"
NONCE_MAX_AGE = 300  # секунд
STEAM_ID_BASE = 76561197960265728


class LoginError(Exception):
    """Ответ Steam отклонён."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def return_url(base_url, state):
    return base_url + "/auth/steam/callback?" + urllib.parse.urlencode({"state": state})


def login_url(base_url, state):
    """Адрес Steam, куда браузер уходит входить; state вернётся в return_to."""
    return PROVIDER + "?" + urllib.parse.urlencode({
        "openid.ns": "http://specs.openid.net/auth/2.0", "openid.mode": "checkid_setup",
        "openid.return_to": return_url(base_url, state),
        "openid.realm": base_url, "openid.identity": IDENTIFIER_SELECT, "openid.claimed_id": IDENTIFIER_SELECT})


def _check_local(params, expected_return, now):
    """Все проверки до запроса к Steam; возвращает SteamID64 (int)."""
    if params.get("openid.mode") != "id_res":
        raise LoginError("mode")
    if params.get("openid.op_endpoint") != PROVIDER:
        raise LoginError("op_endpoint")
    claimed = params.get("openid.claimed_id", "")
    m = CLAIMED.match(claimed)
    if not m or params.get("openid.identity") != claimed:
        raise LoginError("claimed_id")
    if params.get("openid.return_to") != expected_return:
        raise LoginError("return_to")
    if not SIGNED <= set(params.get("openid.signed", "").split(",")):
        raise LoginError("signed")
    nonce = params.get("openid.response_nonce", "")
    try:
        issued = calendar.timegm(time.strptime(NONCE.match(nonce).group(1), "%Y-%m-%dT%H:%M:%SZ"))
    except (AttributeError, ValueError):  # не по шаблону или несуществующая дата
        raise LoginError("response_nonce") from None
    if abs(now - issued) > NONCE_MAX_AGE:
        raise LoginError("response_nonce устарел")
    return int(m.group(1))


def consume_nonce(db, nonce, now):
    db.execute("DELETE FROM nonces WHERE seen < ?", (now - 3 * NONCE_MAX_AGE,))
    try:
        db.execute("INSERT INTO nonces(value, seen) VALUES (?, ?)", (nonce, now))
    except sqlite3.IntegrityError:
        raise LoginError("response_nonce повторён") from None


def verify(params, base_url, db, opener=None, now=None, *, state):
    """Проверяет ответ Steam (params — словарь openid.* -> строка); возвращает SteamID64 или бросает LoginError."""
    now = int(now if now is not None else time.time())
    steam_id = _check_local(params, return_url(base_url, state), now)
    nonce = params["openid.response_nonce"]
    if db.execute("SELECT 1 FROM nonces WHERE value=?", (nonce,)).fetchone():
        raise LoginError("response_nonce повторён")
    opener = opener or urllib.request.build_opener(_NoRedirect)
    form = {k: v for k, v in params.items() if k.startswith("openid.")}
    form["openid.mode"] = "check_authentication"
    req = urllib.request.Request(PROVIDER, urllib.parse.urlencode(form).encode(), method="POST")
    try:
        with opener.open(req, timeout=10) as resp:
            text = resp.read(4096).decode("utf-8", "replace")
    except OSError as e:  # URLError, таймаут, перенаправление (HTTPError)
        raise LoginError(f"Steam недоступен: {e}") from None
    if "is_valid:true" not in text.splitlines():
        raise LoginError("Steam не подтвердил")
    consume_nonce(db, nonce, now)
    return steam_id


def account_id(steam_id):
    return steam_id - STEAM_ID_BASE
