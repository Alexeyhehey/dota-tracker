# Источники данных для трекера Dota 2: чем заменить или подстраховать OpenDota

Дата исследования: 2026-12-06. Метод: веб-поиск, исходный код самих сервисов на GitHub (он точнее, чем страницы, которые не открылись), официальные страницы Valve и OpenID. Ключей и токенов не создавалось, к API ходил только без авторизации.

Обозначения достоверности:
- **[офиц]** — страница или код самого поставщика;
- **[сторон]** — наблюдения сторонних проектов и форумов (полезны, но могут устареть);
- **[не проверен]** — не удалось подтвердить, использовать только после проверки на живом API.

Факт простоя: на момент исследования (2026-12-06, около 08:30) `https://api.opendota.com/api/heroes`, `/api` и `/api/metadata` отвечали у меня HTTP 521 (Cloudflare «origin не отвечает»), `Retry-After: 120`. То есть простой воспроизводится, и все цифры OpenDota ниже взяты из исходников, а не из живого `/metadata`.

---

## 0. Сводка в таблице

| Что нужно | Valve Web API | OpenDota | STRATZ | Свой разбор реплеев |
|---|---|---|---|---|
| (1) последние матчи по account_id | да (id, герой, время, lobby_type), нужен открытый профиль | да, 20 последних в `recentMatches` или `/matches` с фильтрами | да, `player.matches` | нет смысла |
| (2) детали: ряды по минутам, покупки | только итоги (K/D/A, GPM, предметы, пики) | да, если матч разобран (`gold_t`, `lh_t`, `xp_t`, `purchase_log`) | да (`networthPerMinute` подтверждён; остальные поля ряда [не проверен]) | да, всё |
| ранги игроков лобби | нет | `rank_tier` у игроков, `avg_rank_tier` в `/publicMatches` | `rank` матча подтверждён; рейтинг игрока [не проверен] | нет |
| (3) эталоны CS@10/20/30 | нет | `/benchmarks` даёт перцентили в минуту (не на 10/20/30), `/scenarios/itemTimings` даёт тайминги предметов с винрейтом | [не проверен] | считать самим |
| (4) пары героев | нет | `/heroes/{id}/matchups` (только против), `with` через `/explorer` | `heroStats.matchUp` (`vs` и `with`) | нет |
| (5) ряды для модели «в игре» | нет | `radiant_gold_adv`, `radiant_xp_adv` у разобранных матчей | `radiantNetworthLeads`, `radiantExperienceLeads`, `radiantKills`, `direKills` (подтверждены); готовая вероятность победы на сайте есть, поле API [не проверен] | да |
| (6) задержка и разбор | список минуты; детали Valve быстро | разбор по запросу `POST /request/{id}` (счёт как 10 вызовов) | разбор автоматический, сроки [не проверен] | нужна соль из GC |
| Цена | бесплатно, 100 000 вызовов/сутки | бесплатно, мало; ключ $0.01 за 100 вызовов | бесплатно, но с обязательствами | свои серверы |

---

## A. STRATZ GraphQL

### A1. Токен

