"""The phones between alarms: the silent question, a phone's last word, and who hears of a silent one."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import mail, ringing
from app.crew import devices, people, watch
from app.db import execute_dml
from app.models import Device, Notice, Person, Receipt
from tests.google import GONE
from tests.support import (
    SOURCE_KEY,
    admin_browser,
    bearer,
    configure,
    device,
    give_phone,
    person,
    publish,
    read_files,
    sign_in,
)
from tests.test_intake import fire


def ago(**time: float) -> datetime:
    return datetime.now(UTC) - timedelta(**time)


@pytest.fixture
async def asked(monkeypatch, google) -> list[str]:
    """The phones that got the question, since the last look. Google takes each one."""
    got: list[str] = []

    async def send(phones):
        got.extend(p.id for p in phones)
        return {p.id: "sent" for p in phones}

    monkeypatch.setattr(watch, "send_check", send)
    return got


@pytest.fixture
async def mails(db, monkeypatch, tmp_path, google) -> list[mail.Mail]:
    """Anna (admin), Beat and Carla ring and have an address."""
    got: list[mail.Mail] = []

    async def take(letters):
        got.extend(letters)
        return {m.external_ref for m in letters}

    for n, name in enumerate(("Anna", "Beat", "Carla"), 1):
        (await person(db, f"Muster {name}", str(n), rings=True)).admin = name == "Anna"
    contacts = [{"external_id": str(n), "email": f"p{n}@example.org"} for n in (1, 2, 3)]
    configure(
        monkeypatch,
        mail_url="https://mail.example.org",
        mail_key="mail-key-0123",
        station_index_url=publish(tmp_path, contacts=contacts),
    )
    await read_files(db)
    monkeypatch.setattr(mail, "send", take)
    monkeypatch.setattr(watch, "MAIL_HOURS", range(24))
    return got


async def _who(db, name: str) -> Person:
    return await db.scalar(select(Person).where(Person.display_name == f"Muster {name}"))


async def _quiet(db, name: str, days: float, **over) -> Device:
    """A phone that was asked every day and said its last word so long ago."""
    since = {"last_seen_at": ago(days=days), "asked_since": ago(days=days - 0.05), "proto": 2}
    since["watched_since"] = ago(days=30)
    return await give_phone(db, await _who(db, name), name.lower(), **{**since, **over})


async def test_each_phone_is_asked_once_a_day_and_an_old_app_never(db, asked, monkeypatch):
    anna = await person(db, "Muster Anna", "1")
    phone = await give_phone(db, anna, "new", proto=2)
    # ⚠️ these would ring for a kind that they do not know
    await give_phone(db, anna, "old", proto=None)
    await give_phone(db, anna, "older", proto=1)
    await give_phone(db, anna, "deaf", proto=2, push_token=None)
    for _ in range(2):
        await watch.ask(db)
        await db.commit()
    assert asked == ["phone-new"]
    phone.last_check_at = ago(hours=25)
    await db.commit()
    configure(monkeypatch, push_mode="shadow")
    await watch.ask(db)
    assert asked == ["phone-new"]
    configure(monkeypatch, push_mode="off")
    await watch.ask(db)
    assert asked == ["phone-new"]


async def test_only_an_asked_phone_counts_as_out_of_touch_after_days(db, asked):
    """A server that stood still, or was in a trial, calls nobody silent."""
    phone = await give_phone(db, await person(db, "Muster Anna", "1"), "anna", proto=2, last_seen_at=ago(days=5))
    phone.watched_since = ago(days=9)
    await db.commit()
    now = datetime.now(UTC)
    assert people.phone_state(phone) == "ready"
    await watch.ask(db)
    await db.commit()
    await db.refresh(phone)
    assert people.phone_state(phone) == "ready"
    # it gets a day for the answer
    assert not people.out_of_touch(phone, now + timedelta(hours=23))
    assert people.out_of_touch(phone, now + timedelta(days=1, minutes=1))
    # its answer
    member = await sign_in(db, await _who(db, "Anna"))
    body = device(push_token="token-anna", proto=2)
    assert (await member.put("/api/crew/devices/phone-anna", json=body)).json()["state"] == "ready"
    await db.refresh(phone)
    assert not people.out_of_touch(phone, now + timedelta(days=2))


async def test_a_receipt_is_a_word_of_the_phone(client, google, village, db):
    phone = await db.get_one(Device, "phone-anna")
    phone.last_seen_at = ago(days=31)
    await db.commit()
    r = (await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))).json()
    await google.settled()
    client.cookies.set("crew_session", "anna")
    said = {"alarm_id": r["alarm_id"], "rev": r["rev"], "received_at": datetime.now(UTC).isoformat()}
    # somebody else's phone is not touched
    both = [{**said, "device_id": f"phone-{n}", "rang": True} for n in ("anna", "beat")]
    assert (await client.post("/api/crew/receipts", json=both)).json()["stored"] == 1
    for name, rang in (("anna", True), ("beat", False)):
        row = await db.get_one(Device, f"phone-{name}", populate_existing=True)
        assert (row.last_rang_at is not None) is rang
        assert row.last_seen_at > ago(minutes=1)


async def test_a_receipt_that_does_not_count_proves_nothing(client, google, village, db):
    r = (await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))).json()
    await google.settled()
    client.cookies.set("crew_session", "anna")
    said = {"alarm_id": r["alarm_id"], "rev": r["rev"] + 1, "received_at": datetime.now(UTC).isoformat()}
    out = await client.post("/api/crew/receipts", json=[{**said, "device_id": "phone-anna", "rang": True}])
    assert out.json()["unknown"] == [r["alarm_id"]]
    assert (await db.get_one(Device, "phone-anna", populate_existing=True)).last_rang_at is None


async def test_a_phone_that_confirmed_none_of_the_last_two_alarms_is_silent(client, google, village, db, monkeypatch):
    monkeypatch.setattr(devices, "ANSWERS_WITHIN", timedelta(0))
    phones = (await db.scalars(select(Device).order_by(Device.id))).all()

    async def alarm(number: str) -> dict:
        r = await client.put(f"/api/intake/alarms/{number}", json=fire(), headers=bearer(SOURCE_KEY))
        await google.settled()
        return r.json()

    first = await alarm("A-1")
    assert await devices.missed_alarms(db, phones) == set()
    await alarm("A-2")
    assert await devices.missed_alarms(db, phones) == {"phone-anna", "phone-beat"}
    page = await admin_browser(db)
    rows = {m["name"]: m["phone_state"] for m in (await page.get("/api/admin/people")).json()}
    assert (rows["Muster Anna"], rows["Muster Carla"]) == ("silent", "ready")
    anna = village["anna"].id
    values = {"alarm_id": first["alarm_id"], "device_id": "phone-anna", "rev": first["rev"], "person_id": anna}
    db.add(Receipt(**values, received_at=datetime.now(UTC), rang=True))
    await db.commit()
    assert await devices.missed_alarms(db, phones) == {"phone-beat"}
    await alarm("A-3")
    assert await devices.missed_alarms(db, phones) == {"phone-anna", "phone-beat"}
    # handed on: what went to the member before says nothing about it
    phone = await db.get_one(Device, "phone-anna", populate_existing=True)
    phone.person_id = village["carla"].id
    await db.commit()
    assert await devices.missed_alarms(db, phones) == {"phone-beat"}


async def test_a_member_hears_once_that_their_phone_is_silent(db, mails):
    await _quiet(db, "Anna", 2.9)
    await _quiet(db, "Beat", 3.1)
    beat = await _who(db, "Beat")
    for _ in range(2):
        await watch.tell_members(db)
        await db.commit()
    (one,) = mails
    assert (one.purpose, one.to, one.name) == ("phone_silent", "p2@example.org", "Muster Beat")
    assert str(beat.id) not in one.external_ref
    assert one.body().keys() == {"purpose", "external_ref", "to", "name", "link"}
    told = await db.scalar(select(Notice).where(Notice.key == f"phone_silent:{beat.id}"))
    first = mails[0].external_ref
    for days, more in ((13, 0), (15, 1)):
        mails.clear()
        told.sent_at = ago(days=days)
        await db.commit()
        await watch.tell_members(db)
        await db.commit()
        assert [m.external_ref == first for m in mails] == [False] * more


async def test_nobody_gets_a_mail_before_three_days_of_watching(db, mails):
    """A phone from before this server watched, silent for long."""
    await _quiet(db, "Beat", 90, watched_since=ago(days=2.9), proto=None, asked_since=None)
    await watch.tell_members(db)
    await watch.tell_admins(db)
    assert mails == []


async def test_a_mail_that_failed_goes_again_with_its_reference_and_only_it(db, mails, monkeypatch):
    (await _who(db, "Carla")).admin = True
    await _quiet(db, "Beat", 11)
    tried: list[mail.Mail] = []

    async def take_one(letters):
        tried.extend(letters)
        return {m.external_ref for m in letters if m.to == "p1@example.org"}

    monkeypatch.setattr(mail, "send", take_one)
    await watch.tell_admins(db)
    await db.commit()
    lost = next(m for m in tried if m.to == "p3@example.org")
    tried.clear()
    await watch.tell_admins(db)
    assert tried == []  # another process may be at it
    for row in await db.scalars(select(Notice).execution_options(populate_existing=True)):
        row.tried_at = ago(days=9)  # the server stood still
    await db.commit()
    await watch.tell_admins(db)
    assert [m.external_ref for m in tried] == [lost.external_ref]


async def test_a_phone_that_spoke_and_goes_silent_again_is_a_new_time(db, mails):
    phone = await _quiet(db, "Beat", 3.1)
    for since in (ago(days=3.1), ago(minutes=1), ago(days=3.2)):
        phone.last_seen_at, phone.asked_since = since, since + timedelta(hours=1)
        await db.commit()
        await watch.tell_members(db)
        await db.commit()
    assert len(mails) == 2 and mails[0].external_ref != mails[1].external_ref


@pytest.mark.parametrize("why", ["off", "muted", "another_phone", "trial", "night"])
async def test_who_needs_no_mail_gets_none(db, mails, monkeypatch, why):
    await _quiet(db, "Beat", 20, muted=why == "muted")
    beat = await _who(db, "Beat")
    beat.rings = why != "off"
    if why == "another_phone":
        await give_phone(db, beat, "second")
    await db.commit()
    if why == "trial":
        configure(monkeypatch, push_mode="shadow")
    if why == "night":
        monkeypatch.setattr(watch, "MAIL_HOURS", ())
    await watch.tell_members(db)
    await watch.tell_admins(db)
    assert mails == []


async def test_admins_hear_once_a_week_how_many_stay_silent(db, mails):
    await _quiet(db, "Beat", 11)
    await _quiet(db, "Carla", 9)
    for _ in range(2):
        await watch.tell_admins(db)
        await db.commit()
    (one,) = mails
    assert (one.purpose, one.to, one.count) == ("silent_phones", "p1@example.org", 1)
    assert "Beat" not in str(one.body())


# --- what IT hears -----------------------------------------------------------------------------


@pytest.fixture
def told(monkeypatch) -> list[str]:
    got: list[str] = []

    async def tell(_self, text: str) -> bool:
        got.append(text)
        return True

    monkeypatch.setattr(ringing.ThisStation, "tell", tell)
    return got


async def _look(db) -> None:
    await watch.ask(db)
    await watch.tell_it(db)
    await db.commit()
    db.expire_all()


REFUSED = "Google nimmt zurzeit keine Alarme an für {}. Die App ist gelöscht oder muss geöffnet werden."
ADMIN = " https://alarm.example.org/admin"


@pytest.mark.parametrize("answer", [GONE, (403, {}), (400, {})])
async def test_it_hears_at_once_and_once_of_a_phone_that_google_refuses(db, google, village, told, answer):
    google.answers = {"beat": [answer] * 9}
    for _ in range(3):
        await _look(db)
    assert told == [REFUSED.format("1 Telefon") + ADMIN]
    assert "Beat" not in told[0]
    # an hour later the next one: one notice with the number of now
    for row in await db.scalars(select(Notice)):
        row.sent_at = ago(hours=2)
    (await db.get_one(Device, "phone-carla")).last_check_at = ago(days=2)
    await db.commit()
    google.answers["carla"] = [answer]
    await _look(db)
    assert told[1:] == [REFUSED.format("2 Telefone") + ADMIN]


async def test_a_refusal_is_asked_again_in_an_hour_and_ends(db, google, village, told):
    google.answers = {"beat": [(403, {})]}
    await _look(db)
    phone = await db.get_one(Device, "phone-beat")
    assert phone.refused_at and timedelta(0) < phone.last_check_at + watch.CHECK_EVERY - datetime.now(UTC) < timedelta(
        hours=1, minutes=1
    )
    phone.last_check_at = ago(hours=24)
    await db.commit()
    await _look(db)
    assert (await db.get_one(Device, "phone-beat")).refused_at is None
    assert (await db.scalar(select(Notice))).ended_at is not None
    assert len(told) == 1


async def test_a_phone_with_a_new_address_is_not_refused_any_more(db, google, village, told):
    google.answers = {"beat": [GONE]}
    await watch.ask(db)
    beat = await sign_in(db, village["beat"])
    await beat.put("/api/crew/devices/phone-beat", json=device(push_token="token-new", proto=2))
    await _look(db)
    assert told == []


@pytest.mark.parametrize("outcome", ["failed", "sent"])
async def test_an_outcome_counts_only_for_the_address_that_was_asked(db, google, village, told, monkeypatch, outcome):
    async def send(phones):
        # the phone registers anew while Google is asked about its old address
        await execute_dml(
            db, update(Device).where(Device.id == "phone-beat").values(push_token="token-new", refused_at=was)
        )
        return {p.id: outcome if p.id == "phone-beat" else "sent" for p in phones}

    was = None if outcome == "failed" else ago(hours=1)
    monkeypatch.setattr(watch, "send_check", send)
    await watch.ask(db)
    await db.commit()
    assert (await db.get_one(Device, "phone-beat", populate_existing=True)).refused_at == was


@pytest.mark.parametrize("why", ["second phone", "off", "muted", "shadow"])
async def test_it_hears_nothing_of_a_phone_that_nobody_misses(db, google, village, told, monkeypatch, why):
    google.answers = {"beat": [GONE]}
    await watch.ask(db)
    beat = village["beat"]
    if why == "second phone":
        await give_phone(db, beat, "second", proto=2)
    beat.rings = why != "off"
    (await db.get_one(Device, "phone-beat", populate_existing=True)).muted = why == "muted"
    await db.commit()
    if why == "shadow":
        configure(monkeypatch, push_mode="shadow")
    await watch.tell_it(db)
    assert told == []


async def _crew(db, answered: int, quiet: int, **over) -> list[Device]:
    """Phones that were asked yesterday and again today."""
    phones = []
    for n in range(answered + quiet):
        spoke = ago(hours=24) if n < answered else ago(hours=40)
        since = {"asked_since": ago(hours=25), "last_check_at": ago(hours=2), "last_seen_at": spoke, "proto": 2}
        who = await person(db, f"Muster {n}", str(n), rings=True)
        phones.append(await give_phone(db, who, str(n), **{**since, **over}))
    return phones


async def test_it_hears_once_when_many_phones_do_not_answer(db, google, told):
    phones = await _crew(db, 6, 3)
    for _ in range(2):
        await watch.tell_it(db)
        await db.commit()
    said = "Nur 6 von 9 Telefonen haben auf die tägliche Frage geantwortet. Ein Alarm erreicht vielleicht nicht alle."
    assert told == [said + ADMIN]
    # one more answers, and is silent again: still the same fault
    for spoke in (ago(hours=1), ago(hours=40)):
        phones[-1].last_seen_at = spoke
        await db.commit()
        await watch.tell_it(db)
        await db.commit()
    # the question of the next day went out a moment ago, and nobody had time for it
    for asked_again in (ago(minutes=5), ago(hours=2)):
        for phone in phones:
            phone.last_check_at = asked_again
        await db.commit()
        await watch.tell_it(db)
        await db.commit()
    assert len(told) == 1


@pytest.mark.parametrize(
    ("answered", "quiet", "over"),
    [
        (7, 3, {}),  # as many as the station allows
        (1, 2, {}),  # two are not many
        (0, 5, {"asked_since": ago(hours=23)}),  # a day to answer
        (0, 5, {"last_check_at": ago(minutes=30)}),  # the server stood still, and has just asked again
        (0, 5, {"muted": True}),
    ],
)
async def test_few_silent_phones_or_ones_that_still_have_time_are_no_notice(db, google, told, answered, quiet, over):
    await _crew(db, answered, quiet, **over)
    await watch.tell_it(db)
    assert told == []
