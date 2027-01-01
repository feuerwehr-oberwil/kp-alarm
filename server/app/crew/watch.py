"""The phones between alarms. Once a day each one gets a silent question, and it answers by registering again. Who
hears nothing from their phone for some days gets a mail; admins get one a week about those that stay silent. IT hears
at once when Google takes no push for a phone, and after a day when many do not answer.

⚠️ This only finds out and tells. It takes nobody off any list: an alarm still goes to every phone.
"""

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import mail, notices
from ..db import execute_dml
from ..models import Device, Notice, Person
from ..ringing import ThisStation, send_check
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
#: How soon a phone whose question Google did not take is asked again.
REFUSED_AGAIN = timedelta(hours=1)
#: IT hears of refused phones at most so often, and again of one that stays refused.
REFUSED_EVERY = timedelta(hours=1)
IT_AGAIN = timedelta(days=7)
#: so many phones that do not answer are «many», when they are also more than ``NOTICE_BELOW_PERCENT`` allows
MANY = 3
#: how long after a question nobody counts its missing answer, when the server stood still before
JUST_ASKED = timedelta(hours=1)
#: hours of the station in which mails go out; the job runs about once an hour
MAIL_HOURS = (9, 10)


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
    tokens = {phone.id: phone.push_token for phone in phones}
    outcomes = await send_check(phones)

    def with_outcome(*which: str) -> ColumnElement[bool]:
        # a phone that registered anew meanwhile was not asked at its new address
        found = [(device_id, tokens[device_id]) for device_id, outcome in outcomes.items() if outcome in which]
        return tuple_(Device.id, Device.push_token).in_(found)

    asked = with_outcome("sent")
    # a dead token is written down where it is forgotten (devices.py)
    refused = with_outcome("failed", "timeout")
    first = or_(Device.asked_since.is_(None), Device.asked_since <= Device.last_seen_at)
    for stmt in (
        update(Device).where(asked, first).values(asked_since=now),
        update(Device).where(asked).values(refused_at=None),
        update(Device)
        .where(refused)
        .values(refused_at=func.coalesce(Device.refused_at, now), last_check_at=now - CHECK_EVERY + REFUSED_AGAIN),
    ):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))


async def tell_it(db: AsyncSession) -> None:
    """The phones that an alarm would not reach although nobody switched them off. Numbers only, no name."""
    if settings.push_mode != "live":
        return
    now = datetime.now(UTC)
    await notices.lock(db)
    stmt = people.live_phones().join(Person, Person.id == Device.person_id)
    stmt = stmt.where(Person.is_active.is_(True), Person.rings.is_(True)).execution_options(populate_existing=True)
    phones = [d for d in await db.scalars(stmt) if not d.off]
    # an old phone beside one that rings is no fault
    reached = {d.person_id for d in phones if people.phone_rings(d) and d.refused_at is None}
    refused = {f"push_refused:{d.id}" for d in phones if d.refused_at and d.person_id not in reached}
    told: dict[str, list[str]] = {}
    if refs := await _refused(db, refused, now):
        many = f"{len(refused)} Telefone" if len(refused) > 1 else "1 Telefon"
        told[f"Google nimmt zurzeit keine Alarme an für {many}. Die App ist gelöscht oder muss geöffnet werden."] = refs
    asked = [d for d in phones if d.push_token and d.asked_since and d.refused_at is None]
    answers = sum(1 for d in asked if d.asked_since and d.last_seen_at >= d.asked_since)
    silent = [d for d in asked if _no_answer(d, now)]
    quiet = sum(1 for d in silent if d.last_check_at and d.last_check_at < now - JUST_ASKED)
    if ref := await _unanswered(db, answers, quiet, len(silent)):
        said = f"Nur {answers} von {answers + quiet} Telefonen haben auf die tägliche Frage geantwortet."
        told[f"{said} Ein Alarm erreicht vielleicht nicht alle."] = [ref]
    await db.commit()  # each claim is stored before its notice goes, and no transaction waits for the channel
    for text, refs in told.items():
        logger.warning("%s", text)
        if await ThisStation().tell(f"{text} {settings.public_url}/admin"):
            await notices.done(db, refs)


