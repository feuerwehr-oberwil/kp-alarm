"""Quiet pushes: the outbox, the reminder of a Termin, and what changed about one."""

import asyncio
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select, text, update

from app import main, outbox, quiet, restore, ringing
from app.crew import agenda, calendar
from app.crew.schemas import EventOut
from app.db import sessions
from app.models import Device, Outbox, Person
from app.sending import sender as sending
from app.station import changes, files, index
from tests.google import GONE, decrypt
from tests.support import (
    SOURCE_KEY,
    as_restored,
    bearer,
    configure,
    group,
    publish,
    read_files,
    set_groups,
    sign_in,
    until,
)
from tests.test_intake import fire, later
from tests.test_rings import iphone  # noqa: F401 – a fixture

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

    for module in (agenda, changes, files, index, outbox, quiet):
        monkeypatch.setattr(module, "datetime", Clock)
    return Clock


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
    await google.quiet()
    assert set(_got(google)) == {"anna"}
    people = (await officer.get(f"/api/crew/messages/{sent['id']}/answers")).json()["people"]
    assert {p["name"]: p["push"] for p in people} == {"Muster Anna": "sent", "Muster Carla": "left"}


async def test_who_is_switched_off_gets_nothing(officer, google, village, db):
    village["anna"].rings = False
    await db.commit()
    await _write(officer)
    await google.quiet()
    assert set(_got(google)) == {"beat", "carla"}
    assert sorted((await _states(db))["message"]) == ["sent", "sent", "switched_off"]


async def test_a_message_waits_through_a_restart_and_goes_once(officer, google):
    await _write(officer)
    await google.restart()
    await asyncio.gather(google.quiet(), google.quiet())  # two processes, as during a deploy
    await google.quiet()
    assert {phone: len(said) for phone, said in _got(google).items()} == {"anna": 1, "beat": 1, "carla": 1}


@pytest.mark.parametrize("change", ["left", "switched off", "muted", "signed out", "too late"])
async def test_what_changes_while_the_agenda_is_read_counts(read, clock, village, db, google, monkeypatch, change):
    await read(_termin("a", "1", start=TOMORROW))
    clock.shown = NOON.replace(hour=20, minute=59, second=59)
    await agenda.remind(db)
    await db.commit()
    stored = files.stored

    async def slow(session, kind):
        async with sessions.begin() as other:
            anna = await other.get(Person, village["anna"].id)
            phone = await other.get(Device, "phone-anna")
            if change == "left":
                anna.is_active = False
            elif change == "switched off":
                anna.rings = False
            elif change == "muted":
                phone.muted = True
            elif change == "signed out":
                await other.delete(phone)
            else:
                clock.shown += timedelta(seconds=2)
        return await stored(session, kind)

    monkeypatch.setattr(files, "stored", slow)
    await google.quiet()
    assert _got(google) == {}


async def test_the_sign_in_of_the_quiet_pushes_is_their_own(officer, client, google, iphone, monkeypatch):  # noqa: F811
    """Google refuses it for them, and the next one stalls. An alarm, its repeat and its end go out all the same."""
    alarms = iphone._fcm
    await alarms.warm()
    token, stalled = (alarms._token, alarms._expires), asyncio.Event()

    async def stall(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com" and google._quiet._token:
            stalled.set()
            await asyncio.Future()
        return await google._handle(request)

    google._quiet._client = httpx.AsyncClient(transport=httpx.MockTransport(stall))
    google.answers = {"anna": [(401, {})]}
    await _write(officer)
    await google.quiet()
    await _write(officer)
    slow = asyncio.create_task(google.quiet())
    await asyncio.wait_for(stalled.wait(), 1)
    google.messages.clear()
    alarm = (await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))).json()
    await asyncio.wait_for(google.settled(), 1)
    assert google.rings() == [("anna", 1)]
    later(monkeypatch, 36)
    await iphone.take()
    await asyncio.wait_for(google.settled(), 1)
    assert google.rings() == [("anna", 2)]
    await iphone.end(alarm["alarm_id"], "", alarm["rev"])
    await asyncio.wait_for(google.settled(), 1)
    assert google.took() == [("anna", "ended")]
    assert (alarms._token, alarms._expires) == token and not slow.done()
    slow.cancel()
    await asyncio.gather(slow, return_exceptions=True)


async def test_a_quiet_push_writes_nothing_about_a_phone(officer, google, db, village):
    """A receipt of an alarm would wait for it."""
    google.answers = {"anna": [GONE]}
    await _write(officer)
    await google.quiet()
    assert await db.scalar(select(Device.push_token).where(Device.id == "phone-anna")) == "token-anna"
    assert sorted((await _states(db))["message"]) == ["failed", "sent", "sent"]


async def test_a_gateway_between_google_and_us_doubles_no_push(officer, google, db):
    google.answers = {"anna": [(504, {})]}
    await _write(officer)
    await google.quiet()
    assert set(_got(google)) == {"beat", "carla"}
    assert sorted((await _states(db))["message"]) == ["sent", "sent", "unsure"]


