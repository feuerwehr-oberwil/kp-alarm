"""What the members hear of a new file with Termine: one that is soon and was cancelled or moved. Also the words for it
and for the reminder (crew/agenda.py).

⚠️ Cancelled is only what the file says is cancelled. A Termin that is missing in it tells nobody anything, so an empty
or broken file never reads as «everything is cancelled».
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import outbox
from ..models import Outbox, Snapshot
from ..settings import settings

SOON = timedelta(days=7)
#: Hours of the station in which a change is told. One of the night waits for the morning, unless the Termin is before.
DAY = range(7, 21)
_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

Event = dict[str, Any]
#: ``Snapshot.people``
Known = Mapping[str, str | None]


class _New(NamedTuple):
    uid: str
    #: the earlier one of the old and the new start
    start: datetime
    text: str
    said: tuple[str, str]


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


def _start(event: Event) -> datetime:
    """In UTC: by the clock of the station two moments can look the same when the summer time ends."""
    return datetime.fromisoformat(event["start"]).astimezone(UTC)


def _when(event: Event) -> tuple[bool, Any]:
    return event["all_day"], start_of(event).date() if event["all_day"] else _start(event)


def _place(event: Event) -> str:
    return " ".join(event["place"].split()).casefold()


def _change(old: Event, new: Event, now: datetime) -> tuple[str, str] | None:
    """What somebody who knows ``old`` has to hear, as title and text. A place that is new or left out is no move."""
    was, is_ = _start(old), _start(new)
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


def _invited(event: Event, people: Known, person_id: uuid.UUID) -> bool:
    return any(people.get(e) == str(person_id) for e in event["people"])


def _news(before: dict[str, Event], doc: Event, people: Known, person_id: uuid.UUID, now: datetime) -> list[_New]:
    """What this person has to hear by ``doc``, when they know the Termine as in ``before``. A move only for who is still
    invited: whoever is not, need not come at all."""
    found = []
    for event in doc["events"]:
        was = before.get(event["uid"])
        if was and (event["cancelled"] or _invited(event, people, person_id)) and (said := _change(was, event, now)):
            found.append(_New(event["uid"], min(_start(was), _start(event)), "\n".join(said), said))
    return sorted(found, key=lambda n: n.start)


def words(
    before: dict[str, Event], doc: Event, people: Known, person_id: uuid.UUID, now: datetime
) -> outbox.Words | None:
    """The one notice for all of it; None when there is nothing to say any more."""
    found = _news(before, doc, people, person_id, now)
    if len(found) > 1:
        return outbox.Words(f"{len(found)} Termine geändert", "\n\n".join(n.text for n in found))
    return outbox.Words(*found[0].said) if found else None


async def tell(db: AsyncSession, old: Snapshot | None, provider: str, doc: Event, who: Known) -> None:
    """Queue what changes for each person when ``doc`` replaces ``old``. A notice that still waits becomes part of the
    new one: the person knows the Termine as they were before both. The caller commits, with the new file."""
    mark = await outbox.restored(db)
    if old is None or (mark and mark.detail.get("agenda")):
        return  # the lost server may have told it already
    now = datetime.now(UTC)
    new: dict[str, Event] = {e["uid"]: e for e in doc["events"]}
    last: dict[str, Event] = {e["uid"]: e for e in old.doc["events"]} if old.provider == provider else {}

    def ended(uid: str, person_id: uuid.UUID) -> bool:
        """It is cancelled now, and this person was not invited any more."""
        was = last.get(uid)
        return bool(was and not was["cancelled"] and new[uid]["cancelled"] and not _invited(was, old.people, person_id))

    knew: dict[uuid.UUID, dict[str, Event]] = defaultdict(dict)
    waiting = select(Outbox).where(Outbox.key.startswith("changes:"), Outbox.state == "waiting")
    # The older one last: what the person knew before it counts.
    waiting = waiting.order_by(Outbox.id.desc())
    for row in await db.scalars(waiting.with_for_update().execution_options(populate_existing=True)):
        known = {uid: e for uid, e in row.before.items() if uid in new and not ended(uid, row.person_id)}
        knew[row.person_id].update(known)
        await db.delete(row)
    await db.flush()
    for uid, event in last.items():
        if uid in new and not event["cancelled"] and _change(event, new[uid], now):
            for person_id in {uuid.UUID(p) for e in event["people"] if (p := old.people.get(e))}:
                knew[person_id].setdefault(uid, _known(event))

    run = uuid.uuid4()
    for person_id, before in knew.items():
        if found := _news(before, doc, who, person_id, now):
            said = {person_id: outbox.Words(before={n.uid: before[n.uid] for n in found})}
            due = _time_to_tell(now, found[0].start)
            await outbox.add(db, f"changes:{run}", said, page="events", until=found[-1].start, due=due)
