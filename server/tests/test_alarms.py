"""Alarms as their people see them, answers, receipts, and who is available. Who rings: test_intake.py."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select, update

from app.crew import alarms, availability
from app.db import sessions
from app.models import Absence, Alarm, Receipt, Status
from app.sending.book import Copy
from app.station.area import HomeArea
from tests.support import (
    GOOD_CHECKS,
    admin_browser,
    bearer,
    configure,
    consumer,
    device,
    group,
    key_of,
    person,
    set_groups,
    sign_in,
)

NOW = datetime.now(UTC)


def _at(minutes: float) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


async def _put(db, *who: Any, alarm_id: str = "ruf-1", minutes: float = -1, **over: Any) -> None:
    """What the step of sending stores: the alarm at one revision. ``minutes``: when it came."""
    at = datetime.now(UTC).timestamp() + minutes * 60
    content = {"title": "Brand klein", "address": "Beispielweg 1", "text": "Rauch", "lat": 47.5, "lng": 7.5}
    content["title"] = over.pop("title", content["title"])
    values = {
        "number": alarm_id,
        "rev": 1_800_000_000,
        "kind": "alarm",
        "mode": "live",
        "group_keys": ["ag1"],
        "opened_at": at,
        "origin": "centre",
        "everybody": False,
        **over,
    }
    copy = Copy(alarm_id, content=content, person_ids=[str(p.id) for p in who], dispatched_at=at, **values)
    await alarms.keep(db, copy)
    await db.commit()


async def _answers() -> dict[str, Any]:
    async with sessions() as db:
        return (await alarms.answers(db, "ruf-1")).model_dump(mode="json")


@pytest.fixture
async def crew(db):
    return {n: await person(db, f"Muster {n.title()}", str(i)) for i, n in enumerate(("anna", "beat", "cleo"))}


async def _groups(db) -> None:
    """Anna is an officer; one alarm group of Anna and Beat, one of Cleo."""
    await set_groups(db, [group("ag1", "0", "1"), group("ag2", "2"), group("officers", "0", kind="function")])


# --- who sees an alarm ------------------------------------------------------------------------


async def test_a_member_never_reads_or_answers_somebody_elses_alarm(crew, client, db):
    anna, cleo = await sign_in(db, crew["anna"]), await sign_in(db, crew["cleo"])
    await _put(db, crew["anna"], crew["beat"])
    assert [a["id"] for a in (await anna.get("/api/crew/alarms")).json()] == ["ruf-1"]
    assert (await cleo.get("/api/crew/alarms")).json() == []
    assert (await cleo.get("/api/crew/me")).json()["alarms_open"] == []
    for method, path, body in (
        ("GET", "/api/crew/alarms/ruf-1", None),
        ("PUT", "/api/crew/alarms/ruf-1/answer", {"answer": "coming", "at": _at(0)}),
    ):
        r = await cleo.request(method, path, json=body)
        # no code: the phone keeps the answer, its push can be faster than the alarm
        assert (r.status_code, r.json()) == (404, {"detail": "Alarm nicht gefunden"})


async def test_a_shadow_alarm_is_kept_but_no_phone_sees_it(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"], mode="shadow")
    assert (await anna.get("/api/crew/alarms")).json() == []
    assert (await anna.get("/api/crew/alarms/ruf-1")).status_code == 404
    r = await anna.put("/api/crew/alarms/ruf-1/answer", json={"answer": "coming", "at": _at(0)})
    assert r.status_code == 404
    kept = await _answers()
    assert kept["mode"] == "shadow" and kept["counts"] == {"coming": 0, "not_coming": 0, "open": 1}


# --- the revisions ----------------------------------------------------------------------------


async def test_the_higher_revision_wins_and_nobody_loses_an_alarm(crew, client, db):
    anna, beat = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await _put(db, crew["anna"], title="Zuerst")
    # a restarted sender names the later group only
    await _put(db, crew["beat"], rev=1_800_000_005, title="Danach")
    await _put(db, crew["anna"], rev=1_800_000_003, title="Zu spät")
    await _put(db, crew["anna"], rev=1_800_000_005, title="Nochmals")
    for who in (anna, beat):
        got = (await who.get("/api/crew/alarms/ruf-1")).json()
        assert (got["title"], got["rev"], got["counts"]["open"]) == ("Danach", 1_800_000_005, 2)


async def test_a_late_revision_adds_nobody(crew, client, db):
    anna, cleo = [await sign_in(db, crew[n]) for n in ("anna", "cleo")]
    await _put(db, crew["anna"])
    await _put(db, crew["cleo"], rev=1_799_999_999, title="Zu spät")
    got = (await anna.get("/api/crew/alarms/ruf-1")).json()
    assert (got["title"], got["counts"]["open"]) == ("Brand klein", 1)
    assert (await cleo.get("/api/crew/alarms/ruf-1")).status_code == 404


async def test_only_a_running_alarm_waits_for_an_answer(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"])
    await _put(db, crew["anna"], kind="test", minutes=-30, alarm_id="ruf-1-test")
    await _put(db, crew["anna"], minutes=-60 * 24, alarm_id="ruf-1-gestern")

    async def _open() -> list[str]:
        return [a["id"] for a in (await anna.get("/api/crew/me")).json()["alarms_open"]]

    assert await _open() == ["ruf-1"]
    await _put(db, crew["anna"], minutes=-60 * 7, alarm_id="ruf-1-am-morgen")
    assert await _open() == ["ruf-1"]
    listed = (await anna.get("/api/crew/alarms")).json()
    assert {a["id"]: a["open"] for a in listed} == {
        "ruf-1": True,
        "ruf-1-test": False,
        "ruf-1-gestern": False,
        "ruf-1-am-morgen": False,
    }


@pytest.mark.parametrize("source_minutes", [-60 * 24, 60 * 24])
async def test_a_wrong_clock_of_the_source_closes_no_alarm(crew, client, db, source_minutes):
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"])
    said = datetime.now(UTC) + timedelta(minutes=source_minutes)
    await db.execute(update(Alarm).values(dispatched_at=said))
    await db.commit()
    assert (await anna.get("/api/crew/alarms/ruf-1")).json()["open"] is True


# --- answers ----------------------------------------------------------------------------------


async def test_the_newest_press_wins_in_any_order(crew, client, db):
    anna, beat = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await _put(db, crew["anna"], crew["beat"], crew["cleo"])

    async def _answer(phone, answer: str, minutes: float) -> dict:
        return (await phone.put("/api/crew/alarms/ruf-1/answer", json={"answer": answer, "at": _at(minutes)})).json()

    assert (await _answer(anna, "coming", -2))["my_answer"] == "coming"
    assert (await _answer(anna, "not_coming", -5))["my_answer"] == "coming"  # out of an offline queue
    got = await _answer(beat, "coming", -1)
    assert got["counts"] == {"coming": 2, "not_coming": 0, "open": 1}
    # a clock one day ahead must not hold the answer
    await _answer(anna, "coming", 60 * 24)
    assert (await _answer(anna, "not_coming", 1))["my_answer"] == "not_coming"


async def test_a_repeated_answer_from_a_clock_ahead_does_not_beat_a_newer_one(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"])
    first = {"answer": "coming", "at": _at(60 * 24)}

    async def _press(body: dict) -> str:
        return (await anna.put("/api/crew/alarms/ruf-1/answer", json=body)).json()["my_answer"]

    assert await _press(first) == "coming"
    assert await _press({"answer": "not_coming", "at": _at(0)}) == "not_coming"
    assert await _press(first) == "not_coming"  # the phone did not hear that it was stored


async def test_a_press_counts_once(crew, client, db):
    """A phone that did not hear the answer sends it again, with a better time. Meanwhile the other phone said no."""
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"])
    first = {"answer": "coming", "press": "press-1"}

    async def _press(body: dict) -> str:
        return (await anna.put("/api/crew/alarms/ruf-1/answer", json=body)).json()["my_answer"]

    assert await _press({**first, "at": _at(-3)}) == "coming"
    assert await _press({"answer": "not_coming", "press": "press-2", "at": _at(-2)}) == "not_coming"
    assert await _press({**first, "at": _at(-1)}) == "not_coming"


@pytest.mark.parametrize("app", ["new", "older"])
async def test_no_answer_counts_after_the_end(crew, client, db, app):
    """One that the station has already is no news: then the phone only did not hear it."""
    anna, beat = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await _put(db, crew["anna"], crew["beat"])
    path, names = "/api/crew/alarms/ruf-1/answer", app == "new"
    early = {"answer": "coming", "at": _at(-2)} | ({"press": "press-1"} if names else {})
    late = {"answer": "coming", "at": _at(-1)} | ({"press": "press-2"} if names else {})
    assert (await anna.put(path, json=early)).status_code == 200
    await db.execute(update(Alarm).values(closed_at=datetime.now(UTC)))
    await db.commit()
    again = await anna.put(path, json=early)
    assert (again.status_code, again.json()["my_answer"]) == (200, "coming")
    for phone in (beat, anna):
        r = await phone.put(path, json=late | {"answer": "not_coming"})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "alarm_is_over")
    assert (await anna.get("/api/crew/alarms/ruf-1")).json()["counts"] == {"coming": 1, "not_coming": 0, "open": 1}


@pytest.mark.parametrize("order", [("coming", "not_coming"), ("not_coming", "coming")])
async def test_two_answers_of_the_same_moment_end_the_same_in_any_order(crew, client, db, order):
    anna = await sign_in(db, crew["anna"])
    await _put(db, crew["anna"])
    at = _at(-1)
    for answer in order:
        r = await anna.put("/api/crew/alarms/ruf-1/answer", json={"answer": answer, "at": at})
    assert r.json()["my_answer"] == "not_coming"


async def test_only_an_officer_reads_the_names_of_who_comes(crew, client, db):
    await _groups(db)
    officer, crewman = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await _put(db, *crew.values())
    press = {"answer": "coming", "at": _at(0)}
    assert (await officer.put("/api/crew/alarms/ruf-1/answer", json=press)).json()["coming"] == ["Muster Anna"]
    answered = await crewman.put("/api/crew/alarms/ruf-1/answer", json=press)
    for r in (
        answered,
        await crewman.get("/api/crew/alarms"),
        await crewman.get("/api/crew/alarms/ruf-1"),
        await crewman.get("/api/crew/me"),
    ):
        body = r.json()
        alarm = body[0] if isinstance(body, list) else body.get("alarms_open", [body])[0]
        assert alarm["coming"] is None
        assert alarm["counts"] == {"coming": 2, "not_coming": 0, "open": 1}
        assert "Muster Anna" not in r.text and "Muster Cleo" not in r.text
    for path in ("/api/crew/alarms", "/api/crew/alarms/ruf-1"):
        body = (await officer.get(path)).json()
        assert (body[0] if isinstance(body, list) else body)["coming"] == ["Muster Anna", "Muster Beat"]


async def test_a_receipt_counts_for_the_own_phone_and_waits_for_its_alarm(crew, client, db):
    anna, beat = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await anna.put("/api/crew/devices/phone-0001", json=device())
    await _put(db, crew["anna"], crew["beat"])
    receipt = {
        "alarm_id": "ruf-1",
        "rev": 1_800_000_000,
        "device_id": "phone-0001",
        "received_at": _at(0),
        "rang": True,
    }
    assert (await beat.post("/api/crew/receipts", json=[receipt])).json()["stored"] == 0
    r = await anna.post("/api/crew/receipts", json=[receipt, receipt, {**receipt, "alarm_id": "ruf-2"}])
    assert r.json()["unknown"] == ["ruf-2"]
    assert (await db.execute(select(func.count()).select_from(Receipt))).scalar_one() == 1


@pytest.mark.parametrize("order", [(False, True), (True, False)])
@pytest.mark.parametrize("together", [True, False])
async def test_a_phone_that_rang_after_all_is_counted(crew, client, db, order, together):
    """The same phone and revision reports twice: that it rang holds, in either order."""
    anna = await sign_in(db, crew["anna"])
    await anna.put("/api/crew/devices/phone-0001", json=device())
    await _put(db, crew["anna"])
    first, second = (
        {"alarm_id": "ruf-1", "rev": 1_800_000_000, "device_id": "phone-0001", "received_at": _at(n - 5), "rang": rang}
        for n, rang in enumerate(order)
    )
    for body in ([first, second],) if together else ([first], [second]):
        r = await anna.post("/api/crew/receipts", json=body)
        assert r.json() == {"stored": len(body), "unknown": [], "refused": []}
    seen = (await _answers())["people"][0]
    assert (seen["rang"], seen["rang_rev"]) == (True, 1_800_000_000)
    # the time stays the one of the first word
    assert datetime.fromisoformat(seen["received_at"]) == datetime.fromisoformat(first["received_at"])


async def test_a_receipt_of_an_unknown_revision_or_phone_is_no_ringing(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    await anna.put("/api/crew/devices/phone-0001", json=device())
    await _put(db, crew["anna"])
    receipt = {"alarm_id": "ruf-1", "device_id": "phone-0001", "received_at": _at(0), "rang": True}
    r = await anna.post(
        "/api/crew/receipts",
        json=[{**receipt, "rev": 7}, {**receipt, "rev": 1_800_000_000, "device_id": "phone-0009"}],
    )
    assert r.json() == {"stored": 0, "unknown": ["ruf-1"], "refused": ["phone-0009"]}
    answers = await _answers()
    assert answers["people"][0]["rang"] is False
    # an earlier revision of this alarm still counts
    await _put(db, crew["anna"], rev=1_800_000_002)
    r = await anna.post("/api/crew/receipts", json=[{**receipt, "rev": 1_800_000_000}])
    assert r.json() == {"stored": 1, "unknown": [], "refused": []}
    assert (await _answers())["people"][0]["rang"] is True


async def test_old_alarms_and_past_absences_are_deleted(crew, client, db):
    await _put(db, crew["anna"])
    await _put(db, crew["anna"], minutes=-60 * 24 * 401, alarm_id="ruf-1-alt")
    for start, end in ((-3, -1), (-3, 1)):
        db.add(
            Absence(person_id=crew["anna"].id, starts_at=NOW + timedelta(days=start), ends_at=NOW + timedelta(days=end))
        )
    await db.commit()
    await alarms.prune(db)
    await availability.prune(db)
    assert (await db.execute(select(Alarm.id))).scalars().all() == ["ruf-1"]
    assert (await db.execute(select(func.count()).select_from(Absence))).scalar_one() == 1


# --- availability -----------------------------------------------------------------------------

H = timedelta(hours=1)


@pytest.mark.parametrize(
    ("row", "away", "fence", "want"),
    [
        (None, None, True, (True, "default")),
        ({"location": False, "location_at": NOW}, None, True, (False, "location")),
        # the phone no longer watches: its last «out» must not stand for ever
        ({"location": False, "location_at": NOW}, None, False, (True, "default")),
        # by hand with an end beats a newer fence, until it ends
        (
            {"manual": False, "manual_until": NOW + H, "manual_at": NOW - H, "location": True, "location_at": NOW},
            None,
            True,
            (False, "manual"),
        ),
        (
            {"manual": False, "manual_until": NOW - H, "manual_at": NOW - H, "location": True, "location_at": NOW},
            None,
            True,
            (True, "location"),
        ),
        # by hand without an end: the newer word holds
        (
            {"manual": True, "manual_at": NOW, "location": False, "location_at": NOW - H},
            None,
            True,
            (True, "manual"),
        ),
        (
            {"manual": True, "manual_at": NOW - H, "location": False, "location_at": NOW},
            None,
            True,
            (False, "location"),
        ),
        # a planned absence beats everything, but only while it runs
        ({"manual": True, "manual_until": NOW + H, "manual_at": NOW}, (-H, H), True, (False, "absence")),
        (None, (H, 2 * H), True, (True, "default")),
    ],
)
def test_which_word_on_availability_holds(row, away, fence, want):
    absences = [Absence(id=uuid.uuid4(), starts_at=NOW + away[0], ends_at=NOW + away[1])] if away else []
    got = availability.resolve(Status(**row) if row else None, absences, fence=fence, now=NOW)
    assert (got.available, got.source) == want


async def test_availability_over_the_api(crew, db):
    anna, beat = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await anna.put("/api/crew/devices/phone-0001", json=device(checks={**GOOD_CHECKS, "location": True}))

    async def _say(available: bool, source: str, minutes: float, **more: Any) -> tuple[bool, str]:
        r = await anna.put(
            "/api/crew/status", json={"available": available, "source": source, "at": _at(minutes), **more}
        )
        return r.json()["available"], r.json()["source"]

    assert await _say(False, "location", -5) == (False, "location")
    assert await _say(True, "location", -9) == (False, "location")  # late
    assert await _say(True, "manual", -1) == (True, "manual")
    r = await anna.put("/api/crew/status", json={"available": True, "source": "location", "at": _at(0), "lat": 47.5})
    assert r.status_code == 422  # a place is refused, not dropped in silence

    away = {"from": _at(-1), "to": _at(60)}
    # the second one: the answer to the first was lost
    first, status = [(await anna.post("/api/crew/absences", json=away)).json() for _ in range(2)]
    assert len(first["absences"]) == 1
    assert status["absences"] == first["absences"]
    assert (status["available"], status["source"]) == (False, "absence")
    absence = status["absences"][0]["id"]
    assert (await beat.delete(f"/api/crew/absences/{absence}")).status_code == 404
    assert (await beat.get("/api/crew/me")).json()["status"]["available"] is True
    client = await admin_browser(db)
    listed = {m["name"]: m["available"] for m in (await client.get("/api/admin/people")).json()}
    assert listed == {"Muster Anna": False, "Muster Beat": True, "Muster Cleo": True, "Muster Zora": True}
    assert (await anna.delete(f"/api/crew/absences/{absence}")).json()["source"] == "manual"
    for bad in ({"from": _at(5), "to": _at(1)}, {"from": _at(-9), "to": _at(-1)}):
        assert (await anna.post("/api/crew/absences", json=bad)).status_code == 422


async def test_a_repeated_status_from_a_clock_ahead_does_not_beat_a_newer_one(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    first = {"available": False, "source": "manual", "at": _at(60 * 24)}

    async def _say(body: dict) -> bool:
        return (await anna.put("/api/crew/status", json=body)).json()["available"]

    assert await _say(first) is False
    assert await _say({**first, "available": True, "at": _at(0)}) is True
    assert await _say(first) is True
    at = _at(0)
    for order in ((True, False), (False, True)):
        assert [await _say({**first, "available": a, "at": at}) for a in order][-1] is False


async def test_no_history_of_in_and_out_stays_of_a_clock_ahead(crew, client, db):
    anna = await sign_in(db, crew["anna"])
    for minutes, inside in enumerate((True, False, True, False)):
        body = {"available": inside, "source": "location", "at": _at(60 + minutes)}
        assert (await anna.put("/api/crew/status", json=body)).status_code == 200
    row = (await db.execute(select(Status))).scalar_one()
    [[what, arrived]] = row.early
    # an older one again, late: it is no news
    late = {"available": True, "source": "location", "at": _at(60)}
    assert (await anna.put("/api/crew/status", json=late)).status_code == 200
    await db.refresh(row)
    assert row.location is False and row.early == [[what, arrived]]
    assert "True" not in what and "False" not in what and row.location is False

    await availability.prune(db)
    assert len(row.early) == 1  # the phone can still say it again
    row.early = [[what, (datetime.fromisoformat(arrived) - 2 * H).isoformat()]]
    await db.flush()
    await availability.prune(db)
    assert row.early == [] and row.location is False


async def test_only_officers_see_who_is_there(crew, client, db):
    await _groups(db)
    officer, crewman = await sign_in(db, crew["anna"]), await sign_in(db, crew["beat"])
    await officer.put("/api/crew/devices/phone-0001", json=device())
    until = _at(60)
    say = {"available": False, "source": "manual", "at": _at(-5), "until": until}
    await crewman.put("/api/crew/status", json=say)

    r = await crewman.get("/api/crew/availability")
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "officers_only")
    got = (await officer.get("/api/crew/availability")).json()
    # Cleo has no phone and never said a word: not «available»
    assert [(g["key"], g["available"], g["away"], g["unknown"]) for g in got["groups"]] == [
        ("ag1", 1, 1, 0),
        ("ag2", 0, 0, 1),
    ]
    people = {p["name"]: p for p in got["people"]}
    assert {n: p["available"] for n, p in people.items()} == {
        "Muster Anna": True,
        "Muster Beat": False,
        "Muster Cleo": None,
    }
    beat = people["Muster Beat"]
    assert datetime.fromisoformat(beat["until"]) == datetime.fromisoformat(until) and beat["since"]


# --- the station's home area ------------------------------------------------------------------

SQUARE = [[7.0, 47.0], [7.1, 47.0], [7.1, 47.1], [7.0, 47.1], [7.0, 47.0]]


@pytest.mark.parametrize(
    ("area", "why"),
    [
        ({"type": "Polygon", "coordinates": [SQUARE[:-1]]}, "end where it starts"),
        ({"type": "Polygon", "coordinates": [[[7, 47], [7, 48], [7, 47]]]}, "at least 4"),
        ({"type": "Polygon", "coordinates": [[[2611000, 1262000]] * 4]}, "longitude, latitude"),
        ({"type": "Polygon", "coordinates": [[[7, 47]] * 4]}, "must have a size"),
        ({"type": "Polygon", "coordinates": [[[5, 45], [9, 45], [9, 47], [5, 45]]]}, "at most 1 degree"),
        ({"type": "Polygon", "coordinates": [[*SQUARE[:-1], *[[7.0, 47.05]] * 5000, SQUARE[0]]]}, "simplify"),
        ({"type": "Point", "coordinates": [7, 47]}, "Polygon"),
        ({"type": "Polygon", "coordinates": []}, "at least 1"),
    ],
)
def test_a_wrong_home_area_is_refused(area, why):
    with pytest.raises(ValidationError, match=why):
        TypeAdapter(HomeArea).validate_python(area)


async def test_a_phone_reads_the_home_area_once(crew, db, monkeypatch):
    anna = await sign_in(db, crew["anna"])
    assert (await anna.get("/api/crew/me")).json()["home_area_version"] is None
    assert (await anna.get("/api/crew/home-area")).status_code == 404
    area = {"type": "MultiPolygon", "coordinates": [[SQUARE]]}
    configure(monkeypatch, home_area=area)
    r = await anna.get("/api/crew/home-area")
    assert r.json()["area"] == area
    assert (await anna.get("/api/crew/me")).json()["home_area_version"] == r.json()["version"]
    same = await anna.get("/api/crew/home-area", headers={"If-None-Match": r.headers["etag"]})
    assert same.status_code == 304


# --- what the station reads ---------------------------------------------------------------------


async def test_a_program_reads_names_only_with_that_right(crew, client, db, monkeypatch):
    configure(monkeypatch, consumer_keys={**consumer("wall", "read"), **consumer("board", "read", "names")})
    await _groups(db)
    anna = await sign_in(db, crew["anna"])
    await anna.put("/api/crew/devices/phone-0001", json=device())
    await _put(db, crew["anna"], crew["beat"], group_keys=["ag1"])
    await anna.put("/api/crew/alarms/ruf-1/answer", json={"answer": "coming", "at": _at(0)})
    receipt = {"alarm_id": "ruf-1", "rev": 1_800_000_000, "device_id": "phone-0001", "received_at": _at(0)}
    await anna.post("/api/crew/receipts", json=[{**receipt, "rang": True}])
    url = "/api/station/alarms/ruf-1/answers"
    wall, board = [await client.get(url, headers=bearer(key_of(n))) for n in ("wall", "board")]
    assert "Muster" not in wall.text and str(crew["anna"].id) not in wall.text
    assert wall.json() == {**board.json(), "people": None}
    got = board.json()
    assert (got["open"], got["counts"]) == (True, {"coming": 1, "not_coming": 0, "open": 1})
    assert [(g["key"], g["available"], g["total"], g["alarmed"]) for g in got["groups"]] == [
        ("ag1", 1, 2, True),
        ("ag2", 0, 1, False),
    ]
    rows = [(p["name"], p["answer"], p["received"], p["rang"], p["rang_rev"]) for p in got["people"]]
    assert rows == [("Muster Anna", "coming", True, True, 1_800_000_000), ("Muster Beat", None, False, False, None)]
    assert (await client.get("/api/station/alarms/ruf-9/answers", headers=bearer(key_of("wall")))).status_code == 404


async def test_the_station_lists_the_last_alarms_without_names(crew, client, db, monkeypatch):
    configure(monkeypatch, consumer_keys=consumer("wall", "read"))
    await _put(db, crew["anna"], crew["beat"])
    await _put(db, crew["cleo"], mode="shadow", minutes=-60 * 7, alarm_id="ruf-probe")
    await _put(db, crew["anna"], minutes=-60 * 24 * 20, alarm_id="ruf-alt")
    anna = await sign_in(db, crew["anna"])
    await anna.put("/api/crew/alarms/ruf-1/answer", json={"answer": "coming", "at": _at(0)})

    async def listed(**query: int) -> list[dict]:
        r = await client.get("/api/station/alarms", params=query, headers=bearer(key_of("wall")))
        assert "Muster" not in r.text
        return r.json()

    first, second = await listed()
    assert (first["id"], first["counts"]) == ("ruf-1", {"coming": 1, "not_coming": 0, "open": 1})
    assert first["first_answer_at"] and second["first_answer_at"] is None
    assert (second["id"], second["mode"]) == ("ruf-probe", "shadow")
    assert len(await listed(days=30)) == 3
    assert [a["id"] for a in await listed(open=1)] == ["ruf-1"]
