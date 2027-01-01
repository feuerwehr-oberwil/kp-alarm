"""An alarm comes in: who rings, for which word of which source, and what the source hears."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update

from app import ringing
from app.models import Alarm, Device, DoorState
from app.sending import book
from app.sending.rules import Directory
from app.sending.tables import SendAlarm, SendPush
from tests.google import decrypt
from tests.support import (
    GOOD_CHECKS,
    OTHER_SOURCE_KEY,
    SOURCE_KEY,
    admin_browser,
    bearer,
    configure,
    consumer,
    device,
    give_phone,
    group,
    key_of,
    person,
    set_groups,
    sign_in,
)

BOTH = [("anna", "alarm"), ("beat", "alarm")]


def fire(*codes: str, **over: Any) -> dict[str, Any]:
    return {
        "title": "Brand klein",
        "address": "Beispielweg 1, Musterdorf",
        "text": "Rauch aus dem Keller",
        "codes": list(codes or ["RIC-1"]),
        "kind": "alarm",
        "dispatched_at": datetime.now(UTC).isoformat(),
        **over,
    }


@pytest.fixture
def send(client, google, village):
    """One word of a source, until its pushes have ended."""

    async def put(body: dict[str, Any], number: str = "A-1", key: str = SOURCE_KEY, status: int = 200) -> dict:
        r = await client.put(f"/api/intake/alarms/{number}", json=body, headers=bearer(key))
        assert r.status_code == status, r.text
        await google.settled()
        return r.json()

    return put


def later(monkeypatch, seconds: float) -> None:
    now = time.time()
    monkeypatch.setattr("time.time", lambda: now + seconds)


# --- one alarm, several words -----------------------------------------------------------------


async def test_the_same_word_twice_rings_once(send, google):
    first = await send(fire())
    assert google.took() == BOTH
    assert first == {
        "alarm_id": first["alarm_id"],
        "rev": first["rev"],
        "mode": "live",
        "phones": 2,
        "people": 2,
        "without_phone": 0,
        "unknown_codes": [],
    }
    assert await send(fire()) == first and google.took() == []


async def test_a_phone_gets_the_whole_alarm_encrypted(send, google):
    await send(fire(lat=47.5, lng=7.5))
    data = google.messages[0]["data"]
    assert "Beispielweg" not in str(google.messages)
    assert decrypt(data) == {
        "title": "Brand klein",
        "address": "Beispielweg 1, Musterdorf",
        "text": "Rauch aus dem Keller",
        "lat": 47.5,
        "lng": 7.5,
        "group": "Gruppe g1",
    }


async def test_two_sources_with_one_number_are_one_alarm(send, google, db):
    """Each writes its own texts. The second rings only its further group, and changes nothing on the phones."""
    first = await send(fire())
    google.took()
    other = fire("RIC-1", "ric-2 ", title="BRAND KLEIN 1", address="Beispielweg 1", text="Pager")
    second = await send(other, key=OTHER_SOURCE_KEY)
    assert google.took() == [("carla", "alarm")]
    assert second["rev"] > first["rev"] and second["phones"] == second["people"] == 3
    alarm = (await db.scalars(select(Alarm))).one()
    assert {k: getattr(alarm, k) for k in ("title", "address", "text")}.items() <= fire().items()
    # neither of them undoes the other
    await send(fire())
    await send(other, key=OTHER_SOURCE_KEY)
    assert google.took() == []


async def test_a_pin_or_a_better_address_is_silent(send, google):
    await send(fire(address=""))
    google.took()
    await send(fire(address="", lat=47.5, lng=7.5), key=OTHER_SOURCE_KEY)
    assert google.took() == [("anna", "update"), ("beat", "update")]
    await send(fire(lat=47.6, lng=7.6), key=OTHER_SOURCE_KEY)
    assert [decrypt(m["data"])["address"] for m in google.messages] == ["Beispielweg 1, Musterdorf"] * 2
    assert google.took() == [("anna", "update"), ("beat", "update")]


async def test_a_source_corrects_its_own_title_and_text_silently(send, google):
    """The phones must not say «Brand klein» above the new address. What a source leaves out stays."""
    await send(fire(text=""))
    await send(fire("RIC-1", title="Pager", text="Vom Pager"), key=OTHER_SOURCE_KEY)
    google.messages.clear()
    await send(fire(title="Brand gross", text="Dachstock"))  # the text is the other one's
    await send(fire(title="", text=""))
    got = [decrypt(m["data"]) for m in google.messages]
    assert [(m["title"], m["text"]) for m in got] == [("Brand gross", "Vom Pager")] * 2
    assert google.took() == [("anna", "update"), ("beat", "update")]
    await send(fire("RIC-1", title="PAGER 2", text="Vom Pager, neu"), key=OTHER_SOURCE_KEY)
    got = [decrypt(m["data"]) for m in google.messages]
    assert [(m["title"], m["text"]) for m in got] == [("Brand gross", "Vom Pager, neu")] * 2


async def test_an_older_title_that_comes_late_changes_nothing(send, google):
    await send(fire(title="Brand gross", seq=2))
    google.took()
    await send(fire(title="Brand klein", seq=1))
    assert google.took() == []


async def test_a_number_used_again_is_another_alarm(send, google, village, client, db, monkeypatch):
    """What a phone still had to say about the first one never counts for the second."""
    configure(monkeypatch, consumer_keys=consumer("board", "read"))
    first = await send(fire())
    google.took()
    compare = {"json": {"provider": "other", "ids": ["o-1"]}, "headers": bearer(SOURCE_KEY)}
    assert (await client.post("/api/intake/alarms/A-1/compare", **compare)).status_code == 200
    now = time.time()
    monkeypatch.setattr("time.time", lambda: now + book.INCIDENT_TTL_S + 60)
    second = await send(fire(title="Wasser"))
    assert google.took() == BOTH and second["alarm_id"] != first["alarm_id"]
    anna, at = await sign_in(db, village["anna"]), datetime.now(UTC).isoformat()
    await anna.put(f"/api/crew/alarms/{first['alarm_id']}/answer", json={"answer": "coming", "at": at})
    receipt = {"alarm_id": first["alarm_id"], "rev": first["rev"], "device_id": "phone-anna", "rang": True}
    assert (await anna.post("/api/crew/receipts", json=[{**receipt, "received_at": at}])).json()["stored"] == 1
    page = await admin_browser(db)
    old, new = [(await page.get(f"/api/admin/alarms/{one['alarm_id']}/answers")).json() for one in (first, second)]
    assert (old["counts"]["coming"], len(old["comparisons"])) == (1, 1)
    assert (new["counts"]["coming"], new["comparisons"], new["people"][0]["received"]) == (0, [], False)
    # the other system can still name the first one
    late = {**compare, "json": {"provider": "late", "ids": ["o-1"]}}
    assert (await client.post(f"/api/intake/alarms/{first['alarm_id']}/compare", **late)).status_code == 200
    seen = [(await page.get(f"/api/admin/alarms/{o['alarm_id']}/answers")).json() for o in (first, second)]
    assert [len(s["comparisons"]) for s in seen] == [2, 0]
    # the station asks by the number and hears of the last one
    said = await client.get("/api/station/alarms/A-1/answers", headers=bearer(key_of("board")))
    assert said.json()["alarm_id"] == second["alarm_id"]


async def test_an_occurrence_is_one_alarm_at_every_server(send, google, monkeypatch):
    """Its id is the alarm's id, however old it is. The number alone does not keep two of them together."""
    first = await send(fire(occurrence="centre:2026.77"))
    assert first["alarm_id"] == "centre:2026.77" and google.took() == BOTH
    other = await send(fire(occurrence="centre:2026.78"))
    assert other["alarm_id"] == "centre:2026.78" and google.took() == BOTH
    # a source that knows the number only means the last one
    assert (await send(fire(), key=OTHER_SOURCE_KEY))["alarm_id"] == "centre:2026.78"
    later(monkeypatch, book.INCIDENT_TTL_S + 60)
    assert await send(fire(occurrence="centre:2026.77"), "A-7") == first
    assert google.took() == []


