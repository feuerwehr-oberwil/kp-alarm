"""What runs by the clock: the station's files, the watch over the phones, and what is too old."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from . import doors, ringing
from .admin import auth as admin_auth
from .crew import alarms, availability, messages, people, watch
from .db import sessions
from .models import DoorState
from .sending import store
from .settings import settings
from .station import files, index

logger = logging.getLogger(__name__)

TICK_S = 60
#: what need not run with each tick, does so at every so many
HOURLY = 60

EACH_HOUR: tuple[Callable[[AsyncSession], Awaitable[None]], ...] = (
    people.clean_up,
    admin_auth.clean_up,
    alarms.prune,
    messages.prune,
    availability.prune,
    store.prune,
    watch.tell_members,
    watch.tell_admins,
)


async def _files(db: AsyncSession) -> None:
    if index.configured() and await files.due(db):
        await files.run(db)


#: when the notice about the station's files goes out again
NOTICE_AGAIN = timedelta(days=7)
#: Files that cannot be read once are read again in an hour. A day of it is a fault.
UNREADABLE_FOR = timedelta(days=1)
#: that notice among the ``door_states``
FILES_NOTICE = "people:notice"
SAY: dict[files.Weak, str] = {
    "refused": "eine Datei ist nicht brauchbar. Es gilt weiter die alte.",
    "held": "eine Datei wartet auf die Freigabe durch einen Admin. Bis dahin gilt die alte.",
    "unreadable": "die Dateien sind seit einem Tag nicht lesbar. Es gelten die alten.",
    "too_old": "die Dateien werden nicht mehr erneuert.",
    "conflicts": "Einträge der Personalliste sind unklar. Ein Admin muss entscheiden, wer sie sind.",
}


async def _files_notice(db: AsyncSession) -> None:
    """Tell IT once when the station's files need a person, and again after ``NOTICE_AGAIN``. No name, no number."""
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    last = await db.get(DoorState, FILES_NOTICE, populate_existing=True)
    what = files.weak(door.detail) if door and index.configured() else None
    if what is None:
        if last:
            await db.delete(last)
        return
    now = datetime.now(UTC)
    told: dict[str, str] = last.detail if last and last.detail["what"] == what else {}
    since = datetime.fromisoformat(told.get("since", now.isoformat()))
    before = told.get("told_at")
    lasts = what != "unreadable" or now - since >= UNREADABLE_FOR
    if lasts and (before is None or now - datetime.fromisoformat(before) >= NOTICE_AGAIN):
        await db.commit()  # no transaction waits for the channel
        logger.warning("Notice about the station's files: %s", what)
        if await ringing.ThisStation().tell(f"Stationsdateien: {SAY[what]} {settings.public_url}/admin"):
            before = now.isoformat()
    detail = {"what": what, "since": since.isoformat(), **({"told_at": before} if before else {})}
    if last is None or detail != last.detail:
        await doors.came(db, FILES_NOTICE, detail=detail)


async def tick(number: int) -> None:
    """One failed job stops no other. Two processes at once do the same twice, which harms nothing."""
    for job in (_files, _files_notice, watch.ask, *(EACH_HOUR if number % HOURLY == 0 else ())):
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
