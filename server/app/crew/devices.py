"""The phones of the members."""

from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import String, cast, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import execute_dml
from ..models import Device, Receipt
from ..refusals import Refusal
from ..sending.tables import SendPush
from . import people
from .auth import Member, hold
from .schemas import DeviceIn, DeviceOut, ReceiptIn

#: More phones than anybody carries; the bound keeps one session from filling the table.
MAX_DEVICES = 10

#: So many alarms in a row without a word of the phone, and it counts as silent.
MISSED = 2
MISSED_WITHIN = timedelta(days=90)
#: an alarm goes to a phone for so long, then its receipt is missing
ANSWERS_WITHIN = timedelta(minutes=15)

#: nobody is gone for longer; the phones have the same limit (CrewStore.kt, CrewBox.swift)
MUTED_AT_MOST = timedelta(days=14)

#: without a code: the phone tries again
_again = HTTPException(status.HTTP_409_CONFLICT, "Bitte nochmals versuchen")


def device_out(device: Device, missed: Collection[str]) -> DeviceOut:
    """``missed``: of ``missed_alarms``."""
    return DeviceOut(
        id=device.id,
        platform=device.platform,
        model=device.model,
        app_version=device.app_version,
        build=device.build,
        proto=device.proto,
        checks=device.checks,
        state=people.phone_state(device, missed=device.id in missed),
        rings=people.phone_rings(device),
        registered=device.push_token is not None,
        muted=device.off,
        created_at=device.created_at,
        last_seen_at=device.last_seen_at,
        last_rang_at=device.last_rang_at,
    )


async def missed_alarms(db: AsyncSession, devices: Iterable[Device]) -> set[str]:
    """Which of these phones confirmed none of the last ``MISSED`` alarms that Google took for them. Tests count: so a
    member who rings their own phone can prove that it works again."""
    now = datetime.now(UTC)
    pushed = (
        select(
            SendPush.device_id,
            SendPush.alarm_id,
            func.row_number().over(partition_by=SendPush.device_id, order_by=func.max(SendPush.at).desc()).label("nth"),
        )
        # not what went to this phone when it was somebody else's
        .join(Device, (Device.id == SendPush.device_id) & (cast(Device.person_id, String) == SendPush.person_id))
        .where(
            SendPush.device_id.in_([d.id for d in devices]),
            SendPush.at >= Device.created_at,
            SendPush.at.between(now - MISSED_WITHIN, now - ANSWERS_WITHIN),
            SendPush.kind.in_(("alarm", "test")),
            SendPush.outcome == "sent",
        )
        .group_by(SendPush.device_id, SendPush.alarm_id)
        .subquery()
    )
    said = (Receipt.alarm_id == pushed.c.alarm_id) & (Receipt.device_id == pushed.c.device_id)
    rows = await db.scalars(
        select(pushed.c.device_id)
        .outerjoin(Receipt, said)
        .where(pushed.c.nth <= MISSED)
        .group_by(pushed.c.device_id)
        .having(func.count(func.distinct(pushed.c.alarm_id)) == MISSED, func.count(Receipt.device_id) == 0)
    )
    return set(rows)


async def shown(db: AsyncSession, devices: Sequence[Device]) -> list[DeviceOut]:
    missed = await missed_alarms(db, devices)
    return [device_out(d, missed) for d in devices]


async def heard(db: AsyncSession, member: Member, receipts: Iterable[ReceiptIn]) -> None:
    """Receipts that count (``alarms.receive``) are a word of the phone too: it is there, and it rang."""
    now, rang = datetime.now(UTC), dict[str, datetime | None]()
    for r in receipts:
        best = rang.get(r.device_id)
        rang[r.device_id] = max(filter(None, (best, min(r.received_at, now) if r.rang else None)), default=None)
    for device_id, at in sorted(rang.items()):
        mine = update(Device).where(Device.id == device_id, Device.person_id == member.person.id)
        stmt = mine.values(last_seen_at=now, last_rang_at=func.greatest(Device.last_rang_at, at))
        await execute_dml(db, stmt.execution_options(synchronize_session=False))


