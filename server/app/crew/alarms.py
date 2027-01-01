"""Alarms, answers and receipts.

⚠️ A member's query always joins their own ``alarm_people`` row and ``mode = live``: an alarm of others, a
shadow alarm and an alarm that does not exist all answer 404. The one exception: an officer reads and ends the alarm
that they ordered themselves, also when it did not go to them (``_seen``).
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import Select, delete, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import execute_dml
from ..models import Alarm, AlarmPerson, Identity, Person, Receipt
from ..refusals import Refusal
from ..sending.book import BY_HAND, Copy
from ..sending.store import phones_sent, reachable
from ..sending.tables import SendPush
from ..settings import settings
from ..station.next_group import next_group
from . import availability, devices, people, press
from .auth import Member, is_officer
from .schemas import (
    AlarmCounts,
    AlarmGroupOut,
    AlarmOut,
    AnsweredPerson,
    AnswerIn,
    AnswersOut,
    DeliveryOut,
    ExternalId,
    ReceiptIn,
    ReceiptsOut,
    StationAlarm,
    StationAnswersOut,
)

#: How long an alarm that nobody closed asks for an answer on the phone's page.
OPEN_FOR = {"alarm": timedelta(hours=6), "test": timedelta(minutes=10)}
#: Alarms with their answers and receipts are deleted after this.
KEEP = timedelta(days=400)
#: what one phone's list shows
LIST_LIMIT = 50
#: what the station's list shows
STATION_LIMIT = 200

#: without a code: a push can be faster than the alarm it is about, so the phone tries again
not_found = HTTPException(status.HTTP_404_NOT_FOUND, "Alarm nicht gefunden")


async def keep(db: AsyncSession, copy: Copy) -> None:
    """Store the alarm at this revision, in the step of sending that made it. An older one changes nothing, and one that
    ``failed`` only says so and adds its people. A test that becomes real asks everybody again: «Gehört» is no «Ich komme»."""
    values = {
        "number": copy.number,
        "rev": copy.rev,
        "kind": copy.kind,
        "mode": copy.mode,
        **{name: copy.content[name] for name in ("title", "address", "text", "lat", "lng")},
        "group_keys": copy.group_keys,
        "everybody": copy.everybody,
        "origin": copy.origin,
        "opened_at": datetime.fromtimestamp(copy.opened_at, UTC),
        "dispatched_at": datetime.fromtimestamp(copy.dispatched_at, UTC),
        "ordered_by": copy.ordered_by or None,
        "closed_at": datetime.fromtimestamp(copy.closed_at, UTC) if copy.closed_at else None,
        "closed_by": copy.closed_by or None,
        "real_rev": copy.real_rev,
    }
    await db.execute(
        insert(Alarm).values(id=copy.alarm_id, revs=[copy.rev], failed=copy.failed, **values).on_conflict_do_nothing()
    )
    alarm = await db.get_one(Alarm, copy.alarm_id, with_for_update=True, populate_existing=True)
    alarm.revs = sorted({*alarm.revs, copy.rev, *copy.revs})
    alarm.failed = alarm.failed or copy.failed
    if copy.rev > alarm.rev and not copy.failed:
        if (alarm.kind, copy.kind) == ("test", "alarm"):
            await db.execute(
                update(AlarmPerson)
                .where(AlarmPerson.alarm_id == alarm.id)
                .values(answer=None, answered_at=None, answered_rev=0, early=[])
            )
        for name, value in values.items():
            setattr(alarm, name, value)
    await db.flush()
    if (copy.rev < alarm.rev and not copy.failed) or not copy.person_ids:
        return
    await db.execute(
        insert(AlarmPerson)
        .from_select(
            ["alarm_id", "person_id"],
            select(literal(alarm.id), Person.id).where(Person.id.in_(map(uuid.UUID, copy.person_ids))),
        )
        .on_conflict_do_nothing()
    )


def _own(member: Member) -> Select[Alarm]:
    return (
        select(Alarm)
        .join(AlarmPerson, AlarmPerson.alarm_id == Alarm.id)
        .where(AlarmPerson.person_id == member.person.id, Alarm.mode == "live")
    )


async def _seen(db: AsyncSession, member: Member) -> Select[Alarm]:
    """What this member may read: their own, and as an officer what they ordered."""
    got = exists().where(AlarmPerson.alarm_id == Alarm.id, AlarmPerson.person_id == member.person.id)
    ordered = Alarm.ordered_by == f"person:{member.person.id}"
    return select(Alarm).where(Alarm.mode == "live", or_(got, ordered) if await is_officer(db, member) else got)


async def _people(db: AsyncSession, alarm_ids: Iterable[str]) -> dict[str, list[tuple[AlarmPerson, str]]]:
    rows = await db.execute(
        select(AlarmPerson, Person.display_name)
        .join(Person, Person.id == AlarmPerson.person_id)
        .where(AlarmPerson.alarm_id.in_(list(alarm_ids)))
        .order_by(Person.display_name)
        .execution_options(populate_existing=True)
    )
    out: dict[str, list[tuple[AlarmPerson, str]]] = defaultdict(list)
    for row, name in rows:
        out[row.alarm_id].append((row, name))
    return out


def _counts(rows: Sequence[tuple[AlarmPerson, str]]) -> AlarmCounts:
    answers = [row.answer for row, _name in rows]
    return AlarmCounts(coming=answers.count("coming"), not_coming=answers.count("not_coming"), open=answers.count(None))


async def _tally(db: AsyncSession, alarm_ids: Sequence[str]) -> dict[str, tuple[AlarmCounts, datetime | None]]:
    """The counts of each alarm, and when somebody first answered. Counted by the database: every page of every
    member asks for it."""
    rows = await db.execute(
        select(
            AlarmPerson.alarm_id,
            func.count(),
            func.count().filter(AlarmPerson.answer == "coming"),
            func.count().filter(AlarmPerson.answer == "not_coming"),
            func.min(AlarmPerson.answered_at),
        )
        .where(AlarmPerson.alarm_id.in_(alarm_ids))
        .group_by(AlarmPerson.alarm_id)
    )
    return {
        alarm_id: (AlarmCounts(coming=coming, not_coming=not_coming, open=everybody - coming - not_coming), first)
        for alarm_id, everybody, coming, not_coming, first in rows
    }


async def _heard(db: AsyncSession, alarm_ids: Sequence[str]) -> dict[str, tuple[int, int]]:
    """Per alarm the number of people with a phone that confirmed it, and with one that rang."""
    person = func.count(func.distinct(Receipt.person_id))
    rows = await db.execute(
        select(Receipt.alarm_id, person, person.filter(Receipt.rang.is_(True)))
        .where(Receipt.alarm_id.in_(alarm_ids))
        .group_by(Receipt.alarm_id)
    )
    return {alarm_id: (received, rang) for alarm_id, received, rang in rows}


async def _delivery(
    db: AsyncSession, alarms: Iterable[Alarm], counts: dict[str, AlarmCounts]
) -> dict[str, DeliveryOut]:
    """⚠️ For an officer only: how far each alarm by hand came."""
    ids = [a.id for a in alarms if a.origin == BY_HAND]
    if not ids:
        return {}
    heard, reached = await _heard(db, ids), await reachable(db, ids)
    return {
        i: DeliveryOut(
            people=sum(counts[i].model_dump().values()) if i in counts else 0,
            heard=heard.get(i, (0, 0))[0],
            unreached=i not in reached and i not in heard,
        )
        for i in ids
    }


async def _coming(db: AsyncSession, alarm_ids: Sequence[str]) -> dict[str, list[str]]:
    """⚠️ For an officer only: the names of who comes."""
    rows = await db.execute(
        select(AlarmPerson.alarm_id, Person.display_name)
        .join(Person, Person.id == AlarmPerson.person_id)
        .where(AlarmPerson.alarm_id.in_(alarm_ids), AlarmPerson.answer == "coming")
        .order_by(Person.display_name)
    )
    out: dict[str, list[str]] = defaultdict(list)
    for alarm_id, name in rows:
        out[alarm_id].append(name)
    return out


def _running(alarm: Alarm, now: datetime) -> bool:
    """By its arrival here: the time of the source is only shown."""
    return alarm.closed_at is None and alarm.opened_at > now - OPEN_FOR[alarm.kind]


async def _call_out(db: AsyncSession, alarms: Iterable[Alarm]) -> dict[str, tuple[list[AlarmGroupOut], str | None]]:
    """⚠️ For an officer or the station only: per running alarm, who could still be called and whom the station would
    call next."""
    now = datetime.now(UTC)
    running = [a for a in alarms if a.kind == "alarm" and _running(a, now)]
    if not running:
        return {}
    groups = [g for g in await people.groups(db) if g.kind == "alarm"]
    _status, word = await availability.words(db, list({p for g in groups for p in g.members}))
    available = {g.key: sum(word[p] is True for p in g.members) for g in groups}
    return {
        a.id: (
            [
                AlarmGroupOut(
                    key=g.key,
                    name=g.name,
                    short=g.short,
                    available=available[g.key],
                    total=len(g.members),
                    alarmed=a.everybody or g.key in a.group_keys,
                )
                for g in groups
            ],
            None if a.everybody else next_group(settings.next_group, available, a.group_keys, now, settings.time_zone),
        )
        for a in running
    }


async def _out(db: AsyncSession, member: Member, alarms: Sequence[Alarm]) -> list[AlarmOut]:
    if not alarms:
        return []
    ids = [a.id for a in alarms]
    counts = await _tally(db, ids)
    mine = dict(
        (
            await db.execute(
                select(AlarmPerson.alarm_id, AlarmPerson.answer).where(
                    AlarmPerson.alarm_id.in_(ids), AlarmPerson.person_id == member.person.id
                )
            )
        ).all()
    )
    groups = await people.groups(db)
    names = {g.key: g.name for g in groups}
    officer = any(g.officers and member.person.id in g.members for g in groups)
    call_out = await _call_out(db, alarms) if officer else {}
    coming = await _coming(db, ids) if officer else {}
    delivery = await _delivery(db, alarms, {i: c for i, (c, _first) in counts.items()}) if officer else {}
    nothing: tuple[None, None] = (None, None)
    now = datetime.now(UTC)
    return [
        AlarmOut(
            id=a.id,
            rev=a.rev,
            kind=a.kind,
            title=a.title,
            address=a.address,
            text=a.text,
            lat=a.lat,
            lng=a.lng,
            groups=[names[k] for k in a.group_keys if k in names],
            dispatched_at=a.dispatched_at,
            closed_at=a.closed_at,
            open=_running(a, now),
            my_answer=mine.get(a.id),
            counts=counts[a.id][0] if a.id in counts else AlarmCounts(coming=0, not_coming=0, open=0),
            coming=coming.get(a.id, []) if officer else None,
            alarm_groups=call_out.get(a.id, nothing)[0],
            next_group=call_out.get(a.id, nothing)[1],
            mine=a.id in mine,
            delivery=delivery.get(a.id),
        )
        for a in alarms
    ]


async def of_member(db: AsyncSession, member: Member, *, ordered: bool = False) -> list[AlarmOut]:
    """``ordered``: with those that the member only ordered (``_seen``)."""
    seen = await _seen(db, member) if ordered else _own(member)
    stmt = seen.order_by(Alarm.opened_at.desc()).limit(LIST_LIMIT)
    return await _out(db, member, (await db.execute(stmt)).scalars().all())


async def open_of_member(db: AsyncSession, member: Member) -> list[AlarmOut]:
    """The alarms that wait for an answer or can still be changed, newest first."""
    now = datetime.now(UTC)
    stmt = (
        _own(member)
        .where(
            Alarm.closed_at.is_(None),
            or_(*((Alarm.kind == k) & (Alarm.opened_at > now - age) for k, age in OPEN_FOR.items())),
        )
        .order_by(Alarm.opened_at.desc())
    )
    return await _out(db, member, (await db.execute(stmt)).scalars().all())


async def require_seen(db: AsyncSession, member: Member, alarm_id: str) -> None:
    """404 when this member neither got nor ordered this alarm."""
    if await db.scalar((await _seen(db, member)).with_only_columns(Alarm.id).where(Alarm.id == alarm_id)) is None:
        raise not_found


async def one_of_member(db: AsyncSession, member: Member, alarm_id: str) -> AlarmOut:
    alarm = (await db.execute((await _seen(db, member)).where(Alarm.id == alarm_id))).scalar_one_or_none()
    if alarm is None:
        raise not_found
    return (await _out(db, member, [alarm]))[0]


async def answer(db: AsyncSession, member: Member, alarm_id: str, body: AnswerIn) -> None:
    """Store this person's answer if it is the newest press (crew/press.py), and one to this alarm: «Gehört», pressed
    while the phone still showed the test, is no answer to the real one, whenever it arrives."""
    visible = select(Alarm.id).where(Alarm.id == alarm_id, Alarm.mode == "live")
    row = (
        await db.execute(
            select(AlarmPerson)
            .where(AlarmPerson.alarm_id.in_(visible), AlarmPerson.person_id == member.person.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found
    # ⚠️ After the lock: the step that makes a test real can have held it, and changed both.
    alarm = await db.get_one(Alarm, alarm_id, populate_existing=True)
    if alarm.kind == "test" and (body.test is False or (body.rev or 0) > max(alarm.revs)):
        raise not_found  # it rang from memory, and can be real there
    if alarm.kind == "alarm" and await _of_the_test(db, alarm, member.person.id, body):
        raise Refusal(
            status.HTTP_409_CONFLICT, "alarm_is_real", "Das war die Antwort auf den Test. Der Alarm ist jetzt echt."
        )
    at, row.early = press.moment(row.early, body.answer, body.at, datetime.now(UTC))
    if press.wins(at, body.answer == "coming", row.answered_at, row.answer == "coming"):
        row.answer, row.answered_at, row.answered_rev = body.answer, at, body.rev or 0
    await db.flush()


async def _of_the_test(db: AsyncSession, alarm: Alarm, person_id: uuid.UUID, body: AnswerIn) -> bool:
    """Whether this was pressed for the test that the alarm was. An older app does not say what it showed, so its time
    speaks: a test asks for «Gehört» alone, and that is `coming`. ⚠️ It can be wrong, and «Gehört» pressed before the real
    push came counts as «Ich komme»: such an answer is shown, and holds back no ring. It is not refused, for the page of that
    app can show the real alarm before the push."""
    if body.test is not None:
        return body.test
    if body.answer != "coming":
        return False
    first = select(SendPush.kind, func.min(SendPush.at)).where(SendPush.alarm_id == alarm.id).group_by(SendPush.kind)
    began = dict((await db.execute(first)).all())
    if "test" not in began or "alarm" not in began:
        return False
    # The phone had a push before it went out: so much at least its clock is behind.
    same = (SendPush.alarm_id == Receipt.alarm_id) & (SendPush.device_id == Receipt.device_id)
    times = await db.execute(
        select(SendPush.at, Receipt.received_at)
        .join(Receipt, same & (SendPush.rev == Receipt.rev))
        .where(Receipt.alarm_id == alarm.id, Receipt.person_id == person_id)
    )
    behind = max((sent - got for sent, got in times), default=timedelta())
    return bool(body.at + max(behind, timedelta()) < began["alarm"])


async def receive(db: AsyncSession, member: Member, receipts: Sequence[ReceiptIn]) -> ReceiptsOut:
    """Store what this person's own phones report about revisions that phones got. A receipt that
    came before its alarm or revision is handed back in ``unknown``.

    One row per phone and revision, with the time of the first word and the newest ring. That the phone rang is
    final: it replaces an earlier «did not ring», never the other way round."""
    phones = {d.id for d in await devices.of_person(db, member)}
    named = _own(member).with_only_columns(Alarm.id, Alarm.revs).where(Alarm.id.in_({r.alarm_id for r in receipts}))
    known = dict((await db.execute(named)).all())
    stored, unknown, refused = 0, set(), set()
    # one order for all calls, so two of them never wait for each other
    for r in sorted(receipts, key=lambda r: (r.alarm_id, r.device_id, r.rev)):
        if r.device_id not in phones:
            refused.add(r.device_id)
        elif r.rev not in known.get(r.alarm_id, ()):
            unknown.add(r.alarm_id)
        else:
            stmt = insert(Receipt).values(
                **r.model_dump(exclude={"received_at"}),
                person_id=member.person.id,
                received_at=min(r.received_at, datetime.now(UTC)),
            )
            await db.execute(
                stmt.on_conflict_do_update(
                    index_elements=[Receipt.alarm_id, Receipt.device_id, Receipt.rev],
                    set_={
                        "rang": Receipt.rang | stmt.excluded.rang,
                        "r": func.greatest(Receipt.r, stmt.excluded.r),
                    },
                    where=(stmt.excluded.rang | (stmt.excluded.r > Receipt.r))
                    & (Receipt.person_id == stmt.excluded.person_id),
                )
            )
            stored += 1
    return ReceiptsOut(stored=stored, unknown=sorted(unknown), refused=sorted(refused))


async def _find(db: AsyncSession, name: str) -> Alarm:
    """By the id of an alarm, or by the number of its source: then the last one with it."""
    alarm = await db.get(Alarm, name)
    if alarm is None:
        alarm = await db.scalar(select(Alarm).where(Alarm.number == name).order_by(Alarm.opened_at.desc()).limit(1))
    if alarm is None:
        raise not_found
    return alarm


async def for_station(db: AsyncSession, name: str, *, names: bool) -> StationAnswersOut:
    """For a program of the station, which knows the number."""
    alarm = await _find(db, name)
    alarm_id = alarm.id
    all_ = await answers(db, alarm_id)
    groups, following = (await _call_out(db, [alarm])).get(alarm_id, (None, None))
    return StationAnswersOut(
        alarm_id=alarm_id,
        kind=all_.kind,
        mode=all_.mode,
        open=alarm.kind == "alarm" and _running(alarm, datetime.now(UTC)),
        counts=all_.counts,
        groups=groups,
        next_group=following,
        people=all_.people if names else None,
    )


async def answers(db: AsyncSession, alarm_id: str) -> AnswersOut:
    """Every person of the alarm, for the station."""
    alarm = await db.get(Alarm, alarm_id)
    if alarm is None:
        raise not_found
    receipts: dict[uuid.UUID, list[Receipt]] = defaultdict(list)
    for receipt in (await db.execute(select(Receipt).where(Receipt.alarm_id == alarm_id))).scalars():
        receipts[receipt.person_id].append(receipt)
    rows = (await _people(db, [alarm_id]))[alarm_id]
    ids: dict[uuid.UUID, list[ExternalId]] = defaultdict(list)
    known = select(Identity).where(Identity.person_id.in_([row.person_id for row, _name in rows]))
    for i in await db.scalars(known.order_by(Identity.provider)):
        ids[i.person_id].append(ExternalId(provider=i.provider, external_id=i.external_id))
    return AnswersOut(
        alarm_id=alarm.id,
        kind=alarm.kind,
        mode=alarm.mode,
        counts=_counts(rows),
        people=[
            AnsweredPerson(
                person_id=row.person_id,
                name=name,
                identities=ids[row.person_id],
                answer=row.answer,
                answered_at=row.answered_at,
                received=bool(receipts[row.person_id]),
                rev=max((r.rev for r in receipts[row.person_id]), default=None),
                received_at=min((r.received_at for r in receipts[row.person_id]), default=None),
                rang=any(r.rang for r in receipts[row.person_id]),
                rang_rev=max((r.rev for r in receipts[row.person_id] if r.rang), default=None),
            )
            for row, name in rows
        ],
    )


async def of_station(db: AsyncSession, *, days: int = 400, running: bool = False) -> list[StationAlarm]:
    """Shadow alarms too, newest first. ``running``: only alarms that still ask for an answer."""
    now = datetime.now(UTC)
    stmt = select(Alarm).where(Alarm.opened_at > now - timedelta(days=days))
    if running:
        stmt = stmt.where(Alarm.kind == "alarm", Alarm.closed_at.is_(None), Alarm.opened_at > now - OPEN_FOR["alarm"])
    rows = (await db.scalars(stmt.order_by(Alarm.opened_at.desc()).limit(STATION_LIMIT))).all()
    ids = [a.id for a in rows]
    said = await _tally(db, ids)
    heard = await _heard(db, ids)
    sent = await phones_sent(db, ids)
    nobody = (AlarmCounts(coming=0, not_coming=0, open=0), None)
    return [
        StationAlarm(
            id=a.id,
            number=a.number,
            kind=a.kind,
            mode=a.mode,
            origin=a.origin,
            title=a.title,
            address=a.address,
            dispatched_at=a.dispatched_at,
            closed_at=a.closed_at,
            counts=said.get(a.id, nobody)[0],
            phones=sent.get(a.id, 0),
            received=heard.get(a.id, (0, 0))[0],
            rang=heard.get(a.id, (0, 0))[1],
            first_answer_at=said.get(a.id, nobody)[1],
        )
        for a in rows
    ]


async def prune(db: AsyncSession) -> None:
    """Delete alarms past ``KEEP``; answers and receipts go with them. The caller commits."""
    old = delete(Alarm).where(Alarm.opened_at < datetime.now(UTC) - KEEP)
    await execute_dml(db, old.execution_options(synchronize_session=False))
