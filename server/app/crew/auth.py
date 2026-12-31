"""The session of a member's phone, and the invitation that opens it.

⚠️ A member's session is not an admin's (admin/auth.py). It has its own cookie, and the cookie holds a random
secret whose hash is a row in ``phone_sessions`` – not a token this server signs. Deleting the row ends it with
the next request.

A session is good while its person is on the roster. The check runs on every request.
"""

import base64
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, NamedTuple

from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import mail
from ..db import Db, execute_dml, sessions
from ..keys import hash_secret, set_cookie
from ..limits import Limiter, client_ip
from ..models import Device, EndedSession, Invite, InviteClick, Person, PhoneSession, end_sessions
from ..refusals import Code, Refusal
from ..settings import settings
from . import people

CREW_COOKIE = "crew_session"
#: No route outside reads the cookie, so the browser sends it nowhere else.
CREW_COOKIE_PATH = "/api/crew"
#: The longest a browser keeps a cookie. Each day of use starts it again (``get_member``).
SESSION_TTL = timedelta(days=400)
INVITE_TTL = timedelta(days=14)
#: ``last_seen_at`` moves at most this often, so reading does not write each time
SEEN_EVERY = timedelta(minutes=10)

#: Wide on purpose: on an introduction evening the whole brigade signs in behind one address. The
#: secrets are 256 random bits; this only keeps a script from keeping the database busy.
invite_limiter = Limiter(100, 2)

#: Who may ask for a mail how often: a caller.
link_limiter = Limiter(20, 1 / 10)
#: And one address gets so few, counted from its invitations, those of an admin too.
MAIL_EVERY = timedelta(minutes=10)
MAILS_A_DAY = 5
#: Two invitations of one person within this time are two admins at once, not «again».
AT_ONCE = timedelta(minutes=1)

_bad_invite = Refusal(
    status.HTTP_401_UNAUTHORIZED,
    "bad_invite",
    "Dieser Anmelde-Link ist abgelaufen oder schon benutzt. Bitte einen neuen verlangen.",
)


@dataclass(frozen=True)
class Member:
    """The caller of a member's route."""

    person: Person
    session: PhoneSession


