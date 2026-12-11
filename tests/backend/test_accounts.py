"""Этап 2 «Аккаунты»: миграция 4, can_read, allow, пул героев, выгрузка, удаление, API кабинета."""
import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

from server import accounts, app, beta, db as dbm, devices, jobs, pipeline

try:
    from backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
except ImportError:  # запуск как tests.test_accounts
    from tests.backend.test_server import STEAM_ID, ServerCase, nonce, openid_params

AID = STEAM_ID - 76561197960265728


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def make_catalog(data, heroes=(1, 2, 3, 67)):
    root = os.path.join(data, "_catalog")
    write(os.path.join(root, "current.json"), {"version": "v2", "built": 1})
    write(os.path.join(root, "v2", "index.json"), {"version": "v2", "heroes": {
        str(h): {"name": "H%d" % h, "level": "auto", "roles": [1, 2], "main_role": 1} for h in heroes}})


class DbCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = SimpleNamespace(db=os.path.join(tmp.name, "t.db"), data=os.path.join(tmp.name, "data"))
        self.db = dbm.connect(self.cfg.db)
        self.addCleanup(self.db.close)
        dbm.migrate(self.db)
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 1, 1)", (STEAM_ID, AID))
        self.db.execute("UPDATE users SET beta=created, consent_version=?", (beta.CONSENT_VERSION,))  # игрок беты с согласием
        self.user = self.user_row()

    def user_row(self):
        return self.db.execute("SELECT * FROM users WHERE account_id=?", (AID,)).fetchone()


class TestMigration4(unittest.TestCase):
    def test_old_base_with_data_gets_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                for n, script in enumerate(dbm.MIGRATIONS[:3], 1):
                    db.executescript("BEGIN;" + script + "COMMIT;")
                    db.execute(f"PRAGMA user_version={n}")
                db.execute("INSERT INTO users(steam_id, account_id, name, created, last_seen, config_json) "
                           "VALUES (1, 2, 'x', 3, 3, '{\"mmr_anchor\": 3000}')")
                db.execute("INSERT INTO sessions VALUES ('h', 1, 99)")
                db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES ('d', 1, 'ПК', 5)")
                db.execute("INSERT INTO votes(user_id, match_id, exp, value, t) VALUES (1, 1, 'e', 'A', 1)")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                u = db.execute("SELECT * FROM users").fetchone()
                self.assertEqual((u["name"], u["config_json"]), ("x", '{"mmr_anchor": 3000}'))
                # 'public' от умолчания миграции 4 миграция 11 закрывает: его никто не выбирал
                self.assertEqual((u["role"], u["visibility"], u["lang"], u["plan"]), ("player", "private", "ru", "free"))
                for col in ("share_token", "plan_until", "email", "consent_version", "deleted"):
                    self.assertIsNone(u[col])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM votes").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 1)
                db.execute("INSERT INTO user_heroes(user_id, hero_id, pos) VALUES (1, 67, 0)")
                self.assertEqual(db.execute("SELECT source FROM user_heroes").fetchone()[0], "auto")
                db.execute("INSERT INTO limits VALUES ('k', 1, 2)")
                dbm.migrate(db)  # повтор ничего не ломает
                db.execute("DELETE FROM users")  # строки пула уходят каскадом
                self.assertEqual(db.execute("SELECT COUNT(*) FROM user_heroes").fetchone()[0], 0)
            finally:
                db.close()


class TestMigration11(unittest.TestCase):
    def test_from_v10_public_becomes_private_link_stays(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                with patch.object(dbm, "MIGRATIONS", dbm.MIGRATIONS[:10]):
                    dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 10)
                add = "INSERT INTO users(steam_id, account_id, created, last_seen, visibility, share_token) " \
                      "VALUES (?, ?, 1, 1, ?, ?)"
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (1, 11, 1, 1)")  # умолчание
                db.execute(add, (2, 12, "public", None))
                db.execute(add, (3, 13, "link", "tok12345abc"))
                db.execute(add, (4, 14, "private", None))
                db.execute(add, (5, 15, "public", "oldtoken123"))  # был «по ссылке», потом открыл: токен остаётся
                db.execute(add, (6, dbm.OWNER_PUBLIC_ACCOUNT, "public", None))  # владелец оставил открытым
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                got = [tuple(r) for r in db.execute("SELECT account_id, visibility, share_token FROM users "
                                                    "ORDER BY account_id")]
                self.assertEqual(got, [(11, "private", None), (12, "private", None), (13, "link", "tok12345abc"),
                                       (14, "private", None), (15, "private", "oldtoken123"),
                                       (dbm.OWNER_PUBLIC_ACCOUNT, "public", None)])
                db.execute("UPDATE users SET visibility='public' WHERE account_id=12")  # выбор после миграции
                db.execute("PRAGMA user_version=10")  # повтор после сбоя не падает и закрывает снова только public
                dbm.migrate(db)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM users WHERE visibility='link'").fetchone()[0], 1)
            finally:
                db.close()

    def test_owner_account_is_the_landing_example(self):
        from server import landing
        self.assertEqual(dbm.OWNER_PUBLIC_ACCOUNT, landing.EXAMPLE["account_id"])


