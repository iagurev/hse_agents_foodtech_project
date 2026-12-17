#!/bin/bash
set -euo pipefail
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")/.."
wifi=$(networksetup -listallhardwareports | awk '/^Hardware Port: Wi-Fi$/ {getline; print $2}')
address=$(ipconfig getifaddr "${wifi:-en0}" || true)
if ! [[ "$address" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]]; then
    echo 'Подключите Mac и телефон к одной частной сети Wi-Fi.'
    exit 1
fi
echo "На Android нажмите «Сменить сервер» и введите http://$address:8081"
echo 'Используйте только доверенную сеть и тестовые данные. Для остановки нажмите Ctrl+C.'
if [[ "${1:-}" == --address-only ]]; then exit 0; fi
if ! command -v uv >/dev/null; then
    echo 'Установите uv с https://docs.astral.sh/uv/ и повторите запуск.'
    exit 1
fi
export WEB_HOST="$address" WEB_PORT=8081 DATABASE_PATH=../hse_agents_runtime/android-preview.sqlite
export OPENROUTER_API_KEY='' LANGFUSE_ENABLED=false
uv run --locked python -m app.catalog.check
exec uv run --locked meal-app
