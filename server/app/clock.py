"""A job that runs each minute, in a task of its own: a slow one holds up nothing else. The first time after a
minute: a server that just started has read nothing yet."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

TICK_S = 60


async def every_minute(job: Callable[[], Awaitable[object]]) -> None:
    while True:
        await asyncio.sleep(TICK_S)
        try:
            await job()
        except Exception as e:  # noqa: BLE001 – the text of an error can quote a row or an address
            logger.error("%s failed: %s", job.__module__, type(e).__name__)
