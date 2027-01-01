"""Sending when something goes wrong: a push fails, the server restarts or crashes, two processes run, or the
database does not answer. And the alarms by hand, which only the database decides."""

import asyncio
import contextlib
import copy
import json
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import httpx
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError

from app import main, ringing
from app.admin import auth as admin_auth
from app.models import Alarm, AlarmPerson, Device, Receipt
from app.sending import book, fcm, rules
from app.sending import sender as sending
from app.sending.rules import TTL_S
from app.sending.store import MOST, Store, away
from app.sending.tables import SendAlarm, SendPush
from tests.google import GONE, decrypt
from tests.support import (
    OTHER_SOURCE_KEY,
    PROVIDER,
    SOURCE_KEY,
    admin_browser,
    bearer,
    configure,
    consumer,
    device,
    give_phone,
    key_of,
    person,
    sign_in,
    until,
)
from tests.test_intake import BOTH, fire, later

CONTENT = {"title": "Brand", "address": "Beispielweg 1", "text": "", "lat": None, "lng": None}


@pytest.fixture(autouse=True)
async def _ready(google, village):
    """The Google sign-in and a look at the phones are done, as in quiet times."""
    await ringing.sender()._fcm.warm()
    await ringing.sender()._read()


def put(client, *codes: str, **over: Any):
    return client.put("/api/intake/alarms/A-1", json=fire(*codes, **over), headers=bearer(SOURCE_KEY))


def intake(process: sending.Sender, code: str = "ric-1", **content: Any):
    return process.intake("centre", "A-1", "alarm", [code], {**CONTENT, **content}, time.time())


async def outcomes(db, kind: str = "alarm") -> dict[str, str]:
    rows = await db.execute(select(SendPush.device_id, SendPush.outcome).where(SendPush.kind == kind))
    return {str(phone).removeprefix("phone-"): outcome for phone, outcome in rows}


async def check(google) -> None:
    """What sending does some minutes after an alarm."""
    process = ringing.sender()
    for one in list(process.book.open.values()):
        if one.check_at:
            await process._check(book.Check(one.alarm_id, one.check_at))


PROOF = "/api/admin/alarms/proof"
JSON = {"Content-Type": "application/json"}


async def notices() -> None:
    """Until what IT must hear at once has gone out."""
    while tasks := [t for t in ringing.sender()._tasks if "notice" in t.get_name()]:
        await asyncio.wait(tasks)


async def confirm(db, village, *names: str, rev: int) -> None:
    alarm_id = await db.scalar(select(Alarm.id).where(Alarm.number == "A-1"))
    for name in names:
        db.add(
            Receipt(
                alarm_id=alarm_id,
                device_id=f"phone-{name}",
                rev=rev,
                person_id=village[name].id,
                received_at=func.now(),
                rang=True,
            )
        )
    await db.commit()


# --- a push that fails ------------------------------------------------------------------------


async def test_who_was_not_reached_is_told_once_without_a_name(client, google, village, db):
    google.answers = {"beat": [(400, {})] * 9}
    rev = (await put(client)).json()["rev"]
    await google.settled()
    await confirm(db, village, "anna", rev=rev)
    await check(google)
    await put(client)
    await google.settled()
    await check(google)
    told = "Alarm A-1: Google lehnt Pushes ab (HTTP 400)"
    nothing = "1 Telefon hat den Alarm nicht bekommen"
    assert google.told == [told, f"{told} · {nothing} · nur 1 von 2 Personen bestätigt"]


async def test_one_phone_that_got_nothing_is_one_notice_although_enough_confirmed(
    client, google, village, db, monkeypatch
):
    start = time.time()
    google.answers = {"dora": [GONE], "carla": [GONE]}
    rev = (await put(client, "RIC-9")).json()["rev"]
    await google.settled()
    await notices()
    google.told.clear()
    ringing.sender()._notice_below = 50
    await confirm(db, village, "anna", "beat", rev=rev)
    told = "Alarm A-1: 1 unbekannter Code – alle alarmiert (4 Telefone) · 2 Telefone haben den Alarm nicht bekommen"
    await check(google)
    assert google.told == [told]
    # one comes back and rings: that is no news for IT
    await _registers(db, "dora", "token-new")
    await _take_at(google, monkeypatch, start, 200)
    assert ("new", "alarm") in google.took()
    await check(google)
    assert google.told == [told]


async def test_a_phone_that_got_nothing_is_no_notice_when_its_member_is_reached(client, google, village, db):
    """By another phone, or they answered."""
    await give_phone(db, village["beat"], "old", proto=2)
    google.answers = {"old": [GONE]}
    rev = (await put(client)).json()["rev"]
    await google.settled()
    await confirm(db, village, "anna", "beat", rev=rev)
    await check(google)
    assert google.told == []


async def test_a_phone_that_google_took_but_that_did_not_ring_is_told(client, google, village, db):
    rev = (await put(client)).json()["rev"]
    await google.settled()
    await confirm(db, village, "anna", rev=rev)
    await check(google)
    assert google.told == ["Alarm A-1: nur 1 von 2 Personen bestätigt"]


async def test_enough_confirmations_are_no_notice(client, google, village, db):
    """Who answered counts as well."""
    rev = (await put(client, "RIC-1", "RIC-2")).json()["rev"]
    await google.settled()
    await confirm(db, village, "anna", rev=rev)
    said = {"answer": "coming", "at": datetime.now(UTC).isoformat()}
    alarm_id = await db.scalar(select(Alarm.id))
    beat, carla = await sign_in(db, village["beat"]), await sign_in(db, village["carla"])
    await beat.put(f"/api/crew/alarms/{alarm_id}/answer", json=said)
    process = ringing.sender()
    await check(google)
    assert google.told == ["Alarm A-1: nur 2 von 3 Personen bestätigt"]
    process._notice_below = 60
    google.told.clear()
    await put(client, "RIC-1", "RIC-2", "RIC-T")
    await google.settled()
    await carla.put(f"/api/crew/alarms/{alarm_id}/answer", json=said)
    await check(google)
    assert google.told == []


async def test_who_is_switched_on_without_a_phone_is_not_confirmed(client, google, village, db):
    await db.execute(update(Device).where(Device.id == "phone-beat").values(push_token=None))
    await db.commit()
    for number in ("A-1", "A-2"):  # each time, not only while the phone is newly gone
        r = await client.put(f"/api/intake/alarms/{number}", json=fire(), headers=bearer(SOURCE_KEY))
        await google.settled()
        alarm = r.json()
        phone = await sign_in(db, village["anna"])
        said = {"answer": "coming", "at": datetime.now(UTC).isoformat()}
        await phone.put(f"/api/crew/alarms/{alarm['alarm_id']}/answer", json=said)
        await check(google)
    assert google.told == [f"Alarm {n}: nur 1 von 2 Personen bestätigt" for n in ("A-1", "A-2")]


async def test_an_alarm_that_rings_nobody_is_told_at_once(client, google, village, db):
    for one in village.values():
        one.rings = False
    await db.commit()
    await put(client)
    await notices()
    assert google.told == ["Alarm A-1: niemand wurde alarmiert"]


async def test_an_alarm_that_no_phone_got_is_one_notice(client, google, village, db):
    gone = (404, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}})
    google.answers = {"anna": [gone], "beat": [(400, {})]}
    await put(client)
    await google.settled()
    await notices()
    assert google.told == ["Alarm A-1: Google lehnt Pushes ab (HTTP 400) · kein Telefon erreicht"]


async def test_a_notice_about_nobody_that_did_not_go_out_comes_later(client, google, village, db, monkeypatch):
    for one in village.values():
        one.rings = False
    await db.commit()
    with monkeypatch.context() as m:
        m.setattr(ringing.sender()._station, "tell", AsyncMock(return_value=False))
        await put(client)
        await notices()
    await check(google)
    assert google.told == ["Alarm A-1: niemand wurde alarmiert"]


async def test_many_alarms_of_one_source_are_told_once_and_never_refused(client, google):
    for n in range(9):
        r = await client.put(f"/api/intake/alarms/B-{n}", json=fire(), headers=bearer(SOURCE_KEY))
        assert r.status_code == 200
    await google.settled()
    await notices()
    assert google.told == ["Alarm B-5: 6 neue Alarme in 10 Minuten von «centre»"]
    assert len(google.took()) == 18


async def test_a_notice_leads_to_the_alarm_on_the_admin_page(monkeypatch):
    sent = []

    class Client(httpx.AsyncClient):
        async def post(self, url, content):
            sent.append(content.decode())
            return httpx.Response(200)

    configure(monkeypatch, notice_url="https://notice.example.org", public_url="https://alarm.example.org")
    monkeypatch.setattr(ringing.httpx, "AsyncClient", Client)
    assert await ringing.tell("Alarm A-1: x", "A-1~6b")
    assert sent == ["Alarm A-1: x\nhttps://alarm.example.org/admin?alarm=A-1~6b"]


async def test_google_that_refuses_our_sign_in_is_told_before_an_alarm(google, monkeypatch):
    monkeypatch.setattr(sending, "SIGN_IN_S", 0)
    process = ringing.sender()

    async def refused() -> None:
        raise httpx.ConnectError("no")

    with monkeypatch.context() as m:
        m.setattr(process._fcm, "warm", refused)
        for _ in range(3):
            await process._run("sign-in", process._sign_in(process._fcm))
    assert google.told == ["Google nimmt die Anmeldung nicht an: kein Telefon würde klingeln"]
    await process._sign_in(process._fcm)
    assert google.told[1:] == ["Google nimmt die Anmeldung wieder an"]


async def test_an_unknown_code_is_told(client, google, village, db):
    rev = (await put(client, "RIC-9")).json()["rev"]
    await google.settled()
    await confirm(db, village, *village, rev=rev)
    await notices()
    assert len(google.told) == 1  # at once, and not again with the check
    await check(google)
    assert google.told == ["Alarm A-1: 1 unbekannter Code – alle alarmiert (4 Telefone)"]


async def test_a_dead_token_goes_and_a_new_one_rings_at_once(client, google, db, monkeypatch):
    monkeypatch.setattr(sending, "FRESH_S", 0)
    google.answers = {"anna": [GONE], "beat": [GONE]}
    ask = google._handle
    store = ringing.sender().store
    look = store.directory

    anna_gone, looked, stored = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow_look():
        """The read for the one phone sees the old token of the other one, and ends after the new one is stored."""
        after_anna = anna_gone.is_set()
        seen = await look()
        if after_anna and not looked.is_set():
            looked.set()
            await stored.wait()
            await asyncio.sleep(0.05)
        return seen

    monkeypatch.setattr(store, "directory", slow_look)

    async def rotates(request):
        answer = await ask(request)
        if answer.status_code == 404 and b"token-anna" in request.content:
            anna_gone.set()
        if answer.status_code == 404 and b"token-beat" in request.content:
            await looked.wait()
            await db.execute(update(Device).where(Device.id == "phone-beat").values(push_token="token-new"))
            await db.commit()
            stored.set()
        return answer

    ringing.sender()._client._transport.handler = rotates
    await put(client)
    await google.settled()
    assert google.took() == [("new", "alarm")]
    tokens = await db.execute(select(Device.id, Device.push_token).order_by(Device.id))
    assert dict(tokens.all()[:2]) == {"phone-anna": None, "phone-beat": "token-new"}


