#!/bin/sh
# Развёртывание без SSH: файл кладётся в домашний каталог аккаунта (WebDAV) и служит командой сайта.
# Держит ~/dota-tracker на ревизии из ~/dotaimprove-ref и запускает сервер.
# Обновление сервера: записать новый полный хэш коммита в ~/dotaimprove-ref и перезапустить сайт.
set -eu
REPO="https://github.com/Alexeyhehey/dota-tracker.git"
DIR="$HOME/dota-tracker"
REF="$(tr -d '[:space:]' < "$HOME/dotaimprove-ref")"
if [ ! -d "$DIR/.git" ]; then
    git clone --quiet "$REPO" "$DIR"
fi
cd "$DIR"
if [ "$(git rev-parse HEAD)" != "$REF" ]; then
    git fetch --quiet origin
    git checkout --quiet --detach "$REF"
fi
exec sh deploy/alwaysdata-start.sh "$@"