async def test_an_occurrence_is_its_own_alarm_whatever_the_number_did_before(send, google, monkeypatch):
    """An alarm that is over, or one of a trial, has the number already: the new one rings all the same."""
    old = await send(fire(), key=OTHER_SOURCE_KEY)
    await ringing.end(old["alarm_id"], uuid.uuid4(), old["rev"])
    await google.settled()
    google.took()
    assert (await send(fire(occurrence="c-1")))["alarm_id"] == "c-1"
    assert google.took() == BOTH


@pytest.mark.parametrize("same", [{}, {"occurrence": "c-1"}])
async def test_a_message_never_swallows_an_alarm(send, google, same):
    """The same number, or a number that looks like the one of a message."""
    news = await send(fire(kind="message", title="Info", **same))
    google.took()
    for number in ("A-1", "news-A-1"):
        got = await send(fire(**(same if number == "A-1" else {})), number)
        assert google.took() == BOTH and got["alarm_id"] != news["alarm_id"]


async def test_a_late_word_brings_no_old_address_back(send, google):
    await send(fire(address="Alter Weg 1", seq=1))
    await send(fire(address="Neuer Weg 2", seq=2))
    google.messages.clear()
    late = await send(fire("RIC-1", "RIC-2", address="Alter Weg 1", seq=1))
    assert late["phones"] == 3
    assert [decrypt(m["data"])["address"] for m in google.messages] == ["Neuer Weg 2"]
    assert google.took() == [("carla", "alarm")]


