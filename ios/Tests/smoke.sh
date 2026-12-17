#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
cleanup() {
  if [[ -n "${server_pid:-}" ]]; then
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" || true
  fi
  rm -rf "$work"
}
trap cleanup EXIT
export TARGET_BUILD_DIR="$work" UNLOCALIZED_RESOURCES_FOLDER_PATH=Smoke.app PLATFORM_NAME=iphonesimulator
if CONFIGURATION=Release KSTOLU_HOST= ios/build-web.sh >"$work/release.log" 2>&1; then
  echo "Release accepted a missing server"
  exit 1
fi
grep -q KSTOLU_HOST "$work/release.log"
CONFIGURATION=Debug KSTOLU_HOST= ios/build-web.sh
grep -qx 'http://localhost:8080' "$work/Smoke.app/Server.txt"
swiftc -D DEBUG -swift-version 6 ios/KStolu/{WebTransport,WebClient,CookingView}.swift ios/Tests/Smoke.swift -o "$work/smoke"
uv run --locked python -m ios.Tests.server "$work" &
server_pid=$!
for i in {1..100}; do
  if [[ -s "$work/port" ]] && curl -fs "http://127.0.0.1:$(cat "$work/port")/api/health" >/dev/null; then
    "$work/smoke" "$work/Smoke.app/Web" "$(cat "$work/port")"
    exit 0
  fi
  sleep 0.2
done
echo 'Test API did not start'
exit 1
