#!/usr/bin/env python3
"""Checks the built iPhone app before anybody uploads it.

    python3 ios/scripts/check_release.py App.ipa | App.xcarchive

It reads the built files, not the sources: what Xcode merges and what slips into the bundle shows only there. Only
App.ipa carries the signature of the store: Xcode signs an archive for development first."""

import json
import plistlib
import re
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRAND = json.loads((ROOT / "brand.json").read_text())
APP = BRAND["appId"]
GROUP = f"group.{APP}"
NOTIFY = "PlugIns/Notify.appex"
LANGUAGES = ("de", "en", "fr", "it")
# Every permission the app may ask for, besides notices. The words are in ios/App/InfoPlist.xcstrings.
ASKED = {"NSCameraUsageDescription", "NSLocationAlwaysAndWhenInUseUsageDescription", "NSLocationWhenInUseUsageDescription"}
# What a library or a merge must not bring in: each needs an answer in App Store Connect first.
FORBIDDEN = {"NSAppTransportSecurity", "UIFileSharingEnabled", "NSSupportsLiveActivities"}
# The station asks how the phone is, and once a day the phone says it by itself (App/AppDelegate.swift).
BACKGROUND = {"fetch", "remote-notification"}
# What Firebase needs to start and to give a push token.
FIREBASE = {"API_KEY": r"A[\w-]{38}", "GCM_SENDER_ID": r"\d+", "GOOGLE_APP_ID": r"1:\d+:ios:[0-9a-f]+", "PROJECT_ID": r".+"}
PUSH, TIME_SENSITIVE, CRITICAL, GROUPS = (
    "aps-environment",
    "com.apple.developer.usernotifications.time-sensitive",
    "com.apple.developer.usernotifications.critical-alerts",
    "com.apple.security.application-groups",
)
Files = dict[str, bytes]
Allowed = Callable[[str], dict | None]

problems: list[str] = []


def expect(ok: object, problem: str) -> None:
    if not ok:
        problems.append(problem)


def bundle(path: Path) -> Files:
    """Every file of App.app by its path inside it."""
    if path.suffix == ".ipa":
        inside = "Payload/App.app/"
        with zipfile.ZipFile(path) as z:
            return {n.removeprefix(inside): z.read(n) for n in z.namelist() if n.startswith(inside) and not n.endswith("/")}
    app = path / "Products/Applications/App.app"
    return {str(f.relative_to(app)): f.read_bytes() for f in app.rglob("*") if f.is_file()}


def check_plists(files: Files) -> str:
    app, notify = plistlib.loads(files["Info.plist"]), plistlib.loads(files.get(f"{NOTIFY}/Info.plist", plistlib.dumps({})))
    version, build = app["CFBundleShortVersionString"], app["CFBundleVersion"]
    expect(app["CFBundleIdentifier"] == APP, f"the app is {app['CFBundleIdentifier']}, not {APP}")
    expect(app["CFBundleDisplayName"] == BRAND["name"], "the app has another name than brand.json")
    expect(app.get("StationKind") == BRAND["repo"], "the app looks for another server than brand.json says")
    expect(re.fullmatch(r"\d+\.\d+\.\d+", version) and build.isdigit(), f"version {version} ({build}): three numbers and one build number")
    asked = {key for key in app if key.endswith("UsageDescription")}
    expect(asked == ASKED, f"permission texts: {', '.join(sorted(asked ^ ASKED))} is new or missing")
    # the personal link from the browser (App/Station/StationPlugin.swift · OpenLink), and no other way in
    schemes = [scheme for kind in app.get("CFBundleURLTypes", []) for scheme in kind.get("CFBundleURLSchemes", [])]
    expect(schemes == [APP], f"the app opens links of {', '.join(schemes) or 'no kind'}, not only {APP}")
    expect(not FORBIDDEN & app.keys(), f"Info.plist has {', '.join(sorted(FORBIDDEN & app.keys()))}")
    expect(set(app.get("UIBackgroundModes", [])) == BACKGROUND, f"UIBackgroundModes is not {', '.join(sorted(BACKGROUND))}")
    expect(app.get("BGTaskSchedulerPermittedIdentifiers") == [f"{APP}.daily"], "the daily check has another name than the app's code gives it")
    expect(app.get("ITSAppUsesNonExemptEncryption") is False, "Info.plist does not answer the question about encryption")
    expect(app.get("FirebaseAppDelegateProxyEnabled") is False and app.get("FirebaseMessagingAutoInitEnabled") is False, "Firebase would start by itself")
    for language in LANGUAGES:
        words = plistlib.loads(files.get(f"{language}.lproj/InfoPlist.strings", plistlib.dumps({})))
        expect(ASKED <= words.keys(), f"permission texts are missing in {language}")
    expect("PrivacyInfo.xcprivacy" in files, "no privacy manifest in the app")

    parts = {name.split("/")[1] for name in files if name.startswith("PlugIns/")}
    expect(parts == {"Notify.appex"}, f"extensions: {', '.join(sorted(parts)) or 'none'}, and not the one for notices alone")
    expect(notify.get("CFBundleIdentifier") == f"{APP}.notify", f"the extension is {notify.get('CFBundleIdentifier')}")
    expect((notify.get("CFBundleShortVersionString"), notify.get("CFBundleVersion")) == (version, build), "the extension has another version than the app")
    expect(notify.get("CriticalAlerts") == app.get("CriticalAlerts"), "the extension has another CRITICAL_ALERTS than the app")
    expect(b"LAB_STATION" not in files.get("App", b""), "the parts for the tests are in the app")
    return f"{version} ({build})"


