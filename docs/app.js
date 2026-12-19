"use strict";
const REPO = "Alexeyhehey/dota-tracker";
const CDN = "https://cdn.cloudflare.steamstatic.com";
const LEGACY_HERO_ORDER = ["67", "8", "104", "44"];
// bench.json: lh = [p50, p75, p90], gpm = [p50, p75] турнирных матчей OpenDota
const MEDALS = ["Herald", "Guardian", "Crusader", "Archon", "Legend", "Ancient", "Divine", "Immortal"];
function medal(rt) {
  const t = Math.floor(rt / 10), s = rt % 10;
  if (!MEDALS[t - 1]) return String(rt);
  return t < 8 && s ? MEDALS[t - 1] + " " + ["I", "II", "III", "IV", "V"][s - 1] : MEDALS[t - 1];
}
const S = { idx: null, player: null, p: null, c: null, bench: null, ai: null, votes: null, draft: null, aiIn: null,
  server: false, me: null, sv: null, light: false };

/* ---------- язык и строки интерфейса ---------- */
// Все строки интерфейса — в словарях RU и EN ниже и только через t(ключ, {параметры}); русский — запасной язык.
const LANGS = ["ru", "en"];
const LANG_KEY = "dt_lang";
const CIS_LANGS = ["ru", "uk", "be", "kk"];  // русскоязычным по умолчанию — русский, остальным — английский
let LANG = "ru";
/* i18n:ru:begin */
const RU = {
  "sev.bad": "Плохо",
  "sev.warn": "Внимание",
  "sev.good": "Хорошо",
  "sev.info": "К сведению",
  "pro.p50": "медиана профи",
  "loading": "Загружаем статистику матчей…",
  "outcome.unknown": "Исход неизвестен",
  "outcome.win": "Победа",
  "outcome.loss": "Поражение",
  "hero.fallback": "Герой {id}",
  "vote.equal": "равны",
  "vote.variant": "вариант {v}",
  "vote.login": "Войди через Steam, чтобы проголосовать",
  "vote.yours": "Твой голос: {v}",
  "vote.which": "Какой разбор лучше?",
  "vote.A": "Вариант A",
  "vote.B": "Вариант B",
  "vote.eq": "Равны",
  "vote.fail": "Не удалось отправить голос, попробуй ещё раз.",
  "chart.default": "График",
  "chart.empty": "Нет данных для графика",
  "chart.avg": " · среднее по 5 играм: {v}",
  "home.title": "Обзор",
  "home.last": "Последний матч",
  "home.open": "Открыть разбор",
  "home.inthis": "в этой игре",
  "mmr.est": "Оценка MMR",
  "mmr.medal": "Медаль",
  "mmr.range": "диапазон {a}–{b}",
  "mmr.from": "от {a}",
  "mmr.lobby": "Средний MMR лобби",
  "mmr.lobby.all": "по рейтинговым матчам",
  "mmr.lobby.n": "по {n} из последних 10 рейтинговых",
  "mmr.progress": "Прогресс от {a} к {b}",
  "mmr.start": "старт {a}",
  "mmr.goal": "цель {a}",
  "fact.wl": "победы / поражения в рейтинге с якоря",
  "fact.wr30": "винрейт последних 30 рейтинговых",
  "fact.pergame": "MMR за игру",
  "fact.decided": "победы / матчи с известным исходом",
  "mmr.rawnote": "{note} (по счёту игр было бы {raw}).",
  "mmr.unranked": "Неранговых игр после якоря: {n}. Они MMR не меняют.",
  "mmr.reached": "Цель достигнута.",
  "mmr.games": "До цели при текущем винрейте: примерно {n} игр.",
  "mmr.nodata": "Пока недостаточно данных для прогноза.",
  "mmr.nogain": "При таком винрейте прогнозируемого прироста нет.",
  "hc.games": "Игры",
  "hc.wr": "Винрейт",
  "hc.last10": "Последние 10",
  "hc.last10v": "{a} из {b} ({p})",
  "hc.gpm10": "GPM, последние 10",
  "hc.goals": "Целей выполнено",
  "hc.goalsv": "{a} из {b}",
  "home.last20": "Последние 20 игр",
  "strip.w": "В",
  "strip.l": "П",
  "home.stripnote": "В — победа, П — поражение; последняя игра слева.",
  "home.more": "Рейтинг по лобби, винрейт и карточки героев.",
  "fact.gold": "золото в минуту: с убийств / с фарма",
  "detail.show": "Показать подробно",
  "nav.heroes": "Герои",
  "hero.nodata": "По этому герою нет данных.",
  "n.games": ["{n} игра", "{n} игры", "{n} игр"],
  "hero.sub": "{games}, винрейт {wr}, последние 10: {a} из {b}",
  "goals.title": "Цели",
  "gh.goal": "Цель",
  "gh.now": "Сейчас",
  "gh.need": "Нужно",
  "gh.state": "Состояние",
  "goal.left.none": "не выполнено",
  "goal.left.more": "осталось {n}",
  "goal.left.less": "нужно меньше на {n}",
  "goal.ok": "выполнено",
  "goal.work": "в работе · {left}",
  "goal.na": "нет данных",
  "goal.last5": "последние 5",
  "goal.bymatches": ["по {n} матчу", "по {n} матчам", "по {n} матчам"],
  "goal.pre": "цель: ",
  "goal.min": "не меньше",
  "goal.max": "не больше",
  "goal.sub": "{pre}{dir} {target}{note} · сейчас ({sample}) {value}",
  "goal.normnote": " · {name} {value}",
  "legend.avg5": "среднее по 5 играм",
  "chart.lh": "Крипы к {m}-й минуте",
  "chart.deaths": "Смерти за игру",
  "goal.personal": "личная цель",
  "lower.better": "ниже — лучше",
  "chart.core": "Минута предмета: {item}",
  "chart.core.def": "ключевой",
  "unit.min": " мин",
  "items.title": "Предметы",
  "th.item": "Предмет",
  "th.games": "Игр",
  "th.wr": "Винрейт",
  "th.avgmin": "Ср. минута",
  "mu.worst": "Худшие враги",
  "mu.best": "Лучшие враги",
  "mu.few": "Пока мало игр: нужно минимум 2 против одного героя.",
  "th.hero": "Герой",
  "matches.title": "Матчи",
  "matches.none": "Матчей пока нет. Проверь, что общедоступная история матчей включена в Dota 2.",
  "filters.aria": "Фильтры матчей",
  "filter.all": "Все герои",
  "filter.ranked": "Только рейтинг",
  "matches.shown": "Показано {a} из {b}",
  "matches.empty": "Под фильтр ничего не подошло. Сбрось фильтр: «Все герои».",
  "matches.legend": "Флаги: красный — плохо, оранжевый — внимание, зелёный — хорошо, синий — справка.",
  "th.date": "Дата",
  "th.result": "Итог",
  "th.time": "Время",
  "th.cs": "Крипы / дены",
  "th.rating": "Рейтинг",
  "th.flags": "Флаги",
  "th.action": "Действие",
  "review.link": "Разбор",
  "review.aria": "Разбор матча",
  "badge.ranked": "рейтинг",
  "badge.normal": "обычная",
  "mode.23": "Turbo",
  "mode.18": "Ability Draft",
  "mode.11": "Только мид",
  "mode.21": "1v1 мид",
  "mode.20": "ARDM",
  "mode.19": "Событие",
  "mode.24": "Мутация",
  "mode.15": "Кастомная игра",
  "mode.other": "Особый режим",
  "mode.skip": "Особый режим — в цели и разбор не входит.",
  "matches.more": "Длительность, крипы, GPM, рейтинг и отметки разбора по каждому матчу.",
  "ai.variant": "Вариант {k}",
  "ai.none": "Разбора по этому варианту нет.",
  "ai.notready": "Вариант пока не готов.",
  "ai.failed": "Вариант не прошёл проверку ответа.",
  "ai.score": "Оценка: {v}",
  "ai.abstain": "Вариант воздержался от разбора.",
  "hero.more": "Графики по играм, предметы и герои, против которых идёт лучше и хуже.",
  "ai.step": "Вариант {k}…",
  "ai.err.check": "вариант {k} не прошёл проверку ответа: {why}",
  "ai.retry": "Вариант {k}: ответ не прошёл проверку, пробую ещё раз ({n} из 3)…",
  "chk.json": "не JSON",
  "chk.schema": "не та структура",
  "chk.rule_ids": "чужие правила",
  "chk.numbers": "числа не из фактов",
  "chk.length": "слишком длинно",
  "chk.priority": "не тот приоритет",
  "chk.result": "перепутан исход",
  "err.nolink": "{name} не отвечает или не пускает запросы из браузера",
  "err.key": "ключ не подошёл ({s})",
  "err.limit": "лимит запросов {name}{reset}, попробуй позже",
  "err.limit.reset": ", до сброса {n} с",
  "wait.limit": "Лимит запросов {name}, жду {n} с…",
  "wait.down": "{name} временно недоступен ({s}), жду {n} с…",
  "key.ph.saved": "можно использовать сохранённый ключ",
  "key.ph.new": "вставь API-ключ",
  "key.run": "Разобрать",
  "key.save": "Сохранить ключ",
  "key.forget": "Забыть ключ",
  "key.help.pre": "Бесплатный ключ: ",
  "key.help.post": ". Ключ уходит только в выбранный сервис прямо из твоего браузера; на наш сайт и в репозиторий он не попадает.",
  "key.need": "Вставь ключ.",
  "key.saved.local": "Ключ сохранён в этом браузере.",
  "key.saved.session": "Ключ сохранён до закрытия страницы.",
  "key.intro.run": "Разбери катку своим ключом прямо здесь:",
  "key.intro": "Ключ для разбора катки своей моделью:",
  "key.remember": " запомнить ключ в этом браузере",
  "key.footer": "Ключ для разбора",
  "ai.local": "Разбор сделан в твоём браузере твоим ключом и виден только здесь.",
  "ai.quiet.noparse": "Предупреждений нет. Для проверки крипов по минутам и таймингов предметов нужен разобранный реплей.",
  "ai.quiet": "Предупреждений по доступным данным нет.",
  "replay.parsed": "Реплей разобран",
  "replay.basic": "Базовые данные",
  "ai.fail": "Не получилось: {e}",
  "ai.again": "Разобрать всё равно",
  "ai.calm": "Правила не нашли в этой катке проблем, поэтому сам разбор не появится. Его можно запросить своим ключом:",
  "ai.ask": "Разбор этой катки можно сделать своим ключом:",
  "ai.heroes": "Разбор делается для героев: {list}.",
  "ai.notyet": "Разбор ещё не сделан. Факты для разбора в браузере публикуются только для 15 последних каток.",
  "ng.deaths": "Перед входом в драку проверь, какие станы враг уже потратил. Закончи следующую игру с числом смертей не больше {n}.",
  "ng.farm": "Добей хотя бы {n} крипов к {m}-й минуте.",
  "ng.item": "Попробуй собрать {item} не позднее {n} мин.",
  "ng.gpm": "В следующей игре на этом герое попробуй вернуться к своей норме — {n} GPM.",
  "ng.cmp": "После следующей игры на этом герое сравни число смертей с этой игрой ({n}).",
  "ng.fallback": "Отметь в следующей игре число добитых крипов к 10-й минуте.",
  "ng.kp": "Держись рядом с командой и приходи в драки: цель — {n} % участия в убийствах.",
  "ng.wards": ["Поставь хотя бы {n} вард за игру.", "Поставь хотя бы {n} варда за игру.", "Поставь хотя бы {n} вардов за игру."],
  "ng.stacks": ["Застакай хотя бы {n} лагерь за игру.", "Застакай хотя бы {n} лагеря за игру.", "Застакай хотя бы {n} лагерей за игру."],
  "ng.fallback.sup": "Отметь в следующей игре, сколько вардов удалось поставить.",
  "ng.keep.kp": "Закрепи: {n} %+ участия в убийствах, как в этой игре.",
  "ng.keep.wards": "Закрепи: {n}+ вардов за игру, как в этой игре.",
  "ng.keep.stacks": "Закрепи: {n}+ стаков за игру, как в этой игре.",
  "pos.1": "Позиция 1 · керри",
  "pos.2": "Позиция 2 · мид",
  "pos.3": "Позиция 3 · сложная линия",
  "pos.4": "Позиция 4 · частичная поддержка",
  "pos.5": "Позиция 5 · полная поддержка",
  "pos.badge": "позиция {n}",
  "pos.src.manual": "выбрано вручную",
  "pos.src.auto": "чаще всего в твоих играх",
  "pos.src.catalog": "по каталогу героя",
  "pos.auto": "Авто",
  "pos.label": "Позиция",
  "pos.change": "Сменить позицию",
  "pos.save": "Сохранить позицию",
  "pos.cancel": "Отмена",
  "pos.saved": "Сохранено. Цели пересчитаются после следующего импорта.",
  "pos.fail": "Не получилось сохранить позицию.",
  "pos.full": "В списке уже {n} героев — убери кого-то в кабинете, чтобы задать позицию этому.",
  "home.pos": "Твои позиции: {list}",
  "pool.poshint": "Позиция героя: «Авто» — по твоим играм. Цели поддержки (4–5) — варды, стаки и участие в драках вместо крипов.",
  "chart.kp": "Участие в убийствах, %",
  "chart.wards": "Варды за игру",
  "chart.stacks": "Стаки за игру",
  "ng.keep.farm": "Закрепи: {n}+ крипов к {m}‑й минуте, как в этой игре.",
  "ng.keep.item": "Закрепи тайминг: {item} не позднее {n} мин.",
  "ng.keep.deaths": "Закрепи: не больше {n} смертей за игру.",
  "goalcard.usual": "твоя норма",
  "obs.deaths": "Смертей за матч — {n}.",
  "obs.kda": "Убийства / смерти / помощь — {kda}.",
  "obs.gpm": "Золото в минуту — {n} GPM.",
  "obs.lh": "Добито крипов за матч — {n}.",
  "goalcard.title": "Цель на следующую игру",
  "goalcard.goal": "цель",
  "miss.both": "Крипы по минутам и тайминги покупок пока недоступны.",
  "miss.buys": "Тайминги покупок пока недоступны.",
  "miss.farm": "Крипы по минутам пока недоступны.",
  "review.nostats": "Статистика матча пока недоступна.",
  "match.nf": "Матч не найден. Вернись к списку матчей.",
  "match.back": "К списку матчей",
  "match.review": "Разбор матча",
  "match.more": "Все числа, график крипов, покупки и предметы врагов.",
  "mf.kda": "убийства / смерти / помощь",
  "mf.dur": "длительность",
  "mf.cs": "крипы / дены",
  "mf.party": "размер группы",
  "mf.medal": "медаль (OpenDota)",
  "mf.lh": "крипы: ты / он",
  "mf.gx": "золото / опыт в минуту",
  "mf.mine": "Итог",
  "mf.vs": "Против {hero}, лидера врагов по нетворсу",
  "match.of": "Матч игрока",
  "cta.say": "Такую цель после каждой катки — по твоим матчам.",
  "cta.need": "Бесплатно. Нужна открытая история матчей в настройках Dota 2.",
  "mf.nw": "нетворс: ты / он",
  "match.lite": "Для этого матча сохранены только базовые данные.",
  "flags.title": "Все наблюдения",
  "chart.minute": "{m}-я минута: {y} крипов",
  "legend.you": "ты",
  "cs.title": "Крипы по минутам",
  "cs.note": "Медиана профи — турнирные игры на этом герое: половина профи к этой минуте добивает больше. «Лучшая четверть профи» в разборе — уровень, выше которого добивает только каждый четвёртый профи.",
  "buys.title": "Покупки по минутам",
  "buy.comp": " · возможный компонент для {item} к {m}-й",
  "buy.gone": " · отсутствует в итоговом инвентаре",
  "final.title": "Итоговые предметы",
  "nodata": "Нет данных.",
  "enemies.title": "Враги и их предметы",
  "ab.extra": "Разбор ИИ (два варианта)",
  "draft.title": "Драфт",
  "draft.nodata": "Данных драфта пока нет: файл draft.json появится после ближайшего обновления.",
  "draft.nopool": "Добавь героев в пул, чтобы получить рекомендации.",
  "draft.lead": "Отметь героев врага — скажу, кого из твоих брать и что собрать.",
  "draft.enemies.aria": "Герои врага",
  "draft.add": "Добавить врага",
  "draft.clear": "Очистить",
  "draft.notfound": "Героя «{name}» не нашёл. Выбери имя из списка.",
  "draft.dup": "{name} уже среди врагов.",
  "draft.remove.aria": "Убрать: {name}",
  "draft.remove": "Убрать",
  "draft.slot": "Враг {n}",
  "draft.ph": "Имя героя",
  "draft.full": "Все пять врагов указаны",
  "draft.type": "Начни печатать и выбери имя из списка. Enter берёт первое совпадение.",
  "draft.empty": "Добавь хотя бы одного героя врага.",
  "draft.taken": "Все герои из твоего пула уже заняты.",
  "draft.pick": "Кого брать",
  "draft.take": "Бери {name}",
  "draft.adv": "преимущество против этих врагов",
  "draft.advnote": "Число — на сколько чаще обычного герой побеждает каждого из этих врагов, в сумме. Считается по твоим играм и играм профи; это не шанс победы.",
  "draft.picks": "Твои герои против этого пика",
  "draft.group.aria": "Герой для разбора",
  "draft.picknote": "Нажми на героя — ниже будут его матчапы и сборка.",
  "draft.vs": "{name} против каждого",
  "draft.th.me": "Личные матчи",
  "draft.th.pro": "Профи",
  "draft.th.total": "Итог",
  "draft.danger": "опасен",
  "draft.wg": "Личные матчи и профи: побед / игр.",
  "draft.build": "Что собрать",
  "draft.core": "Основа",
  "draft.how": "Как играть",
  "draft.notips": "Для этой комбинации советов нет.",
  "draft.more": "победы и игры по каждому матчапу — твои и у профи, надёжность оценок",
  "trust.pro": "только профи",
  "trust.pro.t": "Своих игр против этих героев нет: оценка только по играм профи.",
  "trust.few": "мало своих игр",
  "trust.few.t": "Своих игр против этих героев: {n}. Оценка в основном по играм профи.",
  "trust.own": "своих игр: {n}",
  "trust.own.t": "Оценка по твоим играм и играм профи.",
  "why.evasion": "уклонение",
  "why.invis": "невидимость",
  "why.control": "много контроля",
  "why.heal": "лечение",
  "why.phys": "физический урон",
  "why.lock": "одиночный контроль",
  "imp.title": "Импорт матчей",
  "imp.updated": "Данные на странице от {d}.",
  "imp.lastpre": "Последний матч начался ",
  "imp.check": "Проверяем состояние импорта…",
  "imp.sync": "Обновить матчи",
  "imp.reload": "Перезагрузить страницу",
  "imp.started": "Сбор запущен, обнови страницу через минуту.",
  "imp.often": "Обновлять можно не чаще раза в минуту.",
  "imp.fail": "Не получилось запустить сбор ({s}).",
  "imp.offline": "Нет связи с сервером.",
  "imp.unknown": "Состояние импорта неизвестно.",
  "imp.queued": "Идёт сбор матчей из OpenDota.",
  "imp.followup": "Ждём свежий матч или его реплей из OpenDota.",
  "imp.first": "Первый импорт ещё не завершён.",
  "imp.empty": "OpenDota пока не вернул матчи.",
  "imp.done": "Последний импорт завершён.",
  "imp.err.source": "Источник данных OpenDota сейчас не отвечает.",
  "imp.err.failed": "Не получилось собрать матчи.",
  "imp.err.budget": "Лимит обновлений на сегодня исчерпан — обновим завтра.",
  "imp.err.retry": " Повторим сами.",
  "acct.title": "Кабинет",
  "acct.login.pre": "Чтобы открыть кабинет, ",
  "acct.login": "войди через Steam",
  "acct.static": "Кабинет есть только на сервере DotaImprove.",
  "acct.foreign": "Это чужая страница. ",
  "acct.mine": "Перейти в свой кабинет",
  "acct.profile": "Профиль",
  "acct.player": "Игрок",
  "acct.nomedal": "Медаль неизвестна",
  "acct.steam": "Профиль Steam",
  "acct.app": "Приложение для Windows",
  "acct.dl": "Скачать установщик",
  "acct.linkcode": "Привязать по коду",
  "acct.appnote": "Запусти установщик, привяжи Steam и нажми «Настроить Dota». Затем перезапусти игру.",
  "acct.devices": "Привязанные устройства",
  "acct.nodev": "Устройств нет.",
  "acct.unlink": "Отвязать",
  "acct.unlinkfail": "Не получилось отвязать устройство.",
  "acct.linked": "привязано {d}",
  "acct.keytitle": "Ключ для разбора",
  "acct.logout": "Выйти",
  "acct.logoutfail": "Не удалось выйти, попробуй ещё раз.",
  "acct.account": "Аккаунт",
  "vis.title": "Кто видит мой профиль",
  "pool.title": "Мои герои",
  "data.title": "Мои данные",
  "vis.public": "Все",
  "vis.link": "По ссылке",
  "vis.private": "Только я",
  "vis.public.hint": "Страницу с твоими матчами может открыть любой.",
  "vis.link.hint": "Страницу видишь ты и те, у кого есть ссылка.",
  "vis.private.hint": "Страницу видишь только ты и твоё приложение.",
  "vis.share": "Ссылка: ",
  "vis.fail": "Не получилось сохранить, попробуй ещё раз.",
  "pool.manual": "Свой список: ",
  "pool.auto": "Подбираем сами — до 5 твоих самых частых героев за 60 дней: ",
  "pool.empty": "появятся после импорта матчей.",
  "pool.edit": "Выбрать своих",
  "pool.reset": "Вернуть автоподбор",
  "pool.saved": "Сохранено. Цели по новым героям появятся после следующего импорта.",
  "pool.fail": "Не получилось сохранить список героев.",
  "pool.nocat": "Список героев сейчас недоступен, попробуй позже.",
  "pool.max": "Можно выбрать не больше {n} героев.",
  "pool.save": "Сохранить",
  "data.export": "Скачать мои данные",
  "data.queued": "Готовим архив. Обнови страницу через минуту — здесь появится ссылка.",
  "data.often": "Архив можно запросить не чаще трёх раз в час.",
  "data.fail": "Не получилось запросить архив.",
  "data.zip": "Архив готов — скачать (до {date})",
  "data.wait": "Архив готовится…",
  "data.wait2": "Новый архив готовится…",
  "del.button": "Удалить аккаунт",
  "del.yes": "Да, удалить",
  "del.no": "Отмена",
  "del.done": "Аккаунт и все данные будут стёрты {date}. Передумаешь — просто войди через Steam до этого срока.",
  "del.login": "Войти и отменить",
  "del.fail": "Не получилось удалить аккаунт, попробуй ещё раз.",
  "del.ask": "Удалить аккаунт? Матчи, цели, разборы и привязки приложений сотрутся через 7 дней. Ты сразу выйдешь на всех устройствах.",
  "data.hint": "Архив со всем, что сервис хранит о тебе: матчи, цели, разборы, голоса. Ссылка живёт сутки.",
  "del.undo": "Отменить удаление",
  "del.undone": "Удаление отменено.",
  "del.fail2": "Не получилось отменить удаление.",
  "ab.exp": "Эксперимент {id}: два варианта разбора катки, оба строятся твоим ключом в браузере.",
  "ab.prompt": "Промпт: {v}",
  "ab.model": "Модель: {v}",
  "ab.login": "Войди через Steam, чтобы голосовать и видеть счёт",
  "ab.fa": "вариант A",
  "ab.fb": "вариант B",
  "ab.mine": "Твои голоса",
  "ab.all": "Все игроки",
  "ab.minemat": "Твои голоса по матчам",
  "ab.novotes": "Голосов пока нет. Открой катку с предупреждениями, нажми «Разобрать» и выбери лучший вариант.",
  "ab.th.match": "Матч",
  "ab.th.vote": "Голос",
  "ab.title": "A/B-эксперимент разборов",
  "ab.old": "старые голоса без привязки к паре: {n}",
  "ab.nodata": "Данных эксперимента пока нет: разборы ещё не публиковались.",
  "ab.nopairs": "Сопоставимых опубликованных пар пока нет.",
  "ab.avg": "средняя оценка",
  "ab.withreview": "матчей с разбором",
  "ab.abst": "воздержался",
  "ab.votes": "голосов",
  "ab.parsed": "разобранные реплеи",
  "ab.unparsed": "матчи без полного разбора реплея",
  "ab.header": "Эксперимент {id} · {rv} · {group} · Голосов «равны»: {n}",
  "ab.matches": "Матчи",
  "ab.nomatches": "Пока нет разобранных матчей.",
  "ab.error": "ошибка",
  "ab.abstshort": "воздерж.",
  "nav.player": "Игрок",
  "nav.home": "Обзор",
  "nav.sections": "Разделы",
  "nav.detail": "Подробно",
  "nav.menu": "Меню",
  "nav.detail.on": "Сейчас показано всё. Нажми, чтобы оставить только итог и цель.",
  "nav.detail.off": "Сейчас только итог и цель. Нажми, чтобы показать числа и графики.",
  "nav.login": "Войти через Steam",
  "dev.bar": "Тестовый вход без Steam — локальная проверка, не настоящий сайт",
  "nav.account": "Кабинет",
  "lang.label": "Язык",
  "page.fail": "Не удалось построить страницу: {e}. Обнови страницу.",
  "title.hero": "герой",
  "title.matches": "матчи",
  "title.match": "матч",
  "title.draft": "драфт",
  "title.ab": "A/B",
  "title.account": "кабинет",
  "title.home": "обзор",
  "foot.updated": "Обновлено {d}",
  "foot.source": "Источник: OpenDota",
  "foot.dev": "Для разработчиков",
  "foot.bench": "; эталоны профи: {s}",
  "foot.rules": "Версия правил: {v}",
  "init.fail.pre": "Не удалось загрузить статистику матчей. Проверь соединение и ",
  "init.fail.link": "обнови страницу",
  "terms.title": "Условия использования",
  "privacy.title": "Конфиденциальность",
  "legal.version": "Версия {v}",
  "legal.nav": "Документы",
  "terms.what.h": "Что это",
  "terms.what.p1": "DotaImprove — бесплатный открытый проект: сайт разбирает твои матчи Dota 2 и предлагает одну цель на следующую игру, а клиент для Windows показывает подсказки в оверлее поверх игры. Код открыт, его можно прочитать на GitHub.",
  "terms.what.p2": "Сервис делает один человек — Алекс (Лёша), автор проекта. Компании и юридического лица за ним нет.",
  "terms.beta.h": "Бета",
  "terms.beta.p1": "Сейчас идёт бета: места выдаются по приглашениям, всё бесплатно и без гарантий. Сервис может меняться, ломаться и временно не работать, а разбор матча может оказаться неточным.",
  "terms.beta.p2": "Подсказки — это советы, а не обещание роста рейтинга. Решения в игре принимаешь ты.",
  "terms.rules.h": "Как пользоваться",
  "terms.rules.p1": "Пользуйся сервисом для себя и по-честному: не ломай сервер, не собирай чужие данные массово и не обходи лимиты. Аккаунт можно удалить в любой момент в кабинете.",
  "terms.rules.p2": "Клиент ничего не внедряет в игру: он использует официальные данные Dota 2 (Game State Integration) и рисует своё окно поверх игры.",
  "terms.valve.h": "Valve и OpenDota",
  "terms.valve.p1": "Мы не связаны с Valve и не одобрены ею. Dota 2 — товарный знак Valve Corporation.",
  "terms.valve.p2": "Данные матчей приходят из OpenDota — это данные, которые игра делает публичными, когда в Dota 2 включено «Expose Public Match Data».",
  "terms.liability.h": "Без гарантий",
  "terms.liability.p1": "Сервис предоставляется «как есть». Автор не отвечает за простои, потерянные данные, рейтинг и решения, принятые по подсказкам, насколько это разрешает закон.",
  "terms.change.h": "Изменения",
  "terms.change.p1": "Если условия изменятся, версия поменяется, и сайт попросит принять их заново. Сейчас действует версия {v}.",
  "terms.contact.h": "Связь",
  "terms.contact.p1": "Вопросы, жалобы и просьбы удалить данные — в issues репозитория проекта на GitHub.",
  "legal.issues": "Написать в issues",
  "privacy.collect.h": "Что мы храним",
  "privacy.collect.p1": "Аккаунт Steam: SteamID, имя и аватар из публичного профиля. Вход идёт через Steam, пароль Steam нам не передаётся.",
  "privacy.collect.p2": "Публичные данные твоих матчей из OpenDota и наши расчёты по ним: разборы, цели, графики.",
  "privacy.collect.p3": "Твои настройки: язык, видимость профиля, герои и сборки, привязанные устройства клиента (название, версия и когда устройство было на связи в последний раз).",
  "privacy.collect.p4": "События по твоему аккаунту: в какие дни и в какие разделы сайта ты заходишь, какая версия клиента стоит и когда он выходил на связь, получил ли клиент данные игры, какие матчи прошли с оверлеем, какие цели тебе показаны и какие выполнены, коды ошибок. Они нужны, чтобы помогать игрокам и улучшать сервис. Видит их только администратор — автор проекта. Если в браузере включено «Не отслеживать», сайт не отправляет события о разделах и целях. В клиенте можно выключить отправку событий о данных игры, матчах с оверлеем, ошибках и обновлениях — тогда сервер не узнаёт и новую версию клиента. Когда клиент выходил на связь, записывается всегда: он обращается к серверу за твоими героями и целями.",
  "privacy.collect.p5": "Заметки администратора: если мы с тобой переписывались, администратор может записать короткую заметку и пометить статус («новый», «на связи», «тестер»). Заметки видишь и ты — они попадают в выгрузку данных.",
  "privacy.guests.h": "Гости сайта",
  "privacy.guests.p1": "Пока ты не вошёл, cookie для счёта визитов не ставятся. Рабочие cookie гость получает, только если сам переключил язык (выбранный язык), открыл ссылку-приглашение (код приглашения, на 7 дней) или начал вход через Steam (на 10 минут). Визиты считаются без привязки к человеку: из адреса и браузера получается суточный ключ, по нему нельзя узнать, кто это, и через 48 часов он стирается. Остаются только общие числа по дням: сколько визитов, какие разделы и с какого сайта пришли. Сами адрес и браузер не хранятся. Если включено «Не отслеживать» или Global Privacy Control, мы тебя не считаем вовсе.",
  "privacy.never.h": "Чего мы не собираем",
  "privacy.never.p1": "IP-адреса: они нужны только на лету — для короткого счётчика запросов, чтобы сервер не перегружали, и для суточного ключа гостя, который стирается через 48 часов. Также не собираем данные о железе, список программ, снимки экрана, чат и то, что ты печатаешь.",
  "privacy.never.p2": "Рекламы, сторонней аналитики и продажи данных нет. Cookie только рабочие: вход, выбранный язык (гостю — только если он сам переключил язык) и код приглашения (гостю, открывшему ссылку-приглашение, на 7 дней). Для счёта визитов cookie нет.",
  "privacy.keep.h": "Хранение и удаление",
  "privacy.keep.p1": "Данные хранятся, пока у тебя есть аккаунт. В кабинете, в блоке «Данные», можно выгрузить всё о себе архивом — включая события и заметки администратора — или удалить аккаунт: всё это сотрётся насовсем через 7 дней, до этого удаление можно отменить.",
  "privacy.keep.p2": "События по аккаунту хранятся 90 дней, потом остаются только общие сводки без привязки к человеку. Суточный ключ гостя живёт 48 часов.",
  "privacy.public.h": "Кто видит профиль",
  "privacy.public.p1": "По умолчанию страница с твоими матчами и разборами закрыта: её видишь только ты и твоё приложение. В кабинете её можно открыть по ссылке или всем.",
  "privacy.third.h": "Кто ещё видит данные",
  "privacy.third.p1": "OpenDota — источник данных матчей, Steam — вход и профиль. Иконки героев и предметов браузер загружает с серверов Valve, поэтому они видят адрес твоего устройства, как при любом сайте с картинками.",
  "consent.title": "Прежде чем начать",
  "consent.lead": "DotaImprove — бесплатная бета открытого проекта. Коротко о главном:",
  "consent.b1": "Мы берём публичные данные твоих матчей из OpenDota и разбираем их, чтобы предложить одну цель на следующую игру.",
  "consent.b2": "Мы не собираем снимки экрана, чат, ввод с клавиатуры и данные о железе, IP-адреса не храним. Рекламы и сторонней аналитики нет.",
  "consent.b3": "Страница с твоими матчами по умолчанию закрыта; открыть её по ссылке или всем можно в кабинете.",
  "consent.b4": "Данные можно выгрузить и удалить: через 7 дней после удаления они стираются насовсем.",
  "consent.b5": "Бета без гарантий. Мы не связаны с Valve, Dota 2 — товарный знак Valve.",
  "consent.read": "Полные тексты: ",
  "consent.accept": "Принимаю",
  "consent.decline": "Выйти",
  "consent.fail": "Не получилось сохранить согласие. Попробуй ещё раз.",
  "consent.fine": "Нажимая «Принимаю», ты соглашаешься с условиями и политикой конфиденциальности версии {v}.",
  "waitlist.title": "Бета по приглашениям",
  "waitlist.queue": "Ты в очереди: № {n}.",
  "waitlist.nonum": "Ты в списке ожидания.",
  "waitlist.text": "Места в бете выдаются понемногу, чтобы всем хватало данных и скорости. Место даёт ссылка-приглашение: открой её, войдя в этот аккаунт.",
  "waitlist.next": "Как только место твоё, сайт сам начнёт собирать твои матчи, а разбор и цель появятся здесь. Больше ничего делать не нужно.",
  "waitlist.client": "Клиент можно поставить уже сейчас: подсказки на драфте и в игре работают и без места, а разбор матчей начнётся, когда место появится.",
  "waitlist.recheck": "Проверить снова",
  "waitlist.same": "Пока без изменений.",
  "waitlist.fail": "Не получилось проверить. Попробуй позже.",
  "join.title": "Тебя пригласили в бету DotaImprove",
  "join.text": "Войди через Steam — место в бете за тобой. Мы увидим только публичные данные профиля, пароль Steam нам не нужен.",
  "join.login": "Войти через Steam",
  "join.already": "Ты уже вошёл как {name}.",
  "join.open": "Открыть DotaImprove",
  "start.guest": "Чтобы продолжить, войди через Steam.",
  "start.login": "Войти через Steam",
  "finding.title": "Ищем твои матчи",
  "finding.text": "Забираем матчи из OpenDota. Обычно это занимает до минуты, страница обновится сама.",
  "finding.first": "Первый сбор матчей ещё не запускался.",
  "finding.start": "Собрать матчи",
  "finding.error": "Не получилось получить матчи",
  "finding.retry": "Попробовать снова",
  "finding.unknown": "Не получилось узнать состояние импорта. Проверь ещё раз через минуту.",
  "finding.auto": "Страница обновится сама, когда матчи придут. Её можно закрыть и вернуться позже.",
  "finding.slow": "Сбор идёт дольше обычного. Страница больше не проверяет сама: нажми «Проверить сейчас» или зайди позже.",
  "finding.check": "Проверить сейчас",
  "finding.same": "Пока без изменений.",
  "finding.acct": "Кабинет: кто видит профиль, мои данные, выход",
  "prep.h": "Перед первой игрой",
  "prep.s1": "Открой общедоступную историю матчей в Dota 2",
  "prep.s1.where": "Настройки (шестерёнка) → Social → Options → галочка «Expose Public Match Data». Без неё OpenDota не видит твоих матчей.",
  "prep.s2": "Dota — в режиме «Окно без рамки».",
  "prep.s2.where": "Настройки → Video → режим окна «Borderless Window». В полноэкранном режиме подсказки клиента не видны поверх игры.",
  "prep.flag": "Добавь параметр запуска",
  "prep.flag.where": "Steam → Библиотека → Dota 2 → Свойства → Параметры запуска. Клиент проверяет этот параметр, но сам его не ставит.",
  "acct.tomatches": "К поиску матчей",
  "om.title": "Включи «Expose Public Match Data»",
  "om.lead": "OpenDota не видит твоих матчей: в Dota 2 они скрыты. Чтобы это исправить, нужна одна галочка:",
  "om.step1": "Запусти Dota 2 и нажми значок шестерёнки (настройки).",
  "om.step2": "Слева открой вкладку Social (в русской версии игры она переведена).",
  "om.step3": "В блоке Options поставь галочку «Expose Public Match Data».",
  "om.step4": "Сыграй одну партию: матчи, сыгранные при выключенной настройке, могут не подтянуться. Потом нажми «Проверить снова».",
  "om.note": "Это настройка самой игры, не Steam: профиль Steam может быть открыт, а матчи всё равно скрыты. Если не нашёл пункт, его название в твоей версии клиента может отличаться.",
  "om.check": "Проверить снова",
  "om.queued": "Запросили матчи у OpenDota, обычно это занимает до минуты.",
  "om.still": "Матчей пока нет. Если настройка уже включена, сыграй партию и проверь ещё раз.",
  "om.often": "Проверять можно не чаще раза в минуту.",
  "om.fail": "Не получилось запустить проверку ({s}).",
  "start.panel": "Начало",
  "start.left": "Осталось шагов: {n} из 4.",
  "start.s1": "Войти через Steam",
  "start.s2": "Установить клиент и привязать его",
  "start.s3": "Настроить Dota",
  "start.s4": "Сыграть и открыть разбор",
  "start.done": "готово",
  "start.todo": "не сделано",
  "start.now": "Сейчас",
  "start.s2.text": "Скачай установщик, запусти его и привяжи клиент к своему аккаунту.",
  "start.s2.link": "Привязать по коду",
  "gate.client.h": "Клиент с подсказками в игре",
  "start.smart": "Браузер и Windows могут предупредить об установщике: у него нет цифровой подписи. В браузере подтверди, что сохраняешь файл. Windows покажет одно из двух окон: в синем «Windows защитила ваш компьютер» нажми «Подробнее» → «Выполнить в любом случае», в окне «Предупреждение системы безопасности» — «Запустить». Код установщика открыт на GitHub.",
  "start.s3.text": "Это делается в Steam и Dota, клиент для этого не нужен:",
  "start.s3.text2": "Затем нажми в клиенте «Настроить Dota» и перезапусти игру. Отметка появится, когда клиент получит первые данные игры.",
  "start.s4.text": "Сыграй обычную партию. Через несколько минут после её конца здесь появится разбор и цель на следующую игру.",
  "start.s4.link": "Открыть матчи",
  "build.mine": "Твоя сборка: {item}",
  "build.src.manual": "выбрана тобой",
  "build.src.auto": "по твоим последним играм: {n} из 20",
  "build.src.default": "вариант по умолчанию: своих игр пока мало",
  "build.nocat": "Мало игр профи с этой сборкой: цели считаем по твоим прошлым играм.",
  "build.change": "Сменить сборку",
  "build.save": "Сохранить сборку",
  "build.cancel": "Отмена",
  "build.label": "Сборка",
  "build.auto": "Авто: {item}",
  "build.auto0": "Авто (по твоим играм)",
  "build.option": "{item} · {p} игр профи",
  "build.loading": "Ищем варианты сборки…",
  "build.none": "Вариантов сборки для этого героя пока нет.",
  "build.saved": "Сборка сохранена. Цели пересчитаются после следующего импорта.",
  "build.fail": "Не получилось сохранить сборку.",
  "build.full": "В списке уже {n} героев — убери кого-то в кабинете, чтобы выбрать сборку этому.",
  "patch.one": "Ориентиры профи: патч {p}",
  "patch.many": "Ориентиры профи: патчи {p}",
  "pool.build": "Сборка",
  "title.terms": "условия",
  "title.privacy": "конфиденциальность",
  "title.start": "начало",
  "title.join": "приглашение",
};
/* i18n:ru:end */
/* i18n:en:begin */
const EN = {
  "sev.bad": "Bad",
  "sev.warn": "Watch out",
  "sev.good": "Good",
  "sev.info": "For reference",
  "pro.p50": "pro median",
  "loading": "Loading match stats…",
  "outcome.unknown": "Result unknown",
  "outcome.win": "Win",
  "outcome.loss": "Loss",
  "hero.fallback": "Hero {id}",
  "vote.equal": "equal",
  "vote.variant": "variant {v}",
  "vote.login": "Sign in with Steam to vote",
  "vote.yours": "Your vote: {v}",
  "vote.which": "Which review is better?",
  "vote.A": "Variant A",
  "vote.B": "Variant B",
  "vote.eq": "Equal",
  "vote.fail": "Couldn't send the vote, please try again.",
  "chart.default": "Chart",
  "chart.empty": "No data for the chart",
  "chart.avg": " · 5-game average: {v}",
  "home.title": "Overview",
  "home.last": "Latest match",
  "home.open": "Open review",
  "home.inthis": "this game",
  "mmr.est": "MMR estimate",
  "mmr.medal": "Medal",
  "mmr.range": "range {a}–{b}",
  "mmr.from": "from {a}",
  "mmr.lobby": "Average lobby MMR",
  "mmr.lobby.all": "from ranked matches",
  "mmr.lobby.n": "from {n} of the last 10 ranked",
  "mmr.progress": "Progress from {a} to {b}",
  "mmr.start": "start {a}",
  "mmr.goal": "goal {a}",
  "fact.wl": "wins / losses in ranked since the anchor",
  "fact.wr30": "win rate over the last 30 ranked",
  "fact.pergame": "MMR per game",
  "fact.decided": "wins / matches with a known result",
  "mmr.rawnote": "{note} (by game count it would be {raw}).",
  "mmr.unranked": "Unranked games since the anchor: {n}. They don't change MMR.",
  "mmr.reached": "Goal reached.",
  "mmr.games": "To the goal at your current win rate: about {n} games.",
  "mmr.nodata": "Not enough data for a forecast yet.",
  "mmr.nogain": "At this win rate no gain is expected.",
  "hc.games": "Games",
  "hc.wr": "Win rate",
  "hc.last10": "Last 10",
  "hc.last10v": "{a} of {b} ({p})",
  "hc.gpm10": "GPM, last 10",
  "hc.goals": "Goals met",
  "hc.goalsv": "{a} of {b}",
  "home.last20": "Last 20 games",
  "strip.w": "W",
  "strip.l": "L",
  "home.stripnote": "W — win, L — loss; the latest game is on the left.",
  "home.more": "Lobby rating, win rate and hero cards.",
  "fact.gold": "gold per minute: kills / farm",
  "detail.show": "Show details",
  "nav.heroes": "Heroes",
  "hero.nodata": "No data for this hero.",
  "n.games": ["{n} game", "{n} games"],
  "hero.sub": "{games}, win rate {wr}, last 10: {a} of {b}",
  "goals.title": "Goals",
  "gh.goal": "Goal",
  "gh.now": "Now",
  "gh.need": "Target",
  "gh.state": "Status",
  "goal.left.none": "not met",
  "goal.left.more": "{n} to go",
  "goal.left.less": "{n} too high",
  "goal.ok": "met",
  "goal.work": "in progress · {left}",
  "goal.na": "no data",
  "goal.last5": "last 5",
  "goal.bymatches": ["from {n} match", "from {n} matches"],
  "goal.pre": "goal: ",
  "goal.min": "at least",
  "goal.max": "at most",
  "goal.sub": "{pre}{dir} {target}{note} · now ({sample}) {value}",
  "goal.normnote": " · {name} {value}",
  "legend.avg5": "5-game average",
  "chart.lh": "Last hits by minute {m}",
  "chart.deaths": "Deaths per game",
  "goal.personal": "personal goal",
  "lower.better": "lower is better",
  "chart.core": "Item timing: {item}",
  "chart.core.def": "core item",
  "unit.min": " min",
  "items.title": "Items",
  "th.item": "Item",
  "th.games": "Games",
  "th.wr": "Win rate",
  "th.avgmin": "Avg. minute",
  "mu.worst": "Worst enemies",
  "mu.best": "Best enemies",
  "mu.few": "Not enough games yet: at least 2 against one hero are needed.",
  "th.hero": "Hero",
  "matches.title": "Matches",
  "matches.none": "No matches yet. Check that “Expose Public Match Data” is turned on in Dota 2.",
  "filters.aria": "Match filters",
  "filter.all": "All heroes",
  "filter.ranked": "Ranked only",
  "matches.shown": "Showing {a} of {b}",
  "matches.empty": "Nothing matches the filter. Reset it with “All heroes”.",
  "matches.legend": "Flags: red — bad, orange — warning, green — good, blue — info.",
  "th.date": "Date",
  "th.result": "Result",
  "th.time": "Time",
  "th.cs": "Last hits / denies",
  "th.rating": "Rating",
  "th.flags": "Flags",
  "th.action": "Action",
  "review.link": "Review",
  "review.aria": "Match review",
  "badge.ranked": "ranked",
  "badge.normal": "normal",
  "mode.23": "Turbo",
  "mode.18": "Ability Draft",
  "mode.11": "Mid Only",
  "mode.21": "1v1 Mid",
  "mode.20": "ARDM",
  "mode.19": "Event",
  "mode.24": "Mutation",
  "mode.15": "Custom game",
  "mode.other": "Special mode",
  "mode.skip": "Special game mode — not part of goals and review.",
  "matches.more": "Duration, last hits, GPM, rating and review flags for every match.",
  "ai.variant": "Variant {k}",
  "ai.none": "No review for this variant.",
  "ai.notready": "This variant isn't ready yet.",
  "ai.failed": "This variant failed the answer check.",
  "ai.score": "Score: {v}",
  "ai.abstain": "This variant abstained from reviewing.",
  "hero.more": "Per-game charts, items and the heroes you do better and worse against.",
  "ai.step": "Variant {k}…",
  "ai.err.check": "variant {k} failed the answer check: {why}",
  "ai.retry": "Variant {k}: the answer failed the check, trying again ({n} of 3)…",
  "chk.json": "not JSON",
  "chk.schema": "wrong structure",
  "chk.rule_ids": "unknown rules",
  "chk.numbers": "numbers not from the facts",
  "chk.length": "too long",
  "chk.priority": "wrong priority",
  "chk.result": "result mixed up",
  "err.nolink": "{name} isn't responding or blocks requests from the browser",
  "err.key": "the key was rejected ({s})",
  "err.limit": "{name} rate limit{reset}, try again later",
  "err.limit.reset": ", resets in {n} s",
  "wait.limit": "{name} rate limit, waiting {n} s…",
  "wait.down": "{name} is temporarily unavailable ({s}), waiting {n} s…",
  "key.ph.saved": "you can use the saved key",
  "key.ph.new": "paste an API key",
  "key.run": "Analyze",
  "key.save": "Save key",
  "key.forget": "Forget key",
  "key.help.pre": "Free key: ",
  "key.help.post": ". The key goes only to the chosen service, straight from your browser; it never reaches our site or the repository.",
  "key.need": "Paste a key.",
  "key.saved.local": "Key saved in this browser.",
  "key.saved.session": "Key saved until you close the page.",
  "key.intro.run": "Analyze this game with your own key right here:",
  "key.intro": "Key for analyzing games with your own model:",
  "key.remember": " remember the key in this browser",
  "key.footer": "Analysis key",
  "ai.local": "This review was made in your browser with your key and is visible only here.",
  "ai.quiet.noparse": "No warnings. Checking last hits by minute and item timings needs a parsed replay.",
  "ai.quiet": "No warnings from the available data.",
  "replay.parsed": "Replay parsed",
  "replay.basic": "Basic data",
  "ai.fail": "Failed: {e}",
  "ai.again": "Analyze anyway",
  "ai.calm": "The rules found no problems in this game, so a review won't appear on its own. You can request one with your own key:",
  "ai.ask": "You can get a review of this game with your own key:",
  "ai.heroes": "Reviews are made for these heroes: {list}.",
  "ai.notyet": "The review isn't done yet. Facts for in-browser analysis are published only for the 15 latest games.",
  "ng.deaths": "Before you jump into a fight, check which stuns the enemy has already used. Finish the next game with no more than {n} deaths.",
  "ng.farm": "Get at least {n} last hits by minute {m}.",
  "ng.item": "Try to have {item} by minute {n}.",
  "ng.gpm": "In your next game on this hero, try to get back to your usual {n} GPM.",
  "ng.cmp": "After your next game on this hero, compare your deaths with this one ({n}).",
  "ng.fallback": "In your next game, note your last hits at minute 10.",
  "ng.kp": "Stay close to your team and show up for fights: aim for {n}% kill participation.",
  "ng.wards": ["Place at least {n} ward per game.", "Place at least {n} wards per game."],
  "ng.stacks": ["Stack at least {n} camp per game.", "Stack at least {n} camps per game."],
  "ng.fallback.sup": "In your next game, note how many wards you placed.",
  "ng.keep.kp": "Make it your usual: {n}%+ kill participation, like this game.",
  "ng.keep.wards": "Make it your usual: {n}+ wards per game, like this game.",
  "ng.keep.stacks": "Make it your usual: {n}+ stacks per game, like this game.",
  "pos.1": "Position 1 · carry",
  "pos.2": "Position 2 · mid",
  "pos.3": "Position 3 · offlane",
  "pos.4": "Position 4 · soft support",
  "pos.5": "Position 5 · hard support",
  "pos.badge": "pos {n}",
  "pos.src.manual": "set manually",
  "pos.src.auto": "most played in your games",
  "pos.src.catalog": "from the hero catalog",
  "pos.auto": "Auto",
  "pos.label": "Position",
  "pos.change": "Change position",
  "pos.save": "Save position",
  "pos.cancel": "Cancel",
  "pos.saved": "Saved. Goals will be recalculated after the next import.",
  "pos.fail": "Couldn't save the position.",
  "pos.full": "Your list already has {n} heroes — remove one in your account to set a position for this hero.",
  "home.pos": "Your positions: {list}",
  "pool.poshint": "Hero position: “Auto” follows your games. Support goals (4–5) are wards, stacks and fight participation instead of last hits.",
  "chart.kp": "Kill participation, %",
  "chart.wards": "Wards per game",
  "chart.stacks": "Stacks per game",
  "ng.keep.farm": "Make it your usual: {n}+ last hits by minute {m}, like in this game.",
  "ng.keep.item": "Make this timing your usual: {item} by minute {n}.",
  "ng.keep.deaths": "Make it your usual: {n} deaths or fewer per game.",
  "goalcard.usual": "your usual",
  "obs.deaths": "Deaths this match: {n}.",
  "obs.kda": "Kills / deaths / assists: {kda}.",
  "obs.gpm": "Gold per minute: {n} GPM.",
  "obs.lh": "Last hits this match: {n}.",
  "goalcard.title": "Goal for the next game",
  "goalcard.goal": "goal",
  "miss.both": "Last hits by minute and purchase timings aren't available yet.",
  "miss.buys": "Purchase timings aren't available yet.",
  "miss.farm": "Last hits by minute aren't available yet.",
  "review.nostats": "Match stats aren't available yet.",
  "match.nf": "Match not found. Go back to the match list.",
  "match.back": "Back to matches",
  "match.review": "Match review",
  "match.more": "All the numbers, the last-hit chart, purchases and enemy items.",
  "mf.kda": "kills / deaths / assists",
  "mf.dur": "duration",
  "mf.cs": "last hits / denies",
  "mf.party": "party size",
  "mf.medal": "medal (OpenDota)",
  "mf.lh": "last hits: you / them",
  "mf.gx": "gold / XP per minute",
  "mf.mine": "Summary",
  "mf.vs": "Against {hero}, the enemy net worth leader",
  "match.of": "Match by",
  "cta.say": "Get a goal like this after every game, from your own matches.",
  "cta.need": "Free. Your match history must be public in Dota 2 settings.",
  "mf.nw": "net worth: you / them",
  "match.lite": "Only basic data is saved for this match.",
  "flags.title": "All observations",
  "chart.minute": "Minute {m}: {y} last hits",
  "legend.you": "you",
  "cs.title": "Last hits by minute",
  "cs.note": "Pro median comes from tournament games on this hero: half of the pros have more last hits by this minute. The \"pro top quarter\" in the review is the level only one pro in four gets above.",
  "buys.title": "Purchases by minute",
  "buy.comp": " · possibly a component for {item} by minute {m}",
  "buy.gone": " · missing from the final inventory",
  "final.title": "Final items",
  "nodata": "No data.",
  "enemies.title": "Enemies and their items",
  "ab.extra": "AI review (two versions)",
  "draft.title": "Draft",
  "draft.nodata": "No draft data yet: draft.json will appear after the next update.",
  "draft.nopool": "Add heroes to your pool to get recommendations.",
  "draft.lead": "Mark the enemy heroes and I'll tell you which of yours to pick and what to build.",
  "draft.enemies.aria": "Enemy heroes",
  "draft.add": "Add an enemy",
  "draft.clear": "Clear",
  "draft.notfound": "Couldn't find the hero “{name}”. Pick a name from the list.",
  "draft.dup": "{name} is already among the enemies.",
  "draft.remove.aria": "Remove: {name}",
  "draft.remove": "Remove",
  "draft.slot": "Enemy {n}",
  "draft.ph": "Hero name",
  "draft.full": "All five enemies are set",
  "draft.type": "Start typing and pick a name from the list. Enter takes the first match.",
  "draft.empty": "Add at least one enemy hero.",
  "draft.taken": "All the heroes in your pool are already taken.",
  "draft.pick": "Who to pick",
  "draft.take": "Pick {name}",
  "draft.adv": "advantage against these enemies",
  "draft.advnote": "The number is how much more often than usual the hero beats each of these enemies, summed up. It comes from your games and pro games; it is not a win chance.",
  "draft.picks": "Your heroes against this draft",
  "draft.group.aria": "Hero to inspect",
  "draft.picknote": "Click a hero to see their matchups and build below.",
  "draft.vs": "{name} against each enemy",
  "draft.th.me": "Your games",
  "draft.th.pro": "Pros",
  "draft.th.total": "Total",
  "draft.danger": "dangerous",
  "draft.wg": "Your games and pro games: wins / games.",
  "draft.build": "What to build",
  "draft.core": "Core",
  "draft.how": "How to play",
  "draft.notips": "No tips for this combination.",
  "draft.more": "wins and games for each matchup, yours and pros', and how reliable the estimates are",
  "trust.pro": "pros only",
  "trust.pro.t": "You have no games against these heroes: the estimate comes from pro games only.",
  "trust.few": "few of your games",
  "trust.few.t": "Your games against these heroes: {n}. The estimate mostly comes from pro games.",
  "trust.own": "your games: {n}",
  "trust.own.t": "The estimate comes from your games and pro games.",
  "why.evasion": "evasion",
  "why.invis": "invisibility",
  "why.control": "lots of control",
  "why.heal": "healing",
  "why.phys": "physical damage",
  "why.lock": "single-target control",
  "imp.title": "Match import",
  "imp.updated": "Page data from {d}.",
  "imp.lastpre": "The latest match started ",
  "imp.check": "Checking the import status…",
  "imp.sync": "Update matches",
  "imp.reload": "Reload the page",
  "imp.started": "Collection started, refresh the page in a minute.",
  "imp.often": "You can update at most once a minute.",
  "imp.fail": "Couldn't start the collection ({s}).",
  "imp.offline": "No connection to the server.",
  "imp.unknown": "The import status is unknown.",
  "imp.queued": "Collecting matches from OpenDota.",
  "imp.followup": "Waiting for a fresh match or its replay from OpenDota.",
  "imp.first": "The first import isn't finished yet.",
  "imp.empty": "OpenDota hasn't returned any matches yet.",
  "imp.done": "The last import is finished.",
  "imp.err.source": "The OpenDota data source isn't responding right now.",
  "imp.err.failed": "Couldn't collect the matches.",
  "imp.err.budget": "Today's update limit is used up — we'll update tomorrow.",
  "imp.err.retry": " We'll retry on our own.",
  "acct.title": "Account",
  "acct.login.pre": "To open your account, ",
  "acct.login": "sign in with Steam",
  "acct.static": "The account page exists only on the DotaImprove server.",
  "acct.foreign": "This is someone else's page. ",
  "acct.mine": "Go to your account",
  "acct.profile": "Profile",
  "acct.player": "Player",
  "acct.nomedal": "Medal unknown",
  "acct.steam": "Steam profile",
  "acct.app": "Windows app",
  "acct.dl": "Download the installer",
  "acct.linkcode": "Link by code",
  "acct.appnote": "Run the installer, link Steam and press “Set up Dota”. Then restart the game.",
  "acct.devices": "Linked devices",
  "acct.nodev": "No devices.",
  "acct.unlink": "Unlink",
  "acct.unlinkfail": "Couldn't unlink the device.",
  "acct.linked": "linked {d}",
  "acct.keytitle": "Analysis key",
  "acct.logout": "Sign out",
  "acct.logoutfail": "Couldn't sign out, please try again.",
  "acct.account": "Account",
  "vis.title": "Who can see my profile",
  "pool.title": "My heroes",
  "data.title": "My data",
  "vis.public": "Everyone",
  "vis.link": "Anyone with the link",
  "vis.private": "Only me",
  "vis.public.hint": "Anyone can open the page with your matches.",
  "vis.link.hint": "You and the people you give the link to can see the page.",
  "vis.private.hint": "Only you and your app can see the page.",
  "vis.share": "Link: ",
  "vis.fail": "Couldn't save, please try again.",
  "pool.manual": "Your own list: ",
  "pool.auto": "Picked automatically — up to 5 heroes you played most in the last 60 days: ",
  "pool.empty": "will appear after your matches are imported.",
  "pool.edit": "Choose my own",
  "pool.reset": "Back to automatic",
  "pool.saved": "Saved. Goals for the new heroes will appear after the next import.",
  "pool.fail": "Couldn't save the hero list.",
  "pool.nocat": "The hero list is unavailable right now, try again later.",
  "pool.max": "You can choose at most {n} heroes.",
  "pool.save": "Save",
  "data.export": "Download my data",
  "data.queued": "Preparing the archive. Refresh the page in a minute — the link will appear here.",
  "data.often": "You can request the archive at most three times an hour.",
  "data.fail": "Couldn't request the archive.",
  "data.zip": "Archive ready — download (until {date})",
  "data.wait": "Preparing the archive…",
  "data.wait2": "Preparing a new archive…",
  "del.button": "Delete account",
  "del.yes": "Yes, delete",
  "del.no": "Cancel",
  "del.done": "Your account and all data will be erased on {date}. Changed your mind? Just sign in with Steam before then.",
  "del.login": "Sign in and cancel",
  "del.fail": "Couldn't delete the account, please try again.",
  "del.ask": "Delete your account? Matches, goals, reviews and app links will be erased in 7 days. You'll be signed out on all devices right away.",
  "data.hint": "An archive of everything the service stores about you: matches, goals, reviews, votes. The link works for a day.",
  "del.undo": "Cancel deletion",
  "del.undone": "Deletion cancelled.",
  "del.fail2": "Couldn't cancel the deletion.",
  "ab.exp": "Experiment {id}: two variants of a game review, both built with your key in the browser.",
  "ab.prompt": "Prompt: {v}",
  "ab.model": "Model: {v}",
  "ab.login": "Sign in with Steam to vote and see the score",
  "ab.fa": "variant A",
  "ab.fb": "variant B",
  "ab.mine": "Your votes",
  "ab.all": "All players",
  "ab.minemat": "Your votes by match",
  "ab.novotes": "You haven't voted yet. Open a game with warnings, press “Analyze” and pick the better variant.",
  "ab.th.match": "Match",
  "ab.th.vote": "Vote",
  "ab.title": "A/B experiment of reviews",
  "ab.old": "old votes not tied to a pair: {n}",
  "ab.nodata": "No experiment data yet: reviews haven't been published.",
  "ab.nopairs": "No comparable published pairs yet.",
  "ab.avg": "average score",
  "ab.withreview": "matches with a review",
  "ab.abst": "abstained",
  "ab.votes": "votes",
  "ab.parsed": "parsed replays",
  "ab.unparsed": "matches without a full replay parse",
  "ab.header": "Experiment {id} · {rv} · {group} · “Equal” votes: {n}",
  "ab.matches": "Matches",
  "ab.nomatches": "No reviewed matches yet.",
  "ab.error": "error",
  "ab.abstshort": "abst.",
  "nav.player": "Player",
  "nav.home": "Overview",
  "nav.sections": "Sections",
  "nav.detail": "Details",
  "nav.menu": "Menu",
  "nav.detail.on": "Everything is shown now. Click to keep only the summary and the goal.",
  "nav.detail.off": "Only the summary and the goal are shown. Click to show numbers and charts.",
  "nav.login": "Sign in with Steam",
  "dev.bar": "Test login without Steam — local check, not the real site",
  "nav.account": "Account",
  "lang.label": "Language",
  "page.fail": "Couldn't build the page: {e}. Refresh the page.",
  "title.hero": "hero",
  "title.matches": "matches",
  "title.match": "match",
  "title.draft": "draft",
  "title.ab": "A/B",
  "title.account": "account",
  "title.home": "overview",
  "foot.updated": "Updated {d}",
  "foot.source": "Source: OpenDota",
  "foot.dev": "For developers",
  "foot.bench": "; pro benchmarks: {s}",
  "foot.rules": "Rules version: {v}",
  "init.fail.pre": "Couldn't load the match stats. Check your connection and ",
  "init.fail.link": "refresh the page",
  "terms.title": "Terms of use",
  "privacy.title": "Privacy",
  "legal.version": "Version {v}",
  "legal.nav": "Documents",
  "terms.what.h": "What this is",
  "terms.what.p1": "DotaImprove is a free open-source project: the site reviews your Dota 2 matches and gives you one goal for the next game, and the Windows client shows hints in an overlay on top of the game. The code is open and can be read on GitHub.",
  "terms.what.p2": "The service is made by one person, Alex (Lesha), the author of the project. There is no company or legal entity behind it.",
  "terms.beta.h": "Beta",
  "terms.beta.p1": "This is a beta: seats are given out by invitation, everything is free and comes with no guarantees. The service may change, break or go down for a while, and a match review may be inaccurate.",
  "terms.beta.p2": "The hints are advice, not a promise that your rating will grow. The decisions in the game are yours.",
  "terms.rules.h": "How to use it",
  "terms.rules.p1": "Use the service for yourself and in good faith: don't attack the server, don't scrape other people's data in bulk and don't get around the limits. You can delete your account at any time in your account page.",
  "terms.rules.p2": "The client injects nothing into the game: it uses the official Dota 2 data (Game State Integration) and draws its own window on top of the game.",
  "terms.valve.h": "Valve and OpenDota",
  "terms.valve.p1": "We are not affiliated with Valve or endorsed by it. Dota 2 is a trademark of Valve Corporation.",
  "terms.valve.p2": "Match data comes from OpenDota. It is the data the game makes public when “Expose Public Match Data” is turned on in Dota 2.",
  "terms.liability.h": "No warranty",
  "terms.liability.p1": "The service is provided “as is”. The author is not responsible for downtime, lost data, your rating or decisions made on the hints, as far as the law allows.",
  "terms.change.h": "Changes",
  "terms.change.p1": "If the terms change, the version changes and the site will ask you to accept them again. The current version is {v}.",
  "terms.contact.h": "Contact",
  "terms.contact.p1": "Questions, complaints and requests to delete data go to the issues of the project's GitHub repository.",
  "legal.issues": "Open an issue",
  "privacy.collect.h": "What we keep",
  "privacy.collect.p1": "Your Steam account: SteamID, name and avatar from your public profile. Sign-in goes through Steam; your Steam password never reaches us.",
  "privacy.collect.p2": "Your public match data from OpenDota and what we compute from it: reviews, goals, charts.",
  "privacy.collect.p3": "Your settings: language, profile visibility, heroes and builds, linked client devices (name, version and when the device was last online).",
  "privacy.collect.p4": "Events on your account: which days and which sections of the site you visit, which client version you run and when it was last online, whether the client has received game data, which matches were played with the overlay, which goals were shown to you and which were met, error codes. We need them to help players and improve the service. Only the administrator, the author of the project, can see them. If your browser has “Do Not Track” on, the site doesn't send events about sections and goals. In the client you can turn off sending events about game data, overlay matches, errors and updates; then the server doesn't learn the new client version either. When the client was last online is always recorded: it asks the server for your heroes and goals.",
  "privacy.collect.p5": "Administrator's notes: if we have talked, the administrator may write a short note and set a status (“new”, “in touch”, “tester”). You can see the notes too: they are part of your data export.",
  "privacy.guests.h": "Site visitors",
  "privacy.guests.p1": "While you are signed out, no cookies are set to count visits. A visitor gets functional cookies only after switching the language (the chosen language), opening an invite link (the invite code, for 7 days) or starting the Steam sign-in (for 10 minutes). Visits are counted without tying them to a person: your address and browser are turned into a one-day key that can't tell who you are and is erased after 48 hours. Only overall numbers per day remain: how many visits, which sections and which site people came from. The address and browser themselves are not stored. If “Do Not Track” or Global Privacy Control is on, we don't count you at all.",
  "privacy.never.h": "What we never collect",
  "privacy.never.p1": "IP addresses: they are used only on the fly, for a short request counter so the server isn't overloaded and for the visitor's one-day key, which is erased after 48 hours. We also never collect hardware details, the list of your programs, screenshots, chat and what you type.",
  "privacy.never.p2": "There are no ads, no third-party analytics and no selling of data. Cookies are functional only: sign-in, the chosen language (for visitors only if they switched the language themselves) and the invite code (for visitors who opened an invite link, for 7 days). No cookies are used to count visits.",
  "privacy.keep.h": "Storage and deletion",
  "privacy.keep.p1": "Your data is kept while you have an account. In your account page, in the “Your data” block, you can export everything about you as an archive, including events and the administrator's notes, or delete the account: all of it is erased for good after 7 days, and until then you can undo the deletion.",
  "privacy.keep.p2": "Account events are kept for 90 days; after that only overall totals remain, not tied to a person. A visitor's one-day key lives for 48 hours.",
  "privacy.public.h": "Who can see your profile",
  "privacy.public.p1": "By default the page with your matches and reviews is private: only you and your app can see it. In your account page you can open it to people with the link or to everyone.",
  "privacy.third.h": "Who else sees data",
  "privacy.third.p1": "OpenDota is the source of match data and Steam provides sign-in and your profile. Your browser loads hero and item icons from Valve's servers, so they see your device's address, as on any site with pictures.",
  "consent.title": "Before you start",
  "consent.lead": "DotaImprove is a free beta of an open-source project. The short version:",
  "consent.b1": "We read your public match data from OpenDota and review it to suggest one goal for your next game.",
  "consent.b2": "We don't collect screenshots, chat, keystrokes or hardware details, and we don't store IP addresses. There are no ads or third-party analytics.",
  "consent.b3": "The page with your matches is private by default; you can open it to people with the link or to everyone in your account page.",
  "consent.b4": "You can export and delete your data; it is erased for good 7 days after deletion.",
  "consent.b5": "Beta, no guarantees. We are not affiliated with Valve; Dota 2 is a trademark of Valve.",
  "consent.read": "Full texts: ",
  "consent.accept": "I accept",
  "consent.decline": "Sign out",
  "consent.fail": "Couldn't save your consent. Please try again.",
  "consent.fine": "By pressing “I accept” you agree to the terms and the privacy policy, version {v}.",
  "waitlist.title": "Invitation-only beta",
  "waitlist.queue": "You're in the queue: No. {n}.",
  "waitlist.nonum": "You're on the waiting list.",
  "waitlist.text": "Beta seats are given out gradually so there is enough data and speed for everyone. A seat comes with an invitation link: open it while signed in to this account.",
  "waitlist.next": "Once the seat is yours, the site starts collecting your matches by itself, and the review and goal appear here. You don't need to do anything else.",
  "waitlist.client": "You can install the client now: draft and in-game tips work without a seat, and match reviews start once you get one.",
  "waitlist.recheck": "Check again",
  "waitlist.same": "No change yet.",
  "waitlist.fail": "Couldn't check. Please try later.",
  "join.title": "You're invited to the DotaImprove beta",
  "join.text": "Sign in with Steam and your beta seat is held. We only see your public profile data; we never get your Steam password.",
  "join.login": "Sign in with Steam",
  "join.already": "You're already signed in as {name}.",
  "join.open": "Open DotaImprove",
  "start.guest": "Sign in with Steam to continue.",
  "start.login": "Sign in with Steam",
  "finding.title": "Looking for your matches",
  "finding.text": "We're fetching your matches from OpenDota. It usually takes up to a minute; the page will update by itself.",
  "finding.first": "The first collection hasn't started yet.",
  "finding.start": "Collect matches",
  "finding.error": "Couldn't get your matches",
  "finding.retry": "Try again",
  "finding.unknown": "Couldn't get the import status. Check again in a minute.",
  "finding.auto": "The page will update by itself when the matches arrive. You can close it and come back later.",
  "finding.slow": "Collection is taking longer than usual. The page no longer checks by itself: press “Check now” or come back later.",
  "finding.check": "Check now",
  "finding.same": "No change yet.",
  "finding.acct": "Account: profile visibility, my data, sign out",
  "prep.h": "Before your first game",
  "prep.s1": "Turn on Expose Public Match Data in Dota 2",
  "prep.s1.where": "Settings (gear) → Social → Options → tick “Expose Public Match Data”. Without it OpenDota can't see your matches.",
  "prep.s2": "Run Dota in borderless window mode.",
  "prep.s2.where": "Settings → Video → display mode “Borderless Window”. In fullscreen the client's hints aren't visible over the game.",
  "prep.flag": "Add the launch option",
  "prep.flag.where": "Steam → Library → Dota 2 → Properties → Launch options. The client checks for it but can't add it itself.",
  "acct.tomatches": "Back to the match search",
  "om.title": "Turn on “Expose Public Match Data”",
  "om.lead": "OpenDota can't see your matches: they are hidden in Dota 2. One checkbox fixes that:",
  "om.step1": "Start Dota 2 and click the gear icon (settings).",
  "om.step2": "Open the Social tab on the left.",
  "om.step3": "In the Options block, tick “Expose Public Match Data”.",
  "om.step4": "Play one match: games played while the setting was off may not be picked up. Then press “Check again”.",
  "om.note": "This is a setting of the game itself, not of Steam: your Steam profile can be public while matches are still hidden. If you can't find it, the label may differ in your client version.",
  "om.check": "Check again",
  "om.queued": "We asked OpenDota for your matches; it usually takes up to a minute.",
  "om.still": "No matches yet. If the setting is already on, play a match and check again.",
  "om.often": "You can check at most once a minute.",
  "om.fail": "Couldn't start the check ({s}).",
  "start.panel": "Getting started",
  "start.left": "Steps left: {n} of 4.",
  "start.s1": "Sign in with Steam",
  "start.s2": "Install the client and link it",
  "start.s3": "Set up Dota",
  "start.s4": "Play a match and open the review",
  "start.done": "done",
  "start.todo": "not done",
  "start.now": "Next",
  "start.s2.text": "Download the installer, run it and link the client to your account.",
  "start.s2.link": "Link by code",
  "gate.client.h": "The in-game coaching client",
  "start.smart": "Your browser and Windows may warn about the installer because it has no digital signature. In the browser, confirm that you want to keep the file. Windows then shows one of two windows: in the blue “Windows protected your PC”, click “More info” → “Run anyway”; in the “Security Warning”, click “Run”. The installer's code is open on GitHub.",
  "start.s3.text": "This is done in Steam and Dota, no client needed:",
  "start.s3.text2": "Then press “Set up Dota” in the client and restart the game. The tick appears when the client receives the first game data.",
  "start.s4.text": "Play a normal match. A few minutes after it ends, the review and the goal for your next game appear here.",
  "start.s4.link": "Open matches",
  "build.mine": "Your build: {item}",
  "build.src.manual": "chosen by you",
  "build.src.auto": "from your recent games: {n} of 20",
  "build.src.default": "default variant: not enough of your own games yet",
  "build.nocat": "Pros have few games with this build, so goals follow your own past games.",
  "build.change": "Change build",
  "build.save": "Save build",
  "build.cancel": "Cancel",
  "build.label": "Build",
  "build.auto": "Auto: {item}",
  "build.auto0": "Auto (from your games)",
  "build.option": "{item} · {p} of pro games",
  "build.loading": "Looking for build variants…",
  "build.none": "There are no build variants for this hero yet.",
  "build.saved": "Build saved. Goals will be recalculated after the next import.",
  "build.fail": "Couldn't save the build.",
  "build.full": "Your list already has {n} heroes — remove one in your account to choose a build for this hero.",
  "patch.one": "Pro benchmarks: patch {p}",
  "patch.many": "Pro benchmarks: patches {p}",
  "pool.build": "Build",
  "title.terms": "terms",
  "title.privacy": "privacy",
  "title.start": "start",
  "title.join": "invitation",
};
/* i18n:en:end */
const t = (key, params) => {
  const s = (LANG === "en" ? EN[key] : RU[key]) ?? RU[key] ?? key;
  return typeof s === "string" ? s.replace(/\{(\w+)\}/g, (_, name) => params?.[name] ?? "") : key;
};
// Числительное: у русского три формы (1 / 2–4 / 5+), у английского две (1 / остальное).
const tn = (key, n, params) => {
  const forms = (LANG === "en" ? EN[key] : RU[key]) ?? RU[key];
  if (!Array.isArray(forms)) return key;
  const index = { one: 0, few: 1, many: 2, other: forms.length - 1 }[intl("plural", "", () => new Intl.PluralRules(LANG)).select(n)];
  return forms[Math.min(index, forms.length - 1)].replace(/\{(\w+)\}/g, (_, name) => (name === "n" ? n : params?.[name] ?? ""));
};
function pickLang() {
  if (LANGS.includes(S.me?.lang)) return S.me.lang;
  const saved = lsGet(LANG_KEY);
  if (LANGS.includes(saved)) return saved;
  const nav = typeof navigator === "undefined" ? "" : String(navigator.language || "");
  return !nav || CIS_LANGS.includes(nav.slice(0, 2).toLowerCase()) ? "ru" : "en";
}
function useLang(lang) {
  LANG = lang;
  if (document.documentElement) document.documentElement.lang = lang;
  devBar();
}
// Полоса «тестовый вход»: сервер запущен с DT_DEV_LOGIN (только локально) и говорит об этом в /api/me
function devBar() {
  const bar = document.getElementById("dev-bar");
  if (!bar) return;
  bar.hidden = !S.dev;
  bar.textContent = S.dev ? t("dev.bar") : "";
}

