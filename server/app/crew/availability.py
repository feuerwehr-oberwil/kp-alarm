"""Is somebody available? A planned absence beats what they set by hand with an end, that beats the
phone's fence, that beats the default (available).

What they set by hand without an end and the fence are the same strength: the newer one holds. So a
tap counts at once, and the fence takes over when the phone next crosses it.

⚠️ This silences no phone: an alarm rings everybody the station put on the list. The one exception is a person who
orders an alarm by hand for the available ones only (ringing.py · ``_away``).
"""

import hashlib
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import execute_dml
from ..models import Absence, Device, Person, Status
from ..refusals import Refusal
from ..station.area import HomeArea
from . import people, press
from .auth import Member, hold
from .schemas import (
    AbsenceIn,
    AbsenceOut,
    AvailabilityOut,
    GroupAvailability,
    PersonAvailability,
    StatusIn,
    StatusOut,
)

MAX_ABSENCES = 50
#: A phone that did not hear our answer says the same again within this time.
KEEP_EARLY = timedelta(hours=1)


def resolve(row: Status | None, absences: list[Absence], *, fence: bool, now: datetime) -> StatusOut:
    """``fence`` = one of the person's phones still watches its location. Without it the last «out»
    would stand for ever."""
    absences = sorted((a for a in absences if a.ends_at > now), key=lambda a: a.starts_at)
    listed = [AbsenceOut.model_validate({"id": a.id, "from": a.starts_at, "to": a.ends_at}) for a in absences]
    running = [a for a in absences if a.starts_at <= now]
    if running:
        return StatusOut(
            available=False,
            source="absence",
            since=min(a.starts_at for a in running),
            until=max(a.ends_at for a in running),
            absences=listed,
        )
    if row is not None:
        manual, location = row.manual, row.location if fence else None
        if manual is not None and row.manual_until is not None:
            if row.manual_until > now:
                return StatusOut(
                    available=manual, source="manual", since=row.manual_at, until=row.manual_until, absences=listed
                )
            manual = None
        if manual is not None and location is not None and row.manual_at and row.location_at:
            if row.location_at > row.manual_at:
                manual = None
            else:
                location = None
        if manual is not None:
            return StatusOut(available=manual, source="manual", since=row.manual_at, until=None, absences=listed)
        if location is not None:
            return StatusOut(available=location, source="location", since=row.location_at, until=None, absences=listed)
    return StatusOut(available=True, source="default", since=None, until=None, absences=listed)


async def of_people(db: AsyncSession, person_ids: list[uuid.UUID]) -> dict[uuid.UUID, StatusOut]:
    rows = {
        r.person_id: r
        for r in (
            await db.execute(
                select(Status).where(Status.person_id.in_(person_ids)).execution_options(populate_existing=True)
            )
        ).scalars()
    }
    absences: dict[uuid.UUID, list[Absence]] = defaultdict(list)
    for a in (await db.execute(select(Absence).where(Absence.person_id.in_(person_ids)))).scalars():
        absences[a.person_id].append(a)
    phones = (await db.execute(people.live_phones().where(Device.person_id.in_(person_ids)))).scalars()
    fenced = {d.person_id for d in phones if d.checks.get("location")}
    now = datetime.now(UTC)
    return {p: resolve(rows.get(p), absences[p], fence=p in fenced, now=now) for p in person_ids}


async def of_member(db: AsyncSession, member: Member) -> StatusOut:
    return (await of_people(db, [member.person.id]))[member.person.id]


async def words(
    db: AsyncSession, person_ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, StatusOut], dict[uuid.UUID, bool | None]]:
    """The status of these people, and whether that makes them available.

    Somebody without a phone who never said anything is «unknown» (None), not available: the default is
    for people who use the app.
    """
    phones = {d.person_id for d in (await db.execute(people.live_phones())).scalars()}
    status_of = await of_people(db, person_ids)
    return status_of, {p: s.available if s.source != "default" or p in phones else None for p, s in status_of.items()}


