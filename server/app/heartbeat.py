"""The dead-man ping: a GET each minute to an address outside, which raises the alarm when the pings stop.

A server cannot report its own end, so silence is the signal. A ping says that the loop of sending runs and the
database takes a write; in live mode also that Google signs us in and somebody has a phone that rings. Whether Google
takes a push shows only when one is sent. ``PUSH_MODE=off``, and ``shadow`` after the trial, get no ping: a mode that
got lost is a fault like the others."""

import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError

from . import doors, ringing
from .clock import every_minute
from .db import sessions
from .sending.sender import Hindrance
from .settings import settings

logger = logging.getLogger(__name__)

#: its row in ``door_states``
DOOR = "heartbeat"
LIMIT_S = 3
#: for the whole request, however slowly the monitor answers
PING_LIMIT_S = 10
#: How long a server that starts has to read its phones before the first ping.
START_S = 60

#: for the log
WHY: dict[Hindrance, str] = {
    "old_list": "the phones were not read lately",
    "not_stored": "an alarm is not stored",
    "no_sign_in": "Google does not sign us in",
    "no_phone": "nobody has a phone that rings",
}

_held = ""


async def _hindered() -> str:
    """Why no ping goes out now; "" when all is well."""
    if settings.push_mode == "off":
        return "sending is off"
    if settings.push_mode == "shadow" and not settings.trial:
        return "the trial is over, and sending only records"
    if why := ringing.sender().hindered():
        return WHY[why]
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
        # The status is the answer: nobody reads the rest.
        async with (
            asyncio.timeout(PING_LIMIT_S),
            client or httpx.AsyncClient() as http,
            http.stream("GET", url) as answer,
        ):
            pass
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as e:
        logger.warning("Heartbeat not sent: %s", type(e).__name__)
        return False
    if not answer.is_success:
        logger.warning("Heartbeat not taken: HTTP %d", answer.status_code)
    return answer.is_success


async def run() -> None:
    """The first ping goes out as soon as the server is ready: during a deploy the old one stops soon after."""
    for _ in range(START_S):
        if settings.push_mode == "off" or not ringing.sender().hindered():
            break
        await asyncio.sleep(1)
    await every_minute(ping)
