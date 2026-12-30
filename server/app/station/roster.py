"""The station's roster file (``roster-snapshot/1``): who belongs to the brigade.

Who an entry is: whoever has the file's own id, else whoever has another id that the entry lists (they got a new
one from the publisher), else the one person with that name whom the publisher did not know by an id yet.

⚠️ An entry that is not clear by that is a `Conflict`: it changes nothing about anybody it can mean, here and in the
other files (files.py · `held`), until an admin decides. So does one with the name of somebody who would leave by the
same file.

A file is matched once, with the roster as it was when it came (`Case`). Each decision about it is kept, and what
becomes of the roster always follows from that one match and all decisions (`settle`).

Nobody is deleted here. Who left is inactive, and signed out by that (models.py). A partial file takes nobody away.
"""

import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, or_, select, tuple_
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


class Case(BaseModel):
    """One roster file as it was matched when it first came, and what admins decided about it since. People are ids of
    ours."""

    sha256: str
    #: who was on the roster, and everybody's ids
    active: list[str]
    ids: dict[str, dict[str, str]]
    #: whose id at the publisher went to somebody else: no file can list them any more
    lost: list[str]
    #: each clear entry, None = somebody new
    who: dict[str, str | None]
    conflicts: list[Conflict]
    decisions: list[Decision] = []
    #: entry → the new person, once written
    made: dict[str, str] = {}


@dataclass
class Plan:
    """What the roster is by a file and the decisions about it. Nothing is written before ``apply``."""

    who: dict[str, str | None]
    ids: dict[str, dict[str, str]]
    lost: set[str]
    conflicts: list[Conflict]
    leaving: set[str]
    returning: set[str]
    active_before: int
    active_after: int

    @property
    def frozen(self) -> set[str]:
        """⚠️ Whom an open entry can mean, and who is on the roster: nothing about them changes by any file."""
        return {str(p.person_id) for c in self.conflicts for p in c.people if p.active}


def _name(name: str) -> str:
    """Lower case without accents: «Müller  Hans» = «muller hans»."""
    folded = unicodedata.normalize("NFD", " ".join(name.split()).lower())
    return "".join(c for c in folded if unicodedata.category(c) != "Mn")


def _names(entry: Entry) -> set[str]:
    names = {_name(entry.display_name)}
    if entry.first_name and entry.last_name:
        names |= {_name(f"{entry.last_name} {entry.first_name}"), _name(f"{entry.first_name} {entry.last_name}")}
    return names


async def _known(db: AsyncSession) -> tuple[dict[str, Person], dict[str, dict[str, str]]]:
    ids: dict[str, dict[str, str]] = defaultdict(dict)
    for row in await db.scalars(select(Identity)):
        ids[str(row.person_id)][row.provider] = row.external_id
    known = await db.scalars(select(Person).execution_options(populate_existing=True))
    return {str(p.id): p for p in known}, ids


async def match(
    db: AsyncSession, file: RosterSnapshot, sha256: str, open_before: dict[str, list[str]], lost: Iterable[str]
) -> Case:
    """Who each entry is. ``open_before``: the entries that the file before left open, and whom each could mean. ⚠️ One
    of them is not clear only because another one is gone or decided: it takes an id, or an admin's word."""
    known, stored = await _known(db)
    ids = {i: dict(stored.get(i, {})) for i in known}
    gave_away = set(lost) & known.keys()
    owner = {pair: i for i, theirs in ids.items() for pair in theirs.items()}
    by_name: dict[str, set[str]] = defaultdict(set)
    for i, p in known.items():
        by_name[_name(p.display_name)].add(i)
    listed = {entry.external_id for entry in file.people}
    case = Case(
        sha256=sha256,
        active=[i for i, p in known.items() if p.is_active],
        ids=ids,
        lost=sorted(gave_away),
        who={},
        conflicts=[],
    )
    taken: set[str] = set()

    def take(entry: Entry, person_id: str) -> None:
        taken.add(person_id)
        case.who[entry.external_id] = person_id

    def conflict(entry: Entry, reason: Literal["ids", "name"], may_be: Iterable[str]) -> None:
        those = sorted((known[i] for i in set(may_be)), key=lambda p: (p.display_name, str(p.id)))
        if entry.active or any(p.is_active for p in those):
            case.conflicts.append(
                Conflict(
                    external_id=entry.external_id,
                    name=entry.display_name,
                    active=entry.active,
                    reason=reason,
                    people=[MayBe(person_id=p.id, name=p.display_name, active=p.is_active) for p in those],
                )
            )

    def other_ids(entry: Entry, person_id: str) -> bool:
        return any(ids[person_id].get(i.provider, i.external_id) != i.external_id for i in entry.identities)

    def unlisted(person_id: str) -> bool:
        """The publisher knew them, and this file does not list them."""
        own = ids[person_id].get(file.provider)
        return own not in listed if own is not None else person_id in gave_away

    # All ids first, so that no name takes a person whom another entry has by id.
    hits = [{owner[pair] for pair in file.ids(entry) if pair in owner} for entry in file.people]
    claimed = Counter(person_id for those in hits for person_id in those)

    def is_by_id(entry: Entry, person_id: str) -> bool:
        """By the file's own id. By another one only if nobody else in the file can be this person: then the
        publisher gave them a new id."""
        own = ids[person_id].get(file.provider)
        alone = own not in listed and claimed[person_id] == 1
        return (own == entry.external_id or alone) and not other_ids(entry, person_id)

    by_names = []
    for entry, those in zip(file.people, hits, strict=True):
        if not those:
            by_names.append((entry, {i for name in _names(entry) for i in by_name[name]}))
        elif len(those) == 1 and is_by_id(entry, *those):
            take(entry, *those)
        else:
            conflict(entry, "ids", those)

    inactive = {entry.external_id for entry in file.people if not entry.active}
    leaves = {i for external_id, i in case.who.items() if external_id in inactive}
    wanted = Counter(person_id for _entry, same in by_names for person_id in same)
    for entry, same in by_names:
        free = [i for i in same if i not in taken and file.provider not in ids[i] and i not in gave_away]
        # Whom this very file takes away, or leaves out: the entry can be the same person under a new id.
        going = [i for i in same if known[i].is_active and (i in leaves or (i not in taken and unlisted(i)))]
        still = [
            i for i in open_before.get(entry.external_id, ()) if i in known and known[i].is_active and i not in taken
        ]
        sure = not going and not still and len(free) == 1 and wanted[free[0]] == 1 and not other_ids(entry, free[0])
        if sure and (entry.active or not known[free[0]].is_active):
            take(entry, free[0])
        elif free or going or still:
            conflict(entry, "name", [*free, *going, *still])
        elif entry.active:
            case.who[entry.external_id] = None
    return case


