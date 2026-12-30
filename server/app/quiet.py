"""The loop that sends the quiet pushes of outbox.py, beside the alarms and never in their way: a few at a time, over
connections of its own, and none while an alarm is on its way to a phone.

⚠️ Nobody gets one twice. A row is marked before Google is asked and is not sent again when nobody knows what became of
it: a process that is killed at that moment loses the ``LOT`` it was sending. What it had not begun stays for the next one.

Right before each push the database says whether it still holds: for this person, this phone and this Termin.
"""

import asyncio
import logging
from collections.abc import Collection, Mapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .crew import agenda, devices, people
from .db import execute_dml, sessions
from .models import Device, Outbox, Person
from .outbox import State, Words
from .ringing import as_device
from .sending import rules
from .sending.sender import Sender
from .sending.tables import SendPush
from .station import changes, files

logger = logging.getLogger(__name__)

TICK_S = 5
#: So many people at a time, each with one push at a time. Between two lots the loop looks for alarms.
LOT = 4
#: until a push that Google did not take is tried again
AGAIN = timedelta(minutes=1)
#: A process that has a row for longer is gone.
GONE = timedelta(minutes=5)
#: What the end of the server gives the pushes on their way, and then the last write.
SHUTDOWN_S = 2
_ENDS: dict[str, State] = {
    rules.SENT: "sent",
    rules.WOULD_RING: "shadow",
    rules.UNSURE: "unsure",
    rules.TIMEOUT: "waiting",
}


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


async def _phones(db: AsyncSession, person_id: UUID) -> list[Device] | State:
    """The phones of this person that may get a push now, or why there is none."""
    person = await db.get(Person, person_id)
    if person is None or not person.is_active:
        return "left"
    if not person.rings:
        return "switched_off"
    theirs = await db.scalars(people.live_phones().where(Device.person_id == person_id))
    if not (able := [d for d in theirs if d.push_token]):
        return "no_phone"
    return [d for d in able if not d.muted] or "switched_off"


async def _words(db: AsyncSession, row: Outbox, now: datetime) -> Words | None:
    """What it says now; None when it is too late or not true any more."""
    if now >= row.until:
        return None
    if row.page == "messages":
        return Words(row.title, row.text)
    if (file := await files.stored(db, "agenda")) is None:
        return None
    kind, _, uid = row.key.partition(":")
    if kind == "reminder":
        return agenda.reminder(file, uid, row.person_id, now)
    return changes.words(row.before, file.doc, file.people, row.person_id, now)


async def _tell(sender: Sender, client: httpx.AsyncClient, row: Outbox, begun: set[int]) -> State:
    """One row to its end. Its phones one after the other."""
    async with sessions() as db:
        phones = await _phones(db, row.person_id)
    if isinstance(phones, str):
        return phones

    async def push(device_id: str) -> State:
        why: State = "failed"

        async def look() -> tuple[rules.Device, dict[str, Any]] | None:
            nonlocal why
            async with sessions() as db:
                now = await _phones(db, row.person_id)
                words = await _words(db, row, datetime.now(UTC))
            if isinstance(now, str) or words is None:
                why = now if isinstance(now, str) else "expired"
                return None
            if (phone := next((d for d in now if d.id == device_id), None)) is None:
                return None
            begun.add(row.id)
            return as_device(phone), {"title": words.title, "text": words.text, "page": row.page}

        at, until = row.created_at.timestamp(), row.until.timestamp()
        outcome, asked = await sender.send_quiet(client, row.key, at, until, look)
        if outcome == rules.DEAD_TOKEN and asked:
            async with sessions.begin() as db:
                await devices.forget_token(db, asked.device_id, asked.push_token)
        return _ENDS.get(outcome, why)

    ends = [await push(d.id) for d in phones]
    order: tuple[State, ...] = ("sent", "unsure", "shadow", "waiting")
    return next((state for state in order if state in ends), ends[0])


async def _send(sender: Sender, client: httpx.AsyncClient, rows: Collection[Outbox]) -> None:
    begun: set[int] = set()
    tasks = {row.id: asyncio.create_task(_tell(sender, client, row, begun)) for row in rows}
    try:
        await asyncio.wait(tasks.values())
    except asyncio.CancelledError:
        with suppress(asyncio.CancelledError):
            await asyncio.wait(tasks.values(), timeout=SHUTDOWN_S)
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        try:
            async with asyncio.timeout(SHUTDOWN_S):
                await _keep(tasks, begun)
        except Exception as e:  # noqa: BLE001 – the next process ends them as ``unsure``
            logger.error("Quiet pushes not stored: %s", type(e).__name__)
        raise
    await _keep(tasks, begun)


async def _keep(tasks: Mapping[int, "asyncio.Task[State]"], begun: Collection[int]) -> None:
    """What became of each row. One that this process did not begin waits for the next try."""
    now = datetime.now(UTC)
    of: dict[State, list[int]] = {}
    for row_id, task in tasks.items():
        if task.cancelled() or task.exception():
            state: State = "unsure" if row_id in begun else "waiting"
        else:
            state = task.result()
        of.setdefault(state, []).append(row_id)
    stopped = any(task.cancelled() for task in tasks.values())
    async with sessions.begin() as db:
        for state, ids in of.items():
            again = {"state": state, "changed_at": now, "due_at": now if stopped else now + AGAIN}
            stmt = update(Outbox).where(Outbox.id.in_(ids)).values(again if state == "waiting" else _end(state, now))
            await execute_dml(db, stmt.execution_options(synchronize_session=False))
    logger.info("Quiet pushes: %s", ", ".join(f"{len(ids)} {state}" for state, ids in of.items()))


async def tick(sender: Sender, client: httpx.AsyncClient) -> None:
    """Send what is due, in lots."""
    while True:
        async with sessions.begin() as db:
            rows = await _claim(db)
        if not rows:
            return
        await _send(sender, client, rows)


async def run(sender: Sender) -> None:
    async with httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3)) as client:
        while True:
            try:
                await tick(sender, client)
            except Exception as e:  # noqa: BLE001 – the text of an error can quote a row
                logger.error("Quiet pushes failed: %s", type(e).__name__)
            await asyncio.sleep(TICK_S)
