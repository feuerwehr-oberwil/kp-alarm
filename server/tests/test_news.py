"""Quiet pushes: the outbox, the reminder of a Termin, and what changed about one."""

import asyncio
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text, update

from app import outbox, restore, ringing
from app.crew import agenda, calendar
from app.crew.schemas import EventOut
from app.models import Outbox
from app.station import changes, files, index
from tests.google import decrypt
from tests.support import SOURCE_KEY, bearer, configure, group, publish, read_files, set_groups, sign_in, until
from tests.test_intake import fire

ZURICH = ZoneInfo("Europe/Zurich")
#: a Monday at noon
NOON = datetime(2027, 1, 11, 12, 0, tzinfo=ZURICH)


@pytest.fixture
def clock(monkeypatch):
    """``clock.shown`` is the time for the files and everything quiet."""

    class Clock(datetime):
        shown = NOON

        @classmethod
        def now(cls, tz=None):
            return cls.shown.astimezone(tz)

    for module in (agenda, changes, files, index, outbox):
        monkeypatch.setattr(module, "datetime", Clock)
    return Clock


async def _send() -> None:
    await outbox.tick(ringing.sender())


def _got(google) -> dict[str, list[tuple[str, str]]]:
    """Phone → (title, text) of each message since the last call."""
    got = defaultdict(list)
    for message in google.messages:
        said = decrypt(message["data"])
        assert message["data"]["k"] == "message"
        got[message["token"].removeprefix("token-")].append((said["title"], said["text"]))
    google.messages.clear()
    return got


async def _states(db) -> dict[str, list[str]]:
    rows = await db.execute(select(Outbox.key, Outbox.state).order_by(Outbox.id))
    of = defaultdict(list)
    for key, state in rows:
        of[key.partition(":")[0]].append(state)
    await db.rollback()
    return of


# --- a Mitteilung -------------------------------------------------------------------------------


@pytest.fixture
async def officer(village, db):
    """Dora writes to the group «all»: Anna, Beat and Carla."""
    await set_groups(
        db, [group("officers", "4", kind="function"), group("all", "1", "2", "3"), group("g1", "1", codes=["RIC-1"])]
    )
    return await sign_in(db, village["dora"])


async def _write(officer, **over) -> dict:
    r = await officer.post("/api/crew/messages", json={"title": "Sperrung", "group_keys": ["all"], **over})
    assert r.status_code == 201, r.text
    return r.json()


async def test_who_left_is_named_and_the_others_get_the_message(officer, google, village, db):
    village["beat"].is_active = False
    await db.commit()
    sent = await _write(officer)
    assert (sent["recipients"], sent["left"]) == (2, ["Muster Beat"])
    # Carla leaves between the writing and the sending, Anna is switched off by an admin
    village["carla"].is_active = False
    await db.commit()
    await _send()
    assert set(_got(google)) == {"anna"}
    people = (await officer.get(f"/api/crew/messages/{sent['id']}/answers")).json()["people"]
    assert {p["name"]: p["push"] for p in people} == {"Muster Anna": "sent", "Muster Carla": "left"}


async def test_who_is_switched_off_gets_nothing(officer, google, village, db):
    village["anna"].rings = False
    await db.commit()
    await _write(officer)
    await _send()
    assert set(_got(google)) == {"beat", "carla"}
    assert sorted((await _states(db))["message"]) == ["sent", "sent", "switched_off"]


async def test_a_message_waits_through_a_restart_and_goes_once(officer, google):
    await _write(officer)
    await google.restart()
    await asyncio.gather(_send(), _send())  # two processes, as during a deploy
    await _send()
    assert {phone: len(said) for phone, said in _got(google).items()} == {"anna": 1, "beat": 1, "carla": 1}


async def test_a_push_that_google_may_have_is_never_sent_again(officer, google, db):
    """The answer to Anna's is lost with the process; Google refused Beat's for the moment."""
    google.lost = {"anna"}
    await _write(officer)
    sending = asyncio.create_task(_send())
    await until(lambda: len(google.messages) == 3)
    sending.cancel()
    await asyncio.gather(sending, return_exceptions=True)
    google.lost = set()
    await _send()
    assert {phone: len(said) for phone, said in _got(google).items()} == {"anna": 1, "beat": 1, "carla": 1}
    assert sorted((await _states(db))["message"]) == ["sent", "sent", "unsure"]


async def test_a_killed_process_never_doubles_a_push(officer, google, db):
    await _write(officer)
    await db.execute(update(Outbox).values(state="sending", changed_at=datetime.now(UTC) - outbox.GONE * 2))
    await db.commit()
    await _send()
    assert _got(google) == {} and (await _states(db))["message"] == ["unsure"] * 3


async def test_what_google_did_not_take_is_tried_again(officer, google, db, monkeypatch):
    monkeypatch.setattr("app.sending.sender.SEND_LIMIT_S", 0)
    await _write(officer)
    await _send()
    assert _got(google) == {} and (await _states(db))["message"] == ["waiting"] * 3
    monkeypatch.undo()
    configure(monkeypatch, push_mode="live", fcm_service_account=google._account)
    await db.execute(update(Outbox).values(due_at=datetime.now(UTC)))
    await db.commit()
    await _send()
    assert set(_got(google)) == {"anna", "beat", "carla"}


