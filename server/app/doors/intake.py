"""``PUT /api/intake/alarms/{number}`` – an alarm comes in, from any source with a key (``INTAKE_KEYS``)."""

import logging
from contextlib import suppress
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, status
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, FiniteFloat, model_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .. import doors
from ..db import Db, sessions
from ..keys import bearer, matches
from ..models import Identity, Person
from ..ringing import Sending
from ..sending import rules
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

_off = HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sending is off, nothing was stored")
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
    alarm_id = number if body.kind == "alarm" else f"news-{number}"
    content = body.model_dump(include={"title", "address", "text", "lat", "lng"})
    reply = await sending.intake(source, alarm_id, body.kind, body.codes, content, body.dispatched_at.timestamp())
    if reply.refused:
        raise _no_database
    with suppress(SQLAlchemyError, OSError, TimeoutError):  # it is for the admin page only
        async with sessions.begin() as db:
            await doors.came(db, doors.of_source(source), detail={"alarm_id": alarm_id, "kind": body.kind})
    return IntakeOut(**reply.result)


Reason = Literal["rings", "not_on_list", "no_phone", "phone_does_not_ring", "switched_off", "other_group"]


class CompareIn(BaseModel):
    #: the other system, as the station's roster names it beside a person's id there
    provider: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    #: whom it addressed
    ids: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(max_length=2000)


class CompareOut(BaseModel):
    #: ``not_on_list`` also for an id that nobody on the roster has
    ids: dict[str, Reason]
    #: people this alarm rings here whom the other system did not name
    extra: int


@router.post("/alarms/{number}/compare", response_model=CompareOut)
async def compare(number: Number, body: CompareIn, _source: Source, sending: Sending, db: Db) -> CompareOut:
    """Whom another system addressed for the same alarm, against what was decided here at the time. Ids only,
    no names. 404 = this alarm never came here."""
    if sending.mode == "off":
        raise _off
    try:
        alarm = await sending.decided(number)
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        raise _no_database from e
    if alarm is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown alarm")
    found = await db.execute(
        select(Identity.external_id, Identity.person_id)
        .join(Person, Person.id == Identity.person_id)
        .where(Identity.provider == body.provider, Identity.external_id.in_(body.ids), Person.is_active.is_(True))
    )
    who = {external_id: str(person_id) for external_id, person_id in found}
    ids: dict[str, Any] = {i: alarm.reason(who[i]) if i in who else rules.NOT_ON_LIST for i in body.ids}
    rung = {p for p in alarm.with_phone() if alarm.reason(p) == rules.RINGS}
    return CompareOut(ids=ids, extra=len(rung - set(who.values())))
