"""Голоса Алекса за вариант разбора: issue «vote <match_id> <A|B|=>» в репозитории → docs/data/votes.json.
Считаются только issue владельца репозитория (репозиторий публичный). Обработанные issue закрываются.
Запуск — в GitHub Actions (нужен GITHUB_TOKEN)."""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collect import DATA, load, save  # noqa: E402

REPO = os.environ.get("REPO") or "Alexeyhehey/dota-tracker"
OWNER = REPO.split("/")[0].lower()
TOKEN = os.environ.get("GITHUB_TOKEN")
TITLE = re.compile(r"^vote (\d+) (A|B|=)$")


def api(path, method="GET", data=None):
    req = urllib.request.Request("https://api.github.com/" + path, method=method,
                                 data=json.dumps(data).encode() if data else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "User-Agent": "dota-tracker",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main():
    if not TOKEN:
        print("votes: нет GITHUB_TOKEN — пропускаю")
        return
    path = os.path.join(DATA, "votes.json")
    v = load(path, {"votes": {}})
    for it in api("repos/%s/issues?state=open&per_page=100" % REPO):
        m = TITLE.match(it["title"].strip())
        if "pull_request" in it or not m or it["user"]["login"].lower() != OWNER:
            continue
        v["votes"][m.group(1)] = m.group(2)
        api("repos/%s/issues/%d" % (REPO, it["number"]), "PATCH", {"state": "closed", "state_reason": "completed"})
        print("голос", m.group(1), m.group(2))
    totals = {"A": 0, "B": 0, "=": 0}
    for x in v["votes"].values():
        totals[x] = totals.get(x, 0) + 1
    v.update({"updated": int(time.time()), "totals": totals})
    save(path, v)


if __name__ == "__main__":
    main()
