"""Which ring of a phone a push is (`r`), iPhones that ring again, and the end of an alarm."""

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, update

from app import ringing
from app.models import Alarm, Device, Receipt
from app.sending import book, rules
from app.sending import sender as sending
from app.sending.tables import SendPush
from tests.google import decrypt
from tests.support import SOURCE_KEY, admin_browser, bearer, configure, group, set_groups, sign_in
from tests.test_intake import BOTH, fire, later
from tests.test_sending import no_database

ONE, TWO, THREE = ([("anna", n)] for n in (1, 2, 3))


def put(client, *codes: str, **over: Any):
    return client.put("/api/intake/alarms/A-1", json=fire(*codes, **over), headers=bearer(SOURCE_KEY))


async def take(google, process: sending.Sender | None = None) -> None:
    await (process or ringing.sender()).take()
    await google.settled()


async def until(done: Callable[[], Any]) -> None:
    for _ in range(500):
        if done():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError


async def says(db, who, alarm_id: str, answer: str = "coming") -> int:
    phone = await sign_in(db, who)
    body = {"answer": answer, "at": datetime.now(UTC).isoformat()}
    return (await phone.put(f"/api/crew/alarms/{alarm_id}/answer", json=body)).status_code


@pytest.fixture
async def iphone(google, village, db, monkeypatch):
    """Anna has an iPhone and rings up to three times; Beat has an Android phone."""
    await db.execute(update(Device).where(Device.id == "phone-anna").values(platform="ios", proto=2))
    await db.commit()
    configure(monkeypatch, iphone_rings=3)
    ringing.use(process := google.process())
    await process._fcm.warm()
    await process._read()
    return process


# --- a retry is the same ring -------------------------------------------------------------------


async def test_a_push_whose_answer_was_lost_stays_the_same_ring(client, google, village, monkeypatch):
    """The phone has it. The correction that came meanwhile brings new words, and no second ring."""
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.3)
    google.lost = {"beat"}
    await put(client)
    await google.settled()
    google.lost = set()
    before = [m["data"] for m in google.messages if m["token"] == "token-beat"]
    google.messages.clear()
    await put(client, address="Beispielweg 2")
    later(monkeypatch, sending.RETRY_S + 1)
    await take(google)
    (again,) = [m["data"] for m in google.messages if m["token"] == "token-beat" and m["data"]["k"] == "alarm"]
    assert again["r"] == before[0]["r"] == "1" and int(again["rev"]) > int(before[0]["rev"])
    assert decrypt(again)["address"] == "Beispielweg 2"


async def test_the_next_word_after_a_refused_push_is_the_same_ring(client, google, village):
    google.answers = {"beat": [(400, {})]}
    await put(client)
    await google.settled()
    google.messages.clear()
    await put(client)
    await google.settled()
    assert google.rings() == [("beat", 1)]


async def test_a_phone_with_a_new_owner_rings_for_them(client, google, village, db):
    """The number belongs to the phone: it has rung once for its old owner."""
    await put(client, "RIC-1")
    await google.settled()
    google.messages.clear()
    await db.execute(update(Device).where(Device.id == "phone-anna").values(person_id=village["carla"].id))
    await db.commit()
    await put(client, "RIC-1", "RIC-2")
    await google.settled()
    assert google.rings() == [("anna", 2), ("carla", 1)]


# --- an iPhone rings again ----------------------------------------------------------------------


async def test_an_iphone_rings_three_times_for_the_same_alarm(client, google, iphone, db, monkeypatch):
    first = (await put(client)).json()
    await google.settled()
    revs = {m["data"]["rev"] for m in google.messages}
    assert google.rings() == [("anna", 1), ("beat", 1)]
    now = time.time()
    for seconds, want in ((30, []), (36, TWO), (60, []), (72, THREE), (110, []), (200, [])):
        monkeypatch.setattr("time.time", lambda s=seconds: now + s)
        await take(google)
        assert {m["data"]["rev"] for m in google.messages} <= revs
        assert google.rings() == want, seconds
    # nobody more, and the same answer for the source
    assert (await put(client)).json() == first