async def _refused(db: AsyncSession, keys: set[str], now: datetime) -> list[str]:
    """What to tell of these phones now: nothing while all of them were told, or some of them a moment ago."""
    await notices.over(db, "push_refused", keys)
    lately = select(Notice.ref).where(Notice.key.startswith("push_refused:"), Notice.sent_at > now - REFUSED_EVERY)
    if not keys or await db.scalar(lately.limit(1)):
        return []
    claims = [await notices.claim(db, key, IT_AGAIN) for key in sorted(keys)]
    return [ref for ref in claims if ref]


def _no_answer(phone: Device, now: datetime) -> bool:
    asked = phone.asked_since
    return asked is not None and phone.last_seen_at < asked < now - people.ASKED_FOR


async def _unanswered(db: AsyncSession, answers: int, quiet: int, silent: int) -> str | None:
    """`quiet`: those of the `silent` phones whose last question is not a moment old. Over only when half of what is
    missing to all came back: a number at the limit would be told again and again."""
    limit, of = settings.notice_below_percent, answers + quiet
    if answers * 200 >= (limit + 100) * (answers + silent):
        await notices.over(db, "phones_quiet", ())
    if quiet < MANY or answers * 100 >= limit * of:
        return None
    return await notices.claim(db, "phones_quiet:all", IT_AGAIN)


async def _silent(db: AsyncSession, now: datetime, after: timedelta) -> list[Person]:
    """Whom an alarm should ring, and none of whose phones said a word for so long. Not who switched the alarms off
    themselves, and not whom the station does not ring."""
    phones: dict[Person, list[Device]] = defaultdict(list)
    stmt = people.live_phones().join(Person, Person.id == Device.person_id).add_columns(Person)
    stmt = stmt.where(Person.is_active.is_(True), Person.rings.is_(True)).execution_options(populate_existing=True)
    for phone, person in (await db.execute(stmt)).all():
        if not phone.off:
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


async def _tell(db: AsyncSession, letters: list[mail.Mail]) -> None:
    await db.commit()  # each claim is stored before its mail goes, and no transaction waits for the mail service
    if letters:
        await notices.done(db, await mail.send(letters))


async def tell_members(db: AsyncSession) -> None:
    """One mail to who does not know that their phone is silent, and one more every ``MEMBER_AGAIN``."""
    now = datetime.now(UTC)
    await notices.lock(db)
    silent = await _silent(db, now, people.SILENT_AFTER)
    await notices.over(db, "phone_silent", [f"phone_silent:{p.id}" for p in silent])
    if not _time_for_mail(now):
        return
    addresses, letters = await people.emails(db), []
    for p in silent:
        if p.id in addresses and (ref := await notices.claim(db, f"phone_silent:{p.id}", MEMBER_AGAIN)):
            link = f"{settings.public_url}/crew"
            letters.append(mail.Mail("phone_silent", ref, addresses[p.id], p.display_name, link))
    await _tell(db, letters)


async def tell_admins(db: AsyncSession) -> None:
    """Once a week, how many people are still not in reach; who, says the list on the admin page."""
    now = datetime.now(UTC)
    await notices.lock(db)
    count = len(await _silent(db, now, ADMINS_AFTER))
    if not count:
        await notices.over(db, "silent_phones", ())
    if not count or not _time_for_mail(now):
        return
    addresses, letters = await people.emails(db), []
    for p in await db.scalars(select(Person).where(Person.is_active.is_(True), Person.admin.is_(True))):
        if p.id in addresses and (ref := await notices.claim(db, f"silent_phones:{p.id}", ADMINS_AGAIN)):
            link = f"{settings.public_url}/admin"
            letters.append(mail.Mail("silent_phones", ref, addresses[p.id], p.display_name, link, count=count))
    await _tell(db, letters)