def settle(case: Case, file: RosterSnapshot) -> Plan:
    entries = {entry.external_id: entry for entry in file.people}
    who, still_open = dict(case.who), {c.external_id: c for c in case.conflicts}
    left, decided = set(), set()
    for word in case.decisions:
        person_id = str(word.person_id) if word.person_id else None
        del still_open[word.external_id]
        if person_id:
            decided.add(person_id)
        if person_id and word.what == "left":
            left.add(person_id)
            if entries[word.external_id].active:
                person_id = None  # then the entry is somebody else
        who[word.external_id] = person_id

    ids, lost = {i: dict(theirs) for i, theirs in case.ids.items()}, set(case.lost)
    owner = {pair: i for i, theirs in ids.items() for pair in theirs.items()}
    entry_of: dict[str, Entry] = {}
    for external_id, person_id in who.items():
        if person_id in entry_of:
            continue  # listed twice: the first id stays
        for provider, theirs in file.ids(entries[external_id]):
            other = owner.get((provider, theirs))
            if other and other != person_id and ids[other].get(provider) == theirs:
                del ids[other][provider]
                if provider == file.provider:
                    lost.add(other)
        if person_id:
            ids[person_id].update(file.ids(entries[external_id]))
            lost.discard(person_id)
            entry_of[person_id] = entries[external_id]

    # ⚠️ Whom an open entry can mean stays, whatever else the file says. Only an admin's word is more.
    stays = {str(p.person_id) for c in still_open.values() for p in c.people} - decided

    def leaves(person_id: str) -> bool:
        if person_id in left or person_id in stays:
            return person_id in left
        if person_id in entry_of:
            return not entry_of[person_id].active
        return file.complete and (file.provider in case.ids[person_id] or person_id in lost)

    before = set(case.active)
    leaving = {i for i in before if leaves(i)}
    returning = {i for i, entry in entry_of.items() if entry.active and i not in before | left}
    there = (before - leaving) | returning
    conflicts = [
        c.model_copy(update={"people": [p.model_copy(update={"active": str(p.person_id) in there}) for p in c.people]})
        for c in still_open.values()
    ]
    new = sum(1 for external_id, i in who.items() if i is None and entries[external_id].active)
    return Plan(who, ids, lost, conflicts, leaving, returning, len(before), len(there) + new)


async def apply(db: AsyncSession, file: RosterSnapshot, case: Case, todo: Plan) -> None:
    """Write the plan, and into ``case`` who is new. The caller holds the lock of the station's files and commits."""
    known, stored = await _known(db)
    entries = {entry.external_id: entry for entry in file.people}
    want = {i: theirs for i, theirs in todo.ids.items() if i in known}
    for external_id, person_id in todo.who.items():
        entry = entries[external_id]
        person = known.get(person_id or case.made.get(external_id, ""))
        if person is None:
            # after the trial they ring by themselves
            person = Person(display_name=entry.display_name, is_active=entry.active, rings=not settings.trial)
            db.add(person)
            await db.flush()
            case.made[external_id] = str(person.id)
        if str(person.id) != person_id:
            want[str(person.id)] = dict(file.ids(entry))
        person.display_name, person.rank = entry.display_name, entry.rank or person.rank
    for person_id in todo.returning & known.keys():
        person = known[person_id]
        if not person.is_active and person.rings_by is None and not settings.trial:
            person.rings = True  # back after the trial, and no admin ever switched them off
        person.is_active = True
    for person_id in todo.leaving & known.keys():
        known[person_id].is_active = False
    await db.flush()

    changed = {i for i, theirs in want.items() if stored.get(i, {}) != theirs}
    pairs = [pair for i in changed for pair in want[i].items()]
    those = tuple_(Identity.provider, Identity.external_id).in_(pairs)
    mine = Identity.person_id.in_(map(uuid.UUID, changed))
    await db.execute(delete(Identity).where(or_(mine, those)).execution_options(synchronize_session="fetch"))
    db.add_all(
        Identity(person_id=uuid.UUID(i), provider=provider, external_id=external_id)
        for i in changed
        for provider, external_id in want[i].items()
    )
    await db.flush()
    # A link that is on its way can lie in the mailbox of somebody else.
    rebound = {i for i in changed if stored.get(i, {}).items() - want[i].items()}
    rebound |= {str(word.person_id) for word in case.decisions if word.person_id}
    if rebound:
        who = [uuid.UUID(i) for i in rebound]
        await db.scalars(select(Person.id).where(Person.id.in_(who)).order_by(Person.id).with_for_update())
        await db.execute(delete(Invite).where(Invite.person_id.in_(who), Invite.used_at.is_(None)))
        await db.execute(delete(AdminLink).where(AdminLink.person_id.in_(who)))
