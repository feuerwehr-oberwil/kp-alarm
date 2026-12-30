"""People and groups as the crew module sees them: the roster plus the station's published files."""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args

from sqlalchemy import Select, delete, select, union, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import execute_dml
from ..models import (
    OF_MEMBERS,
    PERSONAL_SECRETS,
    AdminLink,
    AdminSession,
    Device,
    EndedSession,
    Invite,
    InviteClick,
    Notice,
    Person,
    PhoneSession,
    end_sessions,
)
from ..station import files

#: The group whose members may write messages.
OFFICERS_KEY = "officers"
#: Best first. ``ready``: it rings. ``shown_only``: an iPhone that shows the alarm, with a tone only while its ring
#: switch is on. ``unknown``: it did not say, or long ago. ``silent``: no alarm is heard there.
PhoneState = Literal["ready", "shown_only", "unknown", "silent"]
#: How long the word of a phone about itself counts, when nobody asks it.
CHECKED_FOR = timedelta(days=30)
#: How long a phone that is asked every day may say nothing. ⚠️ And no phone counts as out of touch before the server
#: watched it for so long (``Device.watched_since``), and waited ``ASKED_FOR`` for the answer to its question.
SILENT_AFTER = timedelta(days=3)
ASKED_FOR = timedelta(days=1)
#: How long a click on «Einladen» is remembered, so that its late repeat makes no new link.
KEEP_CLICKS = timedelta(days=400)
#: How long the server knows that a session was ended.
KEEP_ENDED = timedelta(days=400)
#: longer than any notice waits before it goes out again
KEEP_NOTICES = timedelta(days=60)
#: How long somebody who left the roster stays stored, with their answers to old alarms.
KEEP_LEAVERS = timedelta(days=400)


@dataclass(frozen=True)
class Group:
    key: str
    name: str
    short: str | None
    codes: list[str]
    kind: str
    #: people on the roster only
    members: frozenset[uuid.UUID]
    #: ids of members whom nobody on the roster has
    unknown: frozenset[str]

    @property
    def officers(self) -> bool:
        return self.kind == "function" and self.key == OFFICERS_KEY


