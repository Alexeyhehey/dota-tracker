# Карта знаний: сервер DotaImprove

Обновлено: 11.12.2026 (этапы 1–3, сервер беты, мини-CRM /admin, тестовый вход, аудит доступа: бюджет и места). Сверяйся с кодом: он главнее карты.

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
  `usage` и дня регистрации), 9 — `users.queued` (время встать в очередь), `users.banned`, 10 — `device_codes.addr` (ключ лимита), 11 — все `public`→`private` (`link` не трогает). INSERT…SELECT…ON CONFLICT в SQLite требует `WHERE` в SELECT (иначе «near DO»). С 7-й `PRAGMA user_version` пишется в той же транзакции, что и миграция;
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
  Профиль закрыт по умолчанию (11.12.2026): `DEFAULT_VISIBILITY`, его ставит INSERT в `app.login`; DEFAULT столбца
  в схеме остался `'public'` (в SQLite без пересборки таблицы не сменить) — новые INSERT в users только с visibility.
  Личные `docs/data` (`p<id>`, `index`, `ai*`, `votes`) не в репозитории: тестам — `tests/fixtures/synthetic_spectre.json`.
- `server/devices.py` — привязка клиента кодом устройства (как RFC 8628), токены хранятся хешами.
- `server/usage.py` — статистика: белый список `KINDS` (вид → поля с проверкой), приём `POST /api/usage` (сайт:
  visit, goal_shown; гость — `user_id NULL`) и `POST /api/v1/client/usage` (клиент: overlay_match, client_error ≤ 20/сут,
  client_update); `goal_of`/`goal_met` — порт `reviewOf`/`nextMatchGoal` из `docs/app.js` (менять вместе!);
  `goal_check` → `goal_result`, отметка пары в `events(kind='goal_checked')`; `rollup` → `usage_daily`, сырые 90 дней.
- `server/admin.py` — всё только `app.is_admin` (иначе 404, HEAD 405). `/admin`: сводка `overview` без имён,
  недельная таблица, копия, места (кнопка набора, `POST /admin/invites`). `/admin/players` (`?sort=&dir=&stage=&status=`,
  без JS), карточка `/admin/players/<account_id>`; формы `POST /admin/players/<id>/status|note|seat|ban` (Origin,
  303; ban админа из списка — 400). Стадия игрока = последний шаг воронки, пройденный подряд.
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
  Копия базы после `VACUUM INTO` чистится от `visits`, `kv visit_salt`, `limits` и `device_codes` (HMAC адресов) до переименования из `.tmp`.
- `server/steam.py` — Steam OpenID 2.0; `DT_ADMIN_STEAM_IDS` → `role='admin'` (`is_admin` сверяет и список на каждом запросе). `openid.mode=cancel` →
  403 со страницей «Вход отменён» и кнопкой входа (метка `/link` и язык из cookie `login_*`).
- Тестовый вход `DT_DEV_LOGIN=1` (локальная проверка): `dev_login_guard` — только host 127.0.0.1/::1, локальный
  DT_BASE_URL, без DT_TRUST_PROXY (иначе выход 2); с флагом Host ≠ netloc DT_BASE_URL → 400 (DNS rebinding).
  `/auth/steam` сразу шлёт в callback (`?dev=cancel` — отмена), игрок из `tests/fixtures/dev_login.json` (account_id
  2^32-2, SteamID 76561202255233022 — в `DT_ADMIN_STEAM_IDS` для /admin и места), дальше общий `login`. Метки:
  `X-DotaImprove-Dev-Login`, `dev_login` в `/api/me`, полоса. Тесты `test_dev_login.py`. В `deploy/` не добавлять.
- `server/beta.py` — места, приглашения, согласие. Настройки `tools/beta.json` (`seats`, `new_per_day`, `open`,
  `opendota_day`) читаются при каждом обращении. Место (`users.beta` = время) дают admin, код `/join/<код>` (гостю —
  cookie `join` на 7 дней, гасится в `login`) и открытый набор: `beta.fill` — свободные места первым в очереди по
  `COALESCE(queued, created)` (FIFO, а не кто первым перезашёл), пока занято < `seats` и выдано за сутки UTC <
  `new_per_day` (удалённые в «выдано» считаются). Зовут вход, `/api/me` игрока без места и `pipeline.schedule`.
  Набор открыт = kv `beta_open` ("1"/"0", кнопка на `/admin`, `POST /admin/beta`) иначе `open` из файла (false).
  `after_undelete` — место после восстановления, только если оно есть (admin и приглашённые — сверх). `take_seat`
  и `ban` (сессии, устройства, коды, ждущие сборы) — из карточки игрока; заблокированный: `login` → None (403
  `login.banned`), `user_of` → None, токен устройства тоже (`devices.user_of`); `ban` — одна транзакция.
  Снятые с места/разбаненные встают в конец (`queued=now`).
  Миграция 7 дала место всем, кто был до неё. `CONSENT_VERSION` = `TERMS_VERSION` в `docs/app.js` — поднимать вместе,
  иначе экран согласия вечный. `beta.can_sync(user)` = место + согласие + не удаляется: без него sync не ставится
  нигде (login, consent, /join, PUT heroes, /api/sync → 403, match_end → `queued: false`, schedule) и `pipeline.sync`
  выходит сразу. Приглашение даёт место сверх `seats` (решает оператор), создаётся формой на `/admin`.