async def overview(db: AsyncSession) -> AvailabilityOut:
    """Who is there. ⚠️ For an officer only."""
    roster = dict(
        (
            await db.execute(
                select(Person.id, Person.display_name).where(Person.is_active.is_(True)).order_by(Person.display_name)
            )
        ).all()
    )
    status_of, word = await words(db, list(roster))
    groups = await people.groups(db)
    counts = []
    for g in groups:
        if g.kind == "alarm":
            said = [word[p] for p in g.members]
            counts.append(
                GroupAvailability(
                    key=g.key,
                    name=g.name,
                    short=g.short,
                    available=said.count(True),
                    away=said.count(False),
                    unknown=said.count(None),
                )
            )
    named = [
        PersonAvailability(
            person_id=p, name=name, available=word[p], since=status_of[p].since, until=status_of[p].until
        )
        for p, name in roster.items()
    ]
    return AvailabilityOut(groups=counts, people=named)


def home_area_version(area: HomeArea | None) -> str | None:
    return hashlib.sha256(area.model_dump_json().encode()).hexdigest()[:16] if area else None


async def put(db: AsyncSession, member: Member, body: StatusIn) -> None:
    """Store one source's word. An older one that arrives late changes nothing."""
    await hold(db, member)
    # The tap and the fence can write their first word at the same moment.
    await db.execute(insert(Status).values(person_id=member.person.id).on_conflict_do_nothing())
    row = await db.get_one(Status, member.person.id, with_for_update=True, populate_existing=True)
    now = datetime.now(UTC)
    for known, _arrived in row.early:
        source, said = known.split()[0], datetime.fromisoformat(known.split()[-1])
        if source == body.source and now < body.at < said:
            return  # a late one of a clock that runs ahead
    at, early = press.moment(row.early, body.source, body.at, now)
    # ⚠️ Only the last one of each source, without its «in» or «out»: no history of comings and goings.
    row.early = list({entry[0].split()[0]: entry for entry in early}.values())
    if body.source == "manual":
        if press.wins(at, body.available, row.manual_at, row.manual):
            row.manual, row.manual_until, row.manual_at = body.available, body.until, at
    elif press.wins(at, body.available, row.location_at, row.location):
        row.location, row.location_at = body.available, at
    await db.flush()


async def add_absence(db: AsyncSession, member: Member, body: AbsenceIn) -> None:
    if body.to <= datetime.now(UTC):
        raise Refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "absence_over", "Diese Abwesenheit ist schon vorbei")
    await hold(db, member)
    mine = (await db.scalars(select(Absence).where(Absence.person_id == member.person.id))).all()
    if any(a.starts_at == body.from_ and a.ends_at == body.to for a in mine):
        return  # sent again after a lost answer
    if len(mine) >= MAX_ABSENCES:
        raise Refusal(status.HTTP_409_CONFLICT, "too_many_absences", "Zu viele Abwesenheiten")
    db.add(Absence(person_id=member.person.id, starts_at=body.from_, ends_at=body.to))
    await db.flush()


async def drop_absence(db: AsyncSession, member: Member, absence_id: uuid.UUID) -> None:
    done = await execute_dml(db, delete(Absence).where(Absence.id == absence_id, Absence.person_id == member.person.id))
    if not done.rowcount:
        raise Refusal(status.HTTP_404_NOT_FOUND, "absence_unknown", "Abwesenheit nicht gefunden")


async def prune(db: AsyncSession) -> None:
    """Delete absences that are over, and what is kept of a clock that runs ahead (``put``). The caller commits."""
    await execute_dml(
        db,
        delete(Absence).where(Absence.ends_at < datetime.now(UTC)).execution_options(synchronize_session=False),
    )
    old = (datetime.now(UTC) - KEEP_EARLY).isoformat()
    ahead = select(Status).where(Status.early != []).with_for_update().execution_options(populate_existing=True)
    for row in await db.scalars(ahead):
        row.early = [entry for entry in row.early if entry[1] > old]
    await db.flush()
