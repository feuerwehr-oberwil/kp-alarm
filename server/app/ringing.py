"""Sending as this server runs it: its phones, its alarms and its notices (`Station`), and the one `Sender`."""

import asyncio
import logging
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Coroutine, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import Depends, status
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .crew import alarms, availability, devices, messages, people
from .crew.schemas import (
    DispatchFormOut,
    DispatchIn,
    DispatchOut,
    ExternalId,
    StationDispatchIn,
    TargetGroup,
    TargetPerson,
)
from .db import sessions
from .models import Alarm, AlarmPerson, Identity, Person, Receipt
from .models import Device as Phone
from .refusals import Refusal
from .sending.book import INCIDENT_TTL_S, Copy, Reply
from .sending.rules import (
    MESSAGE,
    NO_PHONE,
    PHONE_DOES_NOT_RING,
    SWITCHED_OFF,
    TTL_S,
    Device,
    Directory,
    Group,
    code,
)
from .sending.sender import Sender
from .settings import settings

logger = logging.getLogger(__name__)

NOTICE_LIMIT_S = 10
#: Time to put the phone into the pocket and lock it.
TEST_DELAY_S = 10
#: How long an alarm by hand looks for the people it names, and who of its groups is available.
LOOK_UP_S = 3
#: A group that joins an alarm late has its own ten minutes: an alarm as old as a number holds can still ring.
_CAN_RING = timedelta(seconds=INCIDENT_TTL_S + TTL_S)
#: What an answer says about the rings before it: the phone was there for each of them.
_EVERY_RING = 2**31


def _hindered(rings: bool, phones: Sequence[Phone], able: Collection[Phone]) -> str:
    """Why no phone of this person would ring for an alarm, by what is known now; "" when one would. ``able``: the phones
    that a push can go to, as the directory has them."""
    if not rings:
        return SWITCHED_OFF
    if not phones:
        return NO_PHONE
    if any(d in able and people.phone_rings(d) for d in phones):
        return ""
    off = any(d.push_token for d in phones) and not any(d in able for d in phones)
    return SWITCHED_OFF if off else PHONE_DOES_NOT_RING


def as_device(phone: Phone) -> Device:
    """The phone as sending knows it."""
    loud = phone.checks.get("loud") is True
    token = phone.push_token or ""
    return Device(
        phone.id,
        str(phone.person_id),
        phone.platform,
        token,
        phone.payload_key,
        loud,
        phone.checks,
        phone.proto or 1,
    )


async def _answered(db: AsyncSession) -> dict[str, dict[str, int]]:
    """Who has answered an alarm that can still ring: again on an iPhone, or on a phone that registers again. With the
    revision that they answered."""
    rows = await db.execute(
        select(AlarmPerson.alarm_id, AlarmPerson.person_id, AlarmPerson.answered_rev)
        .join(Alarm, Alarm.id == AlarmPerson.alarm_id)
        .where(Alarm.opened_at > datetime.now(UTC) - _CAN_RING, AlarmPerson.answer.is_not(None))
    )
    who: dict[str, dict[str, int]] = defaultdict(dict)
    for alarm_id, person_id, rev in rows:
        who[alarm_id][str(person_id)] = rev
    return dict(who)


async def tell(text: str, alarm_id: str = "") -> bool:
    """One line for IT, with the address of the alarm on the admin page. Without an address the log is the notice.
    False = it did not go out."""
    if not (url := settings.notice_url.get_secret_value()):
        return True
    if alarm_id and settings.public_url:
        text = f"{text}\n{settings.public_url}/admin?alarm={quote(alarm_id)}"
    try:
        async with httpx.AsyncClient(timeout=NOTICE_LIMIT_S) as client:
            answer = await client.post(url, content=text.encode())
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        logger.error("Notice not sent: %s", type(e).__name__)
        return False
    if not answer.is_success:
        logger.error("Notice not sent: HTTP %d", answer.status_code)
    return answer.is_success


