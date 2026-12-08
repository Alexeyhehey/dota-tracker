"""Шанс победы: по драфту до горна и по счёту убийств в игре. Коэффициенты — docs/data/winprob.json
(подгоняет tools/winprob_fit.py на матчах OpenDota). Считается только из того, что игрок и так видит на экране."""
import json
import math
import os
import re

try:
    import paths
except ImportError:
    from . import paths

PATH = os.path.join(paths.DATA_DIR, "winprob.json")
FIGHT_DEATHS = 3   # драка: столько смертей героев…
FIGHT_SEC = 30     # …за столько секунд игрового времени
FIGHT_SHOW = 45    # сколько секунд после драки показывать её вклад


def load(path=PATH):
    """Модель или None, если файла нет либо он не того вида."""
    try:
        with open(path, encoding="utf-8") as f:
            model = json.load(f)
        float(model["draft"]["bias"]), float(model["live"]["kills"]), model["draft"]["heroes"].items()
        return model
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def chance(model, radiant, mine, enemies, minute=None, kill_diff=0, objective_logit=0):
    """Вероятность победы своей команды. mine, enemies — id известных героев; minute None — до горна (только драфт);
    kill_diff — свой счёт убийств минус чужой."""
    side = 1 if radiant else -1
    if minute is None:
        w = model["draft"]["heroes"]
        z = side * model["draft"]["bias"] + sum(w.get(str(h), 0) for h in mine) - sum(w.get(str(h), 0) for h in enemies)
    else:
        live = model["live"]
        t = min(max(minute, 0), live["max_min"]) / live["max_min"]
        z = side * live["bias"] + kill_diff * (live["kills"] + live["kills_time"] * t) + objective_logit
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


# Small, capped heuristic adjustment of the score model from confirmed, public map objectives.
TOWER_LOGIT = 0.14
BARRACKS_LOGIT = 0.24
ROSHAN_LOGIT = 0.20
ROSHAN_EFFECT_SEC = 300
OBJECTIVE_LOGIT_CAP = 0.9
EVENT_SHOW_SEC = 12
TOWER = re.compile(r"dota_(goodguys|badguys)_tower[1-4]_(top|mid|bot)")
BARRACKS = re.compile(r"(good|bad)_rax_(range|melee)_(top|mid|bot)")


def opponent(side):
    return "dire" if side == "radiant" else "radiant"


class Objectives:
    """Map events from GSI. An omitted entity is never treated as destroyed."""

    def __init__(self):
        self.alive = set()
        self.destroyed = {}
        self.roshan = None
        self.last_roshan_time = None

    def feed(self, state, clock, side):
        events = []
        buildings = state.get("buildings")
        # Игроку Dota отдаёт только здания своей команды (матч 08.12: за 45 минут победы — четыре «башня команды»
        # и ни одной вражеской). Счёт по одной стороне лишь занижал бы шанс, поэтому здания учитываются,
        # когда в пакете есть обе команды (наблюдатель, реплей).
        if isinstance(buildings, dict) and all(isinstance(buildings.get(owner), dict) for owner in ("radiant", "dire")):
            for owner in ("radiant", "dire"):
                team = buildings.get(owner)
                if not isinstance(team, dict):
                    continue
                for name, detail in team.items():
                    kind = "tower" if TOWER.fullmatch(name) else "barracks" if BARRACKS.fullmatch(name) else None
                    if kind is None or not isinstance(detail, dict) or type(detail.get("health")) is not int:
                        continue
                    key = owner, name
                    if key in self.destroyed:
                        continue
                    if detail["health"] > 0:
                        self.alive.add(key)
                    elif detail["health"] == 0 and key in self.alive:
                        self.alive.remove(key)
                        self.destroyed[key] = kind
                        subject = "башня" if kind == "tower" else "казармы"
                        events.append(subject + (" врага" if owner != side else " команды"))

        game_time = (state.get("map") or {}).get("game_time")
        seen = state.get("events")
        if isinstance(seen, list) and type(game_time) is int:
            for event in seen:
                if not isinstance(event, dict) or event.get("event_type") != "roshan_killed":
                    continue
                when = event.get("game_time")
                if (type(when) is not int or not 0 <= game_time - when <= 15
                        or self.last_roshan_time is not None and when <= self.last_roshan_time):
                    continue
                self.last_roshan_time = when
                team = {"2": "radiant", "3": "dire"}.get(str(event.get("killed_by_team")))
                team = team or str(event.get("killed_by_team") or "").casefold()
                self.roshan = (team, clock - (game_time - when))
                events.append("Рошан")
        return tuple(dict.fromkeys(events))

    def logit(self, clock, side):
        value = sum((1 if owner != side else -1) * (TOWER_LOGIT if kind == "tower" else BARRACKS_LOGIT)
                    for (owner, _), kind in self.destroyed.items())
        if self.roshan is not None:
            team, at = self.roshan
            age = clock - at
            if team in ("radiant", "dire") and 0 <= age < ROSHAN_EFFECT_SEC:
                value += (1 if team == side else -1) * ROSHAN_LOGIT * (1 - age / ROSHAN_EFFECT_SEC)
        return max(-OBJECTIVE_LOGIT_CAP, min(OBJECTIVE_LOGIT_CAP, value))


class Fights:
    """Замечает драку (FIGHT_DEATHS смертей за FIGHT_SEC) и помнит, насколько она сдвинула шанс."""

    def __init__(self):
        self.deaths = []    # (секунда игры, шанс до этой смерти, 1 — погиб враг)
        self.score = None   # (свой счёт, чужой счёт) в прошлом пакете
        self.last = None    # {"at": секунда, "delta": сдвиг шанса, "won": смертей врага, "lost": своих}

    def feed(self, clock, own, enemy, before, after):
        """Новый счёт: own/enemy — убийства своей и чужой команды, before/after — шанс до и после этого пакета."""
        if self.score is not None and (own < self.score[0] or enemy < self.score[1]):
            self.deaths.clear()
            self.last = None
            self.score = None
        if self.score is not None and (own, enemy) != self.score:
            self.deaths = [d for d in self.deaths if clock - d[0] <= FIGHT_SEC]
            won, lost = max(0, own - self.score[0]), max(0, enemy - self.score[1])
            self.deaths += [(clock, before, 1)] * won + [(clock, before, 0)] * lost
            if len(self.deaths) >= FIGHT_DEATHS:
                killed = sum(d[2] for d in self.deaths)
                self.last = {"at": clock, "delta": after - self.deaths[0][1], "won": killed,
                             "lost": len(self.deaths) - killed}
        self.score = (own, enemy)

    def recent(self, clock):
        """Последняя драка, если она была не раньше FIGHT_SHOW секунд назад."""
        return self.last if self.last and 0 <= clock - self.last["at"] <= FIGHT_SHOW else None
