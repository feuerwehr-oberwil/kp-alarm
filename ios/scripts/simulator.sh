#!/usr/bin/env bash
# The app's tests on an iPhone simulator (macOS with Xcode 26). `node ios/scripts/prepare.mjs` comes first.
# Pictures and logs go to ios/build/simulator.
set -euo pipefail
cd "$(dirname "$0")/.."
out=$PWD/build/simulator; rm -rf "$out"; mkdir -p "$out"
id=$(sed -n 's/^APP_ID = //p' Generated/brand.xcconfig)
phone=${IPHONE:-$(xcrun simctl list devices available -j | node -e '
  const all = Object.entries(JSON.parse(require("fs").readFileSync(0)).devices).filter(([os]) => os.includes("iOS")).flatMap(([, list]) => list)
  console.log(all.filter(({ name }) => name.startsWith("iPhone")).pop().udid)')}
# signed for this machine only: without a signature there is no app group and no keychain
build=(-project Alarm.xcodeproj -scheme App -configuration Debug -destination "id=$phone" -derivedDataPath build/derived CODE_SIGN_IDENTITY=-)
problem() { grep -E "error:|failed|XCTAssert" "$1" | sort -u | head -40; exit 1; }

xcrun simctl boot "$phone" 2>/dev/null || true
xcodebuild "${build[@]}" build-for-testing > "$out/build.log" 2>&1 || problem "$out/build.log"
grep -E "ios/(App|Crew|Notify|Push)/.*warning:" "$out/build.log" | sort -u || true
xcrun simctl bootstatus "$phone" > /dev/null
xcrun simctl install "$phone" build/derived/Build/Products/Debug-iphonesimulator/App.app
xcrun simctl privacy "$phone" grant location-always "$id"
ok=0
TEST_RUNNER_LAB_LOCATION=1 xcodebuild "${build[@]}" -resultBundlePath "$out/result.xcresult" test-without-building > "$out/test.log" 2>&1 || ok=$?
# when iOS started the closed app («Creating a user notification center») and when it took the button («Getting delivered …»)
xcrun simctl spawn "$phone" log show --last 6m --style compact --predicate 'process == "App" AND subsystem == "com.apple.UserNotifications"' > "$out/notices.log" 2>&1 || true
grep -E "Test Case.*(passed|failed)" "$out/test.log" || true
xcrun xcresulttool export attachments --path "$out/result.xcresult" --output-path "$out/pictures" > /dev/null || true
rm -rf "$out/result.xcresult"
[ "$ok" = 0 ] || problem "$out/test.log"