class ThisStation:
    """What sending needs from this server (sending/store.py · `Station`)."""

    async def directory(self, db: AsyncSession) -> Directory:
        """Who switched all their phones off counts as not to be rung, so nobody is alarmed about them."""
        rows = await db.execute(select(Person.id, Person.rings).where(Person.is_active.is_(True)))
        listed = dict(rows.all())
        # One look at the phones: a phone and its owner's ``rings`` always agree.
        phones = [d for d in (await db.execute(people.live_phones())).scalars() if d.person_id in listed]
        # Each phone is asked once whether it is off: a silence can end in between.
        able = sorted((d for d in phones if d.push_token and not d.off), key=lambda d: d.id)
        muted = {d.person_id for d in phones if d.push_token} - {d.person_id for d in able}
        theirs: dict[uuid.UUID, list[Phone]] = defaultdict(list)
        for d in phones:
            theirs[d.person_id].append(d)
        return Directory(
            groups=tuple(
                Group(
                    key=g.key,
                    name=g.name,
                    codes=frozenset(map(code, g.codes)),
                    kind=g.kind,
                    members=frozenset(map(str, g.members)),
                    unknown=g.unknown,
                )
                for g in await people.groups(db)
            ),
            people={str(p): rings and p not in muted for p, rings in listed.items()},
            devices=tuple(map(as_device, able)),
            hindered={str(p): why for p, rings in listed.items() if (why := _hindered(rings, theirs[p], able))},
            answered=await _answered(db),
            refused=frozenset(d.id for d in able if d.refused_at),
        )

    async def keep(self, db: AsyncSession, copy: Copy) -> None:
        await (messages.keep if copy.kind == MESSAGE else alarms.keep)(db, copy)

    async def rang(self, db: AsyncSession, alarm_id: str) -> dict[str, int]:
        rows = await db.execute(
            select(Receipt.person_id, func.max(Receipt.r))
            .where(Receipt.alarm_id == alarm_id, Receipt.rang.is_(True))
            .group_by(Receipt.person_id)
        )
        rang = {str(person_id): r for person_id, r in rows}
        said = (
            select(AlarmPerson.person_id)
            .join(Alarm, Alarm.id == AlarmPerson.alarm_id)
            .where(Alarm.id == alarm_id, AlarmPerson.answer.is_not(None), AlarmPerson.answered_rev >= Alarm.real_rev)
        )
        return rang | {str(person_id): _EVERY_RING for person_id in await db.scalars(said)}

    async def forget_token(self, db: AsyncSession, device_id: str, push_token: str) -> None:
        await devices.forget_token(db, device_id, push_token)

    async def tell(self, text: str, alarm_id: str = "") -> bool:
        return await tell(text, alarm_id)


_sender: Sender | None = None
_later: set[asyncio.Task[None]] = set()


def sender() -> Sender:
    global _sender
    if _sender is None:
        account = settings.fcm_service_account.get_secret_value()
        _sender = Sender(
            settings.database_url,
            ThisStation(),
            settings.push_mode,
            account,
            iphone_rings=settings.iphone_rings,
            notice_below=settings.notice_below_percent,
        )
    return _sender


def use(other: Sender | None) -> None:
    """For tests, and for the end of the server."""
    global _sender
    _sender = other


async def stop() -> None:
    for task in _later:
        task.cancel()
    if _sender is not None:
        await _sender.shutdown()
        use(None)


Sending = Annotated[Sender, Depends(sender)]


# --- by hand -------------------------------------------------------------------------------------


def _refused(reply: Reply) -> Refusal:
    """Nothing was sent, but for ``unknown``. The pages know the ``code``."""
    if reply.refused == "mode":
        return Refusal(
            status.HTTP_409_CONFLICT,
            "crew_sender_mode",
            "Der Alarmversand läuft jetzt anders als angezeigt. Es wurde nichts gesendet.",
            mode=settings.push_mode,
        )
    if reply.refused == "other_target":
        return Refusal(
            status.HTTP_409_CONFLICT,
            "crew_other_target",
            "Dieser Alarm wurde schon anders gesendet. Bitte als neuen Alarm senden.",
        )
    if reply.refused == "target":
        return Refusal(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown_target", "Eine der Gruppen oder Personen gibt es nicht"
        )
    if reply.refused == "away":
        return Refusal(
            status.HTTP_409_CONFLICT,
            "nobody_available",
            "In diesen Gruppen ist niemand mit Telefon verfügbar. Es wurde nichts gesendet.",
        )
    if reply.refused == "unknown":
        return Refusal(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "unknown",
            "Die Datenbank antwortet nicht. Der Alarm wurde vielleicht gesendet. Nochmals senden zeigt es.",
        )
    return Refusal(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "not_sent",
        "Die Datenbank antwortet nicht. Es wurde nichts gesendet.",
    )


