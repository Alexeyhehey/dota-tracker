# Контракт данных: патч ориентиров, варианты сборки, личные данные клиента (бета, 09.12.2026)

Общий язык для `di-coach`, `di-server`, `di-site`, `di-client` в волне 1 (`design/open-beta.md`, пакеты B, C, E, F).
Все новые поля необязательные: старые снимки, пакеты и клиенты без них работают как раньше. Предметы — внутренние
ключи OpenDota (`radiance`, `echo_sabre`), минуты — числа с одним знаком после запятой.

## 1. Пакет героя каталога: `_catalog/v<N>/heroes/<id>.json`

### Патч (номера патчей в примере — форма)
```json
"patches": ["7.40", "7.39e"],
"sources": {"bench": "opendota explorer, турнирные матчи патча 7.40 (+7.39e: мало игр)", "built": 1796727856, "catalog": "v2"}
```
- `patches` — патчи, по которым посчитаны **все** числа пакета, первым — текущий. Один патч, если на героя и роль
  хватило порога (200 игр); иначе добавляется предыдущий. Больше двух — нет: тогда роль не попадает в пакет.
- Пакет без `patches` (каталог v1) — окно 365 дней, сайт пишет как раньше.

### Варианты сборки
В блоке роли `roles.<r>` рядом с прежними полями:
```json
"core": "echo_sabre", "key_items": ["power_treads", "echo_sabre", "desolator", "black_king_bar"],
"builds": [
  {"core": "echo_sabre", "default": true, "n": 300, "share": 0.4,
   "timing": {"echo_sabre": 13.0, "desolator": 18.2, "black_king_bar": 25.5},
   "key_items": ["power_treads", "echo_sabre", "desolator", "black_king_bar"]},
  {"core": "radiance", "n": 98, "share": 0.13,
   "timing": {"radiance": 16.6, "black_king_bar": 26.0},
   "key_items": ["power_treads", "radiance", "black_king_bar"]}
]
```
(числа — форма, а не данные; настоящие считает `tools/catalog.py`)
- **Ядро матча** — первый купленный в матче предмет-кандидат: стоимость от 2000, не сапоги, не компонент другого
  кандидата этого героя на роли (правило `role_block`). Матчи без покупок (`purchase_log`) в варианты не входят.
- **Вариант** — группа матчей с одним ядром. Порог: `share` ≥ 0,08 от игр роли и `n` ≥ 30. Не больше 4 вариантов,
  по убыванию `n`.
- `timing` и `key_items` варианта — по матчам варианта, тем же правилом, что у роли (доля ≥ 0,25, до 6, по таймингу;
  сапоги роли первыми).
- `default: true` — у варианта, чьё `core` совпадает с `core` роли; если такого нет, флага нет ни у кого.
- `core` роли = самое частое ядро матча (= `default`-вариант): по текущему патчу, если у роли на нём `n_cur` ≥ 20 игр,
  иначе по всему окну. Решение 09.12: ориентир — свежий патч (у MK на 7.42 это Radiance, а не Echo Sabre прошлых
  патчей). Ядро может быть компонентом позднего предмета (Diffusal → Disperser): правило компонента действует только
  на `key_items`. Формат полей `core`, `key_items`, `timing`, `share` прежний — их читают старые клиенты и сайт.
- Авторская часть с `review.status: "waits_for_human"` в каталог не попадает (пакет идёт как `auto`), пока человек не
  поставит `approved`.

## 2. Снимок игрока: `p<id>.json`

### `heroes[h].build` — сборка игрока на герое
```json
"build": {"core": "radiance", "source": "auto", "n": 6, "catalog": true, "timing": 16.6}
```
| Поле | Значение |
|---|---|
| `core` | ядро сборки игрока |
| `source` | `manual` — выбрал в кабинете; `auto` — по своим играм; `default` — данных мало, вариант по умолчанию |
| `n` | сколько из последних 20 подробных матчей героя начаты с этого ядра (у `manual` и `default` — так же, для показа) |
| `catalog` | `true` — есть вариант каталога с этим ядром; `false` — нет (у профи меньше 30 игр) |
| `timing` | минута-ориентир цели `core`: тайминг варианта каталога; при `catalog: false` — медиана своих покупок, `null`, если своих нет |

- **Авто:** ядро каждого из последних 20 подробных матчей героя (правило из раздела 1, по покупкам матча). Сборка —
  самое частое ядро, если у него ≥ 3 матча; иначе `default` с `core` роли.
