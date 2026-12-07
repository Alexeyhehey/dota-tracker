#!/bin/sh
# Стартовая команда сайта на alwaysdata, когда SSH недоступен: файл кладётся в домашний каталог по WebDAV.
# Держит ~/dota-tracker на ревизии из ~/dotaimprove-ref и запускает deploy/alwaysdata-start.sh.
# Обновление сервера: записать новый полный хэш в ~/dotaimprove-ref. Скрипт заметит его за полминуты и остановит
# сервер; площадка поднимет его следующим запросом уже на новой ревизии.
set -eu

REPO="https://github.com/Alexeyhehey/dota-tracker.git"
DIR="$HOME/dota-tracker"
REF_FILE="$HOME/dotaimprove-ref"

ref() { tr -d '[:space:]' < "$REF_FILE" 2>/dev/null || true; }

REF="$(ref)"
[ "${#REF}" -eq 40 ] || { echo "в $REF_FILE нет полного хэша ревизии" >&2; exit 1; }
if [ ! -d "$DIR/.git" ]; then
    git clone --quiet "$REPO" "$DIR"
fi
cd "$DIR"
if [ "$(git rev-parse HEAD)" != "$REF" ]; then
    git fetch --quiet origin
    git checkout --quiet --detach "$REF"
fi

sh deploy/alwaysdata-start.sh "$@" &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null || true' TERM INT HUP
while kill -0 "$SERVER" 2>/dev/null; do
    sleep 20
    NEW="$(ref)"
    if [ "${#NEW}" -eq 40 ] && [ "$NEW" != "$REF" ]; then  # недописанный или пустой файл не считается
        echo "новая ревизия $NEW: останавливаю сервер"
        kill "$SERVER" 2>/dev/null || true
        break
    fi
done
wait "$SERVER" || true