async def test_an_alarm_goes_before_every_message(officer, client, google, db):
    google.hangs = {"anna"}
    r = await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))
    assert r.json()["phones"] == 1
    await _write(officer)
    await _send()
    assert google.took() == [] and (await _states(db))["message"] == ["waiting"] * 3
    google.hangs = set()
    await google.settled()
    assert google.took() == [("anna", "alarm")]
    await _send()
    assert set(_got(google)) == {"anna", "beat", "carla"}


async def test_no_message_of_a_copy_goes_out(officer, google, db):
    await _write(officer)
    await _restore(db)
    await _send()
    assert _got(google) == {} and (await _states(db))["message"] == ["expired"] * 3


async def _restore(db) -> None:
    for statement in filter(str.strip, restore.after(datetime.now(UTC)).split(";")):
        await db.execute(text(statement.replace(":", r"\:")))
    await db.commit()


def test_a_restore_marks_the_row_that_the_outbox_reads():
    assert restore.OUTBOX == outbox.RESTORED


# --- Termine --------------------------------------------------------------------------------------


def _termin(uid: str, *who: str, start: datetime, **over) -> dict:
    return {
        "uid": uid,
        "title": "Übung",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=2)).isoformat(),
        "all_day": False,
        "place": "Beispielweg 1",
        "text": "",
        "cancelled": False,
        "attachments": [],
        "people": list(who),
        "notes": [],
        **over,
    }


TOMORROW = datetime(2027, 1, 12, 19, 0, tzinfo=ZURICH)


@pytest.fixture
def read(db, tmp_path, monkeypatch, google, village, clock):
    """Read a file with these Termine, and send what is due."""

    async def run(*events: dict, state: str = "applied", **how) -> dict[str, list[tuple[str, str]]]:
        configure(monkeypatch, station_index_url=publish(tmp_path, at=clock.shown, agenda=list(events)))
        assert (await read_files(db, **how))["agenda"]["state"] == state
        await _send()
        return _got(google)

    return run


async def _evening(db, google) -> dict[str, list[tuple[str, str]]]:
    await agenda.remind(db)
    await db.commit()
    await _send()
    return _got(google)


async def test_the_reminder_goes_once_the_evening_before(read, db, google, clock, village):
    note = [{"external_id": "2", "text": "Fahrer"}]
    later = _termin("spaeter", "1", start=TOMORROW + timedelta(days=1))
    off = _termin("weg", "1", start=TOMORROW, cancelled=True)
    mine = _termin("a", "1", "2", start=TOMORROW, notes=note)
    await read(mine, later, off)
    clock.shown = NOON.replace(hour=17, minute=59)
    assert await _evening(db, google) == {}
    clock.shown = NOON.replace(hour=19, minute=30)  # the server stood still at six
    said = ("Morgen: Übung", "Di 12.01., 19:00 Uhr, Beispielweg 1")
    assert await _evening(db, google) == {"anna": [said], "beat": [(said[0], f"{said[1]}\nFahrer")]}
    await google.restart()
    # another file, in which one more is invited
    await read({**mine, "people": ["1", "2", "3"], "text": "Neu"}, later, off)
    assert await _evening(db, google) == {}


async def test_a_late_server_wakes_nobody_with_a_reminder(read, db, google, clock):
    await read(_termin("a", "1", start=TOMORROW))
    clock.shown = NOON.replace(hour=21)
    assert await _evening(db, google) == {}


async def test_a_whole_day_is_reminded_the_day_before_in_the_zone_of_the_station(read, db, google, clock):
    start = datetime(2027, 1, 11, 23, 0, tzinfo=UTC)  # Tuesday at midnight there
    await read(_termin("a", "1", start=start, all_day=True))
    clock.shown = NOON.replace(hour=18)
    assert await _evening(db, google) == {"anna": [("Morgen: Übung", "Di 12.01., Beispielweg 1")]}


async def test_a_change_is_told_once_to_who_knew_the_termin(read, village):
    a, b = _termin("a", "1", "2", start=TOMORROW), _termin("b", "1", start=TOMORROW + timedelta(days=2), title="Kurs")
    assert await read(a, b) == {}
    moved = {
        **a,
        "start": (TOMORROW + timedelta(days=1)).isoformat(),
        "end": (TOMORROW + timedelta(days=2)).isoformat(),
    }
    moved |= {"people": ["1", "2", "3"]}  # Carla is new, and never knew the old day
    new = "Verschoben: Übung"
    words = "Neu: Mi 13.01., 19:00 Uhr, Beispielweg 1\nBisher: Di 12.01., 19:00 Uhr, Beispielweg 1"
    gone = {**b, "cancelled": True, "place": "Magazin"}
    both = f"{new}\n{words}\n\nAbgesagt: Kurs\nDo 14.01., 19:00 Uhr, Beispielweg 1"
    assert await read(moved, gone) == {"anna": [("2 Termine geändert", both)], "beat": [(new, words)]}
    assert await read(moved, gone, _termin("c", "4", start=TOMORROW)) == {}


