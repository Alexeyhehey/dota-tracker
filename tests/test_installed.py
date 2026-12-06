"""Режим установленного клиента: отметка здоровья, расписание проверки обновлений, выход ради новой версии."""
import os
import unittest

from tracker import installed, launcher


class Harness:
    def __init__(self, pending=None, fail=False):
        self.now, self.marks, self.checks, self.jobs = 0.0, [], 0, []
        self.pending, self.fail = pending, fail
        self.app = installed.Installed("root", "1.0.0", self.check, clock=lambda: self.now,
                                       mark=lambda root, v: self.marks.append((root, v)),
                                       state=lambda root: {"pending": self.pending}, start=self.jobs.append)

    def check(self):
        self.checks += 1
        if self.fail:
            raise RuntimeError("сеть упала")

    def run_jobs(self):
        while self.jobs:
            self.jobs.pop(0)()


class InstalledTest(unittest.TestCase):
    def test_healthy_mark_once_after_a_minute(self):
        h = Harness()
        h.now = installed.HEALTHY_AFTER - 1
        h.app.tick(idle=True)
        self.assertEqual(h.marks, [])
        h.now = installed.HEALTHY_AFTER
        h.app.tick(idle=False)
        h.now += 100
        h.app.tick(idle=False)
        self.assertEqual(h.marks, [("root", "1.0.0")])

    def test_update_check_schedule(self):
        h = Harness()
        h.now = installed.FIRST_CHECK - 1
        h.app.tick(idle=True)
        self.assertEqual(h.jobs, [])
        h.now = installed.FIRST_CHECK
        h.app.tick(idle=True)
        h.app.tick(idle=True)  # проверка ещё идёт — вторая не запускается
        self.assertEqual(len(h.jobs), 1)
        h.run_jobs()
        h.now += installed.CHECK_EVERY - 1
        h.app.tick(idle=True)
        self.assertEqual((h.checks, h.jobs), (1, []))
        h.now += 1
        h.app.tick(idle=True)
        h.run_jobs()
        self.assertEqual(h.checks, 2)

    def test_failed_check_does_not_break_and_is_retried_later(self):
        h = Harness(fail=True)
        h.now = installed.FIRST_CHECK
        h.app.tick(idle=True)
        h.run_jobs()  # исключение из проверки наружу не выходит
        self.assertFalse(h.app.checking)
        h.now += installed.CHECK_EVERY
        h.app.tick(idle=True)
        self.assertEqual(len(h.jobs), 1)

    def test_restart_only_when_idle_healthy_and_pending(self):
        h = Harness(pending="1.1.0")
        h.now = 10
        self.assertIsNone(h.app.tick(idle=True))  # ещё не отметились здоровыми: лаунчер счёл бы выход падением
        h.now = installed.HEALTHY_AFTER
        self.assertIsNone(h.app.tick(idle=False))  # идёт матч
        self.assertEqual(h.app.tick(idle=True), launcher.RESTART)
        h.pending = "1.0.0"  # эта же версия
        self.assertIsNone(h.app.tick(idle=True))
        h.pending = None
        self.assertIsNone(h.app.tick(idle=True))

    def test_no_restart_while_update_is_downloading(self):
        h = Harness(pending="1.1.0")
        h.now = installed.FIRST_CHECK
        self.assertIsNone(h.app.tick(idle=True))  # проверка запущена и ещё не закончилась
        h.run_jobs()
        self.assertEqual(h.app.tick(idle=True), launcher.RESTART)

    def test_child_env_moves_user_data_out_of_the_code_folder(self):
        env = installed.child_env(os.path.join("D:", "u", "DotaTracker"), env={"PATH": "x"})
        base = os.path.join("D:", "u", "DotaTracker")
        self.assertEqual(env, {"PATH": "x", "TRACKER_DATA_DIR": os.path.join(base, "cache", "data"),
                               "TRACKER_CACHE_DIR": os.path.join(base, "cache"),
                               "TRACKER_LOG_DIR": os.path.join(base, "logs"),
                               "TRACKER_CONFIG": os.path.join(base, "settings.json")})


if __name__ == "__main__":
    unittest.main()
