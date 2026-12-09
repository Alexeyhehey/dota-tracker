"""«Сообщить о проблеме» из окна клиента: адрес формы и, по галке игрока, файл с журналом оверлея за 15 минут.

Ничего не отправляется само: форма открывается в браузере, журнал сохраняется в profile/reports и (если короткий)
кладётся в буфер обмена — игрок сам решает, прикладывать ли его. Снимков экрана нет. Из журнала убираются путь
домашней папки и имя пользователя Windows."""
import json
import os
import platform
import time
import urllib.parse

if __package__:
    from . import overlay_trace
else:
    import overlay_trace

# Пока у сайта нет своей формы — задачи открытого репозитория с шаблоном .github/ISSUE_TEMPLATE/client-problem.md.
ISSUES_URL = "https://github.com/Alexeyhehey/dota-tracker/issues/new"
TEMPLATE = "client-problem.md"
MINUTES = 15
CLIPBOARD_MAX = 60000  # поле задачи GitHub — до 65 536 знаков; длиннее — только файлом


def issue_url(version):
    return ISSUES_URL + "?" + urllib.parse.urlencode({"template": TEMPLATE, "title": "[%s] " % version})


def redact(text, home=None, user=None):
    """Путь домашней папки -> ~, имя пользователя Windows -> <user> (в любом написании слэшей и в JSON)."""
    home = os.path.expanduser("~") if home is None else home
    user = os.environ.get("USERNAME", "") if user is None else user
    if home and len(home) > 3:
        for variant in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
            text = text.replace(variant, "~")
            text = text.replace(variant.lower(), "~")
    if user and len(user) >= 3:
        text = text.replace(user, "<user>")
    return text


def recent_trace(path, minutes=MINUTES, now=None):
    """События журнала оверлея за последние minutes минут (с прошлым файлом .1), строками JSON."""
    now = time.time() if now is None else now
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - minutes * 60))
    return [json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in overlay_trace.read(path, since)]


def write_report(folder, version, trace_path, now=None):
    """Файл для формы: шапка (версия клиента, Windows) и журнал за 15 минут. (путь, текст, число событий)."""
    now = time.time() if now is None else now
    lines = recent_trace(trace_path, now=now)
    head = ["DotaImprove %s" % version,
            "Windows %s · Python %s" % (platform.release(), platform.python_version()),
            "Создан %s · overlay-trace за %d мин, событий: %d" % (  # i18n-ok: файл для разработчика
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), MINUTES, len(lines)),
            ""]
    text = redact("\n".join(head + lines) + "\n")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "dotaimprove-%s-%s.txt" % (version, time.strftime("%Y%m%d-%H%M%S",
                                                                                   time.localtime(now))))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path, text, len(lines)


def show_file(path):
    """Проводник с выделенным файлом: его остаётся перетащить в форму. Не вышло — тихо."""
    if os.name != "nt":
        return
    try:
        import subprocess
        subprocess.Popen('explorer /select,"%s"' % path, close_fds=True)
    except OSError:
        pass
