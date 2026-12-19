"""Сообщение серверу о конце матча: в фоне, без блокировки оверлея и GSI.
Сообщение сначала ложится в очередь на диске (outbox.py), потому что сети может не быть; пока оно там,
окно клиента пишет «ждёт сети». Привязки нет — ничего не кладётся и не шлётся.
Переключатель usage в окне («Отправлять обезличенную статистику», бывший live_events) выключает и конец матча."""
import os
import sys
import threading
import time

try:  # как пакет (tracker.matchend) и как отдельный модуль в клиенте
    from . import account, i18n, outbox
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import account
    import i18n
    import outbox

MATCH_END = "/api/v1/client/match_end"
DECLINED = ("seat", "consent")   # причины ответа match_end {"queued": false}, у которых есть свой текст в окне
RETRY_SEC = 300   # неотправленное повторяем раз в пять минут (сервер скоро будет ограничивать 30 в час)


def real_match(match_id):
    """Настоящий id матча как число или None: не пустой, не «demo», не 0, влезает в границы сервера."""
    text = str(match_id or "")
    if not text.isascii() or not text.isdigit() or not 0 < int(text) < 2 ** 53:
        return None
    return int(text)


class Reporter:
    """Отправитель конца матча. report() и flush() быстрые: вся работа идёт в отдельном потоке."""

    def __init__(self, server, token_path, queue_path, version, enabled=lambda: True, call=account.call,
                 clock=time.monotonic, spawn=None):
        self.server, self.token_path, self.queue_path, self.version = server, token_path, queue_path, version
        self.enabled, self.call, self.clock = enabled, call, clock
        self.spawn = spawn or self._thread
        self.lock = threading.Lock()       # очередь на диске трогает один поток за раз
        self.shown = None                  # (id матча, ушло ли) — для строки в окне
        self.declined = {}                 # id матча -> причина, если сервер принял, но разбор не поставил
        self.next_retry = None

    @staticmethod
    def _thread(fn, *args):
        threading.Thread(target=fn, args=args, daemon=True, name="match-end").start()

    def report(self, match_id):
        """Матч закончился (или игрок из него вышел). Кто и сколько раз вызывает, решает вызывающий; очередь
        на диске при этом не даёт положить в неё один матч дважды. True — отправка запущена."""
        number = real_match(match_id)
        if number is None:
            return False
        self.spawn(self._send, number)
        return True

    def flush(self):
        """Отправить накопленное (старт клиента, сразу после привязки, повтор раз в RETRY_SEC)."""
        self.spawn(self._flush)

    def retry(self):
        """Вызывается раз в секунду из окна: если что-то ждёт сети, раз в RETRY_SEC пробует снова."""
        now = self.clock()
        if self.shown is None or self.shown[1] or (self.next_retry is not None and now < self.next_retry):
            return
        self.next_retry = now + RETRY_SEC
        self.flush()

    def status(self):
        """Строка для окна или None."""
        if self.shown is None:
            return None
        match_id, sent = self.shown
        if not sent:
            return i18n.t("win.match.wait", id=match_id)
        reason = self.declined.get(match_id)
        if reason is None:
            return i18n.t("win.match.sent", id=match_id)
        # Ответ {"queued": false, "reason"}: матч дошёл, но разбора не будет — не обещаем его игроку.
        return i18n.t("win.match." + reason if reason in DECLINED else "win.match.skipped", id=match_id)

    def _call(self, base, token_path, api_path, body):
        """Запрос серверу с запоминанием причины отказа в разборе из ответа на конец матча."""
        reply = self.call(base, token_path, api_path, body)
        if api_path == MATCH_END and isinstance(body, dict) and isinstance(reply, dict):
            match_id = body.get("match_id")
            if reply.get("queued") is False:
                self.declined[match_id] = str(reply.get("reason") or "")
            else:
                self.declined.pop(match_id, None)
        return reply

    def _ready(self):
        return self.enabled() is not False and account.linked(self.token_path)

    def _send(self, match_id):
        with self.lock:
            try:
                if not self._ready():
                    return
                outbox.match_end(self.queue_path, self.server, self.token_path, match_id, self.version,
                                 call=self._call)
            except Exception:  # noqa: BLE001 — оверлей из-за отправки не падает; сообщение осталось в очереди
                pass
            self._refresh(match_id)

    def _flush(self):
        with self.lock:
            try:
                if not self._ready() or not self._pending():
                    return
                outbox.flush(self.queue_path, lambda api_path, body: self._call(
                    self.server, self.token_path, api_path, body), drop=(account.Rejected,))
            except Exception:  # noqa: BLE001
                pass
            self._refresh(None)

    def _pending(self):
        return [i["body"]["match_id"] for i in outbox.read(self.queue_path, time.time())
                if i.get("path") == MATCH_END and isinstance(i.get("body"), dict)
                and isinstance(i["body"].get("match_id"), int)]

    def _refresh(self, match_id):
        """Что показывать в окне: последний ожидающий матч («ждёт сети») или только что ушедший."""
        pending = self._pending()
        if pending:
            self.shown = (pending[-1], False)
            self.next_retry = self.clock() + RETRY_SEC
        elif match_id is not None:
            self.shown = (match_id, True)
        elif self.shown is not None:
            self.shown = (self.shown[0], True)