async def test_the_new_address_of_a_phone_gets_an_alarm_that_is_nearly_over(client, google, db, monkeypatch):
    """Google refuses the old one in the last second of the alarm, another push reads the new one, and the own read hangs."""
    clock, shift = time.time, [0.0]
    monkeypatch.setattr("time.time", lambda: clock() + shift[0])
    process, phone, ask = ringing.sender(), (str(await _owner(db, "phone-beat")), "phone-beat"), google._handle
    google.answers = {"beat": [GONE]}
    start = clock()

    async def hangs(*_: Any) -> None:
        await asyncio.sleep(9)

    async def refuses(request):
        answer = await ask(request)
        if answer.status_code == 404:
            shift[0] = start + TTL_S - 1 - clock()
            monkeypatch.setattr(process.store, "directory", hangs)
            new = replace(process._phones[phone], push_token="token-new")
            asyncio.get_running_loop().call_later(0.1, lambda: process._phones.update({phone: new}))
        return answer

    process._client._transport.handler = refuses
    await put(client)
    await google.settled()
    assert ("new", "alarm") in google.took()


async def _owner(db, device_id: str) -> uuid.UUID:
    return await db.scalar(select(Device.person_id).where(Device.id == device_id))


async def test_a_phone_that_registers_after_its_push_failed_rings_then(client, google, db, monkeypatch):
    """Its new token comes some seconds later, and the source says nothing more."""
    google.answers = {"anna": [GONE]}
    await put(client)
    await google.settled()
    assert google.took() == [("beat", "alarm")]
    later(monkeypatch, book.LEASE_S + 1)
    await ringing.sender().take()
    await google.settled()
    assert google.took() == []
    await db.execute(update(Device).where(Device.id == "phone-anna").values(push_token="token-new"))
    await db.commit()
    later(monkeypatch, 60)
    await ringing.sender().take()
    await google.settled()
    assert google.rings() == [("new", 1)]
    assert await outcomes(db) == {"anna": "sent", "beat": "sent"}


@pytest.mark.parametrize("over", ["too old", "ended"])
async def test_a_phone_that_registers_too_late_stays_silent(client, google, db, monkeypatch, over):
    google.answers = {"anna": [GONE]}
    alarm = (await put(client)).json()
    await google.settled()
    if over == "ended":
        await ringing.sender().end(alarm["alarm_id"], "person:x", alarm["rev"])
        await google.settled()
    await db.execute(update(Device).where(Device.id == "phone-anna").values(push_token="token-new"))
    await db.commit()
    google.messages.clear()
    later(monkeypatch, 60 if over == "ended" else TTL_S + 1)
    for _ in range(2):
        await ringing.sender().take()
        await google.settled()
    assert google.took() == []
    assert not await ringing.sender().store.is_due("live")  # and nothing waits any more


async def _says(
    db, who, alarm_id: str, rev: int | None = None, at: float | None = None, test: bool = False, answer: str = "coming"
) -> int:
    """`rev`: the words that the phone showed, `test`: and whether as a test; an older app says neither."""
    phone = await sign_in(db, who)
    said = {"answer": answer, "at": datetime.fromtimestamp(at or time.time(), UTC).isoformat()}
    said |= {} if rev is None else {"rev": rev, "test": test}
    return (await phone.put(f"/api/crew/alarms/{alarm_id}/answer", json=said)).status_code


async def _registers(db, name: str, token: str | None) -> None:
    await db.execute(update(Device).where(Device.id == f"phone-{name}").values(push_token=token))
    await db.commit()


async def _take_at(google, monkeypatch, start: float, seconds: float) -> None:
    monkeypatch.setattr("time.time", lambda: start + seconds)
    await ringing.sender().take()
    await google.settled()


async def test_a_phone_without_an_address_rings_when_it_registers_in_time(client, google, db, monkeypatch):
    """The alarm before found its old address dead, or the member installs the app at this moment. Once."""
    await _registers(db, "anna", None)
    start = time.time()
    alarm = (await put(client)).json()
    await google.settled()
    assert google.took() == [("beat", "alarm")] and alarm["without_phone"] == 1
    await _take_at(google, monkeypatch, start, 30)
    assert google.took() == []
    await _registers(db, "anna", "token-new")
    for seconds in (60, 70, TTL_S - 1):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.rings() == [("new", 1)]
    again = (await put(client)).json()
    assert google.took() == [] and (again["phones"], again["without_phone"]) == (2, 0)


async def test_a_repeat_gives_a_refused_phone_no_more_time(client, google, db, monkeypatch):
    """The ten minutes belong to the call. Only a new code is a new one."""
    start = time.time()
    google.answers = {"beat": [(400, {})] * 99}
    for seconds in (0, TTL_S - 60):
        monkeypatch.setattr("time.time", lambda s=seconds: start + s)
        await put(client)
        await google.settled()
    await _take_at(google, monkeypatch, start, TTL_S - 20)
    left = len(google.answers["beat"])
    for seconds in (TTL_S + 20, TTL_S + 60):
        await _take_at(google, monkeypatch, start, seconds)
    assert len(google.answers["beat"]) == left
    google.answers.clear()
    google.messages.clear()
    await put(client, "RIC-1")
    await google.settled()
    assert google.took() == []
    await put(client, "RIC-1", "RIC-2")  # it calls Beat too
    await google.settled()
    assert sorted(google.took()) == [("beat", "alarm"), ("carla", "alarm")]


async def test_a_repeat_rings_nobody_who_answered(client, google, village, db):
    """Beat answered on one phone. The other one was refused."""
    await give_phone(db, village["beat"], "second", proto=2)
    google.answers = {"second": [(400, {})]}
    alarm = (await put(client)).json()
    await google.settled()
    google.messages.clear()
    assert await _says(db, village["beat"], alarm["alarm_id"]) == 200
    await put(client)
    await google.settled()
    assert google.took() == []


@pytest.mark.parametrize("status", [503, "timeout"])
async def test_a_first_ring_that_is_tried_again_asks_who_answered(client, google, village, db, monkeypatch, status):
    """Google has trouble for some seconds, and Beat answers on the other phone meanwhile."""
    monkeypatch.setattr(sending, "FRESH_S", 0)
    start = time.time()
    await give_phone(db, village["beat"], "second", proto=2)
    google.answers = {"second": [(503, {})] * (2 if status == 503 else 99)}
    if status == "timeout":
        monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.3)
    alarm = (await put(client)).json()
    await until(lambda: len(google.messages) == 2)
    if status == "timeout":
        await google.settled()
    assert await _says(db, village["beat"], alarm["alarm_id"]) == 200
    google.answers.clear()
    await google.settled()
    await _take_at(google, monkeypatch, start, 90)
    assert ("second", "alarm") not in google.took()


async def test_an_answer_to_the_test_stops_no_retry_of_the_real_alarm(client, google, village, db, monkeypatch):
    await put(client, "RIC-T")
    await google.settled()
    alarm_id = (await put(client, "RIC-T")).json()["alarm_id"]
    assert await _says(db, village["dora"], alarm_id) == 200
    google.messages.clear()
    google.answers = {"dora": [(503, {})]}
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    assert ("dora", 11) in google.rings()


@pytest.mark.parametrize("way", ["duplicate", "retry", "one call"])
@pytest.mark.parametrize("app", ["new", "old", "old, clock ahead"])
async def test_a_heard_of_the_test_that_arrives_late_is_no_answer(client, google, village, db, monkeypatch, way, app):
    """Dora pressed it while her phone still showed the test. The real call has not reached her."""
    monkeypatch.setattr(sending, "FRESH_S", 0)
    start = time.time()
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    pressed = time.time()
    google.messages.clear()
    google.answers = {"dora": [(503, {})] * 2 if way == "one call" else [(403, {})]}
    await put(client, "RIC-T", "RIC-1")
    if way == "one call":
        await until(lambda: len(google.answers["dora"]) == 1)
    else:
        await google.settled()
    late = {"rev": test["rev"], "test": True} if app == "new" else {"at": pressed + (60 if "ahead" in app else 0)}
    assert await _says(db, village["dora"], test["alarm_id"], **late) == (200 if "ahead" in app else 409)
    if way == "duplicate":
        await put(client, "RIC-T", "RIC-1")
        await google.settled()
    elif way == "retry":
        await _take_at(google, monkeypatch, start, 40)
    else:
        await google.settled()
    assert ("dora", 11) in google.rings()


async def test_a_heard_of_the_test_with_the_corrected_street_is_no_answer(client, google, village, db, monkeypatch):
    """Google refuses each real call, and the correction came first: the phone shows the new words, and still a test."""
    start = time.time()
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    google.answers = {"dora": [(403, {})] * 2}
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    newer = (await put(client, "RIC-T", "RIC-1", address="Weg 2")).json()
    assert await _says(db, village["dora"], test["alarm_id"], rev=newer["rev"], test=True) == 409
    await google.settled()
    google.messages.clear()
    await _take_at(google, monkeypatch, start, 40)
    assert ("dora", 11) in google.rings()


async def test_an_answer_to_a_real_call_that_the_server_does_not_know_yet_waits(client, google, village, db):
    """It rang from memory. The phone asks again on a 404."""
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    assert await _says(db, village["dora"], test["alarm_id"], rev=test["rev"] + 1) == 404
    assert await _says(db, village["dora"], test["alarm_id"], rev=test["rev"], test=True) == 200


async def test_a_retry_reads_the_answer_again(client, google, village, db, monkeypatch):
    """Google does not answer for some seconds. Beat answers the real alarm on the other phone after the second try."""
    monkeypatch.setattr(sending, "FRESH_S", 0)
    await give_phone(db, village["beat"], "second", proto=2)
    google.answers = {"second": [(503, {})] * 3}
    alarm = (await put(client)).json()
    await until(lambda: len(google.answers["second"]) == 1)
    assert await _says(db, village["beat"], alarm["alarm_id"], rev=alarm["rev"]) == 200
    await google.settled()
    assert ("second", "alarm") not in google.took()


