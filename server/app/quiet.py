"""The loop that sends the quiet pushes of outbox.py, beside the alarms and never in their way: a few at a time, and none
while an alarm is on its way to a phone.

⚠️ It shares nothing that changes with the alarms: its sign-in at Google, its connections and its places at the database
are its own, and it writes nothing about a phone. A token that Google does not know any more is for the alarms and the
checks of the phones.

⚠️ Nobody gets one twice. One process at a time sends (``LOCK``). A row is marked before Google is asked, and is not sent
again when nobody knows what became of it. What Google surely did not take waits for the next try.
"""

import asyncio
import logging
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .crew import agenda, people
from .db import connect, execute_dml
from .models import Device, Outbox, Person, Snapshot
from .outbox import State, Words
from .ringing import as_device
from .sending import rules
from .sending.fcm import Fcm
from .sending.tables import SendPush
from .settings import settings
from .station import changes, files

logger = logging.getLogger(__name__)

#: Whose it is sends. Nobody waits for it, and nothing else takes it.
LOCK = 0x4B504F42
TICK_S = 5
#: So many people at a time. Between two lots the loop looks for alarms.
LOT = 4
#: until a push that Google did not take is tried again
AGAIN = timedelta(minutes=1)
#: One push takes no longer.
PUSH_LIMIT_S = 10
#: What the end of the server gives the pushes on their way.
SHUTDOWN_S = 2

Sessions = async_sessionmaker[AsyncSession]


async def _tidy(db: AsyncSession) -> None:
    """What is too late, and what a process left that is gone: this one has the lock."""
    now = datetime.now(UTC)
    late = update(Outbox).where(Outbox.state == "waiting", Outbox.until <= now)
    lost = update(Outbox).where(Outbox.state == "sending")
    for stmt in (late.values(_ended("expired")), lost.values(_ended("unsure"))):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))


def _ended(state: State) -> dict[str, Any]:
    return {"state": state, "title": "", "text": "", "before": {}}


async def _due(db: AsyncSession, after: int) -> list[Outbox]:
    """The next lot, with nobody in it twice. None while an alarm waits for a phone."""
    now = datetime.now(UTC)
    alarm = select(SendPush.id).where(
        SendPush.at > now - timedelta(seconds=rules.TTL_S),
        SendPush.outcome == rules.PENDING,
        SendPush.kind != rules.MESSAGE,
    )
    if await db.scalar(alarm.limit(1)):
        return []
    due = select(Outbox).where(Outbox.id > after, Outbox.state == "waiting", Outbox.due_at <= now)
    lot: list[Outbox] = []
    for row in await db.scalars(due.order_by(Outbox.id).limit(LOT)):
        if any(row.person_id == other.person_id for other in lot):
            break
        lot.append(row)
    return lot


async def _claim(sessions: Sessions, due: Outbox) -> tuple[Outbox, Snapshot | None] | None:
    """Mark the row, and the agenda it goes by. Every change that waits for this person becomes part of it. None when it
    is gone: a new file put another one in its place."""
    async with sessions.begin() as db:
        # The agenda and the rows of one moment, or a change could be told twice, or never.
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        file = await files.stored(db, "agenda") if due.page == "events" else None
        mine = Outbox.id == due.id
        if due.key.startswith("changes:"):
            mine = (Outbox.person_id == due.person_id) & Outbox.key.startswith("changes:")
        waiting = select(Outbox).where(mine, Outbox.state == "waiting").order_by(Outbox.id)
        rows = {row.id: row for row in await db.scalars(waiting.with_for_update(skip_locked=True))}
        if (row := rows.pop(due.id, None)) is None:
            return None
        for other in rows.values():
            row.before = {**other.before, **row.before} if other.id > row.id else {**row.before, **other.before}
            row.until = max(row.until, other.until)
            await db.delete(other)
        row.state = "sending"
    return row, file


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


