"""Разбор каток моделью на ПК Алекса. Запуск через DotaTrackerAI, лог в .cache/local_ai.log.

Разборы — личные данные: пишутся только в локальный docs/data, в открытый репозиторий не публикуются.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, ".cache", "local_ai.log")
NAMES = ("ai.json", "ai_inputs.json")


def generate(data, limit="10", timeout=900):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DOTA_DATA": str(data)}
    result = publish.run(ROOT, [sys.executable, "tracker/ai.py", "--limit", limit], timeout, env=env)
    return publish.summary(publish.checked(result, "ai"), result.stderr)


def main():
    if not (os.environ.get("GROQ_API_KEY") or os.environ.get("GEMINI_API_KEY")):
        return
    try:
        output, changed = publish.update_private(ROOT, generate, NAMES)
        output = "; ".join([output, "локально обновлены: " + (", ".join(changed) or "ничего")])
    except Exception as exc:  # задача запускается без консоли
        output = "ошибка: %s" % exc
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as file:
        file.write(time.strftime("%Y-%m-%d %H:%M ") + output[-1500:] + "\n")
    if os.path.getsize(LOG) > 200_000:
        with open(LOG, encoding="utf-8") as file:
            tail = file.read()[-50_000:]
        with open(LOG, "w", encoding="utf-8") as file:
            file.write(tail)


if __name__ == "__main__":
    main()
