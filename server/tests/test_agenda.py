"""Termine, their calendar and messages."""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select, text

from app.crew import agenda, calendar, messages
from app.crew.schemas import EventOut
from app.db import sessions
from app.main import without_secrets
from app.models import DoorState, Identity, Message, Outbox, Snapshot
from app.station import files, index
from tests.support import (
    FIXTURES,
    admin_browser,
    bearer,
    browser,
    configure,
    consumer,
    key_of,
    person,
    publish,
    read_files,
    sign_in,
)

PDF = b"%PDF-1.4 Musterdorf\n"
ZURICH = ZoneInfo("Europe/Zurich")
POLLS, NOTICES = bearer(key_of("polls")), bearer(key_of("wall"))


@pytest.fixture
async def crew(client, db, tmp_path, monkeypatch):
    """Nine people and the example files of an exporter, read as they are."""
    who = {str(n): await person(db, f"Muster {n}", str(n)) for n in range(1, 10)}
    content = {k: (FIXTURES / f"{k}.json").read_bytes() for k in ("groups", "agenda")}
    configure(monkeypatch, station_index_url=publish(tmp_path, **content))
    attached = json.loads(content["agenda"])["events"][0]["attachments"][0]["url_path"]
    (tmp_path / attached).write_bytes(PDF)
    assert {v["state"] for k, v in (await files.run(db)).items() if k in content} == {"applied"}
    return who


def _event(uid: str, *who: str, days: float = 7, **over: Any) -> dict[str, Any]:
    start = datetime.now(ZURICH) + timedelta(days=days)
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


# --- Termine ----------------------------------------------------------------------------------


async def test_a_member_reads_their_own_termine_and_only_their_own_line(crew, db):
    one, three, nine = [await sign_in(db, crew[n]) for n in ("1", "3", "9")]
    assert [e["title"] for e in (await one.get("/api/crew/events")).json()] == ["Übung"]
    r = await three.get("/api/crew/events")
    assert [(e["title"], e["note"]) for e in r.json()] == [
        ("Übung", None),
        ("Fahrschule", "Fahrlehrer · Fahrzeug 2 · 18:30–19:30"),
    ]
    assert "19:00–19:30" not in r.text  # the line of the other person
    assert "url_path" not in r.text and "people" not in r.json()[0]
    assert (await nine.get("/api/crew/events")).json() == []


async def test_an_attachment_opens_for_who_is_invited(crew, db, tmp_path):
    one, four = [await sign_in(db, crew[n]) for n in ("1", "4")]
    event = (await one.get("/api/crew/events")).json()[0]
    path = f"/api/crew/events/{event['uid']}/attachments/{event['attachments'][0]}"
    r = await one.get(path)
    assert r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert (await four.get(path)).status_code == 404
    assert (await one.get(path + "x")).status_code == 404
    next(tmp_path.glob("aufgebot-*")).write_bytes(PDF + b"changed")
    assert (await one.get(path)).status_code == 502


