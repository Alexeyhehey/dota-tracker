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
        "landing.desc": "История матчей и разбор игры в Dota 2 с рекомендациями для следующего матча.",
        "landing.title": "DotaImprove — разбор матчей Dota 2",
        "landing.h1": "Что улучшить в следующем матче Dota 2?",
        "landing.lead": "Импортируйте матчи из OpenDota и разберите свою игру: где потеряли темп "
                        "и над чем поработать в следующей катке.",
        "landing.login": "Войти через Steam",
        "landing.download": "Скачать для Windows",
        "landing.example": "Разбор матча · условный пример",
        "landing.loss": "Поражение",
        "landing.metric": "Добивания к 10-й минуте",
        "landing.goal": "Цель · 50 крипов",
        "landing.focus": "Фокус на следующую игру",
        "landing.advice": "Потренируйте добивания на линии и сравните результат на 10-й минуте следующего матча.",
        "landing.setup": "Первый запуск",
        "landing.browser": "Разбор в браузере",
        "landing.browser.text": "Включите общедоступную историю матчей в настройках Dota 2. "
                                "Войдите через Steam и дождитесь импорта. Разбор появится в карточке матча.",
        "landing.overlay": "Оверлей по желанию",
        "landing.overlay.text": "Для подсказок в игре установите клиент Windows, привяжите Steam, "
                                "нажмите «Настроить Dota» и перезапустите игру.",
        "landing.data": "Данные матчей — OpenDota",
        "landing.code": "Код проекта",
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
        "landing.desc": "Dota 2 match history and game review with recommendations for your next match.",
        "landing.title": "DotaImprove — Dota 2 match review",
        "landing.h1": "What to improve in your next Dota 2 match?",
        "landing.lead": "Import your matches from OpenDota and review your game: where you lost tempo "
                        "and what to work on in the next one.",
        "landing.login": "Sign in with Steam",
        "landing.download": "Download for Windows",
        "landing.example": "Match review · sample",
        "landing.loss": "Loss",
        "landing.metric": "Last hits by minute 10",
        "landing.goal": "Goal · 50 last hits",
        "landing.focus": "Focus for the next game",
        "landing.advice": "Practice last hitting in lane and compare your result at minute 10 of the next match.",
        "landing.setup": "Getting started",
        "landing.browser": "Review in the browser",
        "landing.browser.text": "Turn on public match history in the Dota 2 settings. "
                                "Sign in with Steam and wait for the import. The review appears on the match page.",
        "landing.overlay": "Optional overlay",
        "landing.overlay.text": "For in-game tips, install the Windows client, link Steam, "
                                "press “Set up Dota” and restart the game.",
        "landing.data": "Match data — OpenDota",
        "landing.code": "Project code",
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
