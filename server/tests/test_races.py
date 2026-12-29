"""Giving and taking access at the same moment (crew/people.py · ``lock``). Each request has its own
connection."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from starlette.requests import Request
from starlette.responses import Response

from app.crew import auth, people
from app.db import sessions
from app.models import PERSONAL_SECRETS, Device, Invite, Person, PhoneSession
from tests.support import admin_browser, browser, device, invitation, person, sign_in


@pytest.fixture
async def anna(db):
    return await person(db, "Muster Anna", "1")


@pytest.fixture
async def client(db):
    """The admin page."""
    return await admin_browser(db)


async def _waits(task: asyncio.Task) -> None:
    """Until the database holds a request back."""
    async with sessions() as db:
        for _ in range(500):
            assert not task.done(), "it did not wait"
            blocked = (
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
            if (await db.execute(text(blocked))).scalar_one():
                return
            await db.rollback()
            await asyncio.sleep(0.01)
    raise AssertionError("no request waited")


async def _nothing_left(person_id) -> None:
    async with sessions() as db:
        for table in (PhoneSession, Device, *PERSONAL_SECRETS):
            rows = (await db.execute(select(table).where(table.person_id == person_id))).all()
            assert rows == [], table.__tablename__


async def _invite(person_id) -> str:
    async with sessions() as db:
        secret = (await auth.mint_invite(db, person_id)).secret
        await db.commit()
    return secret


async def _end_all(db, person_id) -> None:
    await people.end_phones(db, person_id)


async def _leave(db, person_id) -> None:
    (await db.get_one(Person, person_id)).is_active = False
    await db.flush()


ENDINGS = pytest.mark.parametrize("end", [_end_all, _leave])


@ENDINGS
async def test_a_sign_in_that_waited_for_the_end_is_refused(db, anna, client, end):
    secret = await _invite(anna.id)
    async with sessions() as db:
        await end(db, anna.id)
        late = asyncio.create_task(browser().post("/api/crew/session", json={"invite": secret}))
        await _waits(late)
        await db.commit()
    assert (await late).status_code == 401
    await _nothing_left(anna.id)


@ENDINGS
async def test_the_end_finds_a_session_that_is_just_being_made(db, anna, client, end):
    secret = await _invite(anna.id)
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1), "method": "POST", "path": "/"})

    async def _ends() -> None:
        async with sessions() as other:
            await end(other, anna.id)
            await other.commit()

    async with sessions() as db:
        await auth.redeem(db, request, Response(), secret, None)
        ending = asyncio.create_task(_ends())
        await _waits(ending)
        await db.commit()
    await ending
    await _nothing_left(anna.id)


async def _registers(member, **body):
    return await member.put("/api/crew/devices/phone-0001", json=device(**body))


async def _signs_out(member):
    return await member.delete("/api/crew/session")


async def _makes_a_calendar(member):
    return await member.post("/api/crew/calendar-token")


#: and the answer when the session is over. A sign-out is content with that.
WRITES = [(_registers, 401), (_signs_out, 204), (_makes_a_calendar, 401)]


@pytest.mark.parametrize(("write", "status"), WRITES)
@ENDINGS
async def test_a_request_that_waited_for_the_end_writes_nothing(anna, db, end, write, status):
    member = await sign_in(db, anna)
    async with sessions() as db:
        await end(db, anna.id)
        late = asyncio.create_task(write(member))
        await _waits(late)
        await db.commit()
    assert (await late).status_code == status
    await _nothing_left(anna.id)


async def test_an_ended_phone_does_not_move_to_another_session(anna, client, db):
    """The phone registers under the member's other session while the admin ends it."""
    old, new = await sign_in(db, anna), await sign_in(db, anna)
    mine = device()
    assert (await old.put("/api/crew/devices/phone-0001", json=mine)).status_code == 200
    async with sessions() as db:
        await people.lock(db, [anna.id])
        moves = asyncio.create_task(new.put("/api/crew/devices/phone-0001", json=mine))
        await _waits(moves)
        ends = asyncio.create_task(client.delete(f"/api/admin/people/{anna.id}/phones/phone-0001"))
        await db.commit()
    assert (await ends).status_code == 204
    # whoever came first: ended before it moved, the phone is new again under the live session; ended
    # after, that session went too
    moved = (await moves).status_code == 200
    async with sessions() as db:
        left = (await db.execute(select(Device.session_id).where(Device.person_id == anna.id))).scalars().all()
        live = (await db.execute(select(PhoneSession.id).where(PhoneSession.person_id == anna.id))).scalars().all()
    assert len(live) == 1 and set(left) <= set(live) and (moved or not left)


async def test_an_invitation_prepared_before_somebody_left_is_not_made(db, anna, client):
    async with sessions() as db:
        await _leave(db, anna.id)
        late = asyncio.create_task(client.post("/api/admin/invites", json=invitation(anna)))
        await _waits(late)
        await db.commit()
    assert (await late).status_code == 404
    await _nothing_left(anna.id)


async def test_everything_at_once_never_blocks_itself(anna, client, db):
    """Two people hand one phone to and fro while admins invite and end, and sessions run out."""
    beat = await person(db, "Muster Beat", "2")
    shared = device()

    async def _expire() -> int:
        async with sessions() as db:
            await db.execute(
                update(PhoneSession)
                .where(PhoneSession.person_id == beat.id)
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await db.commit()
            await people.clean_up(db)
            await db.commit()
        return 204

    for _ in range(12):
        members = [await sign_in(db, p) for p in (anna, beat)]
        secrets = [await _invite(p.id) for p in (anna, beat)]
        codes = await asyncio.wait_for(
            asyncio.gather(
                *(m.put("/api/crew/devices/phone-0001", json=shared) for m in members),
                *(
                    m.post("/api/crew/session", json={"invite": s})
                    for m, s in zip(members, reversed(secrets), strict=True)
                ),
                *(client.post("/api/admin/invites", json=invitation(p)) for p in (anna, beat, None)),
                *(client.delete(f"/api/admin/people/{p.id}/phones") for p in (beat, anna)),
                *(m.post("/api/crew/calendar-token") for m in members),
                _expire(),
            ),
            20,
        )
        seen = {c if isinstance(c, int) else c.status_code for c in codes}
        assert seen <= {200, 204, 401, 409}, seen
    for p in (anna, beat):
        assert (await client.delete(f"/api/admin/people/{p.id}/phones")).status_code == 204
        await _nothing_left(p.id)


async def test_one_click_twice_at_once_makes_one_link(anna, client, db):
    everybody = invitation()
    first, second = await asyncio.gather(*(client.post("/api/admin/invites", json=everybody) for _ in range(2)))
    assert (first.status_code, second.status_code) == (200, 200) and first.json() == second.json()
    assert len((await db.execute(select(Invite))).all()) == 1


async def test_a_member_opens_a_link_while_the_admin_replaces_it(anna, client, db):
    for _ in range(10):
        (made,) = (await client.post("/api/admin/invites", json=invitation(anna))).json()
        secret = made["url"].partition("#")[2]
        opened, replaced = await asyncio.wait_for(
            asyncio.gather(
                browser().post("/api/crew/session", json={"invite": secret}),
                client.post("/api/admin/invites", json=invitation(anna, replaces=made["invite_id"])),
            ),
            10,
        )
        assert opened.status_code in (204, 401) and replaced.status_code == 200
        assert replaced.json()[0]["state"] == "new"
        assert (await client.delete(f"/api/admin/people/{anna.id}/phones")).status_code == 204
        await _nothing_left(anna.id)