- **Вручную** (`source: manual`) — из пула (`config.json` → `pool[i].build`), даже если игр мало.
- Цель `core` (`heroes[h].goals`, `key: "core"`) и правило `R-CORE` сравнивают с `build.core` и `build.timing`. При
  `catalog: false` у цели `target_note` («мало игр профи — сравниваем с твоими играми»).
- `cfg_heroes[h].core` в снимке = `build.core`; сайт и оверлей читают его как раньше.
- Авторская часть пакета под сборку: `authored.builds.<core>` — частичная замена общих полей
  `{"stages": [...], "key_items": [...], "boots": "...", "playbook": {...}}`; отсутствующее поле берётся из общего
  `authored`.
- Нет `build` — всё как раньше: `core` роли.

### Патч ориентиров на сайте
Снимок уже несёт `catalog_version`; сайт берёт `patches` из `GET /api/catalog` (сервер добавляет поле в индекс
каталога: `heroes.<id>.patches`).

## 3. Пул: база и API (di-server)

- Миграция 7: `ALTER TABLE user_heroes ADD COLUMN build TEXT` (ключ предмета или NULL = авто).
- `PUT /api/me/heroes`: элемент `{hero_id, pos 1–5 | null, build: "<item>" | null}`. `build` проверяется по
  `const.json` (предмет существует, стоимость ≥ 2000) — иначе 400 `bad build`. Старые элементы без `build` = авто.
- `GET /api/me` → `user.pool[i].build` (как сохранено, `null` = авто) и `user.pool[i].build_auto` (что выбрал сбор, из
  снимка) — сайту для подписи «авто: Radiance».
- `pipeline.write_config` кладёт в `config.json` → `pool[i].build`.

## 4. Клиент: `POST /api/v1/client/me` (di-server отдаёт, di-client читает)

```json
{"account_id": 1181004633, "name": "…", "lang": "ru",
 "catalog_version": "v2",
 "heroes": [{"hero_id": 114, "pos": 1, "build": {"core": "radiance", "timing": 16.6, "catalog": true},
             "goal": {"rule_id": "R-CORE", "kind": "item", "target": 16.6, "item": "radiance",
                      "text": "Radiance к 16:36", "match_id": 8123456789}}]}
```
- `heroes` — пул игрока (порядок пула); `build` — из `heroes[h].build` снимка (без `source`/`n`).
- `goal` — цель на следующую игру: `usage.goal_of` последнего матча этого героя, плюс `text` — текст флага на языке
  игрока и `match_id`. Нет цели — `null`.
- Клиент кэширует ответ в `profile\client_me.json`, работает со старым кэшем без сети, запрашивает при старте и
  после конца матча (не чаще раза в 2 минуты).
- Пакеты героев клиент берёт из каталога в своём ZIP (`catalog/heroes/<id>.json`, та же форма, что раздел 1).

## 5. Места беты (di-server, di-site)

- `tools/beta.json`: `"seats": 25`, `"new_per_day": 8`, `"opendota_day": 2200`.
- Миграция 7: `CREATE TABLE invites (code TEXT PRIMARY KEY, created INTEGER NOT NULL, note TEXT, used_by INTEGER,
  used_at INTEGER)`; `ALTER TABLE users ADD COLUMN beta INTEGER` (время получения места).
- `GET /api/me` → `user.beta: {"seat": true|false, "queue": <номер в листе ожидания> | null}`; `user.consent: "<версия>" | null`;
  `user.gsi_ok` — время первого матча с оверлеем (`overlay_match`), `null`, если не было.
- Вход по ссылке `/join/<code>`: код запоминается в сессии до входа Steam, после входа — место. Без места и без кода —
  аккаунт есть, `sync` не ставится, сайт показывает лист ожидания.
- Согласие: `POST /api/me/consent {"version": "2026-12-09"}`; без согласия `sync` не ставится.

## 6. Каталог для сборки клиента (di-server отдаёт, di-client забирает)

- Сервер отдаёт неизменяемые версии каталога: `GET /catalog/<версия>/index.json` и
  `GET /catalog/<версия>/heroes/<id>.json` из `data/_catalog/v<N>/` (публично, `Cache-Control: public, max-age=31536000,
  immutable`; неизвестная версия или герой — 404). `GET /api/catalog` уже говорит текущую версию.
- `tools/fetch_catalog.py <server> <папка>` (di-client) скачивает текущую версию целиком; `tools/build_client.py
  --catalog <папка>` кладёт её в ZIP как `catalog/index.json` и `catalog/heroes/<id>.json`. Без `--catalog` сборка
  берёт последний скачанный каталог из `dist/catalog/` или падает с понятной ошибкой — ZIP без каталога не выпускаем.