def unknown() -> Refusal:
    """For a door that cannot ask the database who is there."""
    return _refused(Reply(refused="unknown"))


def require_mode(expected: str) -> None:
    """For what is sent later, when nobody waits for the refusal any more."""
    if settings.push_mode != expected:
        raise _refused(Reply(refused="mode"))


async def targets(db: AsyncSession) -> list[TargetGroup]:
    """The groups as a page or a program offers them, with the phones of now."""
    directory = await ThisStation().directory(db)
    owners = [d.person_id for d in directory.devices]
    out = []
    for g in await people.groups(db):
        listed = {p for p in map(str, g.members) if directory.rings(p)}
        out.append(
            TargetGroup(
                key=g.key,
                name=g.name,
                short=g.short,
                kind=g.kind,
                people=len(g.members),
                phones=sum(1 for p in owners if p in listed),
                without_phone=len(listed.difference(owners)),
            )
        )
    return out


async def form(db: AsyncSession) -> DispatchFormOut:
    """What an officer needs to order an alarm. ⚠️ Of others only the name, their groups, how many phones would ring
    and whether they are away: what the form counts with."""
    directory = await ThisStation().directory(db)
    phones = Counter(d.person_id for d in directory.devices)
    roster = await db.execute(
        select(Person.id, Person.display_name).where(Person.is_active.is_(True)).order_by(Person.display_name)
    )
    names = dict(roster.all())
    _status, word = await availability.words(db, list(names))
    groups = await people.groups(db)
    return DispatchFormOut(
        mode=settings.push_mode,
        other_alarm_system=settings.other_alarm_system,
        groups=await targets(db),
        people=[
            TargetPerson(
                person_id=p,
                name=name,
                groups=[g.key for g in groups if p in g.members],
                rings=directory.rings(str(p)),
                phones=phones[str(p)],
                available=word[p] is not False,
            )
            for p, name in names.items()
        ],
    )


async def _who(identities: Sequence[ExternalId]) -> tuple[set[uuid.UUID], list[ExternalId]]:
    """The people on the roster with these ids, and the ids that nobody has."""
    if not identities:
        return set(), []
    pairs = {(i.provider, i.external_id) for i in identities}
    async with sessions() as db:
        rows = await db.execute(
            select(Identity.provider, Identity.external_id, Identity.person_id)
            .join(Person, Person.id == Identity.person_id)
            .where(Person.is_active.is_(True), tuple_(Identity.provider, Identity.external_id).in_(pairs))
        )
        found = {(provider, external_id): person_id for provider, external_id, person_id in rows}
    return set(found.values()), [i for i in identities if (i.provider, i.external_id) not in found]


async def _taken(order: StationDispatchIn) -> DispatchOut | None:
    """The answer to an order whose reference was taken before. ⚠️ Asked before every answer that says «nothing was
    sent»: the reply to the first one can have been lost. When the database does not say, neither do we."""
    try:
        async with asyncio.timeout(LOOK_UP_S):
            reply = await sender().earlier(
                order.external_ref,
                order.kind,
                order.group_keys,
                _named(order),
                available_only=_available_only(order),
            )
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        raise _refused(Reply(refused="unknown")) from e
    return _answer(reply) if reply else None


def _available_only(order: StationDispatchIn) -> bool:
    """The choice is about groups: whom an order names rings in any case."""
    return isinstance(order, DispatchIn) and order.available_only and bool(order.group_keys)


async def _away(order: StationDispatchIn) -> list[str] | None:
    """Who of the groups is away at this moment, None when the order is for the whole groups. ⚠️ Read for such an order
    only, and only here: a word about availability must never hold up or shrink any other alarm. Who never said
    anything is not away."""
    if not _available_only(order):
        return None
    async with sessions() as db:
        members = {p for g in await people.groups(db) if g.key in order.group_keys for p in g.members}
        _status, word = await availability.words(db, list(members))
    return [str(p) for p, available in word.items() if available is False]