/* ---------- утилиты ---------- */
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
function add(parent, ...kids) {
  for (const k of kids) if (k != null && k !== false) parent.append(k);
  return parent;
}
function fmt(n, d) {
  if (!Number.isFinite(n)) return "—";
  if (d == null) d = Number.isInteger(n) ? 0 : 1;
  const text = n.toFixed(d);
  return LANG === "ru" ? text.replace(".", ",") : text;
}
const outcomeText = (win) => t(win == null ? "outcome.unknown" : win ? "outcome.win" : "outcome.loss");
const pct = (w, g, d = 0) => (g ? fmt((w / g) * 100, d) + (LANG === "ru" ? " %" : "%") : "—");
const dur = (s) => s == null ? "—" : Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
const LOCALE = { ru: "ru-RU", en: "en-GB" };
const dateOptions = (long) => {
  const time = { hour: "2-digit", minute: "2-digit" };
  if (LANG === "ru") return long ? { day: "2-digit", month: "2-digit", year: "numeric", ...time } : { day: "2-digit", month: "2-digit", ...time };
  return long ? { day: "numeric", month: "short", year: "numeric", ...time } : { day: "numeric", month: "short", ...time };
};
// Форматтеры Intl дорогие в создании (ICU: ~130 мкс на вызов против ~2 мкс на готовом): на странице героя дат 340, на списке
// матчей 200. Кэш по языку и виду формата; язык меняется без перезагрузки, поэтому он в ключе.
const intlCache = new Map();
const intl = (kind, key, make) => {
  const id = kind + ":" + LANG + ":" + key;
  let f = intlCache.get(id);
  if (!f) intlCache.set(id, f = make());
  return f;
};
// Как toLocaleString, дата вне диапазона даёт «Invalid Date», а не исключение (format бросает RangeError).
const dateText = (f, ts) => { const d = new Date(ts * 1000); return Number.isNaN(d.getTime()) ? "Invalid Date" : f.format(d); };
const dt = (ts, long) => ts == null ? "—" : dateText(intl("date", long ? "long" : "short",
  () => new Intl.DateTimeFormat(LOCALE[LANG], dateOptions(long))), ts);