async def test_an_iphone_rings_again_by_itself(client, google, iphone, monkeypatch):
    """Nobody has to look: this process knows when."""
    monkeypatch.setattr(rules, "AGAIN_S", 0.3)
    monkeypatch.setattr(rules, "AGAIN_GAP_S", 0.1)
    monkeypatch.setattr(sending, "RING_GATHER_S", 0.05)
    await put(client)
    await asyncio.wait_for(asyncio.gather(*[t for t in iphone._tasks if "ring" not in t.get_name()]), 5)
    await until(lambda: len(google.messages) == 4)
    assert google.rings() == [("anna", 1), ("anna", 2), ("anna", 3), ("beat", 1)]


async def test_an_older_app_rings_once(client, google, iphone, db, monkeypatch):
    """It knows no `r`, and could take the second ring for another alarm."""
    await db.execute(update(Device).where(Device.id == "phone-anna").values(proto=None))
    await db.commit()
    await put(client)
    await google.settled()
    later(monkeypatch, 80)
    await take(google)
    assert google.took() == BOTH


async def test_an_older_app_gets_the_push_that_it_can_open(client, google, officer, db):
    """It would ring for one that it cannot open, and for the end of an alarm."""
    await db.execute(update(Device).where(Device.id == "phone-beat").values(proto=None))
    await db.commit()
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    (old,) = [m["data"] for m in google.messages if m["token"] == "token-beat"]
    assert "r" not in old and decrypt(old)["title"] == "Brand klein"
    google.messages.clear()
    await officer.post(f"/api/crew/alarms/{alarm_id}/end")
    await google.settled()
    assert google.took() == [("anna", "ended")]


async def test_without_the_setting_it_rings_once(client, google, iphone, monkeypatch):
    configure(monkeypatch, iphone_rings=1)
    ringing.use(google.process())
    await put(client)
    await google.settled()
    later(monkeypatch, 80)
    await take(google)
    assert google.rings() == [("anna", 1), ("beat", 1)]


@pytest.mark.parametrize("why", ["answered", "not coming", "switched off", "left", "muted", "ended"])
async def test_who_need_not_hear_it_again_does_not(client, google, iphone, village, db, monkeypatch, why):
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    anna = village["anna"]
    if why in ("answered", "not coming"):
        assert await says(db, anna, alarm_id, "coming" if why == "answered" else "not_coming") == 200
    elif why == "ended":
        await ringing.end(alarm_id, anna.id)
        await google.settled()
    elif why == "muted":
        await db.execute(update(Device).where(Device.id == "phone-anna").values(muted=True))
    else:
        setattr(anna, "rings" if why == "switched off" else "is_active", False)
    await db.commit()
    google.messages.clear()
    now = time.time()
    for seconds in (40, 80):
        monkeypatch.setattr("time.time", lambda s=seconds: now + s)
        await take(google)
    assert google.rings() == []
    assert not await ringing.sender().store.is_due("live")  # nobody looks at it again


async def test_an_answer_stops_a_ring_that_waits_for_google(client, google, iphone, village, db, monkeypatch):
    monkeypatch.setattr(sending, "FRESH_S", 0)
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    google.messages.clear()
    google.answers = {"anna": [(503, {})] * 2}
    later(monkeypatch, 40)
    ring = asyncio.create_task(take(google))
    await until(lambda: len(google.answers["anna"]) < 2)
    assert await says(db, village["anna"], alarm_id) == 200
    await ring
    assert google.rings() == []


async def test_a_test_rings_once(client, google, iphone, village, db, monkeypatch):
    await set_groups(db, [group("t1", "1", codes=["RIC-T"], kind="test")])
    await put(client, "RIC-T")
    await google.settled()
    assert google.took() == [("anna", "test")]
    later(monkeypatch, 80)
    await take(google)
    assert google.took() == []


async def test_two_processes_make_each_ring_once(client, google, iphone, monkeypatch):
    other = google.process()
    await other._read()
    await put(client)
    await google.settled()
    now = time.time()
    google.messages.clear()
    for seconds, want in ((36, TWO), (72, THREE), (110, [])):
        monkeypatch.setattr("time.time", lambda s=seconds: now + s)
        await asyncio.gather(*(p.take() for p in (iphone, other, iphone, other)))
        await google.settled()
        assert google.rings() == want


async def test_a_process_without_the_database_makes_the_same_ring(client, google, iphone, monkeypatch):
    """The phone knows the second one, and the third still comes."""
    other = google.process()
    await other._read()
    await put(client)
    await google.settled()
    google.messages.clear()
    now = time.time()

    async def away(*_: Any) -> None:
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(iphone.store, "step", away)
        monkeypatch.setattr("time.time", lambda: now + 36)
        await take(google)
        await take(google, other)
        assert google.rings() == [*TWO, *TWO]
    await take(google)
    monkeypatch.setattr("time.time", lambda: now + 72)
    await take(google, other)
    await take(google)
    assert google.rings() == THREE


