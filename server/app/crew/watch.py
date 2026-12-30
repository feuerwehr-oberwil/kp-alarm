"""The phones between alarms. Once a day each one gets a silent question, and it answers by registering again. Who
hears nothing from their phone for some days gets a mail; admins get one a week about those that stay silent.

⚠️ This only finds out and tells. It takes nobody off any list: an alarm still goes to every phone.
"""

import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import doors, mail
from ..db import execute_dml
from ..models import Device, DoorState, Person
from ..settings import settings
from . import people

logger = logging.getLogger(__name__)

CHECK_EVERY = timedelta(days=1)
#: ⚠️ The first format of the pushes that knows the silent question. An older app would ring for it.
PROTO = 2
MEMBER_AGAIN = timedelta(days=14)
#: Silent for so long after the member's first mail: the admins hear of it.
ADMINS_AFTER = people.SILENT_AFTER + timedelta(days=7)
#: a little less than a week, so that the hour of the day does not move
ADMINS_AGAIN = timedelta(days=6, hours=20)
#: hours of the station in which mails go out; the job runs about once an hour
MAIL_HOURS = (9, 10)
#: the weekly mail among the ``door_states``
WEEKLY = "silent_phones"


async def send_check(phones: Sequence[Device]) -> dict[str, str]:
    """Phone → what became of the question, ``sent`` when Google took it. The place of sending's own function with
    this name: until it is here, nothing goes out, and so no phone counts as asked."""
    del phones
    return {}


async def ask(db: AsyncSession) -> None:
    """The question of the day, for each phone that is due."""
    if settings.push_mode != "live":
        return
    now = datetime.now(UTC)
    due = people.live_phones().where(
        Device.push_token.is_not(None),
        Device.proto >= PROTO,
        or_(Device.last_check_at.is_(None), Device.last_check_at < now - CHECK_EVERY),
    )
    # another process has the ones that are locked
    phones = (await db.scalars(due.with_for_update(of=Device, skip_locked=True))).all()
    for phone in phones:
        phone.last_check_at = now
    await db.commit()
    if not phones:
        return
    asked = [device_id for device_id, outcome in (await send_check(phones)).items() if outcome == "sent"]
    first = or_(Device.asked_since.is_(None), Device.asked_since <= Device.last_seen_at)
    stmt = update(Device).where(Device.id.in_(asked), first).values(asked_since=now)
    await execute_dml(db, stmt.execution_options(synchronize_session=False))


async def _silent(db: AsyncSession, now: datetime, after: timedelta) -> list[Person]:
    """Whom an alarm should ring, and none of whose phones said a word for so long. Not who switched the alarms off
    themselves, and not whom the station does not ring."""
    phones: dict[Person, list[Device]] = defaultdict(list)
    stmt = people.live_phones().join(Person, Person.id == Device.person_id).add_columns(Person)
    stmt = stmt.where(Person.is_active.is_(True), Person.rings.is_(True)).execution_options(populate_existing=True)
    for phone, person in (await db.execute(stmt)).all():
        if not phone.muted:
            phones[person].append(phone)
    return [
        person
        for person, theirs in phones.items()
        if all(people.out_of_touch(d, now) and d.last_seen_at < now - after for d in theirs)
    ]


def _time_for_mail(now: datetime) -> bool:
    return (
        settings.push_mode == "live"
        and mail.available()
        and now.astimezone(ZoneInfo(settings.time_zone)).hour in MAIL_HOURS
    )


async def tell_members(db: AsyncSession) -> None:
    """One mail to who does not know that their phone is silent, and one more every ``MEMBER_AGAIN``."""
    now = datetime.now(UTC)
    if not _time_for_mail(now):
        return
    addresses = await people.emails(db)
    letters = {
        # one reference a day: the mail service sends a second try of the same day once
        f"phone_silent:{p.id}:{now.date()}": (p, addresses[p.id])
        for p in await _silent(db, now, people.SILENT_AFTER)
        if p.id in addresses and (p.silent_mail_at is None or p.silent_mail_at < now - MEMBER_AGAIN)
    }
    await db.commit()  # no transaction waits for the mail service
    if not letters:
        return
    link = f"{settings.public_url}/crew"
    taken = await mail.send(
        [mail.Mail("phone_silent", ref, to, p.display_name, link) for ref, (p, to) in letters.items()]
    )
    told = update(Person).where(Person.id.in_([letters[ref][0].id for ref in taken])).values(silent_mail_at=now)
    await execute_dml(db, told.execution_options(synchronize_session=False))


async def tell_admins(db: AsyncSession) -> None:
    """Once a week, how many people are still not in reach; who, says the list on the admin page."""
    now = datetime.now(UTC)
    if not _time_for_mail(now):
        return
    last = await db.get(DoorState, WEEKLY, populate_existing=True)
    if last and last.last_success and last.last_success > now - ADMINS_AGAIN:
        return
    count = len(await _silent(db, now, ADMINS_AFTER))
    addresses = await people.emails(db)
    admins = (await db.scalars(select(Person).where(Person.is_active.is_(True), Person.admin.is_(True)))).all()
    link = f"{settings.public_url}/admin"
    letters = [
        mail.Mail(
            "silent_phones", f"silent_phones:{p.id}:{now.date()}", addresses[p.id], p.display_name, link, count=count
        )
        for p in admins
        if p.id in addresses
    ]
    await db.commit()
    if count and letters and await mail.send(letters):
        await doors.came(db, WEEKLY, detail={"count": count})
