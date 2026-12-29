"""The station's roster file (``roster-snapshot/1``): who belongs to the brigade.

Who an entry is: whoever has the file's own id, else whoever has another id that the entry lists, else the one
person with that name whom the publisher did not know by an id yet. An entry that fits two people, or a person
who has another id there, is left out and counted: a wrong link would last. An id never changes by itself.

Nobody is deleted. Who left is inactive, and signed out by that (models.py). A partial file takes nobody away.
"""

import unicodedata
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Identity, Person
from .index import Provider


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


@dataclass
class Plan:
    """What a file changes. Nothing is written before ``apply``."""

    #: entry and the person it is, None = somebody new
    people: list[tuple[Entry, Person | None]] = field(default_factory=list)
    leaving: list[Person] = field(default_factory=list)
    #: entries that fit nobody for sure
    unclear: int = 0
    active_before: int = 0

    @property
    def active_after(self) -> int:
        there = {p.id for entry, p in self.people if p and entry.active and not p.is_active}
        new = sum(1 for entry, p in self.people if p is None)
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


async def plan(db: AsyncSession, file: RosterSnapshot) -> Plan:
    known, ids = await _known(db)
    owner = {pair: p for p in known for pair in ids[p.id].items()}
    by_name: dict[str, list[Person]] = defaultdict(list)
    for p in known:
        by_name[_name(p.display_name)].append(p)
    out = Plan(active_before=sum(p.is_active for p in known))
    taken: set[uuid.UUID] = set()

    def clashes(entry: Entry, person: Person) -> bool:
        return any(ids[person.id].get(provider, ext) != ext for provider, ext in file.ids(entry))

    # All ids first, so that no name takes a person whom another entry has by id.
    left = []
    for entry in file.people:
        hits = {owner[pair].id: owner[pair] for pair in file.ids(entry) if pair in owner}
        if not hits:
            left.append(entry)
            continue
        person = next(iter(hits.values()))
        if len(hits) > 1 or person.id in taken or clashes(entry, person):
            out.unclear += 1
            continue
        taken.add(person.id)
        out.people.append((entry, person))
    for entry in left:
        same = {p.id: p for name in _names(entry) for p in by_name[name]}
        same = {i: p for i, p in same.items() if i not in taken and file.provider not in ids[i]}
        if len(same) > 1 or any(clashes(entry, p) for p in same.values()):
            out.unclear += 1
        elif same:
            person = next(iter(same.values()))
            taken.add(person.id)
            out.people.append((entry, person))
        elif entry.active:
            out.people.append((entry, None))

    out.leaving = [p for entry, p in out.people if p and p.is_active and not entry.active]
    if file.complete:
        listed = {entry.external_id for entry in file.people}
        for p in known:
            own = ids[p.id].get(file.provider)
            if p.is_active and own is not None and own not in listed and p.id not in taken:
                out.leaving.append(p)
    return out


async def apply(db: AsyncSession, file: RosterSnapshot, todo: Plan) -> None:
    """Write the plan. The caller holds the lock of the station's files and commits."""
    _, ids = await _known(db)
    # in one order, like every other lock of people (crew/people.py · ``lock``)
    for entry, person in sorted(todo.people, key=lambda pair: str(pair[1].id) if pair[1] else ""):
        if person is None:
            person = Person(display_name=entry.display_name, rank=entry.rank, is_active=True)
            db.add(person)
            await db.flush()
        else:
            person.display_name, person.rank = entry.display_name, entry.rank or person.rank
            person.is_active = entry.active
        for provider, external_id in file.ids(entry):
            if provider not in ids[person.id]:
                db.add(Identity(person_id=person.id, provider=provider, external_id=external_id))
    for person in todo.leaving:
        person.is_active = False
    await db.flush()
