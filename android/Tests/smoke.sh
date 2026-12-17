#!/usr/bin/env bash
# Run only on an isolated emulator. Never replace an existing installation or forwarding rule.
set -euo pipefail
cd "$(dirname "$0")/../.."
app=ru.kstolu.meals.debug
apk=android/app/build/outputs/apk/debug/app-debug.apk
if [[ ! "${ANDROID_SERIAL:-}" =~ ^emulator-[0-9]+$ || ! -f "$apk" ]]; then
    echo 'Build assembleDebug and set ANDROID_SERIAL to a running test emulator.'
    exit 1
fi
if adb shell pm path "$app" | grep -q 'package:'; then
    echo 'Use a fresh emulator without an existing debug app.'
    exit 1
fi
work=$(mktemp -d)
cleanup() {
    if [[ -n "${forward:-}" ]]; then adb forward --remove "tcp:$forward" || true; fi
    if [[ -n "${installed:-}" ]]; then adb uninstall "$app" >/dev/null || true; fi
    if [[ -n "${reverse:-}" ]]; then adb reverse --remove tcp:8080 || true; fi
    if [[ -n "${server:-}" ]]; then
        kill "$server" 2>/dev/null || true
        wait "$server" || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT
uv run --locked python -m ios.Tests.server "$work" &
server=$!
for i in {1..100}; do
    if [[ -s "$work/port" ]] && curl -fs "http://localhost:$(cat "$work/port")/api/health" >/dev/null; then
        break
    fi
    sleep 0.2
done
adb reverse --no-rebind tcp:8080 "tcp:$(cat "$work/port")"
reverse=1
adb install "$apk"
installed=1
adb shell am start -W -n "$app/ru.kstolu.meals.MainActivity"
pid=$(adb shell pidof -s "$app")
forward=$(adb forward tcp:0 "localabstract:webview_devtools_remote_$pid")
node android/Tests/webview.mjs "$forward"
adb exec-out uiautomator dump /dev/tty > "$work/activity.xml"
grep -q 'Шаг 1 из' "$work/activity.xml"
grep -q 'Порций: 1,5' "$work/activity.xml"
grep -q 'Омлет с шампиньонами' "$work/activity.xml"
adb shell input keyevent BACK
echo 'Android WebView and cooking passed'