async def _live_session(db: AsyncSession, cookie: str | None) -> Member | None:
    if not cookie:
        return None
    row = (
        await db.execute(
            select(PhoneSession, Person)
            .join(Person, Person.id == PhoneSession.person_id)
            .where(
                PhoneSession.token_hash == hash_secret(cookie),
                PhoneSession.expires_at > datetime.now(UTC),
                Person.is_active.is_(True),
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    return Member(person=row[1], session=row[0]) if row else None


async def _over(db: AsyncSession, token_hash: str) -> Refusal:
    """⚠️ ``signed_out`` makes a phone delete its key, and it is silent from then on. So it is only for a session
    that this database knows to be over. Any other one can be missing because the database was restored."""
    ended = select(EndedSession.token_hash).where(EndedSession.token_hash == token_hash)
    dead = select(PhoneSession.token_hash).where(PhoneSession.token_hash == token_hash)
    known = (await db.execute(ended.union_all(dead))).first() is not None
    code: Code = "signed_out" if known else "session_unknown"
    return Refusal(status.HTTP_401_UNAUTHORIZED, code, "Nicht angemeldet")


async def get_member(
    db: Db,
    response: Response,
    crew_session: Annotated[str | None, Cookie()] = None,
) -> Member:
    """Each request renews the session, so it only runs out on a phone that nobody uses and that hears nothing."""
    member = await _live_session(db, crew_session)
    if member is None or not crew_session:
        raise await _over(db, hash_secret(crew_session or ""))
    now, values = datetime.now(UTC), {}
    if now - member.session.last_seen_at > SEEN_EVERY:
        values["last_seen_at"] = now
    if member.session.expires_at - now < SESSION_TTL - timedelta(days=1):
        values["expires_at"] = now + SESSION_TTL
        _set_cookie(response, crew_session)
    if values:
        # Nothing happens when the session ended meanwhile.
        stmt = update(PhoneSession).where(PhoneSession.id == member.session.id).values(**values)
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
        word = update(Device).where(Device.session_id == member.session.id).values(last_seen_at=now)
        await execute_dml(db, word.execution_options(synchronize_session=False))
        # Done before the request's own work: that locks the person first (people.lock).
        await db.commit()
    return member


async def hold(db: AsyncSession, member: Member, *others: uuid.UUID) -> None:
    """Before a member's request gives or takes access: lock the people it touches, and check that
    this session was not ended since the request came in."""
    on_roster = await people.lock(db, {member.person.id, *others})
    alive = select(PhoneSession.id).where(PhoneSession.id == member.session.id)
    if member.person.id not in on_roster or (await db.execute(alive)).first() is None:
        raise await _over(db, member.session.token_hash)


async def is_officer(db: AsyncSession, member: Member) -> bool:
    return any(g.officers and member.person.id in g.members for g in await people.groups(db))


async def get_officer(member: Annotated[Member, Depends(get_member)], db: Db) -> Member:
    if not await is_officer(db, member):
        raise Refusal(status.HTTP_403_FORBIDDEN, "officers_only", "Das ist nur für Offiziere")
    return member


CurrentMember = Annotated[Member, Depends(get_member)]
Officer = Annotated[Member, Depends(get_officer)]


# --- the invitation and the session it opens --------------------------------------------------


class Invitation(NamedTuple):
    id: uuid.UUID
    #: None = the link works no more
    secret: str | None
    expires_at: datetime | None
    state: Literal["new", "open", "used", "ended"]


def _invite_secret(invite_id: uuid.UUID) -> str:
    """Made from the server's own key, so that a link that is still open can be shown again. The table
    has only its hash."""
    digest = hmac.new(settings.secret_key.encode(), f"crew-invite:{invite_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def mint_invite(db: AsyncSession, person_id: uuid.UUID) -> Invitation:
    """A new link for this person, whom the caller locked (``people.lock``). An older one that nobody
    used stops working."""
    await execute_dml(db, delete(Invite).where(Invite.person_id == person_id, Invite.used_at.is_(None)))
    return await _add_invite(db, person_id)


async def _add_invite(db: AsyncSession, person_id: uuid.UUID) -> Invitation:
    invite_id, expires_at = uuid.uuid4(), datetime.now(UTC) + INVITE_TTL
    secret = _invite_secret(invite_id)
    db.add(Invite(id=invite_id, person_id=person_id, token_hash=hash_secret(secret), expires_at=expires_at))
    await db.flush()
    return Invitation(invite_id, secret, expires_at, "new")


def _still_open(row: Invite) -> str | None:
    """The secret of a link that works. None too for one made under another server key: it cannot be
    shown any more."""
    secret = _invite_secret(row.id)
    works = row.used_at is None and row.expires_at > datetime.now(UTC) and row.token_hash == hash_secret(secret)
    return secret if works else None


async def invite(db: AsyncSession, person_id: uuid.UUID, replaces: uuid.UUID | None) -> Invitation:
    """A new link for this person, whom the caller locked: it ends an open one, whose mail is lost or old. ⚠️ Not one
    that another admin made in the same moment (``AT_ONCE``): it is under way, and it stays. ``replaces`` names the
    link that the page shows and that shall end, however new it is.
    """
    now = datetime.now(UTC)
    for row in (await db.execute(select(Invite).where(Invite.person_id == person_id))).scalars():
        if row.id != replaces and row.created_at > now - AT_ONCE and (secret := _still_open(row)):
            return Invitation(row.id, secret, row.expires_at, "open")
    return await mint_invite(db, person_id)


async def new_link_by_mail(email: str) -> None:
    """For a member with a new phone: the link goes to the address in the station's contacts file, never to what was
    typed. Several people can share an address; each gets a mail with their name. The phones they have go on ringing,
    and open links stay good until one is used: a stranger who asks all the time ends nothing, and brings few mails.

    ⚠️ After the answer, in a session of its own: how long this takes would say who is a member."""
    wanted, letters = email.strip().casefold(), []
    async with sessions.begin() as db:
        addresses = {p: a for p, a in (await people.emails(db)).items() if a.casefold() == wanted}
        on_roster = await people.lock(db, addresses)
        now = datetime.now(UTC)
        recent = Invite.person_id.in_(on_roster), Invite.created_at > now - timedelta(days=1)
        per_person = select(func.max(Invite.created_at), func.count()).where(*recent).group_by(Invite.person_id)
        for last, count in await db.execute(per_person):
            if last > now - MAIL_EVERY or count >= MAILS_A_DAY:
                return
        for person in await db.scalars(select(Person).where(Person.id.in_(on_roster))):
            link = await _add_invite(db, person.id)
            assert link.secret and link.expires_at  # noqa: S101 – it is new
            ref = f"invite:{link.id}"
            url = link_url(link.secret)
            letters.append(
                mail.Mail("invitation", ref, addresses[person.id], person.display_name, url, link.expires_at)
            )
    if letters:
        await mail.send(letters)


def link_url(secret: str) -> str:
    """After the «#», so that the secret reaches no server log on the way."""
    return f"{settings.public_url}/crew#{secret}"


async def click(db: AsyncSession, operation_id: uuid.UUID, person_id: uuid.UUID | None) -> tuple[InviteClick, bool]:
    """The record of one click on «Einladen», and whether this call is the first with its id. The same
    click twice at once: the second waits here for the first."""
    target = str(person_id) if person_id else "all"
    stmt = insert(InviteClick).values(id=operation_id, target=target, made={})
    first = (await db.execute(stmt.on_conflict_do_nothing().returning(InviteClick.id))).first() is not None
    row = await db.get_one(InviteClick, operation_id, populate_existing=True)
    if row.target != target:
        raise HTTPException(status.HTTP_409_CONFLICT, "Diese operation_id gehört zu einer anderen Einladung")
    return row, first


async def made_before(db: AsyncSession, row: InviteClick) -> dict[uuid.UUID, Invitation]:
    """What this click made, as it is now. Nothing new: a link that is gone stays gone."""
    await people.lock(db, map(uuid.UUID, row.made))
    out = {}
    for person_id, (invite_id, state) in row.made.items():
        link = await db.get(Invite, uuid.UUID(invite_id), populate_existing=True)
        secret = _still_open(link) if link else None
        if secret is None or link is None:
            state = "used" if link and link.used_at else "ended"
        out[uuid.UUID(person_id)] = Invitation(uuid.UUID(invite_id), secret, link.expires_at if link else None, state)
    return out


def _set_cookie(response: Response, secret: str) -> None:
    set_cookie(response, CREW_COOKIE, secret, SESSION_TTL, CREW_COOKIE_PATH, "lax")


async def redeem(db: AsyncSession, request: Request, response: Response, invite: str, old_cookie: str | None) -> None:
    """Turn one invitation into one session."""
    invite_limiter.check(client_ip(request))
    this = Invite.token_hash == hash_secret(invite)
    person_id = (await db.execute(select(Invite.person_id).where(this))).scalar_one_or_none()
    if person_id is None:
        raise _bad_invite
    old = await _live_session(db, old_cookie)
    on_roster = await people.lock(db, {person_id, *([old.person.id] if old else [])})
    now = datetime.now(UTC)
    used = await execute_dml(
        db,
        update(Invite)
        .where(this, Invite.used_at.is_(None), Invite.expires_at > now)
        .values(used_at=now)
        .execution_options(synchronize_session=False),
    )
    if person_id not in on_roster or not used.rowcount:
        raise _bad_invite
    others = delete(Invite).where(Invite.person_id == person_id, Invite.used_at.is_(None))
    await execute_dml(db, others.execution_options(synchronize_session=False))
    secret = secrets.token_urlsafe(32)
    session = PhoneSession(person_id=person_id, token_hash=hash_secret(secret), expires_at=now + SESSION_TTL)
    db.add(session)
    await db.flush()
    if old := await _live_session(db, old_cookie):
        # The phone signs in again. For the same person it keeps ringing meanwhile, and a call that is still under
        # way with the old cookie must not hear «signed out». For another person its device goes with the old session.
        this = PhoneSession.id == old.session.id
        if old.person.id == person_id:
            await execute_dml(
                db,
                update(Device)
                .where(Device.session_id == old.session.id)
                .values(session_id=session.id)
                .execution_options(synchronize_session=False),
            )
            await execute_dml(db, delete(PhoneSession).where(this))
        else:
            await execute_dml(db, end_sessions(this))
    _set_cookie(response, secret)


async def sign_out(db: AsyncSession, cookie: str | None) -> None:
    """End the session of this cookie, if there is one. ⚠️ The caller hears no difference: a phone repeats its
    sign-out until the server takes it, also one that worked and whose answer got lost."""
    if not cookie:
        return
    this = PhoneSession.token_hash == hash_secret(cookie)
    await people.lock(db, (await db.execute(select(PhoneSession.person_id).where(this))).scalars().all())
    await execute_dml(db, end_sessions(this))
