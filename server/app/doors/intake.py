"""``PUT /api/intake/alarms/{number}`` – an alarm comes in, from any source with a key (``INTAKE_KEYS``)."""

import logging
from contextlib import suppress
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, status
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, FiniteFloat, model_validator
from sqlalchemy.exc import SQLAlchemyError

from .. import comparison, doors
from ..comparison import Reason
from ..db import Db, sessions
from ..keys import bearer, matches
from ..ringing import Sending
from ..settings import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/intake", tags=["intake"])


def _cut(length: int) -> AfterValidator:
    """An alarm is never refused for the length of its text."""
    return AfterValidator(lambda text: text[:length])


def get_source(authorization: Annotated[str | None, Header()] = None) -> str:
    """The name of the source. Without the database: an alarm rings also when that is down."""
    if not settings.intake_keys:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No source is set up")
    key = bearer(authorization)
    for name, expected in settings.intake_keys.items():
        if matches(key, expected.get_secret_value()):
            return name
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "The key of the source is missing or wrong")


Source = Annotated[str, Depends(get_source)]


class IntakeIn(BaseModel):
    title: Annotated[str, _cut(200)]
    address: Annotated[str, _cut(300)] = ""
    text: Annotated[str, _cut(10_000)] = ""
    lat: FiniteFloat | None = Field(default=None, ge=-90, le=90)
    lng: FiniteFloat | None = Field(default=None, ge=-180, le=180)
    #: The names of the groups as the source knows them. An unknown one, or none at all, rings everybody.
    codes: list[Annotated[str, _cut(100)]] = Field(default_factory=list, max_length=100)
    #: ``message``: a normal tone, no answers; it closes no alarm
    kind: Literal["alarm", "message"] = "alarm"
    dispatched_at: AwareDatetime

    @model_validator(mode="after")
    def _whole_pin(self) -> "IntakeIn":
        if self.lat is None or self.lng is None:
            self.lat = self.lng = None
        return self


class IntakeOut(BaseModel):
    #: Of this one alarm only. A number that is used again is another alarm with another id.
    alarm_id: str
    #: grows with each change
    rev: int
    #: in ``shadow`` no phone rings
    mode: Literal["shadow", "live"]
    #: phones of this alarm, also those that this call did not ring again
    phones: int
    #: people with one of these phones
    people: int
    #: people it would ring who have no phone
    without_phone: int
    #: codes that no group has; because of them everybody rings
    unknown_codes: list[str]


Number = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,90}$")]

#: the number, or the ``alarm_id`` that the intake answered
NumberOrId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,90}(~[0-9a-f]{1,16})?$")]

_off = HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sending is off. An earlier call can have been stored")
_no_database = HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The database does not answer, send it again")


@router.put("/alarms/{number}", response_model=IntakeOut)
async def put_alarm(number: Number, body: IntakeIn, source: Source, sending: Sending) -> IntakeOut:
    """``number`` is the source's own number of the incident. The same one again is the same alarm, from
    another source too: further codes ring only people who did not ring yet, a better address or a pin is an
    update without a tone, and a repeat changes nothing – but tries phones again that Google did not take.

    200 = stored. Repeat after anything else, with the same number. ⚠️ With a 503 for the database the phones
    ring all the same if they can."""
    if sending.mode == "off":
        raise _off
    content = body.model_dump(include={"title", "address", "text", "lat", "lng"})
    named = number if body.kind == "alarm" else f"news-{number}"
    reply = await sending.intake(source, named, body.kind, body.codes, content, body.dispatched_at.timestamp())
    if reply.refused:
        raise _no_database
    with suppress(SQLAlchemyError, OSError, TimeoutError):  # it is for the admin page only
        async with sessions.begin() as db:
            await doors.came(
                db, doors.of_source(source), detail={"alarm_id": reply.result["alarm_id"], "kind": body.kind}
            )
    return IntakeOut(**reply.result)


class CompareIn(BaseModel):
    #: the other system, as the station's roster names it beside a person's id there
    provider: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    #: whom it addressed
    ids: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(max_length=2000)


class CompareOut(BaseModel):
    ids: dict[str, Reason]
    #: people this alarm rings here whom the other system did not name
    extra: int


@router.post("/alarms/{number}/compare", response_model=CompareOut)
async def compare(number: NumberOrId, body: CompareIn, _source: Source, sending: Sending, db: Db) -> CompareOut:
    """Whom another system addressed for the same alarm, against what was decided here at the time. Ids only,
    no names. The last one stays with the alarm, for the admin page. ``number`` can be the ``alarm_id`` of the
    intake's answer: a number alone means its last alarm. 404 = this alarm never came here."""
    if sending.mode == "off":
        raise _off
    try:
        alarm = await sending.decided(number)
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        raise _no_database from e
    if alarm is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown alarm")
    reasons, extra = await comparison.compare(db, alarm, body.provider, body.ids)
    return CompareOut(ids=reasons, extra=extra)