async def test_an_attachment_never_redirects_out_of_the_folder(crew, db, monkeypatch):
    one = await sign_in(db, crew["1"])
    event = (await one.get("/api/crew/events")).json()[0]
    asked: list[str] = []

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if len(asked) > 1:
            return httpx.Response(200, content=PDF, request=request)
        return httpx.Response(302, headers={"location": "https://evil.example.org/x.pdf"}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    configure(monkeypatch, station_index_url="https://data.example.org/station/index.json")
    path = f"/api/crew/events/{event['uid']}/attachments/{event['attachments'][0]}"
    assert (await one.get(path)).status_code == 502 and asked == ["data.example.org"]


async def test_a_slow_publisher_holds_nothing_up(crew, db, monkeypatch):
    """The whole file has a time limit, and no transaction is open meanwhile."""
    open_ones: list[int] = []

    async def drop() -> AsyncIterator[bytes]:
        while True:
            yield b"x"
            await asyncio.sleep(0.02)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        async with sessions() as other:
            idle = "select count(*) from pg_stat_activity where datname = current_database() and state like 'idle in%'"
            open_ones.append(await other.scalar(text(idle)))
        return httpx.Response(200, content=drop(), request=request)

    one = await sign_in(db, crew["1"])
    event = (await one.get("/api/crew/events")).json()[0]
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    monkeypatch.setattr(index, "LIMIT_S", 1)
    configure(monkeypatch, station_index_url="https://data.example.org/station/index.json")
    await db.commit()
    await files.run(db)
    door = await db.get_one(DoorState, "people", populate_existing=True)
    assert door.last_error == "not readable (TimeoutError)"
    await db.commit()
    assert (await one.get(f"/api/crew/events/{event['uid']}/attachments/{event['attachments'][0]}")).status_code == 502
    assert open_ones == [0, 0]


@pytest.mark.parametrize("path", ["../secret.pdf", "/etc/passwd", "https://evil.example.org/x.pdf", "a/../../b", ".."])
def test_an_attachment_stays_in_the_stations_folder(path):
    event = _event("a", "1", attachments=[{"name": "x.pdf", "url_path": path, "sha256": "0" * 64}])
    doc = {"schema": "agenda-snapshot/1", "generated_at": "2026-12-01T00:00:00+01:00", "provider": "musterdorf"}
    raw = json.dumps({**doc, "complete": True, "count": 1, "events": [event]}).encode()
    with pytest.raises(files.RefusedError):
        files._parse("agenda", files.AgendaFile, raw)


async def test_a_file_that_lost_coming_termine_is_held(client, db, tmp_path, monkeypatch):
    past, coming = _event("alt", "1", days=-3), [_event(f"neu-{n}", "1", "2") for n in range(10)]

    async def _read(events: list[dict]) -> str:
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=events))
        return (await files.run(db))["agenda"]["state"]

    assert await _read([past, *coming]) == "applied"
    assert await _read(coming) == "applied"  # what is over may go
    assert await _read(coming[:2]) == "held"
    assert await _read([]) == "held"


async def test_a_file_that_cancels_many_termine_waits_for_an_admin(client, db, tmp_path, monkeypatch):
    anna = await sign_in(db, await person(db, "Muster Anna", "1"))
    coming = [_event(f"neu-{n}", "1", "2") for n in range(10)]

    async def _read(cancelled: int, events: list[dict] = coming, **how: bool) -> str:
        said = [{**e, "cancelled": n < cancelled} for n, e in enumerate(events)]
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=said))
        return (await read_files(db, **how))["agenda"]["state"]

    async def _cancelled() -> int:
        return sum(e["cancelled"] for e in (await anna.get("/api/crew/events")).json())

    assert await _read(0) == "applied"
    assert await _read(2) == "applied"  # 20 %
    assert await _read(3) == "applied"  # the two of before are no change
    assert await _read(8) == "held" and await _cancelled() == 3
    assert await _read(8, release=True) == "applied" and await _cancelled() == 8
    assert await _read(8) == "applied"
    # what was cancelled may leave the file, and one of the last two is still a single one
    assert await _read(0, coming[8:]) == "applied"
    assert await _read(1, coming[8:]) == "applied"
    assert await _read(2, coming[8:]) == "applied"


async def test_the_one_page_shows_what_is_next(client, db, tmp_path, monkeypatch):
    anna = await person(db, "Muster Anna", "1")
    events = [_event(f"e{n}", "1", days=n) for n in range(-2, 8) if n]
    configure(monkeypatch, station_index_url=publish(tmp_path, agenda=events))
    await files.run(db)
    me = (await (await sign_in(db, anna)).get("/api/crew/me")).json()
    assert [e["uid"] for e in me["next_events"]] == ["e1", "e2", "e3", "e4", "e5"]
    assert me["messages"] == [] and me["has_calendar"] is False


# --- the calendar -----------------------------------------------------------------------------


def _unfold(body: str) -> list[str]:
    return body.replace("\r\n ", "").split("\r\n")


