"""The session of a member's phone: how it starts, and what ends it. Which routes it opens: test_doors.py."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from app.crew import people
from app.crew.auth import CREW_COOKIE, mint_invite
from app.keys import hash_secret
from app.models import Device, Invite, PhoneSession
from tests.support import admin_browser, browser, device, invitation, person, sign_in


async def test_one_invitation_works_once(db):
    who = await person(db, "Muster Anna", "1")
    client = await admin_browser(db)
    [made] = (await client.post("/api/admin/invites", json=invitation(who))).json()
    assert made["name"] == "Muster Anna" and made["mail"] == "off"
    secret = made["url"].split("/crew#")[1]
    stored = (await db.execute(select(Invite))).scalar_one()
    assert secret not in stored.token_hash
    first, second = browser(), browser()
    r = await first.post("/api/crew/session", json={"invite": secret})
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/api/crew;" in f"{cookie};"
    assert (await second.post("/api/crew/session", json={"invite": secret})).status_code == 401
    assert (await second.get("/api/crew/me")).status_code == 401
    assert (await first.get("/api/crew/me")).json()["person"] == {
        "id": str(who.id),
        "name": "Muster Anna",
        "first_name": None,
    }


async def test_an_old_and_a_replaced_invitation_are_refused(client, db):
    who = await person(db, "Muster Anna", "1")
    replaced = (await mint_invite(db, who.id)).secret
    late = (await mint_invite(db, who.id)).secret
    row = (await db.execute(select(Invite).where(Invite.token_hash == hash_secret(late)))).scalar_one()
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    for secret in (replaced, late, "x" * 43):
        assert (await client.post("/api/crew/session", json={"invite": secret})).status_code == 401


async def test_a_sign_out_can_be_repeated_and_says_nothing(client, db):
    anna, beat = await person(db, "Muster Anna", "1"), await person(db, "Muster Beat", "2")
    member, other = await sign_in(db, anna), await sign_in(db, beat)
    assert (await member.put("/api/crew/devices/phone-0001", json=device())).status_code == 200
    kept = member.cookies[CREW_COOKIE]

    async def out(cookie: str | None):
        r = await browser().delete("/api/crew/session", headers={"Cookie": f"{CREW_COOKIE}={cookie}"} if cookie else {})
        return r.status_code, r.text, re.sub(r"expires=[^;]*", "", r.headers["set-cookie"])

    first = await out(kept)
    assert first[:2] == (204, "") and (await db.execute(select(Device))).first() is None
    assert [await out(c) for c in (kept, "x" * 43, None)] == [first] * 3
    # every other route still says it, and nobody else is signed out
    over = await browser().get("/api/crew/me", headers={"Cookie": f"{CREW_COOKIE}={kept}"})
    assert (over.status_code, over.json()["detail"]["code"]) == (401, "signed_out")
    assert (await other.get("/api/crew/me")).status_code == 200


async def test_who_leaves_the_roster_is_out_at_once_and_stays_out(client, db):
    who = await person(db, "Muster Anna", "1")
    member = await sign_in(db, who)
    assert (await member.put("/api/crew/devices/phone-0001", json=device())).status_code == 200
    unused = (await mint_invite(db, who.id)).secret
    who.is_active = False
    await db.commit()
    over = await member.get("/api/crew/me")
    # ⚠️ only this answer signs a phone out
    assert (over.status_code, over.json()["detail"]["code"]) == (401, "signed_out")
    assert (await client.post("/api/crew/session", json={"invite": unused})).status_code == 401
    who.is_active = True
    await db.commit()
    assert (await member.get("/api/crew/me")).status_code == 401
    assert (await client.post("/api/crew/session", json={"invite": unused})).status_code == 401
    assert (await db.execute(select(Device))).first() is None


async def test_signing_out_ends_the_session_and_its_phone(client, db):
    member = await sign_in(db, await person(db, "Muster Anna", "1"))
    await member.put("/api/crew/devices/phone-0001", json=device())
    kept = member.cookies[CREW_COOKIE]
    r = await member.delete("/api/crew/session")
    assert r.status_code == 204 and "path=/api/crew;" in f"{r.headers['set-cookie'].lower()};"
    assert CREW_COOKIE not in member.cookies
    assert (await browser().get("/api/crew/me", headers={"Cookie": f"{CREW_COOKIE}={kept}"})).status_code == 401
    assert (await db.execute(select(Device))).first() is None


async def test_the_same_phone_signs_in_again(client, db):
    """The same person keeps the phone without a gap; for another person it goes with the old session."""
    anna = await person(db, "Muster Anna", "1")
    beat = await person(db, "Muster Beat", "2")
    member = await sign_in(db, anna)
    await member.put("/api/crew/devices/phone-0001", json=device())
    for who, phones in ((anna, 1), (beat, 0)):
        secret = (await mint_invite(db, who.id)).secret
        await db.commit()
        assert (await member.post("/api/crew/session", json={"invite": secret})).status_code == 204
        me = (await member.get("/api/crew/me")).json()
        assert (me["person"]["name"], len(me["devices"])) == (who.display_name, phones)
        assert len((await db.execute(select(PhoneSession.id))).all()) == 1


async def test_a_session_ends_after_its_time_and_use_renews_it(client, db):
    member = await sign_in(db, await person(db, "Muster Anna", "1"))
    row = (await db.execute(select(PhoneSession))).scalar_one()
    row.expires_at = datetime.now(UTC) + timedelta(days=30)
    await db.commit()
    renewed = (await member.get("/api/crew/alarms")).headers["set-cookie"].lower()
    assert CREW_COOKIE in renewed and "path=/api/crew;" in f"{renewed};"
    await db.refresh(row)
    assert row.expires_at > datetime.now(UTC) + timedelta(days=399)
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    for _ in range(2):  # also once its row is gone
        assert (await member.get("/api/crew/me")).json()["detail"]["code"] == "signed_out"
        await people.clean_up(db)
        await db.commit()


async def test_a_session_the_server_never_saw_is_not_signed_out(client, db):
    """A phone that signed in after the backup that was restored: it must not delete its key."""
    member = await sign_in(db, await person(db, "Muster Anna", "1"))
    await db.execute(delete(PhoneSession))
    await db.commit()
    for who in (member, client):
        r = await who.get("/api/crew/me")
        assert (r.status_code, r.json()["detail"]["code"]) == (401, "session_unknown")


async def test_a_call_under_way_during_a_new_sign_in_does_not_sign_out(client, db):
    who = await person(db, "Muster Anna", "1")
    member = await sign_in(db, who)
    old = member.cookies[CREW_COOKIE]
    secret = (await mint_invite(db, who.id)).secret
    await db.commit()
    assert (await member.post("/api/crew/session", json={"invite": secret})).status_code == 204
    late = await browser().get("/api/crew/me", headers={"Cookie": f"{CREW_COOKIE}={old}"})
    assert late.json()["detail"]["code"] == "session_unknown"


async def test_a_foreign_page_cannot_write_with_the_crew_cookie(client, db):
    member = await sign_in(db, await person(db, "Muster Anna", "1"))
    r = await member.delete("/api/crew/session", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert (await member.get("/api/crew/me")).status_code == 200
