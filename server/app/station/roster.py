"""The station's roster file (``roster-snapshot/1``): who belongs to the brigade.

Who an entry is: whoever has the file's own id, else whoever has another id that the entry lists (they got a new
one from the publisher), else the one person with that name whom the publisher did not know by an id yet.

⚠️ An entry that is not clear by that is a `Conflict`: it changes nothing about anybody it can mean, here and in the
other files (files.py · `Unclear`), until an admin decides. So does one with the name of somebody who would leave by
the same file.

Nobody is deleted here. Who left is inactive, and signed out by that (models.py). A partial file takes nobody away.
"""

import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, delete, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AdminLink, Identity, Invite, Person
from ..settings import settings
from .index import Provider, Sha256


class ExternalId(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    external_id: str = Field(min_length=1, max_length=255)


class Entry(BaseModel):
    # An unknown field stops the file: what does not belong here, above all about health, is never stored.
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=255, pattern=r"\S")
    display_name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    rank: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    active: bool = True
    identities: list[ExternalId] = Field(default_factory=list, max_length=8)


class RosterSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_: Literal["roster-snapshot/1"] = Field(alias="schema")
    schema_version: Literal[1] = 1
    generated_at: AwareDatetime
    provider: Provider
    #: False = says nothing about who is not in it
    complete: bool
    count: int = Field(ge=1)
    people: list[Entry] = Field(min_length=1, max_length=5000)

    @model_validator(mode="after")
    def _check(self) -> "RosterSnapshot":
        if self.count != len(self.people):
            raise ValueError("count is not the number of people")
        ids = [pair for entry in self.people for pair in self.ids(entry)]
        if len(set(ids)) != len(ids):
            raise ValueError("an id is used twice")
        if any(len({p for p, _ in self.ids(entry)}) < 1 + len(entry.identities) for entry in self.people):
            raise ValueError("a person has two ids at one provider")
        return self

    def ids(self, entry: Entry) -> list[tuple[str, str]]:
        return [(self.provider, entry.external_id), *((i.provider, i.external_id) for i in entry.identities)]


def placeholder(person_id: uuid.UUID | str) -> str:
    """An id of our own for somebody whom the publisher's ids do not name for sure. No file lists it."""
    return f"~{person_id}"


class MayBe(BaseModel):
    person_id: uuid.UUID
    name: str
    active: bool


class Conflict(BaseModel):
    """An entry that fits nobody for sure. It is not taken, and whom it can mean stays as they are until an admin
    decides (`Decision`)."""

    #: of the entry, by the file's own provider
    external_id: str
    name: str
    #: False: the file says that this person left
    active: bool
    #: ``ids``: its ids belong to several people, or to one who has another id there. ``name``: only the name fits,
    #: to several people or to one who would leave by this file.
    reason: Literal["ids", "name"]
    people: list[MayBe]


class Decision(BaseModel):
    """What an admin says about an entry in conflict. ``same``: it is this person. ``new``: it is none of them.
    ``left``: this person left; an active entry is somebody new. Whoever loses an id by it is judged like everybody
    who is missing from the file."""

    #: ``provider`` and ``used`` of the roster file that the admin saw
    provider: Provider
    sha256: Sha256
    external_id: str = Field(max_length=255)
    what: Literal["same", "new", "left"]
    #: one of ``people``, for ``same`` and ``left``
    person_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _who(self) -> "Decision":
        if (self.person_id is None) != (self.what == "new"):
            raise ValueError("same and left need person_id, new has none")
        return self

    def fits(self, conflict: Conflict) -> bool:
        return conflict.external_id == self.external_id and (
            self.person_id is None or self.person_id in [p.person_id for p in conflict.people]
        )


class DecisionOverError(Exception):
    """The roster is another one by now, or nobody asks that any more."""


@dataclass
class Plan:
    """What a file changes. Nothing is written before ``apply``."""

    #: entry and the person it is, None = somebody new
    people: list[tuple[Entry, Person | None]] = field(default_factory=list)
    leaving: list[Person] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    #: ``(provider, id)`` of each entry in conflict: they name nobody for sure
    unclear_ids: set[tuple[str, str]] = field(default_factory=set)
    #: who loses the publisher's id to somebody else, by a decision
    unlisted: list[Person] = field(default_factory=list)
    #: whose ids a decision changes
    rebound: set[uuid.UUID] = field(default_factory=set)
    active_before: int = 0

    @property
    def active_after(self) -> int:
        there = {p.id for entry, p in self.people if p and entry.active and not p.is_active}
        new = sum(1 for entry, p in self.people if p is None and entry.active)
        return self.active_before - len(self.leaving) + len(there) + new


