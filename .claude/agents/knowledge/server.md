# Карта знаний: сервер DotaImprove

Обновлено: 10.12.2026 (этапы 1–3, ускорение, сервер беты, мини-CRM /admin, правки по рецензии admin-crm, тестовый вход). Сверяйся с кодом: он главнее карты.

## Устройство
- `python -m server` (`server/__main__.py`): один процесс — HTTP (стандартный `http.server`), один рабочий поток
  очереди и планировщик (`pipeline.schedule` и `usage.nightly` раз в 600 с, в try — сбой не роняет сервер). Площадка — бесплатный alwaysdata (User program, 256 МБ
  памяти, засыпает после 30 мин без запросов).
- `server/app.py` — маршруты, сессии, статика из `docs/`, `?v=` версии `app.js`/`style.css` (кэш на год).
  `FileCache` (`srv.files`): тело, ETag и gzip файлов статики и `data/*.json` по (mtime_ns, размер, inode), 16 МБ,
  файл моложе 2 с не запоминается; в тестах, где нужен кэш, — `patch.object(app.FileCache, "FRESH", 0)`.
  `LazyDB` — соединение с базой только при первом обращении (статика и 304 базу не открывают).
  `index.html` под `/u/…` и `/s/…` отдаётся с абсолютными `/app.js?v=`, `/style.css?v=` (файл в docs не трогать:
  на GitHub Pages сайт живёт под `/dota-tracker/`). HEAD = GET без тела, кроме `/api/*`, `/auth/*`, `/link`, `/admin`.
- `server/db.py` — `MIGRATIONS` (список скриптов, `PRAGMA user_version`); миграция 4 — аккаунты, 5 — `usage`,
  `usage_daily`, 6 — индексы `events(account_id, kind, t)`, `jobs(kind, key)` (без них `schedule` — O(игроки × события),
  42 с на 1000 игроков), 7 — `user_heroes.build`, `users.beta`, `invites` (функция `_migration7`: ALTER через
  `_add_column`, переживает повтор), 8 — мини-CRM (`_migration8`: `users.source/crm_status/matches/new_matches`,
  `devices.last_seen/version`, `user_days`, `admin_notes`, `visits`, `traffic_daily`; `user_days` заполняется из
  `usage` и дня регистрации). INSERT…SELECT…ON CONFLICT в SQLite требует `WHERE` в SELECT (иначе «near DO»). С 7-й `PRAGMA user_version` пишется в той же транзакции, что и миграция;
  элемент `MIGRATIONS` может быть функцией `(db)`. Каждое
  соединение: WAL, `foreign_keys=ON`, `busy_timeout`. Транзакции — явный `BEGIN IMMEDIATE`.
- `server/jobs.py` — очередь в SQLite: `enqueue` без дублей по `(kind, key)` среди queued/running, повтор с задержкой.
  `prune` (done старше 7 дней) зовёт планировщик; `cleanup` (ещё и running → queued) — только на старте потока:
  на живом сервере sync идёт дольше `STUCK`. `failed` не удаляются (решение владельца).
- `server/pipeline.py` — задачи игрока: `sync`, `analyze`, `followup` (после `match_end` клиента: 120…2700 с),
  `catalog_refresh` (раз в 7 дней или нет `_catalog/current.json`), `export`, `purge`, `goal_check` (после каждого
  sync), ночью после 02:00 UTC — `usage_rollup` и `backup`. Конвейер запускает скрипты
  `tracker/` отдельным процессом с личным `config.json` игрока (`write_config`).
- `server/accounts.py` — `can_read`, `allow` (лимиты), `entitlements` (заглушка), пул героев, выгрузка, удаление.
- `server/devices.py` — привязка клиента кодом устройства (как RFC 8628), токены хранятся хешами.
- `server/usage.py` — статистика: белый список `KINDS` (вид → поля с проверкой), приём `POST /api/usage` (сайт:
  visit, goal_shown; гость — `user_id NULL`) и `POST /api/v1/client/usage` (клиент: overlay_match, client_error ≤ 20/сут,
  client_update); `goal_of`/`goal_met` — порт `reviewOf`/`nextMatchGoal` из `docs/app.js` (менять вместе!);
  `goal_check` → `goal_result`, отметка пары в `events(kind='goal_checked')`; `rollup` → `usage_daily`, сырые 90 дней.
