"""The pure rules (sending/rules.py): encryption, what Google gets, and revisions."""

import base64
import json
from pathlib import Path

import pytest

from app.sending import rules
from tests.google import decrypt
from tests.support import PAYLOAD_KEY

#: The apps test against the same one.
VECTOR = json.loads((Path(__file__).parents[2] / "push" / "push_vector.json").read_text())
PIN = {"lat": 47.123456789012345, "lng": 7.123456789012345}
CONTENT = {"title": "Brand", "address": "Musterdorf, Beispielweg 1", "text": "", "lat": None, "lng": None}


def phone(platform: str = "android", key: str = PAYLOAD_KEY, loud: bool = True, proto: int = 2) -> rules.Device:
    return rules.Device("phone-anna", "anna", platform, "token-anna", key, loud, proto=proto)


@pytest.mark.parametrize("proto", [2, 1])
def test_the_payload_is_the_shared_vector(proto):
    """An app from before `r` gets the one that it knows."""
    want = (VECTOR if proto == 2 else VECTOR["without_r"])["payload"]
    data = rules.payload(
        phone(key=VECTOR["payload_key"], proto=proto),
        want["id"],
        int(want["rev"]),
        want["k"],
        int(want["ts"]),
        json.loads(VECTOR["plaintext"]),
        int(want.get("r", "1")),
        nonce=base64.b64decode(want["n"]),
    )
    assert data == want


def test_two_pushes_never_share_a_nonce():
    assert len({rules.payload(phone(), "a", 1, "alarm", 1, CONTENT)["n"] for _ in range(50)}) == 50


@pytest.mark.parametrize("key", ["", "not base64!", base64.b64encode(b"short").decode()])
def test_an_unusable_key_is_an_error_not_a_readable_push(key):
    with pytest.raises(ValueError):
        rules.payload(phone(key=key), "a", 1, "alarm", 1, CONTENT)


@pytest.mark.parametrize("char", ["x", "ü", "x\n", "🔥", '"'])
@pytest.mark.parametrize("platform", ["android", "ios"])
def test_a_long_text_is_cut_and_the_address_stays(char, platform):
    content = {**CONTENT, "address": "Ü" * 200, "title": "ß" * 200, "text": char * 5000}
    data = rules.payload(phone(platform), "sms-0123456789ab", 2_000_000_000, "alarm", 1, content)
    got = decrypt(data)
    assert (got["address"], got["title"]) == (content["address"], content["title"])
    assert got["text"].startswith(char[0]) and got["text"].endswith(" …")
    sent = rules.fcm_message(phone(platform), data, 1_800_000_600, 1_800_000_000)["message"]
    del sent["token"]
    assert len(json.dumps(sent)) < 4096


@pytest.mark.parametrize("char", ["🔥", "\n", "\x01"])
def test_it_rings_however_long_everything_is(char):
    """Many groups with long names too. The address is the last to go."""
    content = {k: char * n for k, n in (("title", 200), ("address", 300), ("text", 10_000), ("group", 20_000))}
    alarm_id = "news-" + "x" * 90
    data = rules.payload(phone("ios"), alarm_id, 2_000_000_000, "message", 2_000_000_000, {**content, **PIN})
    sent = rules.fcm_message(phone("ios"), data, 1_800_000_600, 1_800_000_000)["message"]
    # what Apple gets: the data beside `aps`, and some keys of Google's own
    assert len(json.dumps({**data, **sent["apns"]["payload"]}).encode()) < 3850
    got = decrypt(data)
    assert got["text"] == " …" and got["group"].endswith(" …") and got["address"].startswith(char * 100)
    assert (got["lat"], got["lng"]) == (PIN["lat"], PIN["lng"])


def test_an_iphone_gets_a_visible_fallback_and_no_alarm_text():
    data = rules.payload(phone("ios"), "a", 1, "alarm", 1, CONTENT)
    message = rules.fcm_message(phone("ios"), data, 1600, 1000)["message"]
    aps = message["apns"]["payload"]["aps"]
    assert aps["alert"] == {"title": "Alarm – Feuerwehr"} and aps["mutable-content"] == 1
    assert message["apns"]["headers"]["apns-expiration"] == "1600"
    assert "Beispielweg" not in json.dumps(message)


@pytest.mark.parametrize("kind", ["alarm", "test", "update", "message"])
def test_only_a_loud_iphone_gets_the_critical_sound(kind):
    """The others ring with the same file as an ordinary sound."""
    data = {**rules.payload(phone("ios"), "a", 1, "alarm", 1, CONTENT), "k": kind}
    loud, plain = (
        rules.fcm_message(phone("ios", loud=loud), data, 1600, 1000)["message"]["apns"]["payload"]["aps"]
        for loud in (True, False)
    )
    if kind == "message":
        assert loud == plain and plain["sound"] == "default"
    else:
        assert loud["sound"] == {"critical": 1, "name": "pager.wav", "volume": 1.0}
        assert (loud["interruption-level"], plain["interruption-level"]) == ("critical", "time-sensitive")
        assert plain["sound"] == "pager.wav"


@pytest.mark.parametrize(
    ("kind", "before_unlock"), [("alarm", True), ("test", True), ("update", False), ("message", False)]
)
def test_android_gets_data_only_with_high_priority(kind, before_unlock):
    """Only an alarm and a test reach a phone that nobody unlocked since its restart."""
    data = rules.payload(phone(), "a", 1, kind, 1, CONTENT)
    unlock = {"direct_boot_ok": True} if before_unlock else {}
    assert rules.fcm_message(phone(), data, 601, 1)["message"] == {
        "token": "token-anna",
        "data": data,
        "android": {"priority": "HIGH", "ttl": "600s", **unlock},
    }
