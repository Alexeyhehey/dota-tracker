"""Обезличенная статистика клиента: оверлей был в матче, ошибки по месту и классу, итог обновления.
Всё в фоне: события ложатся в свою очередь на диске (usage.jsonl, тот же формат outbox) и уходят по токену
устройства. Отказ сервера (4xx) событие выбрасывает, чтобы оно не застревало; сеть пропала — ждёт.
Никаких путей, текстов ошибок, данных компьютера и экрана: только поля белого списка сервера."""
import os
import sys
import threading
import time

try:  # как пакет (tracker.stats) и как отдельный модуль в клиенте
    from . import account, outbox
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import account
    import outbox

USAGE = "/api/v1/client/usage"
ERRORS_PER_DAY = 20
PLACES = {"gsi": "gsi", "capture": "capture", "render": "draw", "draw": "draw", "update": "update"}


def error_code(exc):
    """Короткий класс исключения без текста (в тексте бывают пути и имена пользователя)."""
    name = type(exc).__name__
    return name[:40] if name.isidentifier() else "Error"


class Stats:
    def __init__(self, server, token_path, queue_path, version, enabled=lambda: True, call=account.call,
                 spawn=None, clock=time.time):
        self.server, self.token_path, self.queue_path, self.version = server, token_path, queue_path, version
        self.enabled, self.call, self.clock = enabled, call, clock
        self.spawn = spawn or self._thread
        self.lock = threading.Lock()
        self.matches = set()
        self.linked = False  # сообщение «связь с игрой есть» уже поставлено в очередь в этом запуске
        self.errors = {}   # день -> сколько ошибок уже поставлено

    @staticmethod
    def _thread(fn, *args):
        threading.Thread(target=fn, args=args, daemon=True, name="usage").start()

    def _ready(self):
        return self.enabled() is not False and account.linked(self.token_path)

    def _put(self, body, key=None):
        if not self._ready():
            return False
        self.spawn(self._send, body, key)
        return True

    def overlay_match(self, match_id, picks, winprob):
        """Оверлей был в этом матче (вызывается в конце матча рядом с matchend.Reporter)."""
        if type(match_id) is not int or match_id in self.matches:
            return False
        self.matches.add(match_id)
        return self._put({"kind": "overlay_match", "match_id": match_id, "version": self.version,
                          "picks": bool(picks), "winprob": bool(winprob)}, key="overlay:%d" % match_id)

    def game_link(self):
        """Клиент получил данные игры: Dota настроена (сервер ставит отметку шага «Настроить Dota»).
        Один раз за запуск; False — отправка выключена или клиент не привязан, тогда повторить позже."""
        if self.linked:
            return True
        self.linked = self._put({"kind": "game_link", "version": self.version}, key="game_link")
        return self.linked

    def error(self, where, exc):
        """Ошибка в месте where (gsi, capture, render/draw, update); не больше 20 в сутки."""
        place = PLACES.get(where)
        day = int(self.clock() // 86400)
        if place is None or self.errors.get(day, 0) >= ERRORS_PER_DAY:
            return False
        self.errors = {day: self.errors.get(day, 0) + 1}
        return self._put({"kind": "client_error", "version": self.version, "place": place, "code": error_code(exc)})

    def update(self, old, new, ok):
        return self._put({"kind": "client_update", "from": old, "to": new, "ok": bool(ok)},
                         key="update:%s:%s:%s" % (old, new, bool(ok)))

    def flush(self):
        if self._ready():
            self.spawn(self._send, None, None)

    def _send(self, body, key):
        with self.lock:
            try:
                if body is not None:
                    outbox.add(self.queue_path, USAGE, body, key=key)
                outbox.flush(self.queue_path, lambda path, data: self.call(self.server, self.token_path, path, data),
                             drop=(account.Rejected,))
            except Exception:  # noqa: BLE001 — статистика никогда не мешает оверлею
                pass
