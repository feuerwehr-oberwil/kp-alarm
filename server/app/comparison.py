"""Another alarm system beside this one: whom it addressed for the same alarm, against what was decided here at
the time. The last word of each system stays with the alarm, for the admin page.

The other system is only a provider of ids (models.py · ``Identity``). Names never leave through the intake."""

import uuid
from datetime import UTC, datetime
from typing import Literal, cast

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Alarm, Comparison, Identity, Person
from .sending import rules
from .sending.rules import Incident

#: ``not_on_list``: nobody on the roster had this id. ``switched_off``: the station does not ring this person, or
#: they switched all their phones off. ``away``: the alarm was for the available ones only. ``phone_does_not_ring``: by what the phone says about itself.
Reason = Literal["rings", "not_on_list", "no_phone", "phone_does_not_ring", "switched_off", "other_group", "away"]


class NamedReason(BaseModel):
    external_id: str
    #: None = nobody on the roster had this id
    person_id: uuid.UUID | None
    name: str | None
    reason: Reason


class NamedPerson(BaseModel):
    person_id: uuid.UUID
    name: str


class ComparisonOut(BaseModel):
    provider: str
    at: datetime
    #: whom the other system addressed
    people: list[NamedReason]
    #: whom this alarm rings here, and the other system did not name
    extra: list[NamedPerson]


async def compare(db: AsyncSession, alarm: Incident, provider: str, ids: list[str]) -> tuple[dict[str, Reason], int]:
    """The reason for each id, and how many people ring here whom the other system did not name."""
    found = await db.execute(
        select(Identity.external_id, Identity.person_id).where(
            Identity.provider == provider, Identity.external_id.in_(ids)
        )
    )
    # the roster of then: who left since counts, who came since does not
    who = {external_id: str(person_id) for external_id, person_id in found if str(person_id) in alarm.listed}
    reasons = {i: cast("Reason", alarm.reason(who[i]) if i in who else rules.NOT_ON_LIST) for i in ids}
    rung = {p for p in alarm.with_phone() if alarm.reason(p) == rules.RINGS}
    extra = sorted(rung - set(who.values()))
    if await db.get(Alarm, alarm.alarm_id):
        values = {"at": datetime.now(UTC), "reasons": reasons, "people": who, "extra": extra}
        stmt = insert(Comparison).values(alarm_id=alarm.alarm_id, provider=provider, **values)
        await db.execute(stmt.on_conflict_do_update(index_elements=["alarm_id", "provider"], set_=values))
    return reasons, len(extra)


async def of_alarm(db: AsyncSession, alarm_id: str) -> list[ComparisonOut]:
    """With names, for the admin page."""
    rows = (await db.scalars(select(Comparison).where(Comparison.alarm_id == alarm_id).order_by("provider"))).all()
    people = {uuid.UUID(p) for row in rows for p in [*row.people.values(), *row.extra]}
    found = await db.execute(select(Person.id, Person.display_name).where(Person.id.in_(people)))
    names = {str(person_id): name for person_id, name in found}
    return [
        ComparisonOut(
            provider=row.provider,
            at=row.at,
            people=sorted(
                (
                    NamedReason(
                        external_id=i, person_id=row.people.get(i), name=names.get(row.people.get(i, "")), reason=r
                    )
                    for i, r in row.reasons.items()
                ),
                key=lambda p: (p.name is None, p.name, p.external_id),
            ),
            extra=sorted(
                (NamedPerson(person_id=p, name=names[p]) for p in row.extra if p in names), key=lambda p: p.name
            ),
        )
        for row in rows
    ]