def _name(name: str) -> str:
    """Lower case without accents: «Müller  Hans» = «muller hans»."""
    folded = unicodedata.normalize("NFD", " ".join(name.split()).lower())
    return "".join(c for c in folded if unicodedata.category(c) != "Mn")


def _names(entry: Entry) -> set[str]:
    names = {_name(entry.display_name)}
    if entry.first_name and entry.last_name:
        names |= {_name(f"{entry.last_name} {entry.first_name}"), _name(f"{entry.first_name} {entry.last_name}")}
    return names


async def _known(db: AsyncSession) -> tuple[list[Person], dict[uuid.UUID, dict[str, str]]]:
    ids: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
    for row in await db.scalars(select(Identity)):
        ids[row.person_id][row.provider] = row.external_id
    return list(await db.scalars(select(Person).execution_options(populate_existing=True))), ids


async def plan(db: AsyncSession, file: RosterSnapshot, decision: Decision | None = None) -> Plan:
    """DecisionOverError when no conflict of this file is the one that was decided."""
    known, ids = await _known(db)
    out = _plan(known, ids, file, None)
    if decision is None:
        return out
    if not any(map(decision.fits, out.conflicts)):
        raise DecisionOverError
    return _plan(known, ids, file, decision)


def _plan(
    known: list[Person], stored: dict[uuid.UUID, dict[str, str]], file: RosterSnapshot, decision: Decision | None
) -> Plan:
    ids = {p.id: dict(stored.get(p.id, {})) for p in known}
    by_name: dict[str, dict[uuid.UUID, Person]] = defaultdict(dict)
    for p in known:
        by_name[_name(p.display_name)][p.id] = p
    listed = {entry.external_id for entry in file.people}
    out = Plan(active_before=sum(p.is_active for p in known))
    taken: set[uuid.UUID] = set()
    held: set[uuid.UUID] = set()
    entries = file.people
    decided = next((p for p in known if decision and p.id == decision.person_id), None)
    chosen: Person | None = None  # who the decided entry is, None = somebody new
    if decision:
        entry = next(e for e in file.people if e.external_id == decision.external_id)
        entries = [e for e in file.people if e is not entry]
        chosen = None if decision.what == "left" and entry.active else decided
        for provider, external_id in file.ids(entry):
            for p in known:
                if p is chosen or ids[p.id].get(provider) != external_id:
                    continue
                out.rebound.add(p.id)
                del ids[p.id][provider]
                if provider == file.provider:
                    ids[p.id][provider] = placeholder(p.id)
                    out.unlisted.append(p)
        if chosen:
            ids[chosen.id].update(file.ids(entry))
        if decided:
            taken.add(decided.id)
            out.rebound.add(decided.id)
        out.people.append((entry, chosen))
    owner = {pair: p for p in known for pair in ids[p.id].items()}

    def take(entry: Entry, person: Person) -> None:
        taken.add(person.id)
        out.people.append((entry, person))

    def conflict(entry: Entry, reason: Literal["ids", "name"], may_be: Iterable[Person]) -> None:
        those = sorted(may_be, key=lambda p: p.display_name)
        held.update(p.id for p in those)
        if entry.active or any(p.is_active for p in those):
            out.unclear_ids.update(file.ids(entry))
            out.conflicts.append(
                Conflict(
                    external_id=entry.external_id,
                    name=entry.display_name,
                    active=entry.active,
                    reason=reason,
                    people=[MayBe(person_id=p.id, name=p.display_name, active=p.is_active) for p in those],
                )
            )

    def other_ids(entry: Entry, person: Person) -> bool:
        return any(ids[person.id].get(i.provider, i.external_id) != i.external_id for i in entry.identities)

    # All ids first, so that no name takes a person whom another entry has by id.
    hits = [{owner[pair].id: owner[pair] for pair in file.ids(entry) if pair in owner} for entry in entries]
    claimed = Counter(person_id for those in hits for person_id in those)

    def is_by_id(entry: Entry, person: Person) -> bool:
        """By the file's own id. By another one only if nobody else in the file can be this person: then the
        publisher gave them a new id."""
        own = ids[person.id].get(file.provider)
        alone = own not in listed and claimed[person.id] == 1
        return (own == entry.external_id or alone) and not other_ids(entry, person)

    by_names = []
    for entry, those in zip(entries, hits, strict=True):
        person = next(iter(those.values()), None)
        if person is None:
            by_names.append((entry, {i: p for name in _names(entry) for i, p in by_name[name].items()}))
        elif len(those) == 1 and is_by_id(entry, person):
            take(entry, person)
        else:
            conflict(entry, "ids", those.values())

    leaves = {p.id for entry, p in out.people if p and not entry.active}
    wanted = Counter(person_id for _entry, same in by_names for person_id in same)
    for entry, same in by_names:
        free = [p for i, p in same.items() if i not in taken and file.provider not in ids[i]]
        # Whom this very file takes away, or leaves out: the entry can be the same person under a new id.
        going = [
            p
            for i, p in same.items()
            if p.is_active
            and (i in leaves or (i not in taken and ids[i].get(file.provider, entry.external_id) not in listed))
        ]
        sure = not going and len(free) == 1 and wanted[free[0].id] == 1 and not other_ids(entry, free[0])
        if sure and (entry.active or not free[0].is_active):
            take(entry, free[0])
        elif free or going:
            conflict(entry, "name", [*free, *going])
        elif entry.active:
            out.people.append((entry, None))

    # ⚠️ Whom an unclear entry can mean stays, whatever else the file says. Only an admin's word is more.
    if decided:
        held.discard(decided.id)
    out.people = [(entry, p) for entry, p in out.people if p is None or entry.active or p.id not in held]
    out.leaving = [p for entry, p in out.people if p and p.is_active and not entry.active]
    if decided and decided.is_active and chosen is None and decided not in out.leaving:
        out.leaving.append(decided)
    if file.complete:
        for p in known:
            own = ids[p.id].get(file.provider)
            if p.is_active and own is not None and own not in listed and p.id not in taken | held:
                out.leaving.append(p)
    return out