- `server/budget.py` + `server/od_meter.py` — дневной бюджет OpenDota. Все скрипты конвейера идут через
  `pipeline.spawn` → `python server/od_meter.py <скрипт>`: тот подменяет `urllib.request.urlopen`, пишет байт на
  каждую попытку к api.opendota.com в файл `DT_OD_COUNT` и сверх `DT_OD_ALLOW` бросает `od.OpenDotaLimit` (collect
  сохраняет скачанное) и создаёт `<счётчик>.limit` — Defer только по этому признаку, иной сбой остаётся сбоем.
  Размер файла берётся отдельно от unlink (`take_count`); осиротевшие `od-count-*` досчитывает `orphan_counts`
  на старте. `spawn` → `kv od_used:<день>`. Пороги от `opendota_day`: followup 100 %, первый sync 90 %, плановый 75 %,
  catalog_refresh 50 %; выше — `jobs.Defer` → queued на следующие сутки, `attempts` не растёт, `error='budget'` → `status().error_code='budget'` («обновим завтра»). Порог задачи
  потоку даёт `budget.scope` в `handlers.wrap`. Доля аккаунта: sync/followup одного игрока ≤ `account_day_share`
  (10 % = 220: сбор до `MAX_FETCH` 150 + 2–3 цепочки followup), kv `od_acc:<день>:<acc>`; `allowance` → `DT_OD_ALLOW`.
  `server/quota.py` — потолки аккаунта: `match_end` 10/ч на аккаунт, ≤ 5 устройств (`trim_devices` после poll
  вытесняет старые), ручной сбор (PUT heroes, /api/sync) — не второй при сборе в очереди и ≤ 30/сутки. Цепочка
  followup у аккаунта одна: более новый матч заменяет ждущую, идущий шаг старой не продолжается. Первый sync пишет в `config.json` `max_fetch: 60` (читает collect.py). `tracker/od.py` не тронут.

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
- Каркас сайта — на `/terms`, `/privacy`, `/join/<код>` и своей `/u/<id>/` без снимка; чужим без снимка — серверные
  страницы ожидания/сбоя. Плохой `/join/…` — 404 «приглашение не найдено» (`join_bad_page`, без cookie).
- Любой 404 — через `Handler.not_found()`, не `send(404, …)` напрямую: странице (путь без расширения или `.html`) —
  `not_found_page` со ссылкой на главную, `/api/*`, `/admin/health` и файлам — текст `not found`. Тело одно на все
  причины. Ссылку «На главную» добавляет сам `page()` — в тело её не дописывать (тест считает ровно одну). Ошибки на
  служебных страницах — `error_note` (`.loss`, `role="alert"`). RU-тексты `texts.py` — на «ты» (тест ловит «вы»/-ите).
  `/link` (фишинг кодом): `?code=`/`?device=` поле НЕ заполняют, имя от клиента не видно — `link.app` и `link.warn`;
  cookie `login_device` = "1", не код. Форма — POST на `/api/device/approve`, ошибка — та же форма с 410/400.
  `page(lang, head, body, title, back)`: title → «… — DotaImprove»; back → переключатель RU/EN (форма POST
  `/api/lang?back=`: cookie `lang` как у сайта, вошедшему ещё `users.lang`, 303 на back только по `BACK`).
  404 — back `""` (тело одно на все адреса), возврат по Referer своего сайта. `who()` даёт «Кабинет», в админке нет.
- `match_end` без места/согласия: 200 `{"ok", "queued": false, "reason": "consent" | "seat"}`.
- `sync` пишет `match_seen` сразу после collect (в finally): упавший на бюджете collect уже сохранил матчи.
- `purge` ставит `invites.used_by = 0`: id переиспользуется, иначе новый игрок с тем же id прошёл бы по старому коду.
- Удаление: `purge` явно стирает `user_days` и `admin_notes` (и каскад). Выгрузка включает `usage`, `days`,
  `admin_notes`, `source`, `crm_status`, версии устройств. `CONSENT_VERSION` = "2026-12-10" (сайт — своей веткой).