@pytest.mark.parametrize("app", ["new", "old"])
@pytest.mark.parametrize("second", ["refused", "held back", "registers late"])
async def test_news_after_the_answer_reach_the_second_phone(client, google, village, db, monkeypatch, second, app):
    """Beat answered on the first phone, which then lost its address. The second one never rang; the street is corrected."""
    start = time.time()
    await give_phone(db, village["beat"], "second", proto=2)
    google.answers = {} if second == "registers late" else {"second": [(403, {})]}
    if second == "registers late":
        await _registers(db, "second", None)
    alarm = (await put(client)).json()
    await google.settled()
    assert await _says(db, village["beat"], alarm["alarm_id"], rev=alarm["rev"] if app == "new" else None) == 200
    await _registers(db, "beat", None)
    if second != "refused":
        await _registers(db, "second", "token-second")
        await _take_at(google, monkeypatch, start, 40)
    google.messages.clear()
    assert ("second", "alarm") not in google.took()
    await put(client, address="Weg 2")
    await google.settled()
    await _take_at(google, monkeypatch, start, 50)
    got = [(m["token"], decrypt(m["data"])["address"]) for m in google.messages if m["data"]["k"] == "alarm"]
    assert got == [("token-second", "Weg 2")]
    # and the first one hears it without a tone when it is back
    google.messages.clear()
    await _registers(db, "beat", "token-new")
    for seconds in (60, 70):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("new", "update")]


async def test_who_answered_the_newest_words_is_left_alone(client, google, village, db, monkeypatch):
    start = time.time()
    await give_phone(db, village["beat"], "second", proto=2)
    google.answers = {"second": [(403, {})] * 2}
    alarm = (await put(client)).json()
    newer = (await put(client, address="Weg 2")).json()
    await google.settled()
    assert await _says(db, village["beat"], alarm["alarm_id"], rev=newer["rev"]) == 200
    google.answers.clear()
    google.messages.clear()
    await put(client, address="Weg 2")
    await _take_at(google, monkeypatch, start, 90)
    assert google.took() == []


OFF = "Einsatzabbruch"


def called_off(client, *codes: str, number: str = "news-1", key: str = SOURCE_KEY, **over: Any):
    """What a source says when the crew is not needed any more: a message of its own."""
    body = fire(*codes or ("RIC-1",), title=OFF, address="", kind="message", **over)
    return client.put(f"/api/intake/alarms/{number}", json=body, headers=bearer(key))


async def _anna_is_late(client, google, db, monkeypatch, start: float) -> list[tuple[str, str]]:
    """Her phone had no address at the alarm and registers now: what it gets."""
    google.messages.clear()
    await _registers(db, "anna", "token-new")
    for seconds in (240, 250):
        await _take_at(google, monkeypatch, start, seconds)
    return google.took()


async def test_a_phone_that_perhaps_has_the_alarm_hears_the_correction_when_it_is_back(
    client, google, village, db, monkeypatch
):
    """Google did not say whether Beat's phone got it. Long after its tries the phone loses its address, and the street is corrected."""
    start = time.time()
    google.answers = {"beat": [(500, {}), (400, {})]}
    await put(client)
    await google.settled()
    await _take_at(google, monkeypatch, start, TTL_S + 60)
    await _registers(db, "beat", None)
    google.answers.clear()
    google.messages.clear()
    await put(client, address="Weg 2")
    await google.settled()
    await _registers(db, "beat", "token-new")
    for seconds in (TTL_S + 90, TTL_S + 100):
        await _take_at(google, monkeypatch, start, seconds)
    assert ("new", "update") in google.took()


async def test_a_stand_down_is_a_message_and_holds_back_no_ring(client, google, village, db, monkeypatch):
    """Its text does not say which alarm it means. Who rings late for one hears it too."""
    await _registers(db, "anna", None)
    start = time.time()
    google.answers = {"beat": [(403, {})]}
    alarm = (await put(client, address="Weg 1")).json()
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 20)
    assert (await called_off(client)).status_code == 200
    await google.settled()
    late = await _anna_is_late(client, google, db, monkeypatch, start)
    assert late == [("beat", "alarm"), ("new", "alarm"), ("new", "message")]
    one = await ringing.sender().decided(alarm["alarm_id"])
    assert one.closed_at is None


@pytest.mark.parametrize("case", ["its group", "other group", "one group of two", "two alarms", "other source"])
async def test_who_registers_late_rings_after_a_stand_down(client, google, village, db, monkeypatch, case):
    await _registers(db, "anna", None)
    start = time.time()
    await put(client, *("RIC-1", "RIC-2") if case == "one group of two" else ("RIC-1",), address="Weg 1")
    if case == "two alarms":
        body = fire("RIC-1", address="Weg 1")
        await client.put("/api/intake/alarms/A-2", json=body, headers=bearer(SOURCE_KEY))
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 60)
    key = OTHER_SOURCE_KEY if case == "other source" else SOURCE_KEY
    await called_off(client, "RIC-2" if case == "other group" else "RIC-1", key=key)
    await google.settled()
    late = await _anna_is_late(client, google, db, monkeypatch, start)
    assert late.count(("new", "alarm")) == (2 if case == "two alarms" else 1)


@pytest.mark.parametrize("news", ["address", "group", "another source"])
async def test_an_alarm_that_goes_on_after_the_stand_down_rings_again(client, google, village, db, monkeypatch, news):
    await _registers(db, "anna", None)
    start = time.time()
    await put(client, address="Weg 1")
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 60)
    await called_off(client)
    codes = ("RIC-1", "RIC-2") if news == "group" else ("RIC-1",)
    body = fire(*codes, address="Weg 2" if news == "address" else "Weg 1")
    key = OTHER_SOURCE_KEY if news == "another source" else SOURCE_KEY
    await client.put("/api/intake/alarms/A-1", json=body, headers=bearer(key))
    await google.settled()
    assert ("new", "alarm") in await _anna_is_late(client, google, db, monkeypatch, start)


def _rang(google, *names: str) -> list[tuple[str, str]]:
    """(phone, street) of each alarm since the last call, for these phones only."""
    got = [(m["token"], decrypt(m["data"])["address"]) for m in google.messages if m["data"]["k"] == "alarm"]
    google.messages.clear()
    return sorted((t, street) for t, street in ((t.removeprefix("token-"), x) for t, x in got) if t in names)


def other_alarm(client, *codes: str, number: str = "A-2", **over: Any):
    """One more alarm of the same source, at the same address."""
    body = fire(*codes or ("RIC-1",), **{"address": "Weg 1"} | over)
    return client.put(f"/api/intake/alarms/{number}", json=body, headers=bearer(SOURCE_KEY))


async def test_a_stand_down_that_grows_silences_no_second_alarm(client, google, village, db, monkeypatch):
    """Two alarms at one address. Each SMS of the stand-down names one more group."""
    await _registers(db, "anna", None)
    start = time.time()
    await put(client, "RIC-1", "RIC-2", address="Weg 1")
    await other_alarm(client, "RIC-1")
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 60)
    await called_off(client, "RIC-1")
    await called_off(client, "RIC-1", "RIC-2")
    await google.settled()
    late = await _anna_is_late(client, google, db, monkeypatch, start)
    assert late.count(("new", "alarm")) == 2


@pytest.mark.parametrize("late", ["registers", "refused", "waits for Google"])
@pytest.mark.parametrize("way", ["nothing more", "one more group", "one more alarm"])
async def test_who_was_not_reached_rings_after_a_stand_down(client, google, village, db, monkeypatch, late, way):
    monkeypatch.setattr(sending, "FRESH_S", 0)
    start = time.time()
    google.answers = {"registers": {}, "refused": {"anna": [(403, {})]}, "waits for Google": {"anna": [(503, {})] * 3}}[
        late
    ]
    if late == "registers":
        await _registers(db, "anna", None)
    await put(client, address="Weg 1")
    if late == "waits for Google":
        await until(lambda: len(google.answers["anna"]) == 2)
    else:
        await google.settled()
    await called_off(client)
    google.answers.clear()
    if late == "registers":
        await _registers(db, "anna", "token-anna")
    if way == "one more group":
        await called_off(client, "RIC-1", "RIC-2")
    elif way == "one more alarm":
        await other_alarm(client, "RIC-2")
    for seconds in (70, 80, 90):
        await _take_at(google, monkeypatch, start, seconds)
    assert _rang(google, "anna") == [("anna", "Weg 1")]


async def test_a_stand_down_for_an_alarm_that_is_over_silences_no_other_one(client, google, village, db, monkeypatch):
    await _registers(db, "anna", None)
    start = time.time()
    first = (await put(client, address="Weg 1")).json()
    await ringing.sender().end(first["alarm_id"], "person:x", first["rev"])
    await other_alarm(client)
    await google.settled()
    await called_off(client)
    assert ("new", "alarm") in await _anna_is_late(client, google, db, monkeypatch, start)


@pytest.mark.parametrize("by", ["same source", "other source"])
async def test_a_stand_down_with_an_old_street_silences_no_other_alarm(client, google, village, db, monkeypatch, by):
    """The first alarm was there before its correction, or so said somebody else. The second one is there now."""
    await _registers(db, "anna", None)
    start = time.time()
    await put(client, address="Weg 1" if by == "same source" else "Weg 2")
    body = fire("RIC-1", address="Weg 2" if by == "same source" else "Weg 1")
    key = SOURCE_KEY if by == "same source" else OTHER_SOURCE_KEY
    await client.put("/api/intake/alarms/A-1", json=body, headers=bearer(key))
    await other_alarm(client)
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 60)
    await called_off(client)
    late = await _anna_is_late(client, google, db, monkeypatch, start)
    assert late.count(("new", "alarm")) == 2


async def test_a_correction_that_can_ring_goes_out_after_a_stand_down(client, google, village, db, monkeypatch):
    """Beat's phone has the alarm, and no address when the street is corrected."""
    start = time.time()
    await put(client, address="Weg 1")
    await google.settled()
    await _registers(db, "beat", None)
    await put(client, address="Weg 2")
    await google.settled()
    await called_off(client)
    await google.settled()
    google.messages.clear()
    await _registers(db, "beat", "token-new")
    for seconds in (40, 50, 60):
        await _take_at(google, monkeypatch, start, seconds)
    theirs = [m["data"] for m in google.messages if m["token"] == "token-new" and m["data"]["k"] != "message"]
    assert [(d["k"], decrypt(d)["address"]) for d in theirs] == [("update", "Weg 2")]


