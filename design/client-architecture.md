# Настольный клиент трекера: архитектура и план (06.12.2026)

Исходное состояние (main, прочитано): `tracker/overlay.py` (1610 строк) + `coach.py` (GSI-сервер), `screen_draft.py`
(GDI BitBlt + распознавание портретов), `icons.py`, `draft.py`; запуск `pythonw tracker\overlay.py` задачей Планировщика,
данные из `docs/data/*.json`, самообновление — слежение за mtime и `os.execv`.

## Решения

| Вопрос | Выбрано | Почему | Отвергнуто |
|---|---|---|---|
| Язык и UI | Оставить Python + Tk | ~3300 строк клиента уже отлажены замерами FPS (topmost, click-through, DPI захвата); `rules.py`/`draft` общие с сервером — один язык на всё; агентам проще один стек | C#/WinUI и Tauri — переписать ~3300 строк + тесты и заново пройти замеры FPS: 3–6 недель одному с агентами, плюс второй язык навсегда. Electron — 80–150 МБ и сотни МБ ОЗУ рядом с игрой, противоречит «не мешать FPS» |
| Упаковка | Embeddable CPython 3.13 x64 + tkinter/Tcl/Tk, скопированные из полной сборки той же версии, + Inno Setup с `PrivilegesRequired=lowest` | `python.exe`/`pythonw.exe` подписаны Python Software Foundation (проверено `Get-AuthenticodeSignature`) — исполняемые файлы доверенные, наш код — `.py`; нет загрузчика-распаковщика, на который реагируют антивирусы; `._pth` изолирует `sys.path`; установка без админа; сборка — копирование файлов | PyInstaller (известные ложные срабатывания загрузчика, onefile хуже [1][2]); Nuitka (нужен компилятор C, долгая сборка, onefile тоже ловят [3]); WiX/MSI (per-user MSI неудобен); MSIX вне Store (без доверенного сертификата не ставится) |
| Автообновление | Свой апдейтер на stdlib (~300 строк): подписанный Ed25519 манифест, версии в отдельных папках, лаунчер-сторож с откатом | Все обязательные свойства (подпись независимо от HTTPS/GitHub, откат, только между матчами, поэтапная раскатка, запрет понижения) делаются прямо и проверяются тестами без сети | tufup (тянет python-tuf, securesystemslib и криптобиблиотеки [4]); Velopack (бинарь на Rust, в документации найдена только проверка SHA-256 из того же фида, подписи фида не нашёл [5]); WinSparkle (DLL, запускает установщик с UI, отката нет; EdDSA умеет [6]); MSIX App Installer (нужен доверенный сертификат) |
| Проверка подписи | Ed25519 verify на чистом Python по RFC 8032 §6 (~80 строк) + векторы §7.1 + перекрёстная проверка в CI против `cryptography` (только dev-зависимость CI) | Проверка работает только с публичными данными — побочные каналы не важны; скорость (десятки мс) не важна при проверке раз в 6 ч; ноль зависимостей | `WinVerifyTrust` — только при доверенном сертификате (позже как второй слой для установщика); ECDSA P-256 через CNG `bcrypt.dll`/ctypes — запасной вариант; пакет `cryptography` — компилируемая зависимость |
| Подпись кода | Сейчас без подписи (инструкция «Подробнее → Выполнить в любом случае», SHA-256 на сайте); после первого релиза — заявка в SignPath Foundation (бесплатно для OSS); позже — канал Microsoft Store (MSIX, подписывает Microsoft, регистрация физлица бесплатна) | Обновления после установки идут своим апдейтером и SmartScreen не касаются; предупреждение только у установщика | Azure Artifact Signing: физлицам только США и Канада [7]; EV ради SmartScreen — с 2024 EV не даёт мгновенной репутации [8] |
| Установка cfg GSI | Свой файл `gamestate_integration_<app>.cfg` с маркером, токеном и портом — во все найденные установки Dota: `HKCU\Software\Valve\Steam\SteamPath` → `steamapps\libraryfolders.vdf` → `appmanifest_570.acf` | Ничего чужого не трогаем; несколько библиотек покрыты; админ не нужен (у `Program Files (x86)\Steam` группа Users имеет FullControl — проверено на этом ПК) | Правка `localconfig.vdf` ради `-gamestateintegration` — пишем инструкцию, файлы Steam не трогаем |
| Привязка к аккаунту | Код устройства по образцу RFC 8628: клиент открывает браузер на `https://<сервер>/link?code=XXXX-XXXX`, вход через Steam, кнопка «Привязать»; клиент опрашивает сервер | Без паролей в клиенте; вход Steam OpenID уже есть на сервере | Ввод логина в клиенте; долгоживущий токен в ссылке |
| Хранение токена | 256 бит, на сервере только SHA-256; у клиента `CryptProtectData` (DPAPI, область пользователя) через ctypes; отзыв на сайте | stdlib + ctypes, токен не читается под другим пользователем Windows | Открытый текст в settings.json |
| Протокол | HTTPS JSON, 4 вызова: `bootstrap` (ETag), `match_end`, `events` (пачками), `device/*`; очередь `outbox.jsonl` без сети | Мало, предсказуемо, приватно (белый список полей) | WebSocket/постоянное соединение |
| Локальный GSI | 127.0.0.1, обязательный случайный токен, отказ при заголовке `Origin`, `Host` только `127.0.0.1:<порт>`, порт выбирается при установке | Закрывает подделку из браузера и DNS-rebinding | Надеяться на «localhost недоступен извне» |
| Распознавание драфта | Выключено по умолчанию у новых пользователей, явное включение с пояснением; выключатель в подписанном манифесте; только герои, никогда профили игроков | Серая зона правил Valve (ниже) | Всегда включено |
| Автозапуск | `HKCU\...\CurrentVersion\Run` (галочка в установщике и настройках) | Без админа, удаляется деинсталлятором | Планировщик заданий |
| Хостинг релизов | GitHub Releases + зеркало на своём сервере; хост считается недоверенным | Подпись манифеста делает хост неважным | Отдача только с GitHub |

