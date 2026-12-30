"""Telling something once, whichever process does it and whatever fails: a claim is written before the telling, and
each further try has the same reference."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, or_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .db import execute_dml
from .models import Notice

#: Another process may still be at it for so long.
BUSY = timedelta(minutes=30)
#: What nobody tried for so long was over in between: this is a new one.
FORGOTTEN = timedelta(days=2)


async def claim(db: AsyncSession, key: str, again: timedelta) -> str | None:
    """The reference to tell this with, or None: it was told less than ``again`` ago, or somebody is at it. ⚠️ The
    caller commits before the telling, and says ``done`` after it."""
    now = datetime.now(UTC)
    new = insert(Notice).values(key=key, ref=f"{key}:{uuid.uuid4().hex[:8]}", tried_at=now)
    waits = and_(Notice.sent_at.is_(None), Notice.tried_at >= now - FORGOTTEN)
    stmt = new.on_conflict_do_update(
        index_elements=[Notice.key],
        set_={"ref": case((waits, Notice.ref), else_=new.excluded.ref), "tried_at": now, "sent_at": None},
        where=or_(and_(Notice.sent_at.is_(None), Notice.tried_at < now - BUSY), Notice.sent_at < now - again),
    )
    return await db.scalar(stmt.returning(Notice.ref))


async def done(db: AsyncSession, refs: Collection[str]) -> None:
    stmt = update(Notice).where(Notice.ref.in_(refs)).values(sent_at=datetime.now(UTC))
    await execute_dml(db, stmt.execution_options(synchronize_session=False))