@pytest.mark.parametrize("what", ["ring", "correction"])
async def test_a_further_try_says_the_words_of_now(client, google, village, monkeypatch, what):
    """Google has trouble with Beat's phone for some seconds, and the street is corrected meanwhile."""
    monkeypatch.setattr(fcm, "RETRY_FIRST_S", 0.3)
    if what == "correction":
        await put(client, address="Weg 1")
        await google.settled()
        google.messages.clear()
    google.answers = {"beat": [(503, {})]}
    await put(client, address="Weg 1" if what == "ring" else "Weg 2")
    await until(lambda: not google.answers["beat"])
    newest = (await put(client, address="Weg 3")).json()
    await google.settled()
    theirs = [m["data"] for m in google.messages if m["token"] == "token-beat"]
    assert theirs[0]["k"] == ("alarm" if what == "ring" else "update")
    assert {(decrypt(d)["address"], int(d["rev"])) for d in theirs} == {("Weg 3", newest["rev"])}


@pytest.mark.parametrize("what", ["ring", "correction"])
async def test_a_further_try_says_the_words_that_another_process_took(client, google, village, monkeypatch, what):
    """Two processes run during a deploy, and the source tells the other one the new street."""
    monkeypatch.setattr(fcm, "RETRY_FIRST_S", 0.3)
    this, other = ringing.sender(), google.process()
    await other._fcm.warm()
    await other._read()
    if what == "correction":
        await intake(this, address="Weg 1")
        await google.settled()
        google.messages.clear()
    google.answers = {"beat": [(503, {})]}
    await intake(this, address="Weg 2")
    await until(lambda: not google.answers["beat"])
    await intake(other, address="Weg 3")
    await google.settled()
    theirs = [decrypt(m["data"])["address"] for m in google.messages if m["token"] == "token-beat"]
    assert theirs and set(theirs) == {"Weg 3"}


@pytest.mark.parametrize("left", ["first try", "further try", "lease is over"])
async def test_a_database_that_hangs_uses_up_no_ring(client, google, village, monkeypatch, left):
    """The phones of a moment ago are there. Waiting for newer ones, and for the word that no other process has the push, must
    not take the time in which the phone could ring."""
    monkeypatch.setattr(fcm, "RETRY_FIRST_S", 0.05)
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 1.5)
    monkeypatch.setattr(sending, "FRESH_S", 0)
    google.answers = {"beat": [(503, {})]} if left == "further try" else {}

    async def never() -> Any:
        await asyncio.sleep(3600)

    store = ringing.sender().store
    monkeypatch.setattr(store, "directory", never)
    if left == "lease is over":
        monkeypatch.setattr(book, "LEASE_S", 0)
        step = store.step
        monkeypatch.setattr(
            store, "step", lambda events, *of: never() if events and events[0]["name"] == "take" else step(events, *of)
        )
    await put(client)
    await google.settled()
    assert ("beat", "alarm") in google.took()


async def test_a_quick_further_try_knows_a_fresh_answer(client, google, village, db, monkeypatch):
    """The second phone's first try fails at once. Beat answers on the other one before the next, half a second later."""
    monkeypatch.setattr(fcm, "RETRY_FIRST_S", 0.5)
    await give_phone(db, village["beat"], "second", proto=2)
    await ringing.sender()._read()
    google.answers = {"second": [(503, {})]}
    alarm = (await put(client)).json()
    await until(lambda: not google.answers["second"])
    assert await _says(db, village["beat"], alarm["alarm_id"], rev=alarm["rev"]) == 200
    google.messages.clear()
    await google.settled()
    assert ("second", "alarm") not in google.took()


async def _as_the_server_before_wrote_it(db, **data: Any) -> None:
    """The rows of a server that knows no `real_rev` and no `words_rev`. `data`: what it wrote since."""
    for row in (await db.scalars(select(SendAlarm))).all():
        names = (
            "real_rev",
            "words_rev",
            "written_rev",
            "worded_by",
            "missed",
            "look_at",
        )
        row.data = {k: v for k, v in row.data.items() if k not in names} | data
    await db.execute(update(Alarm).values(real_rev=0))
    await db.execute(update(AlarmPerson).values(answered_rev=0))
    await db.commit()


@pytest.mark.parametrize("clock", ["right", "ahead"])
async def test_a_test_that_the_server_before_made_real_still_reaches_the_phone(
    client, google, village, db, monkeypatch, clock
):
    """The real push failed, and the new server starts. «Gehört» of an older app was pressed for the test and comes now."""
    start = time.time()
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    pressed = time.time()
    google.answers = {"dora": [(403, {})]}
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    await _as_the_server_before_wrote_it(db)
    await google.restart()
    google.messages.clear()
    said = await _says(db, village["dora"], test["alarm_id"], at=pressed + (60 if clock == "ahead" else 0))
    assert said == (200 if clock == "ahead" else 409)
    await _take_at(google, monkeypatch, start, 40)
    assert ("dora", 11) in google.rings()


@pytest.mark.parametrize("due", ["after its check", "before it"])
@pytest.mark.parametrize("late", ["registers", "refused"])
async def test_the_work_that_an_older_server_left_is_taken_up(client, google, village, db, monkeypatch, late, due):
    """It made the test real. Who has no phone then is not called once more, and after its check nothing is due for it."""
    start = time.time()
    if late == "registers":
        await _registers(db, "dora", None)
    await put(client, "RIC-T")
    await google.settled()
    google.answers = {"dora": [(403, {})]} if late == "refused" else {}
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    await google.restart()
    await _as_the_server_before_wrote_it(db)
    await db.execute(delete(SendPush).where(SendPush.kind == "alarm", SendPush.outcome == "no_phone"))
    if due == "after its check":
        await db.execute(update(SendAlarm).values(due_at=None))
    await db.commit()
    google.messages.clear()
    await _take_at(google, monkeypatch, start, 30)
    await _registers(db, "dora", "token-dora")
    for seconds in (40, 50, 60):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("dora", "alarm")]


async def test_what_an_older_server_takes_for_done_is_looked_at_again(client, google, village, db, monkeypatch):
    """Both run during a deploy. This one wrote what is due, and the older one ended its check after that."""
    await _registers(db, "anna", None)
    start = time.time()
    await put(client)
    await google.settled()
    await db.execute(update(SendAlarm).values(due_at=None))
    await db.commit()
    await _registers(db, "anna", "token-anna")
    ringing.use(process := google.process())
    await process._fcm.warm()
    google.messages.clear()
    await _take_at(google, monkeypatch, start, 40)
    assert google.took() == [("anna", "alarm")]
    # and when its time is over it is not asked for again and again
    await check(google)
    await _take_at(google, monkeypatch, start, TTL_S + 1)
    assert not await process.store.is_due("live")


async def test_an_alarm_that_an_older_server_made_real_is_never_skipped(client, google, village, db, monkeypatch):
    """This one was through with the test. The older one calls the others, ends its check, and leaves nothing due. Dora had no
    phone for the test, and registers then."""
    await _registers(db, "dora", None)
    start = time.time()
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    await check(google)
    row = await db.scalar(select(SendAlarm).execution_options(populate_existing=True))
    assert row.due_at is None
    row.seen_at = start + 200
    row.data = row.data | {"kind": "alarm", "rev": test["rev"] + 100, "seen_at": start + 200}
    at, who = (
        datetime.fromtimestamp(start + 200, UTC),
        {"person_id": str(village["anna"].id), "device_id": "phone-anna", "owner": "older", "until": 0},
    )
    db.add(
        SendPush(
            event="older",
            alarm_id=row.alarm_id,
            rev=test["rev"] + 100,
            kind="alarm",
            at=at,
            mode="live",
            outcome="sent",
            **who,
        )
    )
    await db.commit()
    google.messages.clear()
    await _registers(db, "dora", "token-dora")
    ringing.use(process := google.process())
    await process._fcm.warm()
    for seconds in (240, 250):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("dora", "alarm")]


async def test_an_alarm_that_an_older_server_made_real_without_a_call_is_as_old_as_that(
    client, google, village, db, monkeypatch
):
    """Nobody had a phone for the test, and it called nobody when that became real 11 minutes later. Dora registers then."""
    for name in village:
        await _registers(db, name, None)
    start, real = time.time(), 11 * 60
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    await check(google)
    rev = max(test["rev"] + 100, int(start + real))
    row = await db.scalar(select(SendAlarm).execution_options(populate_existing=True))
    row.seen_at, row.due_at = start + real, None
    await _as_the_server_before_wrote_it(db, kind="alarm", rev=rev, seen_at=start + real)
    google.messages.clear()
    await _registers(db, "dora", "token-dora")
    ringing.use(process := google.process())
    await process._fcm.warm()
    for seconds in (real + 1, real + 7):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("dora", "alarm")]


@pytest.mark.parametrize("answer", ["coming", "not_coming"])
async def test_an_answer_of_an_older_app_goes_by_its_time(client, google, village, db, answer):
    """It does not say what it showed, and the test asks for «Gehört» alone. Its receipts go by the phone's clock, and its
    answers by the station's: a receipt says nothing about the time of an answer."""
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    db.add(
        Receipt(
            alarm_id=test["alarm_id"],
            device_id="phone-dora",
            rev=test["rev"],
            person_id=village["dora"].id,
            received_at=datetime.fromtimestamp(time.time() - 300, UTC),
            rang=True,
        )
    )
    await db.commit()
    pressed = time.time()
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    assert await _says(db, village["dora"], test["alarm_id"], at=pressed) == 409
    assert await _says(db, village["dora"], test["alarm_id"], at=time.time(), answer=answer) == 200
    said = select(AlarmPerson.answer).where(AlarmPerson.person_id == village["dora"].id)
    assert await db.scalar(said) == answer


async def test_an_older_app_says_not_coming_only_to_a_real_alarm(client, google, village, db):
    """Also when its clock is behind."""
    test = (await put(client, "RIC-T")).json()
    await google.settled()
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    who, at = village["dora"], time.time() - 300
    assert await _says(db, who, test["alarm_id"], at=at, answer="not_coming") == 200


@pytest.mark.parametrize("calls", ["one call", "no call"])
def test_a_source_that_repeats_an_old_alarm_rings_nobody(calls):
    """Dora had no phone for the test, and the older server that made it real did not call her again. A day later it heard of the
    alarm once more, and now this one starts."""
    groups = tuple(
        rules.Group(c, c, frozenset({c}), k, frozenset({who}))
        for c, k, who in (("t", "test", "dora"), ("g", "alarm", "emil"))
    )
    people, now = {"dora": True, "emil": False}, time.time()
    said = {"source": "s", "number": "A-1", "kind": "alarm", "content": CONTENT, "dispatched_at": now}
    it = book.Book("older", "live")
    for codes, at in ((["t"], now), (["t", "g"], now + 1)):
        it.apply(sending._event("intake", codes=codes, **said) | {"at": at}, rules.Directory(groups, people, ()), at)
    one = next(iter(it.open.values()))
    assert one.kind == "alarm"
    day = now + 86_400
    left = book.from_state(one.state() | {"seen_at": day, "written_rev": 0})
    left.pushes = {
        k: p for k, p in one.pushes.items() if p.kind == "test" or (calls == "one call" and p.person_id != "dora")
    }
    phone = rules.Device("phone-dora", "dora", "android", "token", "", True, {}, 2)
    assert left.late(rules.Directory(groups, people, (phone,)), day + 10) == []