## Архитектура

### Компоненты клиента
- **Лаунчер-сторож** `tracker/launcher.py` (~150 строк): выбирает версию, запускает приложение дочерним процессом
  `runtime\pythonw.exe`, ловит код выхода 75 («перезапусти меня в новую версию») и падения, делает откат.
- **Приложение** — нынешние `overlay.py` (окно + модель), `coach.py` (GSI-сервер), `screen_draft.py`, `icons.py`,
  `draft_core.py`; режим выбирается флагом `--installed` (иначе всё как сейчас, из git-клона).
- **Новые модули** (плоско в `tracker/`, в стиле проекта): `paths.py` (все пути и env-переопределения),
  `settings.py`, `gsi_setup.py` (поиск Dota, cfg), `ed25519.py` (verify), `release.py` (манифест, решения),
  `updater.py` (фон: проверка, скачивание, распаковка), `dpapi.py`, `account.py` (привязка), `api.py`
  (bootstrap, outbox, отправка), `settings_ui.py` (окно Tk), `version.py`.
- **Сборка** (не уходит пользователю): `tools/build_client.py`, `tools/release_sign.py`, `installer/app.iss`,
  `.github/workflows/release.yml`.

### Файлы на диске пользователя
```
%LOCALAPPDATA%\Programs\<App>\            ← Inno Setup, per-user, без админа
  runtime\        python.exe, pythonw.exe, python313.zip, ._pth, DLLs\_tkinter.pyd, tcl86t.dll, tk86t.dll, tcl\
  launcher.pyw    точка входа ярлыков и автозапуска
  versions\0.5.0\tracker\*.py     код версии (подписан в составе zip)
  versions\0.4.3\...              предыдущая (для отката), старше — удаляются
  state.json      {"current","previous","pending","bad":[...],"max_seq","install_id"}
  unins000.exe
%LOCALAPPDATA%\<App>\                     ← данные пользователя
  settings.json   позиция, шрифт, alpha, capture, live_events, gsi_port
  token.bin       токен устройства под DPAPI
  gsi_token       токен GSI (тот же, что в cfg)
  cache\          icons\, portraits\, bootstrap.json (+ETag), manifest.json
  outbox.jsonl    неотправленные match_end/events (≤ 1 МБ)
  logs\           overlay.log, launcher.log, updater.log (обрезаются как сейчас)
<Steam library>\steamapps\common\dota 2 beta\game\dota\cfg\gamestate_integration\gamestate_integration_<app>.cfg
HKCU\Software\Microsoft\Windows\CurrentVersion\Run\<App>   (если включён автозапуск)
```

### Жизненный цикл
1. **Установка.** Установщик кладёт `runtime`, `launcher.pyw`, первую версию; запускает
   `launcher.pyw --setup`: `gsi_setup` находит все установки Dota, создаёт папку `gamestate_integration` при
   отсутствии, пишет свой cfg (порт: 3010, если свободен, иначе первый свободный 3011–3030; новый токен);
   не нашёл — диалог выбора папки с проверкой `game\dota\gameinfo.gi`. Последняя страница: «добавьте
   `-gamestateintegration` в параметры запуска Dota» с картинкой и кнопкой «скопировать».
2. **Первый запуск и привязка.** Нет `token.bin` → окно «Привязать аккаунт»: `POST /device/start` → код →
   браузер на `/link?code=…` → опрос `POST /device/poll` каждые 5 с до 10 мин → токен в DPAPI. Без привязки
   оверлей работает на общих эталонах, без личных целей и без отправки.
