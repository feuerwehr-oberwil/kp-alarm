"""``/api/crew`` – Termine, their calendar, and messages."""

import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Path, Request, Response, status

from .. import ringing
from ..db import Db
from ..refusals import Refusal
from ..settings import settings
from ..station import files
from . import agenda, calendar, messages
from .auth import CurrentMember, Officer, hold
from .schemas import (
    CalendarOut,
    ChoiceIn,
    EventOut,
    MessageAnswersOut,
    MessageIn,
    MessageOut,
    MessageSentOut,
    TargetGroup,
)

router = APIRouter(prefix="/api/crew", tags=["crew"])


def _ics(body: str) -> Response:
    return Response(body, media_type="text/calendar; charset=utf-8", headers={"Cache-Control": "private, no-store"})


# --- Termine ----------------------------------------------------------------------------------


@router.get("/events", response_model=list[EventOut])
async def my_events(member: CurrentMember, db: Db) -> list[EventOut]:
    return await agenda.of_person(db, member.person.id)


@router.get("/events.ics", response_class=Response)
async def my_events_file(member: CurrentMember, db: Db, uid: str | None = None) -> Response:
    """What still comes and is not cancelled, as a file to import once. With ``uid`` this one only."""
    now = datetime.now(UTC)
    events = [
        e
        for e in await agenda.of_person(db, member.person.id)
        if (
            not e.cancelled and not (files.day_over(e.start, e.end, now) if e.all_day else e.end <= now)
            if uid is None
            else e.uid == uid
        )
    ]
    if uid is not None and not events:
        raise Refusal(status.HTTP_404_NOT_FOUND, "event_unknown", "Termin nicht gefunden")
    return _ics(calendar.render(events, now))


@router.get("/events/{uid}/attachments/{name:path}", response_class=Response)
async def my_attachment(uid: str, name: str, member: CurrentMember, db: Db) -> Response:
    raw = await agenda.attachment(db, member.person.id, uid, name)
    # Only a real PDF opens in the browser. Anything else is a download, so that no file of the
    # station's folder runs as a page of this app.
    pdf = raw.startswith(b"%PDF-")
    return Response(
        raw,
        media_type="application/pdf" if pdf else "application/octet-stream",
        headers={
            "Content-Disposition": f"{'inline' if pdf else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/calendar-token", response_model=CalendarOut)
async def new_calendar(member: CurrentMember, db: Db, replace: bool = True) -> CalendarOut:
    """A new address for this member's calendar. The one before stops working; with ``replace=false`` it stays, and
    this is refused."""
    await hold(db, member)
    secret = await calendar.new_secret(db, member.person.id, replace=replace)
    return CalendarOut(url=f"{settings.public_url}/api/crew/calendar/{secret}.ics")


@router.delete("/calendar-token", status_code=status.HTTP_204_NO_CONTENT)
async def no_calendar(member: CurrentMember, db: Db) -> None:
    """Switch this member's calendar address off. There is no new one."""
    await hold(db, member)
    await calendar.switch_off(db, member.person.id)


@router.get("/calendar/{token}.ics", response_class=Response)
async def calendar_file(token: Annotated[str, Path(max_length=200)], request: Request, db: Db) -> Response:
    person_id = await calendar.owner(db, request, token)
    file = await files.stored(db, "agenda")
    events = await agenda.for_calendar(db, person_id)
    body = calendar.render(events, file.generated_at) if file else calendar.render([], files.EPOCH)
    return _ics(body)


# --- messages ---------------------------------------------------------------------------------


@router.get("/messages", response_model=list[MessageOut])
async def my_messages(member: CurrentMember, db: Db) -> list[MessageOut]:
    return await messages.of_member(db, member)


@router.post("/messages", response_model=MessageSentOut, status_code=status.HTTP_201_CREATED)
async def write_message(body: MessageIn, officer: Officer, db: Db) -> MessageSentOut:
    return await messages.write(db, officer, body)


@router.get("/messages/groups", response_model=list[TargetGroup])
async def message_groups(_officer: Officer, db: Db) -> list[TargetGroup]:
    """The groups a message can go to."""
    return await ringing.targets(db)


@router.get("/messages/{message_id}/answers", response_model=MessageAnswersOut)
async def message_answers(message_id: uuid.UUID, officer: Officer, db: Db) -> MessageAnswersOut:
    return await messages.answers(db, officer, str(message_id))


@router.put("/messages/{message_id}/answer", status_code=status.HTTP_204_NO_CONTENT)
async def put_choice(message_id: uuid.UUID, body: ChoiceIn, member: CurrentMember, db: Db) -> None:
    await messages.choose(db, member, message_id, body.choice)


@router.put("/messages/{message_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def put_read(message_id: uuid.UUID, member: CurrentMember, db: Db) -> None:
    await messages.mark_read(db, member, message_id)