async def test_an_alarm_that_an_older_server_changed_in_between_counts_as_new_words(client, google, village, db):
    """During a deploy it can write after the new one, and hands on what it does not know."""
    await put(client, "RIC-T")
    await google.settled()
    row = await db.scalar(select(SendAlarm))
    changed = {"kind": "alarm", "rev": row.data["rev"] + 100}
    one = book.from_state(row.data | changed)
    assert (one.real_rev, one.words_rev) == (one.rev, one.rev)
    assert book.from_state(one.state()) == one


def _tester() -> tuple[book.Book, rules.Directory, dict[str, Any], float]:
    """A book where «t» is a test and «g» an alarm, both for Dora, and what the source says."""
    groups = tuple(
        rules.Group(c, c, frozenset({c}), k, frozenset({"dora"})) for c, k in (("t", "test"), ("g", "alarm"))
    )
    phone = rules.Device("phone-dora", "dora", "android", "token", "", True, {}, 2)
    now = time.time()
    said = {"source": "s", "number": "A-1", "kind": "alarm", "content": CONTENT, "dispatched_at": now}
    return book.Book("this", "live"), rules.Directory(groups, {"dora": True}, (phone,)), said, now


def test_an_answer_to_the_test_is_over_in_the_step_that_makes_it_real():
    """After an outage one step stores the real call and takes up its pushes. Its answers are from before."""
    one, directory, said, now = _tester()
    directory = replace(directory, answered={"A~1": {"dora": 0}})
    said["occurrence"] = "A~1"
    one.apply(sending._event("intake", codes=["t"], **said), directory, now)
    one.apply(sending._event("intake", codes=["t", "g"], **said), directory, now)
    later = now + book.LEASE_S + 1
    (order,) = one.apply(sending._event("take", holds=[]), directory, later)
    assert [(p.kind, p.outcome) for p in order.pushes] == [("alarm", "pending")]


def test_an_answer_counts_for_the_real_alarm_that_a_process_rang_from_memory():
    """Its revision is lower than the one that the database gave to the same call of another process."""
    one, directory, said, now = _tester()
    test = one.apply(sending._event("intake", codes=["t"], **said), directory, now)[0]
    memory = book.Book("other", "live", open=copy.deepcopy(one.open))
    real = sending._event("intake", codes=["t", "g"], **said)
    (rang, *_) = memory.apply(real | {"memory": True}, directory, now)
    one.apply(sending._event("intake", codes=["t", "g"], **said), directory, now + 1)
    assert test.rev < rang.rev < one.open[test.alarm_id].real_rev
    ring = replace(rang.pushes[0], outcome=rules.SENT)
    (order, *_) = one.apply(real | {"rang": [ring], "sent": rang.copy}, directory, now + 2)
    assert order.copy.real_rev == rang.rev


async def test_a_tester_without_an_address_rings_late_for_the_real_alarm(client, google, db, monkeypatch):
    await _registers(db, "dora", None)
    start = time.time()
    await put(client, "RIC-T")
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 300)
    await put(client, "RIC-T", "RIC-1")
    await google.settled()
    google.messages.clear()
    await _registers(db, "dora", "token-new")
    for seconds in (TTL_S + 60, TTL_S + 70):  # the ten minutes of the real call
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("new", "alarm")]


async def test_a_missing_phone_has_the_time_of_its_newest_call(client, google, village, db, monkeypatch):
    """Beat is called with a further group, minutes after the first one."""
    await _registers(db, "beat", None)
    start = time.time()
    await put(client, "RIC-1")
    await google.settled()
    monkeypatch.setattr("time.time", lambda: start + 300)
    await put(client, "RIC-1", "RIC-2")
    await google.settled()
    google.messages.clear()
    await _registers(db, "beat", "token-new")
    await _take_at(google, monkeypatch, start, TTL_S + 60)
    assert google.took() == [("new", "alarm")]


async def test_a_late_phone_gets_the_stand_down_too(client, google, db, monkeypatch):
    """A source says it as a message of its own: it names no alarm, so that one stays open and rings."""
    await _registers(db, "anna", None)
    start = time.time()
    await put(client)
    monkeypatch.setattr("time.time", lambda: start + 60)
    body = fire(title="Einsatzabbruch", kind="message")
    await client.put("/api/intake/alarms/news-1", json=body, headers=bearer(SOURCE_KEY))
    await google.settled()
    google.messages.clear()
    await _registers(db, "anna", "token-new")
    for seconds in (240, 250):
        await _take_at(google, monkeypatch, start, seconds)
    assert sorted(google.took()) == [("new", "alarm"), ("new", "message")]


@pytest.mark.parametrize("why", ["too old", "ended", "answered", "off", "other group", "test of one phone"])
async def test_a_late_phone_stays_silent_when_nobody_waits_for_it(client, google, village, db, monkeypatch, why):
    await _registers(db, "anna", None)
    start = time.time()
    if why == "test of one phone":
        await give_phone(db, village["anna"], "second", proto=2)
        await ringing.sender().dispatch("eine-1", None, "test", CONTENT, device_ids=["phone-second"])
    else:
        alarm = (await put(client, "RIC-2" if why == "other group" else "RIC-1")).json()
    await google.settled()
    google.messages.clear()
    if why == "ended":
        await ringing.sender().end(alarm["alarm_id"], "person:x", alarm["rev"])
    if why == "answered":
        phone = await sign_in(db, village["anna"])
        said = {"answer": "not_coming", "at": datetime.now(UTC).isoformat()}
        await phone.put(f"/api/crew/alarms/{alarm['alarm_id']}/answer", json=said)
    village["anna"].rings = why != "off"
    await _registers(db, "anna", "token-new")
    for seconds in (TTL_S + 1, TTL_S + 20) if why == "too old" else (30, 40):
        await _take_at(google, monkeypatch, start, seconds)
    assert ("new", "alarm") not in google.took()


async def test_nobody_looks_for_late_phones_after_ten_minutes(client, google, db, monkeypatch):
    start = time.time()
    await put(client)
    await google.settled()
    await check(google)
    await _take_at(google, monkeypatch, start, TTL_S + 1)
    assert not await ringing.sender().store.is_due("live")


@pytest.mark.parametrize("status", [400, 403])
async def test_a_refused_push_is_tried_again_every_half_minute_for_ten_minutes(client, google, db, monkeypatch, status):
    """A refusal that ends costs nobody the alarm. IT hears of it once."""
    start = time.time()
    google.answers = {"beat": [(status, {})] * 99}
    await put(client)
    await google.settled()
    google.messages.clear()
    await _take_at(google, monkeypatch, start, rules.REFUSED_WAITS_S - 2)
    assert len(google.answers["beat"]) == 98
    for seconds in range(35, TTL_S + 120, 35):
        await _take_at(google, monkeypatch, start, seconds)
    assert len(google.answers["beat"]) == 98 - TTL_S // 35
    assert google.took() == [] and await outcomes(db) == {"anna": "sent", "beat": "failed"}
    assert [t for t in google.told if "lehnt" in t and "bestätigt" not in t] == [
        f"Alarm A-1: Google lehnt Pushes ab (HTTP {status})"
    ]


async def test_a_refusal_of_a_minute_costs_nobody_the_alarm(client, google, db, monkeypatch):
    start = time.time()
    google.answers = {"anna": [(403, {})] * 2, "beat": [(403, {})]}
    await put(client)
    await google.settled()
    await _take_at(google, monkeypatch, start, 35)
    assert google.rings() == [("beat", 1)]
    await _take_at(google, monkeypatch, start, 70)
    assert google.rings() == [("anna", 1)]
    await notices()
    assert google.told == ["Alarm A-1: Google lehnt Pushes ab (HTTP 403) · kein Telefon erreicht"]


async def test_a_refused_correction_reaches_the_phone_later(client, google, db, monkeypatch):
    start = time.time()
    await put(client)
    await google.settled()
    google.messages.clear()
    google.answers = {"beat": [(400, {})]}
    await put(client, address="Weg 2")
    await google.settled()
    assert google.took() == [("anna", "update")]
    await _take_at(google, monkeypatch, start, 40)
    assert google.took() == [("beat", "update")]


async def test_the_newest_correction_reaches_a_phone_with_a_new_address(client, google, db, monkeypatch):
    start = time.time()
    await put(client)
    await google.settled()
    google.messages.clear()
    google.answers = {"beat": [GONE]}
    for title in ("Brand mittel", "Brand gross"):
        await put(client, title=title)
        await google.settled()
    google.messages.clear()
    await _registers(db, "beat", "token-new")
    for seconds in (40, 50):
        await _take_at(google, monkeypatch, start, seconds)
    assert [decrypt(m["data"])["title"] for m in google.messages] == ["Brand gross"]
    assert google.took() == [("new", "update")]


@pytest.mark.parametrize("why", ["ended", "answered"])
async def test_a_refused_push_is_not_tried_again_for_nothing(client, google, village, db, monkeypatch, why):
    start = time.time()
    google.answers = {"beat": [(400, {})]}
    alarm = (await put(client)).json()
    await google.settled()
    if why == "ended":
        await ringing.sender().end(alarm["alarm_id"], "person:x", alarm["rev"])
    else:
        phone = await sign_in(db, village["beat"])
        said = {"answer": "coming", "at": datetime.now(UTC).isoformat()}
        await phone.put(f"/api/crew/alarms/{alarm['alarm_id']}/answer", json=said)
    await google.settled()
    google.messages.clear()
    await _take_at(google, monkeypatch, start, 40)
    assert google.took() == []


async def test_a_phone_that_changes_hands_gets_nothing_for_its_old_owner(client, google, village, db, monkeypatch):
    monkeypatch.setattr(sending, "FRESH_S", 0)
    process = ringing.sender()

    async def slow_sign_in(**_: Any) -> None:
        async with asyncio.Lock():
            await db.execute(update(Device).where(Device.id == "phone-beat").values(person_id=village["carla"].id))
            await db.commit()

    monkeypatch.setattr(process._fcm, "warm", slow_sign_in)
    await process.dispatch("eine-1", None, "alarm", CONTENT, person_ids=[str(village["beat"].id)])
    await google.settled()
    assert google.took() == [] and await outcomes(db) == {"beat": "failed"}