3. **Игра.** GSI → модель → окно (как сейчас). Драфт-захват — только если пользователь включил и манифест не
   запретил. Важные события копятся и уходят пачкой (≤ 1 раз в 30 с, только при изменениях).
4. **Конец матча.** `POST_GAME` → `match_end` в outbox (вместо нынешнего `watch.py --after-game`) → сервер
   ставит разбор в очередь; через минуты разбор доступен, новый `bootstrap` подтягивается после матча.
5. **Обновление.** Фоном раз в 6 ч ± 30 мин (и через 1 мин после старта): манифест + подпись → решение →
   скачивание zip в `versions\<v>.tmp` → SHA-256 → распаковка → переименование → `pending` в state.json. Когда
   `model.idle()` (нет активного матча — та же проверка, что сейчас перед `execv`) — выход с кодом 75.
6. **Откат.** Лаунчер запускает `pending`; версия пишет «healthy», когда окно поднято, GSI-сервер слушает и прошло
   60 с. Упала раньше → версия в `bad`, запуск `current`. `current` падает 3 раза за 10 мин → `previous`.
   Падает и она → окно с путём к логу, лаунчер останавливается. Версию из `bad` больше не ставим.
7. **Удаление.** Деинсталлятор вызывает `launcher.pyw --uninstall`: удаляет свои cfg (только с маркером),
   ключ Run, по возможности отзывает токен на сервере; спрашивает, удалить ли `%LOCALAPPDATA%\<App>`.

### Манифест релиза
`manifest.json` (сырые байты подписываются, подпись — `manifest.json.sig`, base64, с id ключа):
```json
{"schema": 1, "seq": 42, "issued": "2026-12-10T12:00:00Z", "expires": "2027-01-09T00:00:00Z",
 "channels": {"stable": {"version": "0.5.0", "sha256": "…", "size": 812345,
   "urls": ["https://github.com/<repo>/releases/download/v0.5.0/app-0.5.0.zip", "https://<сервер>/r/app-0.5.0.zip"],
   "rollout": 25, "min_version": "0.4.0", "runtime": "3.13.x-1"}},
 "flags": {"capture": true, "live_events": true}}
```
Правила клиента: подпись верна одним из вшитых ключей (активный + резервный оффлайн); `seq ≥ max_seq` (иначе
отказ — защита от подсовывания старого манифеста); `version > current` и не в `bad`; ведро
`int(sha256(install_id + version)[:8], 16) % 100 < rollout`; просроченный манифест — не обновляемся, работаем
дальше и пишем в лог; `flags` применяются сразу (выключатель захвата). Откат раскатки = новая версия вперёд
(`0.5.1` с кодом `0.4.3`), понижение запрещено.

### Ключи и выпуск (единственный ручной шаг человека)
CI собирает воспроизводимый zip (сортировка, фиксированные времена) и черновик релиза **без** манифеста.
Владелец на машине, которая не исполняет автоматически код из main, запускает `tools/release_sign.py v0.5.0`:
пересобирает zip из тега локально, сверяет SHA-256 с артефактом CI (подмена в CI видна), подписывает манифест
ключом из файла под DPAPI, выкладывает манифест в релиз и на сервер. Резервный ключ — на бумаге/флешке оффлайн.
Ротация ключей — подписанной версией, которая меняет вшитый список (`tracker/release_keys.py`).

### Модель угроз обновления
| Угроза | Защита |
|---|---|
| Взлом GitHub-аккаунта, CI или хостинга, подмена zip | Подпись манифеста оффлайн-ключом; SHA-256 и размер zip внутри подписанного манифеста |
| Подмена ответа сети (MITM, прокси) | То же; HTTPS лишь дополнительный слой |
| Подсовывание старой уязвимой версии | `version > current`, `seq ≥ max_seq`, `bad` |
| «Заморозка» (вечно старый манифест) | `expires`; клиент пишет в лог и показывает пометку |
| Битая версия ломает запуск у всех | Раскатка 5→25→100 %, откат лаунчером, `bad` |
| zip-slip / zip-бомба | Распаковка только в папку версии, запрет `..`/абсолютных путей, лимит размера и числа файлов |
| Обновление посреди матча | Переключение только при `model.idle()`; скачивание — фоновый поток LOWEST |
| Утечка ключа подписи | Резервный ключ, выпуск с ротацией; ключ не лежит на машине с автозапуском кода |
| Вредонос под тем же пользователем Windows | Вне модели: он и так может всё; DPAPI от него не спасает |

### Модель угроз локального GSI-сервера
| Угроза | Защита |
|---|---|
| Веб-страница шлёт POST на 127.0.0.1 (CSRF) | Обязательный токен из cfg; отказ при любом `Origin`; лимиты тела/соединений уже есть |
| DNS-rebinding | `Host` должен быть ровно `127.0.0.1:<порт>` |
| Другая машина в сети | Привязка к 127.0.0.1 (уже), проверка адреса клиента (уже) |
| Поддельный `match_end` | Сервер сам проверяет матч по публичным данным и что в нём есть привязанный аккаунт; лимит частоты на токен |
| Порт занят другой программой | Порт выбирается при установке и пишется в cfg и settings |
| Утечка GSI в лог | Блок `auth` уже вырезается; в отправку на сервер — только белый список полей |