class TestCanRead(DbCase):
    def test_visibility(self):
        other = {"id": 999}
        u = dict(self.user)
        self.assertTrue(accounts.can_read(u))  # public — всем (по умолчанию теперь private, миграция 11)
        self.assertTrue(accounts.can_read(u, other))
        u.update(visibility="link", share_token="tok12345")
        self.assertFalse(accounts.can_read(u))
        self.assertFalse(accounts.can_read(u, other, "wrong"))
        self.assertTrue(accounts.can_read(u, None, "tok12345"))
        self.assertTrue(accounts.can_read(u, u))
        u.update(visibility="private")
        self.assertFalse(accounts.can_read(u, other, "tok12345"))
        self.assertTrue(accounts.can_read(u, u))
        u.update(visibility="public", deleted=5)
        self.assertFalse(accounts.can_read(u, other))
        self.assertTrue(accounts.can_read(u, u))
        self.assertFalse(accounts.can_read(None, u))
        u.update(visibility="link", share_token=None, deleted=None)
        self.assertFalse(accounts.can_read(u, None, ""))


class TestAllow(DbCase):
    def test_window_reset_and_cleanup(self):
        self.assertEqual([accounts.allow(self.db, "a", 3, 60, now=100) for _ in range(4)], [True, True, True, False])
        self.assertTrue(accounts.allow(self.db, "b", 1, 60, now=100))  # другой ключ — свой счётчик
        self.assertFalse(accounts.allow(self.db, "a", 3, 60, now=159))
        self.assertTrue(accounts.allow(self.db, "a", 3, 60, now=160))  # окно кончилось
        keys = [r[0] for r in self.db.execute("SELECT key FROM limits")]
        self.assertEqual(keys, ["a"])  # просроченная строка b удалена

    def test_address_is_not_stored(self):
        key = accounts.addr_key(self.db, "login", "203.0.113.7")
        self.assertNotIn("203.0.113.7", key)
        self.assertEqual(key, accounts.addr_key(self.db, "login", "203.0.113.7"))
        self.assertNotEqual(key, accounts.addr_key(self.db, "login", "203.0.113.8"))

    def test_address_key_is_keyed_hmac_not_plain_hash(self):
        import hashlib
        key = accounts.addr_key(self.db, "login", "203.0.113.7")
        plain = hashlib.sha256(b"203.0.113.7").hexdigest()[:16]
        self.assertNotEqual(key, "login:" + plain)  # без секрета перебором не восстановить
        secret = self.db.execute("SELECT value FROM kv WHERE key='limit_secret'").fetchone()[0]
        self.assertEqual(len(secret), 64)
        self.assertEqual(accounts.limit_secret(self.db), secret)  # создаётся один раз

    def test_entitlements_stub(self):
        self.assertEqual(accounts.entitlements(self.user), {"plan": "free", "pool_size": 8, "ai_per_day": 5})