@pytest.mark.parametrize("dies", ["before the row", "after the row", "after the push"])
async def test_the_rings_go_on_after_a_kill(client, google, iphone, db, monkeypatch, dies):
    await put(client)
    await google.settled()
    google.messages.clear()
    now = time.time()
    monkeypatch.setattr("time.time", lambda: now + 36)
    if dies == "after the row":
        monkeypatch.setattr(iphone, "_carry_out", lambda *_: None)
        await iphone.take()
    elif dies == "after the push":
        google.lost = {"anna"}
        taking = asyncio.create_task(iphone.take())
        await until(lambda: google.messages)
        await taking
        google.lost = set()
        assert google.rings() == TWO
    process = google.crash()
    await take(google, process)
    assert google.rings() == (TWO if dies == "before the row" else [])  # the old one may still send it
    monkeypatch.setattr("time.time", lambda: now + 36 + book.LEASE_S + 1)
    await take(google, process)
    # the same ring again when nobody knows whether it arrived: the phone tells them apart
    assert google.rings() == (THREE if dies == "before the row" else TWO)
    monkeypatch.setattr("time.time", lambda: now + 36 + book.LEASE_S + 40)
    await take(google, process)
    assert google.rings() == ([] if dies == "before the row" else THREE)


async def test_a_ring_whose_answer_was_lost_is_sent_as_the_same_one(client, google, iphone, monkeypatch):
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.3)
    await put(client)
    await google.settled()
    google.messages.clear()
    now = time.time()
    google.lost = {"anna"}
    monkeypatch.setattr("time.time", lambda: now + 36)
    await take(google)
    google.lost = set()
    monkeypatch.setattr("time.time", lambda: now + 41)
    await take(google)
    assert google.rings() == [*TWO, *TWO]


async def test_a_ring_that_is_too_late_does_not_come(client, google, iphone, db, monkeypatch):
    await put(client)
    await google.settled()
    google.messages.clear()
    process = google.crash()
    later(monkeypatch, rules.TTL_S + 1)
    for _ in range(3):
        await take(google, process)
    assert google.rings() == [] and not await process.store.is_due("live")


async def test_it_rings_again_without_the_database(client, google, iphone, db, monkeypatch):
    await put(client)
    await google.settled()
    google.messages.clear()
    now = time.time()
    with no_database(monkeypatch):
        monkeypatch.setattr("time.time", lambda: now + 36)
        await take(google)
        assert google.rings() == TWO
    await take(google)
    assert google.rings() == []
    rows = await db.execute(select(SendPush.r, SendPush.outcome).where(SendPush.device_id == "phone-anna"))
    assert sorted(rows.all()) == [(1, "sent"), (2, "sent")]


# --- the end of an alarm ------------------------------------------------------------------------


@pytest.fixture
async def officer(village, db):
    """Anna, who is alarmed by RIC-1 with Beat. RIC-2 is Carla."""
    await set_groups(
        db,
        [
            group("g1", "1", "2", codes=["RIC-1"]),
            group("g2", "3", codes=["RIC-2"]),
            group("officers", "1", kind="function"),
        ],
    )
    return await sign_in(db, village["anna"])


async def test_an_officer_ends_an_alarm(client, google, officer, village, db):
    google.answers = {"beat": [(400, {})]}
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    assert google.took() == [("anna", "alarm")]
    beat = await sign_in(db, village["beat"])
    assert (await beat.post(f"/api/crew/alarms/{alarm_id}/end")).status_code == 403
    assert (await officer.post("/api/crew/alarms/A-9/end")).status_code == 404
    r = await officer.post(f"/api/crew/alarms/{alarm_id}/end")
    await google.settled()
    assert r.json()["closed_at"] and r.json()["open"] is False
    # only the phone that got the alarm
    assert google.took() == [("anna", "ended")]
    again = await officer.post(f"/api/crew/alarms/{alarm_id}/end")
    assert again.json()["closed_at"] == r.json()["closed_at"]
    # the source goes on: nobody rings, and nothing takes the end off the phones
    await put(client)
    await put(client, address="Beispielweg 2")
    await google.settled()
    assert google.took() == []
    assert (await officer.get(f"/api/crew/alarms/{alarm_id}")).json()["closed_at"]
    # late is not lost
    assert await says(db, village["beat"], alarm_id) == 200
    assert (await officer.get(f"/api/crew/alarms/{alarm_id}")).json()["counts"]["coming"] == 1


