"""Иконки героев и предметов для оверлея: ленивая фоновая загрузка в .cache/icons, без сети окно просто без иконок.

Пути картинок берутся из docs/data/const.json (heroes[id] = [имя, путь], items[ключ] = [имя, путь]).
Ключ иконки: "heroes/spectre" или "items/radiance". Загрузка идёт в отдельном потоке и никогда не блокирует окно;
окно спрашивает path(key): файл есть — путь, файла нет — None и в фоне запускается загрузка. Это обычная
загрузка статичных картинок с CDN Valve по HTTPS, к Доте и её памяти она отношения не имеет."""
import json
import os
import queue
import re
import threading
import time
import urllib.request

try:
    import paths
except ImportError:  # импорт как пакет: from tracker import icons
    from . import paths

ROOT = paths.ROOT
CONST_PATH = os.path.join(paths.DATA_DIR, "const.json")
CACHE_DIR = os.path.join(paths.CACHE_DIR, "icons")
CDN = "https://cdn.cloudflare.steamstatic.com"
TIMEOUT_SEC = 4
RETRY_SEC = 600          # после неудачи (нет сети) повторяем не чаще раза в 10 минут
MAX_BYTES = 300 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
KEY_RE = re.compile(r"(heroes|items|portraits)/[a-z0-9_]+")


def lower_thread_priority():
    """Windows: текущий фоновый поток — с приоритетом LOWEST, чтобы уступал игре. Не IDLE: поток держит GIL,
    и с IDLE окно оверлея могло бы ждать его при занятом процессоре. Не Windows — ничего."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentThread.restype = ctypes.c_void_p
        k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k32.SetThreadPriority(k32.GetCurrentThread(), -2)  # THREAD_PRIORITY_LOWEST
    except (AttributeError, OSError):
        pass


def load_const(path=None):
    try:
        with open(path or CONST_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def img_stem(path):
    """'/apps/.../heroes/spectre.png' -> 'spectre'."""
    return os.path.splitext(os.path.basename(str(path)))[0]


class Heroes:
    """Таблица героев из const.json: id <-> внутреннее имя (по имени файла картинки npc_dota_hero_<имя>) и английское имя."""

    def __init__(self, const):
        self.by_id, self.by_key = {}, {}
        for hid, row in ((const or {}).get("heroes") or {}).items():
            if not (isinstance(row, list) and len(row) >= 2):
                continue
            key = img_stem(row[1])
            try:
                self.by_id[int(hid)] = (key, row[0])
            except ValueError:
                continue
            self.by_key[key] = (int(hid), row[0])

    def key_for_id(self, hid):
        try:
            return (self.by_id.get(int(hid)) or (None,))[0]
        except (TypeError, ValueError):
            return None

    def id_for_key(self, key):
        return (self.by_key.get(key) or (None,))[0]

    def name_for_key(self, key):
        return (self.by_key.get(key) or (None, None))[1]


class IconStore:
    def __init__(self, const=None, cache_dir=None, fetch=None, clock=time.monotonic, base=CDN):
        const = load_const() if const is None else const
        self.paths = {}  # ключ иконки -> путь на CDN
        for hid, row in (const.get("heroes") or {}).items():
            if isinstance(row, list) and len(row) >= 2:
                # маленькая иконка героя с миникарты (32×32), а не портрет 256×144: проще и чётче в панели
                self.paths["heroes/" + img_stem(row[1])] = row[1].replace("/heroes/", "/heroes/icons/", 1)
                self.paths["portraits/" + img_stem(row[1])] = row[1]  # портрет 256×144 — ряд врагов в драфте
        for key, row in (const.get("items") or {}).items():
            if isinstance(row, list) and len(row) >= 2:
                self.paths["items/" + key] = row[1]
        self.cache_dir = cache_dir or CACHE_DIR
        self.fetch = fetch or self._fetch
        self.clock = clock
        self.base = base
        self.version = 0      # растёт, когда появилась новая иконка: окно перерисуется
        self.failed = {}      # ключ -> когда была неудача
        self.pending = set()
        self.queue = queue.Queue()
        self.worker = None
        self.lock = threading.Lock()

    def file_for(self, key):
        return os.path.join(self.cache_dir, key.replace("/", "_") + ".png")

    def url_for(self, key):
        path = self.paths.get(key)
        if not path or not path.startswith("/apps/") or not path.endswith(".png") or ".." in path:
            return None
        return self.base + path

    def path(self, key):
        """Путь к файлу иконки или None. Если файла нет — в фоне ставит загрузку; сам сеть не трогает."""
        if not key or not KEY_RE.fullmatch(key):
            return None
        file = self.file_for(key)
        if os.path.isfile(file):
            return file
        self._schedule(key)
        return None

    def discard(self, key):
        """Файл оказался нечитаемым: удаляем, чтобы не мешал будущей загрузке."""
        try:
            os.remove(self.file_for(key))
        except OSError:
            pass
        self.failed[key] = self.clock()

    def _schedule(self, key):
        with self.lock:
            if key in self.pending or not self.url_for(key):
                return
            if key in self.failed and self.clock() - self.failed[key] < RETRY_SEC:
                return
            self.pending.add(key)
            self.queue.put(key)
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._run, name="icons", daemon=True)
                self.worker.start()

    def _run(self):
        lower_thread_priority()
        while True:
            try:
                key = self.queue.get(timeout=30)
            except queue.Empty:
                return
            try:
                self._download(key)
            except Exception:  # noqa: BLE001 — нет сети или плохой ответ: тихо живём без иконки
                self.failed[key] = self.clock()
            finally:
                with self.lock:
                    self.pending.discard(key)

    def _download(self, key):
        data = self.fetch(self.url_for(key))
        if not data or not data.startswith(PNG_MAGIC) or len(data) > MAX_BYTES:
            raise ValueError("не PNG")
        os.makedirs(self.cache_dir, exist_ok=True)
        file = self.file_for(key)
        tmp = file + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, file)
        self.failed.pop(key, None)
        self.version += 1

    @staticmethod
    def _fetch(url):
        req = urllib.request.Request(url, headers={"User-Agent": "dota-tracker-overlay"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            return resp.read(MAX_BYTES + 1)
