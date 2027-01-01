"""The database of sending.

`Store.step` is the one way to change it. It takes the lock of sending, so one process decides at a time,
also while a deploy runs two; reads the phones and the open alarms with their pushes; applies the events
(book.py); and writes what changed, new pushes included, before anybody sends one.

Everything here may raise or hang: sender.py sets the time limit and goes on from memory. Sending has its own
CONNECTIONS, beside those of the web part: slow pages never delay an alarm.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import Float, Select, and_, case, cast, delete, func, insert, or_, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as NoConnection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .book import INCIDENT_TTL_S, Book, Copy, Done, Event, Order, due_at, from_state
from .rules import FOLLOWS, MESSAGE, PENDING, TTL_S, Directory, Incident, Push, PushKey
from .tables import SendAlarm, SendPush

CONNECTIONS = 2
LIMIT_S = 3
# So many alarms at most that a step reads because something is due for them, and so many because they are new. Those
# that its events name it always reads.
MOST = 100
RETENTION_S = 400 * 24 * 3600
# Names the lock of sending in Postgres.
LOCK = 0x4B50414C
# A process that hangs within a step loses its lock after this.
IDLE_LIMIT_MS = 5000

_PUSH: tuple[str, ...] = ("event", "alarm_id", "rev", "kind", "person_id", "device_id", "outcome", "owner")
_PUSH += ("until", "http_status", "duration_ms", "r", "phone", "unsure")

# Classes of SQLSTATE that say something about the server and nothing about what it was given: connection, broken
# transaction, rollback, resources, not ready, shutdown, system.
_AWAY = ("08", "25", "40", "53", "55", "57", "58", "XX")


def away(error: BaseException) -> bool:
    """The database does not answer, or not now: the same step can succeed later. False = it refuses the step."""
    if isinstance(error, DBAPIError):
        if error.connection_invalidated:
            return True
        error = (error.orig and error.orig.__cause__) or error
    if isinstance(error, asyncpg.PostgresError):
        return (error.sqlstate or "")[:2] in _AWAY
    if isinstance(error, asyncpg.InterfaceError):
        return not isinstance(error, asyncpg.DataError)  # that one is about a value
    return isinstance(error, (OSError, TimeoutError, NoConnection))


class Station(Protocol):
    """What sending needs from the server around it. Each method works in the session it gets."""

    async def directory(self, db: AsyncSession) -> Directory:
        """Groups, people and phones as they are now, and who has answered the alarms of the last minutes."""
        ...

    async def keep(self, db: AsyncSession, copy: Copy) -> None:
        """Show this alarm to its people. In the transaction of the step: an alarm that rings is there."""
        ...

    async def rang(self, db: AsyncSession, alarm_id: str) -> dict[str, int]:
        """Person to the newest ring (`Push.r`) that one of their phones confirmed. Who answered counts as well."""
        ...

    async def forget_token(self, db: AsyncSession, device_id: str, push_token: str) -> None:
        """Google says that the app is gone from this phone. A newer token of the same phone stays."""
        ...

    async def tell(self, text: str, alarm_id: str = "") -> bool:
        """Give IT a notice without names, about this alarm if there is one. False = it did not go out."""
        ...


@dataclass(frozen=True)
class Step:
    book: Book
    directory: Directory | None
    done: list[Done]


class Store:
    """One per process: `Sender.store`."""

    def __init__(self, url: str, station: Station) -> None:
        self._station = station
        self._engine = create_async_engine(
            url,
            hide_parameters=True,
            pool_pre_ping=True,
            pool_size=CONNECTIONS,
            max_overflow=0,
            connect_args={"timeout": LIMIT_S, "server_settings": {"application_name": "sending"}},
        )
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        async with asyncio.timeout(LIMIT_S), self._sessions.begin() as session:
            yield session

    async def close(self) -> None:
        await self._engine.dispose()

    async def directory(self) -> Directory:
        async with self.session() as session:
            return await self._station.directory(session)

    async def step(self, events: Sequence[Event], results: Iterable[Push], memory: Book) -> Step:
        """Apply `events` after the `results` of pushes that this process sent. Returns the open alarms as they are
        now, and what each event asks for. `memory` says whose step it is."""
        results = list(results)
        book = Book(memory.owner, memory.mode, memory.rings)
        async with self.session() as session:
            await session.execute(
                text(
                    "SELECT set_config('idle_in_transaction_session_timeout', :idle, true), "
                    "pg_advisory_xact_lock(:lock)"
                ),
                {"idle": str(IDLE_LIMIT_MS), "lock": LOCK},
            )
            now = time.time()
            directory = await self._station.directory(session) if events else None
            named = {e[name] for e in events for name in ("alarm_id", "occurrence") if e.get(name)}
            named |= {p.alarm_id for p in results} | {e["sent"].alarm_id for e in events if e.get("sent")}
            named |= {alarm_id for e in events for alarm_id, *_ in e.get("holds", ())}
            numbers = {e["number"] for e in events if e.get("number")}
            recent = SendAlarm.seen_at > now - INCIDENT_TTL_S
            newest = select(SendAlarm.alarm_id).where(recent).order_by(SendAlarm.seen_at.desc()).limit(MOST)
            found = await session.scalars(
                select(SendAlarm).where(
                    or_(
                        SendAlarm.alarm_id.in_(named),
                        and_(SendAlarm.number.in_(numbers), recent),
                        SendAlarm.alarm_id.in_(_due(book.mode, now)),
                        SendAlarm.alarm_id.in_(newest),
                    ),
                )
            )
            alarms = {row.alarm_id: row for row in found}
            for alarm_id, row in alarms.items():
                book.open[alarm_id] = from_state(row.data)
            pushes = await _pushes(session, book) if alarms else {}

            for push in results:
                book.put(push)
            done = [book.apply(event, directory, now) for event in events]
            for each in (each for part in done for each in part):
                if isinstance(each, Order) and each.copy:
                    await self._station.keep(session, each.copy)

            new: list[dict[str, Any]] = []
            changed: list[dict[str, Any]] = []
            for alarm_id, one in book.open.items():
                fields = {"seen_at": one.seen_at, "due_at": due_at(one), "data": one.state()}
                if row_ := alarms.get(alarm_id):
                    _update(row_, fields)
                else:
                    of = {"alarm_id": alarm_id, "number": one.number, "mode": one.mode}
                    await session.execute(insert(SendAlarm).values(**of, **fields))
                for push in one.pushes.values():
                    fields = {name: getattr(push, name) for name in _PUSH}
                    if sent := pushes.get(push.key):
                        if differs := {name: v for name, v in fields.items() if getattr(sent, name) != v}:
                            changed.append({"id": sent.id, **differs})
                    else:
                        new.append({"at": datetime.fromtimestamp(push.at, UTC), "mode": one.mode, **fields})
            if changed:
                await session.execute(update(SendPush), changed)
            if new:
                await session.execute(insert(SendPush), new)
        return Step(book, directory, done)

    async def keep(self, copy: Copy) -> None:
        async with self.session() as session:
            await self._station.keep(session, copy)

    async def first(self, alarm_id: str) -> Incident | None:
        """This alarm by hand, in any mode. ⚠️ Waits for a step that runs: it can be the one that stores it."""
        async with self.session() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK})
            row = await session.get(SendAlarm, alarm_id)
            return from_state(row.data) if row else None

    async def latest(self, name: str) -> Incident | None:
        """The alarm with this id, or the last one with this number, of any age and mode, with its pushes."""
        async with self.session() as session:
            return await decided(session, name)

    async def is_due(self, mode: str) -> bool:
        """Whether `take` has something to do. ⚠️ Each alarm that is not over and can still ring counts, whatever `due_at`
        says: an older server leaves out of it what it does not know."""
        now = time.time()
        left = and_(SendAlarm.seen_at > now - TTL_S, SendAlarm.data["closed_at"].astext.is_(None))
        async with self.session() as session:
            due = select(SendAlarm.alarm_id).where(SendAlarm.mode == mode, or_(SendAlarm.due_at <= now, left))
            return bool(await session.scalar(due.limit(1)))

    async def rang(self, alarm_id: str) -> dict[str, int]:
        async with self.session() as session:
            return await self._station.rang(session, alarm_id)

    async def forget_token(self, device_id: str, push_token: str) -> None:
        async with self.session() as session:
            await self._station.forget_token(session, device_id, push_token)


def _due(mode: str, now: float) -> Select[str]:
    """The alarms for which something is to do now, the longest due first. ⚠️ Each step gives those that it reads a later
    time, or none: so whatever owes a ring comes to its turn, however many there are."""
    data = SendAlarm.data
    look_at = cast(data["look_at"].astext, Float)  # an older server hands it on, and leaves it out of `due_at`
    older = and_(SendAlarm.seen_at > now - TTL_S, data["written_rev"].astext.is_distinct_from(data["rev"].astext))
    due_at_ = case((older, 0.0), else_=func.least(SendAlarm.due_at, look_at))
    may = or_(SendAlarm.due_at.is_not(None), SendAlarm.seen_at > now - TTL_S)
    due = select(SendAlarm.alarm_id).where(SendAlarm.mode == mode, may, due_at_ <= now)
    return due.order_by(due_at_, SendAlarm.seen_at.desc()).limit(MOST)


async def _pushes(session: AsyncSession, book: Book) -> dict[PushKey, Any]:
    """Give each open alarm its pushes, and return their rows by `Push.key`. Plain rows: there can be thousands."""
    rows = {}
    columns = [getattr(SendPush, name) for name in _PUSH]
    found = await session.execute(select(SendPush.id, SendPush.at, *columns).where(SendPush.alarm_id.in_(book.open)))
    for row in found:
        push = Push(at=row.at.timestamp(), **dict(zip(_PUSH, row[2:], strict=True)))
        book.open[row.alarm_id].pushes[push.key] = push
        rows[push.key] = row
    return rows


async def decided(db: AsyncSession, name: str) -> Incident | None:
    """The alarm with this id, or the last one with this number, as it was decided. Never a message."""
    named = or_(SendAlarm.alarm_id == name, SendAlarm.number == name)
    alarm = SendAlarm.data["kind"].astext != MESSAGE
    # an id says more than a number that looks the same
    order = ((SendAlarm.alarm_id == name).desc(), SendAlarm.seen_at.desc())
    row = await db.scalar(select(SendAlarm).where(named, alarm).order_by(*order).limit(1))
    if row is None:
        return None
    book = Book("", row.mode, open={row.alarm_id: from_state(row.data)})
    await _pushes(db, book)
    return book.open[row.alarm_id]


async def last_push(db: AsyncSession) -> SendPush | None:
    """The newest push that Google answered, or that shadow mode would have sent."""
    ended = SendPush.outcome.in_(("sent", "would_ring", "failed", "timeout", "dead_token"))
    return await db.scalar(select(SendPush).where(ended).order_by(SendPush.id.desc()).limit(1))


async def phones_sent(db: AsyncSession, alarm_ids: Sequence[str]) -> dict[str, int]:
    """Alarm to the number of phones that Google took it for, or that a trial would have rung."""
    rows = await db.execute(
        select(SendPush.alarm_id, func.count(func.distinct(SendPush.device_id)))
        .where(
            SendPush.alarm_id.in_(alarm_ids),
            SendPush.kind.not_in(FOLLOWS),
            SendPush.outcome.in_(("sent", "would_ring")),
        )
        .group_by(SendPush.alarm_id)
    )
    return dict(rows.all())


async def reachable(db: AsyncSession, alarm_ids: Sequence[str]) -> set[str]:
    """Those of these alarms that a phone has, can have, or can still get."""
    push = or_(SendPush.outcome.in_((PENDING, "sent", "would_ring")), SendPush.unsure)
    rows = select(SendPush.alarm_id).where(
        SendPush.alarm_id.in_(alarm_ids), SendPush.device_id.is_not(None), SendPush.kind.not_in(FOLLOWS), push
    )
    return set(await db.scalars(rows.distinct()))


async def prune(db: AsyncSession) -> None:
    """Remove rows after RETENTION_S. The caller commits."""
    cutoff = time.time() - RETENTION_S
    await db.execute(delete(SendAlarm).where(SendAlarm.seen_at < cutoff))
    await db.execute(delete(SendPush).where(SendPush.at < datetime.fromtimestamp(cutoff, UTC)))


def _update(row: Any, fields: dict[str, Any]) -> None:
    """Set only what changed, so that nothing else is written."""
    for name, value in fields.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