const dshort = (ts) => dateText(intl("date", "day", () => new Intl.DateTimeFormat(LOCALE[LANG],
  LANG === "ru" ? { day: "2-digit", month: "2-digit" } : { day: "numeric", month: "short" })), ts);
function link(href, text, cls, ext) {
  const a = h("a", cls, text);
  a.href = href;
  if (ext) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
  return a;
}
function img(kind, key, cls) {
  const rec = S.c[kind][key];
  const i = h("img", cls);
  i.alt = rec ? rec[0] : String(key);
  i.title = i.alt;
  i.loading = "lazy";
  i.decoding = "async";
  i.addEventListener("error", () => {
    const p = h("span", (cls || "") + " noimg", i.alt.slice(0, 2));
    p.title = i.alt;
    i.replaceWith(p);
  });
  if (typeof rec?.[1] === "string" && rec[1].startsWith("/apps/")) i.src = CDN + rec[1];
  else i.hidden = true;
  return i;
}
const heroName = (id) => (S.c.heroes[id] ? S.c.heroes[id][0] : t("hero.fallback", { id }));
const itemName = (k) => (S.c.items[k] ? S.c.items[k][0] : k);
function heroCell(id) {
  const s = h("span", "cell");
  add(s, img("heroes", id, "himg"), h("span", null, heroName(id)));
  return s;
}
const gtext = (g, field) => (LANG === "en" && g[field + "_en"]) || g[field];  // тексты целей: по-английски, если сервер их дал
const ftext = (f) => (LANG === "en" && f.text_en) || f.text;                  // и текст флага
// целое число с разрядами по-местному: «16 648» / «16,648»
const gfmt = (x) => intl("num", "int", () => new Intl.NumberFormat(LOCALE[LANG], { maximumFractionDigits: 0 })).format(x);
const fact = (v, label) => add(h("div"), h("b", "num", v), h("span", null, label));
// Золото за матч: от убийств героев и от фарма (крипы + лес), в GPM; только у разобранных реплеев.
function goldFact(m) {
  const g = m.gsrc;
  if (!g || !m.dur) return null;
  const min = m.dur / 60;
  return fact(`${Math.round(g.kill / min)} / ${Math.round(g.farm / min)}`, t("fact.gold"));
}
// Иконка предмета; если подпись — не его имя, имя видно по наведению, фокусу и касанию (data-name в style.css).
function iconFig(key, label, focusable = true) {
  const f = h("figure");
  const name = itemName(key), icon = img("items", key, "iimg");
  add(f, icon);
  if (!S.c.items[key] && label !== key) f.append(h("span", null, key));
  if (label != null) f.append(h("span", null, label));
  if (label !== name && S.c.items[key]) {
    icon.title = "";
    f.setAttribute("data-name", name);
    if (focusable) f.setAttribute("tabindex", "0");
    // у края экрана подсказка прижимается к иконке, а не выезжает за край
    const edge = () => {
      const box = f.getBoundingClientRect?.(), width = document.documentElement?.clientWidth;
      if (!box || !width) return;
      const half = (name.length * 7 + 18) / 2, mid = (box.left + box.right) / 2;
      f.classList.toggle("tip-start", mid - half < 12);
      f.classList.toggle("tip-end", mid + half > width - 12);
    };
    f.addEventListener("mouseenter", edge);
    f.addEventListener("focus", edge);
  }
  return f;
}
async function getJson(path, optional) {
  const r = await fetch("data/" + path, { cache: "no-cache" });
  if (!r.ok) {
    if (optional) return null;
    throw new Error(path + ": " + r.status);
  }
  return r.json();
}
const record = (value) => value && typeof value === "object" && !Array.isArray(value);
const poolOrder = (pool, order) => [...new Set([...(order || LEGACY_HERO_ORDER), ...Object.keys(pool)])]
  .filter((id) => Object.hasOwn(pool, id));
const trackedHeroes = () => poolOrder(S.p.heroes, S.c.hero_order);
const draftPool = () => poolOrder(S.draft.core || {}, S.draft.hero_order || S.c.hero_order);
// Позиция 1–5: 1 керри, 2 мид, 3 сложная линия, 4 частичная поддержка, 5 полная поддержка (design/roles-contract.md).
const validPos = (p) => Number.isInteger(p) && p >= 1 && p <= 5 ? p : null;
const supportPos = (p) => p === 4 || p === 5;
// Позиция героя у игрока: снимок игрока (heroes[h].pos), иначе конфиг героя (const.json cfg_heroes[h].pos).
function heroPos(id) {
  const d = S.p.heroes?.[id], cfg = S.c.cfg_heroes?.[id];
  if (validPos(d?.pos)) return { pos: d.pos, source: d.pos_source };
  if (validPos(cfg?.pos)) return { pos: cfg.pos, source: cfg.pos_source };
  return { pos: null, source: null };
}
const heroSupport = (id) => S.p.heroes?.[id]?.support === true || supportPos(heroPos(id).pos);
// Матч на поддержке: позиция матча, а без неё — позиция героя (так же решают правила тренера, rules.py).
const matchSupport = (m) => validPos(m.pos) ? supportPos(m.pos) : heroSupport(m.hero);
const CORE_GOALS = ["lh10", "lh20", "lh30", "core", "boots"];
const state = (text, err) => h("div", "state" + (err ? " err" : ""), text);

/* ---------- просто или подробно ---------- */
// По умолчанию страницы короткие: итог и цель. «Подробно» добавляет числа, графики, таблицы и разбор ИИ.
let detailChoice = null;  // выбор в этой вкладке; между посещениями хранится в localStorage
const detailed = () => detailChoice ?? lsGet(LKEY.detail) === "1";
function detailButton(text, cls) {
  const on = detailed();
  const b = h("button", cls, text);
  b.type = "button";
  b.setAttribute("aria-pressed", String(on));
  b.addEventListener("click", () => {
    detailChoice = !on;
    lsSet(LKEY.detail, on ? null : "1");
    footer();
    render(false, true);
  });
  return b;
}
const detailInvite = (what) => add(h("p", "more"), detailButton(t("detail.show"), "more-btn"), h("span", "muted", what));
// Доля пути до цели для полоски: 100 — цель достигнута, в какую бы сторону она ни была.
// Сколько пройдено до цели, 0–100. more: цель «не меньше» (крипы), иначе «не больше» (смерти); без more —
// по тому, куда двигаться от now. Достигнутая цель — полная полоска (57 из 50 — это 100%, а не 88%).
function closeness(now, target, more) {
  if (!Number.isFinite(now) || !Number.isFinite(target)) return 0;
  if (more == null) more = target >= now;
  if (more ? now >= target : now <= target) return 100;
  return Math.round(more ? Math.max(0, now) / target * 100 : Math.max(0, target) / now * 100);
}
function track(now, target, cls, more) {
  const pct = closeness(now, target, more), bar = h("div", "bar " + cls + (pct >= 100 ? " done" : "")), fill = h("i");
  fill.style.width = pct + "%";
  bar.append(fill);
  bar.setAttribute("aria-hidden", "true");
  return bar;
}