@pytest.mark.parametrize(
    "days, over",
    [
        (1, {"text": "Neu", "title": "Übung Atemschutz"}),
        (1, {"place": " beispielweg  1"}),
        (1, {"end": (TOMORROW + timedelta(hours=3)).isoformat()}),
        (8, {"cancelled": True}),
        (8, {"place": "Magazin"}),
        (-1, {"cancelled": True}),
    ],
)
async def test_small_far_and_past_changes_tell_nobody(read, days, over):
    termin = _termin("a", "1", start=NOON + timedelta(days=days))
    others = [_termin(f"o{n}", "1", start=TOMORROW) for n in range(5)]
    await read(termin, *others)
    assert await read({**termin, **over}, *others) == {}


async def test_an_empty_or_held_file_cancels_nothing(read):
    termine = [_termin(f"t{n}", "1", "2", start=TOMORROW + timedelta(hours=n)) for n in range(5)]
    await read(*termine)
    assert await read(state="held") == {}
    cancelled = [{**t, "cancelled": True} for t in termine]
    assert await read(*cancelled, state="held") == {}
    # also not when an admin takes the empty one
    assert await read(release=True) == {}


async def test_changes_of_the_night_wait_and_are_one_notice_by_the_last_file(read, clock, google):
    a, b = _termin("a", "1", start=TOMORROW), _termin("b", "2", start=TOMORROW)
    others = [_termin(f"o{n}", "1", "2", start=TOMORROW + timedelta(days=30)) for n in range(9)]
    await read(a, b, *others)
    clock.shown = NOON.replace(hour=23)
    assert await read({**a, "place": "Magazin"}, {**b, "cancelled": True}, *others) == {}
    assert await read({**a, "place": "Schulhaus"}, b, *others) == {}  # Beat's takes place after all
    clock.shown = NOON.replace(hour=7) + timedelta(days=1)
    await _send()
    words = "Neu: Di 12.01., 19:00 Uhr, Schulhaus\nBisher: Di 12.01., 19:00 Uhr, Beispielweg 1"
    assert _got(google) == {"anna": [("Verschoben: Übung", words)]}


async def test_after_a_restore_nothing_is_told_twice(read, db, google, clock):
    a = _termin("a", "1", start=TOMORROW)
    await read(a)
    await _restore(db)
    await db.execute(text("update door_states set last_attempt = :now where door like 'outbox%'"), {"now": NOON})
    await db.commit()
    # the lost server read this file, told of it, and sent the reminder of this evening
    assert await read({**a, "place": "Magazin"}) == {}
    clock.shown = NOON.replace(hour=18)
    assert await _evening(db, google) == {}
    clock.shown = NOON + timedelta(hours=8)
    assert list(await read({**a, "place": "Schulhaus"})) == ["anna"]


async def test_a_notice_that_fails_does_not_stop_the_file(read, db, monkeypatch):
    a = _termin("a", "1", start=TOMORROW)
    await read(a)
    monkeypatch.setattr(changes, "_change", lambda *_: 1 / 0)
    assert await read({**a, "place": "Magazin"}) == {}
    assert (await files.stored(db, "agenda")).doc["events"][0]["place"] == "Magazin"


# --- the calendar ---------------------------------------------------------------------------------


@pytest.mark.parametrize("start, evening", [(TOMORROW, date(2027, 1, 11)), (NOON.replace(month=7), date(2027, 7, 10))])
def test_the_calendar_reminds_at_six_the_evening_before(start, evening):
    event = EventOut.model_validate({**_termin("a", start=start.astimezone(UTC)), "note": None})
    at = datetime.combine(evening, datetime.min.time(), ZURICH).replace(hour=18)
    assert f"TRIGGER;VALUE=DATE-TIME:{at.astimezone(UTC):%Y%m%dT%H%M%SZ}\r\n" in calendar.render([event], NOON)


def test_a_whole_day_in_the_calendar_is_the_day_of_the_station():
    start = datetime(2027, 1, 11, 23, 0, tzinfo=UTC)
    event = {**_termin("a", start=start, all_day=True), "end": (start + timedelta(hours=24)).isoformat(), "note": None}
    body = calendar.render([EventOut.model_validate(event)], NOON)
    assert "DTSTART;VALUE=DATE:20270112" in body and "DTEND;VALUE=DATE:20270113" in body


async def test_a_cancelled_termin_says_so_in_the_calendar_and_does_not_remind(read, client, db, village):
    await read(_termin("a", "1", start=TOMORROW, cancelled=True))
    anna = await sign_in(db, village["anna"])
    url = (await anna.post("/api/crew/calendar-token")).json()["url"]
    body = (await client.get(url[url.index("/api/") :])).text
    assert "SUMMARY:Abgesagt: Übung" in body and "STATUS:CANCELLED" in body and "VALARM" not in body
