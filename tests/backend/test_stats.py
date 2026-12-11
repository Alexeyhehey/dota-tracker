"""Этап 3 «Статистика»: миграция 5, белый список событий, приём, goal_result, свёртка, /admin, резервные копии."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
import unittest.mock
from types import SimpleNamespace

from server import admin, backup, beta, db as dbm, devices, jobs, pipeline, usage

try:
    from backend.test_server import STEAM_ID, ServerCase
except ImportError:  # запуск как tests.test_stats
    from tests.backend.test_server import STEAM_ID, ServerCase

AID = STEAM_ID - 76561197960265728
DAY = 86400
# чего не собираем никогда (раздел 4): ни под какими именами полей
FORBIDDEN = {"ip": "203.0.113.9", "addr": "203.0.113.9", "hwid": "ABC-123", "machine": "PC-1", "gpu": "RX 5700 XT",
             "resolution": "2560x1440", "screen": [2560, 1440], "processes": ["dota2.exe"], "screenshot": "aGk=",
             "chat": "gg", "text": "привет", "path": "C:\\Users\\x", "user_id": 1, "account_id": 5, "day": 1}


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


class DbCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.cfg = SimpleNamespace(db=os.path.join(tmp.name, "db", "t.db"), data=os.path.join(tmp.name, "data"))
        os.makedirs(os.path.dirname(self.cfg.db))
        self.db = dbm.connect(self.cfg.db)
        self.addCleanup(self.db.close)
        dbm.migrate(self.db)
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 1000, 1000)",
                        (STEAM_ID, AID))
        self.db.execute("UPDATE users SET beta=created, consent_version=?", (beta.CONSENT_VERSION,))  # игрок беты с согласием
        self.uid = self.db.execute("SELECT id FROM users").fetchone()[0]

    def rows(self, kind=None):
        q = "SELECT user_id, day, kind, props FROM usage" + (" WHERE kind=?" if kind else "") + " ORDER BY id"
        return [(r[0], r[1], r[2], json.loads(r[3])) for r in self.db.execute(q, (kind,) if kind else ())]


class TestMigration5(unittest.TestCase):
    def test_from_stage2_base_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                for n, script in enumerate(dbm.MIGRATIONS[:4], 1):
                    db.executescript("BEGIN;" + script + "COMMIT;")
                    db.execute(f"PRAGMA user_version={n}")
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (1, 2, 3, 3)")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
                db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (NULL, 1, 'visit', '{}')")
                db.execute("INSERT INTO usage_daily(day, kind, users, events) VALUES (1, 'visit', 0, 1)")
                self.assertEqual(db.execute("SELECT key FROM usage_daily").fetchone()[0], "")
            finally:
                db.close()


class TestClean(unittest.TestCase):
    def test_whitelist(self):
        self.assertEqual(usage.clean("visit", {"section": "hero", "mode": "simple", **FORBIDDEN}),
                         {"section": "hero", "mode": "simple"})
        self.assertEqual(usage.clean("visit", {"section": "hero", "mode": "huge"}), {"section": "hero"})
        self.assertIsNone(usage.clean("visit", {"section": "admin"}))
        self.assertIsNone(usage.clean("visit", {}))
        self.assertIsNone(usage.clean("keylog", {"x": 1}))
        self.assertIsNone(usage.clean("visit", ["section"]))
        self.assertEqual(usage.clean("goal_shown", {"match_id": 8123, "rule_id": "R-CS10"}),
                         {"match_id": 8123, "rule_id": "R-CS10"})
        for bad in ({"match_id": "8123", "rule_id": "R-CS10"}, {"match_id": 1, "rule_id": "x" * 30},
                    {"match_id": True, "rule_id": "R-CS10"}, {"match_id": 0, "rule_id": "R-CS10"}):
            self.assertIsNone(usage.clean("goal_shown", bad), bad)
        self.assertEqual(usage.clean("client_error", {"version": "0.2.1", "place": "capture",
                                                      "code": "OSError", "message": "C:\\Users\\x\\a.bmp"}),
                         {"version": "0.2.1", "place": "capture", "code": "OSError"})
        self.assertIsNone(usage.clean("client_error", {"place": "capture", "code": "C:\\Users\\x"}))
        self.assertEqual(usage.clean("client_update", {"from": "0.2.0", "to": "0.2.1", "ok": True}),
                         {"from": "0.2.0", "to": "0.2.1", "ok": True})
        self.assertEqual(usage.clean("overlay_match", {"match_id": 5, "picks": "yes", "winprob": False}),
                         {"match_id": 5, "winprob": False})

    def test_trailing_newline_rejected(self):
        self.assertIsNone(usage.clean("goal_shown", {"match_id": 1, "rule_id": "R-CS10\n"}))
        self.assertIsNone(usage.clean("client_error", {"place": "gsi", "code": "KeyError\n"}))
        self.assertEqual(usage.clean("client_error", {"place": "gsi", "code": "KeyError", "version": "0.2.1\n"}),
                         {"place": "gsi", "code": "KeyError"})

    def test_spec_has_no_forbidden_fields(self):
        fields = {f for spec in usage.KINDS.values() for f in spec}
        self.assertFalse(fields & set(FORBIDDEN))
        self.assertEqual(set(usage.KINDS), {"visit", "goal_shown", "goal_result", "overlay_match", "client_error",
                                            "client_update", "game_link"})


def flag(rid, sev="warn", **ev):
    return {"id": rid, "sev": sev, "text": "текст", "ev": ev}


class TestGoal(DbCase):
    def snap(self, matches, heroes=None):
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": matches, "heroes": heroes or {}})

    def test_goal_of_same_as_site(self):
        m = {"d": 8, "parsed": True, "lh5": [10, 30], "flags": [flag("R-CS10", "warn", pro_p50=50.2),
                                                                 flag("R-DEATHS", "bad")]}
        self.assertEqual(usage.goal_of(m), {"rule_id": "R-DEATHS", "kind": "d", "target": 7})  # bad раньше warn
        self.assertEqual(usage.goal_of(m, 4)["target"], 4)  # личная цель меньше смертей в матче
        self.assertEqual(usage.goal_of(m, 9)["target"], 7)
        m["flags"] = [flag("R-CS10", "warn", pro_p50=50.2)]
        self.assertEqual(usage.goal_of(m), {"rule_id": "R-CS10", "kind": "lh", "minute": 10, "target": 51})
        m["parsed"] = False  # крипов по минутам нет: сайт такую цель не показывает
        self.assertIsNone(usage.goal_of(m))
        m = {"parsed": True, "buys": {"radiance": 21.0}, "flags": [flag("R-CORE", item="radiance", pro_median=18.2)]}
        self.assertEqual(usage.goal_of(m)["target"], 18.2)
        self.assertIsNone(usage.goal_of({"gpm": 400, "flags": [flag("R-GPM", "good", baseline=500)]}))

    def test_goal_of_support_same_as_site(self):
        # позиции 4–5: R-KP → kp матча и личная норма (без неё 50), варды/стаки — из ev (без нормы 4 и 3)
        m = {"kp": 32, "d": 3, "flags": [flag("R-KP", kp=32, baseline=61.5)]}
        self.assertEqual(usage.goal_of(m), {"rule_id": "R-KP", "kind": "kp", "target": 62})
        m["flags"] = [flag("R-KP", kp=32)]
        self.assertEqual(usage.goal_of(m)["target"], 50)
        self.assertIsNone(usage.goal_of({"flags": [flag("R-KP", kp=32)]}))  # у матча нет kp — сайт цель не показывает
        m = {"flags": [flag("R-WARDS", wards=0, obs=0, sen=0)]}
        self.assertEqual(usage.goal_of(m), {"rule_id": "R-WARDS", "kind": "wards", "target": 4})
        m = {"flags": [flag("R-STACKS", stacks=0, baseline=4.2)]}
        self.assertEqual(usage.goal_of(m), {"rule_id": "R-STACKS", "kind": "stacks", "target": 5})
        # порядок как на сайте: первый показанный флаг (warn R-KP раньше warn R-DEATHS в списке)
        m = {"kp": 20, "d": 9, "flags": [flag("R-KP", kp=20), flag("R-DEATHS")]}
        self.assertEqual(usage.goal_of(m)["rule_id"], "R-KP")

    def test_goal_met_support(self):
        kp, wards, stacks = ({"kind": k, "target": n} for k, n in (("kp", 50), ("wards", 4), ("stacks", 3)))
        self.assertEqual((usage.goal_met(kp, {"kp": 55}), usage.goal_met(kp, {"kp": 40}), usage.goal_met(kp, {})),
                         (True, False, None))
        self.assertTrue(usage.goal_met(wards, {"parsed": True, "obs": 3, "sen": 2}))
        self.assertFalse(usage.goal_met(wards, {"parsed": True, "obs": 1, "sen": None}))
        self.assertIsNone(usage.goal_met(wards, {"parsed": False, "obs": 9}))
        self.assertTrue(usage.goal_met(stacks, {"parsed": True, "stk": 3}))
        self.assertIsNone(usage.goal_met(stacks, {"parsed": True}))

    def test_goal_met(self):
        d = {"kind": "d", "target": 4}
        self.assertEqual((usage.goal_met(d, {"d": 4}), usage.goal_met(d, {"d": 5}), usage.goal_met(d, {})),
                         (True, False, None))
        lh = {"kind": "lh", "minute": 10, "target": 51}
        self.assertTrue(usage.goal_met(lh, {"parsed": True, "lh5": [20, 51]}))
        self.assertFalse(usage.goal_met(lh, {"parsed": True, "lh5": [20, 40]}))
        self.assertIsNone(usage.goal_met(lh, {"parsed": False}))
        item = {"kind": "item", "item": "radiance", "target": 18.2}
        self.assertTrue(usage.goal_met(item, {"parsed": True, "buys": {"radiance": 17.5}}))
        self.assertFalse(usage.goal_met(item, {"parsed": True, "buys": {}}))  # не собрал вовсе
        self.assertTrue(usage.goal_met({"kind": "gpm", "target": 500}, {"gpm": 520}))

    def test_goal_check_writes_once_after_signup(self):
        self.snap([
            {"id": 1, "t": 500, "hero": 67, "d": 9, "flags": [flag("R-DEATHS", "bad")]},     # до регистрации
            {"id": 2, "t": 900, "hero": 67, "d": 8, "flags": [flag("R-DEATHS", "bad")]},     # следующий — после
            {"id": 3, "t": 2000, "hero": 8, "parsed": True, "lh5": [10, 30], "flags": [flag("R-CS10", pro_p50=50)]},
            {"id": 4, "t": 3000, "hero": 67, "d": 3, "flags": []},
            {"id": 5, "t": 4000, "hero": 8, "parsed": False, "lh5": []},                     # реплея ещё нет
        ], {"67": {"goals": [{"key": "d", "target": 4}]}})
        self.assertEqual(usage.goal_check(self.cfg, self.db, AID, now=5000), 1)
        self.assertEqual(self.rows("goal_result"), [(self.uid, 0, "goal_result",
                                                     {"match_id": 2, "rule_id": "R-DEATHS", "met": True})])
        self.assertEqual(usage.goal_check(self.cfg, self.db, AID, now=5000), 0)  # повтор не пишет второй раз
        snap = json.load(open(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), encoding="utf-8"))
        snap["matches"][4].update(parsed=True, lh5=[20, 50])
        self.snap(snap["matches"], snap["heroes"])
        self.assertEqual(usage.goal_check(self.cfg, self.db, AID, now=5000), 1)  # реплей разобрался — проверили
        self.assertEqual(self.rows("goal_result")[-1][3], {"match_id": 3, "rule_id": "R-CS10", "met": True})

    def test_goal_check_ignores_special_modes_and_trainer_agrees_on_the_list(self):
        from tracker import rules
        self.assertEqual(usage.ORDINARY_MODES, rules.ORDINARY_MODES)
        self.snap([
            {"id": 2, "t": 900, "hero": 67, "d": 8, "flags": [flag("R-DEATHS", "bad")]},
            {"id": 3, "t": 2000, "hero": 67, "d": 0, "gm": 23, "flags": []},   # Turbo между ними: следующей игрой не считается
            {"id": 4, "t": 3000, "hero": 67, "d": 3, "flags": []},
            {"id": 5, "t": 3500, "hero": 8, "d": 9, "gm": 23, "flags": [flag("R-DEATHS", "bad")]},  # цель из Turbo не проверяем
            {"id": 6, "t": 3600, "hero": 8, "d": 1, "flags": []},
        ], {"67": {"goals": [{"key": "d", "target": 4}]}})
        self.assertEqual(usage.goal_check(self.cfg, self.db, AID, now=5000), 1)
        self.assertEqual(self.rows("goal_result")[0][3], {"match_id": 2, "rule_id": "R-DEATHS", "met": True})

    def test_sync_queues_goal_check_and_handler(self):
        def fake(cfg, account_id, script, args=(), timeout=0, keys=False):
            if script == "collect.py":
                self.snap([])
        pipeline.sync(self.cfg, self.db, AID, fake)
        self.assertEqual([r[0] for r in self.db.execute("SELECT kind FROM jobs WHERE kind='goal_check'")], ["goal_check"])
        pipeline.handlers(self.cfg)["goal_check"]({"key": str(AID)})


class TestRollup(DbCase):
    def test_rollup_and_retention(self):
        today = 20000
        for user, day, kind, props in ((self.uid, today - 1, "visit", {"section": "hero"}),
                                       (self.uid, today - 1, "visit", {"section": "home"}),
                                       (None, today - 1, "visit", {"section": "home"}),
                                       (self.uid, today - 1, "goal_result", {"met": True}),
                                       (self.uid, today, "visit", {"section": "home"}),
                                       (self.uid, today - 91, "visit", {"section": "home"})):
            self.db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (?, ?, ?, ?)",
                            (user, day, kind, json.dumps(props)))
        usage.rollup(self.cfg, self.db, now=today * DAY + 100)
        daily = {(r[0], r[1], r[2]): (r[3], r[4]) for r in self.db.execute("SELECT * FROM usage_daily")}
        self.assertEqual(daily[(today - 1, "visit", "")], (1, 3))
        self.assertEqual(daily[(today - 1, "visit", "home")], (1, 2))
        self.assertEqual(daily[(today - 1, "goal_result", "met")], (1, 1))
        self.assertNotIn((today, "visit", ""), daily)  # сегодняшний день ещё не закончился
        self.assertEqual(self.db.execute("SELECT MIN(day) FROM usage").fetchone()[0], today - 1)  # старше 90 — удалены
        usage.rollup(self.cfg, self.db, now=today * DAY + 200)  # повтор ничего не задваивает
        self.assertEqual(self.db.execute("SELECT events FROM usage_daily WHERE day=? AND kind='visit' AND key=''",
                                         (today - 1,)).fetchone()[0], 3)

    def test_nightly_once_per_day_after_hour(self):
        night = 20000 * DAY + 3600  # 01:00 UTC
        usage.nightly(self.db, now=night)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        usage.nightly(self.db, now=night + 2 * 3600)
        usage.nightly(self.db, now=night + 3 * 3600)
        self.db.execute("UPDATE jobs SET state='done'")
        usage.nightly(self.db, now=night + 4 * 3600)  # сделано — сегодня больше не ставится
        self.assertEqual(sorted(r[0] for r in self.db.execute("SELECT kind FROM jobs")), ["backup", "events_prune", "usage_rollup"])


class TestBackup(DbCase):
    def test_backup_rotation_and_restore(self):
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": [1, 2]})
        write(os.path.join(self.cfg.data, "_cache", "big.json"), {"x": 1})  # общий кэш в копию не идёт
        for i in range(15):  # база каждую ночь (хранится 7), архив игроков раз в неделю (хранится 2)
            st = backup.make(self.cfg, self.db, now=1_800_000_000 + i * DAY, env={}, disk_usage=self.roomy)
            self.assertEqual(st["tar"] is not None, i % 7 == 0, i)
            self.assertEqual(st["skipped"], [])
        names = sorted(os.listdir(backup.folder(self.cfg)))
        self.assertEqual(len([n for n in names if n.endswith(".db")]), 7)
        self.assertEqual(len([n for n in names if n.endswith(".tar.gz")]), 2)
        db_copy = st["db"]
        tar_copy = os.path.join(backup.folder(self.cfg), backup.copies(backup.folder(self.cfg), "tar.gz")[-1])
        self.assertEqual(backup.folder(self.cfg), os.path.join(self.tmp, "backups"))
        restored_db, restored_data = os.path.join(self.tmp, "r", "t.db"), os.path.join(self.tmp, "r", "data")
        backup.restore(db_copy, tar_copy, restored_db, restored_data)
        db = dbm.connect(restored_db)
        try:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT account_id FROM users").fetchone()[0], AID)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
        finally:
            db.close()
        with open(os.path.join(restored_data, str(AID), "p%d.json" % AID), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"matches": [1, 2]})
        self.assertFalse(os.path.exists(os.path.join(restored_data, "_cache")))

    @staticmethod
    def roomy(path):
        return SimpleNamespace(free=10 ** 12)

    def fill(self, n_db, n_tar, size):
        out = backup.folder(self.cfg)
        os.makedirs(out, exist_ok=True)
        for ext, n in (("db", n_db), ("tar.gz", n_tar)):
            for i in range(n):
                with open(os.path.join(out, "dota-2027010%d-00000%d.%s" % (i + 1, i, ext)), "wb") as f:
                    f.write(b"x" * size)
        return out

    def test_limits_from_env(self):
        self.assertEqual(backup.limits({}), (200 * 1024 * 1024, 300 * 1024 * 1024))
        self.assertEqual(backup.limits({"DT_BACKUP_MIN_FREE_MB": "50", "DT_BACKUP_MAX_MB": "x"}),
                         (50 * 1024 * 1024, 300 * 1024 * 1024))

    def test_folder_cap_removes_oldest_beyond_minimum(self):
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": [1]})
        # 1,4 МБ старых копий при пределе папки 1 МБ; новая копия базы ≈ 230 КБ (с миграцией 8 — больше страниц схемы)
        out = self.fill(3, 1, 350 * 1024)
        # прошлый архив маленький: новый оценивается по нему (×1,2) и не должен вытеснять лишние базы
        with open(os.path.join(out, "dota-20270101-000000.tar.gz"), "wb") as f:
            f.write(b"x" * 10 * 1024)
        st = backup.make(self.cfg, self.db, now=1_900_000_000, env={"DT_BACKUP_MAX_MB": "1"}, disk_usage=self.roomy)
        self.assertIsNotNone(st["db"])
        left = sorted(os.listdir(out))
        dbs = [n for n in left if n.endswith(".db")]
        self.assertEqual(len(dbs), 3)  # удалена только старейшая база: этого хватило под новую копию и архив
        self.assertNotIn("dota-20270101-000000.db", dbs)
        self.assertIsNotNone(st["tar"])
        self.assertLessEqual(sum(os.path.getsize(os.path.join(out, n)) for n in left), 1024 * 1024)
        self.assertTrue(any(n.endswith(".tar.gz") for n in left))  # минимум: один архив остаётся всегда

    def test_no_room_skips_player_archive_and_reports(self):
        folder = os.path.join(self.cfg.data, str(AID))
        os.makedirs(folder)
        with open(os.path.join(folder, "replay.bin"), "wb") as f:  # не сжимается: архив выйдет ≈150 КБ
            f.write(os.urandom(150 * 1024))
        out = self.fill(1, 1, 1000)
        db_need = sum(os.path.getsize(p) for p in (self.cfg.db, self.cfg.db + "-wal") if os.path.exists(p))
        # диск как настоящий: свободное убывает с каждой записью в папку копий
        base = 200 * 1024 * 1024 + db_need + 20 * 1024 + backup._size(out)  # база влезет, архив (≈150 КБ) — нет
        st = backup.make(self.cfg, self.db, now=1_900_000_000 + 30 * DAY, env={},
                         disk_usage=lambda p: SimpleNamespace(free=base - backup._size(out)))
        self.assertIsNotNone(st["db"])
        self.assertIsNone(st["tar"])
        self.assertEqual(len(st["skipped"]), 1)
        self.assertIn("архив папок игроков пропущен", st["skipped"][0])
        self.assertEqual(len(backup.copies(out, "tar.gz")), 1)  # старый архив не тронут: это минимум
        saved = backup.last_status(self.db)
        self.assertEqual(saved["skipped"], st["skipped"])
        self.assertIn("архив папок игроков пропущен", admin.backup_line(saved))
        self.assertIn("архив папок игроков пропущен", admin.page(self.db))
        # места нет совсем: пропускается и база, сервер не падает
        st = backup.make(self.cfg, self.db, now=1_900_000_000 + 31 * DAY, env={},
                         disk_usage=lambda p: SimpleNamespace(free=0))
        self.assertIsNone(st["db"])
        self.assertIn("копия базы пропущен", st["skipped"][0])
        self.assertEqual(len(backup.copies(out, "db")), 1)

    def test_stale_tmp_is_removed_and_copies_resume(self):
        """Сценарий рецензии: от сбоя осталась недописанная копия на 3 МБ при пределе папки 2 МБ."""
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": [1]})
        out = backup.folder(self.cfg)
        os.makedirs(out)
        for name in ("dota-20300101-000000.db.tmp", "dota-20300101-000000.tar.gz.tmp"):
            with open(os.path.join(out, name), "wb") as f:
                f.write(b"x" * 1536 * 1024)
        st = backup.make(self.cfg, self.db, now=1_900_000_000, env={"DT_BACKUP_MAX_MB": "2"}, disk_usage=self.roomy)
        self.assertEqual(st["skipped"], [])
        self.assertTrue(st["db"] and st["tar"])
        self.assertFalse([n for n in os.listdir(out) if n.endswith(".tmp")])

    def test_failed_write_leaves_no_tmp(self):
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": [1]})
        real = backup.tarfile.open

        def broken(path, mode):
            tar = real(path, mode)
            tar.add = lambda *a, **k: (_ for _ in ()).throw(OSError("файл игрока поменялся во время чтения"))
            return tar
        with unittest.mock.patch.object(backup.tarfile, "open", broken), self.assertRaises(OSError):
            backup.make(self.cfg, self.db, now=1_900_000_000, env={}, disk_usage=self.roomy)
        out = backup.folder(self.cfg)
        self.assertEqual([n for n in os.listdir(out) if n.endswith(".tmp") or n.endswith(".tar.gz")], [])
        self.assertEqual(len(backup.copies(out, "db")), 1)  # база успела записаться

    def test_compressible_players_bigger_than_cap_still_archived(self):
        """Несжатые данные игроков больше предела папки, а сжатый архив влезает — архив пишется."""
        rows = [{"id": i, "hero": 67, "flags": [{"id": "R-DEATHS", "text": "Смертей много"}]} for i in range(20000)]
        write(os.path.join(self.cfg.data, str(AID), "p%d.json" % AID), {"matches": rows})
        raw = backup._size(os.path.join(self.cfg.data, str(AID)))
        cap_mb = max(1, int(raw * 0.9) // (1024 * 1024))
        self.assertGreater(raw, cap_mb * 1024 * 1024)
        st = backup.make(self.cfg, self.db, now=1_900_000_000, env={"DT_BACKUP_MAX_MB": str(cap_mb)},
                         disk_usage=self.roomy)
        self.assertIsNotNone(st["tar"], st["skipped"])
        self.assertLess(os.path.getsize(st["tar"]), raw * 0.3)
        # следующая неделя: оценка — прошлый архив с запасом
        self.assertEqual(backup.tar_estimate(backup.folder(self.cfg), []), int(os.path.getsize(st["tar"]) * 1.2))

    def test_failure_goes_to_queue_not_server(self):
        bad = SimpleNamespace(db=os.path.join(self.tmp, "nope", "x.db"), data=self.cfg.data)
        jobs.enqueue(self.db, "backup", "1")
        handler = pipeline.handlers(bad)["backup"]
        job = jobs.claim(self.db)
        with self.assertRaises(Exception):
            handler(job)
        jobs.finish(self.db, job, error="boom")
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "queued")  # повтор позже


class TestApi(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")

    def post(self, path, obj, headers):
        return self.req(path, "POST", {"Content-Type": "application/json", **headers}, json.dumps(obj))

    def rows(self):
        return [(r[0], r[1], json.loads(r[2])) for r in self.db.execute("SELECT user_id, kind, props FROM usage")]

    def test_site_events_guest_and_user(self):
        h = {"Origin": self.base}
        self.assertEqual(self.post("/api/usage", {"kind": "visit", "section": "home", "mode": "simple",
                                                  **FORBIDDEN}, h)[0], 200)
        self.assertEqual(self.rows(), [(None, "visit", {"section": "home", "mode": "simple"})])
        self.assertEqual(self.post("/api/usage", {"kind": "keylog"}, h)[0], 400)
        self.assertEqual(self.post("/api/usage", {"kind": "overlay_match", "match_id": 1}, h)[0], 400)  # не сайта
        self.assertEqual(self.post("/api/usage", {"kind": "visit", "section": "home"}, {})[0], 403)
        sid = self.login()
        self.assertEqual(self.post("/api/usage", {"kind": "goal_shown", "match_id": 9, "rule_id": "R-DEATHS"},
                                   {**h, "Cookie": "sid=" + sid})[0], 200)
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.assertEqual(self.rows()[-1], (uid, "goal_shown", {"match_id": 9, "rule_id": "R-DEATHS"}))
        self.db.execute("DELETE FROM limits")
        codes = [self.post("/api/usage", {"kind": "visit", "section": "hero"}, h)[0] for _ in range(61)]
        self.assertEqual((codes[59], codes[60]), (200, 429))
        stored = json.dumps([dict(r) for r in self.db.execute("SELECT * FROM usage")] +
                            [dict(r) for r in self.db.execute("SELECT * FROM limits")], ensure_ascii=False)
        for value in ("127.0.0.1", "203.0.113.9", "RX 5700", "2560", "dota2.exe", "привет", "Users"):
            self.assertNotIn(value, stored)

    def test_client_events(self):
        self.login()
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        h = {"Authorization": "Bearer tok"}
        path = "/api/v1/client/usage"
        self.assertEqual(self.post(path, {"kind": "overlay_match", "match_id": 77, "version": "0.2.1",
                                          "picks": True, "winprob": True, **FORBIDDEN}, h)[0], 200)
        self.assertEqual(self.rows(), [(uid, "overlay_match",
                                        {"match_id": 77, "version": "0.2.1", "picks": True, "winprob": True})])
        self.assertEqual(self.post(path, {"kind": "visit", "section": "home"}, h)[0], 400)  # вид сайта
        self.assertEqual(self.post(path, {"kind": "client_update", "to": "0.2.2", "ok": True}, {})[0], 401)
        self.assertEqual(self.post(path, {"kind": "client_update", "from": "0.2.1", "to": "0.2.2", "ok": True}, h)[0], 200)
        errors = [self.post(path, {"kind": "client_error", "version": "0.2.2", "place": "gsi", "code": "KeyError"},
                            h)[0] for _ in range(21)]
        self.assertEqual((errors[19], errors[20]), (200, 429))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM usage WHERE kind='client_error'").fetchone()[0], 20)


class TestAdmin(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")

    def seed(self):
        now = int(time.time())
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("UPDATE users SET name='Секретное Имя'")
        pipeline.event(self.db, AID, "synced", now=now)
        pipeline.event(self.db, AID, "match_seen", 111, {"ended": now - 600}, now=now)
        for met, mid in ((True, 1), (False, 2), (True, 3), (True, 4)):
            usage.record(self.db, uid, "goal_result", {"match_id": mid, "rule_id": "R-DEATHS", "met": met}, now)
        usage.record(self.db, uid, "overlay_match", {"match_id": 111, "version": "0.2.1"}, now)
        usage.record(self.db, uid, "client_error", {"version": "0.2.1", "place": "gsi", "code": "KeyError"}, now)

    def test_admin_page_and_access(self):
        self.assertEqual(self.req("/admin")[0], 404)
        admins, self.srv.cfg.admins = self.srv.cfg.admins, set()
        sid = self.login()
        self.assertEqual(self.req("/admin", headers={"Cookie": "sid=" + sid})[0], 404)  # обычный игрок
        self.db.execute("UPDATE users SET role='admin'")
        # роль в базе без Steam ID в DT_ADMIN_STEAM_IDS не действует (аудит, находка 11)
        self.assertEqual(self.req("/admin", headers={"Cookie": "sid=" + sid})[0], 404)
        self.srv.cfg.admins = admins
        self.seed()
        status, _, body = self.req("/admin", headers={"Cookie": "sid=" + sid})
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("Цель выполнена", page)
        self.assertIn("75 % (3 из 4)", page)               # цель выполнена
        self.assertIn("100 % (1 из 1)", page)              # первый разбор за 24 ч / клиент в деле
        self.assertIn("10 мин", page)                      # конец матча → матч на сайте
        self.assertIn("0.2.1: 1", page)                    # ошибки клиента по версиям
        self.assertNotIn(str(AID), page)                   # никаких игроков поимённо
        self.assertNotIn("111", page)

    def test_metrics_retention(self):
        uid = self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (5, 6, ?, 1)",
                              (int(time.time()) - 40 * DAY,)).lastrowid
        created_day = (int(time.time()) - 40 * DAY) // DAY
        self.db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (?, ?, 'visit', '{}')",
                        (uid, created_day + 8))
        m = admin.metrics(self.db)
        week = admin.week_start(created_day)
        self.assertEqual(m["d7"][week], "100 % (1 из 1)")
        self.assertEqual(m["d28"][week], "0 % (0 из 1)")


if __name__ == "__main__":
    unittest.main()