/* ---------- режим сервера: вход, аккаунт, голоса ---------- */
const AVATAR = "https://avatars.steamstatic.com/";
const DL = "https://github.com/" + REPO + "/releases/download/stable/";
const own = () => !!S.me && !!S.player && S.me.account_id === S.player.account_id;
const post = (path, body, method = "POST") => fetch(path, { method, headers: { "Content-Type": "application/json" },
  body: body == null ? undefined : JSON.stringify(body) });
const put = (path, body) => post(path, body, "PUT");
function avatar(url, size) {
  if (typeof url !== "string" || !url.startsWith(AVATAR)) return null;
  const i = h("img", "avatar");
  i.src = url; i.alt = ""; i.width = i.height = size;
  return i;
}
// Под сервером /api/me отвечает JSON с ключом user; любой другой исход — статический сайт без новых элементов.
async function loadMe() {
  try {
    const r = await fetch("/api/me");
    const j = r.ok ? await r.json() : null;
    if (!record(j) || !("user" in j)) return;
    S.server = true;
    S.dev = j.dev_login === true;
    devBar();
    S.me = j.user || null;
    // согласие и место беты сервер может положить рядом с user — берём и оттуда
    if (S.me) for (const k of ["consent", "beta"]) if (!(k in S.me) && k in j) S.me[k] = j[k];
  } catch { return; }
  if (!S.me) return;
  try {
    const r = await fetch("/api/votes");
    S.sv = r.ok ? await r.json() : null;
  } catch { S.sv = null; }
  if (!record(S.sv?.votes)) S.sv = { votes: {}, totals: {} };
  if (!record(S.sv.totals)) S.sv.totals = {};
}
const voteText = (v) => v === "=" ? t("vote.equal") : t("vote.variant", { v });
// Голосование за свои два разбора: после успеха выбор выделен и его можно поменять.
function voteBlock(id, mine) {
  const box = h("div", "votes");
  box.style.marginTop = "12px";
  if (!own()) return add(box, link("/auth/steam", t("vote.login")));
  const label = h("span", "muted"), msg = h("span", "muted"), btns = [];
  const paint = () => {
    const v = S.sv.votes[id]?.value;
    label.textContent = v ? t("vote.yours", { v: voteText(v) }) : t("vote.which");
    btns.forEach(([k, b]) => b.setAttribute("aria-pressed", String(k === v)));
  };
  add(box, label);
  [["A", "vote.A"], ["B", "vote.B"], ["=", "vote.eq"]].forEach(([k, name]) => {
    const b = h("button", "vote", t(name));
    b.addEventListener("click", async () => {
      msg.textContent = "";
      const exp = S.aiIn?.exp;
      try {
        const r = await post("/api/vote", { match_id: Number(id), value: k, exp,
          models: [mine.A.model, mine.B.model].join(", ").slice(0, 120) });
        if (!r.ok) throw new Error(r.status);
        const old = S.sv.votes[id], tot = (S.sv.totals[exp] ??= { A: 0, B: 0, "=": 0 });
        if (old?.exp === exp && tot[old.value]) tot[old.value]--;
        tot[k] = (tot[k] || 0) + 1;
        S.sv.votes[id] = { value: k, exp };
        paint();
      } catch { msg.textContent = t("vote.fail"); }
    });
    btns.push([k, b]);
    box.append(b);
  });
  box.append(msg);
  paint();
  return box;
}

/* ---------- обезличенная статистика ---------- */
// Только вид события и поля из белого списка сервера; браузер с «Не отслеживать» ничего не шлёт.
const VISIT_EVERY = 30 * 60 * 1000;
const VISIT_SECTIONS = ["home", "match", "hero", "draft", "account"];
const goalsSent = new Set();
const visitsSent = new Map();  // раздел -> время: если localStorage недоступен, помним хотя бы на время страницы
const noTrack = () => globalThis.navigator?.doNotTrack === "1";
function usage(kind, props) {
  if (!S.server || noTrack()) return;
  post("/api/usage", { kind, ...props }).catch(() => {});
}
function visit(route) {
  if (!VISIT_SECTIONS.includes(route)) return;
  const key = "dt_visit:" + route, now = Date.now();
  const last = Math.max(Number(lsGet(key)) || 0, visitsSent.get(route) || 0);
  if (!S.server || noTrack() || (now - last < VISIT_EVERY && now >= last)) return;
  lsSet(key, String(now));
  visitsSent.set(route, now);
  usage("visit", { section: route, mode: detailed() ? "detailed" : "simple" });
}
function goalShown(matchId, rule) {
  const key = matchId + ":" + rule;
  if (goalsSent.has(key) || !Number.isSafeInteger(Number(matchId))) return;
  goalsSent.add(key);
  usage("goal_shown", { match_id: Number(matchId), rule_id: rule });
}

/* ---------- линейный график (SVG) ---------- */
const NS = "http://www.w3.org/2000/svg";
function sv(tag, attrs, text) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text != null) e.textContent = text;
  return e;
}
function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}
/* Один график — одна мысль: линия игрока с лёгкой заливкой и один ориентир.
   points:[{x,y,title}] (y=null пропускается); ma — линия идёт по среднему из 5 игр, отдельная игра видна при наведении;
   series:{name, points:[{x,y}]} — вторая линия на тех же осях; lines:[{y}] — горизонтальный ориентир (подпись — в ключах);
   labels:[x] — у каких точек подписать значение (последняя подписана всегда); xTicks:[{x,label}]. */
function lineChart(o) {
  const W = 560, H = 230, L = 40, R = 46, T = 22, B = 28;
  const pts = (o.points || []).filter((p) => p.y != null).sort((a, b) => a.x - b.x);
  const lines = o.lines || [], ticks = o.xTicks || [], second = o.series?.points || [];
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": o.label || t("chart.default") });
  const wrap = add(h("div", "chart-wrap"), svg);
  if (!pts.length) {
    svg.append(sv("text", { x: W / 2, y: H / 2, class: "empty" }, t("chart.empty")));
    return wrap;
  }
  const avg = o.ma !== false && pts.length > 2;
  const ys = [...pts.map((p) => p.y), ...lines.map((l) => l.y), ...second.map((p) => p.y)];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (o.yMin != null) lo = Math.min(lo, o.yMin);
  if (hi === lo) { hi += 1; lo -= 1; }
  const step = niceStep((hi - lo) / 3);
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil((hi + (hi - lo) * 0.04) / step) * step;
  const xv = [...pts.map((p) => p.x), ...second.map((p) => p.x), ...ticks.map((tick) => tick.x)];
  let x0 = Math.min(...xv), x1 = Math.max(...xv);
  if (x0 === x1) { x0 -= 1; x1 += 1; }
  const sx = (x) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (y) => T + (1 - (y - lo) / (hi - lo)) * (H - T - B);
  const shown = pts.map((p, i) => {
    const w = pts.slice(Math.max(0, i - 4), i + 1);
    const v = avg ? w.reduce((sum, q) => sum + q.y, 0) / w.length : p.y;
    return { ...p, v, px: sx(p.x), py: sy(v) };
  });
  for (let v = lo; v <= hi + 1e-9; v += step) {
    svg.append(sv("line", { x1: L, x2: W - R, y1: sy(v), y2: sy(v), class: "grid-l" }));
    svg.append(sv("text", { x: L - 8, y: sy(v) + 4, "text-anchor": "end" }, fmt(v, step < 1 ? 1 : 0)));
  }
  ticks.forEach((tick, i) => svg.append(sv("text", {
    x: sx(tick.x), y: H - 8, "text-anchor": i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle",
  }, tick.label)));
  if (shown.length > 1) {
    const path = shown.map((p) => p.px + "," + p.py).join(" ");
    svg.append(sv("polygon", { class: "area", points: `${shown[0].px},${sy(lo)} ${path} ${shown.at(-1).px},${sy(lo)}` }));
  }
  // ориентир — тонкая линия; что это и сколько, написано в ключах над графиком
  const texts = [];
  lines.forEach((l) => svg.append(sv("line", { x1: L, x2: W - R, y1: sy(l.y), y2: sy(l.y), class: "ref" })));
  if (second.length > 1) svg.append(sv("polyline", { class: "series", points: second.map((p) => sx(p.x) + "," + sy(p.y)).join(" ") }));
  second.forEach((p) => svg.append(sv("circle", { cx: sx(p.x), cy: sy(p.y), r: 4, class: "series-dot" })));
  if (shown.length > 1) svg.append(sv("polyline", { class: "main", points: shown.map((p) => p.px + "," + p.py).join(" ") }));
  const last = shown.at(-1), round = (v) => fmt(v, Number.isInteger(v) || Math.abs(v) >= 100 ? 0 : 1);
  (o.labels || []).forEach((x) => {
    const p = shown.find((q) => q.x === x);
    if (p && p !== last) texts.push(sv("text", { x: p.px, y: p.py - 10, "text-anchor": "middle", class: "val" }, round(p.v)));
  });
  svg.append(sv("circle", { cx: last.px, cy: last.py, r: 4.5, class: "end" }));
  texts.push(sv("text", { x: last.px + 9, y: last.py + 4, class: "val" }, round(last.v)));
  texts.forEach((text) => svg.append(text));
  // наведение: ближайшая точка, вертикаль и подсказка с её значениями
  const cross = sv("line", { y1: T, y2: H - B, class: "cross", visibility: "hidden" });
  const hot = sv("circle", { r: 5, class: "hot", visibility: "hidden" });
  const tip = h("div", "chart-tip");
  tip.hidden = true;
  svg.append(cross, hot);
  wrap.append(tip);
  svg.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const x = (event.clientX - box.left) / box.width * W;
    const p = shown.reduce((best, q) => Math.abs(q.px - x) < Math.abs(best.px - x) ? q : best);
    const other = second.find((q) => q.x === p.x);
    for (const [k, v] of [["x1", p.px], ["x2", p.px], ["visibility", "visible"]]) cross.setAttribute(k, v);
    for (const [k, v] of [["cx", p.px], ["cy", sy(p.y)], ["visibility", "visible"]]) hot.setAttribute(k, v);
    tip.textContent = (p.title || fmt(p.y)) + (avg ? t("chart.avg", { v: round(p.v) }) : "")
      + (other ? ` · ${o.series.name}: ${fmt(other.y)}` : "");
    tip.className = "chart-tip" + (p.px < W * 0.3 ? " at-left" : p.px > W * 0.7 ? " at-right" : "");
    tip.style.left = p.px / W * 100 + "%";
    tip.style.top = sy(p.y) / H * 100 + "%";
    tip.hidden = false;
  });
  svg.addEventListener("pointerleave", () => {
    cross.setAttribute("visibility", "hidden");
    hot.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
  return wrap;
}
function chartBox(title, chart, keys) {
  const b = h("section", "panel chart-box");
  const hd = h("h3", null, title);
  if (keys) hd.append(keys);
  return add(b, hd, chart);
}
// Ключи серий: [класс значка, подпись]; строка без значка — пояснение.
function legend(keys) {
  const l = h("span", "legend");
  keys.forEach((k) => l.append(typeof k === "string" ? h("span", null, k) : add(h("span"), h("i", k[0]), k[1])));
  return l;
}

/* ---------- Обзор ---------- */
// Самые частые позиции игрока по overview.pos_counts ({"1": n, "5": m, "null": k}): до трёх, редкие (< 15 % игр)
// не в счёт; игры без позиции ("null") — в знаменателе, как у тренера.
function topPositions(counts) {
  if (!record(counts)) return [];
  const all = Object.entries(counts).filter(([, n]) => Number.isFinite(n) && n > 0);
  const total = all.reduce((sum, [, n]) => sum + n, 0);
  const list = all.map(([p, n]) => [validPos(Number(p)), n]).filter(([p]) => p);
  return list.filter(([, n]) => n >= total * 0.15).sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, 3).map(([p]) => p);
}
function viewHome() {
  const o = S.p.overview, m = o.mmr, root = h("div");
  const pr = S.p.profile;
  if (pr?.name) root.append(add(h("h1", "who-name"), avatar(pr.avatar, 32), h("span", null, pr.name)));
  else root.append(h("h1", null, t("home.title")));
  const posList = topPositions(o.pos_counts);
  if (posList.length) root.append(h("p", "muted home-pos num", t("home.pos", { list: posList.join(" · ") })));
  const latest = S.p.matches[0];
  const full = detailed();
  if (latest?.id != null) {
    const summary = add(h("div", "overview-latest-meta"), heroCell(latest.hero),
      h("span", latest.win == null ? "muted" : latest.win ? "win" : "loss", outcomeText(latest.win)),
      Number.isFinite(latest.t) ? h("span", "muted num", dt(latest.t, true)) : null);
    root.append(add(h("section", "panel overview-latest"),
      add(h("div", "overview-latest-head"), add(h("div"), h("h2", null, t("home.last")), summary),
        link("#/match/" + latest.id, t("home.open"), "btn")),
      specialMode(latest) ? h("p", "muted", t("mode.skip")) : goalCard(reviewOf(latest).goal, t("home.inthis"), latest.id)));
  }
  add(root, startPanel(false));  // «Начало» — под целью: золото на обзоре одно, у главной кнопки цели
  const card = h("section", "panel");
  const top = h("div", "mmr");
  const est = h("div");
  add(est, h("div", "muted", t("mmr.est")), h("div", "big num", fmt(m.est, 0)));
  add(top, est, add(h("div"), h("div", "muted", t("mmr.medal")), h("div", null, m.medal || "—"),
    m.medal_floor != null ? h("div", "muted num", m.medal_ceil != null
      ? t("mmr.range", { a: fmt(m.medal_floor, 0), b: fmt(m.medal_ceil, 0) }) : t("mmr.from", { a: fmt(m.medal_floor, 0) })) : null));
  if (full && m.lobby_mmr) add(top, add(h("div"), h("div", "muted", t("mmr.lobby")), h("div", "num", fmt(m.lobby_mmr, 0)),
    h("div", "muted num", m.lobby_n == null ? t("mmr.lobby.all") : t("mmr.lobby.n", { n: m.lobby_n }))));
  card.append(top);
  const bar = h("div", "bar");
  const fill = h("i");
  fill.style.width = Math.max(0, Math.min(100, ((m.est - m.anchor) / (m.target - m.anchor)) * 100)) + "%";
  bar.append(fill);
  bar.setAttribute("role", "img");
  bar.setAttribute("aria-label", t("mmr.progress", { a: m.anchor, b: m.target }));
  card.append(bar, add(h("div", "bar-labels num"), h("span", null, t("mmr.start", { a: fmt(m.anchor, 0) })), h("span", null, t("mmr.goal", { a: fmt(m.target, 0) }))));
  const f = h("div", "facts");
  if (full) add(f, fact(`${m.w} / ${m.l}`, t("fact.wl")),
    fact(m.wr30 == null ? "—" : fmt(m.wr30 * 100, 1) + (LANG === "ru" ? " %" : "%"), t("fact.wr30")),
    fact(m.per_game ? "±" + m.per_game : "—", t("fact.pergame")),
    fact([o.wins, o.decided ?? o.games].join(" / "), t("fact.decided")));
  if (full) card.append(f);
  if (full && m.note) card.append(h("p", "note", t("mmr.rawnote", { note: (LANG === "en" && m.note_en) || m.note, raw: fmt(m.est_raw, 0) })));
  if (full && m.unranked) card.append(h("p", "note", t("mmr.unranked", { n: m.unranked })));
  card.append(h("p", "note", m.games_needed === 0 ? t("mmr.reached")
    : m.games_needed != null ? t("mmr.games", { n: fmt(m.games_needed, 0) })
    : m.wr30 == null ? t("mmr.nodata")
    : t("mmr.nogain")));
  root.append(card);
  const sec = h("div", "grid");
  sec.style.marginTop = "16px";
  (full ? trackedHeroes() : []).forEach((id) => {
    const d = S.p.heroes[id];
    const c = h("a", "panel hcard");
    c.href = "#/hero/" + id;
    const ok = d.goals.filter((g) => g.ok === true).length;
    const hd = add(h("div", "hd"), img("heroes", id, "himg"), h("h3", null, heroName(id)));
    hd.lastChild.style.margin = "0";
    const dl = h("dl");
    const row = (k, v) => add(dl, h("dt", null, k), h("dd", "num", v));
    row(t("hc.games"), d.games);
    row(t("hc.wr"), pct(d.wins, d.decided ?? d.games));
    row(t("hc.last10"), d.last10[1] ? t("hc.last10v", { a: d.last10[0], b: d.last10[1], p: pct(d.last10[0], d.last10[1]) }) : "—");
    row(t("hc.gpm10"), fmt(d.avg.last10.gpm, 0));
    row(t("hc.goals"), t("hc.goalsv", { a: ok, b: d.goals.length }));
    add(c, hd, dl);
    sec.append(c);
  });
  if (full) root.append(sec);
  const rec = h("section", "panel");
  rec.style.marginTop = "16px";
  rec.append(h("h2", null, t("home.last20")));
  const strip = h("div", "strip");
  S.p.matches.slice(0, 20).forEach((x) => {
    const a = link("#/match/" + x.id, x.win == null ? "?" : t(x.win ? "strip.w" : "strip.l"), x.win == null ? "" : x.win ? "w" : "l");
    a.title = `${heroName(x.hero)}, ${outcomeText(x.win)}, ${dt(x.t)}`;
    a.setAttribute("aria-label", a.title);
    strip.append(a);
  });
  add(rec, strip, h("p", "note", t("home.stripnote")));
  root.append(rec);
  if (!full) root.append(detailInvite(t("home.more")));
  return root;
}

/* ---------- Герой ---------- */
function heroTabs(cur) {
  const tabs = h("nav", "tabs");
  tabs.setAttribute("aria-label", t("nav.heroes"));
  trackedHeroes().forEach((id) => {
    const a = link("#/hero/" + id, null);
    a.append(img("heroes", id, "himg sm"), heroName(id));
    if (id === cur) a.setAttribute("aria-current", "page");
    tabs.append(a);
  });
  return tabs;
}
// Позиция героя под именем: «Позиция 5 · полная поддержка · чаще всего в твоих играх».
function heroPosLine(id) {
  const { pos, source } = heroPos(id);
  if (!pos) return null;
  return add(h("p", "hero-pos"), h("b", null, t("pos." + pos)),
    ["manual", "auto", "catalog"].includes(source) ? h("span", "muted", " · " + t("pos.src." + source)) : null);
}
// Позиция героя в своём пуле: выбранная вручную или null («Авто»). Авто-пул хранит в role линию из каталога —
// это не выбор игрока, поэтому у авто-героев позиция не переносится.
const manualPos = (p) => p?.source === "manual" ? validPos(p.pos ?? p.role) : null;
// Выбранная вручную сборка героя из пула (предмет) или null — «Авто». Сервер хранит её рядом с позицией.
const poolBuild = (p) => typeof p?.build === "string" && p.build ? p.build : null;
// Элемент пула для PUT: сборка уходит, только если выбрана (нет ключа — авто), чтобы смена позиции её не стёрла.
const poolItem = (p) => ({ hero_id: Number(p.hero_id), pos: manualPos(p), ...(poolBuild(p) ? { build: poolBuild(p) } : {}) });
// Пул для PUT /api/me/heroes с изменением героя ({pos} и/или {build}): [{hero_id, pos, build?}]; герой не в пуле — в конец.
function poolWith(heroId, change) {
  const pool = Array.isArray(S.me?.pool) ? S.me.pool : [];
  const items = pool.map(poolItem);
  const it = items.find((x) => String(x.hero_id) === String(heroId));
  const apply = (x) => {
    if ("pos" in change) x.pos = change.pos;
    if ("build" in change) { if (change.build) x.build = change.build; else delete x.build; }
    return x;
  };
  if (it) apply(it); else items.push(apply({ hero_id: Number(heroId), pos: null }));
  return items;
}
const poolWithPos = (heroId, pos) => poolWith(heroId, { pos });
function posSelect(value) {
  const sel = h("select", "pos-select");
  sel.setAttribute("aria-label", t("pos.label"));
  [["", t("pos.auto")], ...[1, 2, 3, 4, 5].map((n) => [String(n), t("pos." + n)])].forEach(([v, label]) => {
    const o = h("option", null, label);
    o.value = v;
    if (v === String(value ?? "")) o.selected = true;
    sel.append(o);
  });
  sel.value = String(value ?? "");
  return sel;
}
const selectedPos = (sel) => validPos(Number(sel.value));
// Своему профилю на странице героя: «Сменить позицию» → список и «Сохранить позицию» (тот же PUT, что в кабинете).
function heroPosEdit(id) {
  const box = h("div", "pos-edit"), form = h("div", "row"), [line, msg] = note();
  const change = h("button", "ghost", t("pos.change"));
  change.type = "button";
  change.addEventListener("click", () => {
    msg("");
    const pool = Array.isArray(S.me.pool) ? S.me.pool : [];
    const mine = pool.find((p) => String(p.hero_id) === String(id));
    const size = S.me.limits?.pool_size || 8;
    if (!mine && pool.length >= size) return msg(t("pos.full", { n: size }));
    const sel = posSelect(manualPos(mine));
    const save = h("button", null, t("pos.save")), cancel = h("button", "ghost", t("pos.cancel"));
    save.type = cancel.type = "button";
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        await saveMe("/api/me/heroes", { heroes: poolWithPos(id, selectedPos(sel)) });
        form.textContent = "";
        change.hidden = false;
        msg(t("pos.saved"));
      } catch { msg(t("pos.fail")); }
      save.disabled = false;
    });
    cancel.addEventListener("click", () => { form.textContent = ""; change.hidden = false; msg(""); });
    form.textContent = "";
    add(form, sel, save, cancel);
    change.hidden = true;
  });
  return add(box, change, form, line);
}
/* ---------- Сборка героя и патч ориентиров ---------- */
// Каталог (версия и патчи героев) и пакеты героев сервер отдаёт публично; грузим лениво и один раз.
let catalogReq = null;
function loadCatalog() {
  if (!S.server) return Promise.resolve(null);
  catalogReq ??= fetch("/api/catalog").then((r) => (r.ok ? r.json() : null)).catch(() => null)
    .then((c) => { if (!record(c?.heroes)) catalogReq = null; return record(c?.heroes) ? c : null; });
  return catalogReq;
}
const packs = new Map();
async function loadPack(id) {
  if (packs.has(String(id))) return packs.get(String(id));
  const cat = await loadCatalog();
  let pack = null;
  if (cat?.version) {
    try {
      const r = await fetch("/catalog/" + encodeURIComponent(cat.version) + "/heroes/" + encodeURIComponent(id) + ".json");
      pack = r.ok ? await r.json() : null;
    } catch { pack = null; }
  }
  if (record(pack)) packs.set(String(id), pack);
  return record(pack) ? pack : null;
}
// Варианты ядра сборки героя на его позиции (roles.<pos>.builds); нет позиции — основная роль героя.
function buildVariants(pack, id) {
  const roles = record(pack?.roles) ? pack.roles : {};
  const role = roles[heroPos(id).pos] || roles[pack?.main_role] || Object.values(roles).find(record);
  return (Array.isArray(role?.builds) ? role.builds : []).filter((b) => record(b) && typeof b.core === "string");
}
const poolEntry = (id) => (Array.isArray(S.me?.pool) ? S.me.pool : []).find((p) => String(p.hero_id) === String(id));
// Что сбор выбрал сам: из снимка (source auto) или то, что сервер отдал в пуле (build_auto).
function autoCore(id) {
  const snap = S.p?.heroes?.[id]?.build;
  if (snap?.source === "auto" && typeof snap.core === "string") return snap.core;
  const auto = own() ? poolEntry(id)?.build_auto : null;
  return typeof auto === "string" && auto ? auto : null;
}
// Сборка игрока на герое: выбранная им из пула, иначе из снимка (heroes[h].build: core, source, n, catalog), иначе build_auto.
function buildOf(id) {
  const snap = S.p?.heroes?.[id]?.build, mine = own() ? poolBuild(poolEntry(id)) : null;
  if (mine) return { core: mine, source: "manual", n: snap?.core === mine ? snap.n : undefined, catalog: snap?.core === mine ? snap.catalog : undefined };
  if (record(snap) && typeof snap.core === "string") return snap;
  const auto = autoCore(id);
  return auto ? { core: auto, source: "auto" } : null;
}
function buildSource(b) {
  if (b.source === "manual") return t("build.src.manual");
  if (b.source === "default") return t("build.src.default");
  return b.source === "auto" && Number.isFinite(b.n) ? t("build.src.auto", { n: b.n }) : null;
}
// «Твоя сборка: Radiance · по твоим последним играм: 6 из 20» и, если у профи мало игр с ней, пометка про цели.
// Свой профиль на сервере получает ещё «Сменить сборку»: варианты из пакета героя и «Авто».
function heroBuild(id, compact = false) {
  const box = h("div", compact ? "build-line" : "hero-build"), top = h("div", "build-info");
  const editable = own() && S.server;
  // рисует строку; false — показывать нечего (у чужого профиля без сборки в снимке)
  const paint = () => {
    top.textContent = "";
    const b = buildOf(id);
    if (!b) return compact ? !!add(top, h("span", "muted", t("pool.build") + ": " + t("build.auto0"))) : false;
    const src = buildSource(b);
    if (compact) add(top, h("span", "muted", t("pool.build") + ": " + itemName(b.core) + (src ? " · " + src : "")));
    else add(top, add(h("p", "hero-pos"), h("b", null, t("build.mine", { item: itemName(b.core) })),
      src ? h("span", "muted", " · " + src) : null));
    if (b.catalog === false) top.append(h("p", "muted", t("build.nocat")));
    return true;
  };
  if (!paint() && !editable) return null;
  box.append(top);
  if (!editable) return box;
  const form = h("div", "row"), [line, msg] = note();
  const change = h("button", "ghost", t("build.change"));
  change.type = "button";
  change.addEventListener("click", async () => {
    msg("");
    const size = S.me.limits?.pool_size || 8;
    if (!poolEntry(id) && (S.me.pool || []).length >= size) return msg(t("build.full", { n: size }));
    change.hidden = true;
    msg(t("build.loading"));
    const variants = buildVariants(await loadPack(id), id), cur = poolBuild(poolEntry(id));
    msg("");
    if (!variants.length && !cur) { change.hidden = false; return msg(t("build.none")); }
    const sel = h("select", "pos-select");
    sel.setAttribute("aria-label", t("build.label"));
    const auto = autoCore(id);
    const options = [["", auto ? t("build.auto", { item: itemName(auto) }) : t("build.auto0")],
      ...variants.map((v) => [v.core, t("build.option", { item: itemName(v.core), p: pct(v.share, 1) })])];
    if (cur && !variants.some((v) => v.core === cur)) options.push([cur, itemName(cur)]);
    options.forEach(([value, label]) => {
      const o = h("option", null, label);
      o.value = value;
      sel.append(o);
    });
    sel.value = cur || "";
    const save = h("button", null, t("build.save")), cancel = h("button", "ghost", t("build.cancel"));
    save.type = cancel.type = "button";
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        await saveMe("/api/me/heroes", { heroes: poolWith(id, { build: sel.value || null }) });
        form.textContent = "";
        change.hidden = false;
        paint();
        msg(t("build.saved"));
      } catch { msg(t("build.fail")); }
      save.disabled = false;
    });
    cancel.addEventListener("click", () => { form.textContent = ""; change.hidden = false; msg(""); });
    form.textContent = "";
    add(form, sel, save, cancel);
  });
  return add(box, change, form, line);
}
// «Ориентиры профи: патч 7.40» — из индекса каталога (heroes.<id>.patches); у каталога без патчей строки нет.
function patchNote(id) {
  const p = h("p", "muted patch-note");
  loadCatalog().then((c) => {
    const list = c?.heroes?.[id]?.patches;
    if (Array.isArray(list) && list.length) p.textContent = t(list.length > 1 ? "patch.many" : "patch.one", { p: list.join(", ") });
  });
  return p;
}
function viewHero(id) {
  const d = Object.hasOwn(S.p.heroes, id) ? S.p.heroes[id] : null;
  const root = h("div");
  root.append(heroTabs(id));
  if (!d) return add(root, state(t("hero.nodata")));
  const bn = S.bench && S.bench.heroes[id], cfg = S.c.cfg_heroes[id] || {};
  const body = h("div");
  body.style.marginTop = "16px";
  const full = detailed();
  const sup = heroSupport(id);
  body.append(add(h("div", "hero-head"), img("heroes", id, "himg lg"), add(h("div"), h("h1", null, heroName(id)),
    heroPosLine(id),
    h("p", "muted num", t("hero.sub", { games: tn("n.games", d.games), wr: pct(d.wins, d.decided ?? d.games), a: d.last10[0], b: d.last10[1] })))));
  if (own() && S.server) body.append(heroPosEdit(id));
  if (!sup) add(body, heroBuild(id));
  const gp = h("section", "panel");
  gp.style.marginTop = "16px";
  gp.append(h("h2", null, t("goals.title")));
  if (S.server && !sup) gp.append(patchNote(id));
  // на 4–5 крипы, ключевой предмет и сапоги — не цели поддержки, даже если старый снимок их ещё прислал
  const goals = (d.goals || []).filter((g) => !(sup && CORE_GOALS.includes(g.key)));
  const deathsMax = goals.find((g) => g.key === "d")?.target ?? 4;
  const rows = goals.map((g) => {
    const target = g.key === "d" ? deathsMax : g.target;
    const gap = Number.isFinite(g.value) && Number.isFinite(target) ? Math.abs(g.value - target) : null;
    return { g, target, gap, rel: gap != null && target ? gap / Math.abs(target) : Infinity };
  });
  // В работе одна цель — невыполненная, до которой ближе всего; остальные видны, но не выделены.
  const focus = rows.filter((r) => r.g.ok === false && r.gap != null).sort((a, b) => a.rel - b.rel)[0];
  if (rows.length) gp.append(add(h("div", "goal-head"), h("span", null, t("gh.goal")), h("span", null, t("gh.now")),
    h("span"), h("span", null, t("gh.need")), h("span", null, t("gh.state"))));
  rows.forEach((r) => {
    const { g, target, gap } = r;
    const row = h("div", r === focus ? "goal focus" : "goal");
    const left = gap == null ? t("goal.left.none") : t(g.more ? "goal.left.more" : "goal.left.less", { n: fmt(gap) });
    const st = g.ok === true ? [t("goal.ok"), "ok"] : g.ok === false ? [r === focus ? t("goal.work", { left }) : left, "no"]
      : [t("goal.na"), "na"];
    const sample = g.n == null ? t("goal.last5") : tn("goal.bymatches", g.n);
    const targetNote = gtext(g, "target_note");
    const note = targetNote
      ? ` (${targetNote})` + (g.norm != null ? t("goal.normnote", { name: gtext(g, "norm_note") || t("pro.p50"), value: fmt(g.norm) }) : "")
      : "";
    add(row, h("div", "goal-name", gtext(g, "label")), h("div", "goal-now num", fmt(g.value)), track(g.value, target, "goal-bar", g.more !== false),
      h("div", "goal-to num", fmt(target)), h("div", "st " + st[1], st[0]),
      full ? h("div", "sub num", t("goal.sub", { pre: targetNote ? t("goal.pre") : "", dir: t(g.more ? "goal.min" : "goal.max"),
        target: fmt(target), note, sample, value: fmt(g.value) })) : null,
      full && g.step_note ? h("div", "sub step", gtext(g, "step_note")) : null);
    gp.append(row);
  });
  body.append(gp);
  if (!full) {
    body.append(detailInvite(t("hero.more")));
    root.append(body);
    return root;
  }
  const ser = d.series.slice(-60), n = ser.length;
  const base = d.series.length - n;
  const ticksFor = (k) => {
    const idx = ser.map((s, i) => (s[k] == null ? -1 : i)).filter((i) => i >= 0);
    if (!idx.length) return [];
    return [idx[0], idx[Math.floor((idx.length - 1) / 2)], idx[idx.length - 1]].filter((v, i, a) => a.indexOf(v) === i)
      .map((i) => ({ x: base + i + 1, label: dshort(ser[i].t) }));
  };
  const pts = (k, unit) => ser.map((s, i) => ({
    x: base + i + 1, y: s[k],
    title: `${dshort(s.t)}: ${fmt(s[k])}${unit || ""}, ${outcomeText(s.win)}`,
  }));
  const charts = h("div", "grid wide");
  charts.style.marginTop = "16px";
  const mk = (title, k, line, extra, unit) => charts.append(chartBox(title, lineChart({
    points: pts(k, unit), lines: line ? [line] : [], xTicks: ticksFor(k), label: title, yMin: k === "d" ? 0 : undefined,
  }), legend([["me", t("legend.avg5")], ...(line ? [["pro", line.label + " " + fmt(line.y)]] : []), ...(extra ? [extra] : [])])));
  const gpm = bn && bn.gpm;
  // эталоны профи в бенче — кор-роли героя: у поддержки ориентир на графике — её личная цель, а не медиана профи
  mk("GPM", "gpm", !sup && gpm && { y: gpm[0], label: t("pro.p50") });
  if (!sup) ["10", "20", "30"].forEach((m) => {
    const q = bn && bn.lh && bn.lh[m];
    mk(t("chart.lh", { m }), "lh" + m, q && { y: q[0], label: t("pro.p50") });
  });
  mk(t("chart.deaths"), "d", { y: deathsMax, label: t("goal.personal") }, t("lower.better"));
  if (sup) ["kp", "wards", "stacks"].forEach((k) => {
    if (!ser.some((s) => Number.isFinite(s[k]))) return;
    const g = goals.find((x) => x.key === k);
    mk(t("chart." + k), k, Number.isFinite(g?.target) && { y: g.target, label: gtext(g, "target_note") || t("goal.personal") });
  });
  const ct = bn && bn.timing && bn.timing[cfg.core];
  if (!sup) mk(t("chart.core", { item: cfg.core ? itemName(cfg.core) : t("chart.core.def") }), "core",
    ct && { y: ct, label: t("pro.p50") }, t("lower.better"), t("unit.min"));
  body.append(charts);
  // предметы
  const it = h("section", "panel");
  it.style.marginTop = "16px";
  it.append(h("h2", null, t("items.title")));
  const tb = h("table");
  tb.append(add(h("thead"), add(h("tr"), h("th", null, t("th.item")), ...["th.games", "th.wr", "th.avgmin"].map((x) => h("th", "r", t(x))))));
  const tbd = h("tbody");
  d.items.forEach(([k, g, w, m]) => tbd.append(add(h("tr"),
    add(h("td"), add(h("span", "cell"), img("items", k, "iimg"), h("span", null, itemName(k)))),
    h("td", "r", g), h("td", "r", pct(w, g)), h("td", "r", fmt(m)))));
  tb.append(tbd);
  it.append(add(h("div", "tbl-wrap"), tb));
  body.append(it);
  // матчапы
  const mu = d.matchups.filter((x) => x[1] >= 2).map((x) => ({ id: x[0], g: x[1], w: x[2], r: x[2] / x[1] }));
  const worst = [...mu].sort((a, b) => a.r - b.r || b.g - a.g).slice(0, 5);
  const best = [...mu].filter((x) => !worst.includes(x)).sort((a, b) => b.r - a.r || b.g - a.g).slice(0, 5);
  const grid = h("div", "grid wide");
  grid.style.marginTop = "16px";
  [["mu.worst", worst], ["mu.best", best]].forEach(([title, list]) => {
    const p = h("section", "panel");
    p.append(h("h2", null, t(title)));
    if (!list.length) p.append(h("p", "muted", t("mu.few")));
    else {
      const tt = h("table");
      tt.append(add(h("thead"), add(h("tr"), h("th", null, t("th.hero")), h("th", "r", t("th.games")), h("th", "r", t("th.wr")))));
      const b = h("tbody");
      list.forEach((x) => b.append(add(h("tr"), add(h("td"), heroCell(x.id)), h("td", "r", x.g),
        h("td", "r " + (x.r >= 0.5 ? "win" : "loss"), pct(x.w, x.g)))));
      tt.append(b);
      p.append(add(h("div", "tbl-wrap"), tt));
    }
    grid.append(p);
  });
  body.append(grid);
  root.append(body);
  return root;
}

