"""The admin page: who gets in and how, what an admin may change, and the state of the doors."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app import mail
from app.admin.__main__ import grant
from app.models import AdminLink, AdminSession, Person
from tests.support import (
    SOURCE_KEY,
    URL,
    admin_browser,
    bearer,
    browser,
    configure,
    person,
    publish,
    read_files,
    sign_in,
)
from tests.test_intake import fire


@pytest.fixture
async def mails(db, monkeypatch, tmp_path):
    """The station's mail service, and Anna (admin) and Beat with an address each."""
    got: list[dict] = []

    async def take(letters: list[mail.Mail]) -> set[str]:
        got.extend(m._asdict() for m in letters)
        return {m.external_ref for m in letters}

    anna = await person(db, "Muster Anna", "1")
    await person(db, "Muster Beat", "2")
    anna.admin = True
    contacts = [{"external_id": "1", "email": "Anna@example.org"}, {"external_id": "2", "email": "beat@example.org"}]
    configure(
        monkeypatch,
        mail_url="https://mail.example.org",
        mail_key="mail-key-0123",
        station_index_url=publish(tmp_path, contacts=contacts),
    )
    await read_files(db)
    monkeypatch.setattr(mail, "send", take)
    return got


async def _asks(client: httpx.AsyncClient, email: str) -> tuple[int, str]:
    r = await client.post("/api/admin/link", json={"email": email})
    for task in list(mail._later):
        await task
    return r.status_code, r.text


async def test_a_link_by_mail_works_once_for_an_admin(client, mails, db):
    answers = [await _asks(client, e) for e in ("anna@example.org ", "beat@example.org", "nobody@example.org")]
    # the answer tells nobody who is an admin
    assert answers == [(202, "null")] * 3
    (sent,) = mails
    assert sent["purpose"] == "admin" and sent["external_ref"].startswith("admin:") and sent["to"] == "anna@example.org"
    where, _, secret = sent["link"].partition("#")
    assert where == f"{URL}/admin" and sent["expires_at"] < datetime.now(UTC) + timedelta(minutes=16)
    assert secret not in (await db.scalars(select(AdminLink.token_hash))).one()

    r = await client.post("/api/admin/session", json={"secret": secret})
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 204
    for part in ("httponly", "secure", "samesite=strict", "path=/api/admin;"):
        assert part in f"{cookie};"
    assert (await client.get("/api/admin/me")).json()["name"] == "Muster Anna"
    assert (await browser().post("/api/admin/session", json={"secret": secret})).status_code == 401
    assert (await client.delete("/api/admin/session")).status_code == 204
    assert (await client.get("/api/admin/me")).status_code == 401


async def test_an_old_or_a_replaced_link_is_refused(client, mails, db):
    for _ in range(2):
        await _asks(client, "anna@example.org")
    first, second = [m["link"].partition("#")[2] for m in mails]
    assert (await client.post("/api/admin/session", json={"secret": first})).status_code == 401
    (await db.scalars(select(AdminLink))).one().expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert (await client.post("/api/admin/session", json={"secret": second})).status_code == 401


async def test_many_wishes_send_few_mails(client, mails):
    assert {await _asks(client, "anna@example.org") for _ in range(8)} == {(202, "null")}
    assert len(mails) == 3


@pytest.mark.parametrize("what", ["mark", "roster"])
async def test_who_loses_the_mark_or_leaves_is_out_at_once_and_stays_out(db, what):
    anna = await person(db, "Muster Anna", "1")
    page = await admin_browser(db, anna)
    for value in (False, True):
        setattr(anna, "admin" if what == "mark" else "is_active", value)
        await db.commit()
        assert (await page.get("/api/admin/me")).status_code == 401
    assert await db.scalar(select(func.count()).select_from(AdminSession)) == 0


async def test_the_session_of_an_admins_phone_does_not_open_the_page(db):
    anna = await person(db, "Muster Anna", "1")
    page, phone = await admin_browser(db, anna), await sign_in(db, anna)
    assert (await phone.get("/api/admin/me")).status_code == 401
    assert (await page.get("/api/crew/me")).status_code == 401
    await phone.delete("/api/crew/session")
    assert (await page.get("/api/admin/me")).status_code == 200


async def test_the_command_on_the_server_makes_the_first_admin(client, db):
    await person(db, "Muster Anna", "1")
    link = await grant("Muster Anna")
    r = await client.post("/api/admin/session", json={"secret": link.partition("#")[2]})
    assert r.status_code == 204
    await person(db, "Muster Beat", "2")
    await person(db, "Muster Beat", "3")
    for who in ("Muster Beat", "Muster Carla"):
        with pytest.raises(SystemExit):
            await grant(who)
    assert list(await db.scalars(select(Person.display_name).where(Person.admin.is_(True)))) == ["Muster Anna"]


async def test_there_is_always_an_admin(db):
    anna, beat = await person(db, "Muster Anna", "1"), await person(db, "Muster Beat", "2")
    page = await admin_browser(db, anna)
    assert (await page.put(f"/api/admin/people/{anna.id}", json={"admin": False})).status_code == 409
    assert (await page.put(f"/api/admin/people/{beat.id}", json={"admin": True, "rings": True})).status_code == 204
    rows = {m["name"]: (m["admin"], m["rings"]) for m in (await page.get("/api/admin/people")).json()}
    assert rows == {"Muster Anna": (True, False), "Muster Beat": (True, True)}


async def test_the_overview_shows_the_way_of_an_alarm(client, google, village, db):
    page = await admin_browser(db)
    empty = (await page.get("/api/admin/overview")).json()
    assert (empty["last_alarm"], empty["last_push"]) == (None, None)
    assert empty["sources"] == [{"name": n, "last_at": None, "alarm_id": None} for n in ("centre", "pager")]

    r = await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))
    await google.settled()
    anna = await sign_in(db, village["anna"])
    receipt = {"alarm_id": "A-1", "rev": r.json()["rev"], "device_id": "phone-anna", "rang": True}
    await anna.post("/api/crew/receipts", json=[{**receipt, "received_at": datetime.now(UTC).isoformat()}])
    await anna.put("/api/crew/alarms/A-1/answer", json={"answer": "coming", "at": datetime.now(UTC).isoformat()})
    got = await page.get("/api/admin/overview")
    seen = got.json()
    assert (seen["mode"], seen["sources"][0]["alarm_id"], seen["last_push"]["outcome"]) == ("live", "A-1", "sent")
    last = seen["last_alarm"]
    assert (last["phones"], last["received"], last["rang"], last["counts"]["coming"]) == (2, 1, 1, 1)
    assert last["first_answer_at"]
    assert "Muster Anna" not in json.dumps(seen)
