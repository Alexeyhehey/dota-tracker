"""Текстовый оверлей поверх Dota 2 в стиле Dota Plus: крипы против профи, тайминг ключевого предмета, советы.

Безопасность (VAC): оверлей — отдельное окно Windows поверх игры. Он НЕ читает память Dota, НЕ встраивается в её
процесс, НЕ меняет файлы игры и НЕ нажимает клавиши. Данные приходят только из официального Game State
Integration (Valve сама шлёт JSON на 127.0.0.1), файлов трекера и снимка верхней панели экрана. Окно прозрачно
для мыши и не забирает фокус.
Чтобы окно было видно поверх игры, Dota должна идти в режиме «Окно без рамки» (borderless).

Окно рисуется на tkinter Canvas: темп крипов, план предметов, предупреждения и советы по драфту.
Модель отдаёт структурированный кадр
(dict), окно только рисует и перерисовывает его лишь когда кадр изменился.

Производительность (06.12, главное — не мешать FPS Доты). Окно поверх borderless-игры композитит DWM, поэтому
всё, что заставляет DWM пересобирать картинку, делаем как можно реже:
- topmost ставим один раз при показе; раз в TOPMOST_CHECK_SEC только читаем флаг WS_EX_TOPMOST и порядок окон и
  поднимаем оверлей, лишь если флаг пропал или окно Доты оказалось выше (раньше -topmost + lift() каждые 2 с);
- панель слегка просвечивает (config.json overlay.alpha = 0.87, одно значение на всё окно), углы — цвет-ключом;
  alpha ставится один раз при запуске, плавного появления нет: каждый шаг alpha перекомпоновывает layered-окно.
  Без overlay.alpha в config окно полностью непрозрачное (1.0);
- кадр перерисовывается, только когда он изменился; часы, таймер предмета, крипы и текст плашки меняются
  itemconfigure без delete("all"), а размер/позицию окна (geometry) трогаем только когда они правда изменились;
- модель пересчитывает кадр только при изменении нужных ему полей GSI (relevant_key), опрос окна — 4 раза в с;
- снимок экрана для пиков врагов (screen_draft.py) — только в окне драфта, редко, мелко и с потолком за матч;
- процесс — с приоритетом BELOW_NORMAL, фоновые потоки — LOWEST. Замер: overlay.py --bench.

Запуск: pythonw tracker/overlay.py        — оверлей (заменяет голосовой coach.py, порт тот же: 3010)
        python tracker/overlay.py --demo  — окно симуляции на 33 минуты игры, по игровой минуте в секунду
        python tracker/overlay.py --test  — напечатать кадры симуляции в консоль, без окна
        python tracker/overlay.py --bench — процессорное время модели и решений о перерисовке на 40-минутном матче
"""
import argparse
import errno
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coach import (CHECKPOINTS, HERO_IDS, PORT, POST_GAME, PRE_GAME, ROOT, Coach, GSIServer,  # noqa: E402
                   goal_level, item_names, load_json, trim_log)
import client_me  # noqa: E402
import hero_catalog  # noqa: E402
import i18n  # noqa: E402
import matchend  # noqa: E402
import overlay_trace  # noqa: E402
import paths  # noqa: E402
from icons import Heroes, IconStore, load_const  # noqa: E402
from rules import pro_lh_at  # noqa: E402
import winprob  # noqa: E402

IN_GAME = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"
HERO_SELECTION = "DOTA_GAMERULES_STATE_HERO_SELECTION"
STRATEGY_TIME = "DOTA_GAMERULES_STATE_STRATEGY_TIME"
DRAFT_STATES = {HERO_SELECTION, STRATEGY_TIME, PRE_GAME}  # здесь показываем три совета по пику врагов
SHOW_STATES = {PRE_GAME, IN_GAME, STRATEGY_TIME, HERO_SELECTION}
CLOCK_KEYS = {HERO_SELECTION: "ov.clock.pick", STRATEGY_TIME: "ov.clock.strategy"}


def draft_labels():
    return tuple(i18n.t("ov.draft." + name) for name in ("build", "plan", "fights"))


def no_draft_text():
    return i18n.t("ov.draft.off")


SAMPLE_PATH = os.path.join(paths.CACHE_DIR, "gsi_draft_sample.json")
SAMPLE_MAX = 64 * 1024
STALE_SEC = 35        # heartbeat GSI — 30 секунд, ещё 5 секунд на задержку
POST_GAME_SEC = 30    # после конца игры окно ещё висит столько секунд
LINK_RETRY_SEC = 60   # как часто повторять «данные игры пришли», пока сообщение не принято в очередь
IDLE_AFTER_SEC = 900  # столько секунд без единого пакета GSI — Dota закрыта, матча нет

RENDER_MS = 250       # цикл опроса модели; окно перерисовывается только при изменении кадра
TOPMOST_CHECK_SEC = 5  # как часто проверять topmost (поднимаем, только если флаг пропал или Дота выше)
RELOAD_CHECK_SEC = 60  # как часто смотреть, не обновился ли код оверлея
LOG_PATH = os.path.join(paths.LOG_DIR, "overlay.log")
LOG_EVERY_SEC = 60    # одна и та же ошибка цикла пишется в лог не чаще раза в минуту
WATCHED_FILES = ("overlay.py", "coach.py", "rules.py", "draft.py", "draft_core.py", "icons.py", "screen_draft.py", "winprob.py", "paths.py",
                 "overlay_trace.py")

GOOD, BAD, WARN, TEXT, MUTED = "good", "bad", "warn", "text", "muted"
# Цвета ярче, чем на сайте: панель лежит поверх кадра игры. Золото (GOLD) — только цель и следующий предмет.
COLORS = {GOOD: "#62d596", BAD: "#ff6b6b", WARN: "#ffa860", TEXT: "#eef1f5", MUTED: "#b4bcc8"}
# палитра панели: тёмный фон под игру, золотой акцент как у Dota Plus
BG, BORDER, HAIRLINE, TRACK = "#0e1217", "#28303b", "#1f2630", "#181e26"
GOLD, DIM, KEY_COLOR = "#e6b450", "#93a0b0", "#010203"
PANEL_WIDTH = 320     # px при масштабе шрифта 12 (значение по умолчанию)
HERO_RU = {67: "Spectre", 8: "Juggernaut", 104: "Legion Commander", 44: "Phantom Assassin"}
ICON_H = {"header": 24, "item": 24, "enemy": 30}  # высота иконок в px при масштабе 12
HERO_KEY_RE = re.compile(r"[a-z][a-z0-9_]*")


_last_logged = {}


def is_demo_map(map_data):
    """Демо героя (hero_demo*) или пользовательская игра (customgamename задан): драфта врагов нет."""
    name = str(map_data.get("name") or "")
    return name.startswith("hero_demo") or bool(map_data.get("customgamename"))


def publish_after_game(match_id):
    """Сразу после конца катки: отдельный тихий процесс tracker/watch.py --after-game ждёт катку в OpenDota
    и публикует её на сайт (обычно 2–4 минуты). Оверлей не ждёт и не грузится: Popen и всё."""
    import subprocess
    no_window = 0x08000000 if os.name == "nt" else 0
    subprocess.Popen([sys.executable, os.path.join(ROOT, "tracker", "watch.py"), "--after-game", str(match_id)],
                     cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=no_window, close_fds=True)


ERROR_SINK = None  # stats.Stats.error в установленном клиенте: место и класс ошибки — в статистику


def server_senders(client, version, picks_on, chance_on):
    """Отправители установленного клиента: конец матча (matchend.Reporter) и статистика (stats.Stats).
    Оба слушают одну настройку usage (бывшая live_events) — это одно согласие игрока на отправку.
    Возвращает (reporter, stats, ender) — ender вызывается моделью в конце матча."""
    import stats
    enabled = lambda: client.settings.get("usage", True)  # noqa: E731
    reporter = matchend.Reporter(client.server, client.token_path, str(client.profile / "outbox.jsonl"), version,
                                 enabled=enabled)
    usage = stats.Stats(client.server, client.token_path, str(client.profile / "usage.jsonl"), version,
                        enabled=enabled)

    def ender(match_id):
        reporter.report(match_id)
        number = matchend.real_match(match_id)
        if number is not None:
            usage.overlay_match(number, picks_on, chance_on)
    return reporter, usage, ender


