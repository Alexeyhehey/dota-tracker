"""Все пути оверлея в одном месте. По умолчанию — как в git-клоне: данные в docs/data, кэш и логи в .cache,
настройки в config.json. Установленный клиент переносит их переменными окружения:
TRACKER_DATA_DIR, TRACKER_CACHE_DIR, TRACKER_LOG_DIR, TRACKER_CONFIG, TRACKER_CATALOG_DIR.
Каталог героев (catalog/index.json, catalog/heroes/<id>.json) лежит в ZIP клиента; в git-клоне в catalog/ только
авторские части, index.json там нет — оверлей берёт героев из config.json и bench.json."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env(name, *default):
    return os.environ.get(name) or os.path.join(ROOT, *default)


DATA_DIR = _env("TRACKER_DATA_DIR", "docs", "data")
CACHE_DIR = _env("TRACKER_CACHE_DIR", ".cache")
LOG_DIR = os.environ.get("TRACKER_LOG_DIR") or CACHE_DIR
CONFIG_PATH = _env("TRACKER_CONFIG", "config.json")
CATALOG_DIR = _env("TRACKER_CATALOG_DIR", "catalog")
