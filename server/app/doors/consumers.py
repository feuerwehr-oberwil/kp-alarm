"""``/api/station`` – programs of the station: a board, a wall monitor, an admin system. Each has its own key
with a list of rights (``CONSUMER_KEYS``)."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, status
from pydantic import BaseModel

from .. import ringing
from ..crew import alarms, messages
from ..crew.schemas import (
    DispatchOut,
    MessageAnswersOut,
    MessageIn,
    MessageSentOut,
    StationAlarm,
    StationAnswersOut,
    StationDispatchIn,
    TargetGroup,
)
from ..db import Db
from ..keys import bearer, matches
from ..refusals import Refusal
from ..settings import PushMode, Right, settings

router = APIRouter(prefix="/api/station", tags=["station"])


class Caller:
    def __init__(self, name: str, rights: set[Right]) -> None:
        self.name, self.rights = name, rights


def get_caller(authorization: Annotated[str | None, Header()] = None) -> Caller:
    if not settings.consumer_keys:
        raise Refusal(status.HTTP_403_FORBIDDEN, "no_consumer", "No consumer is set up")
    key = bearer(authorization)
    for name, consumer in settings.consumer_keys.items():
        if matches(key, consumer.key.get_secret_value()):
            return Caller(name, set(consumer.rights))
    raise Refusal(status.HTTP_401_UNAUTHORIZED, "key_wrong", "The key is missing or wrong")


def _may(*one_of: Right) -> Callable[[Caller], Awaitable[Caller]]:
    async def check(caller: Annotated[Caller, Depends(get_caller)]) -> Caller:
        if not caller.rights & set(one_of):
            raise Refusal(status.HTTP_403_FORBIDDEN, "right_missing", f"This key lacks the right «{one_of[0]}»")
        return caller

    return check


Reader = Annotated[Caller, Depends(_may("read"))]
Ringer = Annotated[Caller, Depends(_may("dispatch"))]
Writer = Annotated[Caller, Depends(_may("messages", "notices"))]
Asker = Annotated[Caller, Depends(_may("messages"))]


def _program(caller: Caller) -> messages.Program:
    return messages.Program(caller.name, asks="messages" in caller.rights)


class StateOut(BaseModel):
    #: ``expected_mode`` for ``dispatch``. Other than ``live`` = no phone rings
    mode: PushMode
    #: what the calling key may do
    rights: list[Right]


@router.get("/state", response_model=StateOut)
async def state(caller: Annotated[Caller, Depends(get_caller)]) -> StateOut:
    return StateOut(mode=settings.push_mode, rights=sorted(caller.rights))


@router.get("/groups", response_model=list[TargetGroup])
async def groups(_caller: Annotated[Caller, Depends(get_caller)], db: Db) -> list[TargetGroup]:
    """The groups an alarm or a message can go to, and how many phones it would ring now."""
    return await ringing.targets(db)


@router.get("/alarms", response_model=list[StationAlarm])
async def station_alarms(
    _reader: Reader,
    db: Db,
    running: Annotated[bool, Query(alias="open")] = False,
    days: Annotated[int, Query(ge=1, le=400)] = 14,
) -> list[StationAlarm]:
    """The alarms of the last days, newest first; ``open=1``: only those that still ask for an answer. A
    ``shadow`` one rang no phone."""
    return await alarms.of_station(db, days=days, running=running)


@router.get("/alarms/{number}/answers", response_model=StationAnswersOut)
async def alarm_answers(number: Annotated[str, Path(max_length=120)], reader: Reader, db: Db) -> StationAnswersOut:
    """Who comes. ``number`` is the source's number – then of its last alarm – or an ``alarm_id``. ``people`` is
    None without the right ``names``."""
    return await alarms.for_station(db, number, names="names" in reader.rights)


@router.post("/dispatch", response_model=DispatchOut)
async def dispatch(body: StationDispatchIn, ringer: Ringer) -> DispatchOut:
    """Ring groups or people by hand. Safe to repeat with the same ``external_ref``; other groups or people
    need a new one. ⚠️ Always the whole groups: only a person may leave out who is away."""
    return await ringing.by_hand(body, ringing.of_key(ringer.name))


@router.post("/messages", response_model=MessageSentOut, status_code=status.HTTP_201_CREATED)
async def write_message(body: MessageIn, writer: Writer, db: Db) -> MessageSentOut:
    """A notice, or a question with the right ``messages``. The same ``external_ref`` again gives the message
    it already made."""
    return await messages.write(db, _program(writer), body)


@router.get("/messages/{external_ref}/answers", response_model=MessageAnswersOut)
async def message_answers(
    external_ref: Annotated[str, Path(max_length=200)], asker: Asker, db: Db
) -> MessageAnswersOut:
    """The answers to a message of this same key."""
    return await messages.answers(db, _program(asker), external_ref)
