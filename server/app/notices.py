"""Telling something that lasts, once and again after a while, whichever process does it and whatever fails. Each
telling is a row with a reference, written before it goes out: a further try has the same one. When what it is about
is over, the next time is a new one."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from .db import execute_dml
from .models import Notice

#: Another process may still be at it for so long.
BUSY = timedelta(minutes=30)
#: Names the lock of the claims in Postgres.
LOCK = 0x4B50464A


async def lock(db: AsyncSession) -> None:
    """One process at a time looks what is to be told, until its next commit."""
    await db.execute(text("select pg_advisory_xact_lock(:lock)"), {"lock": LOCK})


async def claim(db: AsyncSession, key: str, again: timedelta) -> str | None:
    """The reference to tell this with, or None: it was told less than ``again`` ago, or somebody is at it. ⚠️ The
    caller holds the ``lock``, commits before the telling, and says ``done`` after it."""
    now = datetime.now(UTC)
    lasts = select(Notice).where(Notice.key == key, Notice.ended_at.is_(None))
    last = await db.scalar(lasts.order_by(Notice.tried_at.desc()).limit(1).execution_options(populate_existing=True))
    if last and (last.tried_at >= now - BUSY if last.sent_at is None else last.sent_at >= now - again):
        return None
    if last is None or last.sent_at:
        last = Notice(ref=f"{key.partition(':')[0]}:{uuid.uuid4().hex}", key=key)
        db.add(last)
    last.tried_at = now
    await db.flush()
    return last.ref


async def over(db: AsyncSession, about: str, lasts: Collection[str]) -> None:
    """All of ``about`` (the first part of the keys) is over, but for the keys ``lasts``."""
    stmt = update(Notice).where(Notice.key.startswith(f"{about}:"), Notice.key.not_in(lasts), Notice.ended_at.is_(None))
    await execute_dml(db, stmt.values(ended_at=datetime.now(UTC)).execution_options(synchronize_session=False))


async def done(db: AsyncSession, refs: Collection[str]) -> None:
    stmt = update(Notice).where(Notice.ref.in_(refs)).values(sent_at=datetime.now(UTC))
    await execute_dml(db, stmt.execution_options(synchronize_session=False))