async def of_person(db: AsyncSession, member: Member) -> list[Device]:
    rows = await db.execute(people.live_phones().where(Device.person_id == member.person.id))
    return list(rows.scalars())


async def own(db: AsyncSession, member: Member, device_id: str) -> Device:
    device = await db.get(Device, device_id)
    if device is None or device.person_id != member.person.id:
        raise Refusal(status.HTTP_404_NOT_FOUND, "phone_unknown", "Gerät nicht gefunden")
    return device


async def register(db: AsyncSession, member: Member, device_id: str, body: DeviceIn) -> Device:
    """Create or renew this phone. The app calls it at every start.

    A phone somebody else is signed in on is only taken over by whoever holds its push token, i.e. by
    the phone itself; knowing its id is not enough to silence another member.

    Without a token the stored one stays: the phone could not read it this time, and the old one may
    well ring. It goes when the phone signs out, an admin ends it, or the push service refuses it.
    """
    this = Device.id == device_id
    owners = select(Device.person_id).where(
        or_(this, Device.push_token == body.push_token) if body.push_token else this
    )
    held = {member.person.id, *(await db.execute(owners)).scalars()}
    await hold(db, member, *held)
    if set((await db.execute(owners)).scalars()) - held:
        raise _again  # another person's phone since the first look
    device = await db.get(Device, device_id, populate_existing=True)
    itself = device is not None and device.push_token is not None and device.push_token == body.push_token
    if device is not None and device.person_id != member.person.id and not itself:
        raise Refusal(status.HTTP_409_CONFLICT, "phone_of_another", "Dieses Gerät gehört zu einer anderen Anmeldung")
    if body.push_token:
        # one token is one phone: an older entry of it would ring it twice
        await execute_dml(
            db,
            delete(Device)
            .where(Device.push_token == body.push_token, Device.id != device_id)
            .execution_options(synchronize_session=False),
        )
    now = datetime.now(UTC)
    if device is None:
        if len(await of_person(db, member)) >= MAX_DEVICES:
            raise Refusal(status.HTTP_409_CONFLICT, "too_many_phones", "Zu viele Geräte – bitte eines abmelden")
        device = Device(id=device_id, muted=False, created_at=now, watched_since=now)
        db.add(device)
    elif device.person_id != member.person.id:
        # those were the other member's
        device.muted, device.muted_until, device.created_at, device.watched_since = False, None, now, now
        device.model = device.last_rang_at = device.last_check_at = device.asked_since = None
    if body.muted is not None:
        device.muted = body.muted
        ends = body.muted_until if body.muted else None
        device.muted_until = ends and min(ends, now + MUTED_AT_MOST)
    device.person_id, device.session_id = member.person.id, member.session.id
    device.platform, device.app_version = body.platform, body.app_version
    device.model = body.model or device.model
    if body.push_token and body.push_token != device.push_token:
        device.refused_at = None
    device.build, device.proto = body.build, body.proto
    device.push_token, device.payload_key = body.push_token or device.push_token, body.payload_key
    device.checks = body.checks.model_dump()
    device.last_seen_at = now
    try:
        await db.flush()
    except IntegrityError as e:
        # The same phone or token registered at the same moment. The app registers at every start.
        raise _again from e
    return device


async def forget_token(db: AsyncSession, device_id: str, push_token: str) -> None:
    """The push service called it dead. A newer token of the same phone stays."""
    owners = select(Device.person_id).where(Device.id == device_id)
    await people.lock(db, (await db.execute(owners)).scalars().all())
    await execute_dml(
        db,
        update(Device)
        .where(Device.id == device_id, Device.push_token == push_token)
        .values(push_token=None, refused_at=func.coalesce(Device.refused_at, func.now()))
        .execution_options(synchronize_session=False),
    )