### Протокол клиент–сервер (контракт v1)
- `GET /api/v1/client/bootstrap` (Bearer, `If-None-Match`): профиль игрока, конфиг героев (этапы, ключевые
  предметы), цели и ступени, эталоны крипов/таймингов только по его героям, таблицы драфта, цели из последних
  разборов, `min_version`. Когда: старт, после каждого матча, раз в 6 ч. Без сети — `cache\bootstrap.json`.
- `POST /api/v1/client/match_end` `{match_id, ended_at, client_version}` — идемпотентно по `match_id`.
  Хранится в outbox до 48 ч, повтор с экспоненциальной задержкой и случайным разбросом.
- `POST /api/v1/client/events` `{match_id, events:[{clock, kind, data}]}`: `kind` из списка
  `state|kill|death|assist|level|item|score|snapshot`; снимок (`clock`, золото, net worth, крипы, K/D/A, счёт)
  не чаще 1 раза в 60 с; пачка не чаще 1 раза в 30 с; события старше конца матча не шлём.
- `POST /api/v1/device/start|poll`, `DELETE /api/v1/device` (отзыв). 401 → удалить токен, показать «привяжи снова».
- Никогда не отправляется: сырой GSI, снимки экрана, имена/ID других игроков, список процессов, пути на диске.
  Отправка событий отключается в настройках; это описано в политике приватности и в установщике.

## Правила Valve

Официальное: в объявлении о бане 40 000 аккаунтов (февраль 2023) Valve пишет, что запуск любого приложения,
читающего данные клиента Dota во время игры, ведёт к перманентному бану, а у профи — к запрету на турнирах
Valve [9]. Ловили чтением «секретной» области памяти клиента, которую обычная игра не читает [9][10]. В 2024
так же получили перманентные баны пользователи Overplus — программы, показывавшей сведения о соперниках на
драфте [11][12]. Ранее Valve патчем закрыла сторонним программам профили игроков во время выбора, разработчик
Overwolf-приложения назвал сигнал «больше никакой информации на стадии драфта» [13]. VAC по справке Steam
банит за стороннее ПО, дающее преимущество [14]. GSI — встроенный в клиент механизм Valve (документирован для
CS:GO на вики Valve [15]); для Dota нужен параметр запуска `-gamestateintegration` [16].

| | Что | Как учитывает архитектура |
|---|---|---|
| Можно | GSI: cfg в `game/dota/cfg/gamestate_integration/`, приём JSON на 127.0.0.1 | Единственный источник данных об игре |
| Можно | Отдельное окно поверх игры без встраивания (layered, click-through, topmost) | Как сейчас; никаких хуков DirectX/оверлеев через инъекцию |
| Можно | Публичная статистика (OpenDota/Steam API) вне матча, разбор после игры | Всё на сервере |
| Нельзя | Чтение/запись памяти Dota, инъекция DLL, хуки, правка игровых файлов, кроме своего cfg | Нет ни одного вызова `OpenProcess`/`ReadProcessMemory`; тест-сторож на запрещённые API в клиентском коде |
| Нельзя | Эмуляция ввода, перехват сетевого трафика игры, клиенты Game Coordinator | Не делаем |
| Нельзя | Сведения о **игроках**-соперниках (профили, история, MMR) во время драфта | Клиент и сервер не отдают такие данные до конца матча; bootstrap только про самого пользователя |
| Серая зона | Снимок экрана и распознавание вражеских **героев** на выборе (информация видна игроку, но автоматизация драфта — то, против чего Valve действовала) | По умолчанию выкл., явное включение, выключатель `flags.capture` в подписанном манифесте, только GDI-копия пикселей окна, никаких профилей |
| Серая зона | Живые подсказки и вероятность победы во время рейтинговой игры | Только из своих данных GSI и общей статистики; ничего скрытого от игрока |
| Риск FPS | GSI может влиять на частоту кадров [16] | `throttle 0.25`, приоритет BELOW_NORMAL (уже) |

## План по шагам

Общее для всех шагов: репозиторий `dota-tracker`, Python только stdlib, Windows 10/11; тесты
`python -m unittest discover -s tests` без сети и без установленной Dota; запуск владельца
`pythonw tracker\overlay.py` из git-клона должен работать после каждого шага без изменений настроек.

### Состояние на 2026-12-06