async def test_a_new_owner_of_a_phone_gets_no_update_of_an_old_alarm(client, google, village, db, monkeypatch):
    monkeypatch.setattr(sending, "FRESH_S", 0)
    await put(client)
    await google.settled()
    assert google.took() == BOTH
    await db.execute(update(Device).where(Device.id == "phone-beat").values(person_id=village["dora"].id))
    await db.commit()
    await put(client, address="Beispielweg 2, Musterdorf")
    await google.settled()
    assert google.took() == [("anna", "update")]


async def test_no_try_starts_after_the_deadline(client, google, db, monkeypatch):
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.7)
    google.answers = {"anna": [(503, {})] * 9}
    google.hangs = {"beat"}
    start = time.monotonic()
    await put(client)
    await google.settled()
    assert time.monotonic() - start < 1.5
    assert await outcomes(db) == {"anna": "pending", "beat": "pending"}


async def test_a_phone_that_a_slow_google_did_not_take_is_tried_again(client, google, village, db, monkeypatch):
    """By the same process after a moment, by the next one after a crash, and for ten minutes."""
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.3)
    monkeypatch.setattr(sending, "RETRY_S", 0.2)
    google.hangs = {"anna", "beat"}
    await put(client)
    await google.settled()
    google.hangs = {"beat"}
    await asyncio.sleep(0.4)
    await google.settled()
    assert google.took() == [("anna", "alarm")]
    process = google.crash()
    later(monkeypatch, book.LEASE_S + 1)
    google.hangs = set()
    # The clock stands still from here: a push that runs out of time is not due again, so it gets the real limit.
    monkeypatch.setattr(sending, "SEND_LIMIT_S", book.SEND_LIMIT_S)
    async with asyncio.timeout(20):
        while await outcomes(db) != {"anna": "sent", "beat": "sent"}:
            await process.take()  # again and again, as in `run`: on a slow computer the database can miss one
            await google.settled()
    assert google.took() == [("beat", "alarm")]


async def test_no_push_starts_when_the_alarm_is_ten_minutes_old(client, google, db, monkeypatch):
    """Also one that was taken up a moment before."""
    sign_in_ = ringing.sender()._fcm.warm
    now = time.time()

    async def slow_sign_in(**over: Any) -> None:
        monkeypatch.setattr("time.time", lambda: now + 601)
        await sign_in_(**over)

    monkeypatch.setattr(ringing.sender()._fcm, "warm", slow_sign_in)
    await put(client)
    await google.settled()
    assert google.took() == [] and await outcomes(db) == {"anna": "expired", "beat": "expired"}


async def test_a_push_that_waits_for_google_does_not_put_the_notice_off(client, google, db, monkeypatch):
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.2)
    google.hangs = {"beat"}
    await put(client)
    await google.settled()
    process = google.crash()
    now = time.time()
    monkeypatch.setattr("time.time", lambda: now + book.CHECK_AFTER_S + 1)
    await process.take()
    await google.settled()
    while tasks := [t for t in process._tasks if "check" in t.get_name()]:
        await asyncio.wait(tasks)
    assert google.told and "nur 0 von 2 Personen bestätigt" in google.told[0]
    monkeypatch.setattr("time.time", lambda: now + 601)
    google.hangs = set()
    google.took()
    await process.take()
    await google.settled()
    assert google.took() == [] and (await outcomes(db))["beat"] == "expired"


async def test_an_update_waits_for_the_alarm_of_the_other_process(google, monkeypatch):
    monkeypatch.setattr(sending, "OTHER_PROCESS_S", 0.02)
    first, second = ringing.sender(), google.process()
    await second._read()
    send = first._push_one

    async def slow(*args: Any):
        await asyncio.sleep(0.2)
        return await send(*args)

    monkeypatch.setattr(first, "_push_one", slow)
    await intake(first)
    await intake(second, lat=47.5, lng=7.5)
    await google.settled()
    assert [m["data"]["k"] for m in google.messages] == ["alarm", "alarm", "update", "update"]


# --- restarts, crashes, two processes -----------------------------------------------------------


async def test_a_crash_between_the_row_and_the_push_loses_no_alarm(client, google, db, monkeypatch):
    """The answer to the source was «stored». The next process rings, once the old one must be gone."""
    monkeypatch.setattr(ringing.sender(), "_carry_out", lambda *_: None)
    assert (await put(client)).status_code == 200
    process = google.crash()
    await process.take()
    await google.settled()
    assert google.took() == []  # the old process may still send
    later(monkeypatch, book.LEASE_S + 1)
    await process.take()
    await google.settled()
    assert google.took() == BOTH
    await put(client)
    await google.settled()
    assert google.took() == [] and await outcomes(db) == {"anna": "sent", "beat": "sent"}


async def test_after_a_kill_the_next_process_rings_soon(client, google, village, monkeypatch):
    """In real time, with a second for each wait: the row is there, and its process is gone before the first push."""
    assert book.LEASE_S + sending.TAKE_S <= 15
    monkeypatch.setattr(book, "LEASE_S", 1)
    monkeypatch.setattr(sending, "TAKE_S", 1)
    monkeypatch.setattr(ringing.sender(), "_carry_out", lambda *_: None)
    killed = time.monotonic()
    await put(client)
    process = google.crash()
    process.spawn("maintain", process.maintain())
    await until(lambda: len(google.messages) == 2)
    assert time.monotonic() - killed < 3
    assert google.took() == BOTH


async def test_a_slow_push_stays_with_its_process(client, google, village, monkeypatch):
    """Longer than the lease: the process says that it is still there, also to itself."""
    monkeypatch.setattr(book, "LEASE_S", 0.6)
    monkeypatch.setattr(sending, "HOLD_S", 0.1)
    first, other = ringing.sender(), google.process()
    await other._read()
    google.lost = {"anna", "beat"}
    await put(client)
    for _ in range(12):
        await asyncio.sleep(0.1)
        await other.take()
        await first.take()
    assert google.took() == BOTH


async def test_checks_leave_room_for_an_alarm(client, google, village):
    process = ringing.sender()
    one = next(iter(process._phones.values()))
    google.lost = {"anna"}
    asking = asyncio.create_task(process.send_check([replace(one, device_id=f"p-{n}") for n in range(300)]))
    await until(lambda: google.messages)
    await asyncio.sleep(0.3)
    assert len(google.messages) <= sending.CONNECTIONS / 2
    asking.cancel()


async def test_only_a_first_ring_waits_for_nothing_else(client, google, village, monkeypatch):
    """Every place for checks, repeats and updates is taken by slow ones."""
    monkeypatch.setattr(ringing.sender(), "_places", sending._Places(0))
    await put(client, "RIC-1")
    await until(lambda: len(google.messages) == 2)
    await put(client, "RIC-1", address="Beispielweg 2")
    await put(client, "RIC-1", "RIC-2", address="Beispielweg 2")
    await until(lambda: len(google.messages) > 2)
    await asyncio.sleep(0.2)
    assert google.took() == [("anna", "alarm"), ("beat", "alarm"), ("carla", "alarm")]


async def test_the_end_goes_before_everything_that_waits():
    """Slow checks leave places free, and when all are taken the order counts, not who came first."""
    places, order, leave = sending._Places(sending.BACKGROUND), [], asyncio.Event()

    async def one(kind: str) -> None:
        async with places.one(kind):
            order.append(kind)
            await leave.wait()

    kinds = ("check", "alarm", "update", "ended")
    async with asyncio.TaskGroup() as tasks:
        for kind in kinds:
            for _ in range(sending.BACKGROUND):
                tasks.create_task(one(kind))
        await until(lambda: len(order) == sending.BACKGROUND)
        await asyncio.sleep(0)
        assert all(kind in order for kind in kinds)
        order.clear()
        leave.set()
    assert order == sorted(order, key=lambda kind: sending.ORDER[kind])


async def test_the_next_process_sends_what_a_shutdown_left(client, google, monkeypatch):
    monkeypatch.setattr(sending, "SHUTDOWN_S", 0.2)
    google.hangs = {"beat"}
    await put(client)
    process = await google.restart()
    assert google.took() == [("anna", "alarm")]
    google.hangs = set()
    for _ in range(2):
        await process.take()
        await google.settled()
    assert google.took() == [("beat", "alarm")]


async def test_each_push_has_its_own_ten_minutes(client, google, db, monkeypatch):
    """Carla's group is alarmed nine minutes later: that gives Beat no more time."""
    monkeypatch.setattr(sending, "SHUTDOWN_S", 0.2)
    now = time.time()
    google.hangs = {"beat", "carla"}
    await put(client)
    monkeypatch.setattr("time.time", lambda: now + 540)
    await put(client, "RIC-1", "RIC-2")
    process = await google.restart()
    google.took()
    google.hangs = set()
    monkeypatch.setattr("time.time", lambda: now + 660)
    await process.take()
    await google.settled()
    assert int(google.messages[-1]["android"]["ttl"][:-1]) <= 480
    assert google.took() == [("carla", "alarm")]
    assert (await outcomes(db))["beat"] == "expired"


async def test_two_processes_ring_once(google):
    first, second = ringing.sender(), google.process()
    await asyncio.gather(*(intake(p) for p in (first, second, first, second)))
    await intake(second, "ric-2")
    await intake(first, "ric-2")
    await asyncio.gather(first.take(), second.take())
    await google.settled()
    assert google.took() == [*BOTH, ("carla", "alarm")]


async def test_a_check_that_a_crash_ended_is_done_by_the_next_process(client, google, monkeypatch):
    await put(client)
    await google.settled()
    process = google.crash()
    later(monkeypatch, book.CHECK_AFTER_S + 1)
    await process.take()
    while process._tasks:
        await asyncio.wait(set(process._tasks))
    assert google.told == ["Alarm A-1: nur 0 von 2 Personen bestätigt"]


# --- the database does not answer ---------------------------------------------------------------


@contextlib.contextmanager
def no_database(monkeypatch, fault: str = "refused"):
    @contextlib.asynccontextmanager
    async def broken(_self):
        if fault == "refused":
            raise OSError
        await asyncio.sleep(3600)
        yield

    with monkeypatch.context() as m:
        m.setattr(Store, "session", broken)
        m.setattr(sending, "STEP_LIMIT_S", 0.05)
        yield


async def test_who_can_ring_stays_healthy_without_the_database(client, google, monkeypatch):
    """A host restarts what is not healthy, and a new process would have no phones to ring."""

    @contextlib.asynccontextmanager
    async def gone():
        raise OSError
        yield

    assert (await client.get("/api/health")).json() == {"status": "ok"}
    monkeypatch.setattr(main, "sessions", gone)
    assert (await client.get("/api/health")).json() == {"status": "memory"}
    ringing.use(new := google.process())
    assert (await client.get("/api/health")).status_code == 503
    monkeypatch.undo()
    assert not new.ready()
    await new._read()
    assert not new.ready()  # Google has not taken the account
    await new._fcm.warm()
    assert new.ready()