- `server/admin.py` — всё только `role='admin'` (иначе 404, HEAD 405). `/admin`: сводка `overview` (гости 1/7/30 д,
  новые и активные игроки, места, живые клиенты по версиям, воронка 30 д, источники, удержание по неделям) — без
  имён; ниже прежняя недельная таблица, копия, приглашения (`POST /admin/invites`). `/admin/players` (сортировка
  `?sort=&dir=`, фильтр `?stage=&status=`, без JS), `/admin/players/<account_id>` — карточка; формы
  `POST /admin/players/<id>/status|note` (Origin, 303). Стадия игрока = последний шаг воронки, пройденный подряд.
  Определения цифр — тест `tests/backend/test_crm.py TestOverview` (фикстура с ручным счётом).
- `server/crm.py` — горячий путь мини-CRM: `mark_user` (user_days раз в сутки), `touch_device` (last_seen раз в
  час, версия из `client_version`/`version`/`to` тела — сразу при смене), счёт гостей, источник регистрации,
  статус и заметки. Повторы отсекает множество в памяти процесса (ключ — путь базы + сутки/час). Отметка при
  занятой базе (`OperationalError` после busy_timeout) возвращает False и забывает ключ — запрос не падает 500.
  Стадия «цель выполнена» — разбором JSON `props`, не `LIKE`; «Активные игроки» без ждущих удаления (как «всего»);
  ячейка удержания `(активных, игроков, неделя закончилась)` — идущая неделя помечена «идёт».
  `/admin/health` (JSON для будильника) — только с `DT_HEALTH_TOKEN` в окружении и тем же Bearer, иначе 404.
- `server/backup.py` — копии в `<DT_DATA>/../backups`: база каждую ночь (7), tar.gz папок игроков раз в неделю (2);
  место: после копии свободно ≥ `DT_BACKUP_MIN_FREE_MB` (200), папка ≤ `DT_BACKUP_MAX_MB` (300), иначе старейшие сверх
  1 базы + 1 архива, иначе пропуск с причиной в `kv backup_status` (видна на `/admin`). `backup.restore` — вручную.
  Копия базы после `VACUUM INTO` чистится от `visits` и `kv visit_salt` (+ `VACUUM`) до переименования из `.tmp`.
- `server/steam.py` — Steam OpenID 2.0; `DT_ADMIN_STEAM_IDS` → `role='admin'` при входе. `openid.mode=cancel` →
  403 со страницей «Вход отменён» и кнопкой входа (код устройства и язык из cookie `login_*`).
- Тестовый вход `DT_DEV_LOGIN=1` (локальная проверка пути новичка): `app.dev_login_guard` в `make_server` и
  `__main__` — флаг при host не 127.0.0.1/::1, DT_BASE_URL не localhost или DT_TRUST_PROXY=1 → `DevLoginRefused`, выход 2; `Handler.parse_request` с флагом отвечает 400 на Host не равный netloc DT_BASE_URL (DNS rebinding). С флагом
  `/auth/steam` сразу шлёт в `steam.return_url` (с `?dev=cancel` — с `openid.mode=cancel`), callback вместо
  `steam.verify` берёт игрока из `tests/fixtures/dev_login.json` (account_id 2^32-2), дальше общий `login`.
  Метки: заголовок `X-DotaImprove-Dev-Login: 1`, `dev_login: true` в `/api/me`, полоса в HTML сервера (кроме каркаса
  с app.js — там `#dev-bar` рисует сайт). Тесты `tests/backend/test_dev_login.py`. Флаг не в `deploy/` — не добавлять.
  Тестовый игрок без места в бете (open: false) стоит в очереди — OpenDota не трогается; с местом
  (`DT_ADMIN_STEAM_IDS=<его SteamID>`) идёт настоящий sync, а также catalog_refresh пустой базы — локально ловит 429.