| Шаг | Что | Состояние |
|---|---|---|
| Ш1 | Автоматические задачи публикуют только данные | не начат |
| Ш2 | Проверка отправителя GSI | сделан: `Origin` и чужой `Host` отклоняются; сверки порта в `Host` нет |
| Ш3 | Пути в одном модуле | сделан (`tracker/paths.py`); `overlay.watched_data` и `draft.py` ещё на старых путях |
| Ш4 | Граница клиентского кода | сделан: `draft_core.py`, `client_files.py`, тест границы и тест на запрещённые вызовы |
| Ш5 | Поиск Dota и свой cfg GSI | сделан (`gsi_setup.py`); токен в оверлей не передаётся |
| Ш6 | Проверка подписи Ed25519 | сделан (`ed25519.py`) |
| Ш7 | Манифест релиза | сделан (`release.py`); ключей нет, утилиты подписи `tools/release_sign.py` нет |
| Ш8 | Сборка клиента | частично: воспроизводимый zip (`tools/build_client.py`); встроенного Python и сборки в CI нет |
| Ш9 | Лаунчер с откатом | сделан (`launcher.py`); `--setup`, `--uninstall`, `--selftest` нет |
| Ш10 | Загрузка обновлений | частично: один проход (`updater.py`); расписания и вызова из оверлея нет |
| Ш11 | Настройки, окно, автозапуск | частично: модель настроек и ключ Run (`settings.py`); окна нет |
| Ш12 | Установщик | не начат |
| Ш13 | Привязка аккаунта | сделан: `dpapi.py`, `account.py`, на сервере `server/devices.py`; отзыв — `POST /api/v1/device/revoke` |
| Ш14 | Данные с сервера | не начат |
| Ш15 | Конец матча и события | частично: `match_end` на сервере и очередь `outbox.py`; событий матча нет |
| Ш16 | Переезд ПК владельца | не начат |

Общее для оставшегося: оверлей новые модули не вызывает, режима `--installed` (пути установки, отметка здоровья для
лаунчера, код выхода 75, обновление по расписанию) ещё нет.

**Ш1. Автоматические задачи публикуют только данные.** Сбор и разбор запускаются из локальной проверенной копии; рабочая копия сама подтягивает из upstream только изменения данных. Файлы: `tracker/publish.py`, `tracker/watch.py`, `tracker/local_ai.py`, `tracker/od.py`, `tests/trainer/test_publish.py`.

**Ш2. Проверка отправителя у локального сервера GSI.** Токен, заголовки `Origin` и `Host` — по разделу «Модель угроз локального GSI-сервера». Файлы: `tracker/coach.py`, `tests/client/test_coach.py`.

**Ш3. Все пути — в одном модуле.** Файлы: новый `tracker/paths.py`; `overlay.py`, `coach.py`, `icons.py`,
`screen_draft.py`, `draft.py` берут `ROOT`, `DATA_DIR`, `CACHE_DIR`, `CONFIG_PATH`, `LOG_DIR` оттуда; env
`TRACKER_DATA_DIR`, `TRACKER_CACHE_DIR`, `TRACKER_CONFIG`. Не делать: менять значения по умолчанию.
Проверка: `overlay.py --test` с переопределёнными путями во временную папку — в репозитории не появляется
`.cache`; старые тесты зелёные.

**Ш4. Граница клиентского кода.** Файлы: новый `tracker/draft_core.py` (чистые `draft_tips`, `advise`,
`load_draft` без импорта `od`/`collect`), `draft.py` реэкспортирует; `tracker/client_files.py` — список файлов
клиента; тест `tests/client/test_client_boundary.py`. Сделать: тест в подпроцессе импортирует `overlay` и проверяет,
что в `sys.modules` нет `collect`, `od`, `ai`, `watch`, `publish`, `mcp_server`; второй тест ищет в файлах из
списка запрещённые вызовы (`OpenProcess`, `ReadProcessMemory`, `WriteProcessMemory`, `CreateRemoteThread`,
`SetWindowsHookEx`, `SendInput`, `keybd_event`). Не делать: менять логику советов. Проверка: тесты.

**Ш5. Поиск Dota и cfg GSI.** Файлы: новый `tracker/gsi_setup.py`, `tests/client/test_gsi_setup.py`. Сделать:
`steam_roots()` (winreg `HKCU\Software\Valve\Steam\SteamPath`, запасной `HKLM\SOFTWARE\WOW6432Node\Valve\Steam\InstallPath`;
функция чтения реестра передаётся параметром для тестов); минимальный парсер KeyValues (`"ключ" "значение"`,
`{}`, `//`-комментарии, экранирование `\\`); `dota_dirs()` — библиотеки из `steamapps\libraryfolders.vdf`, где
есть `steamapps\appmanifest_570.acf`, путь `common\<installdir>\game\dota`; `install(port, token)` — атомарно
пишет `gamestate_integration_<app>.cfg` с первой строкой-маркером `// managed-by:<app>`; существующий файл без
маркера не перезаписывает (ошибка с пояснением); `uninstall()` удаляет только файлы с маркером; CLI
`--check | --install | --uninstall | --print`. Не делать: трогать `localconfig.vdf`, чужие cfg, legacy
`gamestate_integration_tracker.cfg` владельца. Проверка: фиктивные деревья Steam во временной папке (две
библиотеки, Dota во второй; нет Dota; кривой vdf; чужой cfg с тем же именем).

