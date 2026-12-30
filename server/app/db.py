"""The database: engine, sessions, and the base of the models."""

from collections.abc import AsyncGenerator, Callable
from typing import Annotated, Any, cast

import anyio
from fastapi import Depends
from sqlalchemy import Delete, Insert, Update, event
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .settings import settings

# hide_parameters: an error must never print a push token or a key
engine = create_async_engine(settings.database_url, hide_parameters=True, pool_pre_ping=True, pool_recycle=1800)
sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


async def execute_dml(db: AsyncSession, stmt: Delete | Update | Insert) -> CursorResult[Any]:
    """`db.execute()` for what writes, typed so that `.rowcount` is visible."""
    return cast("CursorResult[Any]", await db.execute(stmt))


async def _request_session() -> AsyncGenerator[AsyncSession]:
    async with sessions() as session:
        try:
            yield session
        except BaseException:
            # shielded, so that a cancelled request still rolls back; bounded, so that a dead database cannot hold it
            with anyio.move_on_after(10, shield=True):
                await session.rollback()
            raise
        await session.commit()


#: One transaction per request. ⚠️ `scope="function"`: it commits before the answer goes out, so a phone that
#: got a 200 can rely on it.
Db = Annotated[AsyncSession, Depends(_request_session, scope="function")]


def after_commit(db: AsyncSession, do: Callable[[], None]) -> None:
    """Run ``do`` once this request's transaction is stored; never when it is rolled back."""
    event.listen(db.sync_session, "after_commit", lambda _session: do(), once=True)
