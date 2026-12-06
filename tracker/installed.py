"""Режим установленного клиента: что оверлей делает сверх обычного, когда запущен лаунчером (--installed).
Отметка здоровья через минуту работы, проверка обновлений по расписанию, выход с кодом 75 для перехода на
скачанную версию. Вся логика — в tick(), его раз в несколько секунд вызывает окно оверлея."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import launcher  # noqa: E402

HEALTHY_AFTER = 60          # столько секунд окно должно прожить, чтобы версия считалась здоровой
FIRST_CHECK = 5 * 60        # первая проверка обновлений после запуска
CHECK_EVERY = 6 * 3600      # дальше — раз в столько секунд


def child_env(data_dir, env=None):
    """Окружение для оверлея из лаунчера: данные пользователя вне папки с кодом (см. paths.py)."""
    env = dict(os.environ if env is None else env)
    env.update(TRACKER_DATA_DIR=os.path.join(data_dir, "cache", "data"), TRACKER_CACHE_DIR=os.path.join(data_dir, "cache"),
               TRACKER_LOG_DIR=os.path.join(data_dir, "logs"), TRACKER_CONFIG=os.path.join(data_dir, "settings.json"))
    return env


class Installed:
    def __init__(self, root, version, check, clock=time.monotonic, mark=launcher.mark_healthy,
                 state=launcher.load_state, start=None):
        """root — папка установки; check() — один проход обновления (updater.check_once с нужными аргументами)."""
        self.root, self.version, self.check = root, version, check
        self.clock, self.mark, self.state = clock, mark, state
        self.start = start or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.started = clock()
        self.healthy = False
        self.next_check = self.started + FIRST_CHECK
        self.checking = False

    def _check(self):
        try:
            self.check()
        except Exception:  # noqa: BLE001 — сбой обновления не должен ронять оверлей
            pass
        finally:
            self.checking = False

    def tick(self, idle):
        """Вызывать регулярно. Возвращает launcher.RESTART, когда пора выйти ради новой версии, иначе None."""
        now = self.clock()
        if not self.healthy and now - self.started >= HEALTHY_AFTER:
            self.mark(self.root, self.version)
            self.healthy = True
        if now >= self.next_check and not self.checking:
            self.next_check = now + CHECK_EVERY
            self.checking = True
            self.start(self._check)
        if idle and self.healthy and not self.checking:
            pending = self.state(self.root).get("pending")
            if pending and pending != self.version:
                return launcher.RESTART
        return None