- `server/beta.py` — места, приглашения, согласие. Настройки `tools/beta.json` (`seats`, `new_per_day`, `open`,
  `opendota_day`) читаются при каждом обращении. Место (`users.beta` = время) дают admin, код `/join/<код>` (гостю —
  cookie `join` на 7 дней, гасится в `login`), при `open: true` — свободное место и лимит новых за сутки UTC.
  Миграция 7 дала место всем, кто был до неё. `CONSENT_VERSION` = `TERMS_VERSION` в `docs/app.js` — поднимать вместе,
  иначе экран согласия вечный. `beta.can_sync(user)` = место + согласие + не удаляется: без него sync не ставится
  нигде (login, consent, /join, PUT heroes, /api/sync → 403, match_end → `queued: false`, schedule) и `pipeline.sync`
  выходит сразу. Приглашение даёт место сверх `seats` (решает оператор), создаётся формой на `/admin`.
- `server/budget.py` + `server/od_meter.py` — дневной бюджет OpenDota. Все скрипты конвейера идут через
  `pipeline.spawn` → `python server/od_meter.py <скрипт>`: тот подменяет `urllib.request.urlopen`, пишет байт на
  каждую попытку к api.opendota.com в файл `DT_OD_COUNT` и сверх `DT_OD_ALLOW` бросает `od.OpenDotaLimit` (collect
  сохраняет скачанное) и создаёт `<счётчик>.limit` — Defer только по этому признаку, иной сбой остаётся сбоем.
  Размер файла берётся отдельно от unlink (`take_count`); осиротевшие `od-count-*` досчитывает `orphan_counts`
  на старте `python -m server`. `spawn` переносит счёт в `kv od_used:<день>`. Пороги — доля `opendota_day`: followup 100 %,
  первый sync 90 %, плановый 75 %, catalog_refresh 50 %; выше порога — `jobs.Defer` → задача queued на следующие
  сутки, `attempts` не растёт, `error='budget'` → `status().error_code='budget'` («обновим завтра»). Порог задачи
  потоку даёт `budget.scope` в `handlers.wrap`. Первый sync пишет в `config.json` `max_fetch: 60` (читает collect.py).
  `tracker/od.py` не тронут.

## API беты (контракт — design/builds-contract.md)
- `/api/me`: `consent`, `consent_current`, `beta {seat, queue}`, `gsi_ok` (первое событие `gsi_ok` — его пишет первый
  `game_link` (клиент получил данные игры; в `usage` не пишется) или `overlay_match` клиента; иначе день первого сырого overlay_match), пул в `pool[i]` с `build` (своя, null — авто) и
  `build_auto` (из `heroes[h].build` снимка, если не manual). Поля `heroes` в `/api/me` нет — сайт читает `pool`.
- `PUT /api/me/heroes` `build`: справочник `_cache/constants%2Fitems.json` (стоимость ≥ 2000), без него — только
  ядра вариантов пакета героя; иначе 400 `bad build`. `manual_pool` → `config.json pool[i].build`.
- `POST /api/v1/client/me` (не GET): `consent_needed`, `seat`, `queue` (клиент показывает причину остановки сбора),
  пул с `build {core, timing, catalog}` и `goal` (`usage.goal_of` последнего матча
  героя + `text` флага на языке игрока + `match_id`), `catalog_version` из снимка или текущего каталога.
- `/catalog/v<N>/index.json`, `/catalog/v<N>/heroes/<id>.json` — публично, immutable; `/api/catalog` отдаёт
  `patches` героя из индекса или пакета (кэш `_patches` по пути — версии неизменяемы).
