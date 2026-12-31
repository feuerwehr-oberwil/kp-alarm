"""The station's roster file (``roster-snapshot/1``): who belongs to the brigade.

Who an entry is: whoever has the file's own id, else whoever has another id that the entry lists (they got a new
one from the publisher), else the one person with that name whom the publisher did not know by an id yet.

⚠️ An entry that is not clear by that is a `Conflict`, and so is one with the name of somebody who would leave by the
same file. One of them holds the whole file, and with it the groups and the contacts (files.py), until an admin decided
each. The decisions are kept beside the file, and it is planned once with all of them (`Case.settle`).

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
    """An entry that fits nobody for sure. An admin decides (`Decision`)."""

    #: of the entry, and whose id it is
    provider: Provider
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

    #: ``provider`` of the conflict, and ``sha256`` of the held file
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


class Decided(Decision):
    """As it is kept until the roster is applied, with what the admin saw."""

    entry: Entry
    may_be: list[uuid.UUID]


class DecisionError(Exception):
    """This decision cannot be taken, and nothing changed."""

    def __init__(self, why: Literal["over", "unreadable", "taken", "still_there", "nobody_left"]) -> None:
        super().__init__(why)
        #: ``over``: the file is another one by now, or nobody asks that any more. ``taken``: another entry is this
        #: person already. ``still_there``: who left by this is active by another entry.
        self.why = why


@dataclass
class Plan:
    """What the roster is by a file and all decisions about it. Nothing is written before ``apply``."""

    #: our id → their entry
    people: dict[str, Entry]
    new: list[Entry]
    ids: dict[str, dict[str, str]]
    #: whose id at the publisher went to somebody else: no file can list them any more
    lost: set[str]
    leaving: set[str]
    returning: set[str]
    active_before: int
    active_after: int


@dataclass
class Case:
    """A roster file beside the roster as it is. People are ids of ours."""

    file: RosterSnapshot
    known: dict[str, Person]
    ids: dict[str, dict[str, str]]
    lost: set[str]
    #: each clear entry, None = somebody new
    who: dict[str, str | None]
    conflicts: list[Conflict]

    def _objection(self, words: Iterable[Decision]) -> Literal["taken", "still_there"] | None:
        """Why these decisions cannot be true together. An entry that says somebody left yields to ``same``."""
        active = {e.external_id for e in self.file.people if e.active}
        there = {i for external_id, i in self.who.items() if i and external_id in active}
        same = [(str(w.person_id), w.external_id in active) for w in words if w.what == "same"]
        if len({i for i, _ in same}) < len(same) or there & {i for i, _ in same}:
            return "taken"
        there |= {i for i, stays in same if stays}
        return "still_there" if there & {str(w.person_id) for w in words if w.what == "left"} else None

    def still_open(self, words: Iterable[Decision]) -> int:
        return len({c.external_id for c in self.conflicts} - {w.external_id for w in words})

    def recall(self, words: Iterable[Decided]) -> list[Decided]:
        """Those that hold for this file too: about the same entry, word for word, which can mean nobody else now."""
        entries, out = {e.external_id: e for e in self.file.people}, list[Decided]()
        may_be = {c.external_id: {p.person_id for p in c.people} for c in self.conflicts}
        for word in words:
            now = may_be.get(word.external_id, set())
            fits = now and now <= set(word.may_be) and (word.person_id is None or word.person_id in now)
            same = word.provider == self.file.provider and word.entry == entries.get(word.external_id)
            if fits and same and not self._objection([*out, word]):
                out.append(word)
        return out

    def decide(self, word: Decision, before: Iterable[Decided]) -> list[Decided]:
        """All decisions with this one. The last word about an entry counts."""
        others = [w for w in before if w.external_id != word.external_id]
        conflict = next((c for c in self.conflicts if c.external_id == word.external_id), None)
        may_be = [p.person_id for p in conflict.people] if conflict else []
        if conflict is None or (word.person_id and word.person_id not in may_be):
            raise DecisionError("over")
        if why := self._objection([*others, word]):
            raise DecisionError(why)
        entry = next(e for e in self.file.people if e.external_id == word.external_id)
        return [*others, Decided(**word.model_dump(), entry=entry, may_be=may_be)]

    def settle(self, words: Iterable[Decision]) -> Plan:
        """With a decision about each conflict, in whatever order they came."""
        file, entries, said = self.file, {e.external_id: e for e in self.file.people}, {w.external_id: w for w in words}
        people = {i: entries[external_id] for external_id, i in self.who.items() if i}
        new, left = [entries[external_id] for external_id, i in self.who.items() if i is None], set()
        for conflict in self.conflicts:
            word, entry = said[conflict.external_id], entries[conflict.external_id]
            person_id = str(word.person_id)
            if word.what == "same":
                people[person_id] = entry
            elif word.what == "left":
                left.add(person_id)
            if word.what == "left" and not entry.active:
                people.setdefault(person_id, entry)
            elif word.what != "same":
                new.append(entry)

        ids, lost = {i: dict(theirs) for i, theirs in self.ids.items()}, set(self.lost)
        given = {pair for entry in (*people.values(), *new) for pair in file.ids(entry)}
        for person_id, theirs in ids.items():
            mine = file.ids(people[person_id]) if person_id in people else []
            for provider, _ in given.intersection(theirs.items()).difference(mine):
                del theirs[provider]
                if provider == file.provider:
                    lost.add(person_id)
            theirs.update(mine)
        lost -= people.keys()

        def leaves(person_id: str) -> bool:
            if person_id in left or person_id in people:
                return person_id in left or not people[person_id].active
            return file.complete and (file.provider in self.ids[person_id] or person_id in lost)

        before = {i for i, p in self.known.items() if p.is_active}
        leaving = {i for i in before if leaves(i)}
        returning = {i for i, entry in people.items() if entry.active} - before
        after = len(before) - len(leaving) + len(returning) + sum(e.active for e in new)
        return Plan(people, new, ids, lost, leaving, returning, len(before), after)


def _name(name: str) -> str:
    """Lower case without accents: «Müller  Hans» = «muller hans»."""
    folded = unicodedata.normalize("NFD", " ".join(name.split()).lower())
    return "".join(c for c in folded if unicodedata.category(c) != "Mn")


def _names(entry: Entry) -> set[str]:
    names = {_name(entry.display_name)}
    if entry.first_name and entry.last_name:
        names |= {_name(f"{entry.last_name} {entry.first_name}"), _name(f"{entry.first_name} {entry.last_name}")}
    return names


async def match(db: AsyncSession, file: RosterSnapshot, lost: Iterable[str]) -> Case:
    """Who each entry is. ``lost``: as the roster before left it (`Plan`)."""
    known = {str(p.id): p for p in await db.scalars(select(Person).execution_options(populate_existing=True))}
    ids: dict[str, dict[str, str]] = {i: {} for i in known}
    for row in await db.scalars(select(Identity)):
        ids[str(row.person_id)][row.provider] = row.external_id
    gave_away = set(lost) & known.keys()
    owner = {pair: i for i, theirs in ids.items() for pair in theirs.items()}
    by_name: dict[str, set[str]] = defaultdict(set)
    for i, p in known.items():
        by_name[_name(p.display_name)].add(i)
    listed = {entry.external_id for entry in file.people}
    case = Case(file, known, ids, gave_away, who={}, conflicts=[])
    taken: set[str] = set()

    def take(entry: Entry, person_id: str) -> None:
        taken.add(person_id)
        case.who[entry.external_id] = person_id

    def conflict(entry: Entry, reason: Literal["ids", "name"], may_be: Iterable[str]) -> None:
        those = sorted((known[i] for i in set(may_be)), key=lambda p: (p.display_name, str(p.id)))
        if entry.active or any(p.is_active for p in those):
            case.conflicts.append(
                Conflict(
                    provider=file.provider,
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
        sure = not going and len(free) == 1 and wanted[free[0]] == 1 and not other_ids(entry, free[0])
        if sure and (entry.active or not known[free[0]].is_active):
            take(entry, free[0])
        elif free or going:
            conflict(entry, "name", [*free, *going])
        elif entry.active:
            case.who[entry.external_id] = None
    return case


async def apply(db: AsyncSession, case: Case, todo: Plan, words: Iterable[Decision]) -> None:
    """Write the plan. The caller holds the lock of the station's files and commits."""
    want = dict(todo.ids)
    for entry in todo.new:
        # after the trial they ring by themselves
        person = Person(
            display_name=entry.display_name,
            first_name=entry.first_name,
            rank=entry.rank,
            is_active=entry.active,
            rings=not settings.trial,
        )
        db.add(person)
        await db.flush()
        want[str(person.id)] = dict(case.file.ids(entry))
    for person_id, entry in todo.people.items():
        person = case.known[person_id]
        person.display_name, person.first_name = entry.display_name, entry.first_name
        person.rank = entry.rank or person.rank
    for person_id in todo.returning:
        person = case.known[person_id]
        if person.rings_by is None and not settings.trial:
            person.rings = True  # back after the trial, and no admin ever switched them off
        person.is_active = True
    for person_id in todo.leaving:
        case.known[person_id].is_active = False
    await db.flush()

    changed = {i for i, theirs in want.items() if case.ids.get(i, {}) != theirs}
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
    rebound = {i for i in changed if case.ids.get(i, {}).items() - want[i].items()}
    rebound |= {str(word.person_id) for word in words if word.person_id}
    if rebound:
        who = [uuid.UUID(i) for i in rebound]
        await db.scalars(select(Person.id).where(Person.id.in_(who)).order_by(Person.id).with_for_update())
        await db.execute(delete(Invite).where(Invite.person_id.in_(who), Invite.used_at.is_(None)))
        await db.execute(delete(AdminLink).where(AdminLink.person_id.in_(who)))