# --- in doubt it rings ------------------------------------------------------------------------


@pytest.mark.parametrize("codes", [["RIC-9"], ["RIC-1", "RIC-9"], []])
async def test_an_unknown_code_or_none_rings_everybody(send, google, codes):
    got = await send({**fire(), "codes": codes})
    assert [name for name, _ in google.took()] == ["anna", "beat", "carla", "dora"]
    assert got["unknown_codes"] == [c.casefold() for c in codes if c == "RIC-9"]


async def test_a_group_without_a_phone_rings_everybody(send, google, db):
    eva = await person(db, "Muster Eva", "5", rings=True)
    await set_groups(db, [group("g5", "5", codes=["RIC-5"]), group("g1", "1", codes=["RIC-1"])])
    got = await send(fire("RIC-5"))
    assert len(google.took()) == 4 and got["without_phone"] == 1
    # one that says itself that it stays silent is none
    await give_phone(db, eva, "silent", checks={**GOOD_CHECKS, "loud": False})
    await send(fire("RIC-5"), "A-3")
    assert len(google.took()) == 5
    # with a phone it is only hers
    await give_phone(db, eva, "eva")
    await send(fire("RIC-5"), "A-2")
    assert google.took() == [("eva", "alarm"), ("silent", "alarm")]


async def test_a_group_that_the_station_does_not_ring_wakes_nobody(send, google, village, db):
    village["anna"].rings = village["beat"].rings = False
    await db.commit()
    assert (await send(fire()))["phones"] == 0
    assert google.took() == []


async def test_a_test_group_without_a_phone_wakes_nobody_else(send, google, village, db):
    phone = await sign_in(db, village["dora"])
    await phone.put("/api/crew/devices/phone-dora", json={**device(push_token="token-dora"), "muted": True})
    await send(fire("RIC-T"))
    assert google.took() == []


async def test_an_alarm_for_test_groups_only_is_a_test_until_a_real_code_comes(send, google, village, db):
    got = await send(fire("RIC-T"))
    assert google.took() == [("dora", "test")]
    dora = await sign_in(db, village["dora"])
    assert (await dora.get("/api/crew/alarms")).json()[0]["kind"] == "test"
    assert (await send(fire("RIC-T", "RIC-1")))["alarm_id"] == got["alarm_id"]
    # whoever took it for a test hears it again
    assert google.rings() == [("anna", 1), ("beat", 1), ("dora", 11)]
    assert (await dora.get("/api/crew/alarms")).json()[0]["kind"] == "alarm"
    await send(fire("RIC-T", "RIC-9"), "A-2")
    assert len(google.took()) == 4


async def test_a_tester_whose_push_was_refused_hears_the_real_one(send, google):
    google.answers = {"dora": [(400, {})]}
    await send(fire("RIC-T"))
    assert google.took() == []
    await send(fire("RIC-T", "RIC-1"))
    assert google.rings() == [("anna", 1), ("beat", 1), ("dora", 11)]


async def test_a_tester_whose_real_call_was_refused_is_tried_again(send, google):
    """The test that came before does not count as the alarm."""
    await send(fire("RIC-T"))
    google.answers = {"dora": [(400, {})]}
    await send(fire("RIC-T", "RIC-1"))
    google.messages.clear()
    await send(fire("RIC-T", "RIC-1"))
    assert google.rings() == [("dora", 11)]


