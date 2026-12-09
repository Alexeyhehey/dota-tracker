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
        "landing.desc": "Бесплатный тренер Dota 2: входишь через Steam, мы берём твои открытые матчи из OpenDota "
                        "и после каждой катки даём разбор и одну цель на следующую игру.",
        "landing.og.alt": "Карточка разбора: Spectre, цель на следующую игру — 50 крипов к 10-й минуте",
        "landing.nav": "Язык и вход",
        "landing.signin": "Войти",
        "landing.h1": "Разбор каждой катки и одна цель на следующую",
        "landing.lead": "Войди через Steam, и матчи подтянутся из OpenDota сами. После каждой катки — разбор "
                        "и одно число, которое стоит побить в следующей игре. На героях позиций 1–3 цель сверяем "
                        "с профи на том же герое.",
        "landing.login": "Войти через Steam",
        "landing.look": "Посмотреть пример разбора",
        "landing.need": "Нужна общедоступная история матчей в настройках Dota 2.",
        "landing.win": "Победа",
        "landing.loss": "Поражение",
        "landing.goaltitle": "Цель на следующую игру",
        "landing.goaltext": "Добей хотя бы {n} крипов к {m}‑й минуте.",
        "landing.inthis": "в этой игре",
        "landing.goalword": "цель, медиана профи",
        "landing.example.note": "Настоящий матч из открытого профиля разработчика.",
        "landing.example.open": "Открыть этот разбор",
        "landing.steps": "Как начать",
        "landing.step1": "Открой историю матчей",
        "landing.step1.text": "Включи общедоступную историю матчей в настройках Dota 2: без неё OpenDota "
                              "не видит твои игры.",
        "landing.step2": "Войди через Steam",
        "landing.step2.text": "Вход идёт на сайте Steam, пароль к нам не попадает. Матчи подтянутся из OpenDota сами.",
        "landing.step3": "Забери цель",
        "landing.step3.text": "После импорта у каждой катки будет разбор и одна цель на следующую игру.",
        "landing.facts": "Коротко",
        "landing.fact1": "Цена",
        "landing.fact1.text": "Бесплатно. Проект в бете.",
        "landing.fact2": "Данные",
        "landing.fact2.text": "Открытые матчи из OpenDota. Для разбора ничего ставить не нужно, он работает в браузере.",
        "landing.fact3": "Профиль",
        "landing.fact3.text": "Открыт по умолчанию, чтобы делиться разбором ссылкой. Скрыть можно в кабинете.",
        "landing.fact4": "Код",
        "landing.fact4.text": "Открыт на GitHub: можно проверить, что сайт и клиент делают с данными.",
        "landing.overlay": "Оверлей в игре, по желанию",
        "landing.overlay.what": "Отдельное окно поверх Dota 2 для Windows: советы по драфту, а на героях "
                                "позиций 1–3 ещё крипы против профи по ходу катки и тайминг ключевого предмета.",
        "landing.overlay.safe": "Данные берёт из официальной интеграции Valve Game State Integration и снимка окна "
                                "игры на драфте. В процесс игры ничего не внедряет и файлы игры не меняет, кроме "
                                "файла настроек интеграции.",
        "landing.overlay.setup": "Бета. Установи клиент, привяжи Steam, нажми «Настроить Dota» и перезапусти игру "
                                 "в режиме «Окно без рамки».",
        "landing.download": "Скачать для Windows",
        "landing.code": "Исходный код",
        "landing.foot": "DotaImprove, бета. Данные матчей — OpenDota.",
        "landing.valve": "Не связан с Valve. Dota 2 — товарный знак Valve.",
        "who": "Вы вошли как %s",
        "logout": "Выйти",
        "link.ask": "Привязать приложение «%s» к вашему аккаунту?",
        "link.warn": "Подтверждайте, только если сами только что запустили приложение и видите в нём этот же код: %s.",
        "link.button": "Привязать",
        "link.enter": "Код из приложения:",
        "link.next": "Дальше",
        "link.login": "Войти через Steam и привязать приложение",
        "link.notfound": "Код не найден или устарел. Запросите новый в приложении.",
        "link.done": "Готово: приложение привязано, окно можно закрыть.",
        "wait.h": "Импортируем матчи из OpenDota",
        "wait.text": "Страница обновится автоматически.",
        "fail.h": "Импорт матчей пока не завершён",
        "fail.text": "Проверьте, что в Dota 2 включена общедоступная история матчей.",
        "fail.retry": "Повторить импорт через Steam",
        "login.failed": "Вход не удался. Попробуйте ещё раз.",
        "err.source": "Источник данных OpenDota сейчас не отвечает.",
        "err.failed": "Не получилось собрать матчи.",
        "err.retry": " Повторим сами.",
    },
    "en": {
        "landing.title": "DotaImprove — Dota 2 match review with one goal for your next game",
        "landing.desc": "A free Dota 2 coach: sign in with Steam, we pull your public matches from OpenDota "
                        "and give you a review and one goal for the next game after every match.",
        "landing.og.alt": "Match review card: Spectre, goal for the next game is 50 last hits by minute 10",
        "landing.nav": "Language and sign in",
        "landing.signin": "Sign in",
        "landing.h1": "One thing to fix in your next Dota 2 game",
        "landing.lead": "Sign in with Steam and we pull your public matches from OpenDota. After every game you "
                        "get a review and a single number to beat next time, not fifty charts. On position 1–3 "
                        "heroes the goal is checked against pros on the same hero.",
        "landing.login": "Sign in with Steam",
        "landing.look": "See a real review",
        "landing.need": "Requires Expose Public Match Data in your Dota 2 settings.",
        "landing.win": "Win",
        "landing.loss": "Loss",
        "landing.goaltitle": "Goal for the next game",
        "landing.goaltext": "Get at least {n} last hits by minute {m}.",
        "landing.inthis": "this game",
        "landing.goalword": "goal, pro median",
        "landing.example.note": "A real match from the developer's public profile.",
        "landing.example.open": "Open this review",
        "landing.steps": "Getting started",
        "landing.step1": "Make your matches public",
        "landing.step1.text": "Turn on Expose Public Match Data in the Dota 2 settings. Without it OpenDota "
                              "can't see your games.",
        "landing.step2": "Sign in with Steam",
        "landing.step2.text": "You sign in on Steam's own site, so your password never reaches us. "
                              "Your matches come in from OpenDota on their own.",
        "landing.step3": "Get your goal",
        "landing.step3.text": "Once the import is done, every game has a review and one goal for the next one.",
        "landing.facts": "The short version",
        "landing.fact1": "Price",
        "landing.fact1.text": "Free. It's a beta.",
        "landing.fact2": "Data",
        "landing.fact2.text": "Public matches from OpenDota. Nothing to install: reviews work in the browser.",
        "landing.fact3": "Profile",
        "landing.fact3.text": "Public by default so you can share a review by link. You can hide it in your account.",
        "landing.fact4": "Code",
        "landing.fact4.text": "Open source on GitHub, so you can check what the site and the client do with your data.",
        "landing.overlay": "Optional in-game overlay",
        "landing.overlay.what": "A separate window on top of Dota 2, Windows only: draft tips, and on position 1–3 "
                                "heroes your last hits against pros as the game goes and the timing of your key item.",
        "landing.overlay.safe": "It reads Valve's official Game State Integration and a screenshot of the game window "
                                "during the draft. Nothing is injected into the game process, and no game files are "
                                "changed apart from the integration config.",
        "landing.overlay.setup": "Beta. Install the client, link Steam, press “Set up Dota” and restart the game "
                                 "in borderless window mode.",
        "landing.download": "Download for Windows",
        "landing.code": "Source code",
        "landing.foot": "DotaImprove, beta. Match data from OpenDota.",
        "landing.valve": "Not affiliated with Valve. Dota 2 is a trademark of Valve.",
        "who": "Signed in as %s",
        "logout": "Sign out",
        "link.ask": "Link the app “%s” to your account?",
        "link.warn": "Confirm only if you have just started the app yourself and see this same code in it: %s.",
        "link.button": "Link",
        "link.enter": "Code from the app:",
        "link.next": "Next",
        "link.login": "Sign in with Steam and link the app",
        "link.notfound": "The code was not found or has expired. Request a new one in the app.",
        "link.done": "Done: the app is linked, you can close this window.",
        "wait.h": "Importing your matches from OpenDota",
        "wait.text": "The page will refresh automatically.",
        "fail.h": "The match import isn't finished yet",
        "fail.text": "Check that public match history is turned on in Dota 2.",
        "fail.retry": "Retry the import through Steam",
        "login.failed": "Sign-in failed. Please try again.",
        "err.source": "The OpenDota data source isn't responding right now.",
        "err.failed": "Couldn't collect the matches.",
        "err.retry": " We'll retry on our own.",
    },
}


def tr(lang, key):
    return STRINGS.get(lang, STRINGS["ru"]).get(key) or STRINGS["ru"][key]