@pytest.mark.parametrize("fault", ["refused", "slow"])
async def test_without_the_database_it_rings_from_memory(client, google, db, monkeypatch, fault):
    """The source hears 503 and says it again. Then the database learns who has rung."""
    with no_database(monkeypatch, fault):
        assert (await put(client)).status_code == 503
        assert (await put(client)).status_code == 503
        await google.settled()
        assert google.took() == BOTH
    again = await put(client)
    assert (again.status_code, again.json()["phones"]) == (200, 2)
    await google.settled()
    assert google.took() == [] and await outcomes(db) == {"anna": "sent", "beat": "sent"}
    await google.restart()
    await put(client)
    await google.settled()
    assert google.took() == []


async def test_an_alarm_from_memory_reaches_the_database_without_another_word(client, google, village, db, monkeypatch):
    with no_database(monkeypatch):
        await put(client)
        await google.settled()
    await ringing.sender().take()
    shown = (await (await sign_in(db, village["anna"])).get("/api/crew/alarms")).json()
    assert len(shown) == 1 and shown[0]["id"].startswith("A-1~")


async def test_by_hand_nothing_rings_without_the_database(google, village, db, monkeypatch):
    process, who = ringing.sender(), [str(village["anna"].id)]
    with no_database(monkeypatch):
        reply = await process.dispatch("eine-1", "live", "alarm", CONTENT, person_ids=who)
    assert reply.refused == "unknown"
    await process.take()
    await google.settled()
    assert google.took() == []


async def test_an_order_whose_answer_was_lost_rings_and_is_never_called_unsent(google, village, monkeypatch):
    """The database took it, but its answer came too late."""
    process, who = ringing.sender(), [str(village["anna"].id)]
    step = process.store.step

    async def slow(*args: Any):
        await step(*args)
        await asyncio.sleep(3600)

    with monkeypatch.context() as m:
        m.setattr(process.store, "step", slow)
        m.setattr(sending, "STEP_LIMIT_S", 0.5)
        assert (await process.dispatch("eine-1", "live", "alarm", CONTENT, person_ids=who)).refused == "unknown"
    again = await process.dispatch("eine-1", "live", "alarm", CONTENT, person_ids=who)
    assert (again.result["repeated"], again.result["phones"]) == (True, 1)
    await google.settled()
    assert google.took() == [("anna", "alarm")]
    assert ringing._refused(book.Reply(refused="unknown")).detail["code"] == "unknown"


@pytest.mark.parametrize("when", ["now", "from memory"])
async def test_what_the_database_refuses_holds_up_no_other_alarm(client, google, village, db, monkeypatch, when):
    """Something in one alarm is not for the database. It rings, its source never hears «stored», and the next ones are
    stored."""
    process, bad = ringing.sender(), "Rauch\x00"
    if when == "now":
        assert (await intake(process, text=bad)).refused == "store"
    else:
        with no_database(monkeypatch):
            assert (await intake(process, text=bad)).refused == "store"
    await google.settled()
    assert google.took() == BOTH
    for _ in range(3):  # its source tries again
        assert (await intake(process, text=bad)).refused == "store"
    r = await client.put("/api/intake/alarms/A-2", json=fire("RIC-2"), headers=bearer(SOURCE_KEY))
    await google.settled()
    assert r.status_code == 200 and google.took() == [("beat", "alarm"), ("carla", "alarm")]
    beat = await sign_in(db, village["beat"])
    assert [a["title"] for a in (await beat.get("/api/crew/alarms")).json()] == ["Brand klein", "Alarm"]
    assert process._unwritten == [] and process._results == {}
    await notices()
    assert [t for t in google.told if "nimmt ihn nicht an" in t] == [google.told[0]]
    assert "Rauch" not in str(google.told)
    # nothing of it waits, and the year's proof has the gap
    assert (await db.scalars(select(SendAlarm.number))).all() == ["A-2"]
    assert {p.alarm_id for p in await db.scalars(select(SendPush))} == {r.json()["alarm_id"]}
    page = await admin_browser(db)
    proof = {a["number"]: (a["failed"], a["people"], a["nothing"]) for a in (await page.get(PROOF)).json()}
    assert proof == {"A-1": (True, 2, 2), "A-2": (False, 2, 2)}
    # by hand the refusal is certain: nothing was sent
    who = [str(village["anna"].id)]
    content = {**CONTENT, "text": bad}
    assert (await process.dispatch("eine-1", "live", "alarm", content, person_ids=who)).refused == "store"
    assert google.took() == [] and process._unwritten == []


async def test_a_database_that_takes_nothing_loses_no_alarm(client, google, village, db, monkeypatch):
    """Whatever its error is: only one that takes other things can say that an alarm is at fault."""

    async def broken(*_: Any):
        raise ValueError

    with monkeypatch.context() as m:
        m.setattr(ringing.sender().store, "step", broken)
        assert (await put(client)).status_code == 503
        await google.settled()
    await ringing.sender().take()
    assert (await db.scalars(select(Alarm.number))).all() == ["A-1"] and google.took() == BOTH


@pytest.mark.parametrize(
    ("error", "is_away"),
    [
        (OSError(), True),
        (TimeoutError(), True),
        (asyncpg.AdminShutdownError(), True),
        (asyncpg.TooManyConnectionsError(), True),
        (asyncpg.DiskFullError(), True),
        (asyncpg.InterfaceError("closed"), True),
        (asyncpg.CharacterNotInRepertoireError(), False),
        (asyncpg.DataError("an argument"), False),
        (asyncpg.NotNullViolationError(), False),
        (KeyError(), False),
    ],
)
def test_which_errors_say_that_the_database_is_away(error, is_away):
    assert away(error) is is_away
    wrapped = DBAPIError("select", {}, Exception())
    wrapped.orig.__cause__ = error
    assert away(wrapped) is is_away or isinstance(error, KeyError)


async def test_an_older_process_hands_on_what_a_newer_one_wrote(client, db):
    await put(client)
    row = await db.scalar(select(SendAlarm))
    row.data = {**row.data, "of_tomorrow": 1}
    await db.commit()
    await client.put("/api/intake/alarms/A-2", json=fire(), headers=bearer(SOURCE_KEY))
    await db.refresh(row)
    assert row.data["of_tomorrow"] == 1


async def test_the_source_never_waits_for_the_admin_page(client, monkeypatch):
    """Its answer goes out before anything that needs a connection of the pages."""
    started = asyncio.Event()

    async def slow(*_: Any, **__: Any) -> None:
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr("app.doors.came", slow)
    sent: list[dict[str, Any]] = []
    body = json.dumps(fire()).encode()
    headers = [(k.lower().encode(), v.encode()) for k, v in (JSON | bearer(SOURCE_KEY)).items()]
    scope = {"type": "http", "method": "PUT", "path": "/api/intake/alarms/A-1", "query_string": b"", "headers": headers}

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Any) -> None:
        sent.append(message)

    call = asyncio.create_task(
        main.app({**scope, "scheme": "https", "server": ("alarm.example.org", 443)}, receive, send)
    )
    await asyncio.wait_for(started.wait(), 5)
    assert sent[0]["status"] == 200 and b"alarm_id" in b"".join(m.get("body", b"") for m in sent)
    assert not call.done()
    call.cancel()


# --- by hand ----------------------------------------------------------------------------------


@pytest.fixture
def order(client, google, monkeypatch):
    """``POST /api/station/dispatch`` with the key of a board."""
    configure(monkeypatch, consumer_keys=consumer("board", "dispatch"))

    async def post(**over: Any):
        body = {"expected_mode": "live", "external_ref": "nachalarm-1", "title": "Nachalarm", **over}
        r = await client.post("/api/station/dispatch", json=body, headers=bearer(key_of("board")))
        await google.settled()
        return r

    return post


async def test_an_alarm_by_hand_says_whom_it_did_not_reach(order, google, village, db):
    village["beat"].rings = False
    await db.execute(update(Device).where(Device.id == "phone-anna").values(push_token=None))
    await db.commit()
    r = await order(group_keys=["g1", "g2"])
    assert google.took() == [("carla", "alarm")]
    got = r.json()
    assert (got["phones"], got["without_phone"], got["not_on_list"], got["outcome"]) == (1, 1, 1, "partial")


async def test_one_reference_is_one_alarm_for_the_same_people(order, google, monkeypatch):
    first = (await order(group_keys=["g1"])).json()
    assert google.took() == BOTH and (first["outcome"], first["repeated"]) == ("all", False)
    again = (await order(group_keys=["g1"], title="Anders")).json()
    assert again == {**first, "repeated": True}
    r = await order(group_keys=["g2"])
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "crew_other_target")
    # also when sending was switched off since
    configure(monkeypatch, push_mode="off")
    ringing.use(google.process())
    assert (await order(group_keys=["g1"])).json() == again
    assert (await order(group_keys=["g1"], external_ref="nachalarm-2")).status_code == 409
    assert google.took() == []


async def test_a_test_by_hand_rings_as_a_test_and_is_no_alarm(order, google, client, db, monkeypatch):
    configure(monkeypatch, consumer_keys=consumer("board", "dispatch", "read"))
    first = await put(client)
    await google.settled()
    google.took()
    got = (await order(kind="test", group_keys=["g1"])).json()
    assert google.took() == [("anna", "test"), ("beat", "test")]
    answers = await client.get(f"/api/station/alarms/{got['alarm_id']}/answers", headers=bearer(key_of("board")))
    assert (answers.json()["kind"], answers.json()["open"]) == ("test", False)
    # the same reference never turns a test into an alarm
    assert (await order(kind="alarm", group_keys=["g1"])).status_code == 409 and google.took() == []
    page = await admin_browser(db)
    listed = (await page.get("/api/admin/alarms")).json()
    assert [(a["id"], a["kind"], a["origin"]) for a in listed] == [
        (got["alarm_id"], "test", "by_hand"),
        (first.json()["alarm_id"], "alarm", "centre"),
    ]
    assert (await page.get("/api/admin/overview")).json()["last_alarm"]["number"] == "A-1"


