#!/bin/sh
# Команда сайта типа «User program» на alwaysdata: python -m server за HTTPS-прокси площадки.
# Адрес и порт площадка передаёт в $IP и $PORT (или аргументами: alwaysdata-start.sh <ip> <порт>).
# Внешний адрес берётся из tools/beta.json, чтобы сервер и сборка клиента не расходились.
set -eu
cd "$(dirname "$0")/.."
export PYTHON_VERSION="${PYTHON_VERSION:-3.13}"
export DT_HOST="${1:-${DT_HOST:-${IP:-::}}}"
export DT_PORT="${2:-${DT_PORT:-${PORT:?нет порта: задайте PORT или передайте адрес и порт аргументами}}}"
export DT_BASE_URL="${DT_BASE_URL:-$(python -c 'import json; print(json.load(open("tools/beta.json"))["server"])')}"
export DT_DB="${DT_DB:-$HOME/dota-data/dota.db}"
export DT_DATA="${DT_DATA:-$HOME/dota-data/players}"
export DT_TRUST_PROXY="${DT_TRUST_PROXY:-1}"  # площадка всегда за своим HTTPS-прокси: адрес клиента в X-Real-IP (прокси его перезаписывает)
mkdir -p "$(dirname "$DT_DB")" "$DT_DATA"
exec python -m server