/* ---------- Матчи ---------- */
function flagCount(m) {
  const c = h("span", "fc");
  if (m.lite || !m.flags) return h("span", "muted", "—");
  ["bad", "warn", "good", "info"].forEach((s) => {
    const n = m.flags.filter((f) => f.sev === s).length;
    if (n) { const b = h("b", s, n); b.title = t("sev." + s) + ": " + n; c.append(b); }
  });
  return c.childNodes.length ? c : h("span", "muted", "—");
}
function viewMatches(q) {
  const root = h("div", "matches-page");
  root.append(h("h1", null, t("matches.title")));
  if (S.server && own()) root.append(matchImportPanel(true));
  if (!S.p.matches.length) {
    return add(root, state(t("matches.none")));
  }
  const hid = q.get("h") || "", rk = q.get("r") === "1";
  const fl = h("div", "filters");
  fl.setAttribute("role", "group");
  fl.setAttribute("aria-label", t("filters.aria"));
  const mkf = (key, text, hh, rr, on) => {
    const p = [];
    if (hh) p.push("h=" + hh);
    if (rr) p.push("r=1");
    const a = link("#/matches" + (p.length ? "?" + p.join("&") : ""), text);
    a.id = "match-filter-" + key;
    if (on) a.setAttribute("aria-current", "true");
    return a;
  };
  fl.append(mkf("all", t("filter.all"), "", rk, !hid));
  trackedHeroes().forEach((id) => fl.append(mkf("hero-" + id, heroName(id), id, rk, hid === id)));
  fl.append(h("span", "muted", "·"), mkf("ranked", t("filter.ranked"), hid, !rk, rk));
  const list = S.p.matches.filter((m) => (!hid || String(m.hero) === hid) && (!rk || m.ranked));
  root.append(add(h("div", "matches-toolbar"), fl,
    h("p", "muted matches-count num", t("matches.shown", { a: list.length, b: S.p.matches.length }))));
  if (!list.length) return add(root, state(t("matches.empty")));
  const full = detailed();
  if (full) root.append(h("p", "muted matches-legend", t("matches.legend")));
  const tb = h("table");
  const heads = [["th.date"], ["th.hero"], ["th.result"], ["KDA", "r"], ...(full ? [["th.time", "r hide-s"], ["th.cs", "r"],
    ["GPM", "r hide-s"], ["th.rating"], ["th.flags"]] : []), ["th.action", "match-action"]];
  tb.append(add(h("thead"), add(h("tr"), ...heads.map(([key, c]) => h("th", c, key.startsWith("th.") ? t(key) : key)))));
  const b = h("tbody");
  list.forEach((m) => {
    const tr = h("tr", "click");
    const href = "#/match/" + m.id;
    tr.addEventListener("click", (event) => {
      if (event.target.closest("a") || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      location.hash = href;
    });
    const review = link(href, t("review.link"), "match-review-link");
    review.setAttribute("aria-label", [t("review.aria"), heroName(m.hero),
      Number.isFinite(m.t) ? dt(m.t, true) : null, outcomeText(m.win)].filter(Boolean).join(", "));
    add(tr, add(h("td"), link(href, dt(m.t)), full ? h("div", "muted replay-label", replayLabel(m)) : null),
      add(h("td"), heroCell(m.hero)),
      h("td", m.win == null ? "muted" : m.win ? "win" : "loss", outcomeText(m.win)),
      h("td", "r", [m.k, m.d, m.a].map((n) => fmt(n)).join("/")),
      ...(full ? [h("td", "r hide-s", dur(m.dur)),
        h("td", "r", [m.lh, m.dn].map((n) => fmt(n)).join(" / ")), h("td", "r hide-s", m.gpm),
        add(h("td"), specialMode(m) ? modeBadge(m) : m.ranked ? h("span", "badge rk", t("badge.ranked")) : h("span", "muted", "—")),
        add(h("td"), flagCount(m))] : []), add(h("td", "match-action"), review));
    b.append(tr);
  });
  tb.append(b);
  root.append(add(h("div", "tbl-wrap tall"), tb));
  if (!full) root.append(detailInvite(t("matches.more")));
  return root;
}

/* ---------- Матч ---------- */
function aiArm(key, arm) {
  const box = h("div", "ai");
  box.append(h("h3", null, t("ai.variant", { k: key })));
  if (arm?.model) box.append(h("div", "muted", [arm.model, arm.prompt].filter(Boolean).join(" · ")));
  if (!arm) return add(box, h("p", "muted", t("ai.none")));
  if (!arm.ok) return arm.score == null ? add(box, h("p", "muted", t("ai.notready")))
    : add(box, h("p", "loss", t("ai.failed")),
      h("p", "num", t("ai.score", { v: fmt(arm.score, 2) })));
  const o = arm.out || {};
  box.append(h("p", "num", t("ai.score", { v: fmt(arm.score, 2) })));
  if (o.abstain) box.append(h("p", "muted", t("ai.abstain")));
  if (o.summaryRu) box.append(h("p", "words", o.summaryRu));
  if (o.goals && o.goals.length) {
    const ul = h("ul");
    o.goals.forEach((g) => ul.append(add(h("li"),
      add(h("p"), h("span", "rule", g.ruleId), h("b", null, g.actionRu)), h("p", "muted words", g.whyRu))));
    box.append(ul);
  }
  const ck = h("div", "checks");
  Object.entries(arm.checks || {}).forEach(([k, v]) => ck.append(h("span", v ? "p" : "f", (v ? "✓ " : "✗ ") + k)));
  if (ck.childNodes.length) box.append(ck);
  return box;
}
/* ---------- Разбор своим ключом ---------- */
const LKEY = { key: "dt_ai_key", prov: "dt_ai_prov", res: "dt_ai_local:", detail: "dt_detail" };
let aiKey = "";
const PROV = {
  gemini: { name: "Google Gemini", url: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    help: "https://aistudio.google.com/apikey" },
  groq: { name: "Groq", url: "https://api.groq.com/openai/v1/chat/completions", help: "https://console.groq.com/keys" },
};
const NUM_RE = /\d+(?:[.,]\d+)?/g;
// Как в Python: ровно посередине округляем к чётному.
const roundTenth = (n) => Math.abs(n % 1) === 0.25 ? Math.trunc(n * 10) / 10 : Number(n.toFixed(1));
const replyNumber = (n) => roundTenth(Number(n.replace(",", ".")));
const METRICS = { deaths: "смерт[а-яё]*|deaths?", kills: "(?:убийств|килл)[а-яё]*|kills?", // i18n-data
  assists: "(?:ассист|помощ)[а-яё]*|assists?", gpm: "gpm", last_hits: "крип[а-яё]*|last hits?|creeps?|cs" }; // i18n-data
function lsGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function lsSet(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* приватный режим */ } }
function numbersIn(v, acc) {
  if (typeof v === "boolean" || v == null) return acc;
  if (typeof v === "number") {
    acc.add(roundTenth(v));
    acc.add(Math.abs(v % 2) === 0.5 ? Math.trunc(v) : Number(v.toFixed(0)));
  } else if (typeof v === "string") (v.match(NUM_RE) || []).forEach((n) => acc.add(replyNumber(n)));
  else if (Array.isArray(v)) v.forEach((x) => numbersIn(x, acc));
  else if (typeof v === "object") Object.values(v).forEach((x) => numbersIn(x, acc));
  return acc;
}
function validNumbers(texts, facts) {
  const known = numbersIn(facts, new Set([5, 10, 15, 20, 25, 30]));
  if (texts.some((t) => (t.match(NUM_RE) || []).some((n) => !known.has(replyNumber(n))))) return false;
  const gpm = facts.flags?.find((f) => f.id === "R-GPM");
  const gold = facts.flags?.find((f) => f.id === "R-GOLDSRC")?.ev;
  const norm = gpm?.ev?.baseline ?? Number(gpm?.text?.match(/\((\d+)\)/)?.[1]);
  const keysLh = ["lh10", "lh20", "lh30"];
  const total = facts.flags?.find((f) => f.id === "R-CSTOTAL")?.ev;
  const carry = facts.flags?.find((f) => f.id === "R-CARRY");
  const enemyLh = carry?.ev?.enemy_lh ?? Number(carry?.text?.match(/(\d+) крипов/)?.[1]); // i18n-data
  const extra = { deaths: [facts.baseline?.deaths_last10, facts.pro?.deaths_win, facts.pro?.deaths_loss],
    gpm: [norm, gold?.kill_gpm, gold?.farm_gpm],
    last_hits: [...keysLh.map((k) => facts[k]), ...keysLh.flatMap((k) => facts.pro?.[k] || []),
      enemyLh, total?.pro_p50, total?.pro_p75] };
  return Object.entries(METRICS).every(([key, word]) => {
    const before = new RegExp("(" + NUM_RE.source + ")\\s+(?:" + word + ")(?![a-zа-яё])", "gi"); // i18n-data
    const after = new RegExp("(?<![a-zа-яё])(?:" + word + ")\\s*[:=]?\\s*(" + NUM_RE.source + ")", "gi"); // i18n-data
    const valid = numbersIn([facts[key], ...(extra[key] || [])], new Set());
    return texts.every((t) => [...t.matchAll(before), ...t.matchAll(after)]
      .every((m) => valid.has(replyNumber(m[1]))));
  });
}
// Те же критичные проверки, что в tracker/ai.py.
function checkReply(raw, facts) {
  const c = { json: 0, schema: 0, rule_ids: 0, numbers: 0, length: 0, priority: 0, result: 0 };
  let out;
  try { out = JSON.parse(raw); if (!out || typeof out !== "object" || Array.isArray(out)) throw 0; c.json = 1; } catch { return { c, out: null }; }
  const goals = out.goals, allowed = new Set(facts.allowed_rule_ids || []);
  let ok = typeof out.summaryRu === "string" && Array.isArray(goals) && typeof out.abstain === "boolean";
  ok = ok && goals.every((g) => g && ["ruleId", "actionRu", "whyRu"].every((k) => typeof g[k] === "string" && g[k]));
  ok = ok && (out.abstain ? goals.length === 0 : goals.length >= 1 && goals.length <= 2);
  ok = ok && (out.abstain || allowed.size > 0) && (!allowed.size || !out.abstain);
  c.schema = ok ? 1 : 0;
  if (!ok) return { c, out };
  const ids = goals.map((g) => g.ruleId);
  c.rule_ids = ids.every((i) => allowed.has(i)) && new Set(ids).size === ids.length ? 1 : 0;
  const texts = [out.summaryRu, ...goals.flatMap((g) => [g.actionRu, g.whyRu])];
  c.numbers = +validNumbers(texts, facts);
  c.length = +([...out.summaryRu].length <= 220
    && goals.every((g) => [...g.actionRu].length <= 140 && [...g.whyRu].length <= 200));
  const bad = (facts.flags || []).filter((f) => f.sev === "bad");
  c.priority = +(!bad.length || bad.some((f) => f.id === ids[0]));
  const win = out.summaryRu.search(/побед|выигр|\bwon\b|\bwin\b|victory/i), loss = out.summaryRu.search(/поражени|проигр|\blost\b|\bloss\b|defeat/i); // i18n-data
  const [right, wrong] = facts.result === "победа" ? [win, loss] : facts.result === "поражение" ? [loss, win] // i18n-data
    : [-1, win >= 0 ? win : loss];
  c.result = +(wrong < 0 || (right >= 0 && right < wrong));
  return { c, out };
}
let sleep = (sec) => new Promise((done) => setTimeout(done, sec * 1000));
// Ответ на английском: ключи JSON остаются прежними (summaryRu, actionRu, whyRu), значения пишутся по-английски.
const EN_REPLY_RULE = "\n\nLanguage: write the values of summaryRu, actionRu and whyRu in natural English, in the style of Dota players "
  + "(lane, last hits, BKB timing, net worth). Keep all JSON keys exactly as specified. The facts below may contain Russian field values: "
  + "translate their meaning, never copy Russian text.";
// Для модели флаги и исход матча идут по-английски, а проверка ответа остаётся по исходным фактам.
function forModel(facts) {
  const out = { ...facts, result: { "победа": "win", "поражение": "loss" }[facts.result] ?? facts.result }; // i18n-data
  if (Array.isArray(facts.flags)) out.flags = facts.flags.map((x) => ({ ...x, text: x.text_en ?? x.text }));
  return out;
}
// 429 и 5xx — не ошибка: ждём и повторяем тот же запрос (всего 4 попытки, ждать дольше минуты не станем).
async function askModel(prov, key, model, system, user, onStep) {
  const body = { model, temperature: 0.2, response_format: { type: "json_object" },
    messages: [{ role: "system", content: system }, { role: "user", content: user }] };
  if (model.includes("gpt-oss")) body.reasoning_effort = "low";
  const name = PROV[prov].name;
  for (let attempt = 0; ; attempt++) {
    let r;
    try {
      r = await fetch(PROV[prov].url, { method: "POST", body: JSON.stringify(body),
        headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" } });
    } catch { throw new Error(t("err.nolink", { name })); }
    if (r.status === 401 || r.status === 403) throw new Error(t("err.key", { s: r.status }));
    if (r.status === 429 || r.status >= 500) {
      const text = await r.text();
      const known = r.status === 429 ? Number(r.headers?.get?.("retry-after"))
        || Number(text.match(/try again in (\d+(?:\.\d+)?)s/)?.[1]) || 0 : 0;
      const wait = r.status === 429 ? (known || 20) + 1 : 3;
      if (wait > 60 || attempt === 3) {
        throw new Error(r.status === 429
          ? t("err.limit", { name, reset: known ? t("err.limit.reset", { n: Math.ceil(known) }) : "" })
          : name + " " + r.status + ": " + text.slice(0, 160));
      }
      onStep(r.status === 429 ? t("wait.limit", { name, n: Math.round(wait) })
        : t("wait.down", { name, s: r.status, n: wait }));
      await sleep(wait);
      continue;
    }
    if (!r.ok) {
      const text = await r.text();
      // Groq так отвечает, когда модель выдала не JSON: это негодный ответ, а не сбой — пусть повторит analyzeHere.
      if (r.status === 400 && text.includes("json_validate_failed")) return { raw: "", model };
      throw new Error(name + " " + r.status + ": " + text.slice(0, 160));
    }
    const d = await r.json();
    return { raw: d.choices?.[0]?.message?.content || "", model: d.model || model };
  }
}
async function analyzeHere(id, prov, key, res, onStep) {
  const inp = S.aiIn, facts = inp.matches[id];
  for (const [name, arm] of Object.entries(inp.arms)) {
    if (res[name]) continue;
    onStep(t("ai.step", { k: name }));
    const f = { ...facts };
    if (!arm.playbook) delete f.playbook;
    if (f.baseline?.gpm_last10 != null) {
      f.baseline = { ...f.baseline };
      delete f.baseline.gpm_last10;
    }
    const model = prov === "groq" && arm.model.startsWith("groq:") ? arm.model.slice(5)
      : (inp.fallback || "gemini:gemini-3.1-flash-lite").split(":").slice(1).join(":");
    const t0 = Date.now();
    const system = inp.prompts[arm.prompt] + (LANG === "en" ? EN_REPLY_RULE : "");
    const asked = LANG === "en" ? forModel(f) : f;
    // Ответ не прошёл проверку — просим тот же вариант ещё раз, но не больше трёх запросов.
    for (let n = 1; ; n++) {
      const { raw, model: used } = await askModel(prov, key, model, system, JSON.stringify(asked), onStep);
      const { c, out } = checkReply(raw, f);
      const failed = Object.keys(c).filter((k) => !c[k]);
      if (!failed.length) {
        res[name] = { ok: true, score: 1, checks: c, out, model: used, prompt: arm.prompt, ms: Date.now() - t0 };
        lsSet(LKEY.res + id, JSON.stringify({ ...localAi(id), [name]: res[name] }));
        break;
      }
      if (n === 3) {
        throw new Error(t("ai.err.check", { k: name, why: failed.map((k) => t("chk." + k)).join(", ") }));
      }
      onStep(t("ai.retry", { k: name, n: n + 1 }));
    }
  }
}
function localAi(id) {
  let res;
  try { res = JSON.parse(lsGet(LKEY.res + id) || "null"); } catch { return {}; }
  return Object.fromEntries(["A", "B"].filter((k) => res?.[k]?.ok && record(res[k].out)).map((k) => [k, res[k]]));
}
// Форма ключа: и на странице матча, и в подвале. run(prov, key, say) — разбор; без него кнопка только сохраняет ключ.
function keyForm(run) {
  const box = h("div", "keyform");
  const sel = h("select");
  Object.entries(PROV).forEach(([k, v]) => { const o = h("option", null, v.name); o.value = k; sel.append(o); });
  sel.value = lsGet(LKEY.prov) || "gemini";
  const inp = h("input");
  inp.type = "password"; inp.autocomplete = "off";
  inp.placeholder = aiKey || lsGet(LKEY.key) ? t("key.ph.saved") : t("key.ph.new");
  const remember = h("input"); remember.type = "checkbox"; remember.checked = !!lsGet(LKEY.key);
  const btn = h("button", null, run ? t("key.run") : t("key.save"));
  const msg = h("p", "muted");
  const help = h("p", "note");
  const setHelp = () => { help.textContent = ""; help.append(t("key.help.pre"), link(PROV[sel.value].help, PROV[sel.value].name, null, true),
    t("key.help.post")); };
  setHelp();
  sel.addEventListener("change", setHelp);
  btn.addEventListener("click", async () => {
    const key = inp.value.trim() || aiKey || lsGet(LKEY.key);
    if (!key) { msg.textContent = t("key.need"); return; }
    aiKey = key;
    lsSet(LKEY.prov, sel.value);
    lsSet(LKEY.key, remember.checked ? key : null);
    if (!run) { msg.textContent = t(remember.checked ? "key.saved.local" : "key.saved.session"); return; }
    btn.disabled = true;
    await run(sel.value, key, (text) => { msg.textContent = text; });
    btn.disabled = false;
  });
  const forget = h("button", "ghost", t("key.forget"));
  forget.addEventListener("click", () => {
    aiKey = "";
    lsSet(LKEY.key, null);
    inp.value = "";
    inp.placeholder = t("key.ph.new");
    remember.checked = false;
    msg.textContent = "";
  });
  add(box, h("p", null, t(run ? "key.intro.run" : "key.intro")),
    add(h("div", "row"), sel, inp, btn, forget), add(h("label", "muted"), remember, t("key.remember")), msg, help);
  return box;
}
function localArms(as, res) {
  const g = h("div", "grid wide");
  g.append(aiArm("A", res.A), aiArm("B", res.B));
  as.append(h("p", "note", t("ai.local")), g);
}

const quietText = (m) => t(m.parsed === false ? "ai.quiet.noparse" : "ai.quiet");
const replayLabel = (m) => t(m.parsed === true ? "replay.parsed" : "replay.basic");
// Разбор матча без опубликованного: свой (из этого браузера), «тихий» матч, кнопка «Разобрать» или объяснение, почему нельзя.
function matchAi(as, m, id) {
  const mine = localAi(id), result = h("div");
  const calm = !m.lite && !(m.flags || []).some((x) => x.sev === "bad" || x.sev === "warn");
  const canRun = S.aiIn?.matches?.[id];
  const run = async (prov, key, say) => {
    try { await analyzeHere(id, prov, key, mine, say); } catch (e) { say(t("ai.fail", { e: e.message })); }
    show();
  };
  let action = null;
  if (canRun && !(aiKey || lsGet(LKEY.key))) action = keyForm(run);
  else if (canRun) {
    const msg = h("p", "muted"), btn = h("button", null, t(calm ? "ai.again" : "key.run"));
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await run(lsGet(LKEY.prov) || "gemini", aiKey || lsGet(LKEY.key), (text) => { msg.textContent = text; });
      btn.disabled = false;
    });
    action = add(h("div"), h("p", null, t(calm ? "ai.calm" : "ai.ask")), btn, msg);
  }
  function show() {
    result.textContent = "";
    if (mine.A || mine.B) localArms(result, mine);
    else if (calm) result.append(h("p", "words", quietText(m)));
    else if (!action) {
      const cfg = Object.keys(S.c.cfg_heroes || {});
      result.append(h("p", "muted", m.lite || !S.c.cfg_heroes?.[m.hero]
        ? t("ai.heroes", { list: cfg.map(heroName).join(", ") })
        : t("ai.notyet")));
    }
    if (mine.A && mine.B) {
      action?.remove();
      if (S.server) result.append(voteBlock(id, mine));
    }
  }
  add(as, result, action);
  show();
}

