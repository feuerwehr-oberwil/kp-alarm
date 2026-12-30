"""What the members hear of a new file with Termine: one that is soon and was cancelled or moved. Also the words for it
and for the reminder (crew/agenda.py).

⚠️ Cancelled is only what the file says is cancelled. A Termin that is missing in it tells nobody anything, so an empty
or broken file never reads as «everything is cancelled».
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import outbox
from ..db import execute_dml
from ..models import Outbox, Snapshot
from ..settings import settings

SOON = timedelta(days=7)
#: Hours of the station in which a change is told. One of the night waits for the morning, unless the Termin is before.
DAY = range(7, 21)
_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

Event = dict[str, Any]


def local(at: datetime) -> datetime:
    """By the clock of the station."""
    return at.astimezone(ZoneInfo(settings.time_zone))


def start_of(event: Event) -> datetime:
    return local(datetime.fromisoformat(event["start"]))


def when_and_where(event: Event) -> str:
    start = start_of(event)
    parts = [f"{_WEEKDAYS[start.weekday()]} {start:%d.%m.}", "" if event["all_day"] else f"{start:%H:%M} Uhr"]
    return ", ".join(filter(None, (*parts, event["place"].strip())))


def _known(event: Event) -> Event:
    return {k: event[k] for k in ("title", "start", "all_day", "place")}


def _when(event: Event) -> tuple[bool, Any]:
    start = start_of(event)
    return event["all_day"], start.date() if event["all_day"] else start


def _place(event: Event) -> str:
    return " ".join(event["place"].split()).casefold()


def _change(old: Event, new: Event, now: datetime) -> tuple[str, str] | None:
    """What somebody who knows ``old`` has to hear, as title and text. A place that is new or left out is no move."""
    was, is_ = start_of(old), start_of(new)
    if was <= now:
        return None
    if new["cancelled"]:
        return (f"Abgesagt: {old['title']}", when_and_where(old)) if was <= now + SOON else None
    other_place = _place(old) and _place(new) and _place(old) != _place(new)
    if _when(old) == _when(new) and not other_place:
        return None
    if is_ <= now or min(was, is_) > now + SOON:
        return None
    return f"Verschoben: {new['title']}", f"Neu: {when_and_where(new)}\nBisher: {when_and_where(old)}"


def _time_to_tell(now: datetime, first: datetime) -> datetime:
    here = local(now)
    if here.hour in DAY:
        return now
    morning = datetime.combine(here.date() + timedelta(days=here.hour >= DAY.stop), time(DAY.start), here.tzinfo)
    return now if first <= morning else morning


async def tell(
    db: AsyncSession, old: Snapshot | None, provider: str, doc: Event, who: Mapping[str, str | None]
) -> None:
    """Queue what changes for each person when ``doc`` replaces ``old``: one notice for all of it. One that still waits
    is made anew, from what the person knew before it. The caller commits."""
    mark = await outbox.restored(db)
    if old is None or (mark and mark.detail.get("agenda")):
        return  # the lost server may have told it already
    now = datetime.now(UTC)
    new: dict[str, Event] = {e["uid"]: e for e in doc["events"]}
    waiting = select(Outbox).where(Outbox.key.startswith("changes:"), Outbox.state == "waiting")
    knew: dict[uuid.UUID, dict[str, Event]] = defaultdict(dict)
    for row in await db.scalars(waiting.with_for_update().execution_options(populate_existing=True)):
        knew[row.person_id] = dict(row.before)
        await db.delete(row)
    await db.flush()
    changed = set()
    for event in old.doc["events"] if old.provider == provider else ():
        now_is = new.get(event["uid"])
        if now_is is None or event["cancelled"] or not _change(event, now_is, now):
            continue
        changed.add(f"reminder:{event['uid']}")
        invited = {p for e in event["people"] if (p := old.people.get(e))}
        if not now_is["cancelled"]:  # who is new there never knew the old one
            invited &= {p for e in now_is["people"] if (p := who.get(e))}
        for person_id in map(uuid.UUID, invited):
            knew[person_id].setdefault(event["uid"], _known(event))
    if changed:  # its words are wrong now
        stale = delete(Outbox).where(Outbox.key.in_(changed), Outbox.state == "waiting")
        await execute_dml(db, stale.execution_options(synchronize_session=False))

    run = uuid.uuid4()
    for person_id, before in knew.items():
        found = {uid: said for uid, was in before.items() if uid in new and (said := _change(was, new[uid], now))}
        if not found:
            continue
        starts = [min(start_of(before[uid]), start_of(new[uid])) for uid in found]
        if len(found) == 1:
            ((title, text),) = found.values()
        else:
            title, text = f"{len(found)} Termine geändert", "\n\n".join(map("\n".join, found.values()))
        words = outbox.Words(title, text, {uid: before[uid] for uid in found})
        due = _time_to_tell(now, min(starts))
        await outbox.add(db, f"changes:{run}", {person_id: words}, page="events", until=max(starts), due=due)