- Каркас сайта (`docs/index.html` с абсолютными `/app.js?v=`) — на `/terms`, `/privacy`, `/join/<код>` и своей
  `/u/<id>/` без снимка; чужим без снимка — прежние серверные страницы ожидания/сбоя. Любой `/join/…` с неизвестным,
  погашенным другим или неверным по виду кодом — 404 «приглашение не найдено» (`join_bad_page`, cookie не ставится).
- Любой 404 — через `Handler.not_found()`, не `send(404, …)` напрямую: странице (путь без расширения или `.html`) —
  `not_found_page` со ссылкой на главную, `/api/*`, `/admin/health` и файлам — текст `not found`. Тело одно на все
  причины. Ссылку «На главную» добавляет сам `page()` — в тело её не дописывать (тест считает ровно одну). Ошибки на
  служебных страницах — `error_note` (`.loss`, `role="alert"`). RU-тексты `texts.py` — на «ты» (тест ловит «вы»/-ите).
  Поле кода `/link`: `<label for>`, 16 px (iOS), `required`, введённое после ошибки сохраняется экранированным;
  `?code=` (пусто) ≠ заход без кода — `parse_qs(keep_blank_values=True)`, пустое → `link.empty` с `role="alert"`.
  `page(lang, head, body, title, back)`: title → «… — DotaImprove»; back → переключатель RU/EN (форма POST
  `/api/lang?back=`: cookie `lang` как у сайта, вошедшему ещё `users.lang`, 303 на back только по `BACK`).
  404 — back `""` (тело одно на все адреса), возврат по Referer своего сайта. `who()` даёт «Кабинет», в админке нет.
- `match_end` без места/согласия: 200 `{"ok", "queued": false, "reason": "consent" | "seat"}`.
- `sync` пишет `match_seen` сразу после collect (в finally): упавший на бюджете collect уже сохранил матчи.
- `purge` ставит `invites.used_by = 0`: id без AUTOINCREMENT переиспользуется, иначе новый игрок с тем же id
  прошёл бы по старому коду как «свой» (проверено тестом).
- Удаление: `purge` явно стирает `user_days` и `admin_notes` (и каскад). Выгрузка включает `usage`, `days`,
  `admin_notes`, `source`, `crm_status`, версии устройств. `CONSENT_VERSION` = "2026-12-10" (сайт — своей веткой).
- Ночью `events_prune`: `synced`/`analyzed` старше 90 дней, последнее каждого вида у игрока остаётся.

## Гости и источник (мини-CRM)
- Визит считается в `Handler.send` ПОСЛЕ записи ответа: только GET, 200/304 `text/html`, раздел из `crm.section`
  (`/`, `/u`, `/s`, `/join`, `/terms`, `/privacy`); не считаются DNT/Sec-GPC, боты по UA, запросы с cookie `sid`.
  Ключ — sha256(соль суток + адрес + UA)[:16], соль в `kv visit_salt` и в памяти; первый визит новых суток (или
  `crm.prune` из `usage_rollup` и при открытии `/admin`) сворачивает прошлые сутки в `traffic_daily` и стирает их.
  7/30 д — сумма суточных уникальных (оценка). Тесты ждут запись визита опросом базы (она после ответа).
  Соль в kv, а не только в памяти: площадка засыпает после 30 мин тишины, новая соль на каждом старте раздула бы
  уникальные. Соль назад не откатывается (визит со временем до полуночи после смены суток идёт в новые сутки), свёртка
  в `traffic_daily` прибавляет (`ON CONFLICT … +`), а не перезаписывает — запоздалая строка не затирает сводку.
- Гостю сервер ставит только cookie `lang` (`/?lang=`; сайт — переключателем), `join` (`/join/<код>`, 7 дней) и
  `login_*` (начал вход, 10 мин); счёт визитов cookie не ставит. Политика (`privacy.guests.p1`, `privacy.never.p2`)
  перечисляет именно их — новая cookie гостю = правка политики (тест в `test_site.js`).