async def test_an_empty_test_group_is_still_a_test(send, google, db):
    await set_groups(db, [group("t1", codes=["RIC-T"], kind="test"), group("g1", codes=["RIC-1"])])
    got = await send(fire("RIC-T"))
    assert (google.took(), got["unknown_codes"]) == ([], [])
    # an empty alarm group rings everybody
    await send(fire(), "A-2")
    assert len(google.took()) == 4


@pytest.mark.parametrize("said", [None, 7, ["Weg 1"], {"address": "Weg 1"}, "x" * 400])
async def test_an_alarm_is_taken_whatever_its_calls_off_says(send, google, said):
    await send(fire("RIC-1", calls_off=said))
    assert google.rings() == [("anna", 1), ("beat", 1)]


async def test_a_long_text_does_not_stop_an_alarm(send, google):
    await send(fire(title="T" * 500, address="A" * 900, text="x" * 30_000))
    assert google.took() == BOTH


JSON = {"Content-Type": "application/json"}
BAD = "Rauch\\u0000 im \\ud83dKeller"


async def test_a_character_that_the_database_does_not_take_stops_nothing(send, client, google, db, monkeypatch):
    """Half an emoji and a zero byte, as a pager or a phone can send them."""
    body = (
        json.dumps(fire("RIC-1", title="@", text="@", address="@")).replace("@", BAD).replace("RIC-1", "RIC\\u0000-1")
    )
    r = await client.put("/api/intake/alarms/A-1", content=body, headers=JSON | bearer(SOURCE_KEY))
    assert r.status_code == 200 and r.json()["unknown_codes"] == [], r.text
    await google.settled()
    assert decrypt(google.messages[0]["data"])["text"] == "Rauch im Keller" and google.took() == BOTH
    configure(monkeypatch, consumer_keys=consumer("board", "dispatch", "messages"))
    for path, more in (("dispatch", {"expected_mode": "live"}), ("messages", {})):
        said = {"external_ref": "nummer-1", "title": "$", "text": "@", "group_keys": ["g1"], **more}
        text = json.dumps(said)
        for title in (BAD, "\\u0000"):  # nothing of the second one is left
            words = text.replace("@", BAD).replace("$", title).replace("nummer", f"nummer{len(title)}")
            r = await client.post(f"/api/station/{path}", content=words, headers=JSON | bearer(key_of("board")))
            assert r.is_success, r.text
        generic = "Alarm" if path == "dispatch" else "Mitteilung"
        await google.settled()
        await google.quiet()
        assert len(google.messages) == 4
        assert {decrypt(m["data"])["title"] for m in google.messages} == {"Rauch im Keller", generic}
        google.messages.clear()


# --- the time counts from the arrival -----------------------------------------------------------


@pytest.mark.parametrize("hours", [-5, 5])
async def test_what_the_source_says_about_the_time_is_only_shown(send, google, village, db, hours):
    at = datetime.now(UTC) + timedelta(hours=hours)
    await send(fire(dispatched_at=at.isoformat()))
    assert all(590 <= int(m["android"]["ttl"][:-1]) <= 600 for m in google.messages)
    assert google.took() == BOTH
    (shown,) = (await (await sign_in(db, village["anna"])).get("/api/crew/me")).json()["alarms_open"]
    assert datetime.fromisoformat(shown["dispatched_at"]) == at


async def test_a_phone_that_google_refused_rings_with_the_next_word(send, google, monkeypatch):
    google.answers = {"beat": [(400, {}), (400, {})]}
    await send(fire())
    assert google.took() == [("anna", "alarm")]
    await send(fire())
    await send(fire())
    assert google.took() == [("beat", "alarm")]
    google.answers = {"carla": [(400, {})]}
    await send(fire("RIC-2"))
    google.took()
    later(monkeypatch, 660)
    await send(fire("RIC-2"))
    assert google.took() == []  # ten minutes after the alarm it is history


# --- messages, shadow, off --------------------------------------------------------------------


