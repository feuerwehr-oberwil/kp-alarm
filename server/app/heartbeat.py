"""The dead-man ping: a GET each minute to an address outside, which raises the alarm when the pings stop.

A server cannot report its own end, so silence is the signal. A ping says «an alarm would go out»: it needs the loop
of sending, a database that takes a write, and in live mode a valid sign-in at Google. With ``PUSH_MODE=off`` there is
no ping either: a mode that got lost is a fault like the others."""

import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError

from . import doors, ringing
from .db import sessions
from .settings import settings

logger = logging.getLogger(__name__)

#: its row in ``door_states``
DOOR = "heartbeat"
LIMIT_S = 3

_held = ""


async def _hindered() -> str:
    """Why no ping goes out now; "" when all is well."""
    if settings.push_mode == "off":
        return "sending is off"
    if why := ringing.sender().hindered():
        return why
    try:
        # A write: a database that is full or read-only still answers a question.
        async with asyncio.timeout(LIMIT_S), sessions.begin() as db:
            await doors.came(db, DOOR, detail={})
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        return f"the database takes no write: {type(e).__name__}"
    return ""


async def ping(client: httpx.AsyncClient | None = None) -> bool:
    """Whether the ping went out. ⚠️ The address is a secret: whoever has it can keep the watch quiet."""
    global _held
    url = settings.heartbeat_url.get_secret_value()
    if not url:
        return False
    if why := await _hindered():
        if why != _held:
            logger.error("No heartbeat: %s", why)
        _held = why
        return False
    if _held:
        logger.info("Heartbeat again")
    _held = ""
    try:
        async with client or httpx.AsyncClient(timeout=10) as http:
            answer = await http.get(url)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        logger.warning("Heartbeat not sent: %s", type(e).__name__)
        return False
    if not answer.is_success:
        logger.warning("Heartbeat not taken: HTTP %d", answer.status_code)
    return answer.is_success
