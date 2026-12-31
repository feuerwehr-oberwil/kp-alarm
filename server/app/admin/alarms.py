"""``/api/admin/alarms`` – the alarms on the admin page: who got one, why somebody did not, its end, and how sure the
ringing was over the last year."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, status
from pydantic import BaseModel
from sqlalchemy import String, Subquery, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import comparison, ringing
from ..comparison import ComparisonOut, Reason
from ..crew import alarms
from ..crew.schemas import AnsweredPerson, AnswersOut, EndIn, StationAlarm
from ..db import Db
from ..models import Alarm, AlarmPerson, Person, Receipt
from ..sending import rules
from ..sending.rules import Incident
from ..sending.store import decided
from ..sending.tables import SendPush
from .auth import CurrentAdmin

router = APIRouter(prefix="/api/admin/alarms", tags=["admin"])

AlarmId = Annotated[str, Path(max_length=120)]

#: The best proof that an alarm reached a person. ``answered``: they pressed something. ``rang``: an Android phone rang.
#: ``shown``: a phone has it, and nobody knows whether it was heard; an iPhone never says more than that iOS took the
#: notice. ``nothing``: no word, or one that can be about a test or about the end of the alarm.
Sign = Literal["answered", "rang", "shown", "nothing"]


class PhoneOfAlarm(BaseModel):
    """What became of the alarm on the way to one phone."""

    device_id: str
    #: None for an alarm from before the server kept it
    platform: str | None
    #: ``sent``: Google took it. ``would_ring``: in a trial. ``pending``: it is still tried. ``expired``: nobody could
    #: send it in time. ``superseded``: it was over before
    outcome: Literal["pending", "sent", "would_ring", "failed", "timeout", "dead_token", "expired", "superseded"]
    #: how often it was sent to ring
    rings: int
    #: what the phone said about itself at that moment
    checks: dict[str, bool | None]


class PersonOfAlarm(AnsweredPerson):
    sign: Sign
    phones: list[PhoneOfAlarm]


class NotRung(BaseModel):
    """Somebody of the alarmed groups for whom no phone was called."""

    person_id: uuid.UUID
    name: str
    reason: Reason


class AlarmAnswersOut(AnswersOut):
    people: list[PersonOfAlarm]  # type: ignore[assignment]
    not_rung: list[NotRung]
    #: for the call that ends it
    rev: int
    #: as the source wrote them; no group has them, so everybody rang
    unknown_codes: list[str]
    #: it rang, and the database refused what it said
    failed: bool
    #: Who ordered it by hand: the name of the person or of the key. None for one of a source
    ordered_by: str | None
    closed_at: datetime | None
    closed_by: str | None
    #: what other alarm systems beside this one did, the last word of each
    comparisons: list[ComparisonOut]


class AlarmProof(BaseModel):
    """One alarm, and how many of its people are proved to have got it. Each person counts once, by their ``Sign``."""

    id: str
    number: str
    title: str
    origin: str
    opened_at: datetime
    #: whom it addressed, also who has no phone
    people: int
    answered: int
    rang: int
    shown: int
    nothing: int
    #: it rang, and the database refused what it said
    failed: bool


def _signs(alarm_ids: Any) -> Subquery:
    """(alarm, person, sign) for these alarms."""
    attempt = (
        select(
            SendPush.alarm_id,
            SendPush.device_id,
            SendPush.r,
            SendPush.rev,
            SendPush.phone["platform"].astext.label("platform"),
        )
        .join(Alarm, Alarm.id == SendPush.alarm_id)
        .where(Alarm.id.in_(alarm_ids), SendPush.device_id.is_not(None), SendPush.kind == Alarm.kind)
        .subquery()
    )
    # `r` is of one ring of the phone; without a ring the revision has to be the one of the alarm too
    fits = and_(
        attempt.c.alarm_id == Receipt.alarm_id,
        attempt.c.device_id == Receipt.device_id,
        attempt.c.r == Receipt.r,
        or_(Receipt.rang, attempt.c.rev == Receipt.rev),
    )
    heard = (
        select(
            Receipt.alarm_id,
            Receipt.person_id,
            func.bool_or(and_(Receipt.rang, attempt.c.platform == "android")).label("rang"),
        )
        .join(attempt, fits)
        .group_by(Receipt.alarm_id, Receipt.person_id)
        .subquery()
    )
    # who got it as a test can have answered the test
    tested = (
        select(
            SendPush.alarm_id,
            SendPush.person_id,
            func.min(SendPush.at).filter(SendPush.kind == Alarm.kind).label("real_at"),
        )
        .join(Alarm, Alarm.id == SendPush.alarm_id)
        .where(Alarm.id.in_(alarm_ids), SendPush.kind.in_((rules.TEST, rules.ALARM)))
        .group_by(SendPush.alarm_id, SendPush.person_id)
        .having(func.bool_or(SendPush.kind != Alarm.kind))
        .subquery()
    )
    sign = case(
        (
            and_(
                AlarmPerson.answer.is_not(None),
                or_(tested.c.person_id.is_(None), AlarmPerson.answered_at >= tested.c.real_at),
            ),
            "answered",
        ),
        (heard.c.rang.is_(True), "rang"),
        (heard.c.person_id.is_not(None), "shown"),
        else_="nothing",
    )
    return (
        select(AlarmPerson.alarm_id, AlarmPerson.person_id, sign.label("sign"))
        .outerjoin(heard, and_(heard.c.alarm_id == AlarmPerson.alarm_id, heard.c.person_id == AlarmPerson.person_id))
        .outerjoin(
            tested,
            and_(tested.c.alarm_id == AlarmPerson.alarm_id, tested.c.person_id == cast(AlarmPerson.person_id, String)),
        )
        .where(AlarmPerson.alarm_id.in_(alarm_ids))
        .subquery()
    )


@router.get("", response_model=list[StationAlarm])
async def last_alarms(
    _admin: CurrentAdmin, db: Db, days: Annotated[int, Query(ge=1, le=400)] = 14
) -> list[StationAlarm]:
    """The alarms of the last days, newest first, also those of a trial (``shadow``)."""
    return await alarms.of_station(db, days=days)


@router.get("/proof", response_model=list[AlarmProof])
async def proof(_admin: CurrentAdmin, db: Db) -> list[AlarmProof]:
    """Every real alarm that is kept, newest first: whether this system alone would have been enough. No tests and
    no trial."""
    real = (
        Alarm.kind == "alarm",
        Alarm.mode == "live",
        Alarm.opened_at > datetime.now(UTC) - alarms.KEEP,
    )
    signs = _signs(select(Alarm.id).where(*real))
    names: tuple[Sign, ...] = ("answered", "rang", "shown", "nothing")
    counts = [func.count(signs.c.person_id).filter(signs.c.sign == n).label(n) for n in names]
    rows = await db.execute(
        select(
            Alarm.id,
            Alarm.number,
            Alarm.title,
            Alarm.origin,
            Alarm.opened_at,
            Alarm.failed,
            func.count(signs.c.person_id).label("people"),
            *counts,
        )
        .outerjoin(signs, signs.c.alarm_id == Alarm.id)
        .where(*real)
        .group_by(Alarm.id)
        .order_by(Alarm.opened_at.desc())
    )
    return [AlarmProof(**row) for row in rows.mappings()]


async def _names(db: AsyncSession, person_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await db.execute(select(Person.id, Person.display_name).where(Person.id.in_(person_ids)))
    return dict(rows.all())


async def _caller(db: AsyncSession, who: str | None) -> str | None:
    """The name behind ``person:<id>`` or ``key:<name>``."""
    kind, _, name = (who or "").partition(":")
    if kind != "person":
        return name or None
    return (await _names(db, [uuid.UUID(name)])).get(uuid.UUID(name))


def _phones(alarm: Incident) -> dict[str, list[PhoneOfAlarm]]:
    """Per person and phone what became of the last ring that was tried."""
    of: dict[tuple[str, str], list[rules.Push]] = defaultdict(list)
    for p in alarm.pushes.values():
        if p.device_id and p.kind not in rules.FOLLOWS:
            of[p.person_id, p.device_id].append(p)
    out: dict[str, list[PhoneOfAlarm]] = defaultdict(list)
    for (person_id, device_id), pushes in sorted(of.items()):
        # one more ring that was not needed says nothing about the alarm
        first = max((p for p in pushes if not p.again), key=lambda p: (p.r, p.rev, p.at))
        out[person_id].append(
            PhoneOfAlarm.model_validate(
                {
                    "device_id": device_id,
                    "platform": first.phone.get("platform"),
                    "outcome": first.outcome,
                    "rings": sum(p.outcome in (rules.SENT, rules.WOULD_RING) for p in pushes),
                    "checks": first.phone.get("checks", {}),
                }
            )
        )
    return out


@router.get("/{alarm_id}/answers", response_model=AlarmAnswersOut)
async def alarm_answers(alarm_id: AlarmId, _admin: CurrentAdmin, db: Db) -> AlarmAnswersOut:
    """Per person: the answer, what became of the push, and whether a phone of theirs confirmed the alarm and rang. Who
    of the alarmed groups was not rung, and why. Also whom other alarm systems addressed."""
    answers = await alarms.answers(db, alarm_id)
    row = await db.get_one(Alarm, alarm_id)
    decision = await decided(db, alarm_id)
    phones = _phones(decision) if decision else {}
    signs = _signs([alarm_id])
    sign: dict[uuid.UUID, Sign] = dict((await db.execute(select(signs.c.person_id, signs.c.sign))).all())
    not_rung: list[NotRung] = []
    if decision:
        left = (decision.groups.keys() | set(decision.ringing)) - decision.with_phone()
        names = await _names(db, [uuid.UUID(p) for p in left])
        not_rung = [
            NotRung.model_validate({"person_id": p, "name": name, "reason": decision.reason(str(p))})
            for p, name in sorted(names.items(), key=lambda each: each[1])
        ]
    return AlarmAnswersOut(
        **dict(answers)
        | {
            "people": [
                PersonOfAlarm(**dict(p), sign=sign[p.person_id], phones=phones.get(str(p.person_id), []))
                for p in answers.people
            ]
        },
        not_rung=not_rung,
        rev=row.rev,
        unknown_codes=sorted(c for c in decision.unknown_codes if c) if decision else [],
        failed=row.failed,
        ordered_by=await _caller(db, row.ordered_by),
        closed_at=row.closed_at,
        closed_by=await _caller(db, row.closed_by),
        comparisons=await comparison.of_alarm(db, alarm_id),
    )


@router.post("/{alarm_id}/end", status_code=status.HTTP_204_NO_CONTENT)
async def end_alarm(alarm_id: AlarmId, body: EndIn, admin: CurrentAdmin) -> None:
    """End an alarm, also one that this admin did not get. Phones say so without a tone. A further group opens it
    again, and an answer that comes later still counts."""
    await ringing.end(alarm_id, admin.person.id, body.rev)