def check_web(files: Files) -> None:
    web = {name.removeprefix("public/"): data for name, data in files.items() if name.startswith("public/")}
    expect(b'http-equiv="Content-Security-Policy"' in web.get("index.html", b""), "no page inside, or one without its policy")
    expect(not [n for n in web if n.endswith((".map", ".gz", ".br"))], "source maps or compressed twins inside")
    expect(b"react" in web.get("licenses.txt", b""), "the list of licences is missing")
    config = json.loads(files["capacitor.config.json"])
    expect("server" not in config, "capacitor.config.json names a server")
    expect(config.get("ios", {}).get("loggingBehavior") == "none", "the web view logs")


def written(files: Files) -> Allowed:
    """What the app ("") and the extension say their signature allows; None = not signed. ⚠️ It only reads: whether the
    signature is a real one, `signature` says."""

    def allowed(folder: str) -> dict | None:
        info = plistlib.loads(files.get(f"{folder}/Info.plist".lstrip("/"), plistlib.dumps({})))
        program = files.get(f"{folder}/{info.get('CFBundleExecutable')}".lstrip("/"), b"")
        at = program.find(b"\xfa\xde\x71\x71")
        return None if at < 0 else plistlib.loads(program[at + 8 : at + int.from_bytes(program[at + 4 : at + 8], "big")])

    return allowed


def signature(path: Path, upload: bool) -> tuple[str, Allowed | None]:
    """Apple's own check of the signature and what it allows. Only a Mac can do it: anywhere else «not checked»."""
    if sys.platform != "darwin":
        return "NOT CHECKED, only a Mac can", None
    with tempfile.TemporaryDirectory() as folder:
        app = path / "Products/Applications/App.app"
        if upload:
            subprocess.run(["ditto", "-x", "-k", path, folder], check=True)
            app = Path(folder) / "Payload/App.app"
        said = {}
        for name in ("", NOTIFY):
            out = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", app / name], capture_output=True).stdout
            said[name] = plistlib.loads(out) if out.strip() else None
        if not upload and said[""] is None:
            return "none, a test build", said.get
        good = subprocess.run(["codesign", "--verify", "--deep", "--strict", app], capture_output=True, text=True)
        expect(good.returncode == 0, f"the signature is broken: {good.stderr.strip()}")
        return "checked by codesign", said.get


def check_alarm(files: Files, upload: bool, allowed: Allowed | None = None) -> str:
    """What makes the phone ring. An archive can be unsigned and without the Firebase file; what goes to the store cannot."""
    allowed = allowed or written(files)
    level = plistlib.loads(files["Info.plist"]).get("CriticalAlerts", "")
    expect(level in ("", "-critical"), f"CRITICAL_ALERTS is {level}, neither empty nor -critical")
    tones = {f.name: f.read_bytes() for f in (ROOT / "sounds").glob("*.wav")}
    wrong = [name for name, sound in tones.items() if files.get(name) != sound]
    expect(tones and not wrong, f"alarm sounds are missing or not those of /sounds: {', '.join(sorted(wrong))}")

    firebase = files.get("GoogleService-Info.plist")
    if firebase:
        said = plistlib.loads(firebase)
        expect(said.get("BUNDLE_ID") == APP, f"GoogleService-Info.plist is not for {APP}")
        # only the names: the values stay out of the log
        bad = [key for key, form in FIREBASE.items() if not re.fullmatch(form, str(said.get(key, "")))]
        expect(not bad, f"GoogleService-Info.plist: {', '.join(bad)} is missing or no real value")
    elif upload:
        expect(False, "the Firebase file GoogleService-Info.plist is missing: no phone would ring")

    app = allowed("")
    if app is None:
        expect(not upload, "the app has no signed entitlements")
    else:
        expect(app.get(PUSH) == "production" or (not upload and PUSH in app), f"the signature has no push for the store ({PUSH})")
        expect(app.get(TIME_SENSITIVE) is True, "the signature has no time-sensitive notices")
        expect((app.get(CRITICAL) is True) == (level == "-critical"), f"critical alerts in the signature do not fit CRITICAL_ALERTS «{level}»")
        expect(GROUP in app.get(GROUPS, []), f"the app's signature lacks {GROUP}")
        expect(GROUP in (allowed(NOTIFY) or {}).get(GROUPS, []), f"the extension's signature lacks {GROUP}")
    return f"{'critical' if level else 'time-sensitive'}, {'with Firebase' if firebase else 'WITHOUT the Firebase file, so no push'}"


def main() -> None:
    path = Path(sys.argv[1])
    if not path.exists():
        sys.exit(f"{path} is missing")
    files, upload = bundle(path), path.suffix == ".ipa"
    version = check_plists(files)
    check_web(files)
    signed, allowed = signature(path, upload)
    alarm = check_alarm(files, upload, allowed)
    if upload:
        profile = files.get("embedded.mobileprovision", b"")
        expect(re.search(rb"get-task-allow</key>\s*<false/>", profile), "not signed for the store")
        expect(not re.search(rb"<key>Provision(edDevices|sAllDevices)</key>", profile), "signed for chosen devices, not for the store")

    for problem in problems:
        print(f"✗ {problem}")
    if problems:
        sys.exit(1)
    print(f"  alarm: {alarm}\n  signature: {signed}")
    print(f"✓ {version} · {path.name} · {sum(map(len, files.values())) / 1e6:.1f} MB unpacked")
    if not upload:
        print("  not for the upload")
    elif allowed is None:
        print("  not ready for the upload: check it on the Mac that signed it")


if __name__ == "__main__":
    main()
