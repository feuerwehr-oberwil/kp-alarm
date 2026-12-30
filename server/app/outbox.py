"""Quiet pushes that must not get lost: a Mitteilung, the reminder of a Termin, and what changed about one.

Each is a row per person, written in the transaction of what it tells, so there is none without the other. quiet.py
sends them. Nobody gets one twice.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .db import execute_dml
from .models import DoorState, Outbox, Person
from .settings import settings

KEEP = timedelta(days=400)
#: The row in ``door_states`` that restore.py leaves: when, and ``agenda`` until a file with Termine was read
RESTORED = "outbox:restored"

#: ``sending``: a process has it. ``shadow``: it would have gone. ``unsure``: nobody knows, and it is not sent again.
#: ``left``: not on the roster any more. ``switched_off``: by the station or the member. ``expired``: too late, or not
#: true any more
State = Literal[
    "waiting", "sending", "sent", "shadow", "unsure", "no_phone", "switched_off", "left", "failed", "expired"
]


@dataclass(frozen=True)
class Words:
    """What one person hears. For a Termin only ``before``: the words are made when it is sent."""

    title: str = ""
    text: str = ""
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


async def restored(db: AsyncSession) -> DoorState | None:
    """The mark of a database that was a copy: what the lost server told after the copy is not in it."""
    return await db.get(DoorState, RESTORED, populate_existing=True)


async def prune(db: AsyncSession) -> None:
    """Delete rows past ``KEEP``. The caller commits."""
    old = delete(Outbox).where(Outbox.created_at < datetime.now(UTC) - KEEP)
    await execute_dml(db, old.execution_options(synchronize_session=False))
