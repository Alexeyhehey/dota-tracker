# Карта знаний: сайт DotaImprove

Обновлено: 09.12.2026. Сверяйся с кодом.

## Устройство
- `docs/index.html` — оболочка, подключает `app.js?v=N` и `style.css?v=N`; тот же номер — в `server/app.py`
  (сервер отдаёт `?v=`-файлы с кэшем на год, gzip, слабые ETag). Номер поднимать при каждой правке.
- `docs/app.js` — одностраничное приложение без сборки: маршруты по `#/…` (`#/account` — кабинет), данные
  игрока из `/u/<id>/data/*.json` (`p<id>.json`, `bench.json`, `draft.json`, `ai.json`), `/api/me`, `/api/catalog`.
- `docs/style.css`, `docs/landing.css` (главная гостя), `docs/fonts/` (Inter).
- `docs/data/` — данные Алекса для локального режима/тестов; `ai.sample.json` в .gitignore.

## Правила владельца
- Просто по умолчанию: итог + одна цель; остальное — под «Подробно» (`detailed()`, localStorage `dt_detail`).
- Золото только у цели и главной кнопки. Шрифт Inter (пару Onest + Oswald владелец отверг 08.12).
- Графики — одна линия + один ориентир, подсказка по наведению. Приветственная страница крупная, логотип слева.
- Профили открыты по умолчанию; в кабинете: видимость (public/link/private), мои герои, выгрузка, удаление.

## Локализация
- Словари `ru`/`en`, `t(key, params)`, множественное число (1/2/5 для ru), даты и числа через `Intl`.
- Язык: вошедший — `users.lang` (сохраняется через `PUT /api/me/settings`), гость — выбор в localStorage, иначе
  `navigator.language` (ru/uk/be/kk → ru, иначе en). `<html lang>` меняется.
- Тексты с сервера в данных — рядом русское поле и `*_en`; старые данные без `*_en` показываются по-русски.
- Тест-сторож в `tests/test_site.js` ловит русскую строку мимо словаря и расхождение ключей ru/en.

## Главная гостя (`/`, `/en`) — с 09.12
- Разметка и пример — `server/landing.py`, маршрут — `Handler.home` в `server/app.py`, тексты — `landing.*` в
  `server/texts.py` (ru/en, ключи должны совпадать), стили — `docs/landing.css?v=N` (номер — в `landing.CSS`).
- `/en` — всегда английская (поиск и боты превью не шлют Accept-Language), `/` — аккаунт → cookie `lang` →
  Accept-Language (без заголовка — ru). Переключатель RU/EN — ссылки `/?lang=ru` и `/en`; выбор пишется в cookie
  `lang` **без HttpOnly** (`lang_cookie`): app.js перезаписывает её через `document.cookie`, а HttpOnly-cookie скрипт
  перезаписать не может. Вход через Steam берёт язык из этой cookie → аккаунт с `/en` создаётся английским.
- `hreflang` ru=`/`, en=`/en`, x-default=`/en` (решение владельца), canonical на себя, og:* и twitter:card;
  `og:image` — `docs/og-ru.png`/`og-en.png`, настоящие снимки первого экрана 1200×630 (headless Chrome,
  `--window-size=1200,630 --screenshot`). Поменял первый экран — пересними. Значок — `docs/favicon.svg`.
- Пример — настоящий матч владельца (`landing.EXAMPLE`: 149662075 / 9040829911, правило R-CS10). Числа читаются при
  отдаче из `<DT_DATA>/149662075/p149662075.json` тем же правилом, что `nextMatchGoal` в app.js (lh5 на минуте →
  ceil(ev.pro_p50)), кэш по mtime. Ориентиры профи пересчитываются: в `docs/data` у этого матча цель 48, на живом
  сайте 50 — поэтому не снимок в коде. Нет файла — `landing.SNAPSHOT` (живые числа 09.12). Ссылки «Открыть этот
  разбор» и вторая кнопка — только если профиль открыт гостю (`accounts.can_read`). Меняешь логику цели в app.js —
  проверь `from_match` и тест `test_landing_example_is_a_real_match`.
- Карточка повторяет классы goalCard (`.match-next-goal`, `.goal-pair`, `.goal-bar`), но landing.css снимает с неё
  рамку, боковую полосу и капс (одна плоскость в `.landing-example`, без вложенной карточки). Полоска — SVG `<rect
  width="N%">`: у главной CSP `style-src 'self'`, инлайн-`style` заблокирован.
- Детектор impeccable по живой главной: 0 находок, кроме `overused-font` (Inter — решение владельца).
- Локальный показ с примером: временные DT_DB/DT_DATA, в DT_DATA/149662075/ — файлы `docs/data`, в базе — строка
  users с account_id 149662075 (`db.migrate` перед вставкой).

## Тесты
- `node --test tests/test_site.js` — подробный вид по умолчанию; простой — `stored.delete("dt_detail")`.

## Грабли
- Забытый `?v=` → у игроков старый `app.js` на год.
- CSP `'self'`: внешние шрифты, скрипты, аналитика не загрузятся.
