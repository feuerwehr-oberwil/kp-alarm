#!/usr/bin/env bash
# The Release build for real iPhones, checked. Without TEAM (the ten characters of the Apple team) it is not signed and
# only proves that it builds. With TEAM it also makes ios/build/release/App.ipa. Nothing is uploaded (README).
set -euo pipefail
cd "$(dirname "$0")/.."
signing=(CODE_SIGNING_ALLOWED=NO)
if [ -n "${TEAM:-}" ]; then
  [ -z "$(git status --porcelain)" ] || { echo 'Commit first: a store version needs its source.' >&2; exit 1; }
  signing=(DEVELOPMENT_TEAM="$TEAM" -allowProvisioningUpdates)
fi
node scripts/prepare.mjs
rm -rf build/App.xcarchive build/release
xcodebuild archive -quiet -project Alarm.xcodeproj -scheme App -destination 'generic/platform=iOS' -archivePath build/App.xcarchive "${signing[@]}"
python3 scripts/check_release.py build/App.xcarchive
[ -n "${TEAM:-}" ] || exit 0
xcodebuild -exportArchive -archivePath build/App.xcarchive -exportPath build/release -exportOptionsPlist Config/ExportOptions.plist -allowProvisioningUpdates
python3 scripts/check_release.py build/release/App.ipa