async def test_a_message_has_no_alarm_and_closes_none(send, google, village, db):
    await send(fire())
    google.took()
    news = fire(kind="message", title="Einsatzabbruch", address="", text="Nicht mehr einrücken")
    assert (await send(news))["alarm_id"].endswith("~news")
    await send(news)
    assert google.took() == [("anna", "message"), ("beat", "message")]
    anna, carla = await sign_in(db, village["anna"]), await sign_in(db, village["carla"])
    me = (await anna.get("/api/crew/me")).json()
    assert [a["title"] for a in me["alarms_open"]] == ["Brand klein"]
    assert [(m["title"], m["author"]) for m in me["messages"]] == [("Einsatzabbruch", None)]
    assert (await carla.get("/api/crew/messages")).json() == []


async def test_shadow_decides_and_records_and_sends_nothing(send, google, village, db, monkeypatch):
    configure(monkeypatch, push_mode="shadow")
    ringing.use(google.process())
    got = await send(fire())
    assert (got["mode"], got["phones"], got["people"]) == ("shadow", 2, 2)
    assert google.messages == []
    assert set(await db.scalars(select(SendPush.outcome))) == {"would_ring"}
    assert (await (await sign_in(db, village["anna"])).get("/api/crew/me")).json()["alarms_open"] == []


async def test_a_trial_alarm_never_rings_after_the_switch_to_live(send, google, db, monkeypatch):
    configure(monkeypatch, push_mode="shadow")
    ringing.use(google.process())
    first = await send(fire())
    page = await admin_browser(db)
    assert [(a["mode"], a["phones"]) for a in (await page.get("/api/admin/alarms")).json()] == [("shadow", 2)]
    configure(monkeypatch, push_mode="live", fcm_service_account=google._account)
    ringing.use(google.process())
    assert await send(fire("RIC-1", "RIC-2")) == first
    assert google.messages == []
    await send(fire(), "A-2")
    assert google.took() == BOTH


async def test_off_stores_nothing_and_says_so(client, db, monkeypatch):
    configure(monkeypatch, intake_keys={"centre": SOURCE_KEY})
    r = await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))
    assert r.status_code == 503
    for table in (Alarm, SendAlarm, DoorState):
        assert await db.scalar(select(func.count()).select_from(table)) == 0


async def test_no_secret_and_no_address_reaches_the_log(send, google, caplog):
    caplog.set_level("DEBUG")
    google.answers = {"beat": [(500, {"error": "token-beat"}), (400, {"error": "token-beat"})]}
    await send(fire("RIC-1", "RIC-9"))
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "A-1" in ours
    for secret in ("token-", "Beispielweg", "Rauch", "Muster", SOURCE_KEY):
        assert secret not in ours


# --- beside another alarm system ----------------------------------------------------------------


async def test_each_person_the_other_system_named_has_one_reason(send, google, village, client, db):
    """By what was decided then: what changes afterwards changes no reason."""
    extra = {}
    for n, (name, rings) in enumerate((("eva", False), ("fritz", True), ("gina", True), ("hans", True)), 5):
        extra[name] = await person(db, f"Muster {name}", str(n), rings=rings, other=f"o-{n}")
    await give_phone(db, extra["eva"], "eva")
    await give_phone(db, extra["gina"], "gina", checks={**GOOD_CHECKS, "loud": False})
    await give_phone(db, extra["hans"], "hans", muted=True)
    await set_groups(
        db, [group("g1", "1", "2", "5", "6", "7", "8", codes=["RIC-1"]), group("g2", "3", codes=["RIC-2"])]
    )
    alarm_id = (await send(fire()))["alarm_id"]
    for who in (*extra.values(), village["carla"], village["anna"]):
        who.rings = not who.rings
    village["anna"].is_active = village["beat"].is_active = extra["gina"].is_active = False
    await db.commit()
    await person(db, "Muster Neu", "20", rings=True, other="o-20")

    async def compare(number: str = "A-1", **body: Any):
        url = f"/api/intake/alarms/{number}/compare"
        return await client.post(url, json={"provider": "other", **body}, headers=bearer(SOURCE_KEY))

    r = await compare(ids=["o-1", "o-3", "o-5", "o-6", "o-7", "o-8", "o-20", "o-99"])
    assert r.json() == {
        "ids": {
            "o-1": "rings",
            "o-3": "other_group",
            "o-5": "switched_off",
            "o-6": "no_phone",
            "o-7": "phone_does_not_ring",
            "o-8": "switched_off",
            "o-20": "not_on_list",
            "o-99": "not_on_list",
        },
        "extra": 1,  # Beat
    }
    assert "Muster" not in r.text
    # with names for the admin only, and after the next word only that one
    page = await admin_browser(db)
    for ids in (["o-1", "o-7", "o-99"], ["o-7", "o-99", "o-1"]):
        await compare(ids=ids)
        (seen,) = (await page.get(f"/api/admin/alarms/{alarm_id}/answers")).json()["comparisons"]
        assert [(p["external_id"], p["name"], p["reason"]) for p in seen["people"]] == [
            ("o-1", "Muster Anna", "rings"),
            ("o-7", "Muster gina", "phone_does_not_ring"),
            ("o-99", None, "not_on_list"),
        ]
        assert [p["name"] for p in seen["extra"]] == ["Muster Beat"]
    assert (await compare(ids=["o-1"], provider="nobody")).json() == {"ids": {"o-1": "not_on_list"}, "extra": 2}
    assert (await compare("A-2", ids=["o-1"])).status_code == 404