- Ночью `events_prune`: `synced`/`analyzed` старше 90 дней, последнее каждого вида у игрока остаётся.

## Гости и источник (мини-CRM)
- Визит считается в `Handler.send` ПОСЛЕ записи ответа: только GET, 200/304 `text/html`, раздел из `crm.section`
  (`/`, `/u`, `/s`, `/join`, `/terms`, `/privacy`); не считаются DNT/Sec-GPC, боты по UA, запросы с cookie `sid`.
  Ключ — sha256(соль суток + адрес + UA)[:16], соль в `kv visit_salt` и в памяти; первый визит новых суток (или
  `crm.prune` из `usage_rollup` и при открытии `/admin`) сворачивает прошлые сутки в `traffic_daily` и стирает их.
  7/30 д — сумма суточных уникальных (оценка). Тесты ждут запись визита опросом базы (она после ответа).
  `ref`/`utm` визита ≤ 40 знаков `[a-z0-9_.-]` (`crm.short_host` срезает левые метки домена, `UTM`).
  Соль в kv, а не только в памяти: площадка засыпает после 30 мин тишины, новая соль на каждом старте раздула бы
  уникальные. Соль назад не откатывается (визит со временем до полуночи после смены суток идёт в новые сутки), свёртка
  в `traffic_daily` прибавляет (`ON CONFLICT … +`), а не перезаписывает — запоздалая строка не затирает сводку.
- Гостю сервер ставит только cookie `lang` (`/?lang=`; сайт — переключателем), `join` (`/join/<код>`, 7 дней) и
  `login_*` (начал вход, 10 мин); счёт визитов cookie не ставит. Политика (`privacy.guests.p1`, `privacy.never.p2`)
  перечисляет именно их — новая cookie гостю = правка политики (тест в `test_site.js`).
- Источник регистрации: главная (`landing.page(..., src)`) кладёт `src=utm:…|ref:…` в ссылку входа; `/auth/steam`
  берёт его или свои utm/внешний Referer и прячет в cookie `login_state` после точки (новой cookie нет); `login`
  пишет `users.source` только новому аккаунту: `invite:<заметка>` > src > `direct` (ссылки app.js src не несут).

## Данные
- База `~/dota-data/dota.db`, каталоги игроков `~/dota-data/players/<account_id>/`, общий кэш OpenDota `_cache`,
  каталог героев `<DT_DATA>/_catalog/` (версии, `current.json` с `built`).
- Каталог есть → `write_config` ставит `heroes = {}` и `catalog`, `collect.py` берёт героев и эталоны из каталога;
  нет каталога → всё по-старому. Вживую: `/u/<id>/data/bench.json` → `source: "catalog …"`.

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
  гостей, соль, в будущем любые токены с меньшим сроком) надо вычищать в `backup.make` или не хранить в базе. Тест `test_crm.TestBackupWithoutGuestKeys` проверяет и байты файла копии.
- Лимиты (`allow`): вход 10/мин, `device/start` 5/10 мин и ждущих кодов ≤ `devices.PER_ADDR` на адрес (миграция 10;
  `MAX_PENDING` — предохранитель), `device/poll` 20/мин на код и 120/мин на адрес, approve 20/10 мин на игрока, sync
  1/мин и 30/сутки, `match_end` 10/ч на аккаунт. «По адресу» — только `limit_key(db, kind)` (IPv6 → /64, `rate_addr`). start/poll без JSON — 415.
- Заголовки (`send`): `X-Frame-Options: DENY`; CSP — HTML сервера `SERVER_CSP` (без скриптов), каркас сайта `SITE_CSP`
  (meta `docs/index.html` + frame-ancestors, и на 304), прочее — frame-ancestors; Referrer-Policy strict-origin-when-
  cross-origin (закрытый профиль — no-referrer из `self.extra`); HSTS при https; `Server: DotaImprove`. В HTML сервера
  и `admin.py` — ни `style=`, ни `<script>` (классы `.adm*`, тест `test_sec_web`). `DeadlineReader`: 15 с на весь
  запрос; `Server` — не больше `MAX_CONN` (64) потоков, сверх — 503+FIN, закрывает поток `drain-503`
  после дочитывания (≤ 0,5 с: закрытие с непрочитанным запросом — RST, ответ теряется). Глубокий JSON — 400.
