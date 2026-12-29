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

from sqlalchemy import delete, func, insert, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .book import INCIDENT_TTL_S, Book, Copy, Done, Event, Order, due_at, from_state
from .rules import Directory, Incident, Push
from .tables import SendAlarm, SendPush

CONNECTIONS = 2
LIMIT_S = 3
RETENTION_S = 400 * 24 * 3600
# Names the lock of sending in Postgres.
LOCK = 0x4B50414C
# A process that hangs within a step loses its lock after this.
IDLE_LIMIT_MS = 5000

_PUSH: tuple[str, ...] = ("event", "alarm_id", "rev", "kind", "person_id", "device_id", "outcome", "owner")
_PUSH += ("until", "http_status", "duration_ms")


class Station(Protocol):
    """What sending needs from the server around it. Each method works in the session it gets."""

    async def directory(self, db: AsyncSession) -> Directory:
        """Groups, people and phones as they are now."""
        ...

    async def keep(self, db: AsyncSession, copy: Copy) -> None:
        """Show this alarm to its people. In the transaction of the step: an alarm that rings is there."""
        ...

    async def rang(self, db: AsyncSession, alarm_id: str) -> dict[str, int]:
        """Person to the newest revision for which one of their phones rang."""
        ...

    async def forget_token(self, db: AsyncSession, device_id: str, push_token: str) -> None:
        """Google says that the app is gone from this phone. A newer token of the same phone stays."""
        ...

    async def tell(self, text: str) -> bool:
        """Give IT a notice without names. False = it did not go out."""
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

    async def step(
        self, events: Sequence[Event], results: Iterable[Push], copies: Sequence[Copy], memory: Book
    ) -> Step:
        """Apply `events` after the `results` of pushes that this process sent and the `copies` that it could
        not store. Returns the open alarms as they are now, and what each event asks for."""
        results = list(results)
        book = Book(memory.owner, memory.mode)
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
            named = {e["alarm_id"] for e in events if "alarm_id" in e} | {p.alarm_id for p in results}
            found = await session.scalars(
                select(SendAlarm).where(
                    SendAlarm.mode == book.mode,
                    or_(
                        SendAlarm.alarm_id.in_(named),
                        SendAlarm.seen_at > now - INCIDENT_TTL_S,
                        SendAlarm.due_at.is_not(None),
                    ),
                )
            )
            alarms = {row.alarm_id: row for row in found}
            for alarm_id, row in alarms.items():
                book.open[alarm_id] = from_state(row.data)
            if by_hand := {e["alarm_id"] for e in events if e["name"] == "dispatch"}:
                others = await session.scalars(
                    select(SendAlarm).where(SendAlarm.alarm_id.in_(by_hand), SendAlarm.mode != book.mode)
                )
                book.earlier = {row.alarm_id: one for row in others if (one := from_state(row.data)).result}
            pushes = await self._pushes(session, book) if alarms else {}

            for push in results:
                book.put(push, memory.open.get(push.alarm_id))
            for copy in copies:
                await self._station.keep(session, copy)
            done = [book.apply(event, directory, now) for event in events]
            for each in (each for part in done for each in part):
                if isinstance(each, Order) and each.copy:
                    await self._station.keep(session, each.copy)

            new = []
            for alarm_id, one in book.open.items():
                fields = {"seen_at": one.seen_at, "due_at": due_at(one), "data": one.state()}
                if row_ := alarms.get(alarm_id):
                    _update(row_, fields)
                else:
                    await session.execute(insert(SendAlarm).values(alarm_id=alarm_id, mode=book.mode, **fields))
                for push in one.pushes.values():
                    fields = {name: getattr(push, name) for name in _PUSH}
                    if sent := pushes.get(push.key):
                        _update(sent, fields)
                    else:
                        new.append({"at": datetime.fromtimestamp(push.at, UTC), "mode": book.mode, **fields})
            if new:
                await session.execute(insert(SendPush), new)
        return Step(book, directory, done)

    async def _pushes(self, session: AsyncSession, book: Book) -> dict[Any, SendPush]:
        """Give each open alarm its pushes, and return their rows by `Push.key`."""
        rows = {}
        found = await session.scalars(
            select(SendPush).where(SendPush.mode == book.mode, SendPush.alarm_id.in_(book.open))
        )
        for row in found:
            push = Push(at=row.at.timestamp(), **{name: getattr(row, name) for name in _PUSH})
            one = book.open[row.alarm_id]
            # An earlier alarm can have had the same number.
            if push.at > one.opened_at - 1:
                one.pushes[push.key] = push
                rows[push.key] = row
        return rows

    async def result(self, alarm_id: str) -> dict[str, Any] | None:
        """What the caller of this alarm by hand got, in any mode. For while sending is off."""
        async with self.session() as session:
            found = await session.scalars(select(SendAlarm).where(SendAlarm.alarm_id == alarm_id))
            return next((one.result for row in found if (one := from_state(row.data)).result), None)

    async def alarm(self, alarm_id: str, mode: str) -> Incident | None:
        """One alarm of any age, with its pushes."""
        async with self.session() as session:
            row = await session.get(SendAlarm, (alarm_id, mode))
            if row is None:
                return None
            book = Book("", mode, open={alarm_id: from_state(row.data)})
            await self._pushes(session, book)
            return book.open[alarm_id]

    async def is_due(self, mode: str) -> bool:
        """Whether `take` has something to do."""
        async with self.session() as session:
            due = select(SendAlarm.alarm_id).where(SendAlarm.mode == mode, SendAlarm.due_at <= time.time())
            return bool(await session.scalar(due.limit(1)))

    async def rang(self, alarm_id: str) -> dict[str, int]:
        async with self.session() as session:
            return await self._station.rang(session, alarm_id)

    async def forget_token(self, device_id: str, push_token: str) -> None:
        async with self.session() as session:
            await self._station.forget_token(session, device_id, push_token)


async def last_push(db: AsyncSession) -> SendPush | None:
    """The newest push that Google answered, or that shadow mode would have sent."""
    ended = SendPush.outcome.in_(("sent", "would_ring", "failed", "timeout", "dead_token"))
    return await db.scalar(select(SendPush).where(ended).order_by(SendPush.id.desc()).limit(1))


async def phones_sent(db: AsyncSession, alarm_ids: Sequence[str]) -> dict[str, int]:
    """Alarm to the number of phones that Google took it for."""
    rows = await db.execute(
        select(SendPush.alarm_id, func.count(func.distinct(SendPush.device_id)))
        .where(SendPush.alarm_id.in_(alarm_ids), SendPush.kind != "update", SendPush.outcome == "sent")
        .group_by(SendPush.alarm_id)
    )
    return dict(rows.all())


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