- Источник регистрации: главная (`landing.page(..., src)`) кладёт `src=utm:…|ref:…` в ссылку входа; `/auth/steam`
  берёт его или свои utm/внешний Referer и прячет в cookie `login_state` после точки (новой cookie нет); `login`
  пишет `users.source` только новому аккаунту: `invite:<заметка>` > src > `direct`. Ссылки входа в `docs/app.js`
  src пока не несут (долг сайта).

## Данные
- База `~/dota-data/dota.db`, каталоги игроков `~/dota-data/players/<account_id>/`, общий кэш OpenDota `_cache`,
  каталог героев `<DT_DATA>/_catalog/` (версии, `current.json` с `built`).
- Каталог есть → `write_config` ставит `heroes = {}` и `catalog`, `collect.py` берёт героев и эталоны из каталога;
  нет каталога (OpenDota лежит) → всё по-старому, без ошибок. Проверка вживую: `/u/<id>/data/bench.json`
  → `source: "catalog …"`, в `p<id>.json` есть `catalog_version`.

## Инварианты
- Доступ к `/u/<id>/…`, `/api/u/<id>/…`, `/s/<share_token>/…` — только через `can_read`; чужому закрытое — 404,
  одинаковый ответ (не выдавать существование). Владелец (сессия) и его клиент (токен) видят всегда.
- Изменяющие запросы — `Origin` сервиса или токен устройства.
- Адрес клиента — только как HMAC-ключ счётчика (`addr_key`, секрет в `kv`), живёт до конца окна, и внутри
  суточного ключа гостя (`crm.visit_key`, ≤ 2 суток); сам адрес и UA в базу не пишутся (тест `TestHttp`).
  За прокси площадки адрес — `X-Real-IP` (прокси его перезаписывает; `X-Forwarded-For` он НЕ ставит и пропускает
  подделку), только при `DT_TRUST_PROXY=1` (стоит в `deploy/alwaysdata-start.sh`). Сервер видит всех как `::1`.
  Проверка вживую: `/healthz?headers=1` показывает запросившему его заголовки прокси.
- Срок хранения из политики сверять с резервными копиями: копия базы живёт 7 дней, поэтому короткоживущее (ключи
  гостей, соль, в будущем любые токены с меньшим сроком) надо вычищать в `backup.make` или не хранить в базе.
  Тест `test_crm.TestBackupWithoutGuestKeys` проверяет и байты файла копии.
- Лимиты (`allow`): вход 10/мин с адреса, `device/start` 5/10 мин, ручной sync 1/мин, `match_end` 30/ч на устройство.
- Пул: авто (до 5 из каталога после sync) / свой (до 8, `source='manual'`); свой список проверяется внутри той же
  транзакции, что пишет авто (иначе гонка с кабинетом). Пустой или весь пропавший из каталога свой → авто.
- Удаление: `deleted` = время запроса, сессии и устройства закрываются сразу, `purge` через 7 дней стирает каталог,
  строки, задачи и счётчики; вход в пределах 7 дней отменяет, позже — данные стираются, аккаунт с нуля.
- Статистика: только поля из `usage.KINDS`; IP, железо, процессы, экран, чат, пути, текст ошибок — никогда
  (тест `TestClean`, `test_site_events_guest_and_user`). Неизвестный вид — 400. goal_result — только пары, где
  следующий матч сыгран после регистрации.
- Выгрузка: zip на 24 ч, скачивает только владелец; `export_state` отдаёт `ready` и `queued` одновременно.

## Выкладка
- Сервер переходит на ревизию из файла `~/dotaimprove-ref` (полный хэш); стартовый скрипт сверяет его каждые 20 с.
  Перезапуск = 10–30 с ответа 502. Порядок и доступы — у оркестратора (вне репозитория).
- Изменился `deploy/alwaysdata-bootstrap.sh` — его надо положить на площадку заново.

