"""Who may open the admin page: a person of the roster with the mark ``admin``.

They sign in by a link that works once and for 15 minutes, sent by mail or printed by the command
``python -m app.admin`` on the server. ⚠️ The session is not a member's: its own cookie, its own table. No admin
route looks at a member's cookie, and no member's route at this one.
"""

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import mail
from ..crew import people
from ..db import Db, execute_dml, sessions
from ..keys import hash_secret, set_cookie
from ..limits import Limiter
from ..models import AdminLink, AdminSession, Person
from ..refusals import Refusal
from ..settings import settings

COOKIE = "admin_session"
COOKIE_PATH = "/api/admin"
SESSION_TTL = timedelta(days=30)
LINK_TTL = timedelta(minutes=15)

#: per address of the caller, for asking and for signing in
limiter = Limiter(20, 1 / 10)
#: Per person: three mails, then one every five minutes.
mail_limiter = Limiter(3, 1 / 300)

_bad_link = HTTPException(
    status.HTTP_401_UNAUTHORIZED, "Dieser Anmelde-Link ist abgelaufen oder schon benutzt. Bitte einen neuen verlangen."
)


@dataclass(frozen=True)
class Admin:
    person: Person
    session_id: uuid.UUID


async def get_admin(db: Db, admin_session: Annotated[str | None, Cookie()] = None) -> Admin:
    row = None
    if admin_session:
        found = await db.execute(
            select(AdminSession.id, Person)
            .join(Person, Person.id == AdminSession.person_id)
            .where(
                AdminSession.token_hash == hash_secret(admin_session),
                AdminSession.expires_at > datetime.now(UTC),
                Person.is_active.is_(True),
                Person.admin.is_(True),
            )
        )
        row = found.one_or_none()
    if row is None:
        raise Refusal(status.HTTP_401_UNAUTHORIZED, "signed_out", "Nicht angemeldet")
    return Admin(person=row[1], session_id=row[0])


CurrentAdmin = Annotated[Admin, Depends(get_admin)]


async def by_email(db: AsyncSession, email: str) -> tuple[Person, str] | None:
    """The admin with this address in the station's contacts file, and the address as it stands there: a link goes
    to that one, never to what a stranger typed. None too when two have it."""
    wanted = email.strip().casefold()
    addresses = {p: address for p, address in (await people.emails(db)).items() if address.casefold() == wanted}
    found = await db.scalars(
        select(Person).where(Person.id.in_(addresses), Person.is_active.is_(True), Person.admin.is_(True))
    )
    admins = found.all()
    return (admins[0], addresses[admins[0].id]) if len(admins) == 1 else None


async def mail_link(email: str) -> None:
    """Mail a link to the admin with this address, if there is one. After the answer, in a session of its own."""
    async with sessions.begin() as db:
        found = await by_email(db, email)
        if found is None:
            return
        person, address = found
        try:
            mail_limiter.check(str(person.id))
        except HTTPException:
            return
        link, url = await new_link(db, person)
        letter = mail.Mail("admin", f"admin:{link.id}", address, person.display_name, url, link.expires_at)
    await mail.send([letter])


async def new_link(db: AsyncSession, person: Person) -> tuple[AdminLink, str]:
    """A link for this person and its address. Older ones stay good until one is used: a stranger can
    ask for new ones all the time."""
    secret = secrets.token_urlsafe(32)
    link = AdminLink(
        id=uuid.uuid4(),
        person_id=person.id,
        token_hash=hash_secret(secret),
        expires_at=datetime.now(UTC) + LINK_TTL,
    )
    db.add(link)
    await db.flush()
    # After the «#», so that the secret reaches no server log on the way.
    return link, f"{settings.public_url}/admin#{secret}"


async def redeem(db: AsyncSession, response: Response, secret: str) -> None:
    """Turn one link into one session, and end the person's other links."""
    this = (AdminLink.token_hash == hash_secret(secret), AdminLink.expires_at > datetime.now(UTC))
    person_id = await db.scalar(select(AdminLink.person_id).where(*this))
    if person_id is None:
        raise _bad_link
    # The person first, like everything that gives access: they, or the mark, can go at this very moment.
    on_roster = await people.lock(db, [person_id])
    marked = await db.scalar(select(Person.admin).where(Person.id == person_id))
    used = await execute_dml(db, delete(AdminLink).where(*this).execution_options(synchronize_session=False))
    if person_id not in on_roster or not marked or not used.rowcount:
        raise _bad_link
    others = delete(AdminLink).where(AdminLink.person_id == person_id)
    await execute_dml(db, others.execution_options(synchronize_session=False))
    cookie, now = secrets.token_urlsafe(32), datetime.now(UTC)
    db.add(AdminSession(person_id=person_id, token_hash=hash_secret(cookie), expires_at=now + SESSION_TTL))
    set_cookie(response, COOKIE, cookie, SESSION_TTL, COOKIE_PATH, "strict")


async def clean_up(db: AsyncSession) -> None:
    """Remove what ran out. The caller commits."""
    now = datetime.now(UTC)
    for table in (AdminLink, AdminSession):
        await execute_dml(db, delete(table).where(table.expires_at < now).execution_options(synchronize_session=False))
