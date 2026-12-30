"""A job that runs each minute, in a task of its own: a slow one holds up nothing else."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

TICK_S = 60


async def every_minute(job: Callable[[], Awaitable[object]]) -> None:
    """Now, and then on the minute, however long a run takes. A run that takes longer is followed by one more."""
    clock = asyncio.get_running_loop()
    due = clock.time()
    while True:
        try:
            await job()
        except Exception as e:  # noqa: BLE001 – the text of an error can quote a row or an address
            logger.error("%s failed: %s", job.__module__, type(e).__name__)
        due = max(due + TICK_S, clock.time())
        await asyncio.sleep(due - clock.time())