class TestPool(DbCase):
    def collected(self, heroes, catalog=True):
        conf = {"heroes": {str(h): {"lane_role": r} for h, r in heroes}}
        if catalog:
            conf["catalog_version"] = "v2"
        write(os.path.join(self.cfg.data, str(AID), "config.json"), conf)

    def test_auto_then_manual_then_empty(self):
        self.collected([(67, 1), (8, 2), (1, 3), (2, 1), (3, 1), (4, 1)])
        accounts.save_auto_pool(self.cfg, self.db, AID)
        pool = accounts.pool(self.db, self.user["id"])
        self.assertEqual([p["hero_id"] for p in pool], [67, 8, 1, 2, 3])  # не больше пяти
        self.assertEqual({p["source"] for p in pool}, {"auto"})
        self.assertEqual(pool[1]["role"], 2)
        self.assertIsNone(accounts.manual_pool(self.db, self.user["id"]))
        index = {"heroes": {"1": {}, "2": {}, "67": {}}}
        self.assertIsNone(accounts.set_pool(self.db, self.user, [{"hero_id": 2, "role": 3}, {"hero_id": 1}], index))
        self.assertEqual(accounts.manual_pool(self.db, self.user["id"]),
                         [{"hero_id": 2, "pos": 3, "role": 3, "build": None},
                          {"hero_id": 1, "pos": None, "role": None, "build": None}])
        accounts.save_auto_pool(self.cfg, self.db, AID)  # свой список авто не трогает
        self.assertEqual([p["hero_id"] for p in accounts.pool(self.db, self.user["id"])], [2, 1])
        self.assertIsNone(accounts.set_pool(self.db, self.user, [], index))
        self.assertEqual(accounts.pool(self.db, self.user["id"]), [])
        accounts.save_auto_pool(self.cfg, self.db, AID)  # пусто -> снова авто
        self.assertEqual(len(accounts.pool(self.db, self.user["id"])), 5)

    def test_pool_positions(self):
        """Позиции 1–5 в пуле: новое поле pos, старый role 1–3 читается как позиция."""
        index = {"heroes": {"86": {}, "67": {}, "5": {}}}
        self.assertIsNone(accounts.set_pool(self.db, self.user, [{"hero_id": 86, "pos": 5}, {"hero_id": 67, "role": 1},
                                                                 {"hero_id": 5, "pos": 4, "role": None}], index))
        self.assertEqual([(p["hero_id"], p["pos"], p["role"]) for p in accounts.pool(self.db, self.user["id"])],
                         [(86, 5, 5), (67, 1, 1), (5, 4, 4)])
        self.assertEqual(accounts.manual_pool(self.db, self.user["id"])[0], {"hero_id": 86, "pos": 5, "role": 5, "build": None})
        for bad in ([{"hero_id": 86, "pos": 6}], [{"hero_id": 86, "pos": 0}], [{"hero_id": 86, "pos": "5"}],
                    [{"hero_id": 86, "pos": 5, "role": 1}], [{"hero_id": 86, "role": 5}], [{"hero_id": 86, "pos": True}]):
            self.assertEqual(accounts.set_pool(self.db, self.user, bad, index), "bad heroes", bad)
        self.assertEqual(accounts.pool(self.db, self.user["id"])[0]["pos"], 5)  # плохой список не записан

    def test_bad_manual_lists(self):
        index = {"heroes": {str(h): {} for h in range(1, 20)}}
        for bad in ([{"hero_id": h} for h in range(1, 10)], [{"hero_id": 1}, {"hero_id": 1}], [{"hero_id": "1"}],
                    [{"hero_id": 1, "role": 4}], [5], {"hero_id": 1}, None):
            self.assertEqual(accounts.set_pool(self.db, self.user, bad, index), "bad heroes", bad)
        self.assertEqual(accounts.set_pool(self.db, self.user, [{"hero_id": 99}], index), "hero not in catalog")
        self.assertEqual(accounts.set_pool(self.db, self.user, [{"hero_id": 1}], None), "hero not in catalog")
        self.assertEqual(accounts.pool(self.db, self.user["id"]), [])

    def test_manual_saved_during_sync_wins_without_error(self):
        """Кабинет сохранил свой список между проверкой и записью авто-пула: sync не падает, пул — свой."""
        self.collected([(67, 1), (8, 2)])
        index = {"heroes": {"67": {}, "1": {}}}
        real_begin = []

        class Db:  # перед BEGIN авто-пула «успевает» сохраниться свой список с тем же героем
            def __init__(self, db):
                self.db = db

            def execute(self, sql, *a):
                if sql == "BEGIN IMMEDIATE" and not real_begin:
                    real_begin.append(1)
                    accounts.set_pool(self.db, outer.user, [{"hero_id": 67}, {"hero_id": 1}], index)
                return self.db.execute(sql, *a)

            def __getattr__(self, name):
                return getattr(self.db, name)
        outer = self
        accounts.save_auto_pool(self.cfg, Db(self.db), AID)
        pool = accounts.pool(self.db, self.user["id"])
        self.assertEqual([(p["hero_id"], p["source"]) for p in pool], [(67, "manual"), (1, "manual")])

    def test_without_catalog_pool_is_kept(self):
        self.collected([(67, 1)])
        accounts.save_auto_pool(self.cfg, self.db, AID)
        self.collected([(8, 1)], catalog=False)  # OpenDota упал: collect работал по-старому
        accounts.save_auto_pool(self.cfg, self.db, AID)
        self.assertEqual([p["hero_id"] for p in accounts.pool(self.db, self.user["id"])], [67])
        os.unlink(os.path.join(self.cfg.data, str(AID), "config.json"))
        accounts.save_auto_pool(self.cfg, self.db, AID)  # файла нет — без ошибок

    def test_write_config_passes_manual_pool_only_with_catalog(self):
        pool = [{"hero_id": 2, "role": 3}]
        with open(pipeline.write_config(self.cfg, self.user, pool), encoding="utf-8") as f:
            self.assertNotIn("pool", json.load(f))  # каталога нет — прежнее поведение
        make_catalog(self.cfg.data)
        with open(pipeline.write_config(self.cfg, self.user, pool), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pool"], pool)
        with open(pipeline.write_config(self.cfg, self.user), encoding="utf-8") as f:
            self.assertNotIn("pool", json.load(f))

    def test_sync_writes_auto_pool_and_skips_deleted(self):
        def fake(cfg, account_id, script, args=(), timeout=0, keys=False):
            if script == "collect.py":
                self.collected([(67, 1), (8, 2)])
                write(os.path.join(cfg.data, str(account_id), "p%d.json" % account_id), {"matches": []})
        pipeline.sync(self.cfg, self.db, AID, fake)
        self.assertEqual([p["hero_id"] for p in accounts.pool(self.db, self.user["id"])], [67, 8])
        self.db.execute("UPDATE users SET deleted=1")
        calls = []
        pipeline.sync(self.cfg, self.db, AID, lambda *a, **k: calls.append(a))
        self.assertEqual(calls, [])


class TestDeleteExportPurge(DbCase):
    def setUp(self):
        super().setUp()
        self.folder = os.path.join(self.cfg.data, str(AID))
        write(os.path.join(self.folder, "p%d.json" % AID), {"matches": [1]})
        self.db.execute("INSERT INTO sessions VALUES ('s', ?, 9999999999)", (self.user["id"],))
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES ('d', ?, 'ПК', 1)", (self.user["id"],))
        self.db.execute("INSERT INTO votes(user_id, match_id, exp, value, t) VALUES (?, 1, 'e', 'A', 1)", (self.user["id"],))
        self.db.execute("INSERT INTO user_heroes(user_id, hero_id, pos) VALUES (?, 67, 0)", (self.user["id"],))
        pipeline.event(self.db, AID, "synced", now=5)
        jobs.enqueue(self.db, "followup", "%d:1:0" % AID, now=5)

    def count(self, table, where="1"):
        return self.db.execute("SELECT COUNT(*) FROM %s WHERE %s" % (table, where)).fetchone()[0]

    def test_ready_archive_stays_downloadable_while_new_export_queued(self):
        accounts.export(self.cfg, self.db, AID)
        jobs.enqueue(self.db, "export", str(AID))
        state = accounts.export_state(self.cfg, self.db, AID)
        self.assertTrue(state["queued"])
        self.assertEqual(state["until"] - state["ready"], 86400)

    def test_undelete_only_within_seven_days(self):
        accounts.request_delete(self.db, self.user, 1000)
        self.assertFalse(accounts.undelete(self.db, self.user["id"], now=1000 + 7 * 86400))
        self.assertEqual(self.user_row()["deleted"], 1000)
        self.assertEqual(self.count("jobs", "kind='purge'"), 1)
        self.assertTrue(accounts.undelete(self.db, self.user["id"], now=1000 + 7 * 86400 - 1))

    def test_purge_clears_all_jobs_and_limits_of_player(self):
        self.db.execute("UPDATE jobs SET state='failed', error='OpenDota'")
        jobs.enqueue(self.db, "sync", str(AID), now=5)
        self.db.execute("UPDATE jobs SET state='done' WHERE kind='sync'")
        accounts.allow(self.db, "sync:%d" % AID, 1, 10 ** 9, now=5)
        accounts.allow(self.db, "export:%d" % AID, 1, 10 ** 9, now=5)
        accounts.allow(self.db, "match_end:" + "d"[:16], 1, 10 ** 9, now=5)  # токен устройства из setUp — 'd'
        accounts.allow(self.db, "sync:1", 1, 10 ** 9, now=5)  # чужой
        accounts.request_delete(self.db, self.user, 1000)
        self.db.execute("UPDATE jobs SET state='running' WHERE kind='purge'")  # purge идёт задачей
        self.assertTrue(accounts.purge(self.cfg, self.db, AID, now=1000 + 7 * 86400))
        self.assertEqual([r[0] for r in self.db.execute("SELECT kind FROM jobs")], ["purge"])
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM limits")], ["sync:1"])

    def test_export_zip(self):
        accounts.export(self.cfg, self.db, AID)
        with zipfile.ZipFile(accounts.export_path(self.cfg, AID)) as z:
            names = z.namelist()
            rows = json.loads(z.read("account.json"))
        self.assertIn("data/p%d.json" % AID, names)
        self.assertEqual(rows["user"]["account_id"], AID)
        self.assertEqual((len(rows["votes"]), len(rows["events"]), rows["heroes"][0]["hero_id"]), (1, 1, 67))
        self.assertNotIn("token_hash", json.dumps(rows))  # хэши токенов не выгружаем
        state = accounts.export_state(self.cfg, self.db, AID)
        self.assertEqual(state["until"] - state["ready"], 86400)
        later = int(time.time()) + 86401
        self.assertIsNone(accounts.export_state(self.cfg, self.db, AID, now=later))
        accounts.cleanup(self.cfg, self.db, now=later)
        self.assertFalse(os.path.exists(accounts.export_path(self.cfg, AID)))

    def test_delete_then_purge_after_seven_days(self):
        accounts.request_delete(self.db, self.user, 1000)
        self.assertEqual((self.count("sessions"), self.count("devices", "revoked=0")), (0, 0))
        self.assertEqual(self.user_row()["deleted"], 1000)
        job = self.db.execute("SELECT * FROM jobs WHERE kind='purge'").fetchone()
        self.assertEqual((job["key"], job["run_at"]), (str(AID), 1000 + 7 * 86400))
        self.assertFalse(accounts.purge(self.cfg, self.db, AID, now=1000 + 7 * 86400 - 1))  # срок не вышел
        self.assertTrue(os.path.isdir(self.folder))
        self.assertEqual(pipeline.schedule(self.db, now=1000 + 7 * 86400), 0)  # удалённого не собираем
        self.assertTrue(accounts.purge(self.cfg, self.db, AID, now=1000 + 7 * 86400))
        self.assertFalse(os.path.exists(self.folder))
        for table in ("users", "user_heroes", "votes", "events", "sessions", "devices"):
            self.assertEqual(self.count(table), 0, table)
        self.assertEqual(self.count("jobs", "kind='followup'"), 0)

    def test_purge_also_clears_usage_if_present(self):
        # таблица usage теперь настоящая (миграция 5): строки игрока по user_id, чужие остаются
        self.db.execute("INSERT INTO usage(user_id, day, kind) VALUES (?, 1, 'visit'), (999, 1, 'visit')",
                        (self.user["id"],))
        accounts.request_delete(self.db, self.user, 1000)
        accounts.purge(self.cfg, self.db, AID, now=10 ** 7)
        self.assertEqual(self.count("usage"), 1)

    def test_undelete_cancels_purge(self):
        accounts.request_delete(self.db, self.user, 1000)
        self.assertTrue(accounts.undelete(self.db, self.user["id"], now=2000))
        self.assertIsNone(self.user_row()["deleted"])
        self.assertEqual(self.count("jobs", "kind='purge'"), 0)
        self.assertFalse(accounts.purge(self.cfg, self.db, AID, now=10 ** 7))
        self.assertTrue(os.path.isdir(self.folder))
        self.assertFalse(accounts.undelete(self.db, self.user["id"]))

    def test_cleanup_requeues_lost_purge(self):
        self.db.execute("UPDATE users SET deleted=1000")
        accounts.cleanup(self.cfg, self.db, now=1000 + 7 * 86400)
        self.assertEqual(self.count("jobs", "kind='purge' AND state='queued'"), 1)

    def test_handlers(self):
        h = pipeline.handlers(self.cfg)
        h["export"]({"key": str(AID)})
        self.assertTrue(os.path.exists(accounts.export_path(self.cfg, AID)))
        self.db.execute("UPDATE users SET deleted=1")
        h["purge"]({"key": str(AID)})
        self.assertEqual(self.count("users"), 0)


class TestApi(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")
        self.sid = self.login()
        self.h = {"Cookie": "sid=" + self.sid, "Origin": self.base}
        self.uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        folder = pipeline.player_dir(self.srv.cfg, AID)
        write(os.path.join(folder, "p%d.json" % AID), {"matches": []})
        write(os.path.join(folder, "index.json"), {"players": []})

    def me(self, headers=None):
        return json.loads(self.req("/api/me", headers=headers or self.h)[2])["user"]

    def relogin(self, tail="x"):
        """Повторный вход: у каждого ответа Steam свой nonce."""
        status, r, _ = self.callback(openid_params(self.base, **{"openid.response_nonce": nonce(tail=tail)}))
        self.assertEqual(status, 302)
        return [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")][0].split(";")[0][4:]

    def send(self, method, path, obj=None, headers=None):
        h = {"Content-Type": "application/json", **(self.h if headers is None else headers)}
        return self.req(path, method, h, None if obj is None else json.dumps(obj))

    def device(self, token="dev-token"):
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash(token), self.uid))
        return {"Authorization": "Bearer " + token}

    def test_me_has_account_fields(self):
        me = self.me()
        self.assertEqual((me["visibility"], me["lang"], me["plan"], me["pool"], me["share"]), ("private", "ru", "free", [], None))
        self.assertEqual(me["limits"]["pool_size"], 8)
        self.assertIs(me["admin"], True)  # STEAM_ID в DT_ADMIN_STEAM_IDS
        self.assertEqual(self.db.execute("SELECT role FROM users").fetchone()[0], "admin")
        self.srv.cfg.admins = set()
        self.relogin()
        self.assertEqual(self.db.execute("SELECT role FROM users").fetchone()[0], "player")

    def test_settings_and_visibility(self):
        page, data = "/u/%d/" % AID, "/u/%d/data/index.json" % AID
        self.assertEqual(self.req(page)[0], 404)  # закрыт по умолчанию: гостю — как несуществующий
        self.assertEqual(self.req(data)[0], 404)
        self.assertEqual(self.req("/api/u/%d/status" % AID)[0], 404)
        self.assertEqual(self.req(page, headers={"Cookie": "sid=" + self.sid})[0], 200)  # владелец видит свой
        self.send("PUT", "/api/me/settings", {"visibility": "public"})
        self.assertEqual(self.req(page)[0], 200)  # открыть может только сам игрок
        status, _, body = self.send("PUT", "/api/me/settings", {"visibility": "link", "lang": "en", "email": "a@b.co"})
        self.assertEqual(status, 200)
        me = json.loads(body)["user"]
        self.assertEqual((me["visibility"], me["lang"], me["email"]), ("link", "en", "a@b.co"))
        share = me["share"]
        self.assertRegex(share, r"^/s/[A-Za-z0-9_-]{20,}/$")
        self.assertEqual(self.req(page)[0], 404)
        self.assertEqual(self.req(data)[0], 404)
        self.assertEqual(self.req("/api/u/%d/status" % AID)[0], 404)
        self.assertEqual(self.req(page, headers={"Cookie": "sid=" + self.sid})[0], 200)  # владелец
        status, r, body = self.req(share + "data/index.json")
        self.assertEqual((status, body), (200, b'{"players": []}'))
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
        self.assertIn("private", r.getheader("Cache-Control"))
        self.assertEqual(self.req(share[:-1])[1].getheader("Location"), share)
        self.assertEqual(self.req("/s/wrongtoken123/")[0], 404)
        # тот же share_token при повторном выборе «по ссылке»
        self.send("PUT", "/api/me/settings", {"visibility": "private"})
        self.assertEqual(self.req(share)[0], 404)
        self.assertEqual(self.req(page)[0], 404)
        self.assertEqual(self.req(data, headers=self.device())[0], 200)  # клиент владельца
        self.assertEqual(self.req(data, headers={"Authorization": "Bearer forged"})[0], 404)
        self.assertEqual(json.loads(self.send("PUT", "/api/me/settings", {"visibility": "link"})[2])["user"]["share"], share)
        self.send("PUT", "/api/me/settings", {"visibility": "public"})
        self.assertEqual(self.req(page)[0], 200)

    def test_new_account_is_private_and_hidden_from_guests_and_admin(self):
        """Решение 11.12.2026: профиль закрыт по умолчанию. Гость, чужой вошедший и админ получают 404 на страницу,
        данные и состояние сбора; владелец видит своё; повторный вход выбранную видимость не сбрасывает."""
        self.assertEqual(self.db.execute("SELECT visibility FROM users WHERE id=?", (self.uid,)).fetchone()[0],
                         "private")
        paths = ("/u/%d/" % AID, "/u/%d/data/p%d.json" % (AID, AID), "/u/%d/data/index.json" % AID,
                 "/api/u/%d/status" % AID)
        for path in paths:
            self.assertEqual(self.req(path)[0], 404, path)
            self.assertEqual(self.req(path, headers={"Cookie": "sid=" + self.sid})[0], 200, path)
        # чужой профиль: тот же 404, что у несуществующего, и для админа (этот вход — admin)
        other = AID + 1
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, visibility) "
                        "VALUES (?, ?, 1, 1, ?)", (STEAM_ID + 1, other, accounts.DEFAULT_VISIBILITY))
        write(os.path.join(pipeline.player_dir(self.srv.cfg, other), "p%d.json" % other), {"matches": []})
        self.assertIs(self.me()["admin"], True)
        for path in ("/u/%d/" % other, "/u/%d/data/p%d.json" % (other, other), "/api/u/%d/status" % other):
            self.assertEqual(self.req(path, headers={"Cookie": "sid=" + self.sid})[0], 404, path)
            ghost = path.replace(str(other), str(AID + 2))  # такой же адрес несуществующего игрока
            self.assertEqual(self.req(path)[2], self.req(ghost)[2], path)
        self.assertEqual(self.req("/admin", headers={"Cookie": "sid=" + self.sid})[0], 200)  # админка на месте
        self.send("PUT", "/api/me/settings", {"visibility": "public"})
        self.relogin("again")
        self.assertEqual(self.me()["visibility"], "public")
        self.assertEqual(self.req("/u/%d/" % AID)[0], 200)

    def test_settings_validation_and_origin(self):
        for bad in ({"visibility": "friends"}, {"lang": "de"}, {"email": "no-at"}, {"email": 5}, {}):
            self.assertEqual(self.send("PUT", "/api/me/settings", bad)[0], 400, bad)
        self.assertEqual(self.send("PUT", "/api/me/settings", {"email": ""})[0], 200)  # стереть почту можно
        self.assertEqual(self.send("PUT", "/api/me/settings", {"lang": "en"}, {"Cookie": "sid=" + self.sid})[0], 403)
        self.assertEqual(self.send("PUT", "/api/me/settings", {"lang": "en"}, {"Origin": self.base})[0], 401)
        self.assertEqual(self.send("PUT", "/api/other", {})[0], 405)
        self.assertEqual(self.me()["lang"], "ru")

    def test_heroes_api_and_catalog(self):
        self.assertEqual(json.loads(self.req("/api/catalog")[2]), {"version": None, "heroes": {}})
        self.assertEqual(self.send("PUT", "/api/me/heroes", {"heroes": [{"hero_id": 67}]})[0], 400)  # нет каталога
        make_catalog(self.srv.cfg.data)
        cat = json.loads(self.req("/api/catalog")[2])
        self.assertEqual((cat["version"], cat["heroes"]["67"]["name"]), ("v2", "H67"))
        self.db.execute("UPDATE jobs SET state='done'")
        status, _, body = self.send("PUT", "/api/me/heroes", {"heroes": [{"hero_id": 67, "role": 1}, {"hero_id": 2}]})
        self.assertEqual(status, 200)
        self.assertEqual([p["hero_id"] for p in json.loads(body)["user"]["pool"]], [67, 2])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='sync' AND state='queued'").fetchone()[0], 1)
        got = json.loads(self.req("/api/me/heroes", headers=self.h)[2])["heroes"]
        self.assertEqual(got, [{"hero_id": 67, "role": 1, "pos": 1, "source": "manual", "build": None, "build_auto": None},
                               {"hero_id": 2, "role": None, "pos": None, "source": "manual", "build": None,
                                "build_auto": None}])
        self.assertEqual(self.req("/api/me/heroes")[0], 401)
        client = json.loads(self.send("POST", "/api/v1/client/me", {}, self.device())[2])
        self.assertEqual([p["hero_id"] for p in client["heroes"]], [67, 2])
        self.assertEqual(self.send("PUT", "/api/me/heroes", {"heroes": []})[0], 200)
        self.assertEqual(self.me()["pool"], [])

    def test_export_only_owner(self):
        self.assertEqual(self.req("/api/me/export.zip", headers=self.h)[0], 404)  # ещё не готов
        status, _, body = self.send("POST", "/api/me/export")
        self.assertEqual((status, json.loads(body)["export"]), (200, {"queued": True}))
        self.assertEqual(self.db.execute("SELECT key FROM jobs WHERE kind='export'").fetchone()[0], str(AID))
        pipeline.handlers(self.srv.cfg)["export"]({"key": str(AID)})
        self.db.execute("UPDATE jobs SET state='done' WHERE kind='export'")
        self.assertIn("ready", self.me()["export"])
        status, r, body = self.req("/api/me/export.zip", headers=self.h)
        self.assertEqual((status, r.getheader("Content-Type")), (200, "application/zip"))
        self.assertIn("attachment", r.getheader("Content-Disposition"))
        self.assertIn("account.json", zipfile.ZipFile(io.BytesIO(body)).namelist())
        self.assertEqual(self.req("/api/me/export.zip")[0], 401)
        self.assertEqual(self.req("/api/me/export.zip", headers=self.device())[0], 401)  # токен устройства не годится
        self.assertEqual(self.send("POST", "/api/me/export", headers={"Cookie": "sid=" + self.sid})[0], 403)
        for _ in range(2):
            self.send("POST", "/api/me/export")
        self.assertEqual(self.send("POST", "/api/me/export")[0], 429)

    def test_delete_closes_everything_and_login_undeletes(self):
        dev = self.device()
        status, r, body = self.send("POST", "/api/me/delete")
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))
        self.assertGreater(json.loads(body)["purge"], time.time() + 6 * 86400)
        self.assertIsNone(self.me())
        self.assertEqual(self.send("POST", "/api/v1/client/me", {}, dev)[0], 401)
        self.db.execute("UPDATE users SET visibility='public'")  # открытый, чтобы проверить, что скрывает удаление
        self.assertEqual(self.req("/u/%d/" % AID)[0], 404)  # удалённый профиль скрыт
        self.assertEqual(self.send("POST", "/api/me/undelete")[0], 401)  # сессия закрыта
        sid = self.relogin()  # вход в эти 7 дней снимает пометку
        self.assertIsNone(self.db.execute("SELECT deleted FROM users").fetchone()[0])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='purge'").fetchone()[0], 0)
        self.assertEqual(self.req("/u/%d/" % AID)[0], 200)
        self.assertEqual(self.send("POST", "/api/me/undelete", headers={"Cookie": "sid=" + sid, "Origin": self.base})[0], 200)

    def test_login_after_seven_days_purges_instead_of_undelete(self):
        self.device()
        self.send("POST", "/api/me/delete")
        old = int(time.time()) - 7 * 86400 - 3600
        self.db.execute("UPDATE users SET deleted=?", (old,))
        self.relogin()
        u = self.db.execute("SELECT * FROM users").fetchone()
        self.assertIsNone(u["deleted"])
        self.assertFalse(os.path.exists(os.path.join(pipeline.player_dir(self.srv.cfg, AID), "index.json")))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='purge'").fetchone()[0], 0)

    def test_download_works_while_new_export_queued(self):
        pipeline.handlers(self.srv.cfg)["export"]({"key": str(AID)})
        self.assertEqual(self.send("POST", "/api/me/export")[0], 200)  # новая задача в очереди
        self.assertEqual(self.req("/api/me/export.zip", headers=self.h)[0], 200)
        state = self.me()["export"]
        self.assertTrue(state["queued"] and state["ready"])

    def test_rate_limits(self):
        self.db.execute("DELETE FROM limits")
        for i in range(10):
            self.relogin("n%d" % i)
        status, _, body = self.callback(openid_params(self.base, **{"openid.response_nonce": nonce(tail="last")}))
        self.assertEqual(status, 429)
        self.assertIn("Слишком много запросов", body.decode())
        starts = [self.send("POST", "/api/v1/device/start", {"name": "x"}, {})[0] for _ in range(6)]
        self.assertEqual(starts, [200] * 5 + [429])
        dev = self.device()
        ends = [self.send("POST", "/api/v1/client/match_end", {"match_id": i + 1}, dev)[0] for i in range(11)]
        self.assertEqual(ends, [200] * 10 + [429])  # quota.MATCH_END_PER_HOUR на аккаунт
        # второе устройство того же аккаунта не даёт нового счётчика (аудит 11.12, находка 1)
        self.assertEqual(self.send("POST", "/api/v1/client/match_end", {"match_id": 99}, self.device("dev-token-2"))[0], 429)
        self.assertNotIn("127.0.0.1", json.dumps([dict(r) for r in self.db.execute("SELECT * FROM limits")]))

    def test_forwarded_address_only_with_trust_proxy(self):
        self.db.execute("DELETE FROM limits")
        h = {"X-Real-IP": "198.51.100.1"}
        starts = lambda hdr: self.send("POST", "/api/v1/device/start", {}, hdr)[0]  # noqa: E731
        self.assertEqual([starts(h) for _ in range(6)][-1], 429)  # без доверия заголовку — один адрес
        self.srv.cfg.trust_proxy = True
        self.assertEqual(starts({"X-Real-IP": "198.51.100.2"}), 200)  # за прокси — свой счётчик у каждого адреса
        self.assertEqual([starts({"X-Real-IP": "198.51.100.3"}) for _ in range(6)][-1], 429)
        # X-Forwarded-For прокси площадки не ставит: подделанный заголовок не даёт нового счётчика
        self.assertEqual(starts({"X-Real-IP": "198.51.100.3", "X-Forwarded-For": "203.0.113.50"}), 429)
        self.assertEqual(app.config({"DT_TRUST_PROXY": "1"}).trust_proxy, True)
        self.assertEqual(app.config({}).trust_proxy, False)

    def test_manual_sync_limit_per_player(self):
        self.db.execute("UPDATE jobs SET state='done', created=created-61")
        post = lambda: self.req("/api/sync", "POST", self.h)[0]  # noqa: E731
        self.assertEqual(post(), 200)
        self.db.execute("UPDATE jobs SET state='done', created=created-61")
        self.assertEqual(post(), 429)  # очередь пуста, но счётчик игрока — раз в минуту


if __name__ == "__main__":
    unittest.main()
