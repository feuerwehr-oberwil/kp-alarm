"""What runs by the clock: the station's files, and what is too old."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from .admin import auth as admin_auth
from .crew import alarms, availability, messages, people
from .db import sessions
from .sending import store
from .station import files, index

logger = logging.getLogger(__name__)

TICK_S = 60
#: old rows go at every so many ticks
CLEAN_EVERY = 60

CLEAN: tuple[Callable[[AsyncSession], Awaitable[None]], ...] = (
    people.clean_up,
    admin_auth.clean_up,
    alarms.prune,
    messages.prune,
    availability.prune,
    store.prune,
)


async def _files(db: AsyncSession) -> None:
    if index.configured() and await files.due(db):
        await files.run(db)


async def tick(number: int) -> None:
    """One failed job stops no other. Two processes at once do the same twice, which harms nothing."""
    for job in (_files, *(CLEAN if number % CLEAN_EVERY == 0 else ())):
        try:
            async with sessions() as db:
                await job(db)
                await db.commit()
        except Exception as e:  # noqa: BLE001 – the text of an error can quote a row
            logger.error("%s.%s failed: %s", job.__module__, job.__name__, type(e).__name__)


async def run() -> None:
    number = 0
    while True:
        await tick(number)
        number += 1
        await asyncio.sleep(TICK_S)
