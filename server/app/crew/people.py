"""People and groups as the crew module sees them: the roster plus the station's published files."""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, delete, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import execute_dml
from ..models import PERSONAL_SECRETS, Device, Invite, InviteClick, Person, PhoneSession
from ..station import files
from .schemas import TargetGroup

#: The group whose members may write messages.
OFFICERS_KEY = "officers"
#: How long a click on «Einladen» is remembered, so that its late repeat makes no new link.
KEEP_CLICKS = timedelta(days=400)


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


def targets(groups: Iterable[Group]) -> list[TargetGroup]:
    """The groups as a page or a program offers them."""
    return [TargetGroup(key=g.key, name=g.name, short=g.short, kind=g.kind, people=len(g.members)) for g in groups]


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


def phone_rings(device: Device) -> bool:
    """An alarm reaches this phone and it is loud – by what the phone says about itself."""
    heard = device.checks.get("notifications") and device.checks.get("loud")
    return bool(device.push_token and heard and not device.muted)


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


async def end_phones(db: AsyncSession, person_id: uuid.UUID, device_id: str | None = None) -> bool:
    """End one phone of this person, or everything they are signed in on: the session with its push
    token and text key. The rest that a lost phone may hold goes in both cases (``PERSONAL_SECRETS``).
    False = this person has no such phone.
    """
    await lock(db, [person_id])
    sessions = delete(PhoneSession).where(PhoneSession.person_id == person_id)
    if device_id is not None:
        phone = select(Device.session_id).where(Device.id == device_id, Device.person_id == person_id)
        sessions = sessions.where(PhoneSession.id.in_(phone.scalar_subquery()))
    done = await execute_dml(db, sessions.execution_options(synchronize_session=False))
    if device_id is not None and not done.rowcount:
        return False
    for table in PERSONAL_SECRETS:
        await execute_dml(
            db, delete(table).where(table.person_id == person_id).execution_options(synchronize_session=False)
        )
    return True


async def clean_up(db: AsyncSession) -> None:
    """Remove the sessions that ran out, with their phones. For who left the roster it repeats what
    their change already did (models.py · ``_sign_out_who_left``). The caller commits.
    """
    now = datetime.now(UTC)
    clicks = delete(InviteClick).where(InviteClick.created_at < now - KEEP_CLICKS)
    await execute_dml(db, clicks.execution_options(synchronize_session=False))
    # an old link stays a while: a click sent again learns that it was used
    dead_link = Invite.expires_at < now - timedelta(days=30)
    old = select(PhoneSession.person_id).where(PhoneSession.expires_at <= now)
    left = select(Person.id).where(Person.is_active.is_(False))
    tables = (PhoneSession, *PERSONAL_SECRETS)
    those = union(
        old,
        select(Invite.person_id).where(dead_link),
        *(select(t.person_id).where(t.person_id.in_(left)) for t in tables),
    )
    who = (await db.execute(those)).scalars().all()
    if not who:
        return
    gone = set(who) - await lock(db, who)
    for stmt in (
        delete(PhoneSession).where(PhoneSession.person_id.in_(who), PhoneSession.expires_at <= now),
        delete(Invite).where(Invite.person_id.in_(who), dead_link),
        *(delete(t).where(t.person_id.in_(gone)) for t in tables),
    ):
        await execute_dml(db, stmt.execution_options(synchronize_session=False))