async def test_the_calendar_has_the_own_termine_only(crew, db):
    three = await sign_in(db, crew["3"])
    url = (await three.post("/api/crew/calendar-token")).json()["url"]
    path = url[url.index("/api/") :]
    async with browser() as program:  # no cookie
        r = await program.get(path)
        assert r.headers["content-type"].startswith("text/calendar")
        lines = _unfold(r.text)
        assert [line for line in lines if line.startswith("UID:")] == [
            "UID:00000001-0000-4000-8000-000000000000",
            "UID:00000003-0000-4000-8000-000000000000",
        ]
        assert "DTSTART:20270112T180000Z" in lines
        about = next(line for line in lines if "Fahrlehrer" in line)
        assert about.startswith("DESCRIPTION:Fahrlehrer · Fahrzeug 2 · 18:30–19:30\\n\\nBitte")
        assert "19:00–19:30" not in r.text

        four = await sign_in(db, crew["4"])
        other = (await four.post("/api/crew/calendar-token")).json()["url"]
        body = (await program.get(other[other.index("/api/") :])).text
        assert "STATUS:CANCELLED" in body and body.count("BEGIN:VEVENT") == 2

        # the address opens nothing else, a new one ends it, and so does leaving the roster
        secret = path.rsplit("/", 1)[1].removesuffix(".ics")
        assert (await program.get("/api/crew/me", headers={"Cookie": f"crew_session={secret}"})).status_code == 401
        assert (await three.get("/api/crew/me")).json()["has_calendar"] is True
        new = (await three.post("/api/crew/calendar-token")).json()["url"]
        assert (await program.get(path)).status_code == 404
        assert (await program.get(new[new.index("/api/") :])).status_code == 200
        crew["3"].is_active = False
        await db.commit()
        assert (await program.get(new[new.index("/api/") :])).status_code == 404


async def test_two_devices_do_not_end_each_others_calendar_address(crew, db):
    phone, tablet = [await sign_in(db, crew["3"]) for _ in range(2)]
    first = "/api/crew/calendar-token?replace=false"
    answers = await asyncio.gather(phone.post(first), tablet.post(first))
    assert sorted(r.status_code for r in answers) == [200, 409]
    url = next(r.json()["url"] for r in answers if r.status_code == 200)
    async with browser() as program:
        assert (await program.get(url[url.index("/api/") :])).status_code == 200


async def test_a_member_takes_their_termine_as_a_file(client, db, tmp_path, monkeypatch):
    anna, beat = [await sign_in(db, await person(db, f"Muster {n}", str(i))) for i, n in ((1, "Anna"), (2, "Beat"))]
    today = datetime.now(ZURICH).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    events = [
        _event("da", "1", notes=[{"external_id": "1", "text": "Fahrerin"}]),
        _event("ab", "1", cancelled=True),
        _event("vorbei", "1", days=-3),
        _event("eben", "1", days=-0.09),
        _event("heute", "1", start=today, end=today, all_day=True),
        _event("fremd", "2"),
    ]
    configure(monkeypatch, station_index_url=publish(tmp_path, agenda=events))
    await files.run(db)

    r = await anna.get("/api/crew/events.ics")
    assert r.headers["content-type"].startswith("text/calendar")
    assert re.findall("UID:(.*)\r", r.text) == ["heute", "da"] and "Fahrerin" in r.text
    one = await anna.get("/api/crew/events.ics", params={"uid": "da"})
    assert re.findall("UID:(.*)\r", one.text) == ["da"]
    # not of another member, and not without a sign-in
    assert (await beat.get("/api/crew/events.ics", params={"uid": "da"})).status_code == 404
    async with browser() as stranger:
        assert (await stranger.get("/api/crew/events.ics")).status_code == 401


async def test_a_termin_that_is_gone_is_cancelled_in_the_calendar_until_its_day(client, db, tmp_path, monkeypatch):
    anna, beat = [await person(db, f"Muster {n}", str(i)) for i, n in ((1, "Anna"), (2, "Beat"))]
    phones = [await sign_in(db, who) for who in (anna, beat)]
    urls = [(await p.post("/api/crew/calendar-token")).json()["url"] for p in phones]
    many = [_event(f"e{n}", "1", "2") for n in range(20)]

    async def _read(events: list[dict]) -> tuple[list[set[str]], list[set[str]]]:
        """Per member: what the list shows, and what the calendar shows as cancelled."""
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=events))
        assert (await files.run(db))["agenda"]["state"] == "applied"
        lists = [{e["uid"] for e in (await p.get("/api/crew/events")).json()} for p in phones]
        cancelled = []
        for url in urls:
            entries = _unfold((await client.get(url[url.index("/api/") :])).text)
            uids = [line[4:] for line in entries if line.startswith("UID:")]
            assert len(uids) == len(set(uids))
            states = [line for line in entries if line.startswith("STATUS:")]
            cancelled.append({u for u, s in zip(uids, states, strict=True) if s == "STATUS:CANCELLED"})
        return lists, cancelled

    everything = {e["uid"] for e in many}
    note = [{"external_id": "2", "text": "Fahrer"}]
    first = [{**many[0], "notes": note, "text": "Geheim"}, *many[1:]]
    assert await _read(first) == ([everything] * 2, [set()] * 2)
    # e0 is gone, and Beat is no longer expected at e1
    fewer = [{**many[1], "people": ["1"]}, *many[2:]]
    expected = ([everything - {"e0"}, everything - {"e0", "e1"}], [{"e0"}, {"e0", "e1"}])
    assert await _read(fewer) == expected
    # it stays so with the next file, and ends when they are expected again
    assert await _read([*fewer[:-1], {**fewer[-1], "title": "Neu"}]) == expected
    assert await _read(many) == ([everything] * 2, [set()] * 2)