def log_error(where, exc):
    """Ошибка в цикле (GSI или окно): в .cache/overlay.log, не чаще раза в минуту на место, файл не растёт.
    Цикл при этом продолжает работать; под pythonw stderr нет, а спам в лог на каждый пакет ни к чему."""
    now = time.monotonic()
    if now - _last_logged.get(where, -LOG_EVERY_SEC) < LOG_EVERY_SEC:
        return
    _last_logged[where] = now
    if ERROR_SINK is not None:
        try:
            ERROR_SINK(where, exc)
        except Exception:  # noqa: BLE001 — статистика не мешает циклу
            pass
    overlay_trace.emit("error", where=where, error="%s: %s" % (type(exc).__name__, exc))
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        trim_log(LOG_PATH)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("%s %s: %s: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), where, type(exc).__name__, exc))
    except OSError:
        pass


def relevant_key(state):
    """Поля GSI, от которых зависят кадр и тренер. Пакет, где поменялось только остальное (координаты героя,
    здоровье, provider.timestamp, previously/added), модель пропускает. Добавляя в кадр новое поле GSI — добавь
    его сюда, иначе оно не будет обновляться."""
    m, h, p = state.get("map") or {}, state.get("hero") or {}, state.get("player") or {}
    return (m.get("matchid"), m.get("game_state"), m.get("clock_time"), is_demo_map(m),
            m.get("radiant_score"), m.get("dire_score"),
            h.get("name"), h.get("alive"), h.get("buyback_cost"),
            p.get("last_hits"), p.get("deaths"), p.get("gold"), p.get("team_name"),
            p.get("gold_from_hero_kills"), p.get("gold_from_creep_kills"),
            frozenset(item_names(state.get("items") or {})),  # только названия: заряды и кулдауны кадру не нужны
            state.get("draft"), state.get("buildings"), state.get("events"))


def mmss(minutes):
    sec = max(0, int(round(minutes * 60)))
    return "%d:%02d" % (sec // 60, sec % 60)


def load_last_goal():
    """Цели из разбора последней катки на каждом герое: {hero_id: "текст"} (вариант B, иначе A)."""
    try:
        data = paths.DATA_DIR
        player = load_json(os.path.join(data, "index.json"))["players"][0]["account_id"]
        matches = load_json(os.path.join(data, "p%d.json" % player))["matches"]
        ai = load_json(os.path.join(data, "ai.json"))["matches"]
    except (OSError, ValueError, KeyError, IndexError):
        return {}
    goals, seen = {}, set()
    for m in sorted(matches, key=lambda m: -m.get("t", 0)):
        hid = m.get("hero")
        if hid in seen:
            continue
        seen.add(hid)
        arms = ai.get(str(m.get("id"))) or {}
        for arm in ("B", "A"):
            out = (arms.get(arm) or {}).get("out") or {}
            if (arms.get(arm) or {}).get("ok") and out.get("goals"):
                goal = out["goals"][0].get("actionRu")
                if goal:
                    goals[hid] = goal
                    break
    return goals


def load_item_names():
    try:
        items = load_json(os.path.join(paths.DATA_DIR, "const.json"))["items"]
    except (OSError, ValueError, KeyError):
        return {}
    return {k: v[0] for k, v in items.items() if isinstance(v, list) and v}


def _team_picks(team, heroes):
    """Ключи героев по слотам команды GSI: pick0_class / pick0_id, ..."""
    if not isinstance(team, dict):
        return {}
    out = {}
    for n in range(5):
        cls = team.get("pick%d_class" % n)
        cls = cls.strip().casefold().removeprefix("npc_dota_hero_") if isinstance(cls, str) else ""
        key = cls
        if not HERO_KEY_RE.fullmatch(cls):
            hid = team.get("pick%d_id" % n)
            key = heroes.key_for_id(hid) if hid and hid != "0" else None
        if key and key not in out.values():
            out[n] = key
    return out


def enemy_picks(state, heroes, own_key=None):
    """Сторона врага и её пики по слотам GSI. Свою сторону можно определить по герою."""
    draft = state.get("draft")
    draft = draft if isinstance(draft, dict) else {}
    sides = {"radiant": "team2", "dire": "team3"}
    own = str((state.get("player") or {}).get("team_name") or "").casefold()
    if own not in sides and own_key:
        own = next((s for s, t in sides.items() if own_key in _team_picks(draft.get(t), heroes).values()), None)
    enemy = {"radiant": "dire", "dire": "radiant"}.get(own)
    return enemy, _team_picks(draft.get(sides.get(enemy)), heroes)


def screen_enemy_picks(enemy, screen_draft):
    """Слоты вражеской команды из снимков — только герои, прочитанные в одном слоте два снимка подряд. Один кадр
    не показываем: кадр перехода (Dota разворачивается после Alt+Tab) давал ложных врагов и советы против них."""
    if screen_draft is None or enemy is None:
        return {}
    try:
        return screen_draft.picks()["confirmed_slots"][enemy]
    except Exception:  # noqa: BLE001 — сбой захвата не должен ломать оверлей
        return {}


def screen_occluded(enemy, screen_draft):
    """Сколько слотов врагов без героя закрыто оверлеем внутри кадра игры (счётчик FPS и т. п.)."""
    if screen_draft is None or enemy is None:
        return 0
    try:
        return len((screen_draft.picks().get("occluded") or {}).get(enemy) or ())
    except Exception:  # noqa: BLE001 — сбой захвата не должен ломать оверлей
        return 0


def screen_trouble(screen_draft):
    """Короткая причина, почему полосу пиков не удаётся снять (например, мешает чужое окно), или None."""
    try:
        return screen_draft.picks().get("trouble") if screen_draft is not None else None
    except Exception:  # noqa: BLE001 — сбой захвата не должен ломать оверлей
        return None


def draft_teams(state, heroes, confirmed=None):
    """Combine confirmed visible slots with GSI, whose picks take precedence."""
    draft = state.get("draft")
    draft = draft if isinstance(draft, dict) else {}
    confirmed = confirmed or {}
    teams = {side: _team_picks(draft.get(key), heroes)
             for side, key in (("radiant", "team2"), ("dire", "team3"))}
    used = {hero for slots in teams.values() for hero in slots.values()}
    for side, slots in teams.items():
        for n, hero in confirmed.get(side, {}).items():
            if n not in slots and hero not in used:
                slots[n] = hero
                used.add(hero)
    return teams


def full_draft(teams):
    picks = [hero for slots in teams.values() for hero in slots.values()]
    return len(picks) == 10 and len(set(picks)) == 10


class OverlayModel:
    """Чистая логика оверлея: принимает состояние GSI, отдаёт кадр — список строк (текст, цвет). Без окна, тестируется."""

    def __init__(self, config=None, bench=None, levels=None, item_ru=None, last_goals=None, clock=time.monotonic,
                 const=None, draft_data=None, sample_path=SAMPLE_PATH, screen_draft=None, publisher=None,
                 winprob_model=None, ender=None, catalog=None, me_refresh=None, linker=None):
        self.clock = clock
        self.linker = linker          # Stats.game_link в установленном клиенте: «данные игры пришли» — серверу
        self._link_try = None         # когда linker звали в последний раз; None после успеха не трогаем
        self.winprob = winprob_model  # коэффициенты шанса победы; None — строки шанса нет
        self._reset_forecast()
        self.publisher = publisher    # publish_after_game в настоящем запуске; в тестах и демо — None
        self._published = set()       # матчи, для которых публикация уже запущена
        self.ender = ender            # Reporter.report в установленном клиенте: сообщает серверу о конце матча
        self._live_match = None       # настоящий матч, который идёт сейчас и о конце которого ещё не сообщено
        self._ended = set()           # матчи, о конце которых сообщено по POST_GAME
        self._left = set()            # матчи, о которых сообщено как о брошенных (не дошли до POST_GAME)
        self.heroes = Heroes(load_const() if const is None else const)
        self.draft_data = draft_data
        self.screen_draft = screen_draft
        self._tips_cache = (None, [])
        self.coach = Coach(say=lambda _text: None, log_path=None, config=config, bench=bench, levels=levels,
                           hero_id=self.heroes.id_for_key)
        # Каталог героев из ZIP клиента: пакет героя по hero_id из GSI. Без каталога (git-клон, тесты с config) —
        # герои из config.json и bench.json, как раньше; в каталоге нет героя — тоже оттуда.
        if catalog is None and config is None:
            catalog = hero_catalog.load(paths.CATALOG_DIR)
        self.book = None
        if catalog is not None:
            self.book = hero_catalog.HeroBook(catalog, (self.coach.config or {}).get("heroes"),
                                              (self.coach.bench or {}).get("heroes"))
            self.coach.config = {**(self.coach.config or {}), "heroes": self.book.config_view}
            self.coach.bench = {**(self.coach.bench or {}), "heroes": self.book.bench_view}
        self.me_refresh = me_refresh  # ClientMe.refresh в установленном клиенте: свежая цель после матча и к драфту
        self.config = self.coach.config
        self.sample_path = sample_path if (self.config.get("overlay") or {}).get("capture_debug") is True else None
        self.sample_match = None
        self.sample_has_draft = False
        self.bench = self.coach.bench
        self.last_goals = load_last_goal() if last_goals is None else last_goals
        self.item_ru = load_item_names() if item_ru is None else item_ru
        self.lock = threading.Lock()
        self.state = None
        self.seen_at = None
        self.post_game_at = None
        self.core_done_at = None
        self.items_seen = set()      # предметы, побывавшие в инвентаре за матч
        self.match_id = None
        self.version = 0          # растёт, когда пришёл пакет с новыми нужными кадру данными
        self._key = None          # relevant_key последнего обработанного пакета
        self._frame_cache = (None, None)
        self._capture_closed = False
        self._horn_deadline = None
        self._game_state = None      # последнее непустое map.game_state
        self._provider_time = None
        self._nocache = 0

    def set_me(self, data):
        """Ответ client/me (или None после отвязки): сборки и позиции героев пула, цель на следующую игру."""
        heroes, goals = client_me.personal(data)
        note = client_me.notice(data)
        with self.lock:
            if self.book is not None:
                self.book.set_personal(heroes)
            self.last_goals = goals
            self.account_note = note  # нет согласия или места: до горна вместо цели — что сделать
            self.version += 1  # кадр пересоберётся с новой целью
        overlay_trace.emit("me", heroes=sorted(heroes), goals=sorted(goals),
                           builds={str(h): (v.get("build") or {}).get("core") for h, v in heroes.items()})

    def _ask_me(self, why):
        if self.me_refresh is None:
            return
        try:
            if self.me_refresh():
                overlay_trace.emit("me", request=why)
        except Exception as exc:  # noqa: BLE001 — сеть в фоне; здесь только запуск потока
            log_error("client_me", exc)

    def handle(self, state):
        """Пакет GSI (до 4 в секунду). Дёшево: если нужные кадру поля не изменились — только отметка времени."""
        try:
            self._handle(state)
        except Exception as exc:  # noqa: BLE001 — кривой пакет не должен ронять поток GSI и спамить stderr
            log_error("gsi", exc)

    def _link(self):
        """Первый пакет игры — сообщить серверу, что Dota настроена. Пока не принято (клиент не привязан,
        отправка выключена) — повтор не чаще раза в LINK_RETRY_SEC; ошибка отправителя оверлею не мешает."""
        if self.linker is None or (self._link_try is not None and self.clock() - self._link_try < LINK_RETRY_SEC):
            return
        self._link_try = self.clock()
        try:
            if self.linker():
                self.linker = None
        except Exception as exc:  # noqa: BLE001
            log_error("gsi", exc)

    def _handle(self, state):
        with self.lock:
            stamp = (state.get("provider") or {}).get("timestamp")
            if isinstance(stamp, (int, float)) and self._provider_time is not None and stamp < self._provider_time:
                return
            self._link()
            key = relevant_key(state)
            if key == self._key:
                self._update_screen_draft(state, self.match_id)
                self.seen_at = self.clock()
                if isinstance(stamp, (int, float)):
                    self._provider_time = stamp
                return
            self.version += 1
            map_data = state.get("map") or {}
            match_id = str(map_data.get("matchid") or "")
            game_state = map_data.get("game_state")
            self._check_left(map_data, match_id, game_state)
            # Новая игра: сменился matchid или снова начался выбор героев (лобби/боты шлют один и тот же или пустой
            # matchid — без этого съёмка экрана, закрытая в прошлой игре, не включилась бы).
            # Поздний пакет выбора в активном матче не должен открывать захват заново.
            redraft = game_state == HERO_SELECTION and self._game_state is not None and self._game_state not in SHOW_STATES
            if game_state == HERO_SELECTION and self._game_state != HERO_SELECTION and not is_demo_map(map_data):
                self._ask_me("драфт")  # i18n-ok: журнал; разбор прошлого матча мог уже прийти
            if redraft:
                self._new_match(match_id)
            elif match_id and match_id != self.match_id:
                if self.match_id in (None, "", "0") and self._game_state in DRAFT_STATES:
                    self.match_id = match_id  # в том же драфте появился ID, сохраняем бюджет снимков
                else:
                    self._new_match(match_id)
            if game_state:
                self._game_state = game_state
            if overlay_trace.enabled():
                self._trace_gsi(state, match_id, game_state)
            if (self.screen_draft is not None and not self._capture_closed
                    and game_state in DRAFT_STATES and state.get("draft")):
                if full_draft(draft_teams(state, self.heroes)):
                    self._capture_closed = True
                    self.screen_draft.finish()
                    self._trace_capture("закрыта", "полный драфт 5×5 пришёл от игры", match_id)  # i18n-ok: журнал
            self._update_screen_draft(state, self.match_id)
            self.coach.handle(state)
            self.state = state
            self.seen_at = self.clock()
            if (state.get("map") or {}).get("game_state") == POST_GAME and self.post_game_at is None:
                self.post_game_at = self.clock()
                self._publish(map_data, match_id)
                self._report_end(map_data, match_id)
                if not is_demo_map(map_data):
                    self._ask_me("конец матча")  # i18n-ok: журнал
            self._track_core(state)
            self._track_items(state)
            self._track_chance(state)
            # После сбоя записи такой же пакет сможет повторить попытку.
            self._key = key if self._save_draft_sample(state, match_id) else None
            if isinstance(stamp, (int, float)):
                self._provider_time = stamp

    def _trace_gsi(self, state, match_id, game_state):
        """В журнал: фаза, матч, герой, команда и какие разделы игра прислала. Пишется только при изменении."""
        hero = str((state.get("hero") or {}).get("name") or "").removeprefix("npc_dota_hero_")
        team = (state.get("player") or {}).get("team_name")
        sections = sorted(k for k in state if isinstance(k, str))
        draft = state.get("draft")
        enemies = len(enemy_picks(state, self.heroes, hero)[1])
        overlay_trace.changed("gsi", (game_state, match_id, hero, team, tuple(sections), bool(draft), enemies),
                              game_state=game_state, match=match_id, hero=hero, team=team,
                              clock=(state.get("map") or {}).get("clock_time"), sections=sections,
                              draft_section=bool(draft), enemies_gsi=enemies)

    def _trace_capture(self, decision, why, match_id):
        overlay_trace.changed("capture", (decision, why, str(match_id or "")), decision=decision, why=why,
                              match=str(match_id or ""))

    def _publish(self, map_data, match_id):
        """Катка закончилась: один раз на матч запустить публикацию на сайт. Демо, свои игры и пустой matchid — нет."""
        if (self.publisher is None or not match_id.isdigit() or not int(match_id) or match_id in self._published
                or is_demo_map(map_data)):
            return
        self._published.add(match_id)
        try:
            self.publisher(match_id)
        except Exception as exc:  # noqa: BLE001 — не запустилось: сайт обновит плановый наблюдатель
            log_error("publish", exc)

    def _report_end(self, map_data, match_id):
        """Конец матча (POST_GAME): один раз на матч сообщить серверу. Демо, свои игры, пустой и нулевой id — нет."""
        if self._live_match == match_id:
            self._live_match = None
        if (self.ender is None or matchend.real_match(match_id) is None or match_id in self._ended
                or is_demo_map(map_data)):
            return
        self._ended.add(match_id)
        self._send_end(match_id)

    def _send_end(self, match_id):
        try:
            self.ender(match_id)
        except Exception as exc:  # noqa: BLE001 — не ушло: сообщение осталось в очереди клиента или ляжет позже
            log_error("match_end", exc)

    def _check_left(self, map_data, match_id, game_state):
        """Игрок вышел из матча, не дойдя до POST_GAME: Dota в меню (карты в пакете нет), пошёл другой матч или
        заново начался выбор героев. Тогда сообщаем о прошлом матче сами: сервер проверит его через OpenDota
        и повторит проверку позже, если игра ещё идёт. Повторный выход из того же матча не шлётся второй раз;
        а вот настоящий конец (POST_GAME) после раннего выхода уйдёт ещё раз: цепочка проверок на сервере короткая."""
        live = self._live_match
        if live is not None and (
                not map_data or (match_id and match_id != live)
                or (game_state == HERO_SELECTION and self._game_state not in (None, *SHOW_STATES))):
            self._live_match = None
            if self.ender is not None and live not in self._left:
                self._left.add(live)
                self._send_end(live)
        if (game_state in (PRE_GAME, IN_GAME) and not is_demo_map(map_data) and matchend.real_match(match_id)
                and match_id not in self._ended):
            self._live_match = match_id

    def _new_match(self, match_id):
        self.match_id = match_id
        self.core_done_at = None
        self.items_seen = set()
        self.post_game_at = None
        self.sample_match = None
        self.sample_has_draft = False
        self._capture_closed = False
        self._horn_deadline = None
        self._reset_forecast()
        if self.screen_draft is not None:
            self.screen_draft.reset(match_id)

    def _reset_forecast(self):
        self.objectives = winprob.Objectives()
        self._clear_live_forecast()

    def _clear_live_forecast(self):
        self.fights = winprob.Fights()
        self._chance_was = None
        self._live = None
        self._live_event = None
        self._last_live_clock = None

    def _draft_chance(self, state, hero_raw):
        if self.winprob is None:
            return None
        readings = self.screen_draft.picks() if self.screen_draft is not None else {}
        teams = draft_teams(state, self.heroes, readings.get("confirmed_slots"))
        if not full_draft(teams):
            return None
        side = str((state.get("player") or {}).get("team_name") or "").casefold()
        if side not in teams:
            side = next((team for team, slots in teams.items() if hero_raw in slots.values()), None)
        if side is None:
            return None
        known = self.winprob["draft"]["heroes"]
        mine = [self.heroes.id_for_key(hero) for hero in teams[side].values()]
        enemies = [self.heroes.id_for_key(hero) for hero in teams[winprob.opponent(side)].values()]
        if any(str(hero) not in known for hero in mine + enemies):
            return None
        value = winprob.chance(self.winprob, side == "radiant", mine, enemies)
        return {"pct": round(value * 100), "basis": i18n.t("ov.basis.draft"), "fight": None}

    def _track_chance(self, state):
        m = state.get("map") or {}
        if self.winprob is None or m.get("game_state") != IN_GAME or is_demo_map(m):
            return
        side = str((state.get("player") or {}).get("team_name") or "").casefold()
        clock = m.get("clock_time")
        if side not in ("radiant", "dire") or type(clock) not in (int, float) or not math.isfinite(clock) or clock < 0:
            if self._live is not None:
                self._clear_live_forecast()
            return
        if self._last_live_clock is not None and clock < self._last_live_clock:
            self._reset_forecast()
        labels = self.objectives.feed(state, clock, side)
        own, enemy = m.get(side + "_score"), m.get(winprob.opponent(side) + "_score")
        if type(own) is not int or own < 0 or type(enemy) is not int or enemy < 0:
            if self._live is not None:
                self._clear_live_forecast()
            return

        self._last_live_clock = clock
        modifier = self.objectives.logit(clock, side)
        value = winprob.chance(self.winprob, side == "radiant", [], [], clock / 60, own - enemy, modifier)
        last_fight, last_score = self.fights.last, self.fights.score
        before = value if self._chance_was is None else self._chance_was
        self.fights.feed(clock, own, enemy, before, value)
        self._chance_was = value
        corrected = last_score is not None and (own < last_score[0] or enemy < last_score[1])
        new_fight = self.fights.last is not None and self.fights.last is not last_fight
        minute = int(clock // 60)
        if corrected:
            self._live_event = None
        if self._live is None or self._live["minute"] != minute or labels or new_fight or corrected:
            pct = round(value * 100)
            base = i18n.t("ov.basis.score", own=own, enemy=enemy)
            if modifier:
                base += i18n.t("ov.basis.map")
            if labels:
                name = labels[0] if len(labels) == 1 else i18n.t("ov.basis.events")
                delta = 0 if self._live is None else pct - self._live["pct"]
                self._live_event = (clock, name, delta)
            self._live = {"pct": pct, "basis": base, "minute": minute}

    def _live_chance(self, clock):
        if self._live is None:
            return {"pct": None, "basis": i18n.t("ov.basis.wait"), "fight": None}
        fight = self.fights.recent(clock)
        event = self._live_event
        recent_event = event[1:] if event and 0 <= clock - event[0] < winprob.EVENT_SHOW_SEC else None
        return {"pct": self._live["pct"], "basis": self._live["basis"], "event": recent_event,
                "fight": fight and {"delta": round(fight["delta"] * 100), "won": fight["won"], "lost": fight["lost"]}}

    def _track_core(self, state):
        """Минута сборки ключевого предмета (раньше считалось в frame(), теперь — один раз на пакет)."""
        if self.core_done_at is not None:
            return
        hero_raw = (state.get("hero") or {}).get("name", "").removeprefix("npc_dota_hero_")
        hero_id = HERO_IDS.get(hero_raw) or self.heroes.id_for_key(hero_raw)
        core = ((self.config.get("heroes") or {}).get(str(hero_id)) or {}).get("core")
        if core and core in item_names(state.get("items") or {}):
            self.core_done_at = float((state.get("map") or {}).get("clock_time") or 0) / 60

    def _track_items(self, state):
        """Купленное за матч: проданные и заменённые позже предметы (сапоги на Travel, Radiance в конце игры) остаются
        отмеченными в этапах — иначе к 45-й минуте «Дальше Power Treads · опоздал на 38:00» (матч 08.12)."""
        self.items_seen |= item_names(state.get("items") or {})

    def _update_screen_draft(self, state, match_id):
        if self.screen_draft is None:
            return
        map_data = state.get("map") or {}
        game_state = map_data.get("game_state")
        if self._capture_closed:
            return
        clock_time = map_data.get("clock_time")
        pregame = game_state == PRE_GAME
        clock_known = isinstance(clock_time, (int, float)) and math.isfinite(clock_time)
        before_horn = pregame and clock_known and clock_time < 0
        if is_demo_map(map_data) or game_state in (IN_GAME, POST_GAME) or (pregame and clock_known and not before_horn):
            self._capture_closed = True
            self.screen_draft.finish()
            self._trace_capture("закрыта", "демо-карта" if is_demo_map(map_data) else "фаза %s, горн прозвучал" % game_state,
                                match_id)  # i18n-ok: журнал
        elif game_state in (HERO_SELECTION, STRATEGY_TIME) or before_horn:
            now = self.clock()
            deadline = now + STALE_SEC
            if before_horn:
                horn = now - clock_time
                self._horn_deadline = horn if self._horn_deadline is None else min(self._horn_deadline, horn)
                deadline = min(deadline, self._horn_deadline)
            own_hero = str((state.get("hero") or {}).get("name") or "").removeprefix("npc_dota_hero_")
            self.screen_draft.start(match_id=str(match_id or ""), own_team=(state.get("player") or {}).get("team_name"),
                                    pregame=pregame, deadline=deadline, own_hero=own_hero or None)
            self._trace_capture("разрешена", "фаза %s%s" % (game_state, ", до горна" if before_horn else ""), match_id)  # i18n-ok: журнал
        else:
            self.screen_draft.stop()
            self._trace_capture("остановлена", "фаза %s" % (game_state or "неизвестна"), match_id)  # i18n-ok: журнал

    def _save_draft_sample(self, state, match_id):
        """Первый пакет выбора героев / стратегии каждого матча — как есть в .cache/gsi_draft_sample.json (перезапись,
        не больше SAMPLE_MAX): так видно, шлёт ли Дота обычному игроку пики врагов. Если draft пришёл позже — пишем снова."""
        if not self.sample_path or (state.get("map") or {}).get("game_state") not in (HERO_SELECTION, STRATEGY_TIME):
            return True
        has_draft = isinstance(state.get("draft"), dict)
        if self.sample_match == match_id and (self.sample_has_draft or not has_draft):
            return True
        try:
            public_state = {k: v for k, v in state.items() if k != "auth"}
            text = json.dumps(public_state, ensure_ascii=False, indent=1)
            if len(text) > SAMPLE_MAX:
                text = json.dumps({"truncated": True, "size": len(text), "keys": sorted(state),
                                   "draft_text": json.dumps(state.get("draft"))[:SAMPLE_MAX - 2000]},
                                  ensure_ascii=False, indent=1)
            os.makedirs(os.path.dirname(self.sample_path), exist_ok=True)
            tmp = self.sample_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, self.sample_path)
        except (OSError, TypeError, ValueError):
            return False
        self.sample_match, self.sample_has_draft = match_id, has_draft
        return True

    def _tips(self, enemies, hero_id):
        """Три совета по пику врагов (опрос модели до 4 раз в секунду). Нет данных драфта — []."""
        key = (tuple(enemies), hero_id, i18n.lang())
        if self._tips_cache[0] != key:
            tips = []
            try:
                import draft_core as draft
                if self.draft_data is None:
                    self.draft_data = draft.load_draft()
                tips = draft.draft_tips(enemies, hero_id, self.draft_data)
            except Exception:  # noqa: BLE001 — нет draft.json или сломанный файл: показываем только врагов
                tips = []
            self._tips_cache = (key, tips)
        return self._tips_cache[1]

    def _extras(self, enemies, hero_id, picking):
        """Две строки сверх советов: кого из моих героев брать (пока идёт выбор) и главная угроза моему герою.
        Без сети и модели: draft.advise по личной и про-статистике матчапов. Нет данных — пустые строки."""
        key = (tuple(enemies), hero_id, picking, i18n.lang())
        cache = getattr(self, "_extras_cache", (None, None))
        if cache[0] == key:
            return cache[1]
        out = {"pick": None, "threat": None}
        try:
            import draft_core as draft
            if self.draft_data is None:
                self.draft_data = draft.load_draft()
            data = draft.current_data(self.draft_data)
            by_key = {row[1]: hid for hid, row in data["heroes"].items()}
            ids = [int(by_key[k]) for k in enemies if k in by_key]
            mine = str(hero_id) if hero_id is not None and str(hero_id) in data["core"] else None
            if ids:
                advice = draft.advise(ids, hero_id=mine, data=data)
                if picking and advice["ranking"]:
                    names = [data["heroes"][r["hero"]][0] for r in advice["ranking"][:2]]
                    out["pick"] = (i18n.t("ov.pick.or", first=names[0], second=names[1]) if len(names) > 1
                                   else i18n.t("ov.pick", first=names[0]))
                if mine and advice["enemies"] and advice["enemies"][0]["danger"]:
                    e = advice["enemies"][0]
                    games, wins = e["me"]
                    mine_txt = i18n.t("ov.threat.mine", wins=wins, games=games) if games else ""
                    out["threat"] = i18n.t("ov.threat", name=e["name"]) + mine_txt
        except Exception:  # noqa: BLE001 — нет draft.json: просто без этих строк
            pass
        self._extras_cache = (key, out)
        return out

    def idle(self):
        """Вызывается под lock. Потеря сигнала во время матча не означает, что матч закончился."""
        in_menu = self.state is not None and not self.state.get("map")  # матч брошен или закончен: Dota в меню
        closed = self.seen_at is not None and self.clock() - self.seen_at >= IDLE_AFTER_SEC
        return (self._game_state is None or in_menu or closed or (
            self._game_state == POST_GAME and self.post_game_at is not None
            and self.clock() - self.post_game_at >= POST_GAME_SEC))

    def frame(self):
        """Кадр для окна (dict). visible — показывать ли окно; остальные поля — структура для рисования:
        header {hero, clock}; end {results} (после игры) или cs, item, deaths, toast, note; lines — то же плоским
        текстом [(текст, цвет)] для консоли и тестов. Пока данные не менялись, отдаёт тот же объект (кэш)."""
        with self.lock:
            now = self.clock()
            stale = self.state is None or now - self.seen_at > STALE_SEC
            ended = self.post_game_at is not None and now - self.post_game_at >= POST_GAME_SEC
            screen = getattr(self.screen_draft, "version", None) if self.screen_draft is not None else 0
            if screen is None:  # экранный источник без счётчика версий (тесты): кадр не кэшируем
                self._nocache += 1
                screen = ("nocache", self._nocache)
            key = (self.version, stale, ended, screen)
            if self._frame_cache[0] == key:
                return self._frame_cache[1]
            f = self._build_frame(now)
            self._frame_cache = (key, f)
            return f

    def _build_frame(self, now):
        st = self.state
        if st is None or now - self.seen_at > STALE_SEC:
            return hidden_frame()
        map_data = st.get("map") or {}
        game_state = map_data.get("game_state")
        if game_state == POST_GAME:
            if self.post_game_at is not None and now - self.post_game_at >= POST_GAME_SEC:
                return hidden_frame()
        elif game_state not in SHOW_STATES:
            return hidden_frame()

        hero_raw = (st.get("hero") or {}).get("name", "").removeprefix("npc_dota_hero_")
        hero_id = HERO_IDS.get(hero_raw) or self.heroes.id_for_key(hero_raw)
        player = st.get("player") or {}
        lh = int(player.get("last_hits") or 0)
        deaths = int(player.get("deaths") or 0)
        alive = (st.get("hero") or {}).get("alive", True) is not False
        minute = float(map_data.get("clock_time") or 0) / 60
        f = hidden_frame()
        f["visible"] = True
        hero_name = HERO_RU.get(hero_id) or self.heroes.name_for_key(hero_raw) or hero_raw.replace("_", " ").title()
        f["header"] = {"hero": hero_name or "Dota",
                       "hero_icon": "heroes/" + hero_raw if hero_raw in self.heroes.by_key else None,
                       "clock": i18n.t(CLOCK_KEYS[game_state]) if game_state in CLOCK_KEYS
                                else (mmss(minute) if minute > 0 else i18n.t("ov.clock.horn"))}

        hero_bench = (self.bench.get("heroes") or {}).get(str(hero_id)) or {}
        lh_bench = hero_bench.get("lh") or {}
        if game_state == POST_GAME:
            results = []
            for m in CHECKPOINTS:
                result = self.coach.checkpoint_results.get(m)
                if result:
                    lh, target = result["last_hits"], result["target"]
                    color = TEXT if target is None else cs_color(lh - target)
                    results.append({"minute": m, "last_hits": lh, "target": target, "color": color})
                elif m <= minute and lh_bench:
                    results.append({"minute": m, "last_hits": None, "target": None, "color": MUTED})
            f["end"] = {"results": results}
            f["lines"] = frame_lines(f)
            return f

        levels = self.coach.levels.get(hero_id) or {}
        pace = pro_lh_at(lh_bench, minute, goal_level(levels, minute)) if hero_id and minute > 0 else None
        if pace is not None:
            pace = round(pace)
            diff = lh - pace
            f["cs"] = {"lh": lh, "pace": pace, "diff": diff, "color": cs_color(diff)}
        elif minute > 0:
            f["cs"] = {"lh": lh, "pace": None, "diff": None, "color": TEXT, "per_min": lh / minute}

        if f["cs"] is not None:
            f["cs"]["gold"] = gold_split(player, minute)

        hero_cfg = (self.config.get("heroes") or {}).get(str(hero_id)) or {}
        core = hero_cfg.get("core")
        timing = (hero_bench.get("timing") or {}).get(core)
        stage = stage_frame(hero_cfg.get("stages"), minute, item_names(st.get("items") or {}) | self.items_seen,
                            hero_bench.get("timing") or {}, self.item_ru)
        if stage:
            f["stage"] = stage  # три этапа по времени вместо одного ключевого предмета (слово Алекса 05.12)
        elif core and timing is not None:
            name = self.item_ru.get(core) or core.replace("_", " ").title()
            if self.core_done_at is not None:
                late = self.core_done_at - timing
                f["item"] = {"name": name, "state": "done", "time": mmss(self.core_done_at),
                             "pro": mmss(timing), "color": GOOD if late <= 1 else WARN}
            elif minute > 0:
                left = timing - minute
                if left >= 0:
                    f["item"] = {"name": name, "state": "wait", "time": mmss(left), "pro": mmss(timing),
                                 "color": TEXT}
                else:
                    f["item"] = {"name": name, "state": "late", "time": mmss(-left), "pro": mmss(timing),
                                 "color": BAD}

        if f["item"]:
            f["item"]["icon"] = "items/" + core

        limit = (self.config.get("goals") or {}).get("deaths_max", 4)
        if deaths >= limit:
            f["deaths"] = {"count": deaths, "limit": limit, "color": WARN if deaths == limit else BAD}

        # всплывающие фразы и советы во время игры убраны по просьбе Алекса (05.12): только 1–2 главных числа.
        # Исключения — две короткие плашки по делу (05.12): нет выкупа после 25-й и напоминание о стаке.
        f["toast"] = alert_text(minute, st.get("hero") or {}, player, hero_cfg)

        enemies = []
        early_screen = game_state == IN_GAME and minute < 2 and self.screen_draft is not None
        if (game_state in DRAFT_STATES or early_screen) and not is_demo_map(map_data):
            side, slots = enemy_picks(st, self.heroes, hero_raw)
            source = "gsi" if slots else "screen"
            if len(slots) < 5:
                for n, key in screen_enemy_picks(side, self.screen_draft).items():
                    if n not in slots and key not in slots.values():
                        slots[n] = key
            enemies = [slots[n] for n in sorted(slots)]
            extras = self._extras(enemies, hero_id, game_state == HERO_SELECTION) if enemies else {}
            status = (i18n.t("ov.draft.enemies", n=len(enemies)) if enemies else
                      i18n.t("ov.draft.wait", why=screen_trouble(self.screen_draft) or i18n.t("ov.draft.wait.data"))
                      if self.screen_draft is not None else no_draft_text())
            if len(enemies) < 5 and screen_occluded(side, self.screen_draft):
                status = i18n.t("ov.draft.covered", n=len(enemies))
            f["draft"] = {"known": bool(enemies), "source": source, "status": status,
                          "pick": extras.get("pick"), "threat": extras.get("threat"),
                          "tips": self._tips(enemies, hero_id) if enemies else [],
                          "enemies": [{"name": self.heroes.name_for_key(k) or k.replace("_", " ").title(),
                                       "icon": "heroes/" + k if k in self.heroes.by_key else None}
                                      for k in enemies]}
        if self.winprob is not None and not is_demo_map(map_data):
            if game_state == IN_GAME:
                f["chance"] = self._live_chance(minute * 60)
            elif game_state in DRAFT_STATES:
                f["chance"] = self._draft_chance(st, hero_raw)
        goal = self.last_goals.get(hero_id)
        account = client_me.notice_text(getattr(self, "account_note", None))
        if account and minute < 1 and not enemies:
            f["note"] = {"kind": "account", "label": i18n.t("ov.account"), "text": account}
        elif goal and minute < 1 and not enemies:
            f["note"] = {"kind": "goal", "label": i18n.t("ov.goal"), "text": goal}
        f["lines"] = frame_lines(f)
        return f


def hidden_frame():
    return {"visible": False, "header": None, "end": None, "cs": None, "item": None, "stage": None, "deaths": None,
            "toast": None, "note": None, "draft": None, "chance": None, "lines": []}


def _owned(spec, items):
    """spec — «maelstrom|mjollnir»: любой из вариантов (улучшения считаются)."""
    return any(k in items for k in spec.split("|"))


def stage_frame(stages, minute, items, timings, item_ru):
    """Текущий этап из config.json heroes.<id>.stages по игровому времени: [{until, mode, goal, items}], until — минута
    конца этапа (None у последнего). Отдаёт номер, промежуток, как играть, цель, предметы с отметкой «есть» и следующий
    недостающий предмет со сроком про (bench timing). Нет этапов или игра не началась — None."""
    if not stages or minute <= 0:
        return None
    idx = next((i for i, s in enumerate(stages) if s.get("until") is None or minute < s["until"]), len(stages) - 1)
    cur = stages[idx]
    start = stages[idx - 1].get("until") or 0 if idx else 0
    span = (i18n.t("ov.span", a=start, b=cur["until"]) if cur.get("until") is not None
            else i18n.t("ov.span.open", a=start))
    chips, nxt = [], None
    # не купленное на прошлых этапах идёт первым: Радиант не отменяется оттого, что наступила 18-я минута
    carry = [spec for prev in stages[:idx] for spec in prev.get("items") or [] if not _owned(spec, items)]
    for spec in carry + list(cur.get("items") or []):
        keys = spec.split("|")
        key = next((k for k in keys if k in items), keys[0])
        done = key in items
        chip = {"key": key, "name": item_ru.get(key) or key.replace("_", " ").title(), "icon": "items/" + key,
                "done": done}
        chips.append(chip)
        if not done and nxt is None:
            nxt = dict(chip)
            timing = timings.get(key)
            if timing is not None:
                left = timing - minute
                nxt["status"] = (i18n.t("ov.item.pro", t=mmss(timing)) if left >= 0
                                 else i18n.t("ov.item.late", t=mmss(-left)))
                nxt["color"] = TEXT if left >= 0 else BAD
            else:
                nxt["status"], nxt["color"] = i18n.t("ov.item.next"), TEXT
    mode_ru = cur.get("mode") or ""
    english = i18n.lang() == "en"  # тексты этапов — авторские, английский лежит рядом (mode_en, goal_en)
    mode = (cur.get("mode_en") if english else None) or mode_ru
    goal = (cur.get("goal_en") if english else None) or cur.get("goal") or ""
    return {"n": idx + 1, "of": len(stages), "span": span, "mode": mode,
            "mode_color": WARN if mode_ru.startswith("агрес") or cur.get("mode_en") == "aggressive" else GOOD,  # i18n-ok: данные этапа
            "goal": goal,
            "items": chips, "next": nxt}


def cs_color(diff):
    return GOOD if diff >= 0 else WARN if diff >= -8 else BAD


def signed(n):
    return ("%+d" % n).replace("-", "−")


def item_status(it):
    return {"wait": i18n.t("ov.item.wait", t=it["time"]), "late": i18n.t("ov.item.late", t=it["time"]),
            "done": "✓ " + it["time"]}[it["state"]]


BUYBACK_FROM_MIN = 25          # с этой минуты выкуп решает исход драки
STACK_MIN, STACK_MAX = 3, 20   # стаки нужны керри в фазе фарма
STACK_SEC = (45, 55)           # лагерь стакают в x:53–x:55, напоминаем чуть раньше


def alert_text(minute, hero, player, hero_cfg):
    """Одна короткая плашка или None. Выкуп важнее стака."""
    sec = int(round(minute * 60))
    try:
        bb, gold = int(hero.get("buyback_cost") or 0), int(player.get("gold") or 0)
    except (TypeError, ValueError):
        bb, gold = 0, 0
    if minute >= BUYBACK_FROM_MIN and bb and gold < bb:
        return i18n.t("ov.alert.buyback", n=bb - gold)
    if (hero_cfg or {}).get("lane_role") == 1 and STACK_MIN <= minute < STACK_MAX and \
            STACK_SEC[0] <= sec % 60 < STACK_SEC[1] and hero.get("alive", True) is not False:
        return i18n.t("ov.alert.stack", n=53 - sec % 60) if sec % 60 < 53 else i18n.t("ov.alert.stack_now")
    return None


def gold_split(player, minute):
    """GPM от убийств героев и от фарма (крипы + лес) по полям GSI player.gold_from_*; до 2-й минуты — None."""
    if minute < 2:
        return None
    try:
        kill = int(player.get("gold_from_hero_kills") or 0)
        farm = int(player.get("gold_from_creep_kills") or 0)
    except (TypeError, ValueError):
        return None
    if kill + farm <= 0:
        return None
    return {"kill": round(kill / minute), "farm": round(farm / minute)}


def gold_text(g):
    return i18n.t("ov.gold", farm=g["farm"], kill=g["kill"]) if g else ""


def cs_words(diff):
    return i18n.t("ov.cs.even") if diff == 0 else (i18n.t("ov.cs.ahead", n=diff) if diff > 0
                                                  else i18n.t("ov.cs.behind", n=-diff))


def live_texts(f):
    """Тексты кадра, которые меняются без смены раскладки панели: {имя: (текст, цвет или None)}.
    Окно обновляет их через itemconfigure, не перерисовывая панель целиком (часы и таймер — каждую секунду)."""
    out = {}
    if not f["visible"]:
        return out
    if f["header"]:
        out["clock"] = (f["header"]["clock"], None)
    cs = f["cs"]
    if cs:
        out["cs_gold"] = (gold_text(cs.get("gold")), None)
    if cs and cs["pace"] is None:
        out["cs_now"] = (str(cs["lh"]), None)
    elif cs:
        out["cs_now"] = (str(cs["lh"]), cs["color"])
        out["cs_pace"] = (" / %d" % cs["pace"], None)
        out["cs_sub"] = (cs_words(cs["diff"]), cs["color"])
    if f["item"]:
        out["item_status"] = (item_status(f["item"]), f["item"]["color"])
    if f["toast"]:
        out["toast"] = (f["toast"], None)
    sg = f.get("stage")
    if sg and sg["next"]:
        out["stage_next"] = (sg["next"]["status"], sg["next"]["color"])
    return out


def top_cells(f):
    """Верхний ряд панели — два главных числа в одинаковых ячейках: крипы против темпа профи и шанс победы;
    в драфте — шанс по драфту и число врагов. Ячейка: label, value, color, tail, sub, sub_color (цвета — имена из
    COLORS) и live — имена текстов из live_texts, которые окно меняет через itemconfigure."""
    cells = []
    cs, ch, dr = f["cs"], f.get("chance"), f["draft"]
    if cs and cs["pace"] is not None:
        cells.append({"label": i18n.t("ov.cell.cs_pro"), "value": str(cs["lh"]), "color": cs["color"],
                      "tail": " / %d" % cs["pace"], "sub": cs_words(cs["diff"]), "sub_color": cs["color"],
                      "live": {"value": "cs_now", "tail": "cs_pace", "sub": "cs_sub"}})
    elif cs:
        cells.append({"label": i18n.t("ov.cell.cs"), "value": str(cs["lh"]), "color": TEXT, "live": {"value": "cs_now"}})
    if ch:
        cells.append({"label": i18n.t("ov.cell.chance"), "value": "—" if ch["pct"] is None else pct_text(ch["pct"]),
                      "color": chance_color(ch), "sub": chance_text(ch).split(" · ", 1)[1], "sub_color": MUTED})
    if dr and dr["known"] and ch and not cs:
        count = len(dr["enemies"])
        cells.append({"label": i18n.t("ov.cell.enemies"), "value": i18n.t("ov.cell.enemies.n", n=count), "color": TEXT,
                      "sub": i18n.t("ov.cell.enemies.all" if count == 5 else "ov.cell.enemies.rest"), "sub_color": MUTED})
    return cells


def stage_layout(sg):
    """Этап без тикающего срока «у про к / опоздал на» — тот меняется через itemconfigure."""
    if not sg:
        return sg
    nxt = sg["next"] and {k: v for k, v in sg["next"].items() if k not in ("status", "color")}
    return dict(sg, next=nxt)


def layout_key(f):
    """Всё, что влияет на раскладку панели (кроме live_texts). Совпало — можно обойтись itemconfigure."""
    h, cs, it = f["header"] or {}, f["cs"], f["item"]
    return (f["visible"], h.get("hero"), h.get("hero_icon"), f["end"],
            None if cs is None else cs["pace"] is None,
            None if it is None else (it["name"], it.get("icon")),
            f["deaths"], f["toast"] is None, f["note"], f["draft"], stage_layout(f.get("stage")), f.get("chance"))


def render_plan(last, f, icons_same=True):
    """Что сделать окну с новым кадром: "hide" — спрятать; "none" — ничего (кадр тот же); "patch" — поменять
    тексты через itemconfigure; "full" — перерисовать панель. Чистая функция: её же считает --bench."""
    if not f["visible"]:
        return "hide"
    if last is None or not last["visible"] or not icons_same:
        return "full"
    if f is last or f == last:
        return "none"
    if layout_key(f) == layout_key(last):
        return "patch"
    return "full"


def chance_text(ch):
    """Строка шанса победы: «57 % · счёт 12:9», после драки — ещё «драка 3:1 +8»."""
    pct = "—" if ch["pct"] is None else pct_text(ch["pct"])
    text = pct + " · " + ch["basis"]
    if ch.get("event"):
        label, delta = ch["event"]
        return text + " · " + label + (" " + signed(delta) if delta else "")
    fight = ch["fight"]
    return text + (i18n.t("ov.fight", won=fight["won"], lost=fight["lost"], delta=signed(fight["delta"])) if fight else "")


def pct_text(n):
    return i18n.t("ov.pct", n=n)


def chance_color(ch):
    pct = ch["pct"]
    if pct is None:
        return MUTED
    return GOOD if pct >= 55 else BAD if pct <= 45 else TEXT


def checkpoint_text(result):
    if result["last_hits"] is None:
        return i18n.t("ov.nodata")
    if result["target"] is None:
        return i18n.t("ov.lh", n=result["last_hits"])
    return signed(result["last_hits"] - result["target"])


def frame_lines(f):
    """Плоский текстовый вид кадра [(текст, цвет)] — для консоли (--test) и проверок."""
    h = f["header"]
    lines = [("%s · %s" % (h["hero"], h["clock"]), MUTED)]
    if f["end"]:
        done = " · ".join(i18n.t("ov.line.min", m=r["minute"], x=checkpoint_text(r))
                          for r in f["end"]["results"] if r["minute"] in (10, 20, 30))
        lines.append((i18n.t("ov.line.over", done=done or i18n.t("ov.line.nomin")), TEXT))
        return lines
    cs = f["cs"]
    if cs and cs["pace"] is not None:
        lines.append((i18n.t("ov.line.cs", lh=cs["lh"], pace=cs["pace"], diff=signed(cs["diff"])), cs["color"]))
    elif cs:
        lines.append((i18n.t("ov.line.cs.rate", lh=cs["lh"], rate="%.1f" % cs["per_min"]), TEXT))
    if cs and cs.get("gold"):
        lines.append((gold_text(cs["gold"]), MUTED))
    it = f["item"]
    if it:
        lines.append(("%s %s" % (it["name"], item_status(it)), it["color"]))
    sg = f.get("stage")
    if sg:
        lines.append((i18n.t("ov.line.stage", n=sg["n"], of=sg["of"], span=sg["span"], mode=sg["mode"]), sg["mode_color"]))
        lines.append((i18n.t("ov.line.goal", goal=sg["goal"]), TEXT))
        lines.append((i18n.t("ov.line.items", items=", ".join(("✓ " if c["done"] else "") + c["name"] for c in sg["items"])), MUTED))
        if sg["next"]:
            lines.append((i18n.t("ov.line.next", name=sg["next"]["name"], status=sg["next"]["status"]), sg["next"]["color"]))
    d = f["deaths"]
    if d:
        lines.append((i18n.t("ov.line.deaths", n=d["count"], limit=d["limit"]), d["color"]))
    if f.get("chance"):
        ch = f["chance"]
        label = ch["basis"] if ch["pct"] is None else i18n.t("ov.chance", text=chance_text(ch))
        lines.append((label, chance_color(ch)))
    if f["toast"]:
        lines.append(("» " + f["toast"], WARN))
    n = f["note"]
    if n:
        lines.append(("%s: %s" % (n["label"], n["text"]),
                      TEXT if n["kind"] == "goal" else WARN if n["kind"] == "account" else MUTED))
    dr = f["draft"]
    if dr and dr["known"]:
        lines.append((dr["status"] + " · " + ", ".join(e["name"] for e in dr["enemies"]), MUTED))
        lines += [(dr[k], WARN if k == "threat" else GOOD) for k in ("pick", "threat") if dr.get(k)]
        lines += [("%s: %s" % (label.capitalize(), tip), TEXT) for label, tip in zip(draft_labels(), dr["tips"])]
    elif dr:
        lines.append((dr["status"], MUTED))
    return lines


# ---------- самообновление ----------

def watched_mtimes(directory=None):
    """mtime файлов, смена которых означает «код обновился»: {имя: mtime или None}."""
    directory = directory or os.path.dirname(os.path.abspath(__file__))
    out = {}
    for name in WATCHED_FILES:
        try:
            out[name] = os.stat(os.path.join(directory, name)).st_mtime
        except OSError:
            out[name] = None
    return out


def watched_data(root=ROOT):
    root = Path(root)
    data = root / "docs" / "data"
    files = [root / "config.json", *(data / (name + ".json") for name in ("index", "const", "bench", "ai", "draft"))]
    files.extend(sorted(data.glob("p[0-9]*.json")))
    out = {}
    for path in files:
        try:
            out[path] = path.stat().st_mtime_ns
        except OSError:
            out[path] = None
    return out


def data_ready(snapshot):
    try:
        found = {}
        for path, stamp in snapshot.items():
            if stamp is None or path.stat().st_mtime_ns != stamp:
                return False
            value = load_json(path)
            if not isinstance(value, dict):
                return False
            found[path.name] = value
        index = found["index.json"]["players"]
        player = found["p%d.json" % index[0]["account_id"]]
        return (isinstance(found["config.json"]["heroes"], dict) and isinstance(found["const.json"]["heroes"], dict)
                and isinstance(found["bench.json"]["heroes"], dict) and isinstance(found["draft.json"]["heroes"], dict)
                and isinstance(found["ai.json"]["matches"], dict) and isinstance(player["heroes"], dict)
                and isinstance(player["matches"], list)
                and all(path.stat().st_mtime_ns == stamp for path, stamp in snapshot.items()))
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return False


def should_restart(baseline, current, idle):
    """Запускать новую версию при изменении входов и подтверждённом окончании матча."""
    return idle and baseline != current


def restart_argv():
    """Аргументы для os.execv. В Windows execv не квотирует аргументы, поэтому пути с пробелами берём в кавычки."""
    argv = [sys.executable] + sys.argv
    if os.name == "nt":
        argv = ['"%s"' % a if " " in a and not a.startswith('"') else a for a in argv]
    return argv


def code_compiles(directory=None):
    """Не перезапускаемся в недописанный git pull'ом файл: все наблюдаемые файлы должны компилироваться."""
    directory = directory or os.path.dirname(os.path.abspath(__file__))
    try:
        for name in WATCHED_FILES:
            with open(os.path.join(directory, name), "rb") as fh:
                compile(fh.read(), name, "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    return True


# ---------- окно ----------

def make_click_through(root):
    """Windows: окно не ловит мышь, не берёт фокус и не видно в Alt+Tab. Только стили своего окна, игру не трогаем."""
    if os.name != "nt":
        return
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    gwl_exstyle = -20
    style = user32.GetWindowLongW(hwnd, gwl_exstyle)
    style |= 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000  # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
    user32.SetWindowLongW(hwnd, gwl_exstyle, style)


def wrapper_hwnd(root):
    """HWND внешнего окна Tk (у overrideredirect-окна родитель — обёртка)."""
    import ctypes
    return ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()


def win_is_topmost(hwnd):
    """Windows: стоит ли у окна WS_EX_TOPMOST. Только чтение стиля — DWM и z-order не трогает."""
    import ctypes
    return bool(ctypes.windll.user32.GetWindowLongW(hwnd, -20) & 0x00000008)  # GWL_EXSTYLE, WS_EX_TOPMOST


def win_dota_above(hwnd, limit=512):
    """Windows: окно Доты выше оверлея в z-order (borderless-игра может встать над ним внутри слоя topmost, флаг
    WS_EX_TOPMOST при этом остаётся). Только чтение порядка окон (GetWindow), DWM не трогает."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindow.restype = ctypes.c_void_p
    dota = user32.FindWindowW(None, "Dota 2")
    if not dota:
        return False
    current = hwnd
    for _ in range(limit):
        current = user32.GetWindow(current, 3)  # GW_HWNDPREV — окно выше
        if not current:
            return False
        if current == dota:
            return True
    return False


def win_set_topmost(hwnd):
    """Windows: поставить окно в слой topmost без активации, перемещения и изменения размера."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
    # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
    user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200)


def lower_process_priority():
    """Windows: процесс оверлея — BELOW_NORMAL_PRIORITY_CLASS, чтобы любой его всплеск уступал игре."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
    except (AttributeError, OSError):
        pass


def mix(c1, c2, t):
    """Смесь двух цветов #rrggbb: t=0 — c1, t=1 — c2 (для тонированных плашек)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def rounded_points(x0, y0, x1, y1, r):
    """Вершины скруглённого прямоугольника для Canvas.create_polygon(..., smooth=True)."""
    return [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r,
            x1, y1, x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y1 - r, x0, y0 + r,
            x0, y0 + r, x0, y0]


class OverlayWindow:
    """Окно без рамки на tkinter Canvas. Перерисовывается только при изменении кадра (render_plan), показ и
    скрытие — сразу, без анимации прозрачности."""

    def __init__(self, model, x=24, y=None, font_size=12, alpha=1.0, backdrop=None, autoreload=False, icons=None):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tk, self.tkfont = tk, tkfont
        self.model = model
        self.icons = icons if icons is not None else IconStore()
        self.photos = {}        # (ключ, высота, предел ширины) -> PhotoImage; ссылки держим, иначе Tk сотрёт картинку
        self.drawn_icons = -1   # версия набора иконок, с которой нарисован кадр
        self.alpha = max(0.3, min(1.0, float(alpha)))
        self.autoreload = autoreload
        self.scale = font_size / 12
        self.width = round(PANEL_WIDTH * self.scale)
        # Windows: углы прозрачны через цвет-ключ. Иначе обычный прямоугольник (backdrop — только для превью).
        self.rounded = os.name == "nt" or backdrop is not None
        canvas_bg = KEY_COLOR if os.name == "nt" else (backdrop or BG)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        # Прозрачность задаётся один раз и больше не меняется. Каждое изменение alpha у layered-окна заставляет
        # DWM заново смешивать его с кадром игры, поэтому плавного появления больше нет, а по умолчанию окно
        # непрозрачное (alpha 1.0): скруглённые углы прозрачны за счёт цвет-ключа, а не альфа-канала.
        # Полупрозрачный фон при читаемом тексте: Tk на Windows умеет только -alpha на всё окно (текст и иконки
        # тоже) и цвет-ключ (пиксель либо полностью виден, либо сквозной), раздельной альфы фона и текста нет.
        # Поэтому берём одно мягкое значение (config alpha ~0.87): игра проглядывает сквозь панель, текст остаётся
        # читаемым. Отдельное окно-подложка (backdrop — только цвет холста для превью вне Windows) удвоило бы работу
        # DWM над игрой, так что не используем.
        if self.alpha < 1.0:
            self.root.attributes("-alpha", self.alpha)
        if os.name == "nt":
            self.root.attributes("-transparentcolor", KEY_COLOR)
        self.root.configure(bg=canvas_bg)
        self.canvas = tk.Canvas(self.root, width=self.width, height=10, bg=canvas_bg, bd=0, highlightthickness=0)
        self.canvas.pack()
        self._init_fonts()
        self.x = x
        self.y = y if y is not None else int(self.root.winfo_screenheight() * 0.30)
        self.last = None        # последний нарисованный кадр
        self.want = False       # показано ли окно
        self._traced = None     # последний кадр, записанный в журнал (overlay_trace)
        self._traced_key = None
        self._traced_at = -1.0
        self._live = {}         # имя из live_texts -> id текста на Canvas
        self._pace_at = None    # (x0, y, шрифт) для сдвига « / темп» за числом крипов
        self._toast_bottom = None
        self._geom = None       # (ширина, высота, x, y), применённые к окну
        self._hwnd = None
        self.next_topmost_check = 0.0
        self.stats = {"full": 0, "patch": 0, "geometry": 0, "topmost_fix": 0}
        self.watch_base = (watched_mtimes(), watched_data()) if autoreload else None
        self.watch_candidate = None
        self.next_watch = time.monotonic() + RELOAD_CHECK_SEC
        self.root.update_idletasks()
        make_click_through(self.root)

    # --- шрифты ---
    def _init_fonts(self):
        families = set(self.tkfont.families(self.root))
        first = lambda *names: next((n for n in names if n in families), None)  # noqa: E731
        self.sans = first("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans") or "TkDefaultFont"
        self.semi = first("Segoe UI Semibold", "Inter SemiBold")
        self._metrics = {}

    def font(self, size, semi=False):
        px = max(6, round(size * self.scale))
        if semi:
            return (self.semi, px) if self.semi else (self.sans, px, "bold")
        return (self.sans, px)

    def line_h(self, font):
        if font not in self._metrics:
            self._metrics[font] = self.tkfont.Font(root=self.root, font=font)
        return self._metrics[font].metrics("linespace")

    def text_w(self, font, text):
        self.line_h(font)
        return self._metrics[font].measure(text)

    # --- рисование ---
    def _text(self, x, y, text, font, fill, anchor="nw", width=None):
        return self.canvas.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, width=width or 0)

    def _icon(self, key, size, max_w=None):
        """PhotoImage иконки высотой около size px (целый subsample), не шире max_w, или None: нет файла, нет сети,
        битый файл."""
        target = max(8, round(size * self.scale))
        if (key, target, max_w) in self.photos:
            return self.photos[(key, target, max_w)]
        path = self.icons.path(key)
        if path is None:
            return None
        try:
            img = self.tk.PhotoImage(file=path)
            factor = max(1, round(img.height() / target))
            while max_w and img.width() / factor > max_w:
                factor += 1
            if factor > 1:
                img = img.subsample(factor)
        except self.tk.TclError:
            self.icons.discard(key)
            return None
        self.photos[(key, target, max_w)] = img
        return img

    def _hair(self, y, pad):
        self.canvas.create_line(pad, y, self.width - pad, y, fill=HAIRLINE)

    def _card(self, box, fill, outline="", radius=8, tag="cell"):
        """Скруглённая подложка под уже нарисованный текст; tag "cell" уходит под всё содержимое в конце draw."""
        return self.canvas.create_polygon(rounded_points(*box, round(radius * self.scale)), smooth=True, fill=fill,
                                          outline=outline, tags=tag)

    def draw(self, f):
        """Полная перерисовка панели по кадру; высота окна — по содержимому."""
        c, s, W = self.canvas, self.scale, self.width
        c.delete("all")
        self._live, self._pace_at, self._toast_bottom = {}, None, None
        self.stats["full"] += 1
        self.drawn_icons = self.icons.version
        pad, gap = round(14 * s), round(12 * s)
        y = pad
        y = self._draw_header(f["header"], y, pad)
        if f["end"]:
            y = self._draw_end(f["end"], y + gap, pad)
        else:
            cells = top_cells(f)
            if cells:
                y = self._draw_cells(cells, y + gap, pad)
                if f["cs"]:
                    y = self._draw_gold(f["cs"], y, pad)
            for part, draw in (("item", self._draw_item), ("stage", self._draw_stage), ("deaths", self._draw_deaths),
                               ("toast", self._draw_toast), ("note", self._draw_note)):
                if f[part]:
                    y = draw(f[part], y + gap, pad)
            if f["draft"]:
                y = self._draw_draft(f["draft"], y + gap, pad,
                                     labelled=not any(cell["label"] == i18n.t("ov.cell.enemies") for cell in cells))
        height = y + pad
        r = round(12 * s) if self.rounded else 0
        c.create_polygon(rounded_points(1, 1, W - 1, height - 1, r), smooth=bool(r), fill=BG, outline=BORDER,
                         tags="panel")
        c.tag_lower("cell")
        c.tag_lower("panel")
        # размер и позицию окна трогаем, только если они изменились: каждый geometry() — SetWindowPos над игрой
        geom = (W, height, self.x, self.y)
        if geom != self._geom:
            self._geom = geom
            self.stats["geometry"] += 1
            c.configure(width=W, height=height)
            self.root.geometry("%dx%d+%d+%d" % geom)

    def _draw_header(self, h, y, pad):
        s, W = self.scale, self.width
        name_font, clock_font = self.font(12, semi=True), self.font(11)
        th = self.line_h(name_font)
        img = self._icon(h.get("hero_icon"), ICON_H["header"])
        rh = max(th, img.height()) if img else th
        x = pad
        if img:
            self.canvas.create_image(pad, y + rh / 2, image=img, anchor="w")
            x = pad + img.width() + round(8 * s)
        self._text(x, y + rh / 2, h["hero"], name_font, COLORS[TEXT], anchor="w")
        self._live["clock"] = self._text(W - pad, y + rh / 2, h["clock"], clock_font, COLORS[MUTED], anchor="e")
        y += rh + round(10 * s)
        self._hair(y, pad)
        return y

    def _draw_cells(self, cells, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        label_f, sub_f = self.font(8, semi=True), self.font(9)
        gap, ipx, ipy = round(8 * s), round(10 * s), round(8 * s)
        cw = (W - 2 * pad - gap * (len(cells) - 1)) / len(cells)
        big_f = self.font(20 if len(cells) < 3 else 17, semi=True)
        tail_f = self.font(11, semi=True)
        self.line_h(big_f), self.line_h(tail_f)
        drop = self._metrics[big_f].metrics("descent") - self._metrics[tail_f].metrics("descent")
        base = y + ipy + self.line_h(label_f) + round(1 * s) + self.line_h(big_f)  # низ строки крупного числа
        bottom = base
        for i, cell in enumerate(cells):
            x = pad + i * (cw + gap) + ipx
            live = cell.get("live") or {}
            self._text(x, y + ipy, cell["label"], label_f, DIM)
            value = self._text(x, base, cell["value"], big_f, COLORS[cell["color"]], anchor="sw")
            if cell.get("tail"):
                tail = self._text(x + self.text_w(big_f, cell["value"]), base - drop, cell["tail"], tail_f, DIM, anchor="sw")
                if "tail" in live:
                    self._live[live["tail"]] = tail
                    self._pace_at = (x, base - drop, big_f)
            if "value" in live:
                self._live[live["value"]] = value
            if cell.get("sub") is not None:
                sub = self._text(x, base, cell["sub"], sub_f, COLORS[cell["sub_color"]], width=cw - 2 * ipx)
                if "sub" in live:
                    self._live[live["sub"]] = sub
                bottom = max(bottom, c.bbox(sub)[3] if cell["sub"] else base + self.line_h(sub_f))
        bottom += ipy
        for i in range(len(cells)):
            x = pad + i * (cw + gap)
            self._card((x, y, x + cw, bottom), TRACK)
        return bottom

    def _draw_gold(self, cs, y, pad):
        """Откуда золото: GPM от фарма и от убийств (слово Алекса 05.12). Строка есть всегда — текст меняется
        через itemconfigure, а до 2-й минуты она пустая."""
        font = self.font(8)
        y += round(6 * self.scale)
        self._live["cs_gold"] = self._text(pad, y, gold_text(cs.get("gold")), font, DIM)
        return y + self.line_h(font)

    def _draw_item(self, it, y, pad):
        s, W = self.scale, self.width
        name_f = self.font(11, semi=True)
        self._hair(y - round(6 * s), pad)
        img = self._icon(it.get("icon"), ICON_H["item"])
        rh = max(self.line_h(name_f), img.height()) if img else self.line_h(name_f)
        x = pad
        if img:
            self.canvas.create_image(pad, y + rh / 2, image=img, anchor="w")
            x += img.width() + round(8 * s)
        self._text(x, y + rh / 2, it["name"], name_f, COLORS[TEXT], anchor="w")
        self._live["item_status"] = self._text(W - pad, y + rh / 2, item_status(it), name_f, COLORS[it["color"]],
                                               anchor="e")
        return y + rh

    def _draw_stage(self, sg, y, pad):
        """Этап: «ЭТАП 2/3 · 18–30 МИН» и как играть; цель; иконки предметов (есть — зелёная рамка, следующий —
        золотая) и справа от них «дальше … · срок»."""
        c, s, W = self.canvas, self.scale, self.width
        label_f, goal_f, next_f, small_f = self.font(8, semi=True), self.font(9), self.font(10, semi=True), self.font(9)
        self._hair(y - round(6 * s), pad)
        rh = self.line_h(label_f)
        self._text(pad, y + rh / 2, i18n.t("ov.stage", n=sg["n"], of=sg["of"], span=sg["span"]).upper(), label_f, DIM,
                   anchor="w")
        self._text(W - pad, y + rh / 2, sg["mode"].upper(), label_f, COLORS[sg["mode_color"]], anchor="e")
        y += rh
        if sg["goal"]:
            tid = self._text(pad, y + round(4 * s), sg["goal"], goal_f, COLORS[TEXT], width=W - 2 * pad)
            y = c.bbox(tid)[3]
        bottom = y
        y += round(8 * s)
        x, row_h, ring_w = pad + 1, 0, max(1, round(2 * s))
        nxt_key = sg["next"]["key"] if sg["next"] else None
        for chip in sg["items"]:
            img = self._icon(chip["icon"], ICON_H["item"])
            if not img:
                continue
            w, h = img.width(), img.height()
            c.create_image(x, y, image=img, anchor="nw")
            ring = COLORS[GOOD] if chip["done"] else GOLD if chip["key"] == nxt_key else BORDER
            c.create_rectangle(x - 1, y - 1, x + w, y + h, outline=ring, width=ring_w)
            x += w + round(7 * s)
            row_h = max(row_h, h)
        if sg["next"]:
            nf = sg["next"]
            if row_h and W - pad - x > round(110 * s):  # справа от иконок хватает места: две короткие строки
                x += round(3 * s)
                top = y + (row_h - self.line_h(next_f) - self.line_h(small_f)) / 2
                self._text(x, top, nf["name"], next_f, COLORS[TEXT])
                self._live["stage_next"] = self._text(x, top + self.line_h(next_f), nf["status"], small_f,
                                                      COLORS[nf["color"]])
                return y + row_h
            if row_h:
                y += row_h + round(6 * s)
            nh = self.line_h(next_f)
            self._text(pad, y + nh / 2, i18n.t("ov.next") + nf["name"], next_f, COLORS[TEXT], anchor="w")
            self._live["stage_next"] = self._text(W - pad, y + nh / 2, nf["status"], small_f, COLORS[nf["color"]],
                                                  anchor="e")
            return y + nh
        return y + row_h if row_h else bottom

    def _draw_deaths(self, d, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        label_f, num_f = self.font(8, semi=True), self.font(10, semi=True)
        rh = self.line_h(num_f)
        cy = y + rh / 2
        self._hair(y - round(6 * s), pad)
        self._text(pad, cy, i18n.t("ov.deaths"), label_f, DIM, anchor="w")
        color = COLORS[d["color"]]
        dot, step = round(9 * s), round(15 * s)
        x = pad + round(66 * s)
        for i in range(min(max(d["limit"], d["count"]), 10)):
            if i < d["count"]:
                c.create_oval(x, cy - dot / 2, x + dot, cy + dot / 2, fill=color, outline=color)
            else:
                c.create_oval(x, cy - dot / 2, x + dot, cy + dot / 2, outline="#465060", width=max(1, round(1.5 * s)))
            x += step
        self._text(W - pad, cy, "%d / %d" % (d["count"], d["limit"]), num_f, color, anchor="e")
        return y + rh

    def _draw_toast(self, text, y, pad):
        """Короткая плашка по делу: нет выкупа — красная, напоминание о стаке — оранжевая."""
        c, s, W = self.canvas, self.scale, self.width
        font = self.font(10, semi=True)
        color = COLORS[BAD if text.startswith(i18n.t("ov.alert.nobb")) else WARN]
        px, py, bar = round(12 * s), round(8 * s), max(3, round(4 * s))
        tid = self._text(pad + bar + px, y + py, text, font, COLORS[TEXT], width=W - 2 * pad - bar - 2 * px)
        y1 = c.bbox(tid)[3]
        box = (pad, y, W - pad, y1 + py)
        rect = self._card(box, mix(color, BG, 0.86), mix(color, BG, 0.6), tag="toast")
        edge = c.create_rectangle(pad + 1, y + round(6 * s), pad + 1 + bar, box[3] - round(6 * s), fill=color,
                                  outline=color)
        c.tag_lower(edge, tid)
        c.tag_lower(rect, edge)
        self._live["toast"], self._toast_bottom = tid, y1
        return box[3]

    def _draw_note(self, n, y, pad):
        """Цель на игру — знак продукта: золотая полоса слева и подпись, как карточка цели на сайте."""
        c, s, W = self.canvas, self.scale, self.width
        label_f, text_f = self.font(8, semi=True), self.font(10)
        if n["kind"] != "goal":
            self._hair(y - round(6 * s), pad)
            self._text(pad, y, n["label"].upper(), label_f, DIM)
            y += self.line_h(label_f) + round(2 * s)
            ink = COLORS[WARN] if n["kind"] == "account" else COLORS[MUTED]
            return c.bbox(self._text(pad, y, n["text"], self.font(9), ink, width=W - 2 * pad))[3]
        px, py, bar = round(12 * s), round(9 * s), max(3, round(4 * s))
        x = pad + bar + px
        self._text(x, y + py, n["label"].upper(), label_f, GOLD)
        top = y + py + self.line_h(label_f) + round(3 * s)
        bottom = c.bbox(self._text(x, top, n["text"], text_f, COLORS[TEXT], width=W - pad - px - x))[3] + py
        self._card((pad, y, W - pad, bottom), mix(GOLD, BG, 0.9), mix(GOLD, BG, 0.62))
        c.create_rectangle(pad + 1, y + round(6 * s), pad + 1 + bar, bottom - round(6 * s), fill=GOLD, outline=GOLD)
        return bottom

    def _draw_draft(self, d, y, pad, labelled=True):
        """Пик врагов (пять мест, занятые — портретами) и три совета; без данных — одна приглушённая строка.
        labelled=False — число врагов уже стоит в ячейке верхнего ряда, подпись над портретами не нужна."""
        c, s, W = self.canvas, self.scale, self.width
        if not d["known"]:
            muted_f = self.font(8)
            y -= round(4 * s)
            self._text(pad, y, d["status"], muted_f, DIM)
            return y + self.line_h(muted_f)
        label_f, chip_f = self.font(8, semi=True), self.font(8, semi=True)
        if labelled:
            self._text(pad, y, d["status"], label_f, DIM)
            y += self.line_h(label_f) + round(6 * s)
        gap = round(6 * s)
        slot_w = (W - 2 * pad - 4 * gap) // 5
        slot_h = round(ICON_H["enemy"] * s)
        slots = []
        for e in (d["enemies"] + [None] * 5)[:5]:
            icon = e and e["icon"]
            # портрет героя; пока он не скачан — значок с миникарты, без картинок — подпись
            img = icon and (self._icon(icon.replace("heroes/", "portraits/", 1), ICON_H["enemy"], slot_w)
                            or self._icon(icon, ICON_H["enemy"], slot_w))
            slots.append((e, img or None))
            if img:
                slot_h = max(slot_h, img.height())
        for i, (e, img) in enumerate(slots):
            x = pad + i * (slot_w + gap)
            self._card((x, y, x + slot_w, y + slot_h), TRACK, BORDER if e is None else "", radius=4, tag="slot")
            if img:
                c.create_image(x + slot_w / 2, y + slot_h / 2, image=img, anchor="center")
            elif e:
                self._text(x + slot_w / 2, y + slot_h / 2, e["name"][:7], chip_f, COLORS[MUTED], anchor="center")
        y += slot_h
        line_f = self.font(9, semi=True)
        for k, color in (("pick", GOOD), ("threat", WARN)):
            if d.get(k):
                y = c.bbox(self._text(pad, y + round(8 * s), d[k], line_f, COLORS[color], width=W - 2 * pad))[3]
        if not d["tips"]:
            return y
        y += round(8 * s)
        self._hair(y, pad)
        tip_f, tag_f = self.font(9), self.font(7, semi=True)
        col = pad + round(52 * s)
        for label, tip in zip(draft_labels(), d["tips"]):
            y += round(6 * s)
            self._text(pad, y + round(2 * s), label, tag_f, DIM)
            y = c.bbox(self._text(col, y, tip, tip_f, COLORS[TEXT], width=W - pad - col))[3]
        return y

    def _draw_end(self, end, y, pad):
        """Итог: крипы на 10, 20 и 30-й минуте против темпа профи — три ячейки с разницей и самими числами."""
        title_f = self.font(12, semi=True)
        self._text(pad, y, i18n.t("ov.over"), title_f, COLORS[TEXT])
        y += self.line_h(title_f) + round(8 * self.scale)
        results = [r for r in end["results"] if r["minute"] in (10, 20, 30)]
        if not results:
            self._text(pad, y, i18n.t("ov.over.nodata"), self.font(9), COLORS[MUTED])
            return y + self.line_h(self.font(9))
        cells = []
        for r in results:
            known = r["last_hits"] is not None
            sub = i18n.t("ov.nodata") if not known else ("%d / %d" % (r["last_hits"], r["target"]) if r["target"] is not None
                                                         else i18n.t("ov.lh.word"))
            value = "—" if not known else signed(r["last_hits"] - r["target"]) if r["target"] is not None \
                else str(r["last_hits"])
            cells.append({"label": i18n.t("ov.min", n=r["minute"]), "value": value, "color": r["color"], "sub": sub,
                          "sub_color": MUTED})
        y = self._draw_cells(cells, y, pad)
        note_f = self.font(8)
        self._text(pad, y + round(6 * self.scale), i18n.t("ov.lh.pace"), note_f, DIM)
        return y + round(6 * self.scale) + self.line_h(note_f)

    # --- показ, обновление, цикл ---
    def _patch(self, f):
        """Поменять только изменившиеся тексты (itemconfigure). False — не вышло, нужна полная перерисовка."""
        c = self.canvas
        old = live_texts(self.last)
        for name, (text, color) in live_texts(f).items():
            if old.get(name) == (text, color):
                continue
            item = self._live.get(name)
            if item is None:
                return False
            if color is None:
                c.itemconfigure(item, text=text)
            else:
                c.itemconfigure(item, text=text, fill=COLORS[color])
            if name == "cs_now" and self._pace_at and "cs_pace" in self._live:
                x0, y, font = self._pace_at
                c.coords(self._live["cs_pace"], x0 + self.text_w(font, text), y)
            elif name == "toast" and c.bbox(item)[3] != self._toast_bottom:
                return False  # текст плашки перенёсся на другую строку — меняется высота
        self.stats["patch"] += 1
        return True

    def show(self, visible):
        """Сразу показать или спрятать окно."""
        if visible == self.want:
            return
        self.want = visible
        overlay_trace.emit("window", state="показано" if visible else "спрятано")  # i18n-ok: журнал
        if visible:
            self.root.deiconify()
            make_click_through(self.root)
            self._ensure_topmost(force=True)
        else:
            self.root.withdraw()

    def _ensure_topmost(self, force=False):
        """topmost — при показе; дальше только если флаг пропал или Дота встала выше (чтение, без SetWindowPos)."""
        self.next_topmost_check = time.monotonic() + TOPMOST_CHECK_SEC
        if os.name != "nt":
            if force:
                self.root.attributes("-topmost", True)
            return
        try:
            if self._hwnd is None:
                self._hwnd = wrapper_hwnd(self.root)
            if force or not win_is_topmost(self._hwnd) or win_dota_above(self._hwnd):
                win_set_topmost(self._hwnd)
                if not force:
                    self.stats["topmost_fix"] += 1
        except (AttributeError, OSError):
            pass

    @property
    def hidden(self):
        return not self.want

    def update(self, f):
        """Один такт: по render_plan перерисовать, поменять тексты или ничего; затем показать или спрятать."""
        plan = render_plan(self.last, f, self.drawn_icons == self.icons.version)
        if plan == "full" or (plan == "patch" and not self._patch(f)):
            self.draw(f)
        if plan != "hide":
            self.last = f
        self.show(f["visible"])
        if f is not self._traced and overlay_trace.enabled():
            self._trace_frame(f)

    def _trace_frame(self, f):
        """В журнал: текст кадра, если он изменился; не чаще раза в секунду (следующий такт допишет последний).
        Тиканье часов в шапке изменением не считается: иначе журнал рос бы на строку в секунду."""
        lines = [text for text, _color in f.get("lines") or []]
        header = f.get("header") or {}
        key = (bool(f["visible"]), header.get("hero"), tuple(lines[1:]))
        if key == self._traced_key:
            self._traced = f
            return
        now = time.monotonic()
        if now - self._traced_at < 1.0:
            return
        self._traced, self._traced_key, self._traced_at = f, key, now
        try:
            geometry = self.root.winfo_geometry()
        except Exception:  # noqa: BLE001
            geometry = None
        overlay_trace.emit("frame", visible=bool(f["visible"]), lines=lines, geometry=geometry)

    def render(self):
        try:
            self.update(self.model.frame())
            if self.want and time.monotonic() >= self.next_topmost_check:
                self._ensure_topmost()
            if self.autoreload and time.monotonic() >= self.next_watch:
                self.next_watch = time.monotonic() + RELOAD_CHECK_SEC
                self.check_reload()
        except Exception as exc:  # noqa: BLE001 — ошибка такта не должна останавливать цикл окна
            log_error("render", exc)
        finally:
            self.root.after(RENDER_MS, self.render)

    def check_reload(self):
        current = watched_mtimes(), watched_data()
        previous = self.watch_candidate
        self.watch_candidate = current
        if current == self.watch_base or previous != current:
            return
        with self.model.lock:
            if not self.model.idle():
                return
        if not code_compiles() or not data_ready(current[1]):
            return
        with self.model.lock:
            if should_restart(self.watch_base, current, self.model.idle()):
                self.restart()

    def restart(self):
        """Перезапускаем процесс. Сокет не наследуется, а при сбое execv ресурсы остаются открыты."""
        os.execv(sys.executable, restart_argv())

    def run(self):
        self.root.after(RENDER_MS, self.render)
        self.root.mainloop()


# ---------- запуск ----------

def demo_states(step_sec=60):
    for i in range(0, 33 * 60 // step_sec):
        minute = i * step_sec / 60
        items = {"slot0": {"name": "item_radiance"}} if minute >= 21 else {}
        yield {
            "map": {"clock_time": int(minute * 60), "matchid": "demo",
                    "game_state": PRE_GAME if minute == 0 else IN_GAME},
            "hero": {"name": "npc_dota_hero_spectre", "alive": i % 9 != 8},
            "player": {"last_hits": round(minute * 4.6), "gold": int(minute * 300), "deaths": i // 9},
            "items": items,
        }
    yield {"map": {"clock_time": 33 * 60, "matchid": "demo", "game_state": POST_GAME},
           "hero": {"name": "npc_dota_hero_spectre"}, "player": {"last_hits": 160}, "items": {}}


# ---------- замер производительности (--bench) ----------

def bench_states(minutes=40, rate=4):
    """Пакеты GSI полного матча с частотой rate в секунду: (секунда симуляции, state). Похоже на настоящие:
    provider.timestamp, координаты и здоровье героя меняются в каждом пакете, previously — почти в каждом."""
    phases = [(HERO_SELECTION, 90, None), (STRATEGY_TIME, 30, None), (PRE_GAME, 90, -90),
              (IN_GAME, minutes * 60, 0), (POST_GAME, 30, minutes * 60)]
    t = 0.0
    for gs, dur, clock0 in phases:
        for i in range(dur * rate):
            clock = clock0 + i // rate if clock0 is not None else 0
            gm = max(0, clock) / 60
            st = {"provider": {"name": "Dota 2", "appid": 570, "version": 47, "timestamp": 1700000000 + int(t)},
                  "map": {"name": "start", "matchid": "8000000001", "game_time": clock + 90, "clock_time": clock,
                          "daytime": True, "game_state": gs, "paused": False, "win_team": "none"},
                  "player": {"steamid": "1", "name": "A", "activity": "playing", "kills": int(gm / 6),
                             "deaths": int(gm / 9), "assists": int(gm / 5), "last_hits": int(gm * 5.2),
                             "denies": int(gm), "team_name": "radiant", "gold": int(400 + gm * 180) % 4000,
                             "gpm": 500, "xpm": 600, "commands_issued": i * 3},
                  "hero": {"xpos": i % 500, "ypos": -i % 300, "id": 67, "name": "npc_dota_hero_spectre",
                           "level": min(30, 1 + int(gm / 1.5)), "alive": not 900 < clock < 930,
                           "buyback_cost": 200 + int(gm * 60), "health": 1000 - i % 200, "max_health": 1200,
                           "mana": 300, "max_mana": 400},
                  "items": {("slot%d" % n): {"name": "item_radiance" if n == 0 and clock > 1300 else "empty"}
                            for n in range(9)}}
            st["items"].update({("stash%d" % n): {"name": "empty"} for n in range(6)})
            if gs in (HERO_SELECTION, STRATEGY_TIME):
                st["draft"] = {"activeteam": 2, "pick": True, "team2": {"home_team": True}, "team3": {}}
            if i % rate:
                st["previously"] = {"hero": {"xpos": (i - 1) % 500}}
            yield t, st
            t += 1.0 / rate


def _bench_portraits(sd, n=126, w=64, h=36):
    """Синтетические эталоны: распознавание стоит столько же, сколько с настоящими портретами того же числа."""
    out = {}
    for k in range(n):
        data = bytearray()
        for y in range(h):
            for x in range(w):
                b = ((x // 6) + 2 * (y // 5) + k) % 7
                data += bytes(((k * 37 + x * 2 + b * 29) % 256, (k * 71 + y * 8 + b * 41) % 256,
                               (k * 53 + x + y * 2 + b * 17) % 256))
        out["hero%02d" % k] = sd.Image(w, h, bytes(data))
    return out


def _bench_strip(sd, refs, keys, width=2560, height=100):
    """Полоса 2560×100 с портретами keys в слотах экрана выбора (None — пустой слот, всё None — шум)."""
    if not any(keys):
        import random
        r = random.Random(5)
        return sd.Image(width, height, bytes(r.randrange(256) for _ in range(width * height * 3)))
    pixels = bytearray(bytes((12, 14, 18)) * (width * height))
    for index, (x, y, w, h) in enumerate(sd.LAYOUTS["pick"]):
        if keys[index] is None:
            continue
        x0, y0, x1, y1 = round(x * width), round(y * height), round((x + w) * width), round((y + h) * height)
        small = sd.resize_rgb(sd.crop(refs[keys[index]], sd.REF_CROP), x1 - x0, y1 - y0)
        dark, rw = bytes(round(v * 0.8) for v in small.rgb), (x1 - x0) * 3
        for row in range(y1 - y0):
            start = ((y0 + row) * width + x0) * 3
            pixels[start:start + rw] = dark[row * rw:(row + 1) * rw]
    return sd.Image(width, height, bytes(pixels))


def bench(minutes=40, recognized=True, out=print):
    """Симуляция матча без окна: пакеты GSI 4 раза в секунду через тот же разбор JSON, что у сервера, такт окна
    раз в RENDER_MS (кадр + render_plan) и съёмка экрана с поддельным захватом в тех же окнах, что в жизни.
    Возвращает и печатает процессорное время и счётчики."""
    import tempfile
    from coach import handle_request
    import screen_draft as sd

    refs = _bench_portraits(sd)
    prepared = sd._prepare(refs)
    keys = ["hero%02d" % k for k in range(10)] if recognized else [None] * 10
    strip = _bench_strip(sd, refs, keys)

    def fake_capture(region=None):  # то же, что вернул бы capture_topbar: только нужная часть полосы
        if not region:
            return strip
        x0 = math.floor(region[0] * strip.width)
        x1, h = math.ceil(region[1] * strip.width), math.ceil(region[2] * strip.height)
        rgb = b"".join(strip.rgb[(y * strip.width + x0) * 3:(y * strip.width + x1) * 3] for y in range(h))
        return sd.Image(x1 - x0, h, rgb, ox=x0, fw=strip.width, fh=strip.height)

    class Store:
        def prefetch(self):
            pass

        def features(self):
            return prepared

    class Clock:
        t = 0.0

        def __call__(self):
            return self.t

    clock = Clock()
    with tempfile.TemporaryDirectory(prefix="overlay-bench-") as tmp:
        screen = sd.ScreenDraft(store=Store(), capture=fake_capture, cache_dir=tmp, clock=clock, threaded=False)
    model = OverlayModel(clock=clock, sample_path=None, screen_draft=screen)
    posts = [(t, json.dumps(st).encode()) for t, st in bench_states(minutes)]
    cpu = {"gsi": 0.0, "frame": 0.0, "plan": 0.0, "capture": 0.0}
    plans = {"none": 0, "patch": 0, "full": 0, "hide": 0}
    last, shown, shows, ticks, captures, i = None, False, 0, 0, 0, 0
    next_render = next_capture = 0.0
    end = posts[-1][0] + 1
    pt = time.process_time
    while clock.t < end:
        while i < len(posts) and posts[i][0] <= clock.t:
            c0 = pt()
            handle_request("127.0.0.1", posts[i][1], model)
            cpu["gsi"] += pt() - c0
            i += 1
        if screen.running and not screen.done and clock.t >= next_capture:
            c0 = pt()
            screen.step()
            cpu["capture"] += pt() - c0
            captures += 1
            next_capture = clock.t + sd.CAPTURE_SEC
        if clock.t >= next_render:
            c0 = pt()
            f = model.frame()
            c1 = pt()
            plan = render_plan(last, f)
            if plan != "hide":
                last = f
            if f["visible"] != shown:
                shown, shows = f["visible"], shows + 1
            cpu["frame"] += c1 - c0
            cpu["plan"] += pt() - c1
            plans[plan] += 1
            ticks += 1
            next_render += RENDER_MS / 1000
        clock.t = round(clock.t + 0.05, 3)
    report = {"scenario": "%d мин, враги %s" % (minutes, "распознаются" if recognized else "не распознаются"),  # i18n-ok: замер
              "gsi_posts": len(posts), "gsi_cpu_ms": round(cpu["gsi"] * 1000),
              "gsi_us_per_post": round(cpu["gsi"] / len(posts) * 1e6),
              "window_ticks": ticks, "frame_cpu_ms": round(cpu["frame"] * 1000),
              "plan_cpu_ms": round(cpu["plan"] * 1000), "plans": plans, "show_hide": shows,
              "captures": captures, "capture_cpu_ms": round(cpu["capture"] * 1000),
              "capture_ms_each": round(cpu["capture"] / captures * 1000) if captures else 0}
    out(json.dumps(report, ensure_ascii=False))
    return report


def start_gsi(port, model, token=None, server_cls=GSIServer, sleep=time.sleep, usage=None):
    """Поднимает локальный GSI-сервер с одним повтором; при отказе порта не роняет клиент (и лаунчер)."""
    try:
        return server_cls(("127.0.0.1", port), model, token=token)
    except OSError:
        # В Windows новый процесс может дойти до bind, пока старый ещё освобождает порт.
        sleep(0.5)
    try:
        return server_cls(("127.0.0.1", port), model, token=token)
    except OSError as exc:
        overlay_trace.emit("gsi_bind_fail", port=port, error=type(exc).__name__,
                           code=getattr(exc, "winerror", exc.errno))
        if usage is not None:
            usage.error("gsi", exc)
        return None


def main():
    ap = argparse.ArgumentParser(description="Оверлей Dota 2 по GSI (без чтения памяти игры)")  # i18n-ok: справка разработчика
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--test", action="store_true", help="кадры симуляции в консоль, без окна и сервера")  # i18n-ok: справка разработчика
    g.add_argument("--demo", action="store_true", help="окно на симуляции, без сервера")  # i18n-ok: справка разработчика
    g.add_argument("--bench", action="store_true", help="замер процессорного времени на симуляции 40-минутного матча")  # i18n-ok: справка разработчика
    ap.add_argument("--installed", action="store_true", help="запуск из Windows-клиента")  # i18n-ok: справка разработчика
    ap.add_argument("--x", type=int, default=None, help="отступ окна слева, пиксели")  # i18n-ok: справка разработчика
    ap.add_argument("--y", type=int, default=None, help="отступ окна сверху, пиксели (по умолчанию 30 %% высоты экрана)")  # i18n-ok: справка разработчика
    ap.add_argument("--font", type=int, default=None, help="масштаб оверлея: 12 — обычный, больше — крупнее")  # i18n-ok: справка разработчика
    ap.add_argument("--lang", choices=i18n.LANGS, default=None, help="language of the panel (demo and shots)")
    args = ap.parse_args()
    if args.lang:
        i18n.set_lang(args.lang)
    client = None
    cfg = (load_json(paths.CONFIG_PATH).get("overlay") or {})
    if args.installed:
        from installed import Installed, Panel
        client = Installed(Path(__file__).resolve().parents[3])
        cfg = {**cfg, **client.settings}
        i18n.set_lang(i18n.resolve(client.settings.get("lang", "auto")))  # язык Windows; язык аккаунта подтянется после входа
    x = args.x if args.x is not None else cfg.get("x", 8)
    y = args.y if args.y is not None else cfg.get("y")
    font = args.font or cfg.get("font", 12)
    alpha = cfg.get("alpha", 1.0)           # 1.0 — непрозрачно; в config.json стоит 0.87 (фон просвечивает)
    capture = cfg.get("capture", True) is not False  # false — не снимать экран ради пиков врагов
    publish = cfg.get("publish", True) is not False  # false — не публиковать катку на сайт сразу после игры

    if args.bench:
        bench(recognized=True)
        bench(recognized=False)
        return

    if args.test:
        # Консоль Windows (cp1251) не знает «−», а PYTHONIOENCODING встроенный Python сборки не читает.
        sys.stdout.reconfigure(encoding="utf-8")
        model = OverlayModel()
        for st in demo_states(step_sec=120):
            model.handle(st)
            print(json.dumps([t for t, _ in model.frame()["lines"]], ensure_ascii=False))
        return

    lower_process_priority()
    if not args.demo and cfg.get("trace", True) is not False:  # журнал оверлея; "trace": false в настройках выключает
        overlay_trace.configure(os.path.join(paths.LOG_DIR, overlay_trace.NAME))
        try:
            import ctypes
            metrics = ctypes.windll.user32.GetSystemMetrics
            screen = [metrics(0), metrics(1)]
        except Exception:  # noqa: BLE001
            screen = None
        try:
            from version import VERSION
        except ImportError:
            VERSION = None
        overlay_trace.emit("start", version=VERSION, installed=bool(client), pid=os.getpid(), screen=screen,
                           settings={k: cfg.get(k) for k in ("x", "y", "font", "alpha", "capture", "winprob",
                                                             "usage", "gsi_port", "capture_debug", "capture_window")
                                     if k in cfg})
    screen_draft = None
    if not args.demo and os.name == "nt" and capture:
        import screen_draft as screen_draft_module
        from screen_draft import ScreenDraft
        screen_draft_module.WINDOW_CAPTURE = cfg.get("capture_window") is not False
        screen_draft = ScreenDraft(debug=cfg.get("capture_debug") is True, on_error=log_error)
        screen_draft.store.prefetch()  # Готовим эталоны заранее. Съёмка по-прежнему запускается только по фазе GSI.
    publisher = publish_after_game if publish and not args.demo and client is None else None
    chance_on = cfg.get("winprob", True) is not False  # false — без строки шанса победы
    reporter = usage = ender = None
    if client and not args.demo:  # установленный клиент сам сообщает серверу о конце матча
        from version import VERSION as client_version
        reporter, usage, ender = server_senders(client, client_version, screen_draft is not None, chance_on)
        reporter.flush()  # накопленное с прошлого раза
        usage.flush()
        client.stats = usage
        global ERROR_SINK
        ERROR_SINK = usage.error
    me = client.me if client and not args.demo else None
    model = OverlayModel(screen_draft=screen_draft, publisher=publisher,
                         winprob_model=winprob.load() if chance_on else None,
                         ender=ender, me_refresh=me.refresh if me else None,
                         linker=client.stats.game_link if client and not args.demo else None)
    if model.book is not None:
        overlay_trace.emit("catalog", version=model.book.catalog.version, heroes=len(model.book.catalog.index["heroes"]))
    if me is not None:
        me.log = lambda text: overlay_trace.emit("error", where="client_me", error=text)
        me.on_update = model.set_me
        if me.data:
            model.set_me(me.data)  # кэш прошлого запуска: цель видна и без сети
    win = OverlayWindow(model, x=x, y=y, font_size=font, alpha=alpha, autoreload=not args.demo and client is None)
    server = None
    if args.demo:
        def feed():
            for st in demo_states():
                model.handle(st)
                time.sleep(1)
            time.sleep(5)
            win.root.after(0, win.root.destroy)
        threading.Thread(target=feed, daemon=True).start()
    else:
        token = client.gsi_token if client else os.environ.get("DOTA_GSI_TOKEN")
        port = client.settings["gsi_port"] if client else PORT
        server = start_gsi(port, model, token=token, usage=usage)
        if server is not None:
            threading.Thread(target=server.serve_forever, name="gsi", daemon=True).start()
    if client:
        def idle():
            with model.lock:
                return model.idle()

        def gsi_status():
            with model.lock:
                if model.seen_at is None:
                    return i18n.t("gsi.first")
                if model.clock() - model.seen_at > STALE_SEC:
                    return i18n.t("gsi.stale")
                if model._game_state in DRAFT_STATES:
                    return i18n.t("gsi.draft")
                if model._game_state == IN_GAME:
                    return i18n.t("gsi.match")
                return i18n.t("gsi.connected")

        def overlay_seen():
            return bool(screen_draft is not None and screen_draft.picks().get("overlay"))

        Panel(win.root, client, idle, gsi_status=gsi_status, matchend=reporter, overlay_seen=overlay_seen)
    try:
        win.run()
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    return client.exit_code if client else 0


if __name__ == "__main__":
    sys.exit(main())
