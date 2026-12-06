"""Какие файлы tracker/ входят в клиент (собирает tools/build_client.py)."""

FILES = (
    "account.py", "client_files.py", "coach.py", "dpapi.py", "draft.py", "ed25519.py", "gsi_setup.py", "icons.py", "launcher.py",
    "outbox.py", "overlay.py", "paths.py", "release.py", "release_keys.py", "rules.py", "screen_draft.py", "settings.py", "updater.py", "version.py",
    "winprob.py",
    "collect.py", "od.py",  # временно, до разделения draft: draft.py импортирует od и collect
)
# Можно не найти при сборке (файл пишется отдельным шагом).
OPTIONAL = ("updater.py",)
# Серверные модули, которых в клиенте быть не должно (кроме «временных» выше).
SERVER_ONLY = ("ai.py", "watch.py", "publish.py")
