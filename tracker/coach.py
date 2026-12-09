"""Голосовой тренер по событиям Dota 2 Game State Integration."""
import argparse
import hmac
import json
import os
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import i18n  # noqa: E402
import paths  # noqa: E402

ROOT = paths.ROOT
from rules import GOAL_LEVELS, GOAL_LEVELS_EN, pro_lh_at  # noqa: E402

PORT = 3010
CHECKPOINTS = (5, 10, 15, 20, 25, 30)
CHECKPOINT_WINDOW_SEC = 5  # небольшой запас на первый пакет после контрольной минуты
CORE_GRACE_MIN = 1
MAX_BODY = 1024 * 1024
REQUEST_TIMEOUT = 4
MAX_CONNECTIONS = 8
LOG_PATH = os.path.join(paths.LOG_DIR, "coach.log")
SPEECH_TIMEOUT_SEC = 10
HERO_IDS = {
    "spectre": 67,
    "juggernaut": 8,
    "legion_commander": 104,
    "phantom_assassin": 44,
}
def item_name(core):
    """Название предмета для озвучки на языке тренера; незнакомый предмет читается как есть."""
    key = "coach.item." + str(core)
    return i18n.t(key) if key in i18n.RU else core


def minute_name(minute):
    return i18n.t("coach.min.%d" % minute)
PRE_GAME = "DOTA_GAMERULES_STATE_PRE_GAME"
POST_GAME = "DOTA_GAMERULES_STATE_POST_GAME"
# Голос по языку тренера. Русский — Microsoft Irina (ru-RU), как раньше. Английский — любой установленный en-голос
# (en-US в приоритете). Нет голоса нужного языка — тренер молчит и пишет ошибку озвучки: русский голос, читающий
# английский текст, хуже тишины.
POWERSHELL_SCRIPT = """
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$all = @($s.GetInstalledVoices() | Where-Object { $_.Enabled })
if ($env:DOTA_COACH_LANG -eq 'en') {
    $voice = ($all | Where-Object { $_.VoiceInfo.Culture.Name -eq 'en-US' } | Select-Object -First 1)
    if (-not $voice) { $voice = ($all | Where-Object { $_.VoiceInfo.Culture.Name -like 'en-*' } | Select-Object -First 1) }
    if (-not $voice) { throw 'No English (en-*) voice is installed' }
} else {
    $voice = ($all | Where-Object {
        $_.VoiceInfo.Name -like 'Microsoft Irina*' -and $_.VoiceInfo.Culture.Name -eq 'ru-RU'
    } | Select-Object -First 1)
    if (-not $voice) { throw 'Microsoft Irina (ru-RU) is not installed' }
}
$s.SelectVoice($voice.VoiceInfo.Name)
$s.Rate = 1
$s.Volume = 100
$s.Speak($env:DOTA_COACH_TEXT)
$s.Dispose()
"""


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def speak(text):
    env = os.environ.copy()
    env["DOTA_COACH_TEXT"] = text
    env["DOTA_COACH_LANG"] = i18n.lang()
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_SCRIPT],
        env=env,
        creationflags=0x08000000,
        check=True,
        capture_output=True,
        text=True,
        timeout=SPEECH_TIMEOUT_SEC,
    )


class VoiceQueue:
    def __init__(self):
        self.queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="coach-voice", daemon=True)
        self.thread.start()

    def say(self, text):
        self.queue.put(text)

    def _run(self):
        while True:
            text = self.queue.get()
            try:
                if text is None:
                    return
                speak(text)
            except Exception as exc:
                print("Ошибка озвучки: %s" % exc, file=sys.stderr)  # i18n-ok: журнал
            finally:
                self.queue.task_done()

    def close(self):
        self.queue.put(None)
        self.thread.join(timeout=SPEECH_TIMEOUT_SEC + 1)


def trim_log(path):
    if not os.path.exists(path) or os.path.getsize(path) <= 200 * 1024:
        return
    with open(path, "rb") as f:
        f.seek(-50 * 1024, os.SEEK_END)
        tail = f.read()
    newline = tail.find(b"\n")
    if newline >= 0:
        tail = tail[newline + 1:]
    with open(path, "wb") as f:
        f.write(tail)


