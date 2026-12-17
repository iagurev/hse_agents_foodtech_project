#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")/../frontend"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/share/pnpm:$PATH"

if [[ -n "${KSTOLU_HOST:-}" ]]; then
    if ! [[ "$KSTOLU_HOST" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]{1,5})?$ ]]; then
        echo 'error: KSTOLU_HOST должен содержать только имя хоста и при необходимости порт.' >&2
        exit 1
    fi
    server="https://$KSTOLU_HOST"
elif [[ "$CONFIGURATION" != Debug ]]; then
    echo 'error: Задайте KSTOLU_HOST в ios/Local.xcconfig для сборки Release.' >&2
    exit 1
elif [[ "$PLATFORM_NAME" == iphonesimulator ]]; then
    server="http://localhost:8080"
else
    server="http://$(scutil --get LocalHostName).local:8080"
fi

if ! command -v node >/dev/null || [[ ! -x node_modules/.bin/vite ]]; then
    echo 'error: Нужен Node.js 22+ и pnpm --dir frontend install --frozen-lockfile из корня проекта.' >&2
    exit 1
fi

# Use the exact local, lockfile-installed tools even when Xcode has a minimal PATH.
resources="${TARGET_BUILD_DIR:?}/${UNLOCALIZED_RESOURCES_FOLDER_PATH:?}"
node_modules/.bin/tsc --noEmit
node_modules/.bin/vite build --outDir "$resources/Web" --emptyOutDir
printf '%s\n' "$server" > "$resources/Server.txt"