async def test_slow_quiet_pushes_hold_up_no_alarm_and_no_repeat(
    officer,
    client,
    iphone,  # noqa: F811
    google,
    monkeypatch,
):
    """Not by the places at Google, nor by the last step of the database."""
    google.hangs = {"beat", "carla"}
    monkeypatch.setattr(sending, "BACKGROUND", 0)
    for _ in range(quiet.LOT):
        await _write(officer)
    slow = asyncio.create_task(google.quiet())
    await until(lambda: [m["token"] for m in google.messages] == ["token-anna"])
    google.messages.clear()
    free = iphone._places._free
    assert (await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))).is_success
    await asyncio.wait_for(google.settled(), 1)
    assert google.rings() == [("anna", 1)]
    later(monkeypatch, 36)
    await iphone.take()
    await asyncio.wait_for(google.settled(), 1)
    assert google.rings() == [("anna", 2)] and iphone._places._free == free and not slow.done()
    google.hangs = set()
    await slow


async def test_the_end_of_the_server_hands_the_alarms_over_first(officer, google, monkeypatch):
    """Also while the last write of the quiet pushes hangs."""
    handed_over = asyncio.Event()

    async def idle(*_: object) -> None:
        await asyncio.Future()

    async def stop() -> None:
        handed_over.set()

    def client(**_: object) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(google._handle))

    monkeypatch.setattr(main.jobs, "run", idle)
    monkeypatch.setattr(main.heartbeat, "run", idle)
    monkeypatch.setattr(main, "every_minute", idle)
    monkeypatch.setattr(ringing, "stop", stop)
    monkeypatch.setattr(quiet, "_keep", idle)
    monkeypatch.setattr(quiet, "SHUTDOWN_S", 0.3)
    monkeypatch.setattr(quiet, "httpx", SimpleNamespace(AsyncClient=client, Timeout=httpx.Timeout))
    google.lost = {"anna"}
    await _write(officer)
    life = main.lifespan(main.app)
    await life.__aenter__()
    await until(lambda: google.messages)
    end = asyncio.create_task(life.__aexit__(None, None, None))
    await asyncio.wait_for(handed_over.wait(), 0.2)
    await asyncio.wait_for(end, 2)


async def test_a_push_that_google_may_have_is_never_sent_again(officer, google, db):
    """The answer to Anna's is lost with the process; Google refused Beat's for the moment."""
    google.lost = {"anna"}
    await _write(officer)
    sending = asyncio.create_task(google.quiet())
    await until(lambda: len(google.messages) == 3)
    sending.cancel()
    await asyncio.gather(sending, return_exceptions=True)
    google.lost = set()
    await google.quiet()
    assert {phone: len(said) for phone, said in _got(google).items()} == {"anna": 1, "beat": 1, "carla": 1}
    assert sorted((await _states(db))["message"]) == ["sent", "sent", "unsure"]


async def test_one_process_sends_at_a_time(officer, google, db):
    google.hangs = {"anna"}
    await _write(officer)
    first = asyncio.create_task(google.quiet())
    await until(lambda: len(google.messages) == 2)
    await asyncio.wait_for(google.quiet(), 1)  # and leaves alone what the first has on its way
    google.hangs = set()
    await first
    assert set(_got(google)) == {"anna", "beat", "carla"}
    assert (await _states(db))["message"] == ["sent"] * 3


async def test_a_killed_process_never_doubles_a_push(officer, google, db):
    await _write(officer)
    await db.execute(update(Outbox).values(state="sending"))
    await db.commit()
    await google.quiet()
    assert _got(google) == {} and (await _states(db))["message"] == ["unsure"] * 3


async def test_what_google_did_not_take_is_tried_again(officer, google, db):
    google.answers = {name: [(429, {})] for name in ("anna", "beat", "carla")}
    await _write(officer)
    await google.quiet()
    await google.quiet()
    assert _got(google) == {} and (await _states(db))["message"] == ["waiting"] * 3
    await db.execute(update(Outbox).values(due_at=datetime.now(UTC)))
    await db.commit()
    await google.quiet()
    assert set(_got(google)) == {"anna", "beat", "carla"}


async def test_an_alarm_goes_before_every_message(officer, client, google, db):
    google.hangs = {"anna"}
    r = await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))
    assert r.json()["phones"] == 1
    await _write(officer)
    await google.quiet()
    assert google.took() == [] and (await _states(db))["message"] == ["waiting"] * 3
    google.hangs = set()
    await google.settled()
    assert google.took() == [("anna", "alarm")]
    await google.quiet()
    assert set(_got(google)) == {"anna", "beat", "carla"}


async def test_no_message_of_a_copy_goes_out(officer, google, db):
    await _write(officer)
    await as_restored(db)
    await google.quiet()
    assert _got(google) == {} and (await _states(db))["message"] == ["expired"] * 3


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
        await google.quiet()
        return _got(google)

    return run


async def _evening(db, google) -> dict[str, list[tuple[str, str]]]:
    await agenda.remind(db)
    await db.commit()
    await google.quiet()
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
    await google.quiet()
    words = "Neu: Di 12.01., 19:00 Uhr, Schulhaus\nBisher: Di 12.01., 19:00 Uhr, Beispielweg 1"
    assert _got(google) == {"anna": [("Verschoben: Übung", words)]}


