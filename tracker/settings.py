"""Настройки установленного клиента (settings.json в папке данных пользователя).
Файл может править человек: неизвестные ключи и значения неверного типа или вне границ заменяются умолчаниями."""
import json
import os

# ключ: (умолчание, проверка значения)
SPEC = {
    "x": (8, lambda v: type(v) is int and -10000 <= v <= 10000),
    "y": (140, lambda v: type(v) is int and -10000 <= v <= 10000),
    "font": (13, lambda v: type(v) is int and 8 <= v <= 40),
    "alpha": (0.87, lambda v: type(v) in (int, float) and 0.2 <= v <= 1),
    "capture": (False, lambda v: type(v) is bool),      # распознавание драфта с экрана: только по явному включению
    "usage": (True, lambda v: type(v) is bool),         # обезличенная статистика (бывший ключ live_events)
    "winprob": (True, lambda v: type(v) is bool),
    "gsi_port": (3010, lambda v: type(v) is int and 1024 <= v <= 65535),
    "channel": ("stable", lambda v: v in ("stable", "beta")),
    # диагностика: сохранять полосу пиков в cache	opbar_*.bmp (не больше 5 файлов), включается только правкой файла
    "capture_debug": (False, lambda v: type(v) is bool),
    # снимок полосы пиков из самого окна Dota (без оверлеев поверх); false — снимать экран, как до 0.1.10
    "capture_window": (True, lambda v: type(v) is bool),
    # язык окна и оверлея: auto — язык аккаунта (client/me), иначе язык Windows (ru/uk/be/kk → ru, остальные → en)
    "lang": ("auto", lambda v: v in ("auto", "ru", "en")),
}
DEFAULTS = {k: default for k, (default, _) in SPEC.items()}


def clean(raw):
    """Полный набор настроек: из raw берётся только известное и допустимое."""
    raw = raw if isinstance(raw, dict) else {}
    if "usage" not in raw and type(raw.get("live_events")) is bool:  # старый файл: выбор игрока не сбрасываем
        raw = {**raw, "usage": raw["live_events"]}
    return {k: raw[k] if k in raw and ok(raw[k]) else default for k, (default, ok) in SPEC.items()}


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return clean(json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(path, settings):
    """Пишет очищенные настройки атомарно; возвращает то, что записано."""
    settings = clean(settings)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)
    return settings