**Ш6. Проверка подписи Ed25519.** Файлы: новый `tracker/ed25519.py` (только `verify(pub32, msg, sig64)`),
`tools/ed25519_sign.py` (генерация ключа и подпись — не входит в клиент), `tests/client/test_ed25519.py`. Сделать: по
RFC 8032 §6; отказ при `S ≥ L`, неканонической или не декодируемой точке, неверной длине. Не делать: свою
«оптимизацию» арифметики, импорт сторонних пакетов. Проверка: все векторы RFC 8032 §7.1 (TEST 1–3, 1024, SHA(abc)),
испорченные сообщение/подпись/ключ, `S+L`; в CI отдельный job сверяет 1000 случайных подписей с пакетом
`cryptography` (ставится только в этом job).

**Ш7. Манифест и решение об обновлении.** Файлы: новый `tracker/release.py`, `tracker/release_keys.py`
(список публичных ключей; пока тестовый), `tracker/version.py`, `tests/client/test_release.py`. Сделать: чистые функции
`verify_manifest(raw, sig, keys)`, `parse(raw)`, `decide(manifest, state, channel, now)` → `None | Target`
(версии сравнивать как кортежи чисел, правила из раздела «Манифест»). Не делать: сеть и файлы. Проверка: таблица
случаев — понижение, `seq` назад, просрочка, `bad`, ведро раскатки 0/100, неизвестная схема, чужой ключ.

