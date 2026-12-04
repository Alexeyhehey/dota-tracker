# Dota-трекер

Личный трекер прогресса в Dota 2: герои Spectre, Juggernaut, Legion Commander, Phantom Assassin — GPM, крипы к 10/20/30-й минуте, смерти, тайминги предметов, предметы и матчапы с винрейтом, путь до 4000 MMR и разбор каждой катки.

Сайт: https://alexeyhehey.github.io/dota-tracker/

## Как устроено

- **Данные** — публичный API OpenDota (у Dotabuff открытого API нет). `tracker/collect.py` раз в 3 часа в GitHub Actions забирает новые матчи, заказывает разбор свежих реплеев, считает флаги и пишет `docs/data/*.json`. Сайт — статика в `docs/`, после запуска токенов не тратит.
- **Эталоны профи** — турнирные матчи OpenDota за год, роль героя из `config.json`. Пересчёт раз в 7 дней (`collect.py --bench` — сразу).
- **Правила** — `tracker/rules.py`: жёсткие флаги без модели (крипы против нормы профи, тайминг ключевого предмета и сапог, смерти, GPM против личной нормы, уклонение/невидимость/контроль/лечение у врагов без ответа) и playbook конкретных действий на каждое правило. Меняешь правило — поднимай `RULES_VERSION`.
- **Разбор моделью и A/B** — `tracker/ai.py`: бесплатная модель (Groq gpt-oss-120b, запасная Gemini flash-lite) получает только факты катки и флаги. Ответ проверяется кодом без модели-судьи: JSON и схема, ruleId только из флагов, числа только из фактов, длина, тон, приоритет, конкретность, без «воды». Варианты задаются в `prompts/experiment.json` (сейчас e1: A — только правила, B — правила + playbook). Новое изменение анализа = новый эксперимент с новым id.
- **Голос Алекса** — кнопки на странице катки открывают issue `vote <match> <A|B|=>`; Actions засчитывает только issue владельца и закрывает их.
- **Где идёт разбор** — ключи моделей есть на ПК Алекса: задача планировщика `DotaTrackerAI` запускает `tracker/local_ai.py` (pull → ai → push, без окон). Если положить `GROQ_API_KEY` (и/или `GEMINI_API_KEY`) в Settings → Secrets → Actions, разбор пойдёт и в облаке, без включённого ПК.

## Для агентов (экономия токенов)

```
python tracker/dota.py brief [hero_id]   # сводка в ~10 строк
python tracker/dota.py hero <hero_id>    # перед каткой: цели, предметы, тяжёлые враги
python tracker/dota.py match <id>        # флаги и разбор A/B одной катки
python tracker/dota.py refresh           # обновить данные и разбор
```

То же для любого агента через MCP (stdio, без зависимостей) — инструменты `dota_brief`, `dota_hero`, `dota_match`, `dota_refresh`:

```
claude mcp add -s user dota -- python C:/dev/dota-tracker/tracker/mcp_server.py
```

## Ещё игрок

Добавь запись в `players` в `config.json` (account_id, имя, MMR-якорь и время якоря) — сайт подхватит его из `docs/data/index.json`.
