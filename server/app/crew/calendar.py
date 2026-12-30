"""The calendar a member subscribes to: their Termine as an RFC 5545 file, behind a secret address.

A calendar program sends no cookie, so the address itself is the key. It opens this one file and
nothing else, is stored as a hash, and a new address ends the old one.
"""

import re
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import Request, status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import brand
from ..db import execute_dml
from ..keys import hash_secret
from ..limits import Limiter, client_ip
from ..models import Calendar, Person
from ..refusals import Refusal
from ..station.changes import local
from ..station.files import last_day
from .schemas import EventOut

#: Wide: a big calendar service fetches for many members from a few addresses.
limiter = Limiter(300, 5)
REMIND_HOUR = 18

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


async def new_secret(db: AsyncSession, person_id: uuid.UUID) -> str:
    secret = secrets.token_urlsafe(32)
    stmt = insert(Calendar).values(person_id=person_id, token_hash=hash_secret(secret))
    await db.execute(stmt.on_conflict_do_update(index_elements=["person_id"], set_={"token_hash": hash_secret(secret)}))
    return secret


async def switch_off(db: AsyncSession, person_id: uuid.UUID) -> None:
    await execute_dml(db, delete(Calendar).where(Calendar.person_id == person_id))


async def owner(db: AsyncSession, request: Request, secret: str) -> uuid.UUID:
    """Whose calendar this address is. 404 for a wrong or replaced one, and for who left the roster."""
    limiter.check(client_ip(request))
    person_id = (
        await db.execute(
            select(Calendar.person_id)
            .join(Person, Person.id == Calendar.person_id)
            .where(Calendar.token_hash == hash_secret(secret), Person.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if person_id is None:
        raise Refusal(status.HTTP_404_NOT_FOUND, "calendar_unknown", "Kalender nicht gefunden")
    return person_id


def _text(value: str) -> str:
    value = _CONTROL.sub("", value.replace("\r\n", "\n").replace("\r", "\n"))
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """At most 75 bytes a line; a longer one goes on after a line break and a space. Never inside a
    character."""
    out, size = [], 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            out.append("\r\n ")
            size = 1
        out.append(char)
        size += width
    return "".join(out)


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _day(day: date) -> str:
    return day.strftime("%Y%m%d")


def _reminder(event: EventOut) -> list[str]:
    """The evening before, as a moment: before a whole day, or in another zone, a span would mean another hour."""
    evening = local(event.start).replace(hour=REMIND_HOUR, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return [
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_text(event.title)}",
        f"TRIGGER;VALUE=DATE-TIME:{_utc(evening)}",
        "END:VALARM",
    ]


def _event(event: EventOut, stamp: datetime) -> list[str]:
    if event.all_day:
        # DTEND is the first day that is no longer part of it. The file ends at 23:59 of the last
        # day; one that ends at midnight means the same.
        start = local(event.start)
        last = last_day(start, local(event.end))
        times = [f"DTSTART;VALUE=DATE:{_day(start.date())}", f"DTEND;VALUE=DATE:{_day(last + timedelta(days=1))}"]
    else:
        times = [f"DTSTART:{_utc(event.start)}", f"DTEND:{_utc(event.end)}"]
    about = "\n\n".join(part for part in (event.note, event.text) if part)
    return [
        "BEGIN:VEVENT",
        f"UID:{_text(event.uid)}",
        f"DTSTAMP:{_utc(stamp)}",
        *times,
        f"SUMMARY:{_text(event.title)}",
        *([f"LOCATION:{_text(event.place)}"] if event.place else []),
        *([f"DESCRIPTION:{_text(about)}"] if about else []),
        f"STATUS:{'CANCELLED' if event.cancelled else 'CONFIRMED'}",
        *([] if event.cancelled else _reminder(event)),
        "END:VEVENT",
    ]


def render(events: list[EventOut], stamp: datetime) -> str:
    """``stamp`` = when the station published them."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//{brand.NAME}//DE",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Feuerwehr",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
        *(line for event in events for line in _event(event, stamp)),
        "END:VCALENDAR",
    ]
    return "".join(_fold(line) + "\r\n" for line in lines)