**Ш8. Сборка клиента в CI.** Файлы: `tools/build_client.py`, `.github/workflows/release.yml`,
`tests/client/test_build_client.py`. Сделать: zip из `client_files.py` с фиксированными временами и порядком;
`--runtime` собирает `runtime\`: embeddable CPython той же версии, что `actions/setup-python`, + `Lib\tkinter`,
`DLLs\_tkinter.pyd`, `tcl*.dll`, `tk*.dll`, папка `tcl\` из полной установки; job на тег `v*` выкладывает zip,
`runtime.zip` и `SHA256SUMS` в черновик релиза. Не делать: хранить ключи подписи в Secrets, подписывать манифест в
CI. Проверка: две сборки дают один SHA-256; в zip только разрешённые файлы; в CI
`runtime\python.exe -c "import tkinter; tkinter.Tcl().eval('info patchlevel')"`.

**Ш9. Лаунчер с откатом.** Файлы: новый `tracker/launcher.py`, `tests/client/test_launcher.py`. Сделать: машина состояний
по `state.json` (раздел «Жизненный цикл», пп. 5–6), запись атомарная (`.tmp` + `os.replace`); дочерний процесс
`pythonw versions\<v>\tracker\overlay.py --installed`; код 75 — перечитать состояние и запустить снова; маркер
`healthy` — файл `versions\<v>\.healthy`; одиночный экземпляр — именованный мьютекс (`CreateMutexW` через ctypes).
Не делать: сеть, распаковку. Проверка: подставные «версии» — скрипты, которые падают, выходят с 75, пишут healthy;
порча state.json → восстановление из `current`.

**Ш10. Фоновый апдейтер и переключение между матчами.** Файлы: новый `tracker/updater.py`, `overlay.py`
(в режиме `--installed` вместо `check_reload/execv` — `updater.ready()` + `model.idle()` → выход 75),
`tests/client/test_updater.py`. Сделать: поток LOWEST, расписание из раздела «Жизненный цикл»; скачивание с лимитом
размера, перебор зеркал, SHA-256, безопасная распаковка, `pending`; `flags` из манифеста — в модель (Ш14).
Не делать: менять поведение клонового режима. Проверка: `http.server` на 127.0.0.1 с фикстурами, подписанными
тестовым ключом; подмена zip, подпись чужим ключом, понижение, обрыв на середине; переключение не происходит,
пока `OverlayModel` в `IN_GAME`.

**Ш11. Настройки, окно настроек, автозапуск.** Файлы: `tracker/settings.py`, `tracker/settings_ui.py`, `overlay.py`.
Сделать: в режиме `--installed` настройки из `%LOCALAPPDATA%\<App>\settings.json` (в клоне — `config.json`, как
сейчас); окно Tk: позиция/масштаб/прозрачность, «распознавать драфт» (по умолчанию выкл., с пояснением рисков),
«отправлять события матча», «запускать с Windows» (ключ Run), «отвязать аккаунт», путь к логам; оверлей подхватывает
изменения по mtime. Не делать: системный трей (нет в stdlib; позже, если нужен, через `Shell_NotifyIconW`).
Проверка: модель настроек и запись Run через подставной winreg; ручная проверка окна — по чек-листу в PR.

**Ш12. Установщик.** Файлы: `installer/app.iss`, `release.yml`. Сделать: Inno Setup, `PrivilegesRequired=lowest`,
`DefaultDirName={userpf}\<App>`, ярлыки «<App>» и «<App> — настройки», галочка автозапуска, после установки
`launcher.pyw --setup` (Ш5), при удалении `--uninstall`; страница про `-gamestateintegration`; версия и издатель в
ресурсах exe. Не делать: требовать админа, ставить в `Program Files`. Проверка в CI (windows runner):
`setup.exe /VERYSILENT /CURRENTUSER`, затем `launcher.pyw --selftest` (импорт всего, GSI на свободном порту,
выход), фиктивный Steam через `TRACKER_STEAM_ROOT`, удаление — cfg и Run исчезли.

**Ш13. Привязка аккаунта.** Файлы: `tracker/dpapi.py`, `tracker/account.py`, `tests/client/test_account.py`. Сделать:
`protect/unprotect` через `CryptProtectData/CryptUnprotectData` (crypt32, ctypes); поток кода устройства по контракту;
401 → удалить токен. Не делать: хранить токен в settings.json, логировать токен. Проверка: DPAPI-круг на Windows
(skip на других ОС); подставной сервер на 127.0.0.1: pending → ok, истёк код, отзыв.

**Ш14. Данные с сервера.** Файлы: `tracker/api.py`, `paths.py`/источник данных, `overlay.py`, `coach.py`.
Сделать: `bootstrap` с ETag и кэшем; в режиме `--installed` модель берёт конфиг героев, эталоны, ступени целей,
драфт и последние цели из bootstrap вместо `docs/data`; `flags.capture=false` гасит `ScreenDraft`. Не делать:
менять клоновый режим. Проверка: фикстура bootstrap → те же кадры `overlay.py --test`, что из `docs/data`.

**Ш15. Конец матча и события.** Файлы: `tracker/api.py` (outbox), `overlay.py` (`publisher` в режиме
`--installed` = `api.match_end`), новый `tracker/events.py` (из пары соседних GSI-состояний → события по белому
списку). Не делать: слать сырой GSI. Проверка: прогон `demo_states()` → ожидаемый список событий; outbox
переживает перезапуск, не растёт больше лимита; без сети ничего не ломается.

**Ш16. Переезд ПК владельца.** Сделать (владелец + агент): установить клиент из канала `beta`, отключить задачу
`DotaOverlay`, legacy-cfg оставить или удалить, ключ подписи — на машину без автозапуска кода. Проверка: матч с ботами,
`match_end` дошёл, обновление `beta` прошло между матчами.

**Позже.** Ш17: подпись SignPath в `release.yml` + проверка `WinVerifyTrust` установщика рантайма перед запуском.
Ш18: канал Microsoft Store (MSIX, апдейтер выключен, обновляет Store; Store не обновляет запущенный пакет по
умолчанию [17] — проверить на практике).

## Что требует денег или действий владельца
- Выбрать имя продукта без «Dota» как основного бренда (Dota — товарный знак Valve; допустимо «для Dota 2»;
  юридически не проверял).
- Добавить лицензию OSI (MIT/Apache-2.0) — нужна для SignPath Foundation; решить, что из сервера остаётся открытым.
- Сгенерировать ключи подписи релизов (активный + резервный), хранить резервный оффлайн; подписывать каждый выпуск.
- Домен и HTTPS для сервера (бесплатно: Let's Encrypt; сам домен — платно, позже; до него — адрес хостинга).
- Политика приватности на сайте (нужна SignPath и Store) — текст готовит агент, публикует владелец.
- Бесплатно сейчас: заявка в SignPath Foundation после первого публичного релиза (MFA у всех в команде, роли,
  ручное одобрение каждого выпуска, страница «Code signing policy», издатель в сертификате — SignPath Foundation) [18].
- Бесплатно позже: аккаунт разработчика Microsoft Store (физлицо, документ + селфи) [19].
- Платно позже: Certum Open Source Code Signing — от €49 (облако SimplySign, лимит 5000 подписей/мес, вход через
  мобильное приложение — неудобно для CI) [20]; Azure Artifact Signing $9.99/мес — физлицам только США/Канада [7];
  обычные OV — дороже, репутацию SmartScreen всё равно набирают со временем [8].
- Отправлять каждый установщик на проверку ложных срабатываний Microsoft (портал WDSI), пока нет подписи.

## Не удалось проверить
- Точный текст объявления Valve 2023 — прочитан через Steam News API, страница dota2.com без JS пустая; формулировку
  «любое приложение, читающее данные клиента» стоит перепроверить глазами.
- Официального заявления Valve о снимках экрана и распознавании драфта нет; как именно получал данные Overplus,
  публично не описано (разработчики утверждают, что бан был «за процесс», не за функцию [12]).
- Дата патча, закрывшего профили на драфте [13] (сайты отдали 403).
- Нужен ли `-gamestateintegration` прямо сейчас (последние источники — Overwolf/Dota Coach без дат) [16].
- Какие поля GSI в режиме игрока доступны для событий (счёт команд, Рошан, здания) — проверить по реальному
  сэмплу `.cache/gsi_draft_sample.json`.
- Размеры: embeddable + Tk ≈ 20–25 МБ на диске, установщик ≈ 12–15 МБ — оценка, замерить в Ш8.
- Скорость чистого Ed25519 verify (оценка — десятки мс) — замерить в Ш6.
- Предустановлен ли Inno Setup на `windows-latest`; запасной путь — скачивание с проверкой SHA-256.
- Что файлы, скачанные `urllib`, не получают Mark-of-the-Web и не проверяются SmartScreen (известное поведение,
  на Windows 11 26200 не проверял).
- Права `Users: FullControl` на папку Steam проверены только на этом ПК; при другом месте установки нужен
  понятный отказ с советом.
- Velopack: проверка подписи фида не найдена в документации — возможно, есть, не нашёл.
- Как Store обращается с обновлением запущенного MSIX-приложения [17].

## Источники
1. PyInstaller и ложные срабатывания: https://discuss.python.org/t/pyinstaller-false-positive/43171 ;
   https://groups.google.com/g/pyinstaller/c/wRz00GKw4cA/m/V2cZLBAZAwAJ
2. UPX/onefile и ML-детекты Defender: https://github.com/microsoft/apm/issues/487
3. Nuitka onefile тоже ловят: https://forum.qt.io/topic/161256/pyside6-deploy-triggers-windows-deffender-wacatac-b-ml/2
4. tufup на python-tuf: https://pypi.org/project/tufup/ ; зависимости tuf: https://packages.gentoo.org/packages/dev-python/tuf/dependencies
5. Velopack SHA256/ChecksumFailedException: https://docs.velopack.io/reference/cs/Velopack/VelopackAsset/properties/SHA256 ;
   Python-пакет: https://pypi.org/project/velopack/
6. WinSparkle EdDSA: https://github.com/vslavik/winsparkle/wiki/Upgrading-from-DSA-to-EdDSA-signatures
7. Artifact (Trusted) Signing, физлица — США/Канада: https://learn.microsoft.com/en-us/answers/questions/5810735/cant-create-a-new-trusted-signing-individual-ident ;
   цены: https://azure.microsoft.com/en-us/pricing/details/trusted-signing
8. EV больше не даёт репутации SmartScreen: https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation ;
   https://www.todesktop.com/blog/posts/windows-apps-psa-ev-certs-do-not-grant-immediate-reputation-anymore
9. Valve, «Cheaters Will Never Be Welcome in Dota» (22.02.2023): https://www.dota2.com/newsentry/3677788723152833273
   (текст через https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=570 )
10. Пересказ ловушки: https://www.gamingonlinux.com/2023/02/valve-tricks-dota-2-cheaters-and-then-bans-40000-of-them/
11. Баны пользователей Overplus: https://www.strafe.com/news/read/valve-handed-lifetime-ban-to-overplus-users/
12. Overplus, волна банов, версия разработчиков: https://habr.com/en/news/792770
13. Профили закрыты на драфте, Overwolf: https://esports.gg/news/dota-2/dota-2-update-kills-third-party-applications-including-overwolf
14. VAC: https://help.steampowered.com/faqs/view/647C-5CC1-7EA9-3C29
15. GSI на вики Valve (CS:GO): https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Game_State_Integration
16. `-gamestateintegration`: https://dev.overwolf.com/ow-native/live-game-data-gep/supported-games/dota-2 ;
    https://dotacoach.gg/en/app/faqs ; влияние на FPS: https://github-wiki-see.page/m/MrBean355/dota2-gsi/wiki/Dota-2-Setup
17. MSIX и обновление при запущенном приложении: https://devblogs.microsoft.com/insidemsix/msix-servicing-while-in-use/
18. SignPath Foundation, условия: https://signpath.org/terms
19. Store бесплатно для физлиц: https://blogs.windows.com/windowsdeveloper/2025/09/10/free-developer-registration-for-individual-developers-on-microsoft-store/ ;
    MSIX в Store подписывает Microsoft: https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msix/app-package-requirements
20. Certum Open Source (облако): https://shop.certum.eu/open-source-code-signing-on-simplysign.html
21. Ed25519: https://www.rfc-editor.org/rfc/rfc8032 (§6 реализация, §7.1 векторы)
22. Embeddable без Tcl/Tk: https://www.python.org/pipermail/new-bugs-announce/2022-November/048872.html ;
    https://docs.python.org/3.13/using/windows.html