- Пул: авто (до 5 из каталога после sync) / свой (до 8, `source='manual'`); свой список проверяется внутри той же
  транзакции, что пишет авто (иначе гонка с кабинетом). Пустой или весь пропавший из каталога свой → авто.
- Удаление: `deleted` = время запроса, сессии и устройства закрываются сразу, `purge` через 7 дней стирает каталог,
  строки, задачи и счётчики; вход в пределах 7 дней отменяет, позже — данные стираются, аккаунт с нуля.
- Статистика: только поля из `usage.KINDS`; IP, железо, процессы, экран, чат, пути, текст ошибок — никогда
  (тест `TestClean`, `test_site_events_guest_and_user`). Неизвестный вид — 400. goal_result — только пары, где следующий матч сыгран после регистрации.
- Выгрузка: zip на 24 ч, скачивает только владелец; `export_state` отдаёт `ready` и `queued` одновременно.

## Выкладка
- Сервер переходит на ревизию из файла `~/dotaimprove-ref` (полный хэш); стартовый скрипт сверяет его каждые 20 с.
  Перезапуск = 10–30 с ответа 502. Порядок и доступы — у оркестратора. Изменился `deploy/alwaysdata-bootstrap.sh` — класть заново.

## Грабли
- `sqlite3` с `isolation_level=None`: без явного `BEGIN IMMEDIATE` две записи — две транзакции. Ошибки OpenDota
  (522, таймауты) — норма: задача откладывается, а не падает навсегда.
- `ServerCase.ENV` — добавка к окружению (`DT_TRUST_PROXY=1` + `X-Real-IP` — разные адреса в тесте). Фикстура `ServerCase.login()` сама шлёт согласие (`consent=False` — без него), профиль после неё закрыт — тесты страниц гостя ставят `UPDATE users SET visibility='public'`; пользователи, вставленные в тестах
  SQL-ом, без `beta`/`consent_version` не собираются — в фикстурах `UPDATE users SET beta=created, consent_version=…`.
- Обработчик в `pipeline.handlers` получает вид задачи из словаря (тесты зовут его с `{"key": …}` без `kind`).
- Локальный `python -m server` с игроком, у которого свежий `last_seen`, сразу ставит sync/catalog_refresh и ходит
  в OpenDota. Для показа и замеров — пустые обработчики задач (`app.make_server` + `jobs.worker` с `lambda job: None`) и `HTTPS_PROXY`/`HTTP_PROXY` на мёртвый адрес.
- Тест-миграции: версию сравнивать с `len(MIGRATIONS)`; `TestBackup.test_folder_cap…` чувствителен к размеру пустой базы.
- `print` с кириллицей и «≥» падает в консоли cp1251 — журнал в try. Python 3.15: `json.loads` глубже ~25k → RecursionError.
- Копия идёт в единственном рабочем потоке: архив игроков задерживает sync/followup; диск площадки 1 ГБ на всё.
- Клиент: отказ 4xx — `account.Rejected`; очередь `usage.jsonl` отвергнутое выбрасывает, очередь `match_end` — нет.
  Переключатель `usage` выключает и статистику, и `match_end` (`overlay.server_senders`).
- Копии: недописанные `*.tmp` удаляются в начале `backup.make`; место под архив — по прошлому архиву ×1,2 (без него —
  0,3 несжатого), после записи проверяется по факту. Копии хранят данные удалённого игрока до 7/14 дней.

## Долги
- `entitlements().ai_per_day` не подключён к `analyze` (там `--limit 5`).
- `share_token` нельзя перевыпустить (отзыв — переключить на «Только я»).
- Роль героя в пуле не выбирается в кабинете (берётся `main_role` из каталога).
- Счёт бюджета — попытки урлов OpenDota из процессов конвейера. Отложенный на завтра followup почти бесполезен.
- Матч, чью цепочку заменила следующая катка, без разбора реплея ждёт планового сбора (~3 ч). Места по
  приглашению тоже считаются в `new_per_day` открытого набора.
- Процесс сбора через полночь UTC записывает весь расход в новые сутки (запас 2200 из ~3000 это покрывает).
- `/admin` по сырым событиям (12 недель); «конец матча → матч на сайте» — до `match_seen`.
- «Сообщить о проблеме» в клиенте — GitHub Issues: сервер обращений не видит, в карточке только `client_error`.
- Живая база: стёртые строки `visits` и прежняя соль могут лежать в свободных страницах файла/WAL до перезаписи
  (`secure_delete` на рабочих соединениях не включён); сутки сворачиваются первым запросом после полуночи — если площадка спит дольше суток, ключи лежат дольше 48 ч (доступа к ним снаружи нет).