## Грабли
- `sqlite3` с `isolation_level=None`: без явного `BEGIN IMMEDIATE` две записи — две транзакции.
- Ошибки OpenDota (522, таймауты) — норма; задача должна откладываться, а не падать навсегда.
- Тест-миграции: номер версии сравнивать с `len(MIGRATIONS)`, а не с числом.
- `ServerCase.ENV` — добавка к окружению сервера в тесте. Фикстура `ServerCase.login()` сама шлёт согласие (`consent=False` — без него); пользователи, вставленные в тестах
  SQL-ом, без `beta`/`consent_version` не собираются — в фикстурах `UPDATE users SET beta=created, consent_version=…`.
- Обработчик в `pipeline.handlers` получает вид задачи из словаря (тесты зовут его с `{"key": …}` без `kind`).
- Локальный `python -m server` с игроком, у которого свежий `last_seen`, сразу ставит sync/catalog_refresh и ходит
  в OpenDota. Для показа и замеров — пустые обработчики задач (`app.make_server` + `jobs.worker` с `lambda job: None`)
  и `HTTPS_PROXY`/`HTTP_PROXY` на мёртвый адрес.
- Предел `http.server`: ~1 мс CPU на запрос (поток на запрос + разбор) — ниже без смены сервера не уйти.
- `TestBackup.test_folder_cap…` чувствителен к размеру пустой базы: новая миграция — больше страниц схемы.
- Тесты с сервером изредка падают на Windows `PermissionError` при удалении `t.db`: поток запроса (daemon) ещё
  закрывает базу после ответа, а `server_close` его не ждёт. Было и до ускорения; перезапуск проходит.
- `print` с кириллицей и знаками вроде «≥» падает в консоли cp1251 (UnicodeEncodeError) — журнал оборачивать в try.
- Копия идёт в единственном рабочем потоке: архив игроков задерживает sync/followup; диск площадки 1 ГБ на всё.
- Клиент: отказ 4xx — `account.Rejected` (подкласс `OSError`); статистика в своей очереди `usage.jsonl` и выбрасывает
  отвергнутое, очередь `match_end` — нет (иначе событие нового клиента на старом сервере держало бы конец матча).
  Переключатель `usage` (бывший `live_events`) — одно согласие: выключает и статистику, и `match_end`
  (`overlay.server_senders`).
- Копии: недописанные `*.tmp` удаляются в начале `backup.make`; место под архив — по прошлому архиву ×1,2 (без него —
  0,3 несжатого), после записи проверяется по факту. Копии хранят данные удалённого игрока до 7/14 дней.

## Долги
- `entitlements().ai_per_day` не подключён к `analyze` (там `--limit 5`).
- `share_token` нельзя перевыпустить (отзыв — переключить на «Только я»).
- Роль героя в пуле не выбирается в кабинете (берётся `main_role` из каталога).
- Счёт бюджета — попытки урлов OpenDota из процессов конвейера; запросы самого сервера (их нет) не считаются.
  Отложенный followup на завтра почти бесполезен (матч уже разобран или нет) — оставлен ради простоты.
- Процесс сбора через полночь UTC записывает весь расход в новые сутки (запас 2200 из ~3000 это покрывает).
- `/admin` строится по сырым событиям (12 недель); «конец матча → матч на сайте» — до `match_seen`, не до разбора.
- Замер 09.12 (30 игроков × 90 дней, 27k usage, 30k events): `/admin` 175 мс, `/admin/players` 16 мс (первое
  открытие после миграции 0,9 с — `users.matches` заполняется из снимков один раз), карточка 23–75 мс, визит 2 мс.
- «Сообщить о проблеме» в клиенте — GitHub Issues: сервер обращений не видит, в карточке только `client_error`.
- Кэш отметок в памяти: после purge и нового аккаунта с тем же id в те же сутки день не отметится (мелочь).
- Живая база: стёртые строки `visits` и прежняя соль могут лежать в свободных страницах файла/WAL до перезаписи
  (`secure_delete` на рабочих соединениях не включён); сутки сворачиваются первым запросом после полуночи — если
  площадка спит дольше суток, ключи лежат дольше 48 ч (доступа к ним снаружи нет).