async def _calendar_states(client, url: str) -> dict[str, str]:
    lines = _unfold((await client.get(url[url.index("/api/") :])).text)
    uids = [line[4:] for line in lines if line.startswith("UID:")]
    return dict(zip(uids, [line[7:] for line in lines if line.startswith("STATUS:")], strict=True))


async def test_a_new_publisher_cancels_the_old_termine_in_the_calendar(client, db, tmp_path, monkeypatch):
    member = await sign_in(db, await person(db, "Muster Anna", "1", anderswo="a-77"))
    url = (await member.post("/api/crew/calendar-token")).json()["url"]

    async def _read(provider: str, *events: dict) -> dict[str, str]:
        publish(tmp_path, agenda=list(events))
        doc = json.loads((tmp_path / "agenda.json").read_text())
        raw = json.dumps({**doc, "provider": provider}).encode()
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=raw))
        assert (await read_files(db, release=True))["agenda"]["state"] == "applied"
        return await _calendar_states(client, url)

    assert await _read("musterdorf", _event("alt", "1")) == {"alt": "CONFIRMED"}
    changed = {"alt": "CANCELLED", "neu": "CONFIRMED"}
    assert await _read("anderswo", _event("neu", "a-77")) == changed
    # it stays so with the next file of the new publisher
    assert await _read("anderswo", _event("neu", "a-77", title="Neu")) == changed


async def test_a_termin_of_two_publishers_is_cancelled_once(client, db, tmp_path, monkeypatch):
    ids = {"zwei": "b-1", "drei": "c-1"}
    member = await sign_in(db, await person(db, "Muster Anna", "1", **ids))
    url = (await member.post("/api/crew/calendar-token")).json()["url"]
    day = datetime.now(ZURICH).replace(hour=0, minute=0, second=0, microsecond=0)
    # all day today, given as midnight to midnight: it stays until the day is over
    today = _event("gleich", "x", start=day.isoformat(), end=day.isoformat(), all_day=True)
    for provider, events in (
        ("musterdorf", [{**today, "people": ["1"]}, _event("da", "1")]),
        ("zwei", [_event("da", "b-1")]),
        ("musterdorf", [{**today, "people": ["1"]}, _event("da", "1")]),
        ("zwei", [{**today, "people": ["b-1"]}, _event("da", "b-1")]),
        ("drei", [_event("da", "c-1")]),
    ):
        publish(tmp_path, agenda=events)
        doc = json.loads((tmp_path / "agenda.json").read_text())
        raw = json.dumps({**doc, "provider": provider}).encode()
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=raw))
        assert (await read_files(db, release=True))["agenda"]["state"] == "applied"
    text = (await client.get(url[url.index("/api/") :])).text
    assert text.count("UID:gleich") == 1 and text.count("UID:da") == 1
    assert await _calendar_states(client, url) == {"gleich": "CANCELLED", "da": "CONFIRMED"}


