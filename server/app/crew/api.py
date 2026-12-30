"""``/api/crew`` – members on their own phone: sign-in, the one page, phones. Alarms are in alarm_api, Termine
and messages in agenda_api.

⚠️ A member's route reads and writes what belongs to ``member.person`` and nothing else; an id from the path is
always looked up together with the person.
"""

from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status

from .. import mail
from ..db import Db
from ..limits import client_ip
from ..models import Calendar
from ..refusals import Refusal
from ..settings import settings
from . import agenda, alarms, availability, devices, messages, people
from .auth import (
    CREW_COOKIE,
    CREW_COOKIE_PATH,
    CurrentMember,
    link_limiter,
    mail_limiter,
    new_link_by_mail,
    redeem,
    sign_out,
)
from .schemas import DeviceId, DeviceIn, DeviceOut, GroupOut, LinkByMailIn, MeOut, PersonOut, SessionIn

router = APIRouter(prefix="/api/crew", tags=["crew"])

CrewCookie = Annotated[str | None, Cookie(alias=CREW_COOKIE)]

#: How many Termine and messages the one page gets.
ON_ONE_PAGE = 5


@router.post("/session", status_code=status.HTTP_204_NO_CONTENT)
async def open_session(
    body: SessionIn, request: Request, response: Response, db: Db, cookie: CrewCookie = None
) -> None:
    """Exchange a personal link for a session. The page asks for a tap first: a mail scanner that
    only opens the link must not use it up."""
    await redeem(db, request, response, body.invite, cookie)


@router.post("/invites/mail", status_code=status.HTTP_202_ACCEPTED)
async def mail_me_a_link(body: LinkByMailIn, request: Request) -> None:
    """A new personal link for a member who got a new phone. ⚠️ The answer is the same for every address, and as
    fast: it tells nobody who is a member."""
    link_limiter.check(client_ip(request))
    if not mail.available():
        raise Refusal(status.HTTP_503_SERVICE_UNAVAILABLE, "no_mail", "Es ist kein Mailversand eingerichtet")
    try:
        mail_limiter.check(body.email.strip().casefold())
    except HTTPException:
        return
    mail.later(new_link_by_mail(body.email))


@router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
async def close_session(response: Response, db: Db, cookie: CrewCookie = None) -> None:
    """204 also when nobody is signed in with this cookie (any more)."""
    await sign_out(db, cookie)
    response.delete_cookie(CREW_COOKIE, path=CREW_COOKIE_PATH)


@router.get("/me", response_model=MeOut)
async def me(member: CurrentMember, db: Db) -> MeOut:
    mine = [g for g in await people.groups(db) if member.person.id in g.members]
    officer = any(g.officers for g in mine)
    return MeOut(
        person=PersonOut(id=member.person.id, name=member.person.display_name),
        groups=[GroupOut(key=g.key, name=g.name, short=g.short, kind=g.kind) for g in mine],
        officer=officer,
        rings=member.person.rings,
        devices=await devices.shown(db, await devices.of_person(db, member)),
        status=await availability.of_member(db, member),
        alarms_open=await alarms.open_of_member(db, member),
        next_events=await agenda.coming(db, member.person.id, ON_ONE_PAGE),
        messages=await messages.of_member(db, member, ON_ONE_PAGE),
        has_calendar=await db.get(Calendar, member.person.id) is not None,
        home_area_version=availability.home_area_version(settings.home_area),
        einsatz_url=settings.einsatz_url if officer and settings.einsatz_url else None,
    )


@router.put("/devices/{device_id}", response_model=DeviceOut)
async def put_device(device_id: DeviceId, body: DeviceIn, member: CurrentMember, db: Db) -> DeviceOut:
    (out,) = await devices.shown(db, [await devices.register(db, member, device_id, body)])
    return out


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def end_device(device_id: DeviceId, member: CurrentMember, db: Db) -> None:
    """One of the member's own phones: it is signed out and stops ringing. The others stay."""
    if not await people.end_phones(db, member.person.id, device_id):
        raise Refusal(status.HTTP_404_NOT_FOUND, "phone_unknown", "Gerät nicht gefunden")