def _named(order: StationDispatchIn) -> list[str]:
    return [*map(str, order.person_ids), *(f"{i.provider}:{i.external_id}" for i in order.identities)]


def _answer(reply: Reply) -> DispatchOut:
    if reply.refused:
        raise _refused(reply)
    return DispatchOut(**reply.result)


async def by_hand(order: StationDispatchIn, by: str) -> DispatchOut:
    """An alarm by hand. Safe to repeat with the same ``external_ref``, also while sending is off. ``by``: who
    orders it (``of_person``, ``of_key``)."""
    sending = sender()
    if sending.mode == "off":
        if first := await _taken(order):
            return first
        require_mode(order.expected_mode)
        raise Refusal(status.HTTP_503_SERVICE_UNAVAILABLE, "sending_off", "Der Alarmversand ist ausgeschaltet")
    try:
        async with asyncio.timeout(LOOK_UP_S):
            who, unknown = await _who(order.identities)
            away = await _away(order)
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        if first := await _taken(order):
            return first
        raise _refused(Reply(refused="store")) from e
    if not (order.group_keys or order.person_ids or who):
        if first := await _taken(order):
            return first
        raise Refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "nobody", "Niemand in der Mannschaft hat diese Kennungen")
    # this looks the reference up itself, before anything else
    reply = await sending.dispatch(
        order.external_ref,
        order.expected_mode,
        order.kind,
        order.model_dump(include={"title", "address", "text", "lat", "lng"}),
        order.group_keys,
        [str(p) for p in who.union(order.person_ids)],
        named=_named(order),
        unknown=[i.model_dump() for i in unknown],
        by=by,
        away=away,
    )
    return _answer(reply)


def of_person(person_id: uuid.UUID) -> str:
    return f"person:{person_id}"


def of_key(name: str) -> str:
    return f"key:{name}"


async def end(alarm_id: str, person_id: uuid.UUID, rev: int) -> None:
    """This person ends the alarm that they saw at ``rev``. Safe to repeat."""
    sending = sender()
    if sending.mode == "off":
        raise Refusal(status.HTTP_503_SERVICE_UNAVAILABLE, "sending_off", "Der Alarmversand ist ausgeschaltet")
    reply = await sending.end(alarm_id, of_person(person_id), rev)
    if reply.refused == "alarm":
        raise alarms.not_found
    if reply.refused == "reopened":
        raise Refusal(
            status.HTTP_409_CONFLICT, "alarm_reopened", "Der Alarm ging inzwischen weiter: eine weitere Gruppe kam dazu"
        )
    if reply.refused:
        raise Refusal(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "unknown",
            "Die Datenbank antwortet nicht. Der Alarm ist vielleicht beendet. Nochmals beenden zeigt es.",
        )


async def send_check(phones: Sequence[Phone]) -> dict[str, str]:
    """Ask these phones for their checks, unseen and unheard. Returns phone → ``sent``, ``dead_token`` (the app is
    gone from it), ``failed`` or ``timeout``; {} unless sending is live. A phone answers by registering again."""
    return await sender().send_check([as_device(p) for p in phones if p.push_token])


async def _test(device_id: str, person_id: uuid.UUID, expected: str) -> None:
    await asyncio.sleep(TEST_DELAY_S)
    # Decided in that moment by the phones of then: one that is signed out or somebody else's stays silent.
    await sender().dispatch(
        f"test:{uuid.uuid4()}",
        expected,
        "test",
        {
            "title": "Testalarm",
            "address": "",
            "text": "Dieses Telefon empfängt Alarme.",
            "lat": None,
            "lng": None,
        },
        device_ids=[device_id],
        person_id=str(person_id),
    )


def ring_test(device_id: str, person_id: uuid.UUID, expected: str) -> None:
    """Ring this one phone in ``TEST_DELAY_S`` seconds, if it is still this person's by then."""
    _spawn(_test(device_id, person_id, expected))


def _spawn(coro: Coroutine[None, None, None]) -> None:
    async def run() -> None:
        with suppress(asyncio.CancelledError):
            try:
                await coro
            except Exception as e:  # noqa: BLE001 — nobody waits for it, and the text can quote a row
                logger.error("Push by hand failed: %s", type(e).__name__)

    task = asyncio.create_task(run())
    _later.add(task)
    task.add_done_callback(_later.discard)
