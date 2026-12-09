"""Какие файлы tracker/ входят в клиент (собирает tools/build_client.py)."""

FILES = (
    "account.py", "client_files.py", "client_me.py", "coach.py", "dpapi.py", "draft_core.py", "ed25519.py", "gsi_setup.py",
    "hero_catalog.py", "i18n.py", "icons.py", "installed.py", "launcher.py", "matchend.py", "outbox.py", "overlay.py", "overlay_trace.py", "paths.py", "problem_report.py", "release.py", "release_keys.py", "rules.py",
    "screen_draft.py", "settings.py", "stats.py", "updater.py", "version.py", "winprob.py",
)
# Можно не найти при сборке (файл пишется отдельным шагом).
OPTIONAL = ()
# Серверные модули: сборщик данных, разбор, публикация. В клиенте их быть не должно, и клиент их не импортирует.
SERVER_ONLY = ("ai.py", "catalog_pack.py", "collect.py", "draft.py", "local_ai.py", "od.py", "publish.py", "watch.py")
