"""Голоса владельца: vote ID A|B|= ПАРА. Сбор и закрытие разделены публикацией Git."""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai import open_authorized, pair_id  # noqa: E402
from collect import DATA, load, save  # noqa: E402

REPO = os.environ.get("REPO") or "Alexeyhehey/dota-tracker"
OWNER = REPO.split("/")[0].lower()
TOKEN = os.environ.get("GITHUB_TOKEN")
TITLE = re.compile(r"^vote ([0-9]+) (A|B|=) ([0-9a-f]{20})$")


def api(path, method="GET", data=None):
    req = urllib.request.Request("https://api.github.com/" + path, method=method,
                                 data=json.dumps(data).encode() if data else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "User-Agent": "dota-tracker",
                                          "Accept": "application/vnd.github+json"})
    with open_authorized(req, 30) as r:
        return json.load(r)


def open_votes():
    base = "repos/%s/issues?state=open&per_page=100" % REPO
    page = 1
    while True:
        issues = api(base + "&page=%d" % page)
        for issue in issues:
            title = TITLE.fullmatch(issue["title"].strip())
            if title and "pull_request" not in issue and (issue.get("user") or {}).get("login", "").lower() == OWNER:
                mid, value, pair = title.groups()
                yield mid, value, pair, issue["number"]
        if len(issues) < 100:
            return
        page += 1


def collect_votes(path, data, matches, votes):
    recorded = data.setdefault("votes", {})
    before = dict(recorded)
    for mid, value, pair, number in votes:
        if pair_id(matches.get(mid) or {}) != pair:
            continue
        previous = recorded.get(mid)
        if isinstance(previous, dict) and previous.get("pair") == pair and previous["issue"] >= number:
            continue
        recorded[mid] = {"value": value, "pair": pair, "issue": number}

    totals = {key: 0 for key in ("A", "B", "=")}
    for mid, vote in recorded.items():
        if isinstance(vote, dict) and vote["pair"] == pair_id(matches.get(mid) or {}):
            totals[vote["value"]] += 1
    if recorded != before or totals != data.get("totals"):
        data.update({"updated": int(time.time()), "totals": totals})
        save(path, data)


def close_published(data, votes):
    recorded = data.get("votes", {})
    for mid, value, pair, number in votes:
        latest = recorded.get(mid)
        if (isinstance(latest, dict) and latest.get("pair") == pair
                and (latest["issue"] > number or (latest["issue"] == number and latest["value"] == value))):
            api("repos/%s/issues/%d" % (REPO, number), "PATCH", {"state": "closed", "state_reason": "completed"})


def main():
    if not TOKEN:
        print("votes: нет GITHUB_TOKEN — пропускаю")
        return
    path = os.path.join(DATA, "votes.json")
    data = load(path, {"votes": {}})
    # Прочитать все страницы до изменения состояния issue, иначе выдача сдвинется при закрытии.
    votes = list(open_votes())
    if sys.argv[1:] == ["--close-published"]:
        close_published(data, votes)
    else:
        matches = load(os.path.join(DATA, "ai.json"), {}).get("matches", {})
        collect_votes(path, data, matches, votes)


if __name__ == "__main__":
    main()