async def test_a_cancelled_termin_leaves_the_calendar_when_its_day_is_over(client, db, tmp_path, monkeypatch):
    member = await sign_in(db, await person(db, "Muster Anna", "1"))
    url = (await member.post("/api/crew/calendar-token")).json()["url"]
    day = (datetime.now(ZURICH) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    gone = _event("weg", "1", start=day.isoformat(), end=(day + timedelta(hours=1)).isoformat())
    for events in ([gone, _event("da", "1")], [_event("da", "1")]):
        configure(monkeypatch, station_index_url=publish(tmp_path, agenda=events))
        await read_files(db, release=True)

    class Clock(datetime):
        shown = datetime.now(UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.shown.astimezone(tz)

    monkeypatch.setattr(agenda, "datetime", Clock)
    Clock.shown = day + timedelta(hours=5)  # over, but still the same day
    assert await _calendar_states(client, url) == {"weg": "CANCELLED", "da": "CONFIRMED"}
    Clock.shown = day + timedelta(hours=15, minutes=1)
    assert await _calendar_states(client, url) == {"da": "CONFIRMED"}


async def test_the_member_switches_the_calendar_address_off(crew, client, db):
    three = await sign_in(db, crew["3"])
    url = (await three.post("/api/crew/calendar-token")).json()["url"]
    assert (await three.delete("/api/crew/calendar-token")).status_code == 204
    assert (await client.get(url[url.index("/api/") :])).status_code == 404
    assert (await three.get("/api/crew/me")).json()["has_calendar"] is False
    assert (await three.delete("/api/crew/calendar-token")).status_code == 204


async def test_a_lost_phone_takes_the_calendar_address_with_it(crew, db):
    three = await sign_in(db, crew["3"])
    url = (await three.post("/api/crew/calendar-token")).json()["url"]
    client = await admin_browser(db)
    assert (await client.delete(f"/api/admin/people/{crew['3'].id}/phones")).status_code == 204
    assert (await client.get(url[url.index("/api/") :])).status_code == 404


def test_what_is_over_is_not_kept_as_removed():
    old = {"events": [_event("alt", "1", days=-2), _event("neu", "1")]}
    new: dict[str, Any] = {"events": []}
    files._keep_removed(old, {"1": "anna"}, new, {}, datetime.now(UTC))
    assert [e["uid"] for e in new["removed"]] == ["neu"]


def _ics(**over: Any) -> list[str]:
    event = {**_event("a@b", "1"), "note": None, **over}
    body = calendar.render([EventOut.model_validate(event)], datetime(2026, 12, 1, tzinfo=UTC))
    assert body.endswith("END:VCALENDAR\r\n") and "\n" not in body.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    return _unfold(body)


@pytest.mark.parametrize("end", ["2027-03-28T23:59:00+02:00", "2027-03-29T00:00:00+02:00"])
def test_an_all_day_termin_ends_the_day_after(end):
    lines = _ics(all_day=True, start="2027-03-27T00:00:00+01:00", end=end)
    assert "DTSTART;VALUE=DATE:20270327" in lines and "DTEND;VALUE=DATE:20270329" in lines


def test_an_all_day_termin_with_equal_times_is_one_day():
    at = "2027-03-27T00:00:00+01:00"
    lines = _ics(all_day=True, start=at, end=at)
    assert "DTSTART;VALUE=DATE:20270327" in lines and "DTEND;VALUE=DATE:20270328" in lines


def test_the_calendar_text_is_escaped_and_folded():
    lines = _ics(title="A; B, C \\ D", text="Zeile 1\r\nEND:VEVENT\x07", place="Ü" * 200)
    assert "SUMMARY:A\\; B\\, C \\\\ D" in lines
    assert "DESCRIPTION:Zeile 1\\nEND:VEVENT" in lines and lines.count("END:VEVENT") == 1
    assert "LOCATION:" + "Ü" * 200 in lines


# --- messages ---------------------------------------------------------------------------------


@pytest.fixture
def told(monkeypatch, db) -> Callable[[], Awaitable[list[list[str]]]]:
    """The people of each message whose phones are to tell it."""
    keys = {**consumer("polls", "messages"), **consumer("wall", "notices")}
    configure(monkeypatch, push_mode="shadow", consumer_keys=keys)

    async def orders() -> list[list[str]]:
        of: dict[str, list[str]] = {}
        for key, person_id in await db.execute(select(Outbox.key, Outbox.person_id).order_by(Outbox.id)):
            of.setdefault(key, []).append(str(person_id))
        return list(of.values())

    return orders


async def test_only_officers_write_and_only_who_is_addressed_reads(crew, db, told):
    officer, two, three = [await sign_in(db, crew[n]) for n in ("1", "2", "3")]
    body = {"title": "Kleiderabgabe", "text": "Am Montag", "group_keys": ["group-7"]}
    assert (await two.post("/api/crew/messages", json=body)).status_code == 403
    assert (await two.get("/api/crew/messages/groups")).status_code == 403
    sent = (await officer.post("/api/crew/messages", json=body)).json()
    assert sent["recipients"] == 1
    assert await told() == [[str(crew["3"].id)]]

    path = f"/api/crew/messages/{sent['id']}"
    got = (await three.get("/api/crew/messages")).json()
    assert [(m["title"], m["author"], m["read"], m["mine"]) for m in got] == [
        ("Kleiderabgabe", "Muster 1", False, False)
    ]
    assert (await officer.get("/api/crew/messages")).json()[0]["mine"] is True
    assert (await two.get("/api/crew/messages")).json() == []
    assert (await two.put(path + "/read")).status_code == 404
    assert (await two.put(path + "/answer", json={"choice": "Ja"})).status_code == 404
    assert (await three.put(path + "/read")).status_code == 204
    assert (await three.get("/api/crew/me")).json()["messages"][0]["read"] is True
    assert (await three.get(path + "/answers")).status_code == 403
    assert [p["read"] for p in (await officer.get(path + "/answers")).json()["people"]] == [True]


async def test_a_question_takes_one_of_its_choices_until_its_end(crew, db, told):
    officer, three = await sign_in(db, crew["1"]), await sign_in(db, crew["3"])
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    ask = {"title": "Kurs", "group_keys": ["group-7"], "choices": ["Ja", "Nein"], "answer_until": until, "quiet": True}
    sent = (await officer.post("/api/crew/messages", json=ask)).json()
    assert await told() == []  # quiet
    path = f"/api/crew/messages/{sent['id']}/answer"
    assert (await three.put(path, json={"choice": "Vielleicht"})).status_code == 422
    for choice in ("Ja", "Nein"):
        assert (await three.put(path, json={"choice": choice})).status_code == 204
    assert (await three.get("/api/crew/messages")).json()[0]["my_choice"] == "Nein"
    row = (await db.execute(select(Message))).scalar_one()
    row.answer_until = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert (await three.put(path, json={"choice": "Ja"})).status_code == 409
    assert (await officer.put(path, json={"choice": "Ja"})).status_code == 404  # wrote it, was not asked
    for bad in ({"choices": ["Ja"]}, {"choices": ["Ja", "Ja"]}, {"group_keys": []}, {"group_keys": ["gibt-es-nicht"]}):
        assert (await officer.post("/api/crew/messages", json={**ask, **bad})).status_code == 422


async def test_an_officers_second_try_after_a_lost_answer_makes_no_second_message(crew, db, told, monkeypatch):
    officer = await sign_in(db, crew["1"])
    body = {"title": "Kurs", "group_keys": ["group-7"], "operation_id": str(uuid.uuid4())}
    first = (await officer.post("/api/crew/messages", json=body)).json()
    assert (await officer.post("/api/crew/messages", json=body)).json() == first
    # two at once
    both, recipients = asyncio.Barrier(2), messages._recipients

    async def _together(*args):
        found = await recipients(*args)
        await both.wait()
        return found

    monkeypatch.setattr(messages, "_recipients", _together)
    other = {**body, "operation_id": str(uuid.uuid4())}
    one, two = await asyncio.gather(*(officer.post("/api/crew/messages", json=other) for _ in range(2)))
    assert one.status_code == two.status_code == 201 and one.json() == two.json()
    assert await told() == [[str(crew["3"].id)]] * 2


async def test_an_id_that_fits_two_people_asks_nobody(crew, client, db, told):
    """The files come from two publishers for a while, and each has its own «3»."""
    other = {"provider": "neudorf", "generated_at": datetime.now(UTC)}
    db.add(Snapshot(kind="contacts", doc={"people": []}, people={}, **other))
    db.add(Identity(person_id=crew["4"].id, provider="neudorf", external_id="3"))
    await db.commit()
    ask = {"external_ref": "kurs:1", "title": "Kurs", "person_external_ids": ["3", "4"], "choices": ["Ja", "Nein"]}
    r = await client.post("/api/station/messages", json=ask, headers=POLLS)
    assert r.status_code == 422 and r.json()["detail"].endswith(": 3")
    assert (await db.execute(select(Message))).first() is None and await told() == []
    # who is clear can be asked
    alone = {**ask, "person_external_ids": ["4"]}
    assert (await client.post("/api/station/messages", json=alone, headers=POLLS)).status_code == 201


async def test_two_calls_with_one_reference_at_once_make_one_message(crew, client, db, told, monkeypatch):
    both, recipients = asyncio.Barrier(2), messages._recipients

    async def _together(*args):
        found = await recipients(*args)
        await both.wait()  # neither has written yet
        return found

    monkeypatch.setattr(messages, "_recipients", _together)
    ask = {"external_ref": "kurs:1", "title": "Kurs", "group_keys": ["group-7"], "person_external_ids": ["77"]}
    first, second = await asyncio.gather(
        *(client.post("/api/station/messages", json=ask, headers=POLLS) for _ in range(2))
    )
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json() and first.json()["unknown"] == ["77"] and len(await told()) == 1


async def test_the_station_and_an_officer_see_all_groups(crew, db):
    client = await admin_browser(db)
    listed = (await client.get("/api/admin/groups")).json()
    assert listed == (await (await sign_in(db, crew["1"])).get("/api/crew/messages/groups")).json()
    assert [(g["key"], g["people"]) for g in listed][:2] == [("group-1", 2), ("group-2", 4)] and len(listed) == 12


async def test_old_messages_are_deleted(crew, db, told):
    officer = await sign_in(db, crew["1"])
    for title in ("alt", "neu"):
        await officer.post("/api/crew/messages", json={"title": title, "group_keys": ["group-7"]})
    row = (await db.execute(select(Message).where(Message.title == "alt"))).scalar_one()
    row.created_at = datetime.now(UTC) - messages.KEEP - timedelta(days=1)
    await db.commit()
    await messages.prune(db)
    assert (await db.execute(select(Message.title))).scalars().all() == ["neu"]


async def test_a_program_writes_with_its_key_and_reads_its_own_answers(crew, client, db, told):
    ask = {
        "external_ref": "kurs:2027-1",
        "title": "Kurs",
        "person_external_ids": ["3", "4", "77"],
        "choices": ["Ja", "Nein"],
    }
    sent = (await client.post("/api/station/messages", json=ask, headers=POLLS)).json()
    assert (sent["recipients"], sent["unknown"]) == (2, ["77"])
    again = (await client.post("/api/station/messages", json=ask, headers=POLLS)).json()
    assert again == sent and len(await told()) == 1

    three, officer = await sign_in(db, crew["3"]), await sign_in(db, crew["1"])
    await three.put(f"/api/crew/messages/{sent['id']}/answer", json={"choice": "Ja"})
    r = await client.get("/api/station/messages/kurs:2027-1/answers", headers=POLLS)
    assert [(p["external_id"], p["choice"]) for p in r.json()["people"]] == [("3", "Ja"), ("4", None)]
    # an officer writes under no program's name, and each reads the answers to their own side's messages
    assert (await officer.post("/api/crew/messages", json=ask)).status_code == 422
    assert (await officer.get(f"/api/crew/messages/{sent['id']}/answers")).status_code == 404
    mine = (await officer.post("/api/crew/messages", json={"title": "A", "group_keys": ["group-7"]})).json()
    assert (await client.get(f"/api/station/messages/{mine['id']}/answers", headers=POLLS)).status_code == 404


async def test_a_key_for_notices_asks_nothing_and_shares_no_reference(crew, client, told):
    notice = {"external_ref": "wache:1", "title": "Störung", "group_keys": ["group-7"]}
    sent = await client.post("/api/station/messages", json=notice, headers=NOTICES)
    assert sent.status_code == 201 and len(await told()) == 1
    asking = {**notice, "external_ref": "wache:2", "choices": ["Ja", "Nein"]}
    assert (await client.post("/api/station/messages", json=asking, headers=NOTICES)).status_code == 403
    assert (await client.get("/api/station/messages/wache:1/answers", headers=POLLS)).status_code == 404
    other = await client.post("/api/station/messages", json=notice, headers=POLLS)
    assert other.json()["id"] != sent.json()["id"]


def test_the_address_of_a_calendar_never_reaches_the_log():
    args = ("127.0.0.1:1", "GET", "/api/crew/calendar/abc-DEF_123.ics", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert without_secrets(record) and "abc-DEF" not in record.getMessage()
