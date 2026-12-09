"""Каталог героев в клиенте (hero_catalog) и личное из client/me (client_me) в оверлее."""
import copy
import json
import os
import tempfile
import time
import unittest

from tracker import account, client_me, hero_catalog, i18n, overlay
from tracker.coach import load_json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "catalog_v1")  # ужатый каталог v1 сервера: 6 героев
OLD_CONFIG = load_json(os.path.join(ROOT, "config.json"))          # то, что лежало в ZIP 0.1.12
OLD_BENCH = load_json(os.path.join(ROOT, "docs", "data", "bench.json"))
LESHA = {67: "spectre", 8: "juggernaut", 104: "legion_commander", 44: "phantom_assassin"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def game(key, steps):
    """Пакеты GSI матча героем key: (минута, добито, купленный предмет или None)."""
    items = {}
    for minute, lh, item in steps:
        if item:
            items["slot%d" % len(items)] = {"name": "item_" + item}
        yield {"map": {"clock_time": minute * 60, "matchid": "5",
                       "game_state": overlay.IN_GAME if minute > 0 else overlay.PRE_GAME},
               "hero": {"name": "npc_dota_hero_" + key, "alive": True},
               "player": {"last_hits": lh, "deaths": 0}, "items": dict(items)}


STEPS = ((-0.5, 0, None), (0.5, 2, None), (6, 40, "power_treads"), (13, 90, None), (17, 120, "radiance"),
         (22, 150, "bfury"), (28, 200, "manta"), (36, 260, None))


def model(catalog=None, **kw):
    clock = Clock()
    m = overlay.OverlayModel(config=kw.pop("config", OLD_CONFIG), bench=kw.pop("bench", OLD_BENCH), levels={},
                             last_goals={}, item_ru={}, clock=clock, sample_path=None, catalog=catalog, **kw)
    return m, clock


def frames(m, clock, key, steps=STEPS):
    out = []
    for st in game(key, steps):
        clock.t += 1
        m.handle(st)
        out.append(m.frame())
    return out


def shape(f):
    """Что игрок видит, без чисел профи (каталог свежее bench.json 0.1.12: медианы крипов и минуты сдвинулись)."""
    stage = f.get("stage")
    return {"hero": f["header"]["hero"] if f["header"] else None,
            "stage": stage and {k: stage[k] for k in ("n", "of", "span", "mode", "goal")}
            | {"items": [(c["key"], c["done"]) for c in stage["items"]],
               "next": stage["next"] and stage["next"]["key"]},
            "item": f.get("item") and (f["item"]["icon"], f["item"]["state"]),
            "cs": bool(f.get("cs")), "note": f.get("note")}


class LeshaHeroesTest(unittest.TestCase):
    """Четыре героя Лёши из каталога ведут себя в оверлее как с config.json и bench.json из ZIP 0.1.12."""

    def setUp(self):
        i18n.set_lang("ru")
        self.addCleanup(i18n.set_lang, "ru")
        self.catalog = hero_catalog.load(FIXTURE)

    def test_same_frames_as_before(self):
        for hid, key in LESHA.items():
            with self.subTest(hero=key):
                old = [shape(f) for f in frames(*model(), key)]
                new = [shape(f) for f in frames(*model(self.catalog), key)]
                self.assertEqual(old, new)
                self.assertTrue(any(f["stage"] for f in new), key)

    def test_catalog_wins_over_old_files(self):
        m, clock = model(self.catalog)
        frames(m, clock, "spectre", STEPS[:3])
        self.assertEqual(m.bench["heroes"].get("67")["n"], 265)   # из каталога, в bench.json — 271


class CatalogHeroTest(unittest.TestCase):
    def setUp(self):
        i18n.set_lang("ru")
        self.catalog = hero_catalog.load(FIXTURE)

    def test_auto_pack_has_targets_without_stages(self):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        fs = frames(m, clock, "slark", ((0.5, 3, None), (8, 50, None)))
        self.assertIsNone(fs[-1]["stage"])
        self.assertEqual(fs[-1]["item"]["icon"], "items/diffusal_blade")
        self.assertEqual(fs[-1]["item"]["pro"], "12:54")
        self.assertIsNotNone(fs[-1]["cs"]["pace"])     # ориентир крипов роли

    def test_hero_missing_everywhere_shows_only_basics(self):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        f = frames(m, clock, "axe", ((8, 50, None),))[-1]
        self.assertTrue(f["visible"])
        self.assertIsNone(f["item"])
        self.assertIsNone(f["cs"]["pace"])

    def test_no_catalog_folder_keeps_old_files(self):
        self.assertIsNone(hero_catalog.load(os.path.join(ROOT, "catalog")))  # в git-клоне — только авторские части
        self.assertIsNone(hero_catalog.load(None))


def read_pack(hid):
    with open(os.path.join(FIXTURE, "heroes", "%d.json" % hid), encoding="utf-8") as f:
        return json.load(f)


def pack_with_builds():
    pack = read_pack(114)
    role = pack["roles"]["1"]
    role["builds"] = [
        {"core": "echo_sabre", "default": True, "n": 300, "share": 0.4, "timing": {"echo_sabre": 13.0},
         "key_items": ["power_treads", "echo_sabre", "desolator"]},
        {"core": "radiance", "n": 98, "share": 0.13, "timing": {"radiance": 16.6, "black_king_bar": 26.0},
         "key_items": ["power_treads", "radiance", "black_king_bar"]}]
    return pack


class HeroSetupTest(unittest.TestCase):
    def test_auto_role_default(self):
        hcfg, bench = hero_catalog.hero_setup(pack_with_builds())
        self.assertEqual((hcfg["core"], hcfg["stages"], hcfg["lane_role"]), ("echo_sabre", [], 1))
        self.assertEqual(bench["timing"]["echo_sabre"], 13.0)

    def test_player_build_takes_variant(self):
        hcfg, bench = hero_catalog.hero_setup(pack_with_builds(), 1, {"core": "radiance", "timing": 16.6})
        self.assertEqual(hcfg["core"], "radiance")
        self.assertEqual(hcfg["key_items"], ["power_treads", "radiance", "black_king_bar"])
        self.assertEqual((bench["timing"]["radiance"], bench["timing"]["black_king_bar"]), (16.6, 26.0))

    def test_own_median_when_catalog_has_no_variant(self):
        hcfg, bench = hero_catalog.hero_setup(pack_with_builds(), 1,
                                              {"core": "maelstrom", "timing": 15.5, "catalog": False})
        self.assertEqual((hcfg["core"], bench["timing"]["maelstrom"]), ("maelstrom", 15.5))

    def test_position_picks_role(self):
        hcfg, bench = hero_catalog.hero_setup(pack_with_builds(), 2)
        self.assertEqual((hcfg["core"], hcfg["lane_role"], bench["n"]), ("diffusal_blade", 2, bench["n"]))
        self.assertEqual(bench["lane_role"], 2)

    def test_authored_other_build_drops_stages(self):
        pack = read_pack(67)
        hcfg, _ = hero_catalog.hero_setup(pack, 1, {"core": "bfury", "timing": 17.5})
        self.assertEqual((hcfg["core"], hcfg["stages"]), ("bfury", []))
        same, _ = hero_catalog.hero_setup(pack, 1, {"core": "radiance", "timing": 18.2})
        self.assertEqual(len(same["stages"]), 3)

    def test_authored_build_variant_has_own_stages(self):
        pack = read_pack(67)
        stages = [{"until": None, "mode": "агрессивно", "goal": "x", "items": ["bfury"]}]
        pack["authored"]["builds"] = {"bfury": {"key_items": ["power_treads", "bfury"], "stages": stages}}
        hcfg, _ = hero_catalog.hero_setup(pack, 1, {"core": "bfury"})
        self.assertEqual((hcfg["core"], hcfg["stages"], hcfg["key_items"]), ("bfury", stages, ["power_treads", "bfury"]))

    def test_authored_ignored_on_other_position(self):
        pack = read_pack(104)
        hcfg, _ = hero_catalog.hero_setup(pack, 3)
        self.assertTrue(hcfg["stages"])
        other, bench = hero_catalog.hero_setup(pack, 2)  # роли 2 в пакете нет: ориентиры роли 3, этапов нет
        self.assertEqual((other["stages"], bench["lane_role"]), ([], 3))


ME = {"account_id": 1181004633, "name": "Серёга", "lang": "ru", "catalog_version": "v2",
      "heroes": [{"hero_id": 114, "pos": 1, "build": {"core": "radiance", "timing": 16.6, "catalog": True},
                  "goal": {"rule_id": "R-CORE", "kind": "item", "target": 16.6, "item": "radiance",
                           "text": "Radiance к 16:36", "match_id": 8123456789}},
                 {"hero_id": 93, "pos": 1, "build": None, "goal": None}]}


class PersonalOverlayTest(unittest.TestCase):
    def setUp(self):
        i18n.set_lang("ru")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = os.path.join(tmp.name, "catalog")
        os.makedirs(os.path.join(folder, "heroes"))
        for name in ("index.json", os.path.join("heroes", "93.json")):
            with open(os.path.join(FIXTURE, name), encoding="utf-8") as src, \
                    open(os.path.join(folder, name), "w", encoding="utf-8") as dst:
                dst.write(src.read())
        with open(os.path.join(folder, "heroes", "114.json"), "w", encoding="utf-8") as f:
            json.dump(pack_with_builds(), f)
        self.catalog = hero_catalog.load(folder)

    def test_goal_before_horn_and_build_core(self):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        before = frames(m, clock, "monkey_king", ((-0.5, 0, None),))[-1]
        self.assertIsNone(before["note"])
        self.assertEqual(before["stage"], None)
        m.set_me(client_me.clean(ME))
        clock.t += 1
        f = m.frame()
        self.assertEqual(f["note"], {"kind": "goal", "label": i18n.t("ov.goal"), "text": "Radiance к 16:36"})
        f = frames(m, clock, "monkey_king", ((10, 70, None),))[-1]
        self.assertEqual((f["item"]["icon"], f["item"]["pro"]), ("items/radiance", "16:36"))
        self.assertIsNone(f["note"])      # после горна цель уходит, как раньше

    def test_without_me_default_build(self):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        f = frames(m, clock, "monkey_king", ((10, 70, None),))[-1]
        self.assertEqual(f["item"]["icon"], "items/echo_sabre")

    def test_unlink_clears_personal(self):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        m.set_me(client_me.clean(ME))
        m.set_me(None)
        f = frames(m, clock, "monkey_king", ((-0.5, 0, None), (10, 70, None)))
        self.assertIsNone(f[0]["note"])
        self.assertEqual(f[1]["item"]["icon"], "items/echo_sabre")

    def test_me_requested_after_match_and_at_draft(self):
        asked = []
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}},
                         me_refresh=lambda: asked.append(1) or True)
        frames(m, clock, "monkey_king", ((10, 70, None),))
        m.handle({"map": {"matchid": "5", "game_state": overlay.POST_GAME, "clock_time": 1800},
                  "hero": {"name": "npc_dota_hero_monkey_king"}, "player": {}})
        self.assertEqual(len(asked), 1)
        m.handle({"map": {"matchid": "6", "game_state": overlay.HERO_SELECTION, "clock_time": 0}, "player": {}})
        self.assertEqual(len(asked), 2)
        m.handle({"map": {"matchid": "6", "game_state": overlay.HERO_SELECTION, "clock_time": -5}, "player": {}})
        self.assertEqual(len(asked), 2)   # тот же драфт — второй раз не спрашиваем