def load_levels():
    """Ступени целей по крипам из docs/data/p<игрок>.json (первый игрок из index.json)."""
    try:
        data = paths.DATA_DIR
        player = load_json(os.path.join(data, "index.json"))["players"][0]["account_id"]
        heroes = load_json(os.path.join(data, "p%d.json" % player))["heroes"]
    except (OSError, ValueError, KeyError, IndexError):
        return {}
    return {int(hid): {g["key"][2:]: g["level"] for g in h.get("goals", []) if "level" in g}
            for hid, h in heroes.items()}


def goal_level(levels, minute):
    """Ступень для контрольной минуты: до 10-й — по цели к 10-й, до 20-й — к 20-й, дальше — к 30-й."""
    key = "10" if minute <= 10 else "20" if minute <= 20 else "30"
    return levels.get(key, 0)


def item_names(items):
    names = set()
    for slot in [("slot%d" % i) for i in range(9)] + [("stash%d" % i) for i in range(6)]:
        value = items.get(slot) or {}
        name = value.get("name") if isinstance(value, dict) else None
        if name:
            names.add(name.removeprefix("item_"))
    return names


class Coach:
    def __init__(self, say=None, log_path=LOG_PATH, config=None, bench=None, levels=None, hero_id=None):
        # hero_id(ключ героя) -> id: оверлей даёт свой каталог героев; без него — только HERO_IDS (голосовой режим)
        self.hero_id_for = hero_id
        self.config = config or load_json(paths.CONFIG_PATH)
        self.bench = bench or load_json(os.path.join(paths.DATA_DIR, "bench.json"))
        # ступень цели по крипам: {hero_id: {"10": 0|1, "20": …, "30": …}}, 0 — медиана профи, 1 — лучшая четверть
        self.levels = load_levels() if levels is None else levels
        self.say = say or speak
        self.log_path = log_path
        self.lock = threading.Lock()
        self._reset()

    def _reset(self):
        self.said_checkpoints = set()
        self.checkpoint_results = {}
        self.core_reminded = False
        self.post_game_logged = False
        self.hero_id = None
        self.gold = 0

    def handle(self, state):
        map_data = state.get("map") or {}
        game_state = map_data.get("game_state")
        match_id = map_data.get("matchid")
        if match_id is not None:
            match_id = str(match_id)

        with self.lock:
            new_match = match_id is not None and match_id != getattr(self, "match_id", None)
            new_pre_game = game_state == PRE_GAME and getattr(self, "game_state", None) not in (None, PRE_GAME)
            if new_match or new_pre_game:
                self._reset()
            if match_id is not None:
                self.match_id = match_id
            self.game_state = game_state

            hero_name = (state.get("hero") or {}).get("name", "").removeprefix("npc_dota_hero_")
            hero_id = HERO_IDS.get(hero_name)
            if hero_id is None and self.hero_id_for is not None and hero_name:
                hero_id = self.hero_id_for(hero_name)
            if hero_id is None:
                return
            self.hero_id = hero_id
            player = state.get("player") or {}
            last_hits = player.get("last_hits")
            self.gold = int(player.get("gold") or 0)
            items = item_names(state.get("items") or {})
            clock_time = float(map_data.get("clock_time") or 0)
            minute_time = clock_time / 60

            lh_bench = (self.bench.get("heroes", {}).get(str(hero_id)) or {}).get("lh") or {}
            for minute in CHECKPOINTS:
                if (minute in self.said_checkpoints or last_hits is None
                        or not 0 <= clock_time - minute * 60 < CHECKPOINT_WINDOW_SEC):
                    continue
                last_hits = int(last_hits)
                level = goal_level(self.levels.get(hero_id) or {}, minute)
                pace = pro_lh_at(lh_bench, minute, level)
                target = None if pace is None else round(pace)
                self.said_checkpoints.add(minute)
                self.checkpoint_results[minute] = {"last_hits": last_hits, "target": target, "level": level}
                if target is None:
                    continue
                if last_hits >= target:
                    phrase = i18n.t("coach.pass", minute=minute_name(minute), lh=last_hits,
                                    level=i18n.t("coach.pass.%d" % level))
                else:
                    phrase = i18n.t("coach.fail", minute=minute_name(minute), lh=last_hits, target=target,
                                    level=(GOAL_LEVELS_EN if i18n.lang() == "en" else GOAL_LEVELS)[level])
                self.say(phrase)

            hero_bench = self.bench.get("heroes", {}).get(str(hero_id)) or {}
            core = (self.config.get("heroes", {}).get(str(hero_id)) or {}).get("core")
            timing = (hero_bench.get("timing") or {}).get(core)
            if (not self.core_reminded and timing is not None and minute_time >= timing + CORE_GRACE_MIN
                    and core not in items):
                self.core_reminded = True
                self.say(i18n.t("coach.core", item=item_name(core), n=round(timing)))

            if game_state == POST_GAME and not self.post_game_logged:
                self.post_game_logged = True
                self._log_match()

    def _log_match(self):
        if not self.log_path:
            return
        hero = (self.config.get("heroes", {}).get(str(self.hero_id)) or {}).get("name", str(self.hero_id))
        checkpoints = []
        for minute, result in sorted(self.checkpoint_results.items()):
            text = "%d мин: %d" % (minute, result["last_hits"])  # i18n-ok: журнал
            if result["target"] is not None:
                text += "/%d" % result["target"]
            checkpoints.append(text)
        results = " | ".join(checkpoints) or "контрольных точек нет"  # i18n-ok: журнал
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        trim_log(self.log_path)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write("матч %s | герой %s | %s\n" % (self.match_id or "—", hero, results))  # i18n-ok: журнал