async def test_a_further_code_opens_it_again(client, google, officer, village, db):
    alarm_id = (await put(client)).json()["alarm_id"]
    await officer.post(f"/api/crew/alarms/{alarm_id}/end")
    await google.settled()
    google.messages.clear()
    assert (await put(client, "RIC-1", "RIC-2")).json()["alarm_id"] == alarm_id
    await google.settled()
    assert google.took() == [("anna", "update"), ("beat", "update"), ("carla", "alarm")]
    assert (await officer.get(f"/api/crew/alarms/{alarm_id}")).json()["open"] is True


async def test_an_alarm_that_still_waits_does_not_ring_after_the_end(client, google, officer, monkeypatch):
    """Google did not take it for Beat, who has nothing to end either – unless its answer was lost."""
    monkeypatch.setattr(sending, "SEND_LIMIT_S", 0.3)
    google.answers = {"beat": [(503, {})] * 9}
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    google.answers = {}
    google.messages.clear()
    await officer.post(f"/api/crew/alarms/{alarm_id}/end")
    await google.settled()
    for seconds in (5, 45, 90):
        later(monkeypatch, seconds)
        await take(google)
    assert google.rings() == []


async def test_the_end_follows_the_alarm_that_is_on_its_way(client, google, officer, village, monkeypatch):
    process = ringing.sender()
    send = process._push_one
    go = asyncio.Event()

    async def slow(order: Any, push: Any, *rest: Any):
        if push.kind == "alarm":
            await go.wait()
        return await send(order, push, *rest)

    monkeypatch.setattr(process, "_push_one", slow)
    alarm_id = (await put(client)).json()["alarm_id"]
    await ringing.end(alarm_id, village["anna"].id)
    go.set()
    await google.settled()
    # it was over before the first try
    assert google.took() == []


async def test_a_crash_after_the_end_loses_it_for_no_phone(client, google, officer, village, monkeypatch):
    alarm_id = (await put(client)).json()["alarm_id"]
    await google.settled()
    google.messages.clear()
    monkeypatch.setattr(ringing.sender(), "_carry_out", lambda *_: None)
    await ringing.end(alarm_id, village["anna"].id)
    process = google.crash()
    later(monkeypatch, book.LEASE_S + 1)
    await take(google, process)
    assert google.took() == [("anna", "ended"), ("beat", "ended")]


async def test_an_admin_ends_an_alarm_of_others_and_sees_who_did_what(client, google, village, db):
    page = await admin_browser(db, village["dora"])
    order = {"expected_mode": "live", "external_ref": "nachalarm-1", "title": "Nachalarm", "group_keys": ["g1"]}
    alarm_id = (await page.post("/api/admin/dispatch", json=order)).json()["alarm_id"]
    assert (await page.post(f"/api/admin/alarms/{alarm_id}/end")).status_code == 204
    await google.settled()
    seen = (await page.get(f"/api/admin/alarms/{alarm_id}/answers")).json()
    assert (seen["ordered_by"], seen["closed_by"]) == ("Muster Dora", "Muster Dora") and seen["closed_at"]
    # a repeat by somebody else changes neither
    other = await admin_browser(db)
    await other.post("/api/admin/dispatch", json=order)
    await other.post(f"/api/admin/alarms/{alarm_id}/end")
    assert (await db.scalars(select(Alarm.ordered_by))).all() == [f"person:{village['dora'].id}"]
    assert (await page.get(f"/api/admin/alarms/{alarm_id}/answers")).json()["closed_by"] == "Muster Dora"


# --- a check, and what admins see -----------------------------------------------------------------


async def test_a_check_is_neither_seen_nor_heard(google, village, db):
    await db.execute(update(Device).where(Device.id == "phone-anna").values(platform="ios"))
    await db.commit()
    google.answers = {"beat": [(404, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}})]}
    phones = (await db.scalars(select(Device).order_by(Device.id).limit(3))).all()
    assert await ringing.send_check(phones) == {
        "phone-anna": "sent",
        "phone-beat": "dead_token",
        "phone-carla": "sent",
    }
    iphone, android = sorted(google.messages, key=lambda m: m["token"])
    assert iphone["data"].keys() == {"v", "k", "ts"} and iphone["data"]["k"] == "check"
    assert iphone["apns"]["payload"] == {"aps": {"content-available": 1}}
    assert (iphone["apns"]["headers"]["apns-push-type"], iphone["apns"]["headers"]["apns-priority"]) == (
        "background",
        "5",
    )
    assert android["android"]["priority"] == "NORMAL"
    await db.refresh(phones[1])
    assert phones[1].push_token is None