@pytest.mark.parametrize("took", [True, False])
async def test_a_second_move_while_the_first_is_on_its_way(read, clock, db, google, monkeypatch, tmp_path, took):
    """One notice from the first place to the last when Google did not take the first one, else one after the other."""
    a = _termin("a", "1", start=TOMORROW)
    await read(a)
    once = google._quiet.once

    async def meanwhile(body: dict) -> str:
        monkeypatch.setattr(google._quiet, "once", once)
        second = publish(tmp_path, at=clock.shown, agenda=[{**a, "place": "Schulhaus"}])
        configure(monkeypatch, station_index_url=second)
        await read_files(db)
        return await once(body) if took else "waiting"

    monkeypatch.setattr(google._quiet, "once", meanwhile)
    first = (await read({**a, "place": "Magazin"})).get("anna", [])
    clock.shown += timedelta(minutes=2)
    await google.quiet()
    told = [text.replace("Di 12.01., 19:00 Uhr, ", "") for _, text in first + _got(google)["anna"]]
    if took:
        assert told == ["Neu: Magazin\nBisher: Beispielweg 1", "Neu: Schulhaus\nBisher: Magazin"]
    else:
        assert told == ["Neu: Schulhaus\nBisher: Beispielweg 1"]


async def test_after_a_restore_nothing_is_told_twice(read, db, google, clock):
    a = _termin("a", "1", start=TOMORROW)
    await read(a)
    await as_restored(db)
    await db.execute(text("update door_states set last_attempt = :now where door like 'outbox%'"), {"now": NOON})
    await db.commit()
    # the lost server read this file, told of it, and sent the reminder of this evening
    assert await read({**a, "place": "Magazin"}) == {}
    clock.shown = NOON.replace(hour=18)
    assert await _evening(db, google) == {}
    clock.shown = NOON + timedelta(hours=8)
    assert list(await read({**a, "place": "Schulhaus"})) == ["anna"]


async def test_a_notice_that_could_not_be_stored_is_told_by_the_next_run(read, db, google, monkeypatch):
    a = _termin("a", "1", start=TOMORROW)
    await read(a)
    with monkeypatch.context() as broken:
        broken.setattr(outbox, "add", AsyncMock(side_effect=TimeoutError))
        assert await read({**a, "place": "Magazin"}, state="refused") == {}
        assert (await files.stored(db, "agenda")).doc["events"][0]["place"] == "Beispielweg 1"
        await db.rollback()
    assert list(await read({**a, "place": "Magazin"})) == ["anna"]


async def test_who_is_not_invited_any_more_hears_no_move_but_the_cancellation_of_before(read, clock, google):
    """All of it in the night, so it waits."""
    a, b = (_termin(uid, "1", "2", start=TOMORROW) for uid in "ab")
    c = _termin("c", "1", "2", start=TOMORROW, title="Kurs")
    others = [_termin(f"o{n}", "1", "2", start=TOMORROW + timedelta(days=30)) for n in range(29)]
    await read(a, b, c, *others)
    clock.shown = NOON.replace(hour=23)
    moved, moved_too = {**a, "place": "Magazin"}, {**b, "place": "Magazin"}
    off = {**c, "cancelled": True}
    assert await read(moved, moved_too, off, *others) == {}
    # Beat is out of both moved ones, and then one of them is cancelled too
    alone = [{**t, "people": ["1"]} for t in (moved, moved_too, off)]
    assert await read(*alone, *others) == {}
    assert await read(alone[0], {**alone[1], "cancelled": True}, alone[2], *others) == {}
    clock.shown = NOON.replace(hour=7) + timedelta(days=1)
    await google.quiet()
    got = _got(google)
    assert got["beat"] == [("Abgesagt: Kurs", "Di 12.01., 19:00 Uhr, Beispielweg 1")]
    assert got["anna"][0][0] == "3 Termine geändert"


async def test_a_reminder_that_waits_goes_by_the_file_of_now(read, db, google, clock):
    a, b = _termin("a", "1", "2", start=TOMORROW), _termin("b", "3", start=TOMORROW)
    others = [_termin(f"o{n}", "1", "2", start=TOMORROW + timedelta(days=30)) for n in range(9)]
    await read(a, b, *others)
    clock.shown = NOON.replace(hour=18)
    await agenda.remind(db)
    await db.commit()
    got = await read({**a, "people": ["1"]}, {**b, "cancelled": True}, *others)
    assert {phone: [title for title, _ in said] for phone, said in got.items()} == {
        "anna": ["Morgen: Übung"],
        "carla": ["Abgesagt: Übung"],
    }


def test_a_move_within_the_hour_that_comes_twice_is_told():
    old, new = (_termin("a", start=datetime(2027, 10, 31, 2, 30, tzinfo=ZURICH, fold=fold)) for fold in (0, 1))
    assert changes._change(old, new, datetime(2027, 10, 30, tzinfo=UTC))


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