def handle_request(client_ip, body, coach, token=None):
    if client_ip != "127.0.0.1" or len(body) > MAX_BODY:
        return False
    try:
        state = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return False
    if not isinstance(state, dict):
        return False
    if token:
        auth = state.get("auth")
        provided = auth.get("token") if isinstance(auth, dict) else None
        if not isinstance(provided, str) or not hmac.compare_digest(provided.encode(errors='surrogatepass'), token.encode(errors='surrogatepass')):
            return False
    state.pop("auth", None)
    coach.handle(state)
    return True


class GSIHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        # Браузер шлёт Origin, а при подмене DNS — чужое имя в Host; Dota не делает ни того, ни другого.
        host = (self.headers.get("Host") or "127.0.0.1").rsplit(":", 1)[0].lower()
        if (self.client_address[0] != "127.0.0.1" or self.headers.get("Origin") is not None
                or host not in ("127.0.0.1", "localhost")):
            code = 403
        elif not 0 <= length <= MAX_BODY:
            code = 413 if length > MAX_BODY else 400
        else:
            deadline = time.monotonic() + REQUEST_TIMEOUT
            body = bytearray()
            code = 400
            try:
                while len(body) < length:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    self.connection.settimeout(remaining)
                    chunk = self.rfile.read1(length - len(body))
                    if not chunk:
                        break
                    body.extend(chunk)
                if len(body) == length and handle_request(
                        self.client_address[0], body, self.server.coach, self.server.token):
                    code = 200
            except TimeoutError:
                code = 408
        self.close_connection = True
        self.send_response(code)
        self.send_header("Connection", "close")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        pass


class GSIServer(ThreadingHTTPServer):
    def __init__(self, address, coach, token=None):
        self.coach = coach
        self.token = token
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, GSIHandler)

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(REQUEST_TIMEOUT)
        return sock, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def test_sequence():
    coach = Coach(say=print, log_path=None)
    for minute in range(32):
        coach.handle({
            "map": {
                "clock_time": minute * 60,
                "game_state": PRE_GAME if minute == 0 else "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS",
                "matchid": "test",
            },
            "hero": {"name": "npc_dota_hero_spectre"},
            "player": {"last_hits": round(minute * 4.5), "gold": minute * 400},
            "items": {},
        })


def main():
    parser = argparse.ArgumentParser(description="Голосовой тренер Dota 2 GSI")  # i18n-ok: справка разработчика
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--test", action="store_true", help="прогнать встроенную последовательность без сервера и голоса")  # i18n-ok
    group.add_argument("--say", metavar="TEXT", help="проверить голос Microsoft Irina")  # i18n-ok: справка разработчика
    parser.add_argument("--lang", choices=i18n.LANGS, default=None, help="voice language (default: Windows language)")
    args = parser.parse_args()
    i18n.set_lang(args.lang or i18n.system_lang())
    if args.test:
        test_sequence()
        return
    voice = VoiceQueue()
    if args.say is not None:
        voice.say(args.say)
        voice.close()
        return
    coach = Coach(say=voice.say)
    server = GSIServer(("127.0.0.1", PORT), coach, token=os.environ.get("DOTA_GSI_TOKEN"))
    print("GSI-тренер слушает http://127.0.0.1:%d/" % PORT)  # i18n-ok: консоль
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        voice.close()


if __name__ == "__main__":
    main()