async def test_the_proof_counts_each_person_once_by_the_best_sign(client, google, village, db):
    """Anna answered, Beat's Android phone rang, Carla's iPhone only took the notice, Dora's phone is silent."""
    quiet = {"notifications": True, "loud": False}
    await db.execute(update(Device).where(Device.id == "phone-carla").values(platform="ios", checks=quiet))
    await db.commit()
    alarm = (await put(client, "RIC-9")).json()
    await google.settled()
    for name in ("beat", "carla"):
        await db.execute(update(Device).where(Device.id == f"phone-{name}").values(id=f"phone-{name}-1"))
    await db.commit()
    await says(db, village["anna"], alarm["alarm_id"])
    for name in ("beat", "carla"):
        await db.execute(update(Device).where(Device.id == f"phone-{name}-1").values(id=f"phone-{name}"))
        await db.commit()
        phone = await sign_in(db, village[name])
        receipt = {"alarm_id": alarm["alarm_id"], "rev": alarm["rev"], "device_id": f"phone-{name}", "rang": True}
        await phone.post("/api/crew/receipts", json=[{**receipt, "received_at": datetime.now(UTC).isoformat()}])
    page = await admin_browser(db)
    (row,) = (await page.get("/api/admin/alarms/proof")).json()
    assert [row[k] for k in ("people", "answered", "rang", "shown", "nothing")] == [4, 1, 1, 1, 1]
    seen = (await page.get(f"/api/admin/alarms/{alarm['alarm_id']}/answers")).json()
    assert [p["sign"] for p in seen["people"]] == ["answered", "rang", "shown", "nothing"]
    # the phone as it was then
    assert seen["people"][2]["phones"] == [
        {"device_id": "phone-carla", "platform": "ios", "outcome": "sent", "rings": 1, "checks": quiet}
    ]


async def test_an_iphone_with_critical_alerts_proves_that_it_rang(client, google, village, db):
    await db.execute(update(Device).where(Device.id == "phone-anna").values(platform="ios", checks={"loud": True}))
    await db.commit()
    alarm = (await put(client)).json()
    await google.settled()
    receipt = {"alarm_id": alarm["alarm_id"], "rev": alarm["rev"], "device_id": "phone-anna", "rang": True}
    anna = await sign_in(db, village["anna"])
    await anna.post("/api/crew/receipts", json=[{**receipt, "received_at": datetime.now(UTC).isoformat()}])
    (row,) = (await (await admin_browser(db)).get("/api/admin/alarms/proof")).json()
    assert (row["rang"], row["shown"], row["nothing"]) == (1, 0, 1)


async def test_an_admin_sees_why_somebody_of_the_group_was_not_rung(client, google, village, db):
    village["anna"].rings = False
    await db.execute(update(Device).where(Device.id == "phone-beat").values(push_token=None))
    await db.commit()
    alarm_id = (await put(client, "RIC-1", "RIC-2")).json()["alarm_id"]
    await google.settled()
    page = await admin_browser(db)
    seen = (await page.get(f"/api/admin/alarms/{alarm_id}/answers")).json()
    assert [(p["name"], p["reason"]) for p in seen["not_rung"]] == [
        ("Muster Anna", "switched_off"),
        ("Muster Beat", "phone_does_not_ring"),
    ]


async def test_a_receipt_keeps_the_newest_ring(client, google, iphone, village, db):
    alarm = (await put(client)).json()
    anna = await sign_in(db, village["anna"])
    receipt = {"alarm_id": alarm["alarm_id"], "rev": alarm["rev"], "device_id": "phone-anna"}
    for r, rang in ((None, True), (3, False), (2, True)):
        body = {**receipt, "rang": rang, "received_at": datetime.now(UTC).isoformat()} | ({"r": r} if r else {})
        assert (await anna.post("/api/crew/receipts", json=[body])).json()["stored"] == 1
    row = (await db.scalars(select(Receipt))).one()
    assert (row.r, row.rang) == (3, True)
