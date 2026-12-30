"""Quiet pushes that must not get lost: a Mitteilung, the reminder of a Termin, and what changed about one.

Each is a row per person, written in the transaction of what it tells, so there is none without the other. A loop beside
the alarms sends them, and waits while an alarm is on its way to a phone.

⚠️ Nobody gets one twice. A row is marked before Google is asked and is not sent again when nobody knows what became of
it: a process that is killed at that moment loses the few pushes that it was sending. What it had not begun stays
for the next one.
"""

import asyncio
import logging
from collections.abc import Collection, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .db import execute_dml, sessions
from .models import DoorState, Outbox, Person
from .sending import rules
from .sending.sender import Sender
from .sending.tables import SendPush
from .settings import settings

logger = logging.getLogger(__name__)

TICK_S = 5
#: So many at a time: between two lots the loop looks for alarms.
LOT = 20
#: until a push that Google did not take is tried again
AGAIN = timedelta(minutes=1)
#: A process that has a row for longer is gone.
GONE = timedelta(minutes=5)
#: What the end of the server waits for the pushes on their way. ⚠️ Short: the alarms are handed over after it.
SHUTDOWN_S = 2
KEEP = timedelta(days=400)
#: The row in ``door_states`` that restore.py leaves: when, and ``agenda`` until a file with Termine was read
RESTORED = "outbox:restored"

#: ``sending``: a process has it. ``shadow``: it would have gone. ``unsure``: nobody knows, and it is not sent again.
#: ``left``: not on the roster any more. ``switched_off``: by the station or the member. ``expired``: too late
State = Literal[
    "waiting", "sending", "sent", "shadow", "unsure", "no_phone", "switched_off", "left", "failed", "expired"
]
_ENDS: dict[str, State] = {
    rules.SENT: "sent",
    rules.WOULD_RING: "shadow",
    rules.UNSURE: "unsure",
    rules.NO_PHONE: "no_phone",
    rules.SWITCHED_OFF: "switched_off",
    rules.NOT_ON_LIST: "left",
    rules.FAILED: "failed",
    rules.TIMEOUT: "waiting",
}


@dataclass(frozen=True)
class Words:
    title: str
    text: str
    #: ``Outbox.before``
    before: dict[str, Any] = field(default_factory=dict)


async def add(
    db: AsyncSession,
    key: str,
    said: Mapping[UUID, Words],
    *,
    page: Literal["messages", "events"],
    until: datetime,
    due: datetime | None = None,
) -> None:
    """Tell each of these people their words, once for this ``key``, from ``due`` to ``until``. The caller commits."""
    if settings.push_mode == "off" or not said:
        return
    now = datetime.now(UTC)
    there = await db.scalars(select(Person.id).where(Person.id.in_(said), Person.is_active.is_(True)))
    rows = [
        {
            "key": key,
            "person_id": person_id,
            "title": said[person_id].title,
            "text": said[person_id].text,
            "before": said[person_id].before,
            "page": page,
            "created_at": now,
            "due_at": due or now,
            "until": until,
            "state": "waiting",
            "changed_at": now,
        }
        for person_id in sorted(there)
    ]
    if rows:
        await db.execute(insert(Outbox).on_conflict_do_nothing(), rows)


async def states(db: AsyncSession, key: str) -> dict[UUID, State]:
    """What became of it, by person."""
    rows = await db.execute(select(Outbox.person_id, Outbox.state).where(Outbox.key == key))
    return {person_id: cast("State", state) for person_id, state in rows}


def _end(state: State, now: datetime) -> dict[str, Any]:
    return {"state": state, "changed_at": now, "title": "", "text": "", "before": {}}


async def _claim(db: AsyncSession) -> list[Outbox]:
    """The next lot, which this process sends now. None while an alarm waits for a phone."""
    now = datetime.now(UTC)
    alarm = select(SendPush.id).where(
        SendPush.at > now - timedelta(seconds=rules.TTL_S),
        SendPush.outcome == rules.PENDING,
        SendPush.kind != rules.MESSAGE,
    )
    if await db.scalar(alarm.limit(1)):
        return []
    late = update(Outbox).where(Outbox.state == "waiting", Outbox.until <= now)
    lost = update(Outbox).where(Outbox.state == "sending", Outbox.changed_at < now - GONE)
    for stmt in (late.values(_end("expired", now)), lost.values(_end("unsure", now))):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
    due = select(Outbox).where(Outbox.state == "waiting", Outbox.due_at <= now).order_by(Outbox.id).limit(LOT)
    rows = list(await db.scalars(due.with_for_update(skip_locked=True)))
    for row in rows:
        row.state, row.changed_at = "sending", now
    return rows


async def _send(sender: Sender, rows: Collection[Outbox]) -> None:
    begun: set[int] = set()
    tasks = {
        row.id: asyncio.create_task(
            sender.send_message(
                str(row.person_id),
                row.key,
                {"title": row.title, "text": row.text, "page": row.page},
                row.created_at.timestamp(),
                row.until.timestamp(),
                partial(begun.add, row.id),
            )
        )
        for row in rows
    }
    try:
        await asyncio.wait(tasks.values())
    except asyncio.CancelledError:
        with suppress(asyncio.CancelledError):
            await asyncio.wait(tasks.values(), timeout=SHUTDOWN_S)
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        await _keep(tasks, begun)
        raise
    await _keep(tasks, begun)


async def _keep(tasks: Mapping[int, "asyncio.Task[str]"], begun: Collection[int]) -> None:
    """What became of each row. One that this process did not begin waits for the next try."""
    now = datetime.now(UTC)
    of: dict[State, list[int]] = {}
    for row_id, task in tasks.items():
        if task.cancelled() or task.exception():
            state: State = "unsure" if row_id in begun else "waiting"
        else:
            state = _ENDS[task.result()]
        of.setdefault(state, []).append(row_id)
    stopped = any(task.cancelled() for task in tasks.values())
    async with sessions.begin() as db:
        for state, ids in of.items():
            again = {"state": state, "changed_at": now, "due_at": now if stopped else now + AGAIN}
            stmt = update(Outbox).where(Outbox.id.in_(ids)).values(again if state == "waiting" else _end(state, now))
            await execute_dml(db, stmt.execution_options(synchronize_session=False))
    logger.info("Quiet pushes: %s", ", ".join(f"{len(ids)} {state}" for state, ids in of.items()))


async def tick(sender: Sender) -> None:
    """Send what is due, in lots."""
    while True:
        async with sessions.begin() as db:
            rows = await _claim(db)
        if not rows:
            return
        await _send(sender, rows)


async def run(sender: Sender) -> None:
    while True:
        try:
            await tick(sender)
        except Exception as e:  # noqa: BLE001 – the text of an error can quote a row
            logger.error("Quiet pushes failed: %s", type(e).__name__)
        await asyncio.sleep(TICK_S)


async def restored(db: AsyncSession) -> DoorState | None:
    """The mark of a database that was a copy: what the lost server told after the copy is not in it."""
    return await db.get(DoorState, RESTORED, populate_existing=True)


async def prune(db: AsyncSession) -> None:
    """Delete rows past ``KEEP``. The caller commits."""
    old = delete(Outbox).where(Outbox.created_at < datetime.now(UTC) - KEEP)
    await execute_dml(db, old.execution_options(synchronize_session=False))
