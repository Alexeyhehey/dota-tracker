"""Шанс победы: по драфту до горна и по счёту убийств в игре. Коэффициенты — docs/data/winprob.json
(подгоняет tools/winprob_fit.py на матчах OpenDota). Считается только из того, что игрок и так видит на экране."""
import json
import math
import os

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


def chance(model, radiant, mine, enemies, minute=None, kill_diff=0):
    """Вероятность победы своей команды. mine, enemies — id известных героев; minute None — до горна (только драфт);
    kill_diff — свой счёт убийств минус чужой."""
    side = 1 if radiant else -1
    if minute is None:
        w = model["draft"]["heroes"]
        z = side * model["draft"]["bias"] + sum(w.get(str(h), 0) for h in mine) - sum(w.get(str(h), 0) for h in enemies)
    else:
        live = model["live"]
        t = min(max(minute, 0), live["max_min"]) / live["max_min"]
        z = side * live["bias"] + kill_diff * (live["kills"] + live["kills_time"] * t)
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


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