const FARM_CHECKPOINT = /^R-CS(10|20|30)$/;

// Флаги поддержки: где в ev число матча, общий порог без личной нормы, ключ цели героя и тексты.
const SUPPORT_GOAL = {
  "R-KP": { ev: "kp", target: 50, key: "kp", text: "ng.kp", keep: "ng.keep.kp" },
  "R-WARDS": { ev: "wards", target: 4, key: "wards", text: "ng.wards", keep: "ng.keep.wards", plural: true },
  "R-STACKS": { ev: "stacks", target: 3, key: "stacks", text: "ng.stacks", keep: "ng.keep.stacks", plural: true },
};
function nextMatchGoal(m, concerns, good = [], clean = false) {
  for (const { id, ev } of concerns) {
    if (id === "R-DEATHS" && Number.isFinite(m.d) && m.d > 0) {
      const personal = S.p.heroes?.[m.hero]?.goals?.find((g) => g.key === "d")?.target;
      const target = Number.isInteger(personal) && personal >= 0 && personal < m.d ? personal : m.d - 1;
      return { rule: id, now: m.d, target, more: false, text: t("ng.deaths", { n: target }) };
    }
    // поддержка (позиции 4–5): цель — личная норма игрока из флага, без нормы — общий порог (roles-contract.md)
    const sup = SUPPORT_GOAL[id];
    if (sup) {
      const now = id === "R-KP" ? m.kp : ev?.[sup.ev];
      const target = Math.ceil(Number.isFinite(ev?.baseline) ? ev.baseline : sup.target);
      if (Number.isFinite(now)) return { rule: id, now, target, more: true, text: sup.plural ? tn(sup.text, target) : t(sup.text, { n: target }) };
    }
    const minute = FARM_CHECKPOINT.exec(id)?.[1];
    if (minute && Number.isFinite(ev?.pro_p50)) {
      const target = Math.ceil(ev.pro_p50);
      return { rule: id, now: m.lh5?.[minute / 5 - 1], target, more: true, text: t("ng.farm", { n: target, m: minute }) };
    }
    if ((id === "R-CORE" || id === "R-BOOTS") && ev?.item && Number.isFinite(ev.pro_median)) {
      return { rule: id, now: m.buys?.[ev.item], target: ev.pro_median, more: false,
        text: t("ng.item", { item: itemName(ev.item), n: fmt(ev.pro_median) }) };
    }
    if (id === "R-GPM" && Number.isFinite(ev?.baseline)) {
      const target = Math.ceil(ev.baseline);
      return { rule: id, now: m.gpm, target, more: true, text: t("ng.gpm", { n: target }) };
    }
  }
  return (clean && keepGoal(m, good)) || (Number.isFinite(m.d) ? { text: t("ng.cmp", { n: fmt(m.d) }) }
    : { text: t(matchSupport(m) ? "ng.fallback.sup" : "ng.fallback") });
}

// Чистая катка (в исходных флагах ни bad, ни warn): цель — сделать лучшее из неё нормой. Числа — те же, что на
// странице героя: «сейчас» — goals[key].value (среднее за последние игры), цель — goals[key].norm ?? target
// (у смертей — личная цель, как в ветке concerns); без целей героя — avg.last10 и уровень из флага.
// Порядок флагов из rules.py (крипы 10/20/30, предметы, смерти): берётся первая метрика, хорошая в этой катке,
// до цели которой игрок обычно не дотягивает. Цель без rule: сервер (usage.goal_of) такие цели пока не проверяет,
// поэтому и goal_shown о них не шлётся.
function keepGoal(m, good) {
  const hero = S.p.heroes?.[m.hero] || {};
  const goals = Object.fromEntries((hero.goals || []).filter((g) => g?.key).map((g) => [g.key, g]));
  const avg = hero.avg?.last10 || {};
  const pick = (key, fallbackTarget) => {
    const g = goals[key];
    const target = Number.isFinite(g?.norm) ? g.norm : Number.isFinite(g?.target) ? g.target : fallbackTarget;
    const now = Number.isFinite(g?.value) ? g.value : avg[key];
    return { now: Number.isFinite(now) ? now : null, target };
  };
  const options = [];
  const sup = matchSupport(m);  // на 4–5 кор-метрики (крипы, предметы) не закрепляем — только цели поддержки
  for (const { id, ev } of good) {
    const minute = FARM_CHECKPOINT.exec(id)?.[1];
    if (SUPPORT_GOAL[id]) {
      const g = goals[SUPPORT_GOAL[id].key];
      if (!g || !Number.isFinite(g.target)) continue;  // цели героя нет (мало игр) — не придумываем свою
      const n = Math.ceil(g.target);
      options.push({ keep: id, now: Number.isFinite(g.value) ? g.value : null, target: n, more: true,
        text: t(SUPPORT_GOAL[id].keep, { n }) });
    } else if (sup && id !== "R-DEATHS") {
      continue;
    } else if (minute && Number.isFinite(ev?.pro_p75)) {
      const { now, target } = pick("lh" + minute, ev.pro_p75);
      const n = Math.ceil(target);
      options.push({ keep: id, now: now == null ? null : Math.round(now), target: n, more: true,
        text: t("ng.keep.farm", { n, m: minute }) });
    } else if ((id === "R-CORE" || id === "R-BOOTS") && ev?.item && Number.isFinite(ev.pro_median)) {
      const { now, target } = pick(id === "R-CORE" ? "core" : "boots", ev.pro_median);
      options.push({ keep: id, now, target, more: false, text: t("ng.keep.item", { item: itemName(ev.item), n: fmt(target) }) });
    } else if (id === "R-DEATHS" && Number.isFinite(m.d)) {
      const personal = goals.d?.target;
      if (!Number.isInteger(personal) || personal < 0) continue;  // без личной цели по смертям не придумываем свою
      const now = Number.isFinite(goals.d.value) ? goals.d.value : avg.d;
      options.push({ keep: id, now: Number.isFinite(now) ? now : null, target: personal, more: false,
        text: t("ng.keep.deaths", { n: personal }) });
    }
  }
  const best = options.find((o) => o.now != null && (o.more ? o.now < o.target : o.now > o.target));
  if (best) return { ...best, nowLabel: t("goalcard.usual") };
  return options[0] && { keep: options[0].keep, text: options[0].text };
}

// Разбор по правилам: цель на следующую игру и до трёх наблюдений; только по данным, которые у матча есть.
// Особый режим игры (Turbo и др.): тренер пишет в матч ключ gm, флагов у такого матча нет, в цели он не входит.
const specialMode = (m) => Number.isFinite(m?.gm);
const MODE_NAMES = [23, 18, 11, 21, 20, 19, 24, 15];
const modeLabel = (m) => t("mode." + (MODE_NAMES.includes(m.gm) ? m.gm : "other"));
const modeBadge = (m) => h("span", "badge mode", modeLabel(m));
function reviewOf(m) {
  if (specialMode(m)) return { farm: false, purchases: false, observed: [], goal: null, special: true };
  const farm = m.parsed === true && (m.lh5 || []).some(Number.isFinite);
  const purchases = m.parsed === true && Object.values(m.buys || {}).some(Number.isFinite);
  const flags = (m.flags || []).filter(({ id, text, sev, ev }) => {
    if (!text || !["bad", "warn", "good"].includes(sev)) return false;
    if (id === "R-DEATHS") return Number.isFinite(m.d);
    if (id === "R-GPM") return Number.isFinite(m.gpm);
    if (id === "R-KP") return Number.isFinite(m.kp);
    if (SUPPORT_GOAL[id]) return Number.isFinite(ev?.[SUPPORT_GOAL[id].ev]);
    const minute = FARM_CHECKPOINT.exec(id)?.[1];
    if (minute) return farm && Number.isFinite(m.lh5[minute / 5 - 1]);
    return purchases && (id === "R-CORE" || id === "R-BOOTS") && Number.isFinite(m.buys[ev?.item]);
  });
  const concerns = [...flags.filter((f) => f.sev === "bad"), ...flags.filter((f) => f.sev === "warn")];
  const good = flags.filter((f) => f.sev === "good");
  // «закрепи» — только если правила вообще ничего не нашли (и среди флагов, которых разбор не показывает: R-CSTOTAL, R-EVASION…)
  const clean = !(m.flags || []).some((f) => f.sev === "bad" || f.sev === "warn");
  const findings = [...concerns, ...good];
  // наблюдение: текст и оценка (точка цвета + слово для диктора); итоги матча без оценки
  const observed = findings.map((f) => ({ flag: f, sev: f.sev, text: f.id === "R-DEATHS" && Number.isFinite(m.d)
    ? t("obs.deaths", { n: fmt(m.d) }) : ftext(f) }));
  if (["k", "d", "a"].some((key) => Number.isFinite(m[key])) && !findings.some((f) => f.id === "R-DEATHS")) {
    const kda = [m.k, m.d, m.a].map((value) => fmt(value)).join("/");
    observed.push({ text: t("obs.kda", { kda }) });
  }
  if (Number.isFinite(m.gpm) && !findings.some((f) => f.id === "R-GPM")) {
    observed.push({ text: t("obs.gpm", { n: fmt(m.gpm) }) });
  }
  if (Number.isFinite(m.lh)) observed.push({ text: t("obs.lh", { n: fmt(m.lh) }) });
  return { farm, purchases, observed: observed.slice(0, 3), goal: nextMatchGoal(m, concerns, good, clean) };
}

// Знак продукта: одна цель, число «сейчас → цель» и полоска, насколько до неё близко.
// Классы .match-next-goal, .goal-pair, .goal-bar повторяет главная гостя (server/app.py) — не переименовывать.
function goalCard(goal, nowLabel, matchId) {
  if (goal.rule && matchId != null && own()) goalShown(matchId, goal.rule);
  const box = add(h("div", "match-next-goal"), h("h3", null, t("goalcard.title")), h("p", "goal-say", goal.text));
  if (Number.isFinite(goal.now) && Number.isFinite(goal.target) && goal.now !== goal.target) {
    box.append(add(h("div", "goal-pair num"),
      add(h("span"), h("b", null, fmt(goal.now)), h("small", null, goal.nowLabel || nowLabel)), h("span", "goal-arrow", "→"),
      add(h("span", "goal-target"), h("b", null, fmt(goal.target)), h("small", null, t("goalcard.goal")))),
    track(goal.now, goal.target, "goal-bar", goal.more));
  }
  return box;
}

// Оценка наблюдения: цветная точка и слово (видимое в «Все наблюдения», для диктора — в разборе).
function sevMark(sev, visible) {
  if (!sev) return h("span", "sev-dot none");
  return add(h("span", "sev " + sev), h("i", "sev-dot"), h("span", visible ? "sev-word" : "sr", t("sev." + sev)));
}

function matchReview(section, m) {
  const review = reviewOf(m);
  const { farm, purchases, observed, goal } = review;
  if (review.special) {
    section.append(h("p", "muted", t("mode.skip")));
    return review;
  }
  section.append(goalCard(goal, t("home.inthis"), m.id));
  if (observed.length) {
    section.append(add(h("ul", "review-observations"),
      ...observed.map((item) => add(h("li"), sevMark(item.sev), h("span", null, item.text)))));
    if (!farm || !purchases) {
      const missing = t(!farm && !purchases ? "miss.both" : farm ? "miss.buys" : "miss.farm");
      section.append(h("p", "note", missing));
    }
  } else section.append(h("p", "muted", t("review.nostats")));
  return review;
}

// Гость по чужой ссылке: чей это матч — в шапке, а под разбором — как получить такую цель по своим матчам.
const guest = () => S.server && !S.me;
function guestInvite() {
  return add(h("section", "match-cta"), h("p", "match-cta-say", t("cta.say")),
    add(h("p", "match-cta-actions"), link("/auth/steam", t("nav.login"), "btn"), h("span", "muted", t("cta.need"))));
}

function posBadge(pos) {
  const b = h("span", "badge pos", t("pos.badge", { n: pos }));
  b.title = t("pos." + pos);
  return b;
}
function matchHead(m, full) {
  const hd = h("section", "panel mhead");
  const pr = S.p.profile;
  let who = null;
  if (pr?.name && !own()) {
    const a = add(link("#/", ""), avatar(pr.avatar, 20), h("span", null, pr.name));
    who = add(h("p", "mhead-who"), h("span", "muted", t("match.of")), a);
  }
  add(hd, img("heroes", m.hero, "himg lg"),
    add(h("div", "mhead-main"), who, h("h1", null, heroName(m.hero)),
      add(h("p", "mhead-meta"), h("span", "res " + (m.win == null ? "muted" : m.win ? "win" : "loss"), outcomeText(m.win)),
        h("span", "muted num", dt(m.t, true)), specialMode(m) ? modeBadge(m) : m.ranked ? h("span", "badge rk", t("badge.ranked")) : h("span", "badge", t("badge.normal")),
        validPos(m.pos) ? posBadge(m.pos) : null,
        full ? h("span", "muted replay-label", replayLabel(m)) : null)));
  return hd;
}

// Числа матча двумя группами: итог игрока и сравнение с лидером врагов по нетворсу.
function matchFacts(m) {
  const kda = [m.k, m.d, m.a].some(Number.isFinite) ? [m.k, m.d, m.a].map((n) => fmt(n)).join("/") : null;
  const mine = add(h("div", "facts"), kda ? fact(kda, t("mf.kda")) : null, m.dur ? fact(dur(m.dur), t("mf.dur")) : null,
    fact([m.lh, m.dn].map((n) => fmt(n)).join(" / "), t("mf.cs")), fact([m.gpm, m.xpm].map((n) => fmt(n)).join(" / "), t("mf.gx")),
    goldFact(m), m.party ? fact(fmt(m.party), t("mf.party")) : null, m.rank ? fact(medal(m.rank), t("mf.medal")) : null);
  const box = add(h("div", "fact-groups"), add(h("div", "fact-group"), h("h2", null, t("mf.mine")), mine));
  if (m.ec) {
    const vs = add(h("div", "facts"), fact([m.lh, m.ec.lh].map((n) => fmt(n)).join(" / "), t("mf.lh")),
      m.nw && m.ec.nw ? fact(`${gfmt(m.nw)} / ${gfmt(m.ec.nw)}`, t("mf.nw")) : null);
    box.append(add(h("div", "fact-group"), h("h2", null, t("mf.vs", { hero: heroName(m.ec.hero) })), vs));
  }
  return box;
}

function viewMatch(id) {
  const m = S.p.matches.find((x) => String(x.id) === id);
  if (!m) return add(h("div"), state(t("match.nf")), add(h("p", "state"), link("#/matches", t("match.back"))));
  const root = h("div", "match-page"), full = detailed();
  const hd = matchHead(m, full);
  const sec = (title, cls) => { const s = h("section", "panel" + (cls ? " " + cls : "")); s.append(h("h2", null, title)); root.append(s); return s; };
  if (!full) {
    const line = [[m.k, m.d, m.a].some(Number.isFinite) ? [m.k, m.d, m.a].map((n) => fmt(n)).join(" / ") : null,
      m.dur == null ? null : dur(m.dur), Number.isFinite(m.gpm) ? fmt(m.gpm) + " GPM" : null].filter(Boolean);
    if (line.length) hd.lastChild.append(h("p", "muted num mhead-line", line.join(" · ")));
    root.append(hd);
    matchReview(sec(t("match.review")), m);
    if (guest()) root.append(guestInvite());
    root.append(detailInvite(t("match.more")),
      add(h("div", "links"), link("#/matches", t("match.back"))));
    return root;
  }
  hd.append(matchFacts(m));
  root.append(hd);
  const review = matchReview(sec(t("match.review")), m);
  if (guest()) root.append(guestInvite());
  if (m.lite) {
    root.append(add(h("section", "panel"), h("p", "muted", t("match.lite"))));
  } else {
    // всё, что правила нашли, кроме уже показанного в разборе
    const inReview = new Set(review.observed.map((o) => o.flag).filter(Boolean));
    const rest = (m.flags || []).filter((x) => x.text && !inReview.has(x));
    if (rest.length) {
      const fs = sec(t("flags.title"));
      fs.append(add(h("ul", "flag-list"), ...rest.map((x) => add(h("li", "flag"), sevMark(x.sev, true), h("span", null, ftext(x))))));
    }
    if (m.parsed && m.lh5 && m.lh5.length) {
      const bn = S.bench && S.bench.heroes[m.hero];
      const pts = m.lh5.map((y, i) => ({ x: (i + 1) * 5, y, title: t("chart.minute", { m: (i + 1) * 5, y }) }));
      const pro = [10, 20, 30].filter((x) => Number.isFinite(bn?.lh?.[x]?.[0]) && x <= pts.length * 5)
        .map((x) => ({ x, y: bn.lh[x][0] }));
      const ticks = pts.filter((p) => p.x % 10 === 0).map((p) => ({ x: p.x, label: p.x + t("unit.min") }));
      const cs = sec(t("cs.title"));
      cs.append(legend([["me", t("legend.you")], ...(pro.length ? [["pro", t("pro.p50")]] : [])]),
        lineChart({ points: pts, series: { name: t("pro.p50"), points: pro }, labels: [10, 20, 30], xTicks: ticks, ma: false,
          label: t("cs.title"), yMin: 0 }));
      if (pro.length) cs.append(h("p", "note", t("cs.note")));
    }
    const buys = Object.entries(m.buys || {}).sort((a, b) => a[1] - b[1]);
    if (buys.length) {
      const ps = sec(t("buys.title"));
      const ic = h("div", "icons");
      const dis = Object.fromEntries((m.dis || []).map((x) => [x.from, x]));
      buys.forEach(([k, minute]) => {
        const x = dis[k];
        const tail = !x ? "" : x.to ? t("buy.comp", { item: itemName(x.to), m: Math.round(x.min) }) : t("buy.gone");
        ic.append(iconFig(k, fmt(minute) + t("unit.min") + tail));
      });
      ps.append(ic);
    }
  }
  const its = sec(t("final.title"));
  const ic = h("div", "icons named");
  (m.items || []).forEach((k) => ic.append(iconFig(k, itemName(k))));
  its.append(m.items && m.items.length ? ic : h("p", "muted", t("nodata")));
  if (m.en && m.en.length) {
    const es = sec(t("enemies.title"));
    m.en.forEach((e) => {
      const r = h("div", "enemy");
      const icons = h("div", "icons");
      ((m.eni || {})[e] || []).forEach((k) => icons.append(iconFig(k, undefined, false)));
      add(r, heroCell(e), icons);
      es.append(r);
    });
  }
  // Необязательное сравнение вариантов ИИ.
  const ai = S.ai, rec = ai && ai.matches && ai.matches[id];
  const extra = add(h("details", "panel match-ai"), h("summary", null, t("ab.extra")));
  const as = h("div", "match-ai-content");
  extra.append(as);
  root.append(extra);
  const quiet = rec && (rec._skip || ["A", "B"].every((k) => rec[k] && rec[k].ok && rec[k].out && rec[k].out.abstain));
  const hasArm = rec && ["A", "B"].some((k) => rec[k] && rec[k].ok);
  if (quiet) as.append(h("p", "words", quietText(m)));
  else if (hasArm) {
    const g = h("div", "grid wide");
    g.append(aiArm("A", rec.A), aiArm("B", rec.B));
    as.append(g);
    // Пара не готова: катку можно разобрать своим ключом, не дожидаясь повтора на сервере.
    if (!pairId(rec) && (S.aiIn?.matches?.[id] || Object.keys(localAi(id)).length)) matchAi(as, m, id);
  } else matchAi(as, m, id);
  const pair = pairId(rec);
  if (!quiet && pair && !S.server) {
    const vv = voteFor(id, rec);
    const vt = h("div", "votes");
    if (vv) vt.append(h("span", null, t("vote.yours", { v: voteText(vv) })));
    else vt.append(h("span", "muted", t("vote.which")));
    [["A", "vote.A"], ["B", "vote.B"], ["=", "vote.eq"]].forEach(([k, name]) => {
      const title = encodeURIComponent(["vote", id, k, pair].join(" "));
      const u = "https://github.com/" + REPO + "/issues/new?title=" + title;
      vt.append(link(u, t(name), null, true));
    });
    as.append(vt);
  }
  const ls = h("div", "links");
  add(ls, link("https://www.opendota.com/matches/" + id, "OpenDota", null, true), link("https://www.dotabuff.com/matches/" + id, "Dotabuff", null, true), link("#/matches", t("match.back")));
  root.append(ls);
  return root;
}

