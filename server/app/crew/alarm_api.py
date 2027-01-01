"""``/api/crew`` – a member's alarms, answers and availability."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Depends, Header, Path, Response, status
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from .. import ringing
from ..db import Db
from ..limits import Limiter
from ..refusals import Refusal
from ..settings import settings
from . import alarms, availability, devices
from .auth import CurrentMember, Member, Officer, get_member, get_officer
from .schemas import (
    AbsenceIn,
    AlarmOut,
    AnswerIn,
    AvailabilityOut,
    DeviceId,
    DispatchFormOut,
    DispatchIn,
    DispatchOut,
    EndIn,
    ExpectedMode,
    HomeAreaOut,
    PhoneTestOut,
    ReceiptIn,
    ReceiptsOut,
    StatusIn,
    StatusOut,
)

router = APIRouter(prefix="/api/crew", tags=["crew"])

AlarmId = Annotated[str, Path(max_length=120)]

#: Per person: three tests, then one every 20 seconds.
test_limiter = Limiter(3, 1 / 20)


@router.get("/alarms", response_model=list[AlarmOut])
async def my_alarms(member: CurrentMember, db: Db, ordered: bool = False) -> list[AlarmOut]:
    """``ordered``: also those that this officer ordered and did not get (``mine`` false). ⚠️ Only when it is asked for:
    an older page asks for an answer to every alarm of this list."""
    return await alarms.of_member(db, member, ordered=ordered)


@router.get("/alarms/{alarm_id}", response_model=AlarmOut)
async def my_alarm(alarm_id: AlarmId, member: CurrentMember, db: Db) -> AlarmOut:
    return await alarms.one_of_member(db, member, alarm_id)


@router.put("/alarms/{alarm_id}/answer", response_model=AlarmOut)
async def put_answer(alarm_id: AlarmId, body: AnswerIn, member: CurrentMember, db: Db) -> AlarmOut:
    """The answer of a phone, also late. 404 can mean «not yet»: the push may arrive before the
    server knows the alarm, so the phone keeps its answer and tries again. 409 ``alarm_is_over`` after the end, unless the
    server has this press already."""
    await alarms.answer(db, member, alarm_id, body)
    return await alarms.one_of_member(db, member, alarm_id)


@router.post("/alarms/{alarm_id}/end", response_model=AlarmOut)
async def end_alarm(alarm_id: AlarmId, body: EndIn, officer: Officer, db: Db) -> AlarmOut:
    """An officer ends an alarm that they got or ordered: phones say so without a tone, and nobody rings for it any more. A
    further group opens it again: then a repeat of this call answers 409 ``alarm_reopened``. An answer that comes later is refused."""
    await alarms.require_seen(db, officer, alarm_id)
    await ringing.end(alarm_id, officer.person.id, body.rev)
    return await alarms.one_of_member(db, officer, alarm_id)


async def _who_orders(db: Db, response: Response, crew_session: Annotated[str | None, Cookie()] = None) -> Member:
    try:
        return await get_officer(await get_member(db, response, crew_session), db)
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        raise ringing.unknown() from e


@router.get("/dispatch", response_model=DispatchFormOut)
async def dispatch_form(_officer: Officer, db: Db) -> DispatchFormOut:
    """Whom an officer can alarm, with the phones and the availability of now."""
    return await ringing.form(db)


@router.post("/dispatch", response_model=DispatchOut)
async def dispatch(body: DispatchIn, officer: Annotated[Member, Depends(_who_orders)]) -> DispatchOut:
    """An officer rings groups or people. The same order as that of an admin: safe to repeat with the same
    ``external_ref``."""
    return await ringing.by_hand(body, ringing.of_person(officer.person.id))


@router.post("/receipts", response_model=ReceiptsOut)
async def post_receipts(
    body: Annotated[list[ReceiptIn], Field(max_length=200)], member: CurrentMember, db: Db
) -> ReceiptsOut:
    out = await alarms.receive(db, member, body)
    good = [r for r in body if r.device_id not in out.refused and r.alarm_id not in out.unknown]
    await devices.heard(db, member, good)
    return out


@router.post("/devices/{device_id}/test", response_model=PhoneTestOut, status_code=status.HTTP_202_ACCEPTED)
async def test_device(device_id: DeviceId, body: ExpectedMode, member: CurrentMember, db: Db) -> PhoneTestOut:
    """Ring this phone in some seconds, also when the station does not ring its owner."""
    device = await devices.own(db, member, device_id)
    if not device.push_token:
        raise Refusal(
            status.HTTP_409_CONFLICT, "phone_not_registered", "Dieses Telefon kann noch keine Alarme empfangen"
        )
    if device.off:
        raise Refusal(status.HTTP_409_CONFLICT, "phone_muted", "Die Alarme sind auf diesem Telefon ausgeschaltet")
    ringing.require_mode(body.expected_mode)
    test_limiter.check(str(member.person.id))
    ringing.ring_test(device.id, member.person.id, body.expected_mode)
    return PhoneTestOut(in_seconds=ringing.TEST_DELAY_S)


@router.get("/availability", response_model=AvailabilityOut)
async def who_is_there(_officer: Officer, db: Db) -> AvailabilityOut:
    """Numbers per alarm group, and the names. For officers only: the crew sees nobody's availability but its own."""
    return await availability.overview(db)


@router.get("/home-area", response_model=HomeAreaOut, responses={304: {"description": "Not modified"}})
async def home_area(
    _member: CurrentMember, response: Response, if_none_match: Annotated[str | None, Header()] = None
) -> Any:
    """Where «at home» is, as the station set it. 404 = the station has none. The member's own area
    stays on their phone."""
    area = settings.home_area
    version = availability.home_area_version(area)
    if area is None or version is None:
        raise Refusal(status.HTTP_404_NOT_FOUND, "no_home_area", "Die Station hat kein Gebiet hinterlegt")
    if version in (if_none_match or ""):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": f'"{version}"'})
    response.headers["ETag"] = f'"{version}"'
    return HomeAreaOut(version=version, area=area)


@router.put("/status", response_model=StatusOut)
async def put_status(body: StatusIn, member: CurrentMember, db: Db) -> StatusOut:
    await availability.put(db, member, body)
    return await availability.of_member(db, member)


@router.post("/absences", response_model=StatusOut, status_code=status.HTTP_201_CREATED)
async def post_absence(body: AbsenceIn, member: CurrentMember, db: Db) -> StatusOut:
    await availability.add_absence(db, member, body)
    return await availability.of_member(db, member)


@router.delete("/absences/{absence_id}", response_model=StatusOut)
async def delete_absence(absence_id: uuid.UUID, member: CurrentMember, db: Db) -> StatusOut:
    await availability.drop_absence(db, member, absence_id)
    return await availability.of_member(db, member)