async def _give_ids(db: AsyncSession, person: Person, pairs: list[tuple[str, str]]) -> None:
    """These ids are this person's from now on, and nobody else's."""
    theirs = and_(Identity.person_id == person.id, Identity.provider.in_([provider for provider, _ in pairs]))
    those = tuple_(Identity.provider, Identity.external_id).in_(pairs)
    await db.execute(delete(Identity).where(or_(theirs, those)).execution_options(synchronize_session="fetch"))
    db.add_all(Identity(person_id=person.id, provider=provider, external_id=ext) for provider, ext in pairs)
    await db.flush()


def _new(entry: Entry) -> Person:
    return Person(display_name=entry.display_name, rank=entry.rank, is_active=entry.active, rings=not settings.trial)


async def apply(db: AsyncSession, file: RosterSnapshot, todo: Plan) -> None:
    """Write the plan. The caller holds the lock of the station's files and commits."""
    _, ids = await _known(db)
    for loser in todo.unlisted:
        await _give_ids(db, loser, [(file.provider, placeholder(loser.id))])
    # in one order, like every other lock of people (crew/people.py · ``lock``)
    for entry, person in sorted(todo.people, key=lambda pair: str(pair[1].id) if pair[1] else ""):
        if person is None:
            db.add(person := _new(entry))
            await db.flush()
        else:
            person.display_name, person.rank = entry.display_name, entry.rank or person.rank
            if entry.active and not person.is_active and person.rings_by is None and not settings.trial:
                person.rings = True  # back after the trial, and no admin ever switched them off
            person.is_active = entry.active
        if new := [pair for pair in file.ids(entry) if pair not in ids[person.id].items()]:
            await _give_ids(db, person, new)
    for person in todo.leaving:
        person.is_active = False
    await db.flush()
    if todo.rebound:
        # A link that is on its way can lie in the mailbox of somebody else.
        await db.scalars(select(Person.id).where(Person.id.in_(todo.rebound)).order_by(Person.id).with_for_update())
        await db.execute(delete(Invite).where(Invite.person_id.in_(todo.rebound), Invite.used_at.is_(None)))
        await db.execute(delete(AdminLink).where(AdminLink.person_id.in_(todo.rebound)))
