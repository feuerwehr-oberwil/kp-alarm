# The Android app

One app, one variant. It holds the page of `web/` and a native part that rings: also when the app is closed, when
the phone is locked, and after a restart before the first unlock (not on Xiaomi, see the end).

| Folder | Holds |
| --- | --- |
| `app/src/main/kotlin/crew/phone/` | the native part, one file per job (each starts with what it does) |
| `app/src/debug/` | an alarm from `adb`, without Firebase (below) |
| `capacitor-android/` | Capacitor from Maven, under the name its plugins look for |
| `scripts/icons.mjs` | writes the icons from `web/icons/icon.svg`; run it when the drawing changes |
| `scripts/check-release.py` | checks the built release |

Name, app id and repository name come from `brand.json`, the sounds from `sounds/`, the plugins' code from
`web/node_modules`. There is no `cap sync`: `src/main/assets/capacitor.plugins.json` lists the plugins.

## When it rings

`r` in the push alone says whether it is a new ring, `rev` alone which words are the newest. It counts calls in tens:
1, 11, 21 … starts a call, the numbers behind it repeat it for somebody who did not look yet. Without `r` it rings.
`push/cases.json` has the cases; both phones run them in their tests, and `push/push_vector.json` is the encrypted push that
the server and both phones agree on (`node push/make.mjs` writes it).

The ring raises a low alarm volume and puts it back at its end. From Android 17 on only a page on the screen or a running ring service
may do that, and any other try ends without an error. So the service does both itself. After Android ended the app, the service comes once more for the volume
alone, or else the next look at the app puts it back. A notice that rings without the service plays at the member's own volume there.

Once a day, after a restart, after an update and when the server asks (`check`), the phone tells the server whether it would ring.

## Build

Needs JDK 21 and the Android SDK (platform 36), as `JAVA_HOME` and `ANDROID_HOME`. Without them `just ci` skips this part and says so.

```bash
just android-ci                    # tests and lint; part of `just ci`
just android-debug                 # the pages and a debug APK
just android-release               # the pages, a signed bundle and APK, then the release check
```

**Firebase.** Pushes need a `google-services.json` in `android/app/` (never committed). Without it the app builds and
runs, but it never rings; the release check then refuses it, unless you say `just android-release --without-firebase`.

**Upload key.** `ANDROID_UPLOAD_KEY` names a properties file with `storeFile`, `storePassword`, `keyAlias` and
`keyPassword`; without the variable it is `~/.config/<repository>-android/keystore.properties`. Without a key Gradle writes an unsigned
APK, and the check stops.

**Version.** `versionName` and `versionCode` stand in `app/build.gradle`. Google Play takes each `versionCode` once.

**R8** shrinks the code of the release, not its resources: the sounds are named only as text. Classes found by name are kept in
`app/proguard-rules.pro`. A crash report is readable with the mapping file inside the bundle.

## What it asks for, and why

| Permission | Reason |
| --- | --- |
| `INTERNET`, `ACCESS_NETWORK_STATE` | the station's server; an answer given without network goes out when it is back |
| `CAMERA` | the QR code of an invitation, asked at the scan |
| `POST_NOTIFICATIONS` | the alarm |
| `USE_FULL_SCREEN_INTENT` | the alarm over the lock screen |
| `SCHEDULE_EXACT_ALARM` | Android then lets a closed app start the ring at once |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_SYSTEM_EXEMPTED` | the ring: up to three times a minute, with a pause between, until somebody answers |
| `WAKE_LOCK`, `VIBRATE` | the ring |
| `ACCESS_NOTIFICATION_POLICY` | the ring through «Do not disturb», when the member allows it |
| `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` | no delay on a phone that lies still at night |
| `RECEIVE_BOOT_COMPLETED` | after a restart the areas of «Im Dorf» are gone, and the station hears how the phone is |
| `ACCESS_COARSE_LOCATION`, `ACCESS_FINE_LOCATION`, `ACCESS_BACKGROUND_LOCATION` | «Im Dorf»: in or out of the member's area. Off by default; the position never leaves the phone |

The release check knows the same list and refuses anything a library adds.

## To the fire service's incident app

«Einsatz öffnen» (`openEinsatz` in `CrewPhone.kt`) opens KP Front (`ch.kpfront.app`) when it is on the phone, else the https address the
server gave. It hands over nothing: no incident, no sign-in.

## Trying it without Firebase

Debug builds take a push from `adb`; the head of `app/src/debug/kotlin/crew/phone/CrewTrial.kt` lists the extras.

```bash
adb shell am broadcast -n ch.kpalarm.app/crew.phone.CrewTrial --es title 'Brand mittel' --es delay 10
```

They also take a server on your own machine as the station: `adb reverse tcp:8100 tcp:8100`, then the address `http://localhost:8100`.

## What only a real phone shows

Loudness, «Do not disturb» of the makers, delivery through Google after hours of rest, battery apps of Samsung and Xiaomi, and the
border of an area: Android watches a circle 150 m wider than the area and wakes the app only there.

No app can read whether it stands on Samsung's list «Apps nie automatisch in Stand-by» or has Xiaomi's «Autostart». The set-up opens those pages
(`Maker.kt`), and its test alarm on the locked phone is the proof.

Xiaomi differs in two ways, and the app can change neither. Between a restart and the first unlock no push reaches it, also with
«Autostart» on, so nothing rings there. And an updated app does not start by itself: its next push or round tells the station the new build.