async def test_people_are_named_by_an_id_that_their_provider_gave(order, google, village, client, db, monkeypatch):
    configure(monkeypatch, consumer_keys=consumer("board", "dispatch", "read", "names"))
    anna = {"provider": "other", "external_id": "o-1"}
    stranger = {"provider": "other", "external_id": "o-99"}
    got = (await order(identities=[anna, stranger], person_ids=[str(village["beat"].id)])).json()
    assert google.took() == BOTH
    assert (got["phones"], got["unknown"], got["outcome"]) == (2, [stranger], "partial")
    r = await client.get(f"/api/station/alarms/{got['alarm_id']}/answers", headers=bearer(key_of("board")))
    assert r.json()["people"][0]["identities"] == [{"provider": PROVIDER, "external_id": "1"}, anna]
    # the same order again, also when the roster knows the stranger by now
    village["carla"].is_active = False
    await person(db, "Muster Neu", "9", other="o-99")
    again = (await order(identities=[stranger, anna], person_ids=[str(village["beat"].id)])).json()
    assert again["repeated"] and (again["alarm_id"], google.took()) == (got["alarm_id"], [])
    # nobody is left to ring
    nobody = await order(identities=[{"provider": "other", "external_id": "o-3"}], external_ref="nachalarm-2")
    assert (nobody.status_code, google.took()) == (422, [])


async def test_a_board_sees_the_phones_of_each_group_and_the_mode(order, village, client, db):
    village["beat"].rings = False
    await db.execute(update(Device).where(Device.id == "phone-anna").values(push_token=None))
    await db.commit()
    await give_phone(db, village["carla"], "second")
    key = bearer(key_of("board"))
    groups = {g["key"]: g for g in (await client.get("/api/station/groups", headers=key)).json()}
    assert [(g["people"], g["phones"], g["without_phone"]) for g in groups.values()] == [
        (2, 0, 1),
        (2, 2, 0),
        (1, 1, 0),
    ]
    assert (await client.get("/api/station/state", headers=key)).json() == {"mode": "live", "rights": ["dispatch"]}


async def test_a_key_hears_its_own_rights(client, monkeypatch):
    configure(monkeypatch, consumer_keys={**consumer("board", "read", "names", "dispatch"), **consumer("wall", "read")})
    for name, rights in (("board", {"read", "names", "dispatch"}), ("wall", {"read"})):
        said = (await client.get("/api/station/state", headers=bearer(key_of(name)))).json()["rights"]
        assert set(said) == rights and len(said) == len(rights)


async def test_a_page_that_shows_another_mode_rings_nobody(order, google):
    r = await order(group_keys=["g1"], expected_mode="shadow")
    assert (r.status_code, r.json()["detail"]["code"], r.json()["detail"]["mode"]) == (409, "crew_sender_mode", "live")
    for wrong, code in (
        ({"group_keys": ["g1"], "expected_mode": None}, "invalid"),
        ({"group_keys": ["g9"]}, "unknown_target"),
        ({"person_ids": [str(uuid.uuid4())]}, "unknown_target"),
        ({"identities": [{"provider": "other", "external_id": "o-99"}]}, "nobody"),
    ):
        r = await order(**wrong)
        assert (r.status_code, r.json()["detail"]["code"]) == (422, code)
    assert google.took() == []
    assert (await order(group_keys=["g1"])).status_code == 200  # the reference is still free


async def _gone(*_: Any, **__: Any):
    raise OSError


ANNA = {"provider": PROVIDER, "external_id": "1"}


async def test_a_first_order_that_did_nothing_says_so(order, google, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(ringing, "_who", _gone)
        r = await order(identities=[ANNA])
        assert (r.status_code, r.json()["detail"]["code"]) == (503, "not_sent")
    configure(monkeypatch, push_mode="off")
    ringing.use(google.process())
    r = await order(identities=[ANNA], expected_mode="off")
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "sending_off")
    assert google.took() == []


@pytest.mark.parametrize("since", ["off", "no roster", "left"])
async def test_a_repeat_gets_the_first_order_whatever_happened_since(order, google, village, db, monkeypatch, since):
    """The reply to the first one was lost."""
    whom = [ANNA, {"provider": "other", "external_id": "o-99"}]
    first = (await order(identities=whom)).json()
    assert google.took() == [("anna", "alarm")] and first["unknown"] == whom[1:]
    if since == "off":
        configure(monkeypatch, push_mode="off")
        ringing.use(google.process())
    elif since == "no roster":
        monkeypatch.setattr(ringing, "_who", _gone)
    else:
        village["anna"].is_active = False
        await db.commit()
    assert (await order(identities=whom)).json() == {**first, "repeated": True}
    r = await order(identities=whom[1:])
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "crew_other_target")
    assert google.took() == []


@pytest.mark.parametrize("since", ["off", "live"])
async def test_a_repeat_that_cannot_be_looked_up_is_uncertain(order, google, db, monkeypatch, since):
    page = await admin_browser(db)
    assert (await order(identities=[ANNA])).status_code == 200
    if since == "off":
        configure(monkeypatch, push_mode="off")
        ringing.use(google.process())
    monkeypatch.setattr(ringing, "_who", _gone)
    monkeypatch.setattr(ringing.sender().store, "first", _gone)
    body = {"expected_mode": since, "external_ref": "nachalarm-1", "title": "Nachalarm", "identities": [ANNA]}
    answers = [await order(identities=[ANNA]), await page.post("/api/admin/dispatch", json=body)]
    monkeypatch.setattr(admin_auth, "get_admin", _gone)
    answers.append(await page.post("/api/admin/dispatch", json=body))
    assert [(r.status_code, r.json()["detail"]["code"]) for r in answers] == [(503, "unknown")] * 3


async def test_a_look_up_waits_for_the_order_that_is_being_stored(order, google, village, monkeypatch):
    process = ringing.sender()
    keep = process.store._station.keep
    storing = asyncio.Event()

    async def slow_keep(*args: Any) -> None:
        await keep(*args)
        storing.set()
        await asyncio.sleep(0.3)

    monkeypatch.setattr(process.store._station, "keep", slow_keep)
    first = asyncio.create_task(order(identities=[ANNA]))
    await storing.wait()
    monkeypatch.setattr(ringing, "_who", _gone)
    second = await order(identities=[ANNA])
    assert second.json() == {**(await first).json(), "repeated": True}


async def test_a_test_rings_the_own_phone_only(google, village, db, monkeypatch):
    monkeypatch.setattr(ringing, "TEST_DELAY_S", 0)
    await give_phone(db, village["anna"], "second")
    anna, beat = await sign_in(db, village["anna"]), await sign_in(db, village["beat"])
    url, live = "/api/crew/devices/phone-anna/test", {"expected_mode": "live"}
    r = await beat.post(url, json=live)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "phone_unknown")
    assert (await anna.post(url, json={"expected_mode": "shadow"})).status_code == 409
    assert (await anna.post(url, json=live)).status_code == 202
    await asyncio.gather(*ringing._later)
    await google.settled()
    assert google.took() == [("anna", "test")]
    assert [(await anna.post(url, json=live)).status_code for _ in range(3)] == [202, 202, 429]
    await asyncio.gather(*ringing._later)


@pytest.mark.parametrize("change", ["ended", "handed on", "muted"])
async def test_a_test_checks_again_before_it_rings(google, village, db, monkeypatch, change):
    monkeypatch.setattr(ringing, "TEST_DELAY_S", 1)
    anna, beat = await sign_in(db, village["anna"]), await sign_in(db, village["beat"])
    mine = device(push_token="token-anna")
    assert (await anna.put("/api/crew/devices/phone-anna", json=mine)).status_code == 200
    assert (await anna.post("/api/crew/devices/phone-anna/test", json={"expected_mode": "live"})).status_code == 202
    if change == "ended":
        await anna.delete("/api/crew/session")
    elif change == "handed on":
        assert (await beat.put("/api/crew/devices/phone-anna", json=mine)).status_code == 200
    else:
        await anna.put("/api/crew/devices/phone-anna", json={**mine, "muted": True})
    await asyncio.gather(*ringing._later)
    await google.settled()
    assert google.took() == []


async def test_a_message_of_a_program_reaches_the_phones_once(client, google, monkeypatch):
    configure(monkeypatch, consumer_keys=consumer("wall", "notices"))
    notice = {"external_ref": "wache:1", "title": "Störung", "group_keys": ["g1"]}
    for _ in range(2):
        r = await client.post("/api/station/messages", json=notice, headers=bearer(key_of("wall")))
        assert r.status_code == 201
        await google.quiet()
    assert google.took() == [("anna", "message"), ("beat", "message")]


async def _others(db, many: int, waits_for: str = "") -> None:
    """So many newer alarms. `waits_for`: a person without a phone whom all of them call, so each is due again after every
    step. Else there is nothing to do for them."""
    row = await db.scalar(select(SendAlarm).limit(1))
    now = time.time()
    for n in range(many):
        seen, name = now + 1 + n / 1000, f"voll-{n}"
        one = book.Incident(name, name, "live", "alarm", seen, seen, seen)
        if waits_for:
            one.look_at = seen
            call = {
                "alarm_id": name,
                "mode": "live",
                "rev": 1,
                "kind": "alarm",
                "person_id": waits_for,
                "owner": "",
                "until": 0,
            }
            db.add(SendPush(at=datetime.fromtimestamp(seen, UTC), event=name, outcome="no_phone", **call))
        db.add(SendAlarm(alarm_id=name, number=name, mode=row.mode, seen_at=seen, due_at=one.look_at, data=one.state()))
    await db.commit()


async def test_a_step_reads_a_bounded_number_of_alarms(client, google, db):
    await put(client)
    await google.settled()
    await _others(db, 3 * MOST)
    await ringing.sender()._write([])
    assert len(ringing.sender().book.open) <= 2 * MOST


@pytest.mark.parametrize("older", [False, True])
@pytest.mark.parametrize("others", ["idle", "due"])
async def test_no_alarm_that_owes_a_ring_hides_behind_others(client, google, village, db, monkeypatch, others, older):
    """More of them than one step reads, all newer, and each due again after every step."""
    start = time.time()
    await _registers(db, "anna", None)
    await put(client)
    await google.settled()
    google.messages.clear()
    await _registers(db, "dora", None)
    await _others(db, MOST + 20, str(village["dora"].id) if others == "due" else "")
    if older:  # it plans no look for phones that come late
        row = await db.scalar(select(SendAlarm).where(SendAlarm.number == "A-1"))
        row.due_at = None
        await db.commit()
    await _registers(db, "anna", "token-anna")
    ringing.use(process := google.process())
    await process._fcm.warm()
    for seconds in (10, 20, 30):
        await _take_at(google, monkeypatch, start, seconds)
    assert google.took() == [("anna", "alarm")]


async def test_a_repeat_of_an_alarm_that_no_step_reads_rings_nobody(client, google, db, monkeypatch):
    await put(client)
    await google.settled()
    assert google.took() == BOTH
    await db.execute(update(SendAlarm).values(due_at=None, seen_at=time.time() - 2 * TTL_S))
    await _others(db, MOST + 20)
    ringing.use(process := google.process())
    await process._fcm.warm()
    later(monkeypatch, 60)
    await put(client)
    await google.settled()
    assert google.took() == []
