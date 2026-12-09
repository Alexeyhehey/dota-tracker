"""Личное игрока с сервера (GET/POST /api/v1/client/me, design/builds-contract.md раздел 4): пул героев с позицией,
сборкой и целью на следующую игру. Кэш — profile/client_me.json: без сети оверлей работает со старым ответом.

Запрос — при старте (окно клиента уже спрашивает профиль) и после конца матча, не чаще раза в MIN_GAP секунд,
всегда в фоне: ни оверлей, ни поток GSI сеть не ждут. Ошибка — в журнал, кэш остаётся."""
import json
import os
import re
import threading
import time

if __package__:
    from . import account, i18n
else:
    import account
    import i18n

MIN_GAP = 120
ITEM_RE = re.compile(r"[a-z0-9_]{1,64}")
MAX_TEXT = 300


def _number(value, low, high):
    return float(value) if type(value) in (int, float) and low <= value <= high else None


def clean(data):
    """Ответ сервера -> то, что клиент хранит и показывает; чужие и кривые поля отбрасываются. Не dict — None."""
    if not isinstance(data, dict) or type(data.get("account_id")) is not int:
        return None
    heroes = []
    for row in data.get("heroes") if isinstance(data.get("heroes"), list) else []:
        if not isinstance(row, dict) or type(row.get("hero_id")) is not int or not 0 < row["hero_id"] < 1000:
            continue
        pos = row.get("pos")
        item = {"hero_id": row["hero_id"], "pos": pos if type(pos) is int and 1 <= pos <= 5 else None,
                "build": None, "goal": None}
        build = row.get("build")
        if isinstance(build, dict) and isinstance(build.get("core"), str) and ITEM_RE.fullmatch(build["core"]):
            item["build"] = {"core": build["core"], "timing": _number(build.get("timing"), 0, 120),
                             "catalog": build.get("catalog") is not False}
        goal = row.get("goal")
        if isinstance(goal, dict) and isinstance(goal.get("text"), str) and goal["text"].strip():
            item["goal"] = {"text": goal["text"].strip()[:MAX_TEXT],
                            "rule_id": goal.get("rule_id") if isinstance(goal.get("rule_id"), str) else None,
                            "match_id": goal.get("match_id") if type(goal.get("match_id")) is int else None}
        heroes.append(item)
    out = {"account_id": data["account_id"], "heroes": heroes}
    for key in ("name", "lang", "catalog_version"):
        if isinstance(data.get(key), str):
            out[key] = data[key][:MAX_TEXT]
    # Бета (сервер волны 2): согласие с условиями и место. Старый сервер полей не шлёт — их и нет в кэше.
    for key in ("consent_needed", "seat"):
        if type(data.get(key)) is bool:
            out[key] = data[key]
    queue = data.get("queue")
    if "queue" in data and (queue is None or (type(queue) is int and 0 < queue < 10 ** 6)):
        out["queue"] = queue
    return out


def notice(data):
    """Что сказать игроку об аккаунте: {"kind": "consent"} — не принял условия (разбора нет), {"kind": "queue",
    "n": номер|None} — нет места в бете; None — всё хорошо или сервер про это не знает."""
    if not data:
        return None
    if data.get("consent_needed") is True:
        return {"kind": "consent"}
    if data.get("seat") is False:
        return {"kind": "queue", "n": data.get("queue")}
    return None


def notice_text(note):
    if not note:
        return None
    if note["kind"] == "consent":
        return i18n.t("acc.consent")
    return i18n.t("acc.queue", n=note["n"]) if note.get("n") else i18n.t("acc.queue.none")


def personal(data):
    """{hero_id: {"pos", "build"}} для HeroBook и {hero_id: текст цели} для оверлея."""
    heroes, goals = {}, {}
    for row in (data or {}).get("heroes") or []:
        heroes[row["hero_id"]] = {"pos": row.get("pos"), "build": row.get("build")}
        if row.get("goal"):
            goals[row["hero_id"]] = row["goal"]["text"]
    return heroes, goals


class ClientMe:
    """Кэш и обновление client/me. on_update(data) зовётся после каждого нового ответа (из фонового потока)."""

    def __init__(self, server, token_path, cache_path, fetch=None, clock=time.monotonic, log=None):
        self.server, self.token_path, self.cache_path = server, token_path, cache_path
        self.fetch = fetch or account.profile
        self.clock, self.log = clock, log
        self.on_update = None
        self.last = None        # когда последний раз спрашивали сервер (clock)
        self._running = False
        self._lock = threading.Lock()
        # Поколение привязки: forget() его увеличивает, ответ запроса, начатого раньше, уже не пишется.
        # _write держится от сверки поколения до конца записи и on_update — отвязка не вклинится между ними.
        self._gen = 0
        self._write = threading.Lock()
        self.data = self.load()

    def load(self):
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                return clean(json.load(f))
        except (OSError, ValueError):
            return None

    def _save(self, data):
        tmp = self.cache_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            self._log("кэш client/me не записан: %s" % exc)

    def _log(self, text):
        if self.log is not None:
            try:
                self.log(text)
            except Exception:  # noqa: BLE001 — журнал не мешает
                pass

    def store(self, reply, gen=None):
        """Ответ сервера получен: почистить, сохранить, сообщить. gen — поколение на момент запроса: если с тех пор
        устройство отвязали (forget), ответ прошлого аккаунта выбрасывается. Возвращает reply."""
        data = clean(reply)
        if data is None:
            return reply
        with self._write:
            with self._lock:
                if gen is not None and gen != self._gen:
                    self._log("client/me: ответ пришёл после отвязки — не сохраняем")
                    return reply
                self.data = data
                self.last = self.clock()
            self._save(data)
            callback = self.on_update
            if callback is not None:
                try:
                    callback(data)
                except Exception as exc:  # noqa: BLE001
                    self._log("client/me: обработка ответа: %s" % exc)
        return reply

    def forget(self):
        """Устройство отвязано: личное прошлого аккаунта больше не показываем, ответы начатых запросов — тоже."""
        with self._write:
            with self._lock:
                self.data = None
                self._gen += 1
            try:
                os.remove(self.cache_path)
            except OSError:
                pass
            if self.on_update is not None:
                try:
                    self.on_update(None)
                except Exception:  # noqa: BLE001
                    pass

    def request(self):
        """Синхронный запрос (в чужом фоновом потоке): ответ сервера; Unlinked и сетевые ошибки — наружу."""
        with self._lock:
            self.last = self.clock()
            gen = self._gen
        try:
            reply = self.fetch(self.server, self.token_path)
        except account.Unlinked:
            self.forget()
            raise
        return self.store(reply, gen)

    def refresh(self, force=False):
        """Фоновый запрос не чаще раза в MIN_GAP с. True — запрос пошёл."""
        with self._lock:
            if self._running or (not force and self.last is not None and self.clock() - self.last < MIN_GAP):
                return False
            self._running = True
            self.last = self.clock()

        def work():
            try:
                self.request()
            except account.Unlinked:
                self._log("client/me: устройство отвязано")
            except (OSError, ValueError) as exc:
                self._log("client/me: %s" % exc)
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=work, name="client-me", daemon=True).start()
        return True
