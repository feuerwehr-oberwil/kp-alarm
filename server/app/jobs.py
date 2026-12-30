"""What runs by the clock: the station's files, the watch over the phones, and what is too old."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from . import doors, notices, ringing
from .admin import auth as admin_auth
from .crew import alarms, availability, messages, people, watch
from .db import sessions
from .models import DoorState, Notice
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
#: that notice, and since when among the ``door_states``
FILES_NOTICE = "people:notice"
SAY: dict[files.Weak, str] = {
    "refused": "eine Datei ist nicht brauchbar. Es gilt weiter die alte.",
    "held": "eine Datei wartet auf die Freigabe durch einen Admin. Bis dahin gilt die alte.",
    "missing": "die Personalliste oder die Gruppen fehlen in der Ablage. Es gelten die alten.",
    "unreadable": "die Dateien sind seit einem Tag nicht lesbar. Es gelten die alten.",
    "too_old": "die Dateien werden nicht mehr erneuert.",
    "conflicts": "Einträge der Personalliste sind unklar. Ein Admin muss entscheiden, wer sie sind.",
}


async def _files_notice(db: AsyncSession) -> None:
    """Tell IT once when the station's files need a person, and again after ``NOTICE_AGAIN``. No name, no number."""
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    last = await db.get(DoorState, FILES_NOTICE, populate_existing=True)
    what = files.weak(door.detail) if door and index.configured() else None
    if last and what != last.detail["what"]:
        # the next one is a new one
        await db.delete(last)
        await db.flush()
        await db.execute(delete(Notice).where(Notice.key == FILES_NOTICE))
        last = None
    if what is None:
        return
    now = datetime.now(UTC)
    if last is None:
        await doors.came(db, FILES_NOTICE, detail={"what": what, "since": now.isoformat()})
    since = datetime.fromisoformat(last.detail["since"]) if last else now
    if what == "unreadable" and now - since < UNREADABLE_FOR:
        return
    ref = await notices.claim(db, FILES_NOTICE, NOTICE_AGAIN)
    await db.commit()  # the claim is stored before, and no transaction waits for the channel
    if ref is None:
        return
    logger.warning("Notice about the station's files: %s", what)
    if await ringing.ThisStation().tell(f"Stationsdateien: {SAY[what]} {settings.public_url}/admin"):
        await notices.done(db, [ref])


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