- Эндпоинт: `https://api.stratz.com/graphql`. Без токена отвечает 403 `A bearer token is required for a request. View more at https://stratz.com/api` (проверил сам). Заголовок: `Authorization: Bearer <token>`.
- Токен берётся на `https://stratz.com/api` после входа через Steam: «By logging in with your Steam account, you automatically are given a Default Token». Три типа токенов: Default, Individual, Multi. Источник: [KB STRATZ, вопрос про типы токенов](https://github.com/STRATZ-eSports/knowledge-base/issues/37) [офиц].
  - **Default** — самый низкий лимит, без одобрения, «для тестов и небольших личных проектов».
  - **Individual** — выше лимиты, «для веб-приложений и общественных проектов»; нужна заявка. В октябре 2026 пользователи подавали заявку через форму с ником Discord ([issue #41](https://github.com/STRATZ-eSports/knowledge-base/issues/41), жалоба пользователя в репозитории STRATZ).
  - **Multi** — лимиты как у Default, но на каждого пользователя отдельно; предназначен для десктопных программ, где у каждого пользователя свой токен.
- Саму страницу `stratz.com/api` и `docs.stratz.com` из моей среды открыть не удалось (403), поэтому условия заявки на Individual и Multi я не читал [не проверен].

### A2. Лимиты (точные числа)

Источник: [KB STRATZ, «Are there any rate limits?»](https://github.com/STRATZ-eSports/knowledge-base/issues/15), обновлено 2021-11-22 [офиц]:

| Тип токена | в секунду | в минуту | в час | в сутки |
|---|---|---|---|---|
| Default | 20 | 250 | 2 000 | 10 000 |
| Individual | 20 | 250 | 4 000 | 20 000 |
| Multi | 20 на пользователя | 20 на пользователя | 50 на пользователя | 100 на пользователя |

- Остаток видно в разделе «My Tokens» на странице API. Исчерпал часовую квоту — новых данных нет до начала следующего часа.
- Свежие наблюдения 2026-08 из стороннего проекта ([unmekeed/manta, README](https://github.com/unmekeed/manta), [сторон]): их токен показывал 8/с, 150/мин, 1500/час, 15 000/сутки, остаток отдаётся в заголовках `x-ratelimit-remaining-hour` и `x-ratelimit-remaining-day`, при исчерпании приходит 429 с `Retry-After`. То есть реальные цифры могут отличаться от KB 2021 года; закладывать надо меньшие (см. раздел F).
- Квота считается по HTTP-запросам, а не по матчам. Корневой запрос `matches(ids: [...])` схемой разрешён, но на обычном токене отвечает «User is not an admin» (проверено сторонним проектом 2026-08-06, [сторон]). Пакетный `players(steamAccountIds: ...)` разрешён, максимум 5 id за запрос (там же).

### A3. Условия использования

- Бесплатно: «the STRATZ API is available 100% for free». Для Default-токена просят оставить ссылку на STRATZ (атрибуция), для Individual и Multi «обязательно приводить определённый объём реферального трафика» на STRATZ ([KB, «Is the STRATZ API free?»](https://github.com/STRATZ-eSports/knowledge-base/issues/31) [офиц]). Готовые плашки-бейджи там же.
- Можно ли в коммерческом сервисе: в доступных мне страницах прямого ответа нет. Default-токен описан как «для личных проектов», Individual — для «веб-приложений и общественных проектов». Условия использования отдельным документом не нашёл. [не проверен] — перед запуском написать им в Discord и получить ответ письменно.
- User-Agent: по результатам поиска официальная страница `stratz.com/api` требует `User-Agent: STRATZ_API` (цитата из выдачи, саму страницу не открыл); без него запросы из curl получают 403 с HTML «Just a moment...» от Cloudflare, с ним — 200 ([issue в стороннем проекте](https://github.com/kozz36/truesight-dota/issues/73), [сторон]). Так делают и другие проекты: [hero-grid-generator](https://github.com/hauzer/dota-hero-grid-generator/blob/master/dota_hero_grid_generator.py). Заголовок нужен на каждый запрос.
- Защита от общих токенов: если один токен используется с нескольких IP или с одного IP несколько токенов, STRATZ временно блокирует доступ (403, около часа); перевыпуск токена снимает блок сразу ([описание плагина Koishi](https://sjtdev.github.io/koishi-plugin-dota2tracker/en-US/api-403.html), [сторон]). Для нашего сервиса: токен хранить только на одном сервере.

### A4. Стабильность

- На сайте STRATZ работает весь их продукт, API называют основой ([KB, вопрос 7](https://github.com/STRATZ-eSports/knowledge-base/issues/7)). Официальной страницы статуса не нашёл [не проверен]. Известные проблемы: справочник версий игры у них отстаёт (на 2026-08-03 заканчивался на 7.40b при актуальной 7.41, [сторон]); схема меняется (`heroVsHeroMatchup` перестал подходить под прежний запрос, [сторон]). Вывод: запросы держать в одном файле и иметь проверку схемы при старте.
- Схема: GraphiQL на `https://api.stratz.com/graphiql` (ссылка из [KB](https://github.com/STRATZ-eSports/knowledge-base/issues/7)); интроспекция требует токен. Я токен не создавал, поэтому схему целиком не видел.

### A5. Запросы по пунктам (1)–(6)

Статус каждого запроса указан в комментарии.

**(1) Последние матчи игрока** — структура подтверждена косвенно (в стороннем коде есть `matches(request: {take: ...})` и `players(steamAccountId: ...)` внутри матча, `isVictory`), точные имена остальных полей [не проверен].

```graphql
# не проверен целиком: take/skip в request, isRadiant/isVictory — по сторонним проектам
query Recent($id: Long!) {
  player(steamAccountId: $id) {
    matches(request: { take: 20 }) {
      id
      didRadiantWin
      durationSeconds
      startDateTime
      lobbyType        # энум-строка: UNRANKED, RANKED, ...
      gameMode         # энум-строка: ALL_PICK, ALL_PICK_RANKED, TURBO, ...
      rank
      players(steamAccountId: $id) { heroId isRadiant isVictory kills deaths assists }
    }
  }
}
```

lobbyType и gameMode отдаются строками-энумами, а не числами, как у Valve и OpenDota ([сторон]: разбор в [stratz.py](https://github.com/unmekeed/manta/blob/HEAD/apps/data-collector/src/collector/sources/stratz.py)). Признак «ранговый ли»: lobbyType `RANKED`.

**(2) Детали матча.** Подтверждённый набор полей (рабочий код стороннего проекта, 2026-08, [сторон]):

```graphql
query($id: Long!) {
  match(id: $id) {
    id
    didRadiantWin
    durationSeconds
    gameMode
    lobbyType
    startDateTime
    rank
    radiantNetworthLeads      # ряд по минутам: преимущество Radiant по золоту (разность)
    radiantExperienceLeads    # ряд по минутам: преимущество по опыту
    radiantKills              # убийства Radiant за каждую минуту (не накопительно)
    direKills
    players {
      playerSlot
      heroId
      stats { networthPerMinute }   # золото игрока по минутам
    }
  }
}
```

Дополнительные поля, которые нужны нам, но которых я не подтвердил (проверять интроспекцией `{ __type(name: "MatchPlayerType") { fields { name } } }`, [не проверен]):

```graphql
# не проверен
players {
  steamAccountId isRadiant isVictory
  kills deaths assists goldPerMinute experiencePerMinute
  numLastHits numDenies networth
  item0Id item1Id item2Id item3Id item4Id item5Id
  stats {
    lastHitsPerMinute          # добитые крипы по минутам (имя поля не проверено)
    itemPurchases { time itemId }
  }
}
parsedDateTime                 # признак/время разбора реплея (имя не проверено)
```

Официально STRATZ утверждает, что «единственный публичный API с поминутной статистикой: last hits, denies, kills» ([KB, вопрос 19](https://github.com/STRATZ-eSports/knowledge-base/issues/19)), но имена полей там не названы. Из сторонних проектов подтверждено только `players { heroId kills numLastHits goldPerMinute }` ([описание обёртки Pipeworx](https://pipeworx.io/docs/reference/stratz/)).

**(3) Эталоны.** Готового запроса «перцентили крипов на 10/20/30 минуте» не нашёл [не проверен]. Для STRATZ практичный путь — самим собрать выборку из `stats.lastHitsPerMinute` для героя в высоком звании и посчитать перцентили (раздел F).

**(4) Пары героев.** Два варианта запроса, оба из сторонних проектов, друг другу противоречат по мелочам, поэтому [не проверен]:

```graphql
# вариант 1: «проверен вживую» автором issue (список героев, take 200)
{ heroStats { matchUp(heroIds: [14, 22, 94], take: 200) {
    heroId
    with { heroId1 heroId2 matchCount synergy winCount }
} } }

# вариант 2: из другого проекта; фильтр по рангу (энум RankBracketBasicEnum: LEGEND_ANCIENT, DIVINE_IMMORTAL...)
query Matchups($heroId: Short!, $brackets: [RankBracketBasicEnum]) {
  heroStats { matchUp(heroId: $heroId, bracketBasicIds: $brackets, take: 200) {
    heroId
    vs { heroId2 matchCount winCount }
  } }
}
```

Источники: [issue про matchUp](https://github.com/kozz36/truesight-dota/issues/73), [counters.js](https://github.com/vojtasdota/dota2-souhrn/blob/HEAD/api/counters.js) (автор сам пишет, что имена полей угадал). STRATZ ограничивает сложность запроса: при больших списках героев запрос надо резать на 20–35 героев. Винрейт героя по рангу и позиции: `heroStats { winWeek(take, bracketIds, positionIds, gameModeIds) { heroId matchCount winCount } }` (код [hero-grid-generator](https://github.com/hauzer/dota-hero-grid-generator/blob/master/dota_hero_grid_generator.py), [сторон]).

**(5) Выборка для модели «вероятность победы в игре».** Ряды `radiantNetworthLeads`, `radiantExperienceLeads`, `radiantKills`, `direKills` и `didRadiantWin` в одном запросе на матч — подтверждено выше. Один запрос = один матч (пакетный `matches(ids)` закрыт админом), то есть выборка в 20 000 матчей = 20 000 запросов = 2 дня на Default-токене при 10 000/сутки (если лимит из KB верен).

**Готовые ряды вероятности победы.** Сайт STRATZ их показывает: вероятность считает нейросеть STRATZ AI по метрике Team Match Performance ([KB, «How is win probability calculated?»](https://github.com/STRATZ-eSports/knowledge-base/issues/16), [офиц]); на странице симуляции видна и «стартовая вероятность по драфту» ([KB, Match Performance Simulation](https://github.com/STRATZ-eSports/knowledge-base/issues/33)). Отдаётся ли она полем GraphQL (я помню `winRates` у матча, но это воспоминание, а не проверка) — [не проверен]. Пробовать: интроспекция типа `MatchType`, искать поля со словами `win`, `rate`.

**(6) Задержка и разбор.** У STRATZ разбор автоматический, времени задержки в документации нет [не проверен]. Сторонний проект наблюдал, что у свежих матчей поминутных рядов ещё нет, и откладывал их на период ([stratz.py](https://github.com/unmekeed/manta/blob/HEAD/apps/data-collector/src/collector/sources/stratz.py), [сторон]). Способа «запросить разбор» в GraphQL я не нашёл [не проверен].

---

## B. OpenDota

Основа раздела — исходный код `odota/core` и `odota/web` на GitHub [офиц], потому что API и страница ключей во время исследования недоступны.

### B1. Лимиты и цена

- Без ключа: в коде по умолчанию 60 запросов в минуту ([config.ts](https://github.com/odota/core/blob/HEAD/config.ts): `NO_API_KEY_PER_MIN_LIMIT: 60`) и суточный лимит `API_FREE_LIMIT: 3000` на IP («number of api requests per day before 429 is returned»). Сторонний проект в августе 2026 наблюдал 2000 в сутки на IP ([manta README](https://github.com/unmekeed/manta), [сторон]). Рабочие значения сервер публикует в `/metadata` (`freeCallLimit`, `freeRateLimit`, `premRateLimit`), который сейчас недоступен. Планировать надо на 2000 в сутки.
- С ключом: по умолчанию 300 в минуту, суточного лимита нет; сверх бесплатной доли вызовы платные: `API_BILLING_UNIT: 100` и в интерфейсе страницы ключей цена `0.01` за 100 вызовов, то есть **$0.01 за 100 вызовов = $1 за 10 000** ([Api.tsx](https://github.com/odota/web/blob/HEAD/src/components/Api/Api.tsx), [config.ts](https://github.com/odota/core/blob/HEAD/config.ts)). Ответы 404, 429 и 500 не тарифицируются (строка `api_failure` в переводах). Ключ оформляется со входом через Steam и привязкой платёжной карты («Getting an API key requires a linked payment method»; [en-US.json](https://github.com/odota/web/blob/HEAD/src/lang/en-US.json)). Списание в начале месяца за предыдущий.
- В 2018 году объявлялся бесплатный уровень 50 000 вызовов в месяц ([блог](https://blog.opendota.com/2018/04/17/changes-to-the-api)); сейчас в коде и интерфейсе лимит дневной, так что цифра из блога устарела (текст блога сам не открыл, цифра из выдачи поиска).
- Ключ передаётся как `?api_key=...` или `Authorization: Bearer ...` ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts)).
- Тяжёлые вызовы: `/explorer` и `POST /request/{match_id}` считаются как 10 вызовов для лимита скорости, но не для оплаты ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts)). Explorer дополнительно ограничен числом одновременных запросов на процесс (по умолчанию 2), остальные получают 503.
- Условия использования отдельным документом на доступных мне страницах не нашёл; коммерческое применение в тексте API-страницы не запрещено, но и не обсуждается [не проверен]. Код проекта под MIT ([odota/core](https://github.com/odota/core)), что даёт возможность поднять собственную копию (но она требует Steam-аккаунтов и ключа Valve, см. раздел D).

### B2. История простоев

- Сейчас: HTTP 521 на всех эндпойнтах (мои запросы 2026-12-06 около 08:30).
- Раньше: [issue в odota/web от 2020-11-12 «Open Dota API server is currently down?»](https://github.com/odota/web/issues/2693). Сводной статистики аптайма или страницы статуса не нашёл [не проверен].
- Сторонний проект в августе 2026 описывает, как исчерпание дневной квоты (минус 246) остановило «весь сбор» на шесть часов ([manta README](https://github.com/unmekeed/manta), [сторон]) — это про квоту, а не про простой серверов, но показывает, что 429 нужно уметь пережить.

### B3. Эндпойнты по пунктам

База: `https://api.opendota.com/api`. Все пути ниже есть в [spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts) [офиц]; ответы живьём не проверялись (API лежит).

**(1)** `GET /players/{account_id}/recentMatches` — последние 20 матчей; колонки: `match_id, player_slot, radiant_win, hero_id, start_time, duration, game_mode, lobby_type, version, kills, deaths, assists, average_rank, xp_per_min, gold_per_min, hero_damage, tower_damage, hero_healing, last_hits, lane, lane_role, is_roaming, cluster, leaver_status, party_size` ([playerFields.ts](https://github.com/odota/core/blob/HEAD/svc/api/playerFields.ts)). Поле `version` не пустое у разобранных матчей. Глубже: `GET /players/{account_id}/matches?limit=50&offset=0&significant=0` (фильтры win, game_mode, lobby_type, hero_id, date и другие).

```bash
curl "https://api.opendota.com/api/players/123456789/recentMatches"
curl "https://api.opendota.com/api/players/123456789/matches?limit=50&project=hero_id&project=start_time&project=radiant_win&project=lobby_type&project=game_mode&project=duration&project=player_slot"
```

Ранговый ли матч: `lobby_type` 7 (ranked); 5 и 6 — старые командные и соло-ранг; `game_mode` 22 — All Pick ranked, 23 — Turbo (нумерация по [stratz.py](https://github.com/unmekeed/manta/blob/HEAD/apps/data-collector/src/collector/sources/stratz.py), совпадает с Valve).

**(2)** `GET /matches/{match_id}`. У разобранного матча в ответе есть: `players[].gold_t`, `lh_t`, `xp_t`, `dn_t` (ряды по минутам), `purchase_log` (предмет и время), `kills`, `deaths`, `assists`, `gold_per_min`, `item_0..item_5`, `backpack_0..2`, `rank_tier` у игрока, `radiant_gold_adv`, `radiant_xp_adv`, `picks_bans`, `replay_salt`, `cluster`, `version` (версия разбора), `replay_url` (если есть соль) ([MatchResponse.ts](https://github.com/odota/core/blob/HEAD/svc/api/responses/MatchResponse.ts)). Признак «реплей разобран»: наличие `version` и заполненных рядов (`gold_t`); имя точного булева поля в схеме не нашёл [не проверен].

```bash
curl "https://api.opendota.com/api/matches/8000000000"
```

**(3)** `GET /benchmarks?hero_id=14&bracket=7&role=core`: перцентили 0.1, 0.2, ... 0.9, 0.95, 0.99 для метрик `gold_per_min, xp_per_min, kills_per_min, deaths_per_min, assists_per_min, last_hits_per_min, denies_per_min, hero_damage_per_min, hero_healing_per_min, tower_damage`; `bracket` от 1 (Herald) до 8 (Immortal), `role` core или support ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts), [queries.ts](https://github.com/odota/core/blob/HEAD/svc/util/queries.ts)). Это **средняя за игру скорость**, а не крипы на 10/20/30 минуте. Тайминги предметов: `GET /scenarios/itemTimings?item=spirit_vessel&hero_id=14` — «win rates for certain item timings on a hero for items that cost at least 1400 gold», поля `item, time, games, wins` ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts)): это винрейт по времени покупки, медиану придётся считать из распределения. Эталон CS@10/20/30 для героя считается из `lh_t` выборки матчей высокого ранга (через `/explorer` или по `/publicMatches` + `/matches`).

**(4)** `GET /heroes/{hero_id}/matchups` — `hero_id, games_played, wins, advantage` по матчам за последние 365 дней, **против** других героев, без фильтра по рангу (код запроса в [spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts)). Парных «вместе с» нет: их можно получить SQL-запросом через `/explorer`.

```bash
curl "https://api.opendota.com/api/heroes/14/matchups"
# SQL — не проверен (схема таблиц не сверена живьём):
curl -G "https://api.opendota.com/api/explorer" --data-urlencode "sql=SELECT count(*) FROM public_matches WHERE start_time > extract(epoch from now()) - 86400"
```

**(5)** `GET /publicMatches?less_than_match_id=...&min_rank=70&max_rank=80`: до 100 случайно отобранных публичных матчей за вызов, поля `match_id, match_seq_num, radiant_win, start_time, duration, lobby_type, game_mode, avg_rank_tier, num_rank_tier, cluster, radiant_team, dire_team` ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts), [PublicMatchesResponse.ts](https://github.com/odota/core/blob/HEAD/svc/api/responses/PublicMatchesResponse.ts)). `GET /parsedMatches?less_than_match_id=...` — до 100 id уже разобранных матчей. Затем по одному `GET /matches/{id}` ради `radiant_gold_adv` и `radiant_xp_adv`. Готовой вероятности победы по минутам нет. Каждый матч стоит один вызов (при ключе — одна сотая цента).

**(6)** Разбор по запросу: `POST /request/{match_id}` (10 единиц лимита скорости), затем опрос `GET /request/{jobId}` ([spec.ts](https://github.com/odota/core/blob/HEAD/svc/api/spec.ts)). Если Valve уже не хранит реплей или соль не получена, запрос не сработает. Задержку «конец игры → данные» в документации не нашёл. Сторонний проект наблюдал: у свежих матчей `replay_salt` появляется с задержкой, и такие матчи откладывали на 30 минут ([manta README](https://github.com/unmekeed/manta), [сторон]). Конкретные минуты [не проверен].

---

## C. Официальный Steam Web API (IDOTA2Match_570)

### C1. Что есть

- Базовый адрес: `https://api.steampowered.com/IDOTA2Match_570/<Метод>/v1/`. Без ключа любой метод отвечает 403 «Access is denied ... verify your key= parameter» (проверил сам) — ключ нужен всегда.
- `GetMatchHistory`: параметры `account_id` (32 или 64 бит), `hero_id`, `game_mode`, `skill`, `min_players`, `league_id`, `start_at_match_id`, `matches_requested` (по умолчанию 25), `tournament_games_only`. В ответе `match_id`, `match_seq_num`, `start_time`, `lobby_type`, а у игроков `account_id`, `player_slot`, `hero_id`. Статус 15 = «профиль не разрешил доступ к истории» ([вики](https://wiki.teamfortress.com/wiki/WebAPI/GetMatchHistory); максимум для `matches_requested` там не указан, число 500 из памяти не подтверждено [не проверен]).
- `GetMatchDetails`: итоги матча и игроков: `radiant_win`, `duration`, `start_time`, `lobby_type`, `game_mode`, `cluster`, `first_blood_time`, `picks_bans`, `radiant_score/dire_score`, у игроков `kills, deaths, assists, last_hits, denies, gold_per_min, xp_per_min, item_0..5, leaver_status, hero_id` ([вики](https://wiki.teamfortress.com/wiki/WebAPI/GetMatchDetails)).
- `GetMatchHistoryBySequenceNum`: сто матчей целиком за вызов, поток всей игры по порядковому номеру. Если не задать `start_at_match_seq_num`, чтение идёт с 2011 года ([steam.py стороннего проекта](https://github.com/unmekeed/manta/blob/HEAD/apps/data-collector/src/collector/sources/steam.py), [сторон]).

### C2. Что сломано или урезано (наблюдения стороннего проекта, 2026-08-06, [сторон])

- В ответах нет ранга/MMR игроков.
- Нет рядов по минутам, только итоги.
- Нет `replay_salt` (он приходит только из Game Coordinator).
- Профили со скрытой историей отдают вместо `account_id` значение 4294967295 (0xFFFFFFFF); в потоке скрыто около 62% профилей.
- `GetMatchHistoryBySequenceNum` отдавал 429 после примерно 12 подряд вызовов даже с паузой в секунду: лимит всплесковый, обходится отступлением 2/4/8/16 с.
- Переход реплеев на Zstandard при сохранении расширения `.dem.bz2` с 2026-07-31 (патч 7.41) — к API не относится, но важно для раздела D.
- Официальной сводной страницы о «сломанных» методах Valve я не нашёл [не проверен]. Список методов есть на [steamapi.xpaw.me](https://steamapi.xpaw.me/), но страница отдаёт только названия интерфейсов, подробности подгружаются скриптом и мне недоступны; список методов по `GetSupportedAPIList` без ключа не содержит интерфейсов Dota.

### C3. Лимиты и условия ключа

- Лимит: «You are limited to one hundred thousand (100,000) calls to the Steam Web API per day» ([Steam Web API Terms of Use](https://steamcommunity.com/dev/apiterms) [офиц]).
- Ключ бесплатный (`https://steamcommunity.com/dev/apikey`); аккаунт не должен быть «limited» (по сообщению стороннего проекта; в самом ToS это не указано [сторон]). Ключ секретный, чужим не передавать.
- Условия: нельзя выдавать приложение за одобренное Valve, нельзя нарушать Steam Subscriber Agreement, нужна политика конфиденциальности для данных пользователей, данные запрашиваются только по просьбе пользователя и нужно говорить, что хранится. Valve указывает, что данные дают конечным пользователям «для личного использования», коммерческое использование в тексте не названо, и Valve «может изменить или закрыть доступ в любой момент» ([ToU](https://steamcommunity.com/dev/apiterms)).
- Для входа игрока доступ к его истории даёт только его настройка «Expose Public Match Data» (раздел E).

---

## D. Собственный разбор реплеев

### D1. Как получить ссылку

Ссылка собирается так ([код OpenDota, `buildReplayUrl`](https://github.com/odota/core/blob/HEAD/svc/util/utility.ts) [офиц]):

```
http://replay{cluster}.valve.net/570/{match_id}_{replay_salt}.dem.bz2
# для кластеров 413, 415, 417 домен dota2.com.cn
```

- `cluster` приходит и в Valve `GetMatchDetails` (поле `cluster`), и в OpenDota.
- `replay_salt` приходит только из Game Coordinator Dota 2 (запрос `CMsgGCMatchDetailsRequest`). В OpenDota это отдельный сервис `retriever.ts`: он входит в Steam под отдельными аккаунтами без Steam Guard. В его заголовке написано: **«Approx limits: 100 per account per day, 500 per IP per day»** ([retriever.ts](https://github.com/odota/core/blob/HEAD/svc/retriever.ts) [офиц]). Это значит, что на 500 разобранных матчей в сутки с одного IP уже потолок, нужно 5 аккаунтов.
- Альтернатива без собственного GC-клиента: брать `replay_salt` и `cluster` из `GET /matches/{id}` OpenDota (когда он снова работает). Для STRATZ поля соли в API я не нашёл [не проверен].
- Риски: автоматические Steam-аккаунты нарушают правила Valve для обычных аккаунтов, возможны блокировки; Steam Guard в этой схеме выключен.

### D2. Срок жизни реплеев

Источники расходятся: 7 дней ([Game Rant](https://gamerant.com/how-to-watch-replays-in-dota-2/), [форма отправки реплеев](https://docs.google.com/forms/d/19EFk4JCvcNIZteexBkt0zISY2UVCrfPyERKcdvcqZo0/viewform)) против «около двух недель» (сторонний проект, наблюдение 2026-08, [сторон]). Официального заявления Valve не нашёл [не проверен]. Закладывать надо 7 дней.

### D3. Парсеры

| Парсер | Язык | Лицензия | Что отдаёт | Заметки |
|---|---|---|---|---|
| [skadistats/clarity](https://github.com/skadistats/clarity) | Java 21+ | BSD-3-Clause | сущности, события игры, стриминг; версия 5.0.1 в README; в описании репозитория «comically fast» | обновлялся 2026-10-29 |
| [odota/parser](https://github.com/odota/parser) | Java (Maven, на основе clarity) | MIT | HTTP-сервер на порту 5600: POST .dem, ответ строки JSON | запускается с `-XX:MaxRAMPercentage=75.0`; обновлялся 2026-12-06 |
| [dotabuff/manta](https://github.com/dotabuff/manta) | Go | MIT | полный разбор Source 2 | обновлялся 2026-10-23 |

- Скорость на один матч и потребление памяти: **измеренных цифр в документации я не нашёл** [не проверен]. Косвенные данные: скачивание одного реплея 58 МиБ и обрывы на 50–110 МиБ (сторонний проект [сторон]); китайский кластер с европейского IP был недоступен, соединение висело 600 с.
- Реалистично ли на одном недорогом сервере: разбор отдельных матчей по запросу — реалистично (JVM, 2–4 ГБ ОЗУ с запасом, это моё предположение, не измерял); поток для всех игроков — нет: упирается в получение соли (100 на аккаунт в сутки), трафик (50–100 МиБ на матч: 500 матчей в день — порядка 25–50 ГБ) и поддержку формата Zstd после изменений 2026-07-31. Самостоятельный разбор имеет смысл только как запасной путь для матчей, которых нет ни у STRATZ, ни у OpenDota.

---

## E. Вход через Steam (OpenID 2.0)

### E1. Протокол

- Провайдер: `https://steamcommunity.com/openid/login` (XRDS на `https://steamcommunity.com/openid/` содержит `<URI>https://steamcommunity.com/openid/login</URI>`, проверил). Valve: Steam следует OpenID 2.0, OP Endpoint `https://steamcommunity.com/openid/` ([документация Valve](https://partner.steamgames.com/doc/features/auth)). Claimed ID имеет вид `http://steamcommunity.com/openid/id/<steamid64>` (в ответах бывает и `https://` — принимать оба, регулярка `^https?://steamcommunity\.com/openid/id/(\d{17})$`).
- Запрос входа: редирект браузера на OP с параметрами `openid.ns=http://specs.openid.net/auth/2.0`, `openid.mode=checkid_setup`, `openid.return_to=<ваш URL>`, `openid.realm=<ваш домен>`, `openid.identity` и `openid.claimed_id` оба равны `http://specs.openid.net/auth/2.0/identifier_select` (из спецификации OpenID; Valve на странице аутентификации шагов не расписывает).

### E2. Проверка подписи (check_authentication)

По спецификации ([OpenID 2.0, 11.4.2](https://openid.net/specs/openid-authentication-2_0.html) [офиц]):

1. Отправить на OP прямой **POST** (параметры только в теле) с **точными копиями всех полей ответа, кроме `openid.mode`**, и с `openid.mode=check_authentication`; `openid.ns` обязателен.
2. OP отвечает текстом `ns:http://specs.openid.net/auth/2.0` и строкой `is_valid:true` или `is_valid:false`. Я проверил, что фиктивная подпись даёт `is_valid:false`.
3. OP обязан отвечать на каждый ответ-утверждение только один раз: это защита от повторного использования.

Что дополнительно сверять самим (требования спецификации и практика):

- **Адрес OP закреплён в коде** (`https://steamcommunity.com/openid/login`), а не взят из полученных параметров или из «поиска» (discovery). Иначе злоумышленник подставляет свой сервер, который скажет `is_valid:true`. Именно эта ошибка в версии 1 пакета SocialiteProviders/Steam ([GHSA-hhw9-35p2-q2c5](https://osv.dev/vulnerability/GHSA-hhw9-35p2-q2c5), [сводка](https://advisories.gitlab.com/pkg/composer/socialiteproviders/steam)).
- **return_to**: схема, хост и путь совпадают с вашим адресом возврата (11.1 спецификации), а не просто «присутствует».
- **claimed_id** разобран регуляркой выше, берётся из `openid.claimed_id` и совпадает с `openid.identity`.
- **op_endpoint** в ответе равен `https://steamcommunity.com/openid/login`.
- **Поля, которые подписаны**: `openid.signed` должен содержать как минимум `claimed_id`, `identity`, `return_to`, `response_nonce`, `op_endpoint`, `assoc_handle` (типичный набор Steam; список из памяти, [не проверен]) — иначе подпись не защищает подмену этих полей.
- **Одноразовость**: запомнить `openid.response_nonce` (хранить сутки и отклонять повтор), в сочетании с однократностью у OP (11.3).
- **Строгая проверка ответа**: искать строку `is_valid:true` точно построчно (не `contains`), статус HTTP 200, проверка TLS-сертификата включена.
- **Привязка к своей сессии**: положить случайный `state` в `return_to` и сверить с cookie, иначе возможна подмена входа (login CSRF).
- Реальный пример последствий: [захват аккаунта в плагине WordPress из-за непроверенного утверждения Steam OpenID](https://wpscan.com/vulnerability/bc7c18f2-4e8c-47a3-a972-6162fd27aaca/) (в выдаче только заголовок, детали не читал).

Подойдёт готовая библиотека, но нужно проверять, что в ней зашит endpoint Steam (например [xpaw/steam-openid](https://packagist.org/packages/xpaw/steam-openid); её код я не читал [не проверен]).

### E3. SteamID64 в account_id

`account_id = steamid64 - 76561197960265728` (то есть младшие 32 бита; 76561197960265728 = 0x0110000100000000). Обратно: `steamid64 = account_id + 76561197960265728`. Пример: 76561198000000000 − 76561197960265728 = 39734272. Формула общеизвестная, в документации Valve на странице аутентификации прямо не приведена [не проверен].

### E4. Настройка профиля

- В клиенте Dota 2: Настройки, вкладка «Social», пункт **«Expose Public Match Data»** (в части руководств он в «Advanced Options») должен быть включён ([Dotabuff FAQ](https://dotabuff.com/pages/enabling-statistics), [руководство Hotspawn](https://www.hotspawn.com/dota2/guide/how-to-hide-match-history-in-dota)). Если он выключен, Valve `GetMatchHistory` по такому аккаунту возвращает статус 15, а в потоке матчей account_id заменяется на 4294967295 ([вики](https://wiki.teamfortress.com/wiki/WebAPI/GetMatchHistory), [steam.py](https://github.com/unmekeed/manta/blob/HEAD/apps/data-collector/src/collector/sources/steam.py)); связь именно этой настройки со статусом 15 прямо нигде не сказана, это моё сопоставление [не проверен].
- Сторонние руководства расходятся, нужна ли ещё и публичность профиля Steam; считать, что нужны обе настройки, и показать пользователю подсказку [не проверен].
- Уже накопленные записи при отключении настройки не исчезают (сторонние сообщения, [сторон]) — это важно для приватности: при хранении данных у себя надо предусмотреть удаление по запросу.

---

## F. Рекомендация

### F1. Цепочка источников

| Роль | Основной | Запасной | Что и на сколько кешировать |
|---|---|---|---|
| Список матчей игрока (1) | Valve `GetMatchHistory` по `account_id` (бесплатно, 100 000 вызовов в сутки, первоисточник) | OpenDota `recentMatches` или STRATZ `player.matches` | список: не чаще раза в 10–15 минут на игрока; id матчей хранить бессрочно |
| Итоги матча (2, часть) | Valve `GetMatchDetails` (K/D/A, GPM, предметы, пики) | OpenDota `/matches/{id}` | матч неизменяем: хранить бессрочно, кроме признаков разбора |
| Ряды, покупки, ранги, признак разбора (2, остальное) | STRATZ `match(id)` (один запрос) | OpenDota `/matches/{id}` + `POST /request/{id}`; самостоятельный разбор только для важных матчей | пока разбор не готов — повтор через 10, 30, 120 минут, затем сдаться на 24 часа; готовый разбор бессрочно |
| Эталоны (3) | свой расчёт по накопленной выборке; для прикидки OpenDota `/benchmarks` | STRATZ heroStats [не проверен] | пересчёт раз в сутки, ответ кешировать 24 часа |
| Пары героев (4) | STRATZ `heroStats.matchUp` | OpenDota `/heroes/{id}/matchups` (только против) | 24 часа; всего около 125 героев = ~125 вызовов в сутки |
| Модель в игре (5) | разовая выгрузка 20–50 тысяч матчей из STRATZ или OpenDota (`/publicMatches` + `/matches`) и подгонка у себя | оценка по готовым данным STRATZ, если поле окажется доступным | сырьё рядов хранить у себя (до 1 КБ на матч), в рабочем сервисе внешних вызовов для модели нет |
| Вход | Steam OpenID (раздел E) | нет | сессия на 30 дней |

Принципы:
1. Не зависеть от одного поставщика: у каждого пункта по два источника, переключение по ошибкам 5xx, 429, 403 и таймаутам, с экспоненциальным отступом и выключателем на 5–10 минут.
2. Все ответы по матчу хранить в своей базе в сыром виде: «матч — навсегда». При простое поставщика отдаётся накопленное, а новые матчи ставятся в очередь на дозагрузку.
3. Очередь с приоритетами: открытая сейчас страница пользователя, затем фоновые опросы, затем сбор выборки для модели (только остатком квоты).
4. Один токен STRATZ только на одном сервере (иначе блок на час).

### F2. Подсчёт запросов в сутки

Допущения (мои, не измерены): активный игрок опрашивается 6 раз в сутки; в среднем 4 новых матча на игрока в сутки; матчи разных игроков совпадают редко, поэтому деталей столько же, сколько матчей; 3 из 4 матчей ранговые и идут в глубокий разбор; эталоны и пары героев обновляются раз в сутки, ~250 вызовов. Формулы линейны, подставьте свои числа.

| Статья | Формула | 100 игроков | 1000 игроков |
|---|---|---|---|
| Список матчей (Valve) | игроки × 6 | 600 | 6 000 |
| Итоги матча (Valve) | игроки × 4 | 400 | 4 000 |
| Глубокий разбор (STRATZ) | игроки × 3 | 300 | 3 000 |
| Запасной канал при сбоях (доля 20% всех вызовов) | — | ~260 | ~2 600 |
| Эталоны и пары героев | фиксированно | 250 | 250 |
| **Итого за сутки** | | **≈1 500–1 800** | **≈15 000–16 000** |

Что из этого куда ложится:
- **Valve**: 1000 игроков = около 10 000 вызовов в сутки при потолке 100 000. Узкое место не суточный лимит, а всплески: наблюдались 429 после ~12 подряд вызовов, значит ставить паузу около секунды и очередь.
- **STRATZ на 100 игроков**: 300–400 вызовов в сутки укладываются даже в консервативные цифры (1 500 в час, 15 000 в сутки). Работает на Default-токене, но с атрибуцией (ссылкой на STRATZ).
- **STRATZ на 1000 игроков**: 3 000 вызовов в сутки плюс сбор выборки для модели. На Default-токене 10 000 в сутки и 2 000 в час хватает на сам сервис, но для выборки и для коммерческого вида продукта нужна заявка на Individual (4 000 в час, 20 000 в сутки; требуется реферальный трафик). Обязательно получить письменное подтверждение, что коммерческое применение допускается.
- **OpenDota без ключа**: 2000 в сутки на IP — хватит на запасной канал при 100 игроках (~260), но не при 1000 (~2 600 плюс эталоны); на 1000 игроков запасной канал придётся покупать: 10 000 вызовов стоят $1, то есть 2 600 вызовов — около $0.26 в сутки, примерно $8 в месяц. Нужна карта на ключ (требование страницы ключей); если карты нет, запасным каналом остаются только Valve и STRATZ.
- **Сбор выборки для модели (5)**: 30 000 матчей = 30 000 запросов STRATZ, ~3 дня остатками на Default-токене или платные ~$3 на OpenDota ($1 за 10 000). Выполнять один раз и редко обновлять (раз в месяц по 5 000 матчей, чтобы следить за патчами).

### F3. Когда платить и когда разбирать самим

- **Платить OpenDota** (около $1 на 10 000 вызовов) имеет смысл, когда запасной канал нужен постоянно или игроков больше ~300: это дешёвая страховка; ключ и карту нужно оформить заранее, а не во время простоя.
- **Просить Individual-токен STRATZ** — когда игроков больше ~300 или нужна выборка для модели, и когда подтверждено, что коммерция разрешена.
- **Разбирать реплеи самим** — только если STRATZ и OpenDota не дают нужного (например, события вроде детального минутного положения), либо при желании независимости. Цена: Steam-аккаунты для соли (100 матчей на аккаунт в сутки), трафик (50–100 МиБ на матч), поддержка формата реплеев при каждом патче, риск блокировки аккаунтов. Для старта не рекомендую.
- **Своя копия OpenDota** (MIT) — тот же набор требований (Steam-аккаунты, Postgres, Redis, ClickHouse) и ключ Valve; не для старта.

### F4. Риски

| Источник | Риски |
|---|---|
| Valve Web API | лимит всплесков (429 после ~12 вызовов подряд); данные только итоговые; 62% скрытых профилей в общем потоке (у наших пользователей по условию входа должны быть открыты); ToS: данные «для личного использования», нужна политика конфиденциальности; Valve может изменить или закрыть доступ без предупреждения |
| OpenDota | сейчас 521; один оператор и один сервер; дневной лимит на IP (2000–3000); ключ требует карту; разбор может не состояться, если реплей истёк; нет готовой вероятности победы |
| STRATZ | неясно, допустима ли коммерция; Individual требует реферального трафика и заявки; блок 403 при общем токене и при отсутствии `User-Agent: STRATZ_API`; схема меняется; на 1 матч 1 запрос; нет страницы статуса |
| Свой разбор | Steam-аккаунты и их блокировка, формат реплеев меняется (переход на Zstd 2026-07-31), 7 дней жизни реплеев, трафик и диск |
| Вход через Steam | ошибки проверки подписи ведут к захвату аккаунта; выключенная у игрока настройка «Expose Public Match Data» ломает всё остальное |

---

## Не удалось проверить

1. Страницы `stratz.com/api`, `docs.stratz.com`, `api.stratz.com/graphiql` и Medium-статья STRATZ отвечали 403 для моего клиента; условия заявки на Individual и Multi, формальные условия использования и разрешение коммерческого использования не прочитаны.
2. Схема STRATZ GraphQL целиком (нужна интроспекция с токеном; токены я не создавал). Подтверждены только поля из стороннего рабочего кода (раздел A5, запрос 2). Не подтверждены: `lastHitsPerMinute`, `itemPurchases`, `parsedDateTime`, поле готовой вероятности победы, запросы эталонов, имена `isRadiant/isVictory/numLastHits` и полей предметов, точная форма `player.matches`; два варианта `heroStats.matchUp` противоречат друг другу.
3. Фактические лимиты STRATZ сегодня: KB от 2021 года (20/с, 250/мин, 2 000/ч, 10 000/сут) против наблюдений стороннего проекта 2026-08 (8/с, 150/мин, 1 500/ч, 15 000/сут). Требование `User-Agent: STRATZ_API` взято из сторонних проектов и цитаты в выдаче поиска; саму страницу не открыл.
4. OpenDota: живой `/metadata` недоступен (521), поэтому рабочие значения `freeCallLimit`, `freeRateLimit`, `premRateLimit` взяты из значений по умолчанию в `config.ts` (60/мин без ключа, 300/мин с ключом, 3000/сутки на IP) и из наблюдения стороннего проекта (2000/сутки); страница `opendota.com/api-keys` рисуется скриптом, цену $0.01 за 100 вызовов я взял из её исходника. Отдельных условий использования, истории простоев и страницы статуса не нашёл. Ответы эндпойнтов, в том числе `/explorer` и `/scenarios`, живьём не смотрел; SQL-пример для explorer не сверен со схемой таблиц.
5. Valve: максимум `matches_requested` и глубина истории `GetMatchHistory` (в памяти 500, подтверждения нет); текущий статус каждого метода официально; задержка появления свежих матчей в `GetMatchDetails`; нужен ли для ключа «не limited» аккаунт официально.
6. Задержка «конец игры → данные» (минуты) для всех источников: числовых данных в документации нет.
7. Срок хранения реплеев у Valve: 7 дней (журналистские и форумные источники) против ~2 недель (наблюдение стороннего проекта); официального заявления нет.
8. Скорость разбора и расход ОЗУ clarity, odota/parser, manta на один матч: измерений не нашёл; поддержка Zstd после 2026-07-31 в этих парсерах не проверена.
9. OpenID: список подписываемых полей Steam (`openid.signed`) дан из памяти; библиотека xpaw/steam-openid не прочитана; нужность публичности профиля Steam кроме «Expose Public Match Data» не подтверждена.
10. Расчёты в разделе F2 основаны на моих допущениях (6 опросов, 4 матча, 3 из 4 ранговые); реальную нагрузку нужно измерить на пилоте.
