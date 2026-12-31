# iPhone app

One app that rings, with a notification extension. The pages are the web part's (`pnpm build:ios`); everything that must
work with the app closed is Swift.

| Folder | Holds |
| --- | --- |
| `Crew/` | The rules of an alarm: does this push ring, what waits for the station, what the phone keeps. In the app and in the extension |
| `Notify/` | The extension. Every push passes here before iOS shows it: it opens the text with the phone's key and gives it its tone |
| `App/` | The app. `Station/` asks the station for the page and holds the session, `Crew*.swift` is the phone's part (`web/src/lib/native/crewPhone.ts`) |
| `Push/` | The push token from Firebase, the only place that knows Google |
| `Checks/` | Tests of `Crew/` and `App/Station/` on Linux |
| `AppTests/`, `UITests/` | Tests on the simulator. `App/Lab.swift` stands in for a station there; a Release build has none of it |

The name, the app ID and the kind of server come from `brand.json`, the sounds from `sounds/`.

## Commands

| Command | Where | What it does |
| --- | --- | --- |
| `just ios-ci` | anywhere | the checks that need no Mac; Swift from Docker where there is none |
| `node ios/scripts/prepare.mjs` | anywhere | web code, name and sounds into `ios/Generated/`. ⚠️ Before each build in Xcode, and before the project is opened |
| `ios/scripts/simulator.sh` | Mac | the tests on a simulator, with pictures of each step |
| `ios/scripts/archive.sh` | Mac | the Release build with its check. `TEAM=…` signs it and makes `App.ipa`; nothing is uploaded |
| `node ios/scripts/icon.mjs` | anywhere | the app icon out of `web/icons/icon.svg` |

GitHub runs the two Mac scripts for a pull request that touches the app, the web part, the sounds or `push/`.

## Rules

- In doubt it rings: a key that is missing, a text that does not open or a clock nobody knows never make an alarm quiet.
  Such a push changes nothing that the phone keeps. Only `ended` and `check` are silent by their kind alone.
- `r` in the push alone says whether it is a new ring, `rev` alone which words are the newest. It counts calls in tens: 1, 11, 21 … starts a call, the
  numbers behind it repeat it for somebody who did not look yet. Without `r` it rings. An
  `update` rings only where nothing rang. `push/cases.json` has the cases, the same for Android.
- The phone reports what it did (one receipt per words and ring), and an answer waits on the phone until the station has it.
- The phone says how it is by itself: when the station asks (`check`, a silent push) and about once a day (`CrewDaily`). Both need
  the two background modes of `Config/App-Info.plist`; the release check allows no other.
- Everything belongs to one sign-in, with its own device ID and key. What still runs for an older one finds nothing.
- The session goes to `/api/crew/…` of the one chosen station. Only the station's 401 with the
  code `signed_out` ends it, twice said; after `session_unknown` the phone keeps everything and rings on.
- The area is checked on the phone. The station hears only «available» or «away»; no position is kept, logged or sent.
- «In der App anmelden» in the browser opens the app with `<app ID>://join?link=…`. The link only opens the door; the member signs in there.
- Alarms that the member switched off ring again by themselves after two weeks at the latest (`CrewBox.Setup.off`).
- No `print` and no log of tokens, keys, links or positions.

## A version for the store

1. Apple: the app ID of `brand.json` with Push Notifications, Time Sensitive Notifications and an App Group
   `group.<app ID>`; a second ID `<app ID>.notify` with the same group.
2. Firebase: an iOS app with that ID and Apple's push key. Its `GoogleService-Info.plist` goes to `ios/`; it is not
   committed. Without it the app builds and says that this phone does not ring.
3. `MARKETING_VERSION` and `CURRENT_PROJECT_VERSION` in `Config/base.xcconfig`.
4. `TEAM=<ten characters> ios/scripts/archive.sh`, then upload `ios/build/release/App.ipa` with Transporter.

**Critical alerts** sound with the ring switch on silent. Only Apple can allow them, and the app works without: it then
rings only with the ring switch on. With Apple's permission: `CRITICAL_ALERTS = -critical` in `Config/base.xcconfig`.

**«Einsatz öffnen»** opens the program with the scheme `kpfront://`, without any data, and the server's `EINSATZ_URL`
in the browser when no app takes it.
