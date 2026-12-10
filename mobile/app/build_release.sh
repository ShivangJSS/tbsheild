#!/bin/bash
# Builds the lab app for handing out: signed with the release key, with the Dart code's names scrambled.
# Needs android/key.properties (not in Git), which points to the release key store. It stops if that file is missing,
# so an app signed with the debug key is never handed out by mistake.
#   ./build_release.sh                      staging server (default)
#   API_BASE=https://.../api/v1 BUILD_LABEL="Production 1.3.0" ./build_release.sh
set -eu
cd "$(dirname "$0")"
[ -f android/key.properties ] || { echo "STOPPED: android/key.properties is missing. See docs/lab-app-security.md, 'Release key'."; exit 1; }
API_BASE=${API_BASE:-https://istage.indevconsultancy.com/tbshield/api/v1}
case "$API_BASE" in https://*) ;; *) echo "STOPPED: API_BASE must start with https://"; exit 1;; esac
mkdir -p build/symbols
flutter build apk --release --obfuscate --split-debug-info=build/symbols --dart-define=API_BASE="$API_BASE" --dart-define=BUILD_LABEL="${BUILD_LABEL:-Staging build 1.3.1}"
APK=build/app/outputs/flutter-apk/app-release.apk
echo "Built: $APK ($(du -h "$APK" | cut -f1))"
echo "Keep build/symbols for this version: it is needed to read a crash report."
