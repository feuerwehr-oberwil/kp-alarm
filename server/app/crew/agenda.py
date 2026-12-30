"""A member's Termine, from the station's ``agenda`` file (station/files.py).

⚠️ Everything here starts from the events that name the person. A note is a line for one person and
never leaves with somebody else's event.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import outbox
from ..models import Outbox, Snapshot
from ..refusals import Refusal
from ..settings import settings
from ..station import changes, files, index
from .schemas import EventOut

#: Hours of the station in which the reminder goes out: at the first, or later when the server stood still.
REMIND_HOURS = range(18, 21)


async def _mine(db: AsyncSession, person_id: uuid.UUID) -> list[tuple[dict[str, Any], str]]:
    """The person's events as the file has them, by start, each with their own note."""
    file = await files.stored(db, "agenda")
    return _events_of(file, person_id) if file else []


def _events_of(file: Snapshot, person_id: uuid.UUID) -> list[tuple[dict[str, Any], str]]:
    me = {e for e, p in file.people.items() if p == str(person_id)}
    mine = [
        (event, "\n".join(n["text"] for n in event["notes"] if n["external_id"] in me))
        for event in file.doc["events"]
        if me.intersection(event["people"])
    ]
    return sorted(mine, key=lambda e: datetime.fromisoformat(e[0]["start"]))


async def _removed(db: AsyncSession, person_id: uuid.UUID) -> list[EventOut]:
    """What they are no longer expected at, as cancelled (files._keep_removed)."""
    file = await files.stored(db, "agenda")
    gone = file.doc.get("removed", []) if file else []
    return [_out({**event, "cancelled": True}, "") for event in gone if str(person_id) in event["persons"]]


def _out(event: dict[str, Any], note: str) -> EventOut:
    return EventOut(
        uid=event["uid"],
        title=event["title"],
        start=event["start"],
        end=event["end"],
        all_day=event["all_day"],
        place=event["place"],
        text=event["text"],
        cancelled=event["cancelled"],
        note=note or None,
        attachments=[a["name"] for a in event["attachments"]],
    )


async def remind(db: AsyncSession) -> None:
    """In the evening one quiet push for each Termin of tomorrow, to who is invited then. Once for a Termin, whatever
    becomes of it later. Not on the day of a restore: the lost server may have sent it. The caller commits."""
    here = changes.local(datetime.now(UTC))
    if (
        settings.push_mode == "off"
        or here.hour not in REMIND_HOURS
        or (file := await files.stored(db, "agenda")) is None
    ):
        return
    if (mark := await outbox.restored(db)) and changes.local(mark.last_attempt).date() == here.date():
        return
    events = {f"reminder:{e['uid']}": e for e in file.doc["events"] if _is_tomorrow(e, here)}
    done = set(await db.scalars(select(Outbox.key).where(Outbox.key.in_(events)).distinct()))
    who = await files.on_roster(db, file.people)
    until = here.replace(hour=REMIND_HOURS.stop, minute=0, second=0, microsecond=0)
    for key, event in events.items():
        if key not in done:
            said = dict.fromkeys({who[e] for e in event["people"] if e in who}, outbox.Words())
            await outbox.add(db, key, said, page="events", until=until)


def _is_tomorrow(event: dict[str, Any], now: datetime) -> bool:
    tomorrow = changes.local(now).date() + timedelta(days=1)
    return not event["cancelled"] and changes.start_of(event).date() == tomorrow


def reminder(file: Snapshot, uid: str, person_id: uuid.UUID, now: datetime) -> outbox.Words | None:
    """Its words by the file in use; None when the Termin is not tomorrow any more, or this person not invited."""
    event, note = next((mine for mine in _events_of(file, person_id) if mine[0]["uid"] == uid), (None, ""))
    if event is None or not _is_tomorrow(event, now):
        return None
    return outbox.Words(f"Morgen: {event['title']}", "\n".join(filter(None, (changes.when_and_where(event), note))))


async def of_person(db: AsyncSession, person_id: uuid.UUID) -> list[EventOut]:
    """Every event the station publishes for this person, past ones too."""
    return [_out(event, note) for event, note in await _mine(db, person_id)]


async def for_calendar(db: AsyncSession, person_id: uuid.UUID) -> list[EventOut]:
    """``of_person``, and what they are no longer expected at as cancelled. A cancelled one goes when
    its day is over, also when the station's file did not change since."""
    events = await of_person(db, person_id)
    listed = {e.uid for e in events}
    now = datetime.now(UTC)
    # in the title too: many calendar programs do not show the status
    events = [e.model_copy(update={"title": f"Abgesagt: {e.title}"}) if e.cancelled else e for e in events]
    everything = events + [e for e in await _removed(db, person_id) if e.uid not in listed]
    return [e for e in everything if not (e.cancelled and files.day_over(e.start, e.end, now))]


async def coming(db: AsyncSession, person_id: uuid.UUID, limit: int) -> list[EventOut]:
    now = datetime.now(UTC)
    return [e for e in await of_person(db, person_id) if e.end > now][:limit]


async def attachment(db: AsyncSession, person_id: uuid.UUID, uid: str, name: str) -> bytes:
    """One attached file, fetched from the station's folder and checked against its checksum."""
    found = next(
        (
            a
            for e, _note in await _mine(db, person_id)
            if e["uid"] == uid
            for a in e["attachments"]
            if a["name"] == name
        ),
        None,
    )
    if found is None:
        raise Refusal(status.HTTP_404_NOT_FOUND, "attachment_unknown", "Anhang nicht gefunden")
    await db.commit()  # no transaction waits for the download
    try:
        raw = await index.read(index.resolve(found["url_path"]))
        if index.digest(raw) != found["sha256"]:
            raise ValueError("checksum")
    except ValueError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Der Anhang ist gerade nicht erreichbar") from e
    return raw
