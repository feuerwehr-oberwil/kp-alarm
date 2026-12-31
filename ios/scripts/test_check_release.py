"""What a built iPhone app must have, and what it must not have (check_release.py)."""

import plistlib
import subprocess

import check_release as check
import pytest

GROUP = {check.GROUPS: [check.GROUP]}
PUSH = {**GROUP, check.PUSH: "production", check.TIME_SENSITIVE: True}
CRITICAL = {**PUSH, check.CRITICAL: True}
FIREBASE = {"BUNDLE_ID": check.APP, "API_KEY": "A" + "x" * 38, "GCM_SENDER_ID": "123", "GOOGLE_APP_ID": "1:123:ios:ab12", "PROJECT_ID": "test"}
VERSION = {"CFBundleShortVersionString": "1.0.0", "CFBundleVersion": "1"}
WORDS = dict.fromkeys(check.ASKED, "why")


def program(allowed: dict | None) -> bytes:
    if allowed is None:
        return b"\xcf\xfa\xed\xfe code"
    text = plistlib.dumps(allowed)
    return b"\xcf\xfa\xed\xfe code \xfa\xde\x71\x71" + (len(text) + 8).to_bytes(4, "big") + text + b"\x00more"


def build(level: str = "", app: dict | None = PUSH, notify: dict | None = GROUP, info: dict | None = None, **changes: bytes | None) -> check.Files:
    said = {
        **VERSION, **WORDS, "CFBundleIdentifier": check.APP, "CFBundleDisplayName": check.BRAND["name"], "StationKind": check.BRAND["repo"], "CFBundleExecutable": "App",
        "CriticalAlerts": level, "ITSAppUsesNonExemptEncryption": False, "FirebaseAppDelegateProxyEnabled": False, "FirebaseMessagingAutoInitEnabled": False,
        "UIBackgroundModes": ["fetch", "remote-notification"], "BGTaskSchedulerPermittedIdentifiers": [f"{check.APP}.daily"],
        "CFBundleURLTypes": [{"CFBundleURLSchemes": [check.APP]}],
    }  # fmt: skip
    files = {
        "Info.plist": plistlib.dumps(said | (info or {})),
        "App": program(app),
        "PrivacyInfo.xcprivacy": b"",
        "GoogleService-Info.plist": plistlib.dumps(FIREBASE),
        f"{check.NOTIFY}/Info.plist": plistlib.dumps({**VERSION, "CFBundleIdentifier": f"{check.APP}.notify", "CFBundleExecutable": "Notify", "CriticalAlerts": level}),
        f"{check.NOTIFY}/Notify": program(notify),
        **{f"{language}.lproj/InfoPlist.strings": plistlib.dumps(WORDS) for language in check.LANGUAGES},
        **{f.name: f.read_bytes() for f in (check.ROOT / "sounds").glob("*.wav")},
    }
    return {name: data for name, data in (files | changes).items() if data is not None}


def found(files: check.Files, monkeypatch, upload: bool = True) -> list[str]:
    monkeypatch.setattr(check, "problems", [])
    check.check_plists(files)
    check.check_alarm(files, upload)
    return check.problems


def test_complete_builds_pass(monkeypatch):
    assert found(build(), monkeypatch) == []
    assert found(build("-critical", CRITICAL), monkeypatch) == []


def test_an_unsigned_archive_can_be_checked(monkeypatch):
    unsigned = build(app=None, notify=None, **{"GoogleService-Info.plist": None})
    assert found(unsigned, monkeypatch, upload=False) == []
    assert len(found(unsigned, monkeypatch)) == 2


@pytest.mark.parametrize(
    ("files", "problem"),
    [
        (build(**{"GoogleService-Info.plist": None}), "Firebase"),
        (build(**{"GoogleService-Info.plist": plistlib.dumps(FIREBASE | {"BUNDLE_ID": "ch.other"})}), "is not for"),
        (build(**{"GoogleService-Info.plist": plistlib.dumps({"BUNDLE_ID": check.APP})}), "GOOGLE_APP_ID"),
        (build(**{"horn.wav": None}), "horn.wav"),
        (build(**{"pager.wav": b""}), "pager.wav"),
        (build(app=PUSH | {check.PUSH: "development"}), "aps-environment"),
        (build(app=GROUP | {check.PUSH: "production"}), "time-sensitive"),
        (build("-critical"), "critical alerts"),
        (build(app=CRITICAL), "critical alerts"),
        (build(notify={}), "extension's signature"),
        (build(info={"CFBundleURLTypes": [{"CFBundleURLSchemes": [check.APP]}, {"CFBundleURLSchemes": ["other"]}]}), "opens links of"),
        (build(info={"CFBundleURLTypes": []}), "opens links of no kind"),
        (build(info={"NSMicrophoneUsageDescription": "why"}), "NSMicrophoneUsageDescription"),
        (build(info={"UIBackgroundModes": ["fetch", "location", "remote-notification"]}), "UIBackgroundModes"),
        (build(**{"PlugIns/Other.appex/Info.plist": b""}), "Other.appex"),
        (build(**{"App": program(PUSH) + b"LAB_STATION"}), "for the tests"),
    ],
)
def test_what_is_wrong_is_named(files, problem, monkeypatch):
    [said] = found(files, monkeypatch)
    assert problem in said


def test_only_a_mac_says_that_the_signature_is_good(monkeypatch, tmp_path):
    monkeypatch.setattr(check.sys, "platform", "linux")
    said, allowed = check.signature(tmp_path / "App.ipa", upload=True)
    assert "NOT CHECKED" in said and allowed is None

    monkeypatch.setattr(check.sys, "platform", "darwin")
    monkeypatch.setattr(check, "problems", [])
    monkeypatch.setattr(
        subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, int("--verify" in command), plistlib.dumps(PUSH), "not signed at all")
    )
    check.signature(tmp_path / "App.ipa", upload=True)
    assert check.problems == ["the signature is broken: not signed at all"]
