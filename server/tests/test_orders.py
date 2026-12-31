"""An alarm by an officer, and one for the available ones only. How an order by hand is stored, repeated and sent:
test_sending.py."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import update

from app import ringing
from app.crew import auth as crew_auth
from app.crew import availability
from app.models import Absence, Device, Status
from app.sending.tables import SendAlarm
from tests.support import admin_browser, bearer, configure, consumer, group, key_of, set_groups, sign_in

CHOICE = {"group_keys": ["g1"], "available_only": True}


@pytest.fixture(autouse=True)
async def officer(google, village, db):
    """Dora, who is in no alarm group."""
    groups = [group("g1", "1", "2"), group("g2", "2", "3"), group("officers", "4", kind="function")]
    await set_groups(db, groups)
    return await sign_in(db, village["dora"])


@pytest.fixture
def order(officer, google):
    async def post(**over: Any):
        body = {"expected_mode": "live", "external_ref": "nachalarm-1", "title": "Nachalarm", **over}
        r = await officer.post("/api/crew/dispatch", json=body)
        await google.settled()
        return r

    return post


async def away(db, *who: Any) -> None:
    now = datetime.now(UTC)
    db.add_all(
        Absence(person_id=p.id, starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=1)) for p in who
    )
    await db.commit()


# --- the available ones only ------------------------------------------------------------------


async def test_only_the_choice_of_a_person_leaves_out_who_is_away(order, google, village, db):
    await away(db, village["beat"])
    everybody = (await order(group_keys=["g1"])).json()
    assert google.took() == [("anna", "alarm"), ("beat", "alarm")]
    assert (everybody["phones"], everybody["away"], everybody["outcome"]) == (2, 0, "all")
    chosen = (await order(**CHOICE, external_ref="nachalarm-2")).json()
    assert google.took() == [("anna", "alarm")]
    assert (chosen["phones"], chosen["away"], chosen["without_phone"], chosen["outcome"]) == (1, 1, 0, "all")


async def test_a_key_always_rings_the_whole_group(client, google, village, db, monkeypatch):
    configure(monkeypatch, consumer_keys=consumer("board", "dispatch"))
    await away(db, village["beat"])
    body = {**CHOICE, "expected_mode": "live", "external_ref": "nachalarm-1", "title": "Nachalarm"}
    r = await client.post("/api/station/dispatch", json=body, headers=bearer(key_of("board")))
    await google.settled()
    assert (r.json()["phones"], r.json()["away"], google.took()) == (2, 0, [("anna", "alarm"), ("beat", "alarm")])


async def test_the_server_asks_who_is_available_when_the_order_comes(order, officer, google, village, db):
    form = (await officer.get("/api/crew/dispatch")).json()
    assert {p["name"]: p["available"] for p in form["people"]}["Muster Anna"]
    db.add(Status(person_id=village["anna"].id, manual=False, manual_at=datetime.now(UTC)))
    await db.commit()
    assert (await order(**CHOICE)).json()["phones"] == 1 and google.took() == [("beat", "alarm")]


async def test_whom_the_order_names_rings_also_when_away(order, google, village, db):
    await away(db, village["anna"], village["beat"])
    got = (await order(**CHOICE, person_ids=[str(village["beat"].id)])).json()
    assert google.took() == [("beat", "alarm")] and (got["phones"], got["away"]) == (1, 1)


async def test_nobody_available_sends_nothing_and_says_so(order, google, village, db):
    await away(db, village["anna"], village["beat"])
    r = await order(**CHOICE)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "nobody_available")
    assert google.took() == [] and (await db.scalars(SendAlarm.__table__.select())).all() == []
    # nothing was taken, so the same reference is free
    assert (await order(group_keys=["g1"])).json()["phones"] == 2


@pytest.mark.parametrize("choice", [True, False])
async def test_an_availability_that_cannot_be_read_never_rings_fewer(order, google, monkeypatch, choice):
    async def gone(*_: Any) -> None:
        raise OSError

    first = (await order(**CHOICE)).json()
    google.took()
    monkeypatch.setattr(availability, "words", gone)
    r = await order(group_keys=["g1"], available_only=choice, external_ref="nachalarm-2")
    if choice:
        assert (r.status_code, r.json()["detail"]["code"], google.took()) == (503, "not_sent", [])
        assert (await order(**CHOICE)).json() == {**first, "repeated": True}
    else:
        assert r.json()["phones"] == 2


async def test_a_repeat_gets_the_first_result_whoever_is_away_by_now(order, google, village, db):
    first = (await order(**CHOICE)).json()
    assert first["phones"] == 2 and google.took()
    await away(db, village["anna"], village["beat"])
    assert (await order(**CHOICE)).json() == {**first, "repeated": True}
    r = await order(group_keys=["g1"])
    assert (r.status_code, r.json()["detail"]["code"], google.took()) == (409, "crew_other_target", [])


async def test_an_admin_sees_who_was_left_out_as_away(order, village, db):
    await away(db, village["beat"])
    # no phone either: they were still left out on purpose
    await db.execute(update(Device).where(Device.id == "phone-beat").values(push_token=None))
    await db.commit()
    alarm_id = (await order(**CHOICE)).json()["alarm_id"]
    seen = (await (await admin_browser(db)).get(f"/api/admin/alarms/{alarm_id}/answers")).json()
    assert [p["name"] for p in seen["people"]] == ["Muster Anna"]
    assert [(p["name"], p["reason"]) for p in seen["not_rung"]] == [("Muster Beat", "away")]


# --- an officer orders ------------------------------------------------------------------------


async def test_the_form_tells_of_others_only_what_it_needs(officer, village, db, monkeypatch):
    configure(monkeypatch, other_alarm_system="Pager")
    village["beat"].rings = False
    await away(db, village["carla"])
    r = await officer.get("/api/crew/dispatch")
    form = r.json()
    assert (form["mode"], form["other_alarm_system"]) == ("live", "Pager")
    assert [(g["key"], g["people"], g["phones"]) for g in form["groups"]] == [
        ("g1", 2, 1),
        ("g2", 2, 1),
        ("officers", 1, 1),
    ]
    assert form["people"][1] == {
        "person_id": str(village["beat"].id),
        "name": "Muster Beat",
        "groups": ["g1", "g2"],
        "rings": False,
        "phones": 1,
        "available": True,
    }
    assert [p["available"] for p in form["people"]] == [True, True, False, True]


async def test_who_ordered_an_alarm_reads_and_ends_it_and_nobody_else_does(order, officer, village, db):
    alarm_id = (await order(group_keys=["g1"])).json()["alarm_id"]
    url = f"/api/crew/alarms/{alarm_id}"
    await set_groups(db, [group("g1", "1", "2"), group("officers", "3", "4", kind="function")])
    another = await sign_in(db, village["carla"])
    assert [
        (await another.get(url)).status_code,
        (await another.post(f"{url}/end", json={"rev": 2**40})).status_code,
    ] == [404, 404]
    assert (await another.get("/api/crew/alarms", params={"ordered": True})).json() == []
    # an older page asks for an answer to all that it finds here
    assert (await officer.get("/api/crew/alarms")).json() == []
    assert (await officer.get("/api/crew/me")).json()["alarms_open"] == []
    seen = (await officer.get("/api/crew/alarms", params={"ordered": True})).json()
    assert [(a["id"], a["mine"], a["open"], a["my_answer"]) for a in seen] == [(alarm_id, False, True, None)]
    answer = {"answer": "coming", "at": datetime.now(UTC).isoformat()}
    assert (await officer.put(f"{url}/answer", json=answer)).status_code == 404
    assert (await officer.post(f"{url}/end", json={"rev": seen[0]["rev"]})).json()["closed_at"]


async def test_an_officer_sees_how_many_phones_confirmed_it_and_when_none_can(order, officer, google, village, db):
    first = (await order(group_keys=["g1"])).json()["alarm_id"]

    async def seen(alarm_id: str) -> Any:
        return (await officer.get(f"/api/crew/alarms/{alarm_id}")).json()["delivery"]

    assert await seen(first) == {"people": 2, "heard": 0, "unreached": False}
    anna = await sign_in(db, village["anna"])
    mine = (await anna.get(f"/api/crew/alarms/{first}")).json()
    assert mine["delivery"] is None
    receipt = {"alarm_id": first, "rev": mine["rev"], "device_id": "phone-anna", "rang": True}
    assert (
        await anna.post("/api/crew/receipts", json=[{**receipt, "received_at": datetime.now(UTC).isoformat()}])
    ).json()["stored"] == 1
    assert await seen(first) == {"people": 2, "heard": 1, "unreached": False}
    google.answers = {name: [(400, {})] for name in ("anna", "beat")}
    second = (await order(group_keys=["g1"], external_ref="nachalarm-2")).json()
    assert second["phones"] == 2
    await google.restart()
    assert await seen(second["alarm_id"]) == {"people": 2, "heard": 0, "unreached": True}


async def test_who_is_no_officer_any_more_neither_orders_nor_reads(order, officer, google, db):
    alarm_id = (await order(group_keys=["g1"])).json()["alarm_id"]
    google.took()
    await set_groups(db, [group("g1", "1", "2"), group("officers", "3", kind="function")])
    r = await order(group_keys=["g1"], external_ref="nachalarm-2")
    assert (r.status_code, r.json()["detail"]["code"], google.took()) == (403, "officers_only", [])
    assert (await officer.get(f"/api/crew/alarms/{alarm_id}")).status_code == 404
    assert (await officer.get("/api/crew/alarms", params={"ordered": True})).json() == []


async def test_an_order_without_a_database_is_uncertain_for_an_officer_too(order, google, monkeypatch):
    async def gone(*_: Any) -> None:
        raise OSError

    monkeypatch.setattr(crew_auth, "_live_session", gone)
    r = await order(group_keys=["g1"])
    assert (r.status_code, r.json()["detail"]["code"], google.took()) == (503, "unknown", [])


async def test_a_trial_rings_nobody_for_an_officer(order, google, monkeypatch):
    configure(monkeypatch, push_mode="shadow")
    ringing.use(google.process())
    assert (await order(group_keys=["g1"])).status_code == 409
    got = (await order(group_keys=["g1"], expected_mode="shadow")).json()
    assert (got["mode"], got["outcome"], google.took()) == ("shadow", "none", [])