async def lock(db: AsyncSession, person_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Lock these people's rows and return who of them is on the roster.

    Everything that gives or takes access starts here, before any other lock, and then looks again
    at what it relies on. One statement in one order, so two calls wait and never block each other.
    """
    rows = await db.execute(
        select(Person.id, Person.is_active)
        .where(Person.id.in_(set(person_ids)))
        .order_by(Person.id)
        # key_share: a new row that only points to the person does not have to wait
        .with_for_update(key_share=True)
    )
    return {person_id for person_id, active in rows if active}


async def groups(db: AsyncSession) -> list[Group]:
    row = await files.stored(db, "groups")
    if row is None:
        return []
    who = await files.on_roster(db, row.people)
    return [
        Group(
            key=g["key"],
            name=g["name"],
            short=g["short"],
            codes=g["codes"],
            kind=g["kind"],
            members=frozenset(who[m] for m in g["members"] if m in who),
            unknown=frozenset(g["members"]) - row.people.keys(),
        )
        for g in row.doc["groups"]
    ]


async def emails(db: AsyncSession) -> dict[uuid.UUID, str]:
    """Addresses for the invitation. Never part of an answer to a member or to a machine."""
    row = await files.stored(db, "contacts")
    if row is None:
        return {}
    who = await files.on_roster(db, row.people)
    return {who[p["external_id"]]: p["email"] for p in row.doc["people"] if p["external_id"] in who}


def _needed(device: Device) -> tuple[str, ...]:
    """The checks without which nobody hears an alarm on this phone."""
    return ("notifications",) if device.platform == "ios" else ("notifications", "loud", "battery")


def phone_rings(device: Device) -> bool:
    """An alarm reaches this phone and makes a tone there, by what the phone says about itself. ⚠️ An iPhone
    without Apple's critical alerts (``loud``) counts: it rings while its ring switch is on. In doubt False: then a
    group that nobody could hear rings everybody."""
    return bool(device.push_token and not device.muted and all(device.checks.get(c) for c in _needed(device)))


def out_of_touch(device: Device, now: datetime) -> bool:
    """So long without a word that nobody can say whether it still rings. A phone is only expected to speak up by
    itself once it was asked (crew/watch.py), so a server that stood still for days calls nobody silent."""
    asked = device.asked_since
    waits = asked is not None and device.last_seen_at < asked < now - ASKED_FOR
    # without a token the push service knows it no more: there is nothing to ask
    quiet = SILENT_AFTER if waits or not device.push_token else CHECKED_FOR
    return device.last_seen_at < now - quiet and device.watched_since < now - SILENT_AFTER


def phone_state(device: Device, *, missed: bool = False) -> PhoneState:
    """The word for the pages. It decides nothing about an alarm: that is ``phone_rings``. ``missed``: it did not
    confirm the last alarms (crew/devices.py)."""
    if missed or not device.push_token or device.muted or any(device.checks.get(c) is False for c in _needed(device)):
        return "silent"
    if not phone_rings(device) or out_of_touch(device, datetime.now(UTC)):
        return "unknown"
    return "ready" if device.checks.get("loud") else "shown_only"


def best_state(states: Iterable[PhoneState]) -> PhoneState | None:
    """Of one person's phones; None = they have none."""
    return min(states, key=get_args(PhoneState).index, default=None)


def all_muted(phones: Iterable[Device]) -> bool:
    """Of one person's live phones: each one that could receive an alarm is switched off by the member."""
    able = [d.muted for d in phones if d.push_token]
    return bool(able) and all(able)


def muted_among(phones: Iterable[Device]) -> set[uuid.UUID]:
    """Of the owners of these live phones: who switched the alarms off on all of theirs."""
    of: dict[uuid.UUID, list[Device]] = defaultdict(list)
    for device in phones:
        of[device.person_id].append(device)
    return {person_id for person_id, theirs in of.items() if all_muted(theirs)}


def live_phones() -> Select[Device]:
    """The phones whose session is still good. A phone without one shows its member nothing."""
    return (
        select(Device)
        .join(PhoneSession, PhoneSession.id == Device.session_id)
        .where(PhoneSession.expires_at > datetime.now(UTC))
        .order_by(Device.created_at)
    )


async def end_phones(
    db: AsyncSession, person_id: uuid.UUID, device_id: str | None = None, session_id: uuid.UUID | None = None
) -> bool:
    """End one phone of this person, one session (a browser has no phone), or everything they are signed in on, the
    admin page too. A phone goes with its push token and text key, and with its session unless another phone hangs on
    that. The rest that a lost phone may hold goes in each
    case (``PERSONAL_SECRETS``). False = this person has no such phone or session.
    """
    await lock(db, [person_id])
    which = [PhoneSession.person_id == person_id]
    if device_id is not None:
        phone = delete(Device).where(Device.id == device_id, Device.person_id == person_id)
        ended = phone.returning(Device.session_id).execution_options(synchronize_session=False)
        if (session_id := await db.scalar(ended)) is None:
            return False
        which.append(PhoneSession.id.not_in(select(Device.session_id)))
    if session_id is not None:
        which.append(PhoneSession.id == session_id)
    everywhere = session_id is None
    done = await execute_dml(db, end_sessions(*which))
    if device_id is None and not everywhere and not done.rowcount:
        return False
    gone = [delete(t).where(t.person_id == person_id) for t in PERSONAL_SECRETS]
    if everywhere:
        gone += [delete(t).where(t.person_id == person_id) for t in (AdminLink, AdminSession)]
    for stmt in gone:
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
    return True


async def clean_up(db: AsyncSession) -> None:
    """Remove the sessions that ran out, with their phones, and who left long ago with everything of theirs. For who
    left since it repeats what their change already did (models.py). The caller commits.
    """
    now = datetime.now(UTC)
    inactive = Person.is_active.is_(False)
    for stmt in (
        update(Person).where(inactive, Person.left_at.is_(None)).values(left_at=now, admin=False),
        delete(Person).where(inactive, Person.left_at < now - KEEP_LEAVERS),
    ):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
    clicks = delete(InviteClick).where(InviteClick.created_at < now - KEEP_CLICKS)
    await execute_dml(db, clicks.execution_options(synchronize_session=False))
    # an old link stays a while: a click sent again learns that it was used
    dead_link = Invite.expires_at < now - timedelta(days=30)
    old = select(PhoneSession.person_id).where(PhoneSession.expires_at <= now)
    left = select(Person.id).where(inactive)
    tables = (PhoneSession, *OF_MEMBERS)
    ended = delete(EndedSession).where(EndedSession.ended_at < now - KEEP_ENDED)
    await execute_dml(db, ended.execution_options(synchronize_session=False))
    told = delete(Notice).where(Notice.tried_at < now - KEEP_NOTICES)
    await execute_dml(db, told.execution_options(synchronize_session=False))
    those = union(
        old,
        select(Invite.person_id).where(dead_link),
        *(select(t.person_id).where(t.person_id.in_(left)) for t in tables),
    )
    who = (await db.execute(those)).scalars().all()
    if not who:
        return
    gone = set(who) - await lock(db, who)
    await execute_dml(db, end_sessions(PhoneSession.person_id.in_(who), PhoneSession.expires_at <= now))
    await execute_dml(db, end_sessions(PhoneSession.person_id.in_(gone)))
    for stmt in (
        delete(Invite).where(Invite.person_id.in_(who), dead_link),
        *(delete(t).where(t.person_id.in_(gone)) for t in OF_MEMBERS),
    ):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