async def test_a_later_group_changes_no_reason_of_who_was_called(send, village, client, db):
    await send(fire("RIC-1"))
    village["anna"].rings = village["beat"].is_active = False
    await db.commit()
    await send(fire("RIC-1", "RIC-2"))
    body = {"provider": "other", "ids": ["o-1", "o-2"]}
    r = await client.post("/api/intake/alarms/A-1/compare", json=body, headers=bearer(SOURCE_KEY))
    assert r.json()["ids"] == {"o-1": "rings", "o-2": "rings"}


async def _state(client, key: str = SOURCE_KEY) -> tuple[int, Any, Any]:
    r = await client.get("/api/intake/state", headers=bearer(key))
    return r.status_code, r.json().get("mode"), r.json().get("reason")


async def test_a_source_proves_its_way_without_an_alarm(client, google, village, db, monkeypatch):
    process = ringing.sender()
    assert await _state(client) == (200, "live", "old_list")  # a server that just started
    await process._fcm.warm()
    await process._read()
    assert await _state(client) == (200, "live", "")
    held = (await client.get("/api/intake/state", headers=bearer(SOURCE_KEY))).json()
    assert held == {"mode": "live", "reason": "", "phones": 4, "phones_read_s": 0, "signed_in": True}
    assert await _state(client, "wrong") == (401, None, None)
    with monkeypatch.context() as m:
        m.setattr(process, "directory", Directory((), {}, ()))
        assert await _state(client) == (200, "live", "no_phone")
    assert google.took() == [] and await db.scalar(select(func.count()).select_from(SendAlarm)) == 0
    assert await db.scalar(select(DoorState)) is None  # the page must not say that an alarm came
    configure(monkeypatch, push_mode="off")
    ringing.use(google.process())
    assert await _state(client) == (200, "off", "off")


@pytest.mark.parametrize("reason", ["no_sign_in", "old_list"])
async def test_what_the_state_finds_old_stops_no_alarm(client, google, village, monkeypatch, reason):
    """An alarm signs in and reads the phones itself."""
    process = ringing.sender()
    await process._fcm.warm()
    await process._read()
    if reason == "no_sign_in":
        process._fcm._expires = 0.0
    else:
        process._read_at -= 3600
    assert await _state(client) == (200, "live", reason)
    r = await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))
    await google.settled()
    assert r.status_code == 200 and sorted(google.took()) == [("anna", "alarm"), ("beat", "alarm")]
    assert await _state(client) == (200, "live", "")


async def test_the_state_says_when_google_refused_every_phone(client, google, village, db, monkeypatch):
    process = ringing.sender()
    await process._fcm.warm()
    await process._read()
    google.answers = {"anna": [(403, {})], "beat": [(403, {})]}
    await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))
    await google.settled()
    assert await _state(client) == (200, "live", "refused")
    # one phone that Google takes says that it takes ours
    google.answers = {"anna": [(403, {})]}
    await client.put("/api/intake/alarms/A-2", json=fire(), headers=bearer(SOURCE_KEY))
    await google.settled()
    assert await _state(client) == (200, "live", "")
    # the silent question of the day found the same of all phones
    await db.execute(update(Device).values(refused_at=func.now()))
    await db.commit()
    await process._read()
    assert await _state(client) == (200, "live", "refused")
