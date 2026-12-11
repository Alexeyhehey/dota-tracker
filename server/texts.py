"""Тексты страниц, которые сервер отдаёт сам (посадочная, привязка устройства, ожидание импорта), на двух языках.
Язык страницы: аккаунт (users.lang), иначе cookie lang (его ставит переключатель сайта), иначе Accept-Language."""
LANGS = ("ru", "en")
CIS_LANGS = ("ru", "uk", "be", "kk")  # русскоязычным по умолчанию — русский, остальным — английский


def from_header(accept):
    """Язык по Accept-Language: первый указанный язык; заголовка нет — русский, как было всегда."""
    first = (accept or "").split(",")[0].split(";")[0].strip().lower()
    if not first:
        return "ru"
    return "ru" if first.split("-")[0] in CIS_LANGS else "en"


def pick(user=None, cookie=None, accept=None):
    if user is not None and user["lang"] in LANGS:
        return user["lang"]
    return cookie if cookie in LANGS else from_header(accept)


STRINGS = {
    "ru": {
        "landing.title": "DotaImprove — разбор матчей Dota 2 и цель на следующую катку",
        "landing.desc": "Бесплатный тренер Dota 2: подсказки поверх игры, а после каждой катки — разбор по твоим "
                        "открытым матчам из OpenDota и одна цель на следующую игру.",
        "landing.og.alt": "DotaImprove: панель поверх Dota 2 с шансом победы и планом на игру, а после — разбор "
                          "каждой катки и одна цель на следующую",
        "landing.nav": "Язык и вход",
        "landing.signin": "Войти",
        "landing.h1": "Разбор каждой катки и одна цель на следующую",
        "landing.lead": "Подсказки поверх Dota во время игры, разбор и цель — после каждой катки.",
        "landing.login": "Войти через Steam",
        "landing.look": "Пример разбора",
        "landing.need": "Бесплатно, бета, код открыт.",
        "landing.alt.game": "Кадр из Dota 2 за минуту до горна: слева поверх игры панель DotaImprove — Spectre, шанс "
                            "победы 51 %, все пять врагов, главная угроза Vengeful Spirit, сборка и план",
        "landing.cap.game": "Настоящий кадр: лобби с ботами, 1:12 до горна",
        "landing.ingame": "Во время игры",
        "landing.ingame.note": "Отдельное окно поверх игры: данные — из официальной интеграции Valve (GSI) и снимка "
                               "окна на драфте, в Dota ничего не внедряется. Только Windows, бета.",
        "landing.cap.draft": "Пик: кого брать против этих врагов",
        "landing.cap.strategy": "Шанс победы и план на игру",
        "landing.cap.midgame": "25-я минута: крипы против профи",
        "landing.alt.draft": "Панель оверлея на выборе героев: три врага, совет по пику, сборка и план на игру",
        "landing.alt.strategy": "Панель стратегии: шанс победы 67 % по драфту, все пять врагов, сборка и план",
        "landing.alt.midgame": "Панель на 25-й минуте: 191 крип против 184 у профи, шанс победы 58 %, этап игры "
                               "и следующий предмет Black King Bar",
        "landing.download": "Скачать для Windows",
        "landing.borderless": "Dota — в режиме «Окно без рамки».",
        "landing.code": "Исходный код",
        "landing.install": "Как установить",
        "landing.install.1": "Скачай установщик — файл DotaImprove-Setup.cmd.",
        "landing.install.2": "Запусти его: он поставит клиент, положит ярлык на рабочий стол и откроет окно клиента.",
        "landing.install.4": "В окне клиента нажми «Войти через Steam».",
        "landing.after": "После игры",
        "landing.after.note": "Матчи подтягиваются из OpenDota сами, для разбора ставить ничего не нужно.",
        "landing.cap.match": "Разбор матча и цель на следующую",
        "landing.cap.chart": "Крипы по минутам против медианы профи",
        "landing.cap.goals": "Цели по герою: что уже получается",
        "landing.alt.match": "Страница матча: Spectre, поражение 5/8/22, цель на следующую игру — не больше "
                             "4 смертей; крипы к 10-й и 20-й ниже медианы профи",
        "landing.alt.chart": "График крипов по минутам: 42, 108 и 212 против медианы профи",
        "landing.alt.goals": "Цели по Spectre: крипы к 10, 20 и 30-й минуте выполнены, Radiance и смерти в работе",
        "landing.steps": "Как начать",
        "landing.step1": "Открой общедоступную историю матчей в Dota 2",
        "landing.step2": "Войди через Steam — пароль к нам не попадает",
        "landing.step3": "Получай разбор и цель после каждой катки",
        "landing.public": "Профиль открыт по умолчанию, скрыть его можно в кабинете.",
        "landing.beta.closed": "Бета сейчас по приглашениям: без приглашения после входа попадёшь в лист ожидания.",
        "landing.beta.open": "Мест в бете немного: если они закончились, после входа попадёшь в лист ожидания.",
        "landing.foot": "DotaImprove, бета. Данные матчей — OpenDota.",
        "landing.valve": "Не связан с Valve. Dota 2 — товарный знак Valve.",
        "landing.terms": "Условия",
        "landing.privacy": "Конфиденциальность",
        "who": "Ты в аккаунте %s",
        "logout": "Выйти",
        "link.ask": "Привязать приложение «%s» к твоему аккаунту?",
        "link.warn": "Подтверждай, только если сам только что запустил приложение и видишь в нём этот же код: %s.",
        "link.button": "Привязать",
        "link.enter": "Код из приложения",
        "link.hint": "8 знаков, как в окне приложения: XXXX-XXXX.",
        "link.next": "Дальше",
        "link.login": "Войти через Steam и привязать приложение",
        "link.notfound": "Код устарел или не найден. Нажми «Войти через Steam» в приложении ещё раз — оно откроет "
                         "эту страницу с новым кодом.",
        "link.guest": "Чтобы привязать приложение, открой DotaImprove на компьютере и нажми в нём «Войти через "
                      "Steam» — оно само откроет эту страницу с кодом.",
        "link.done": "Готово: приложение привязано.",
        "link.consent": "Осталось принять условия в кабинете — без этого разбор матчей не начнётся.",
        "link.cabinet": "Открыть кабинет",
        "nav.home": "На главную",
        "nav.cabinet": "Кабинет",
        "lang.label": "Язык",
        "link.title": "Привязать клиент",
        "link.empty": "Введи код из окна приложения: 8 знаков, XXXX-XXXX.",
        "join.title": "Приглашение",
        "login.title": "Вход",
        "admin.title": "Админка",
        "notfound.h": "Страница не найдена",
        "notfound.text": "Ссылка устарела или в адресе ошибка.",
        "join.bad": "Приглашение не найдено или уже использовано. Попроси новую ссылку у того, кто тебя пригласил.",
        "wait.h": "Импортируем матчи из OpenDota",
        "wait.text": "Страница обновится автоматически.",
        "fail.h": "Импорт матчей пока не завершён",
        "fail.text": "Проверь, что в Dota 2 включена общедоступная история матчей.",
        "fail.retry": "Повторить импорт через Steam",
        "login.failed": "Вход не удался. Попробуй ещё раз.",
        "login.banned": "Вход в этот аккаунт закрыт администратором.",
        "login.cancelled": "Вход отменён.",
        "login.again": "Войти через Steam",
        "err.source": "Источник данных OpenDota сейчас не отвечает.",
        "err.failed": "Не получилось собрать матчи.",
        "err.budget": "Лимит запросов к OpenDota на сегодня исчерпан — обновим завтра.",
        "err.retry": " Повторим сами.",
    },
    "en": {
        "landing.title": "DotaImprove — Dota 2 match review with one goal for your next game",
        "landing.desc": "A free Dota 2 coach: tips on top of the game while you play, then a review of your public "
                        "OpenDota matches and one goal for the next game after every match.",
        "landing.og.alt": "DotaImprove: a panel on top of Dota 2 with the win chance and a game plan, then a review "
                          "of every game with one goal for the next",
        "landing.nav": "Language and sign in",
        "landing.signin": "Sign in",
        "landing.h1": "One thing to fix in your next Dota 2 game",
        "landing.lead": "Tips on top of Dota while you play, then a review and one goal after every game.",
        "landing.login": "Sign in with Steam",
        "landing.look": "See a real review",
        "landing.need": "Free, in beta, open source.",
        "landing.alt.game": "Dota 2 a minute before the horn: the DotaImprove panel on the left on top of the game, "
                            "Spectre, 51% win chance, all five enemies, Vengeful Spirit as the main threat, build and plan",
        "landing.cap.game": "A real frame: bot lobby, Russian client",
        "landing.ingame": "While you play",
        "landing.ingame.note": "A separate window on top of the game, fed by Valve's official Game State Integration "
                               "and a screenshot of the draft. Nothing is injected into Dota. Windows only, beta.",
        "landing.cap.draft": "Draft: who to pick into these enemies",
        "landing.cap.strategy": "Win chance and a game plan",
        "landing.cap.midgame": "Minute 25: last hits vs pros",
        "landing.alt.draft": "Overlay panel during hero selection: three enemies, a pick tip, the build and the plan",
        "landing.alt.strategy": "Strategy panel: 67% win chance from the draft, all five enemies, the build and the plan",
        "landing.alt.midgame": "Panel at minute 25: 191 last hits against 184 for pros, 58% win chance, the game stage "
                               "and Black King Bar as the next item",
        "landing.download": "Download for Windows",
        "landing.borderless": "Run Dota in borderless window mode.",
        "landing.code": "Source code",
        "landing.install": "How to install",
        "landing.install.1": "Download the installer, DotaImprove-Setup.cmd.",
        "landing.install.2": "Run it: it installs the client, adds a desktop shortcut and opens the client window.",
        "landing.install.4": "In the client window, click “Sign in with Steam”.",
        "landing.after": "After the game",
        "landing.after.note": "Your matches come in from OpenDota on their own. Nothing to install for reviews.",
        "landing.cap.match": "Match review and your next goal",
        "landing.cap.chart": "Last hits by minute vs the pro median",
        "landing.cap.goals": "Hero goals: what's already working",
        "landing.alt.match": "Match page: Spectre, loss 5/8/22, goal for the next game is no more than 4 deaths; "
                             "last hits at 10 and 20 min below the pro median",
        "landing.alt.chart": "Last hits by minute: 42, 108 and 212 against the pro median",
        "landing.alt.goals": "Spectre goals: last hits at 10, 20 and 30 minutes done, Radiance and deaths in progress",
        "landing.steps": "Getting started",
        "landing.step1": "Turn on Expose Public Match Data in Dota 2",
        "landing.step2": "Sign in with Steam — your password never reaches us",
        "landing.step3": "Get a review and a goal after every game",
        "landing.public": "Profiles are public by default. You can hide yours in your account.",
        "landing.beta.closed": "The beta is invite-only for now: without an invitation you'll join the waiting list "
                               "after signing in.",
        "landing.beta.open": "Beta seats are limited: if they've run out, you'll join the waiting list after signing in.",
        "landing.foot": "DotaImprove, beta. Match data from OpenDota.",
        "landing.valve": "Not affiliated with Valve. Dota 2 is a trademark of Valve.",
        "landing.terms": "Terms",
        "landing.privacy": "Privacy",
        "who": "Signed in as %s",
        "logout": "Sign out",
        "link.ask": "Link the app “%s” to your account?",
        "link.warn": "Confirm only if you have just started the app yourself and see this same code in it: %s.",
        "link.button": "Link",
        "link.enter": "Code from the app",
        "link.hint": "8 characters, as shown in the app window: XXXX-XXXX.",
        "link.next": "Next",
        "link.login": "Sign in with Steam and link the app",
        "link.notfound": "The code has expired or wasn't found. Click “Sign in with Steam” in the app again — it will "
                         "open this page with a new code.",
        "link.guest": "To link the app, open DotaImprove on your computer and click “Sign in with Steam” in it — it "
                      "will open this page with a code.",
        "link.done": "Done: the app is linked.",
        "link.consent": "One step left: accept the terms in your account, otherwise match reviews won't start.",
        "link.cabinet": "Open your account",
        "nav.home": "Go to the home page",
        "nav.cabinet": "Account",
        "lang.label": "Language",
        "link.title": "Link the client",
        "link.empty": "Enter the code from the app window: 8 characters, XXXX-XXXX.",
        "join.title": "Invitation",
        "login.title": "Sign in",
        "admin.title": "Admin",
        "notfound.h": "Page not found",
        "notfound.text": "The link has expired or the address has a typo.",
        "join.bad": "This invitation wasn't found or has already been used. Ask the person who invited you for a new link.",
        "wait.h": "Importing your matches from OpenDota",
        "wait.text": "The page will refresh automatically.",
        "fail.h": "The match import isn't finished yet",
        "fail.text": "Check that public match history is turned on in Dota 2.",
        "fail.retry": "Retry the import through Steam",
        "login.failed": "Sign-in failed. Please try again.",
        "login.banned": "Sign-in to this account has been blocked by the administrator.",
        "login.cancelled": "Sign-in cancelled.",
        "login.again": "Sign in with Steam",
        "err.source": "The OpenDota data source isn't responding right now.",
        "err.failed": "Couldn't collect the matches.",
        "err.budget": "Today's OpenDota request limit is used up — we'll update tomorrow.",
        "err.retry": " We'll retry on our own.",
    },
}


def tr(lang, key):
    return STRINGS.get(lang, STRINGS["ru"]).get(key) or STRINGS["ru"][key]
