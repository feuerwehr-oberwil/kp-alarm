"""An alarm comes in: who rings, for which word of which source, and what the source hears."""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from app import ringing
from app.models import Alarm, DoorState
from app.sending import book
from app.sending.tables import SendAlarm, SendPush
from tests.google import decrypt
from tests.support import (
    GOOD_CHECKS,
    OTHER_SOURCE_KEY,
    SOURCE_KEY,
    admin_browser,
    bearer,
    configure,
    device,
    give_phone,
    group,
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
        "alarm_id": "A-1",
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


async def test_the_same_number_after_a_long_silence_is_a_new_alarm(send, google, village, db, monkeypatch):
    first = await send(fire())
    google.took()
    anna = await sign_in(db, village["anna"])
    answer = {"answer": "coming", "at": datetime.now(UTC).isoformat()}
    await anna.put("/api/crew/alarms/A-1/answer", json=answer)
    later(monkeypatch, book.INCIDENT_TTL_S + 60)
    second = await send(fire(title="Wasser"))
    assert google.took() == BOTH and second["rev"] > first["rev"]
    shown = (await anna.get("/api/crew/alarms/A-1")).json()
    assert (shown["title"], shown["my_answer"]) == ("Wasser", None)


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
    # with a phone it is only hers
    await give_phone(db, eva, "eva")
    await send(fire("RIC-5"), "A-2")
    assert google.took() == [("eva", "alarm")]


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


async def test_a_long_text_does_not_stop_an_alarm(send, google):
    await send(fire(title="T" * 500, address="A" * 900, text="x" * 30_000))
    assert google.took() == BOTH


# --- the time counts from the arrival -----------------------------------------------------------


@pytest.mark.parametrize("hours", [-5, 5])
async def test_what_the_source_says_about_the_time_is_only_shown(send, google, village, db, hours):
    at = datetime.now(UTC) + timedelta(hours=hours)
    await send(fire(dispatched_at=at.isoformat()))
    assert {m["android"]["ttl"] for m in google.messages} <= {"600s", "599s"}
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
    assert (await send(news))["alarm_id"] == "news-A-1"
    await send(news)
    assert google.took() == [("anna", "message"), ("beat", "message")]
    anna, carla = await sign_in(db, village["anna"]), await sign_in(db, village["carla"])
    me = (await anna.get("/api/crew/me")).json()
    assert [a["id"] for a in me["alarms_open"]] == ["A-1"]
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
    await send(fire())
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
        (seen,) = (await page.get("/api/admin/alarms/A-1/answers")).json()["comparisons"]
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