def _words(row: Outbox, file: Snapshot | None, now: datetime) -> Words | None:
    """What it says now; None when it is too late or not true any more."""
    if now >= row.until:
        return None
    if row.page == "messages":
        return Words(row.title, row.text)
    if file is None:
        return None
    kind, _, uid = row.key.partition(":")
    if kind == "reminder":
        return agenda.reminder(file, uid, row.person_id, now)
    return changes.words(row.before, file.doc, file.people, row.person_id, now)


async def _push(fcm: Fcm, row: Outbox, words: Words, phone: Device, now: datetime) -> State:
    said = {"title": words.title, "text": words.text, "page": row.page}
    content = {"address": "", "lat": None, "lng": None, "group": "", **said}
    device, at = as_device(phone), int(row.created_at.timestamp())
    data = rules.payload(device, rules.dispatch_id(row.key), at, rules.MESSAGE, at, content)
    try:
        async with asyncio.timeout(PUSH_LIMIT_S):
            return await fcm.once(rules.fcm_message(device, data, row.until.timestamp(), now.timestamp()))
    except Exception as e:  # noqa: BLE001 – one phone stops no other
        logger.error("Quiet push failed: %s", type(e).__name__)
        return "unsure"


async def _tell(sessions: Sessions, fcm: Fcm | None, due: Outbox) -> State | None:
    """One row to its end, and what became of it. ⚠️ Nothing slow stands between the last look and the push."""
    state: State = "waiting"
    try:
        if fcm:
            await fcm.warm(left_s=60)
        if (claimed := await _claim(sessions, due)) is None:
            return None
        row, file = claimed
        async with sessions() as db:
            phones = await _phones(db, row.person_id)
        now = datetime.now(UTC)
        if isinstance(phones, str):
            state = phones
        elif (words := _words(row, file, now)) is None:
            state = "expired"
        elif fcm is None:
            state = "shadow"
        else:
            ends = await asyncio.gather(*(_push(fcm, row, words, phone, now) for phone in phones))
            order: tuple[State, ...] = ("sent", "unsure", "waiting", "failed")
            state = min(ends, key=order.index)
    except Exception as e:  # noqa: BLE001 – the text of an error can quote a row. No phone was asked yet
        logger.error("Quiet push not sent: %s", type(e).__name__)
    await _keep(sessions, due.id, state)
    return state


async def _keep(sessions: Sessions, row_id: int, state: State) -> None:
    """Without it the row ends as ``unsure``."""
    values = {"state": state, "due_at": datetime.now(UTC) + AGAIN} if state == "waiting" else _ended(state)
    async with sessions.begin() as db:
        open_ = update(Outbox).where(Outbox.id == row_id, Outbox.state.in_(("waiting", "sending")))
        await execute_dml(db, open_.values(values).execution_options(synchronize_session=False))


async def tick(sessions: Sessions, fcm: Fcm | None) -> None:
    """Send what is due, unless another process does. Without ``fcm`` (a trial) no phone gets any."""
    async with sessions.begin() as lock:
        if not await lock.scalar(text("select pg_try_advisory_xact_lock(:lock)"), {"lock": LOCK}):
            return
        async with sessions.begin() as db:
            await _tidy(db)
        after = 0
        while True:
            async with sessions() as db:
                rows = await _due(db, after)
            if not rows:
                return
            after = rows[-1].id
            lot = asyncio.gather(*(_tell(sessions, fcm, row) for row in rows), return_exceptions=True)
            try:
                states = await asyncio.shield(lot)
            except asyncio.CancelledError:
                with suppress(TimeoutError):
                    await asyncio.wait_for(lot, SHUTDOWN_S)
                raise
            logger.info("Quiet pushes: %s", ", ".join(s if isinstance(s, str) else type(s).__name__ for s in states))


async def run() -> None:
    engine = connect(pool_size=LOT + 1, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3)) as client:
            account = settings.fcm_service_account.get_secret_value()
            fcm = Fcm(account, client) if settings.push_mode == "live" else None
            while True:
                try:
                    await tick(sessions, fcm)
                except Exception as e:  # noqa: BLE001 – the text of an error can quote a row
                    logger.error("Quiet pushes failed: %s", type(e).__name__)
                await asyncio.sleep(TICK_S)
    finally:
        await engine.dispose()