/* ---------- Драфт ---------- */
function draftName(id) {
  const rec = Object.hasOwn(S.draft.heroes, id) ? S.draft.heroes[id] : null;
  return rec ? rec[0] : heroName(id);
}
function draftHeroCell(id) {
  const s = h("span", "cell");
  if (S.c.heroes[id]) s.append(img("heroes", id, "himg"));
  s.append(h("span", null, draftName(id)));
  return s;
}
function draftStats(kind, hid, eid) {
  return ((S.draft[kind] || {})[hid] || {})[eid] || [0, 0];
}
function draftDelta(hid, eid) {
  const cached = S.draft.deltas?.[hid]?.[eid];
  if (Number.isFinite(cached)) return cached;
  // Совместимость с draft.json, опубликованным до добавления deltas.
  const me = draftStats("me", hid, eid), pro = draftStats("pro", hid, eid);
  return (me[1] + 0.3 * pro[1] + 5) / (me[0] + 0.3 * pro[0] + 10) - 0.5;
}
function draftPct(value) {
  return (value >= 0 ? "+" : "") + fmt(value * 100, 1) + (LANG === "ru" ? " %" : "%");
}
// Сколько своих игр стоит за оценкой героя против этих врагов: от этого зависит, насколько ей верить.
function draftTrust(hid, enemies) {
  const own = enemies.reduce((sum, eid) => sum + draftStats("me", hid, eid)[0], 0);
  if (!own) return { own, text: t("trust.pro"), title: t("trust.pro.t") };
  if (own < 5) return { own, text: t("trust.few"), title: t("trust.few.t", { n: own }) };
  return { own, text: t("trust.own", { n: own }), title: t("trust.own.t") };
}
const draftTone = (value) => (Math.abs(value) < 0.005 ? "" : value > 0 ? " win" : " loss");
function viewDraft(q) {
  const root = h("div", "draft-page");
  root.append(h("h1", null, t("draft.title")));
  if (!S.draft || !S.draft.heroes) return add(root, state(t("draft.nodata")));
  const ids = draftPool();
  if (!ids.length) return add(root, state(t("draft.nopool")));
  const full = detailed();
  const heroIds = Object.keys(S.draft.heroes || {});
  const names = heroIds.map((id) => [draftName(id).trim().toLocaleLowerCase(LANG), id])
    .sort((x, y) => x[0].localeCompare(y[0], LANG));
  const byName = new Map(names);
  let enemies = [...new Set((q.get("e") || "").split(",").filter((id) => Object.hasOwn(S.draft.heroes, id)))].slice(0, 5);
  let heroChoice = ids.includes(q.get("h")) ? q.get("h") : null;  // null — смотрим лучшего

  root.append(h("p", "muted draft-lead", t("draft.lead")));
  const form = h("section", "panel draft-form");
  const slots = h("div", "draft-slots");
  slots.setAttribute("role", "list");
  slots.setAttribute("aria-label", t("draft.enemies.aria"));
  const input = h("input");
  input.id = "draft-enemy";
  input.type = "text";
  input.setAttribute("list", "draft-heroes");
  input.autocomplete = "off";
  const label = h("label", null, t("draft.add"));
  label.htmlFor = input.id;
  const datalist = h("datalist");
  datalist.id = "draft-heroes";
  names.forEach(([, id]) => {
    const option = h("option");
    option.value = draftName(id);
    datalist.append(option);
  });
  const clear = h("button", "draft-clear", t("draft.clear"));
  clear.type = "button";
  const hint = h("p", "note draft-hint");
  hint.setAttribute("role", "status");
  add(form, slots, add(h("div", "draft-add"), add(h("div", "draft-field"), label, input), clear), datalist, hint);
  const out = h("div", "draft-results");
  root.append(form, out);

  function syncUrl() {
    const parts = [];
    if (enemies.length) parts.push("e=" + enemies.join(","));
    if (heroChoice) parts.push("h=" + heroChoice);
    history.replaceState(null, "", "#/draft" + (parts.length ? "?" + parts.join("&") : ""));
  }
  function update() {
    syncUrl();
    drawSlots();
    refresh();
  }
  // Точное имя добавляется сразу (выбор из списка), по Enter — первое имя, которое начинается с набранного или содержит его.
  function addEnemy(text, loose) {
    const typed = text.trim().toLocaleLowerCase(LANG);
    if (!typed || enemies.length >= 5) return false;
    let id = byName.get(typed);
    if (!id && loose) {
      const free = names.filter(([, hid]) => !enemies.includes(hid));
      id = (free.find(([name]) => name.startsWith(typed)) || free.find(([name]) => name.includes(typed)) || [])[1];
    }
    if (!id) {
      if (loose) hint.textContent = t("draft.notfound", { name: text.trim() });
      return false;
    }
    if (enemies.includes(id)) {
      hint.textContent = t("draft.dup", { name: draftName(id) });
      input.value = "";
      return false;
    }
    enemies.push(id);
    input.value = "";
    update();
    return true;
  }
  input.addEventListener("input", () => { addEnemy(input.value, false); });
  input.addEventListener("change", () => { addEnemy(input.value, false); });
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    addEnemy(input.value, true);
  });
  clear.addEventListener("click", () => {
    input.value = "";
    enemies = [];
    update();
  });

  function drawSlots() {
    slots.textContent = "";
    for (let i = 0; i < 5; i += 1) {
      const id = enemies[i];
      const slot = h("div", "draft-slot" + (id ? "" : " empty"));
      slot.setAttribute("role", "listitem");
      if (id) {
        const remove = h("button", "draft-remove", "×");
        remove.type = "button";
        remove.setAttribute("aria-label", t("draft.remove.aria", { name: draftName(id) }));
        remove.title = t("draft.remove");
        remove.addEventListener("click", () => {
          enemies = enemies.filter((eid) => eid !== id);
          update();
        });
        add(slot, S.c.heroes[id] ? img("heroes", id, "draft-portrait") : h("span", "draft-portrait noimg", draftName(id).slice(0, 2)),
          h("span", "draft-slot-name", draftName(id)), remove);
      } else add(slot, h("span", "draft-portrait"), h("span", "draft-slot-name", t("draft.slot", { n: i + 1 })));
      slots.append(slot);
    }
    const left = 5 - enemies.length;
    input.disabled = !left;
    input.placeholder = t(left ? "draft.ph" : "draft.full");
    clear.disabled = !enemies.length;
    hint.textContent = left ? t("draft.type") : "";
  }

  function refresh() {
    out.textContent = "";
    if (!enemies.length) {
      out.append(state(t("draft.empty")));
      return;
    }
    const free = ids.filter((id) => !enemies.includes(id));
    if (!free.length) {
      out.append(state(t("draft.taken")));
      return;
    }
    const ranking = free.map((id, index) => ({
      id, index, score: enemies.reduce((sum, eid) => sum + draftDelta(id, eid), 0),
    })).sort((a, b) => b.score - a.score || a.index - b.index);
    const best = ranking[0];
    const selected = free.includes(heroChoice) ? heroChoice : best.id;

    // Ответ страницы: кого брать. Золото — как у цели на игру.
    const verdict = h("section", "match-next-goal draft-verdict");
    const trust = draftTrust(best.id, enemies);
    const badge = h("span", "badge", trust.text);
    badge.title = trust.title;
    const say = add(h("div", "draft-verdict-text"), h("h3", null, t("draft.pick")),
      h("p", "goal-say", t("draft.take", { name: draftName(best.id) })),
      add(h("p", "draft-score"), h("b", "num" + draftTone(best.score), draftPct(best.score)),
        h("span", "muted", t("draft.adv")), badge));
    add(verdict, add(h("div", "draft-verdict-main"),
      S.c.heroes[best.id] ? img("heroes", best.id, "himg lg") : null, say),
    h("p", "note", t("draft.advnote")));

    const picks = h("section", "panel draft-picks");
    picks.append(h("h2", null, t("draft.picks")));
    const lo = Math.min(...ranking.map((x) => x.score));
    const hi = Math.max(...ranking.map((x) => x.score));
    const list = h("div", "draft-pick-list");
    list.setAttribute("role", "group");
    list.setAttribute("aria-label", t("draft.group.aria"));
    ranking.forEach((x) => {
      const row = h("button", "draft-pick" + (x.id === best.id ? " best" : ""));
      row.type = "button";
      row.setAttribute("aria-pressed", String(x.id === selected));
      row.addEventListener("click", () => {
        heroChoice = x.id === best.id ? null : x.id;
        syncUrl();
        refresh();
      });
      add(row, draftHeroCell(x.id));
      if (full) {
        const trustOfPick = draftTrust(x.id, enemies);
        const b = h("span", "badge", trustOfPick.text);
        b.title = trustOfPick.title;
        const bar = h("span", "draft-rating-bar");
        const fill = h("i");
        fill.style.width = (hi === lo ? 100 : ((x.score - lo) / (hi - lo)) * 100) + "%";
        bar.append(fill);
        add(row, b, bar);
      }
      row.append(h("span", "num draft-pick-score" + draftTone(x.score), draftPct(x.score)));
      list.append(row);
    });
    add(picks, list, ranking.length > 1 ? h("p", "note", t("draft.picknote")) : null);

    const matchups = h("section", "panel");
    matchups.append(h("h2", null, t("draft.vs", { name: draftName(selected) })));
    const order = [...enemies].sort((a, b) => draftDelta(selected, a) - draftDelta(selected, b));
    if (full) {
      const table = h("table", "draft-matchups");
      table.append(add(h("thead"), add(h("tr"), h("th", null, t("th.hero")), h("th", "r", t("draft.th.me")),
        h("th", "r", t("draft.th.pro")), h("th", "r", t("draft.th.total")))));
      const tbody = h("tbody");
      order.forEach((eid) => {
        const delta = draftDelta(selected, eid);
        const me = draftStats("me", selected, eid), pro = draftStats("pro", selected, eid);
        const dangerous = delta <= -0.04;
        const enemy = h("div", "draft-enemy");
        add(enemy, draftHeroCell(eid), dangerous ? h("span", "badge draft-danger-label", t("draft.danger")) : null);
        tbody.append(add(h("tr", dangerous ? "draft-danger" : null), add(h("td"), enemy),
          h("td", "r", `${me[1]} / ${me[0]}`), h("td", "r", `${pro[1]} / ${pro[0]}`),
          h("td", "r num" + draftTone(delta), draftPct(delta))));
      });
      table.append(tbody);
      add(matchups, add(h("div", "tbl-wrap"), table), h("p", "note", t("draft.wg")));
    } else {
      const row = h("div", "draft-versus");
      order.forEach((eid) => {
        const delta = draftDelta(selected, eid);
        const dangerous = delta <= -0.04;
        add(row, add(h("div", "draft-versus-cell" + (dangerous ? " danger" : "")),
          S.c.heroes[eid] ? img("heroes", eid, "draft-portrait") : h("span", "draft-portrait noimg", draftName(eid).slice(0, 2)),
          h("span", "draft-slot-name", draftName(eid)),
          h("b", "num" + draftTone(delta), draftPct(delta)),
          dangerous ? h("span", "badge draft-danger-label", t("draft.danger")) : null));
      });
      matchups.append(row);
    }

    const active = Object.entries(S.draft.counters || {}).map(([cat, cfg]) => ({
      cat, cfg, enemies: enemies.filter((eid) => ((S.draft.cats || {})[cat] || []).map(String).includes(String(eid))),
    })).filter((x) => x.enemies.length >= x.cfg.min);
    const items = h("section", "panel");
    items.append(h("h2", null, t("draft.build")));
    const core = (S.draft.core || {})[selected] || {};
    const base = h("div", "draft-item-group");
    const baseIcons = h("div", "icons");
    [core.boots, core.core].filter(Boolean).forEach((key) => baseIcons.append(iconFig(key)));
    add(base, baseIcons, h("p", "note words", t("draft.core")));
    items.append(base);
    active.forEach(({ cat, cfg, enemies: matched }) => {
      const group = h("div", "draft-item-group");
      const icons = h("div", "icons");
      (cfg.items || []).forEach((key) => icons.append(iconFig(key)));
      add(group, icons, h("p", "note words", (LANG === "en" && EN["why." + cat] || cfg.why) + ": " + matched.map(draftName).join(", ")));
      items.append(group);
    });
    const tips = h("section", "panel");
    tips.append(h("h2", null, t("draft.how")));
    const advice = [], seen = new Set(), most = full ? 4 : 3;
    active.forEach(({ cfg }) => {
      const book = ((LANG === "en" && S.draft.playbook_en) || S.draft.playbook || {})[cfg.rule] || {};
      [...(book["*"] || []), ...(book[selected] || [])].forEach((text) => {
        if (!seen.has(text) && advice.length < most) {
          seen.add(text);
          advice.push(text);
        }
      });
    });
    if (advice.length) {
      const ul = h("ul", "draft-tips");
      advice.forEach((text) => ul.append(h("li", "words", text)));
      tips.append(ul);
    } else tips.append(h("p", "muted", t("draft.notips")));
    const extras = h("div", "grid wide");
    add(extras, items, tips);
    add(out, verdict, picks, matchups, extras,
      full ? null : detailInvite(t("draft.more")));
  }
  drawSlots();
  refresh();
  return root;
}

/* ---------- Открытая бета: условия, согласие, очередь, импорт, «Начало» ---------- */
// Версия условий: то же значение сервер хранит в consent_version. Поменял тексты — подними дату здесь и на сервере.
const TERMS_VERSION = "2026-12-10";
const ISSUES = "https://github.com/" + REPO + "/issues";
// Разделы документов: [префикс ключей словаря, число абзацев]; заголовок — .h, абзацы — .p1…
const LEGAL = {
  terms: [["terms.what", 2], ["terms.beta", 2], ["terms.rules", 2], ["terms.valve", 2], ["terms.liability", 1],
    ["terms.change", 1], ["terms.contact", 1]],
  privacy: [["privacy.collect", 5], ["privacy.guests", 1], ["privacy.never", 2], ["privacy.keep", 2], ["privacy.public", 1],
    ["privacy.third", 1], ["terms.contact", 1]],
};
// Ключ раздела вида «terms.what» + «.h» / «.p1»: ветки с буквальными префиксами, чтобы сторож словаря видел их использование.
const legalText = (key, suffix, params) => key.startsWith("terms.")
  ? t("terms." + key.slice(6) + suffix, params) : t("privacy." + key.slice(8) + suffix, params);
function viewLegal(kind) {
  const root = h("article", "legal");
  add(root, h("h1", null, t(kind + ".title")), h("p", "muted", t("legal.version", { v: TERMS_VERSION })));
  for (const [key, n] of LEGAL[kind]) {
    const sec = add(h("section"), h("h2", null, legalText(key, ".h")));
    for (let i = 1; i <= n; i++) sec.append(h("p", null, legalText(key, ".p" + i, { v: TERMS_VERSION })));
    if (key === "terms.contact") sec.append(link(ISSUES, t("legal.issues"), null, true));
    if (key === "privacy.third") sec.append(add(h("p", "links"), link("https://www.opendota.com", "OpenDota", null, true),
      link("https://github.com/" + REPO, "GitHub", null, true)));
    root.append(sec);
  }
  const nav = h("nav", "links");
  nav.setAttribute("aria-label", t("legal.nav"));
  for (const k of ["terms", "privacy"]) {
    const a = link("#/" + k, t(k + ".title"));
    if (k === kind) a.setAttribute("aria-current", "page");
    nav.append(a);
  }
  return add(root, nav);
}
function legalLinks() {
  return add(h("p", "links foot-legal"), link("#/terms", t("terms.title")), link("#/privacy", t("privacy.title")));
}

// Сервер говорит, какую версию условий принял игрок; поля нет (старый сервер) — экрана нет.
const consentNeeded = () => !!S.me && "consent" in S.me && S.me.consent !== TERMS_VERSION;
// Место в бете: beta.seat === false — лист ожидания, beta.queue — номер в очереди.
const waitlisted = () => !!S.me && S.me.beta?.seat === false;
// Заново прочитать /api/me (место и согласие могли поменяться); false — сервер не ответил.
async function refreshMe() {
  try {
    const r = await fetch("/api/me");
    const j = r.ok ? await r.json() : null;
    if (!record(j?.user)) return false;
    S.me = { ...S.me, ...j.user };
    for (const k of ["consent", "beta"]) if (!(k in j.user) && k in j) S.me[k] = j[k];
    return true;
  } catch { return false; }
}
const gate = (...kids) => add(h("section", "panel gate"), ...kids);
const signOut = (msg) => {
  const out = h("button", "ghost", t("consent.decline"));
  out.type = "button";
  out.addEventListener("click", async () => {
    try {
      const r = await post("/api/logout");
      if (!r.ok) throw new Error(r.status);
      location.assign("/");
    } catch { msg(t("acct.logoutfail")); }
  });
  return out;
};
function viewConsent() {
  const list = h("ul", "gate-list");
  for (let i = 1; i <= 5; i++) list.append(h("li", null, t("consent.b" + i)));
  const [line, msg] = note();
  const accept = h("button", "btn main", t("consent.accept"));
  accept.type = "button";
  accept.addEventListener("click", async () => {
    accept.disabled = true;
    msg("");
    try {
      const r = await post("/api/me/consent", { version: TERMS_VERSION });
      if (!r.ok) throw new Error(r.status);
      S.me.consent = TERMS_VERSION;
      post("/api/sync").catch(() => {});  // первый сбор матчей ждал согласия; частый повтор сервер сам отклонит
      render();
    } catch { msg(t("consent.fail")); accept.disabled = false; }
  });
  const root = gate(h("h1", null, t("consent.title")), h("p", null, t("consent.lead")), list,
    add(h("p", "links"), t("consent.read"), link("#/terms", t("terms.title")), link("#/privacy", t("privacy.title"))),
    h("p", "muted", t("consent.fine", { v: TERMS_VERSION })),
    add(h("div", "links"), accept, signOut(msg)), line);
  return root;
}
function viewWaitlist() {
  const [line, msg] = note();
  const title = h("p", "gate-queue");
  const paint = () => { title.textContent = Number.isFinite(S.me.beta?.queue) ? t("waitlist.queue", { n: S.me.beta.queue }) : t("waitlist.nonum"); };
  paint();
  const again = h("button", "btn main", t("waitlist.recheck"));
  again.type = "button";
  again.addEventListener("click", async () => {
    again.disabled = true;
    msg("");
    const old = S.me.beta?.queue;
    if (!(await refreshMe())) msg(t("waitlist.fail"));
    else if (!waitlisted()) return render();
    else { paint(); if (S.me.beta?.queue === old) msg(t("waitlist.same")); }
    again.disabled = false;
  });
  // Что будет дальше и что клиент можно ставить уже сейчас: без этого игрок видел только номер и уходил.
  // Клиент без места ждёт честно: match_end отвечает queued:false, reason:"seat", окно и оверлей пишут про очередь.
  return add(h("div"), gate(h("h1", null, t("waitlist.title")), title, h("p", null, t("waitlist.text")),
    h("p", null, t("waitlist.next")), add(h("div", "links"), again, signOut(msg)), line), clientOffer(t("waitlist.client")));
}
// /join/<код>: сервер запоминает код и после входа через Steam даёт место; тут — только приглашение и вход.
function viewJoin() {
  if (S.me) return gate(h("h1", null, t("join.title")), h("p", null, t("join.already", { name: S.me.name || t("acct.player") })),
    add(h("p"), link("/u/" + S.me.account_id + "/", t("join.open"), "btn main")));
  return gate(h("h1", null, t("join.title")), h("p", null, t("join.text")),
    add(h("p"), link("/auth/steam?lang=" + LANG, t("join.login"), "btn main")));
}

/* Импорт матчей: ищем (идёт сбор) → ошибка → «Включи Expose Public Match Data», если OpenDota ничего не вернул.
   Опрашивает состояние раз в 8 секунд (не больше 30 раз); когда сбор закончился — перезагружает страницу. */
// Есть ли у игрока готовый снимок с матчами (после сбора страницу надо перезагрузить: сервер отдаст сайт целиком).
async function hasMatches(aid) {
  try {
    const r = await fetch("/u/" + aid + "/data/p" + aid + ".json", { cache: "no-store" });
    const j = r.ok ? await r.json() : null;
    return Array.isArray(j?.matches) && j.matches.length > 0;
  } catch { return false; }
}
const importStatus = async (aid) => {
  try {
    const r = await fetch("/api/u/" + aid + "/status");
    return r.ok ? await r.json() : null;
  } catch { return null; }
};
// Клиент можно поставить, пока матчи ещё не видны: без этого блока новичок на экране поиска не находил установщик.
// note — строка о том, чего клиент пока не даст (лист ожидания: разбор начнётся с местом).
function clientOffer(note) {
  return add(h("section", "panel gate gate-client"), h("h2", null, t("gate.client.h")), note ? h("p", null, note) : null,
    h("p", null, t("start.s2.text")),
    add(h("div", "links"), link(DL + "DotaImprove-Setup.cmd", t("acct.dl"), "btn", true), link("/link", t("start.s2.link"))),
    h("p", "muted", t("start.smart")));
}
// Настройка Dota до первой игры — один список и для «Перед первой игрой» (матчей нет), и для шага «Настроить Dota»
// в «Начале» (кабинет): история матчей, окно без рамки, параметр запуска. Параметр клиент только проверяет
// (tracker/i18n.py win.chk.flag.*), поставить его может лишь сам игрок в Steam. prep.s1/s2 — те же слова, что на
// главной (landing.step1, landing.borderless в server/texts.py; тест держит их одинаковыми).
const DOTA_SETUP = [["prep.s1", "prep.s1.where"], ["prep.s2", "prep.s2.where"], ["prep.flag", "prep.flag.where", "-gamestateintegration"]];
const dotaSetup = () => DOTA_SETUP.map(([title, where, code]) => add(h("li", "setup-step"), h("b", null, t(title)),
  code ? " " : null, code ? h("code", null, code) : null, h("p", "muted", t(where))));
// «Перед первой игрой»: что сделать, пока матчей нет — настроить Dota (dotaSetup) и поставить клиент.
function prepPanel() {
  const step = (title, ...kids) => add(h("li"), h("b", null, title), ...kids);
  const list = add(h("ol", "gate-steps prep-steps"), ...dotaSetup(),
    step(t("start.s2"), h("p", null, t("start.s2.text")),
      add(h("div", "links"), link(DL + "DotaImprove-Setup.cmd", t("acct.dl"), "btn", true), link("/link", t("start.s2.link"))),
      h("p", "muted", t("acct.appnote")), h("p", "muted", t("start.smart"))));
  return add(h("section", "panel gate gate-prep"), h("h2", null, t("prep.h")), list);
}
/* Поиск матчей своего профиля: на каждое состояние сервера — его текст и действие. Сбор в очереди после сбоя
   (error + retry) — причина с сервера и «Проверить сейчас»; опрос раз в 8 с, не больше 30 раз, потом честно
   «дольше обычного»; статус не пришёл — «Проверить сейчас»; 429 на /api/sync — сообщение и свежий статус. */
function viewImport() {
  const root = h("div"), body = h("section", "panel gate");
  const aid = S.me.account_id;
  let waiting = false, polls = 0, busy = false, capped = false, after = "", manual = false, last = null, wake = null;
  const [line, msg] = note();
  const [outLine, outMsg] = note();
  // кабинет (видимость, данные) и выход — в любом состоянии, не только когда матчи уже есть
  root.append(body, prepPanel(), add(h("div", "links gate-foot"), link("#/account", t("finding.acct")), signOut(outMsg)), outLine);
  // опросить сейчас: идёт ожидание — разбудить его, иначе начать заново
  const refresh = () => {
    polls = 0;
    capped = false;
    if (busy) wake?.();
    else poll();
  };
  const startSync = async (button) => {
    button.disabled = true;
    msg("");
    try {
      const r = await post("/api/sync");
      if (r.ok) { waiting = true; msg(t("om.queued")); poll(); return; }
      if (r.status === 429) {  // сбор недавно уже просили: показать, что с ним сейчас
        after = t("om.often");
        msg(after);
        refresh();
      } else msg(t("om.fail", { s: r.status }));
    } catch { msg(t("imp.offline")); }
    button.disabled = false;
  };
  const action = (key, main) => {
    const b = h("button", main ? "btn main" : "", t(key));
    b.type = "button";
    b.addEventListener("click", () => startSync(b));
    return b;
  };
  const check = (main) => {
    const b = h("button", main ? "btn main" : "", t("finding.check"));
    b.type = "button";
    b.addEventListener("click", () => { manual = true; b.disabled = true; refresh(); });
    return b;
  };
  const said = (text) => { const p = h("p", null, text); p.setAttribute("role", "status"); return p; };
  const paint = (st) => {
    body.textContent = "";
    msg("");
    if (!st) return add(body, h("h1", null, t("finding.title")), said(t("finding.unknown")), add(h("p"), check(true)), line);
    if (st.queued) {
      // в очереди после сбоя (OpenDota не ответил, повторим сами) — причина с сервера, а не вечное «ищем»
      const why = said(st.error ? importError(st) : t(capped ? "imp.queued" : "finding.text"));
      const next = capped ? "finding.slow" : st.error ? "finding.auto" : null;
      return add(body, h("h1", null, t("finding.title")), why, next ? h("p", "muted", t(next)) : null,
        add(h("p"), check(capped)), line);
    }
    if (st.error) return add(body, h("h1", null, t("finding.error")), said(importError(st)),
      add(h("p"), action("finding.retry", true)), line);
    if (!st.synced) return add(body, h("h1", null, t("finding.title")), h("p", null, t("finding.first")),
      add(h("p"), action("finding.start", true)), line);
    const steps = h("ol", "gate-steps");
    for (let i = 1; i <= 4; i++) steps.append(h("li", null, t("om.step" + i)));
    add(body, h("h1", null, t("om.title")), h("p", null, t("om.lead")), steps, h("p", "muted", t("om.note")),
      add(h("p"), action("om.check", true)), line);
  };
  async function poll() {
    if (busy) return;
    busy = true;
    try {
      for (;;) {
        const st = await importStatus(aid);
        let still = false;
        if (st?.queued) waiting = true;
        else if (waiting && st && !st.error) {  // сбор, который мы ждали, закончился
          waiting = false;
          if (await hasMatches(aid)) return location.reload?.();
          still = true;
        }
        const key = JSON.stringify(st);
        if (st?.queued && polls + 1 >= 30) capped = true;
        paint(st);
        if (still) msg(t("om.still"));
        else if (after) msg(after);
        else if (manual && key === last) msg(t("finding.same"));
        after = "";
        manual = false;
        last = key;
        if (!st?.queued || ++polls >= 30) break;
        await Promise.race([sleep(8), new Promise((done) => { wake = done; })]);
        wake = null;
        if (document.getElementById("app").contains?.(root) === false) break;
      }
    } finally { busy = false; }
  }
  poll();
  return root;
}

/* «Начало»: четыре шага с галками. Вход — всегда; клиент — есть привязанное устройство; Dota — сервер видел данные
   игры (me.gsi_ok или me.overlay_match; нет этих полей — считаем сделанным, когда появилась игра после привязки);
   первая игра — есть матч позже привязки клиента. Каждый незакрытый шаг показывает действие. */
function startSteps() {
  const me = S.me, devices = Array.isArray(me.devices) ? me.devices : [];
  const linked = devices.map((d) => d.created).filter(Number.isFinite);
  const game = linked.length > 0 && (S.p?.matches || []).some((m) => m.t >= Math.min(...linked));
  const known = "gsi_ok" in me || "overlay_match" in me;
  return [true, devices.length > 0, known ? !!(me.gsi_ok || me.overlay_match) : game, game];
}
function startPanel(primary = true) {
  if (!S.server || !(own() || (S.light && S.me)) || !Array.isArray(S.me.devices)) return null;
  const steps = startSteps(), left = steps.filter((done) => !done).length;
  if (!left) return null;
  const list = h("ol", "start-steps"), first = steps.indexOf(false);
  const body = [
    () => null,
    () => add(h("div", "step-body"), h("p", null, t("start.s2.text")),
      add(h("div", "links"), link(DL + "DotaImprove-Setup.cmd", t("acct.dl"), primary && first === 1 ? "btn main" : "btn", true),
        link("/link", t("start.s2.link"))), h("p", "muted", t("start.smart"))),
    () => add(h("div", "step-body"), h("p", null, t("start.s3.text")), add(h("ol", "prep-steps"), ...dotaSetup()),
      h("p", "muted", t("start.s3.text2"))),
    () => add(h("div", "step-body"), h("p", null, t("start.s4.text")),
      add(h("div", "links"), link("#/matches", t("start.s4.link"), primary && first === 3 ? "btn main" : "btn"))),
  ];
  steps.forEach((done, i) => {
    const li = h("li", done ? "done" : i === first ? "now" : "");
    add(li, h("span", "mark", done ? "✓" : String(i + 1)), h("span", "sr", t(done ? "start.done" : "start.todo") + ": "),
      h("b", null, t("start.s" + (i + 1))), !done && i === first ? h("span", "muted", " · " + t("start.now")) : null,
      done ? null : body[i]());
    list.append(li);
  });
  return add(h("section", "panel start"), h("h2", null, t("start.panel")), h("p", "muted", t("start.left", { n: left })), list);
}

// Что показать вместо страницы своему профилю: согласие → лист ожидания → (нет матчей) поиск и «Expose Public Match Data».
function gateView(route) {
  if (!S.server || !S.me || route === "terms" || route === "privacy" || route === "join") return null;
  if (S.light || own()) {
    if (consentNeeded()) return viewConsent();
    if (waitlisted()) return viewWaitlist();
  }
  if (S.light) return route === "account" ? null : viewImport();  // кабинет без снимка — свой, урезанный (viewAccount)
  if (own() && ["home", "matches", "match", "hero"].includes(route) && !S.p.matches.length) return viewImport();
  return null;
}

// Страницы без данных игрока (/terms, /privacy, /join/<код> и свой /u/<id>/, пока снимка нет): тот же каркас без графиков.
function viewLight(route) {
  if (route === "terms" || route === "privacy") return viewLegal(route);
  if (route === "join") return viewJoin();
  if (!S.me) return gate(h("h1", null, t("start.guest")), add(h("p"), link("/auth/steam?lang=" + LANG, t("start.login"), "btn main")));
  return gateView(route) || viewAccount();
}

/* ---------- Кабинет ---------- */
// Причину сбоя сервер даёт кодом (error_code); старый сервер присылает только готовый русский текст.
const importError = (j) => !j.error_code ? j.error
  : t("imp.err." + j.error_code) + (j.retry ? t("imp.err.retry") : "");
function matchImportPanel(compact = false) {
  const panel = h("section", compact ? "panel match-import match-import-compact" : "panel match-import");
  const title = h("h2", null, t("imp.title"));
  const updated = Number.isFinite(S.p.updated) ? h("p", "muted", t("imp.updated", { d: dt(S.p.updated, true) })) : null;
  const latest = S.p.matches[0];
  const lastMatch = Number.isFinite(latest?.t) ? add(h("p"), t("imp.lastpre"),
    link("#/match/" + latest.id, dt(latest.t, true)), ".") : null;
  const state = h("p", "muted", t("imp.check"));
  state.setAttribute("role", "status");
  const sync = h("button", "btn", t("imp.sync"));
  const refresh = h("button", "ghost", t("imp.reload"));
  refresh.addEventListener("click", () => location.reload());
  const message = h("p", compact ? "muted match-import-message" : "muted");
  message.setAttribute("role", "status");
  const actions = add(h("div", compact ? "links match-import-actions" : "links"), sync, refresh);
  if (compact) {
    const meta = updated || lastMatch ? add(h("div", "match-import-meta"), updated, lastMatch) : null;
    add(panel, add(h("div", "match-import-info"), title, state, meta), actions, message);
  } else add(panel, title, updated, lastMatch, state, actions, message);
  sync.addEventListener("click", async () => {
    sync.disabled = true;
    try {
      const r = await post("/api/sync");
      message.textContent = r.ok ? t("imp.started")
        : r.status === 429 ? t("imp.often") : t("imp.fail", { s: r.status });
    } catch { message.textContent = t("imp.offline"); }
    sync.disabled = false;
  });
  const accountId = S.me.account_id;
  fetch("/api/u/" + accountId + "/status").then((r) => (r.ok ? r.json() : null)).then((j) => {
    if (!j) state.textContent = t("imp.unknown");
    else if (j.error) state.textContent = importError(j);
    else if (j.queued) state.textContent = t("imp.queued");
    else if (j.followup) state.textContent = t("imp.followup");
    else if (!j.synced) state.textContent = t("imp.first");
    else if (!S.p.matches.length) state.textContent = t("imp.empty");
    else state.textContent = t("imp.done");
  }).catch(() => { state.textContent = t("imp.unknown"); });
  return panel;
}