class BetaNoticeTest(unittest.TestCase):
    """Волна 2: client/me сообщает о согласии и месте в бете; старый сервер полей не шлёт — молчим."""

    def setUp(self):
        i18n.set_lang("ru")
        self.catalog = hero_catalog.load(FIXTURE)

    def frame(self, me, minute=-0.5):
        m, clock = model(self.catalog, config={"heroes": {}, "goals": {}}, bench={"heroes": {}})
        m.set_me(client_me.clean(me))
        return frames(m, clock, "monkey_king", ((minute, 0, None),))[-1]

    def test_clean_keeps_beta_fields_only_when_sent(self):
        self.assertNotIn("consent_needed", client_me.clean(ME))
        data = client_me.clean({**ME, "consent_needed": True, "seat": False, "queue": 7})
        self.assertEqual((data["consent_needed"], data["seat"], data["queue"]), (True, False, 7))
        bad = client_me.clean({**ME, "consent_needed": "yes", "seat": 1, "queue": -3})
        self.assertFalse({"consent_needed", "seat", "queue"} & set(bad))

    def test_notice(self):
        self.assertIsNone(client_me.notice(client_me.clean(ME)))
        self.assertIsNone(client_me.notice({**ME, "consent_needed": False, "seat": True, "queue": None}))
        self.assertEqual(client_me.notice({**ME, "consent_needed": True, "seat": False}), {"kind": "consent"})
        self.assertEqual(client_me.notice({**ME, "seat": False, "queue": 4}), {"kind": "queue", "n": 4})
        self.assertEqual(client_me.notice_text({"kind": "queue", "n": 4}), "Бета по приглашениям: ты в очереди №4")
        self.assertEqual(client_me.notice_text({"kind": "queue", "n": None}), i18n.t("acc.queue.none"))

    def test_overlay_before_horn(self):
        f = self.frame({**ME, "consent_needed": True, "seat": True, "queue": None})
        self.assertEqual(f["note"]["kind"], "account")
        self.assertEqual(f["note"]["text"], "Прими условия на сайте — без этого разбор не идёт")
        self.assertEqual(self.frame({**ME, "seat": False, "queue": 12})["note"]["text"],
                         "Бета по приглашениям: ты в очереди №12")
        self.assertIsNone(self.frame({**ME, "consent_needed": True}, minute=5)["note"])  # после горна — нет
        self.assertEqual(self.frame(ME)["note"]["kind"], "goal")  # старый сервер: цель, как раньше


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class ClientMeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "client_me.json")
        self.replies = []
        self.clock = FakeClock()

    def fetch(self, server, token_path):
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return copy.deepcopy(reply)

    def me(self):
        return client_me.ClientMe("https://example.test", "token", self.path, fetch=self.fetch, clock=self.clock)

    def test_clean_drops_bad_fields(self):
        raw = copy.deepcopy(ME)
        raw["heroes"] += [{"hero_id": "7"}, {"hero_id": 5, "pos": 9, "build": {"core": "../x"},
                                              "goal": {"text": 5}}, "junk"]
        data = client_me.clean(raw)
        self.assertEqual([h["hero_id"] for h in data["heroes"]], [114, 93, 5])
        self.assertEqual(data["heroes"][2], {"hero_id": 5, "pos": None, "build": None, "goal": None})
        self.assertEqual(data["heroes"][0]["build"], {"core": "radiance", "timing": 16.6, "catalog": True})
        self.assertIsNone(client_me.clean({"heroes": []}))

    def test_cache_survives_restart_and_offline(self):
        self.replies = [ME, OSError("нет сети")]
        me = self.me()
        self.assertIsNone(me.data)
        me.request()
        again = self.me()           # новый запуск без сети
        self.assertEqual(again.data["heroes"][0]["goal"]["text"], "Radiance к 16:36")
        with self.assertRaises(OSError):
            again.request()
        self.assertEqual(again.data["heroes"][0]["hero_id"], 114)
        self.assertEqual(self.me().data, again.data)

    def test_unlinked_forgets_cache(self):
        self.replies = [ME, account.Unlinked("x")]
        me = self.me()
        seen = []
        me.on_update = seen.append
        me.request()
        with self.assertRaises(account.Unlinked):
            me.request()
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual((seen[0]["account_id"], seen[1]), (1181004633, None))

    def test_unlink_during_request_does_not_bring_cache_back(self):
        """Рецензия w2, находка 3: ответ запроса, начатого до отвязки, не пишет кэш и не зовёт on_update."""
        import threading
        gate, started = threading.Event(), threading.Event()
        me = self.me()
        seen = []
        me.on_update = seen.append

        def slow(server, token_path):
            started.set()
            gate.wait(5)
            return copy.deepcopy(ME)

        me.fetch = slow
        self.assertTrue(me.refresh())
        self.assertTrue(started.wait(5))
        me.forget()
        gate.set()
        for _ in range(500):
            if not me._running:
                break
            time.sleep(0.01)
        self.assertFalse(me._running)
        self.assertFalse(os.path.exists(self.path))
        self.assertIsNone(me.data)
        self.assertEqual(seen, [None])
        self.replies = [ME]
        me.fetch = self.fetch
        me.request()                      # новая привязка — новый ответ сохраняется как обычно
        self.assertTrue(os.path.exists(self.path))

    def test_refresh_not_more_than_every_two_minutes(self):
        self.replies = [ME, ME, ME]
        me = self.me()
        done = []
        me.on_update = done.append

        def wait():
            for _ in range(200):
                if not me._running:
                    return
                time.sleep(0.01)

        self.assertTrue(me.refresh())
        wait()
        self.clock.t += 119
        self.assertFalse(me.refresh())
        self.clock.t += 2
        self.assertTrue(me.refresh())
        wait()
        self.assertEqual(len(done), 2)


if __name__ == "__main__":
    unittest.main()
