"""Привязка приложения к аккаунту на сервере и запросы от имени устройства.
Токен устройства лежит в файле под DPAPI (dpapi.py); в настройки и логи он не попадает."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dpapi  # noqa: E402

TIMEOUT = 15
MAX_REPLY = 1024 * 1024


class Unlinked(Exception):
    """Сервер не признал токен: приложение нужно привязать заново."""


class Rejected(OSError):
    """Сервер отверг запрос (4xx, кроме 401 и 429): повтор того же запроса не поможет."""

    def __init__(self, code):
        super().__init__("сервер ответил %d" % code)
        self.code = code


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_base(base_url):
    """Токен уходит только по https; http разрешён лишь для своего компьютера (разработка и тесты)."""
    url = urllib.parse.urlsplit(base_url)
    if (not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError("Нужен базовый адрес сервера без пути и параметров")
    if url.scheme == "https" or (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")):
        return base_url.rstrip("/")
    raise ValueError("адрес сервера должен быть https")


def post(base_url, path, body, token=None, opener=None):
    """POST с JSON; ответ — (код, dict). Сетевые сбои — OSError."""
    headers = {"Content-Type": "application/json", "User-Agent": "dota-tracker-client"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(check_base(base_url) + path, json.dumps(body).encode(), headers, method="POST")
    opener = opener or urllib.request.build_opener(NoRedirect).open
    try:
        with opener(req, timeout=TIMEOUT) as reply:
            code, raw = reply.status, reply.read(MAX_REPLY)
    except urllib.error.HTTPError as e:
        with e:
            code, raw = e.code, b""
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    return code, data if isinstance(data, dict) else {}


def link(base_url, token_path, name, show, post=post, sleep=time.sleep, clock=time.monotonic):
    """Поток кода устройства: show(код, адрес страницы) показывает человеку, что ввести.
    True — привязано, токен сохранён; False — код истёк или сервер отказал."""
    code, start = post(base_url, "/api/v1/device/start", {"name": name})
    verify_url = check_base(base_url) + "/link"
    if (code != 200 or not start.get("device_code") or start.get("verify_url") != verify_url
            or not re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", str(start.get("user_code", "")))):
        return False
    show(start["user_code"], verify_url)
    deadline = clock() + start.get("expires_in", 600)
    while clock() < deadline:
        sleep(max(1, start.get("interval", 5)))
        code, reply = post(base_url, "/api/v1/device/poll", {"device_code": start["device_code"]})
        if code == 200 and reply.get("status") == "ok" and reply.get("token"):
            dpapi.save_token(token_path, reply["token"])
            return True
        if code != 200 or reply.get("status") != "pending":
            return False
    return False


def linked(token_path):
    return dpapi.load_token(token_path) is not None


def forget(token_path):
    try:
        os.remove(token_path)
    except OSError:
        pass


def call(base_url, token_path, path, body, post=post):
    """Запрос от имени устройства. Нет токена или сервер ответил 401 — токен удаляется, Unlinked."""
    token = dpapi.load_token(token_path)
    if token is None:
        raise Unlinked("приложение не привязано")
    code, reply = post(base_url, path, body, token)
    if code == 401:
        forget(token_path)
        raise Unlinked("сервер отозвал привязку")
    if 400 <= code < 500 and code != 429:
        raise Rejected(code)
    if code != 200:
        raise OSError("сервер ответил %d" % code)
    return reply


def profile(base_url, token_path):
    return call(base_url, token_path, "/api/v1/client/me", {})


def match_end(base_url, token_path, match_id, version, post=post):
    return call(base_url, token_path, "/api/v1/client/match_end",
                {"match_id": match_id, "ended_at": int(time.time()), "client_version": version}, post)


def unlink(base_url, token_path, post=post):
    """Отвязать: отзываем токен на сервере, если получится, и в любом случае удаляем его у себя."""
    try:
        call(base_url, token_path, "/api/v1/device/revoke", {}, post)
    except (OSError, Unlinked):
        pass
    forget(token_path)
