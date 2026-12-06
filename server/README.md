# server — ядро многопользовательского сервиса

Одна стандартная библиотека Python: SQLite, вход через Steam OpenID, сессии, очередь задач, отдача сайта из `docs/`.
Архитектура — `design/saas-architecture.md`.

Запуск из корня репозитория: `python -m server` (сервер на `127.0.0.1:DT_PORT` и один рабочий поток очереди,
Ctrl+C останавливает). Тесты: `python -m unittest tests.test_server`.

Переменные окружения:
- `DT_BASE_URL` — внешний адрес сервиса, по умолчанию `http://127.0.0.1:8080`. Нужен для адреса возврата Steam и
  проверки `Origin`; при `https://` cookie получают `Secure`. TLS ставит обратный прокси.
- `DT_PORT` — порт, по умолчанию 8080 (слушаем только 127.0.0.1).
- `DT_DB` — файл SQLite, по умолчанию `.cache/server/dota.db`.
- `DT_DATA` — каталог снимков игроков, по умолчанию `.cache/server/data`.
- `DT_ADMIN_STEAM_IDS` — SteamID64 админов через запятую.

Маршруты: `/auth/steam`, `/auth/steam/callback`, `POST /api/logout`, `/api/me`, `/healthz`, остальное — файлы `docs/`.
Обработчики задач (`jobs.worker(db_path, handlers, stop)`) в этом шаге не заданы: словарь пустой.