function viewAccount() {
  const root = h("div");
  root.append(h("h1", null, t("acct.title")));
  // S.light — свой /u/<id>/, пока снимка матчей нет: кабинет без медали, импорта и героев (им нужны данные игрока)
  const light = S.light && !!S.me;
  if (!S.me || !(own() || light)) {
    const p = h("p", "state");
    if (!S.me) add(p, t(S.server ? "acct.login.pre" : "acct.static"),
      S.server ? link("/auth/steam", t("acct.login")) : null);
    else add(p, t("acct.foreign"), link("/u/" + S.me.account_id + "/#/account", t("acct.mine")));
    return add(root, p);
  }
  const me = S.me, aid = me.account_id, m = S.p?.overview?.mmr || {};
  const panel = (title) => { const s = h("section", "panel"); s.style.marginTop = "16px"; s.append(h("h2", null, title)); root.append(s); return s; };
  const say = (parent) => { const p = h("p", "muted"); parent.append(p); return (text) => { p.textContent = text; }; };
  add(root, startPanel());
  const pf = panel(t("acct.profile"));
  add(pf, add(h("div", "who-name"), avatar(me.avatar, 48), h("b", null, me.name || S.p?.profile?.name || t("acct.player"))),
    light ? null : h("p", "muted num", [m.medal, m.est != null ? "MMR ≈ " + fmt(m.est, 0) : null].filter(Boolean).join(" · ") || t("acct.nomedal")),
    h("p", "muted num", "Steam ID: " + me.steam_id),
    add(h("div", "links"), link("https://steamcommunity.com/profiles/" + me.steam_id, t("acct.steam"), null, true),
      link("https://www.opendota.com/players/" + aid, "OpenDota", null, true),
      link("https://www.dotabuff.com/players/" + aid, "Dotabuff", null, true)));
  if (light) pf.append(add(h("p", "links"), link("#/", t("acct.tomatches"))));
  else root.append(matchImportPanel());
  const ap = panel(t("acct.app"));
  add(ap, add(h("div", "links"), link(DL + "DotaImprove-Setup.cmd", t("acct.dl"), "btn", true),
    link("/link", t("acct.linkcode"))),
    h("p", "muted", t("acct.appnote")));
  ap.append(h("h3", null, t("acct.devices")));
  const list = h("div");
  ap.append(list);
  const devMsg = say(ap);
  let left = 0;
  const none = () => { if (!left) list.append(h("p", "muted", t("acct.nodev"))); };
  for (const d of me.devices || []) {
    left++;
    const row = h("div", "row"), b = h("button", null, t("acct.unlink"));
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        const r = await post("/api/device/revoke", { id: d.id });
        if (!r.ok) throw new Error(r.status);
        me.devices = (me.devices || []).filter((x) => x.id !== d.id);
        row.remove();
        left--;
        none();
      } catch {
        b.disabled = false;
        devMsg(t("acct.unlinkfail"));
      }
    });
    add(row, h("span", null, d.name), h("span", "muted num", t("acct.linked", { d: dt(d.created, true) })), b);
    list.append(row);
  }
  none();
  add(panel(t("acct.keytitle")), keyForm(null));
  visibilityPanel(panel(t("vis.title")));
  if (!light) poolPanel(panel(t("pool.title")));
  dataPanel(panel(t("data.title")));
  const out = h("button", "btn", t("acct.logout")), outMsg = h("p", "muted");
  out.addEventListener("click", async () => {
    try {
      const r = await post("/api/logout");
      if (!r.ok) throw new Error(r.status);
      location.assign("/");
    } catch { outMsg.textContent = t("acct.logoutfail"); }
  });
  add(panel(t("acct.account")), out, outMsg);
  return root;
}

// Строка сообщения внизу блока: [элемент, функция «показать текст»].
function note() {
  const p = h("p", "muted");
  p.setAttribute("role", "status");
  return [p, (text) => { p.textContent = text; }];
}
// Сохранение настроек кабинета: сервер возвращает обновлённого пользователя, его и запоминаем.
async function saveMe(path, body) {
  const r = await put(path, body);
  if (!r.ok) throw new Error(r.status);
  const j = await r.json();
  if (record(j?.user)) S.me = { ...S.me, ...j.user };
  return S.me;
}

const VIS = [["public", "vis.public"], ["link", "vis.link"], ["private", "vis.private"]];
function visibilityPanel(box) {
  const hint = h("p", "muted"), share = h("p");
  const row = h("div", "choice"), [line, msg] = note();
  const paint = () => {
    const v = S.me.visibility || "private";
    row.childNodes.forEach((b) => b.setAttribute("aria-pressed", String(b.value === v)));
    hint.textContent = t("vis." + v + ".hint");
    share.textContent = "";
    if (v === "link" && S.me.share) {
      const url = (location.origin || "") + S.me.share;
      add(share, t("vis.share"), link(url, url));
    }
  };
  for (const [value, key] of VIS) {
    const b = h("button", null, t(key));
    b.type = "button";
    b.value = value;
    b.addEventListener("click", async () => {
      msg("");
      try { await saveMe("/api/me/settings", { visibility: value }); } catch {
        msg(t("vis.fail"));
      }
      paint();
    });
    row.append(b);
  }
  add(box, row, hint, share, line);
  paint();
}

const heroLabel = (id, names) => names?.[id]?.name || S.c.heroes[id]?.[0] || "#" + id;
function poolPanel(box) {
  const now = h("p"), actions = h("div", "links"), pick = h("div", "hero-pick"), [line, msg] = note();
  const positions = h("div", "pool-pos");
  const size = S.me.limits?.pool_size || 8;
  let names = null;
  const paint = () => {
    const pool = Array.isArray(S.me.pool) ? S.me.pool : [];
    const manual = pool.some((p) => p.source === "manual");
    now.textContent = t(manual ? "pool.manual" : "pool.auto")
      + (pool.length ? pool.map((p) => heroLabel(p.hero_id, names)).join(", ") : t("pool.empty"));
    // позиция каждого героя: выбор сразу сохраняет весь пул ({hero_id, pos}); авто-пул при этом становится своим
    positions.textContent = "";
    if (pool.length) positions.append(h("p", "muted", t("pool.poshint")));
    for (const p of pool) {
      const sel = posSelect(manualPos(p));
      sel.setAttribute("aria-label", t("pos.label") + ": " + heroLabel(p.hero_id, names));
      sel.addEventListener("change", async () => {
        msg("");
        sel.disabled = true;
        try {
          await saveMe("/api/me/heroes", { heroes: poolWithPos(p.hero_id, selectedPos(sel)) });
          msg(t("pos.saved"));
        } catch { msg(t("pos.fail")); }
        paint();
      });
      positions.append(add(h("label", "row"), h("span", null, heroLabel(p.hero_id, names)), sel));
      add(positions, heroBuild(p.hero_id, true));
    }
    actions.textContent = "";
    const edit = h("button", null, t("pool.edit"));
    edit.addEventListener("click", open);
    actions.append(edit);
    if (manual) {
      const auto = h("button", "ghost", t("pool.reset"));
      auto.addEventListener("click", () => save([]));
      actions.append(auto);
    }
  };
  async function save(heroes) {
    msg("");
    try {
      await saveMe("/api/me/heroes", { heroes });
      pick.textContent = "";
      msg(t("pool.saved"));
    } catch { msg(t("pool.fail")); }
    paint();
  }
  async function open() {
    msg("");
    let cat;
    try {
      const r = await fetch("/api/catalog");
      cat = r.ok ? await r.json() : null;
    } catch { cat = null; }
    if (!record(cat?.heroes) || !Object.keys(cat.heroes).length) {
      return msg(t("pool.nocat"));
    }
    names = cat.heroes;
    const chosen = new Set((S.me.pool || []).filter((p) => p.source === "manual").map((p) => String(p.hero_id)));
    pick.textContent = "";
    const ids = Object.keys(names).sort((a, b) => heroLabel(a, names).localeCompare(heroLabel(b, names), LANG));
    for (const id of ids) {
      const label = h("label"), box2 = h("input");
      box2.type = "checkbox";
      box2.checked = chosen.has(id);
      box2.addEventListener("change", () => {
        if (box2.checked && chosen.size >= size) {
          box2.checked = false;
          return msg(t("pool.max", { n: size }));
        }
        if (box2.checked) chosen.add(id); else chosen.delete(id);
        msg("");
      });
      add(label, box2, " " + heroLabel(id, names));
      pick.append(label);
    }
    const ok = h("button", "btn", t("pool.save"));
    // выбранная вручную позиция у оставшихся героев сохраняется, у новых — «Авто»
    const keep = (id) => manualPos((S.me.pool || []).find((p) => String(p.hero_id) === id));
    const keepBuild = (id) => poolBuild((S.me.pool || []).find((p) => String(p.hero_id) === id));
    ok.addEventListener("click", () => save([...chosen].map((id) => ({ hero_id: Number(id), pos: keep(id),
      ...(keepBuild(id) ? { build: keepBuild(id) } : {}) }))));
    pick.append(ok);
  }
  add(box, now, positions, actions, pick, line);
  paint();
}

function dataPanel(box) {
  const exp = h("div", "links"), del = h("div", "links data-del"), [line, msg] = note();
  const paintExport = () => {
    exp.textContent = "";
    const e = S.me.export;
    const b = h("button", null, t("data.export"));
    b.addEventListener("click", async () => {
      msg("");
      try {
        const r = await post("/api/me/export");
        if (!r.ok) throw new Error(r.status);
        S.me.export = (await r.json()).export || { ...S.me.export, queued: true };
        msg(t("data.queued"));
        paintExport();
      } catch (err) {
        msg(String(err.message) === "429" ? t("data.often") : t("data.fail"));
      }
    });
    exp.append(b);
    if (e?.ready) exp.append(link("/api/me/export.zip", t("data.zip", { date: dt(e.until, true) })));
    if (e?.queued) exp.append(h("span", "muted", e.ready ? t("data.wait2") : t("data.wait")));
  };
  const paintDelete = () => {
    del.textContent = "";
    const b = h("button", "ghost", t("del.button"));
    b.addEventListener("click", () => {
      del.textContent = "";
      const yes = h("button", "btn", t("del.yes")), no = h("button", "ghost", t("del.no"));
      no.addEventListener("click", paintDelete);
      yes.addEventListener("click", async () => {
        msg("");
        yes.disabled = true;
        no.disabled = true;
        try {
          const r = await post("/api/me/delete");
          if (!r.ok) throw new Error(r.status);
          const j = await r.json();
          S.me = null;
          S.sv = null;
          if (S.light) setNavLight(); else setNav("account");
          del.textContent = "";
          add(del, h("p", null, t("del.done", { date: dt(j.purge, true) })), link("/auth/steam", t("del.login")));
        } catch {
          yes.disabled = false;
          no.disabled = false;
          msg(t("del.fail"));
        }
      });
      add(del, h("p", null, t("del.ask")), yes, no);
    });
    del.append(b);
  };
  add(box, h("p", "muted", t("data.hint")), exp);
  if (S.me.deleted) {
    const undo = h("button", "btn", t("del.undo"));
    undo.addEventListener("click", async () => {
      try {
        const r = await post("/api/me/undelete");
        if (!r.ok) throw new Error(r.status);
        S.me.deleted = null;
        undo.remove();
        msg(t("del.undone"));
      } catch { msg(t("del.fail2")); }
    });
    box.append(undo);
  }
  add(box, del, line);
  paintExport();
  paintDelete();
}

/* ---------- A/B ---------- */
function pairId(rec) {
  const { A, B } = rec || {};
  return A?.ok && B?.ok && A.spec && A.model && A.spec === B.spec && A.model === B.model ? rec._pair : null;
}
function voteFor(id, rec) {
  const vote = S.votes?.votes?.[id], pair = pairId(rec);
  return pair && vote?.pair === pair ? vote.value : null;
}

// A/B в режиме сервера: опубликованного эксперимента нет, сравниваются разборы игрока своим ключом.
function serverAb(root) {
  const exp = S.aiIn?.exp, sv = S.sv;
  root.append(h("p", "muted num", t("ab.exp", { id: exp || "—" })));
  const arms = h("div", "grid wide");
  ["A", "B"].forEach((k) => {
    const a = S.aiIn?.arms?.[k] || {};
    arms.append(add(h("section", "panel"), h("h2", null, t("ai.variant", { k })),
      h("p", "muted words", t("ab.prompt", { v: a.prompt || "—" })), h("p", "muted words", t("ab.model", { v: a.model || "—" }))));
  });
  root.append(arms);
  if (!sv) return add(root, add(h("p", "state"), link("/auth/steam", t("ab.login"))));
  const mine = Object.entries(sv.votes).filter(([, v]) => !exp || v.exp === exp);
  const score = (title, c) => add(h("section", "panel"), h("h2", null, title),
    add(h("div", "facts"), fact(c.A || 0, t("ab.fa")), fact(c.B || 0, t("ab.fb")), fact(c["="] || 0, t("vote.equal"))));
  const my = { A: 0, B: 0, "=": 0 };
  mine.forEach(([, v]) => { if (v.value in my) my[v.value]++; });
  const sc = h("div", "grid wide");
  sc.style.marginTop = "16px";
  add(sc, score(t("ab.mine"), my), score(t("ab.all"), sv.totals[exp] || {}));
  root.append(sc);
  const sec = h("section", "panel");
  sec.style.marginTop = "16px";
  sec.append(h("h2", null, t("ab.minemat")));
  if (!mine.length) sec.append(h("p", "muted", t("ab.novotes")));
  else {
    const byId = new Map(S.p.matches.map((x) => [String(x.id), x]));
    const tb = h("table");
    tb.append(add(h("thead"), add(h("tr"), h("th", null, t("ab.th.match")), h("th", null, t("th.hero")), h("th", null, t("ab.th.vote")))));
    const b = h("tbody");
    mine.sort((x, y) => (byId.get(y[0])?.t || 0) - (byId.get(x[0])?.t || 0)).forEach(([id, v]) => {
      const m = byId.get(id);
      b.append(add(h("tr"), add(h("td"), link("#/match/" + id, m ? dt(m.t) : id)),
        add(h("td"), m ? heroCell(m.hero) : "—"), h("td", null, voteText(v.value))));
    });
    tb.append(b);
    sec.append(add(h("div", "tbl-wrap tall"), tb));
  }
  root.append(sec);
  return root;
}

function viewAb() {
  const root = h("div");
  root.append(h("h1", null, t("ab.title")));
  const old = Object.values(S.votes?.votes || {}).filter((v) => ["A", "B", "="].includes(v)).length;
  if (old) root.append(h("p", "muted", t("ab.old", { n: old })));
  const ai = S.ai;
  if (S.server && !ai?.experiment) return serverAb(root);
  if (!ai || !ai.experiment) return add(root, state(t("ab.nodata")));
  const ex = ai.experiment;
  const cohort = ai.cohorts?.[0];
  if (!cohort) return add(root, state(t("ab.nopairs")));
  const byId = new Map(S.p.matches.map((x) => [String(x.id), x]));
  const ids = cohort.matches.filter((id) => byId.has(id) && pairId(ai.matches?.[id]))
    .sort((a, b) => byId.get(b).t - byId.get(a).t);
  const votes = {A: 0, B: 0, "=": 0};
  for (const id of ids) {
    const value = voteFor(id, ai.matches[id]);
    if (value in votes) votes[value]++;
  }
  const arms = h("div", "grid wide");
  arms.style.marginTop = "16px";
  ["A", "B"].forEach((k) => {
    const a = (ex.arms || {})[k] || {}, tot = (cohort.totals || {})[k] || {};
    const p = h("section", "panel");
    add(p, h("h2", null, t("ai.variant", { k })), h("div", "facts",),);
    const f = p.lastChild;
    add(f, fact(fmt(tot.score, 2), t("ab.avg")), fact(tot.n == null ? "—" : tot.n, t("ab.withreview")), fact(tot.abstain == null ? "—" : tot.abstain, t("ab.abst")),
      fact(votes[k], t("ab.votes")));
    add(p, h("p", "muted words", t("ab.prompt", { v: a.prompt || "—" })), h("p", "muted words", t("ab.model", { v: cohort.model })));
    arms.append(p);
  });
  const group = t(cohort.parsed ? "ab.parsed" : "ab.unparsed");
  root.append(h("p", "muted num", t("ab.header", { id: ex.id, rv: cohort.rv, group, n: votes["="] })), arms);
  const sec = h("section", "panel");
  sec.style.marginTop = "16px";
  sec.append(h("h2", null, t("ab.matches")));
  if (!ids.length) sec.append(h("p", "muted", t("ab.nomatches")));
  else {
    const tb = h("table");
    tb.append(add(h("thead"), add(h("tr"), h("th", null, t("ab.th.match")), h("th", null, t("th.hero")), h("th", "r", "A"), h("th", "r", "B"), h("th", null, t("ab.th.vote")))));
    const b = h("tbody");
    const sc = (a) => (a ? (!a.ok ? t("ab.error") : a.out && a.out.abstain ? t("ab.abstshort") : fmt(a.score, 2)) : "—");
    ids.forEach((id) => {
      const mm = byId.get(id), r = ai.matches[id], v = voteFor(id, r);
      b.append(add(h("tr"), add(h("td"), link("#/match/" + id, mm ? dt(mm.t) : id)), add(h("td"), mm ? heroCell(mm.hero) : "—"),
        h("td", "r", sc(r.A)), h("td", "r", sc(r.B)), h("td", null, v ? (v === "=" ? t("vote.equal") : v) : "—")));
    });
    tb.append(b);
    sec.append(add(h("div", "tbl-wrap tall"), tb));
  }
  root.append(sec);
  return root;
}

/* ---------- каркас ---------- */
// Переключатель языка RU / EN: выбор помнит браузер (localStorage и cookie для страниц сервера), а у вошедшего — и аккаунт.
function langSwitch() {
  const box = h("span", "lang-switch");
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", t("lang.label"));
  LANGS.forEach((code) => {
    const b = h("button", "lang-btn", code.toUpperCase());
    b.type = "button";
    b.setAttribute("aria-pressed", String(code === LANG));
    b.addEventListener("click", () => setLang(code));
    box.append(b);
  });
  return box;
}
function setLang(code) {
  if (code === LANG || !LANGS.includes(code)) return;
  useLang(code);
  lsSet(LANG_KEY, code);
  try { document.cookie = "lang=" + code + "; path=/; max-age=31536000; samesite=lax"; } catch { /* без cookie */ }
  if (S.me) {
    S.me.lang = code;
    try { put("/api/me/settings", { lang: code }).catch(() => {}); } catch { /* страница сервера обновит язык при следующем входе */ }
  }
  footer();
  render(false, true);
}
// Меню шапки на телефоне: Escape закрывает и возвращает фокус на кнопку, клик вне шапки — просто закрывает.
let menuButton = null, menuWired = false;
function closeMenu(refocus) {
  const top = document.getElementById("top");
  if (!top.classList?.contains("open")) return false;
  top.classList.remove("open");
  menuButton?.setAttribute("aria-expanded", "false");
  if (refocus) menuButton?.focus();
  return true;
}
function wireMenu() {
  if (menuWired || !document.addEventListener) return;
  menuWired = true;
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeMenu(true); });
  document.addEventListener("click", (event) => {
    if (!document.getElementById("top").contains?.(event.target)) closeMenu(false);
  });
}
// Кнопка «Меню» шапки (на телефоне под ней разделы, язык и вход).
function menuToggle() {
  const top = document.getElementById("top");
  top.classList?.remove("open");
  const menu = h("button", "menu-btn", t("nav.menu"));
  menu.type = "button";
  menu.setAttribute("aria-expanded", "false");
  menu.setAttribute("aria-controls", "nav acct");
  menu.addEventListener("click", () => {
    const open = top.classList?.toggle("open");
    menu.setAttribute("aria-expanded", String(!!open));
  });
  menuButton = menu;
  wireMenu();
  return menu;
}
// Шапка страниц без данных игрока: логотип ведёт на главную, справа язык и вход.
function setNavLight() {
  document.getElementById("nav").textContent = "";
  const tools = document.getElementById("tools"), acct = document.getElementById("acct");
  tools.textContent = "";
  tools.append(menuToggle());
  acct.textContent = "";
  acct.append(langSwitch());
  const brand = document.getElementById("top").querySelector?.(".brand");
  if (brand) brand.href = "/";
  if (!S.me) return acct.append(link("/auth/steam?lang=" + LANG, t("nav.login")));
  const a = link("/u/" + S.me.account_id + "/#/account", "");
  acct.append(add(a, avatar(S.me.avatar, 24), h("span", null, S.me.name || t("nav.account"))));
}
function setNav(route) {
  const nav = document.getElementById("nav");
  nav.textContent = "";
  const first = trackedHeroes()[0];
  if (S.idx.players.length > 1) {
    const select = h("select", "player-picker");
    select.setAttribute("aria-label", t("nav.player"));
    S.idx.players.forEach((player) => {
      const option = h("option", null, player.name);
      option.value = String(player.account_id);
      select.append(option);
    });
    select.value = String(S.player.account_id);
    select.addEventListener("change", () => {
      const url = new URL(location.href);
      url.searchParams.set("player", select.value);
      location.assign(url.href);
    });
    nav.append(select);
  }
  const full = detailed();
  [["home", "#/", t("nav.home")], ["hero", first ? "#/hero/" + first : "#/hero", t("nav.heroes")], ["matches", "#/matches", t("matches.title")],
    ["draft", "#/draft", t("draft.title")], full || route === "ab" ? ["ab", "#/ab", "A/B"] : null].filter(Boolean).forEach(([k, href, label]) => {
    const a = link(href, label);
    if (k === route || (k === "matches" && route === "match")) a.setAttribute("aria-current", "page");
    nav.append(a);
  });
  nav.setAttribute("aria-label", t("nav.sections"));
  // «Подробно» всегда на виду; на телефоне разделы, язык и вход прячутся под «Меню» (одна строка шапки)
  const tools = document.getElementById("tools");
  tools.textContent = "";
  const toggle = detailButton(t("nav.detail"), "detail-toggle");
  toggle.title = t(full ? "nav.detail.on" : "nav.detail.off");
  tools.append(toggle, menuToggle());
  const acct = document.getElementById("acct");
  acct.textContent = "";
  acct.append(langSwitch());
  if (!S.server) return;
  if (!S.me) return acct.append(link("/auth/steam", t("nav.login")));
  const a = link(own() ? "#/account" : "/u/" + S.me.account_id + "/#/account", "");
  add(a, avatar(S.me.avatar, 24), h("span", null, S.me.name || t("nav.account")));
  acct.append(a);
}
// Страницы, которые сервер отдаёт этим же каркасом без данных игрока: /terms, /privacy, /join/<код>.
const SHELL_PATH = /^\/(terms|privacy|join)(?:\/([\w-]*))?\/?$/;
const shellPath = () => SHELL_PATH.exec(typeof location.pathname === "string" ? location.pathname : "");
// Маршрут: сначала #/…, а если в нём ничего нет — страница по адресу (/terms).
function routeParts() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  const seg = path.split("/").filter(Boolean), page = shellPath();
  if (!seg.length && page) seg.push(page[1], page[2] || "");
  return { seg, q: new URLSearchParams(qs || "") };
}
const TITLED = ["hero", "matches", "match", "draft", "ab", "account", "terms", "privacy", "join"];
function render(moveFocus = false, keepScroll = false) {
  const app = document.getElementById("app");
  const { seg, q } = routeParts();
  const route = seg[0] || "home";
  const oldFocusId = document.activeElement?.id;
  const filterId = route === "matches" && oldFocusId?.startsWith("match-filter-") ? oldFocusId : null;
  let view;
  try {
    if (S.light) { setNavLight(); view = viewLight(route); }
    else {
      setNav(route);
      view = route === "terms" || route === "privacy" ? viewLegal(route) : gateView(route);
      if (view) { /* согласие, лист ожидания или поиск матчей вместо страницы */ }
      else if (route === "hero") view = viewHero(seg[1] || trackedHeroes()[0]);
      else if (route === "matches") view = viewMatches(q);
      else if (route === "match") view = viewMatch(seg[1]);
      else if (route === "draft") view = viewDraft(q);
      else if (route === "ab") view = viewAb();
      else if (route === "account") view = viewAccount();
      else view = viewHome();
    }
  } catch (e) {
    console.error(e);
    view = state(t("page.fail", { e: e.message }), true);
  }
  app.textContent = "";
  app.append(view);
  visit(route);
  if (!keepScroll) window.scrollTo(0, 0);
  const name = S.p?.profile?.name;
  document.title = "DotaImprove — " + (name ? name + " — " : "") + t("title." + (TITLED.includes(route) ? route : S.light ? "start" : "home"));
  if (moveFocus) {
    const target = (filterId && document.getElementById(filterId)) || app;
    target.focus({ preventScroll: true });
  }
}
function footer() {
  const f = document.getElementById("foot");
  f.textContent = "";
  if (S.light) return S.server ? f.append(legalLinks()) : undefined;
  const p = S.p;
  f.append(h("p", null, t("foot.updated", { d: dt(p.updated || S.idx.updated, true) })));
  if (S.server) f.append(legalLinks());
  if (!detailed()) return;
  f.append(h("p", null, t("foot.source") + (S.bench ? t("foot.bench", { s: S.bench.source }) : "")));
  // служебное (версия правил, свой ключ для разбора) — под раскрытием, а не в пути игрока
  const dev = add(h("details", "foot-dev"), h("summary", null, t("foot.dev")), h("p", null, t("foot.rules", { v: p.rules_version || "—" })));
  const toggle = h("button", "ghost", t("key.footer"));
  let form = null;
  toggle.addEventListener("click", () => { if (form) { form.remove(); form = null; } else { form = keyForm(null); dev.append(form); } });
  add(f, add(dev, add(h("p"), toggle)));
}
// Каркас без данных игрока: /terms, /privacy, /join/<код> и свой /u/<id>/, пока снимка матчей ещё нет.
function startLight() {
  S.light = true;
  S.player = null;
  footer();
  window.addEventListener("hashchange", () => render(true));
  render();
}
async function init() {
  const app = document.getElementById("app");
  useLang(pickLang());
  app.textContent = "";
  app.append(state(t("loading")));
  // свой /u/<id>/ без снимка (метка сервера) — данных игрока ещё нет, просить их незачем: сразу каркас
  if (shellPath() || app.dataset?.snapshot === "none") {
    await loadMe();
    useLang(pickLang());
    return startLight();
  }
  // Всё, что не зависит от игрока, стартует сразу вместе с /api/me и index.json: раньше было три круга подряд
  // (me → index → данные), теперь два (me ∥ index ∥ общие файлы → p<id>.json). Отказ разбирается там же, где раньше:
  // после проверки index.json; .catch здесь только гасит «необработанное отклонение» до этого места.
  const optional = (path) => getJson(path, true).catch(() => null);
  const shared = Promise.all([getJson("const.json"), optional("bench.json"), optional("ai.json"), optional("votes.json"),
    optional("draft.json"), optional("ai_inputs.json")]);
  const index = getJson("index.json");
  shared.catch(() => {});
  index.catch(() => {});
  await loadMe();
  useLang(pickLang());  // вошедший игрок: язык из аккаунта
  try {
    S.idx = await index;
    const players = S.idx?.players;
    if (!Array.isArray(players) || !players.length || !players.every(
      (player) => Number.isSafeInteger(player?.account_id) && player.account_id > 0)) {
      throw new Error("index.json has no valid player list");
    }
    const selected = new URLSearchParams(location.search).get("player");
    S.player = players.find((player) => String(player.account_id) === selected) || players[0];
    const [p, rest] = await Promise.all([getJson("p" + S.player.account_id + ".json"), shared]);
    [S.p, [S.c, S.bench, S.ai, S.votes, S.draft, S.aiIn]] = [p, rest];
    if (!Array.isArray(S.p?.matches) || !S.p.matches.every(record)
      || !record(S.p.heroes) || !record(S.p.overview?.mmr)) {
      throw new Error("incomplete data for the selected player");
    }
    if (!record(S.c?.heroes) || !record(S.c.items)) throw new Error("incomplete hero and item constants");
    if (!record(S.bench?.heroes)) S.bench = null;
    if (!record(S.ai?.matches)) S.ai = null;
    if (!record(S.votes?.votes)) S.votes = null;
    if (!record(S.draft?.heroes)) S.draft = null;
    if (!record(S.aiIn?.matches) || !record(S.aiIn.arms) || !record(S.aiIn.prompts)) S.aiIn = null;
    S.p.matches.sort((a, b) => b.t - a.t);
    footer();
    window.addEventListener("hashchange", () => render(true));
    render();
  } catch (e) {
    // свой профиль, у которого ещё нет снимка матчей: согласие, очередь, поиск матчей — без данных игрока.
    // Это обычное состояние новичка (старый сервер без метки data-snapshot), не ошибка — в консоль не пишем.
    if (S.me && new RegExp("^/u/" + S.me.account_id + "/").test(location.pathname || "")) return startLight();
    console.error(e);
    app.textContent = "";
    const s = state(t("init.fail.pre"), true);
    s.setAttribute("role", "alert");
    s.append(link(location.pathname + location.search + location.hash, t("init.fail.link")), ".");
    app.append(s);
    return;
  }
}
init();
