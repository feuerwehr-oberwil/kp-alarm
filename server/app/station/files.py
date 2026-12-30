"""The station's files that the server keeps whole: alarm groups, contacts and Termine – and the run that
reads them all, the roster (roster.py) first.

A bad file changes nothing. The last good one stays when the new one cannot be read, does not validate, is
incomplete, is older than the last or comes from the future – and when it is short: it would take away more
than ``STATION_MAX_LOST_PERCENT`` of what is there, or a whole group. A short or older file waits for a person
(``release``, POST /api/admin/sync).

Who an ``external_id`` is gets decided when a file is taken, and is stored with it.
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import doors
from ..models import DoorState, Identity, Person, Snapshot
from ..settings import settings
from . import index, roster
from .index import FUTURE, Provider, RelativePath, Sha256

logger = logging.getLogger(__name__)

#: the time stamp of a calendar without a file
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
#: Names the lock of a run in Postgres: one at a time, by hand or by the clock.
LOCK = 0x4B504649


class _File(BaseModel):
    """The envelope every file shares. Unknown keys are dropped, so nothing unexpected is stored."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    generated_at: AwareDatetime
    provider: Provider
    complete: Literal[True]
    count: int = Field(ge=0)


class Group(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    short: str | None = Field(default=None, max_length=32)
    #: the names an alarm source uses for this group
    codes: list[str] = Field(default_factory=list, max_length=50)
    kind: Literal["alarm", "function", "test"]
    members: list[str] = Field(max_length=5000)


class GroupsFile(_File):
    schema_: Literal["groups-snapshot/1"] = Field(alias="schema")
    groups: list[Group] = Field(max_length=500)

    @model_validator(mode="after")
    def _check(self) -> "GroupsFile":
        if self.count != len(self.groups):
            raise ValueError(f"count is {self.count}, the file has {len(self.groups)} groups")
        if len({g.key for g in self.groups}) != len(self.groups):
            raise ValueError("a group key is used twice")
        return self


class Contact(BaseModel):
    external_id: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s,;<>]+@[^@\s,;<>]+$")


class ContactsFile(_File):
    schema_: Literal["contacts-snapshot/1"] = Field(alias="schema")
    people: list[Contact] = Field(max_length=5000)

    @model_validator(mode="after")
    def _check(self) -> "ContactsFile":
        if self.count != len(self.people):
            raise ValueError(f"count is {self.count}, the file has {len(self.people)} people")
        if len({p.external_id for p in self.people}) != len(self.people):
            raise ValueError("a person is listed twice")
        return self


class Attachment(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    #: relative to the index's folder, like a ``path`` in the index
    url_path: RelativePath
    sha256: Sha256


class Note(BaseModel):
    external_id: str = Field(min_length=1, max_length=200)
    text: str = Field(max_length=4000)


class Event(BaseModel):
    uid: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool
    place: str = Field(max_length=500)
    text: str = Field(max_length=20_000)
    cancelled: bool
    attachments: list[Attachment] = Field(max_length=50)
    people: list[str] = Field(max_length=5000)
    #: one line for one person
    notes: list[Note] = Field(max_length=5000)

    @model_validator(mode="after")
    def _order(self) -> "Event":
        if self.end < self.start:
            raise ValueError("an event ends before it starts")
        return self


class AgendaFile(_File):
    schema_: Literal["agenda-snapshot/1"] = Field(alias="schema")
    events: list[Event] = Field(max_length=20_000)

    @model_validator(mode="after")
    def _check(self) -> "AgendaFile":
        if self.count != len(self.events):
            raise ValueError(f"count is {self.count}, the file has {len(self.events)} events")
        if len({e.uid for e in self.events}) != len(self.events):
            raise ValueError("a uid is used twice")
        return self


#: What a file gives each person, by our id: their groups by key, their address as ``email``, or their Termine by uid
#: with the note for them.
Given = dict[str, dict[str, str]]
#: ``external_id`` → our id
Known = dict[str, str]


def _groups_of(doc: dict[str, Any], who: Known) -> Given:
    out: Given = defaultdict(dict)
    for group in doc["groups"]:
        for member in group["members"]:
            if member in who:
                out[who[member]][group["key"]] = ""
    return out


def _address_of(doc: dict[str, Any], who: Known) -> Given:
    return {who[p["external_id"]]: {"email": p["email"]} for p in doc["people"] if p["external_id"] in who}


def _events_of(doc: dict[str, Any], who: Known) -> Given:
    out: Given = defaultdict(dict)
    for event in doc["events"]:
        for person_id in {who[p] for p in event["people"] if p in who}:
            notes = (n["text"] for n in event["notes"] if who.get(n["external_id"]) == person_id)
            out[person_id][event["uid"]] = "\n".join(notes)
    return out


def _of(given: Given, key: str) -> set[str]:
    return {person_id for person_id, theirs in given.items() if key in theirs}


def _lost_group(old: dict[str, Any], new: dict[str, Any], before: Given, after: Given, frozen: set[str]) -> None:
    """Hold a file without a group that is there, or with one that nobody on the roster is in any more. One that is
    kept for the frozen alone is no news."""
    keys = {g["key"] for g in new["groups"]}
    for group in old["groups"]:
        had = _of(before, group["key"])
        if group["key"] not in keys and not (had and had <= frozen):
            reason = f"held: group «{group['name']}» ({group['key']}) is not in the file"
            raise RefusedError("group_gone", reason, held=True, group=group["name"])
        if had and not _of(after, group["key"]):
            reason = f"held: group «{group['name']}» ({group['key']}) would have no member on the roster"
            raise RefusedError("group_empty", reason, held=True, group=group["name"])


def _entries(doc: dict[str, Any], given: Given, unknown: set[str], now: datetime) -> set[str]:
    """What must not disappear in number: each thing that somebody has. Of Termine what is still to come and not
    cancelled, also of who is not on the roster: single ones may go, many at once mean a broken file."""
    if "events" not in doc:
        return {f"{key}\n{person_id}" for person_id, theirs in given.items() for key in theirs}
    coming = [e for e in doc["events"] if not e["cancelled"] and datetime.fromisoformat(e["end"]) > now]
    uids = {e["uid"] for e in coming}
    known = {f"{uid}\n{person_id}" for person_id, theirs in given.items() for uid in uids & theirs.keys()}
    return known | {f"{e['uid']}\n{p}" for e in coming for p in unknown.intersection(e["people"])}


def _one_cancelled(lost: set[str], doc: dict[str, Any]) -> bool:
    """One Termin that the file cancels, and nothing else. Its people hear it at once, also when it is a large part
    of a short agenda."""
    uids = {entry.partition("\n")[0] for entry in lost}
    return len(uids) == 1 and uids <= {e["uid"] for e in doc["events"] if e["cancelled"]}


def last_day(start: datetime, end: datetime) -> date:
    """By the station's own offset. An end at midnight belongs to the day before, unless it is the start."""
    return max((end - timedelta(minutes=1)).date(), start.date())


def day_over(start: datetime, end: datetime, now: datetime) -> bool:
    return datetime.combine(last_day(start, end) + timedelta(days=1), time.min, end.tzinfo) <= now


def _keep_removed(old: dict[str, Any], before: Given, new: dict[str, Any], after: Given, now: datetime) -> None:
    """Add ``removed`` to the new agenda: who is no longer expected at what, until its day is over.
    A calendar program only drops an entry that it sees cancelled (crew/calendar.py)."""
    was = [({**e, "people": []}, _of(before, e["uid"])) for e in old["events"]]
    gone: dict[str, dict[str, Any]] = {}
    for event, persons in [*((e, set(e["persons"])) for e in old.get("removed", [])), *was]:
        left = persons - _of(after, event["uid"])
        start, end = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        if left and not day_over(start, end, now):
            left |= set(gone.get(event["uid"], {}).get("persons", ()))
            gone[event["uid"]] = {**event, "persons": sorted(left), "text": "", "notes": [], "attachments": []}
    new["removed"] = list(gone.values())


@dataclass(frozen=True)
class Kind:
    model: type[_File]
    schema: str
    #: the ids that the file names
    ids: Callable[[dict[str, Any]], set[str]]
    gives: Callable[[dict[str, Any], Known], Given]


KINDS: dict[str, Kind] = {
    "groups": Kind(
        GroupsFile, "groups-snapshot/1", lambda doc: {m for g in doc["groups"] for m in g["members"]}, _groups_of
    ),
    "contacts": Kind(
        ContactsFile, "contacts-snapshot/1", lambda doc: {p["external_id"] for p in doc["people"]}, _address_of
    ),
    "agenda": Kind(
        AgendaFile, "agenda-snapshot/1", lambda doc: {p for e in doc["events"] for p in e["people"]}, _events_of
    ),
}


class RefusedError(index.SourceError):
    """The file is not taken. ``held`` = a person may release it. Never quotes a value of the file."""

    def __init__(
        self, code: index.Problem, reason: str, *, held: bool = False, group: str | None = None, **numbers: int
    ) -> None:
        super().__init__(code, reason, **numbers)
        self.held = held
        self.group = group
        #: decisions that wait for the release
        self.pending: list[roster.Decision] = []


class Release(BaseModel):
    """The held file an admin looked at. A newer one of the same kind is held again."""

    kind: str = Field(max_length=32)
    #: as ``files[kind].sha256`` gave it
    sha256: str = Field(max_length=64)


def _parse[F: BaseModel](kind: str, model: type[F], raw: bytes) -> F:
    try:
        return model.model_validate_json(raw)
    except ValidationError as e:
        raise RefusedError("invalid", f"{kind} file is not valid at {index.why(e)}") from None


async def roster_ids(db: AsyncSession, provider: str) -> dict[str, str]:
    """Everybody one publisher knows, by its own id, also who left."""
    rows = await db.execute(select(Identity.external_id, Identity.person_id).where(Identity.provider == provider))
    return {external_id: str(person_id) for external_id, person_id in rows}


async def _active(db: AsyncSession) -> set[str]:
    return {str(p) for p in await db.scalars(select(Person.id).where(Person.is_active.is_(True)))}


async def on_roster(db: AsyncSession, resolved: Known) -> dict[str, uuid.UUID]:
    """Without who left the roster."""
    active = await _active(db)
    return {e: uuid.UUID(p) for e, p in resolved.items() if p in active}


def given_by(row: Snapshot) -> Given:
    return KINDS[row.kind].gives(row.doc, row.people) if row.given is None else row.given


async def given(db: AsyncSession, kind: str) -> dict[uuid.UUID, dict[str, str]]:
    """What the file in use gives who is on the roster."""
    row, active = await stored(db, kind), await _active(db)
    return {uuid.UUID(p): theirs for p, theirs in given_by(row).items() if p in active} if row else {}


def held(roster_state: dict[str, Any], true_at: datetime) -> set[str]:
    """⚠️ Whose groups, address and Termine a file that was true at this time does not change: whom an open entry of
    the roster can mean, and when that is over, until a file that was true after it. Then they are judged like
    everybody."""
    closed = roster_state.get("closed", {}).items()
    return {*roster_state.get("frozen", ()), *(p for p, at in closed if true_at <= datetime.fromisoformat(at))}


def _judged_at(last: dict[str, Any]) -> datetime:
    """The time that the file in use was true at when it was last taken."""
    return datetime.fromisoformat(last.get("true_at") or last["generated_at"])


def _judge_again(entry: index.IndexFile, last: dict[str, Any], roster_state: dict[str, Any]) -> bool:
    """The file in use did not change, but was found true after an entry of the roster was closed: it counts now for
    people who were held when it was taken."""
    if entry.kind == "roster" or entry.checked_at is None or last.get("used") != entry.sha256:
        return False
    return bool(held(roster_state, _judged_at(last)) - held(roster_state, entry.checked_at))


async def complete(
    db: AsyncSession, detail: dict[str, Any] | None = None, decisions: Sequence[roster.Decision] = ()
) -> None:
    """Fill in who came to the roster after the file that names them. Nobody is taken out or exchanged. An id that a
    decision gave to somebody else brings them the alarms of the file in use; for a right or an address they wait for
    one that was true after it. ``detail``: of the run. The caller commits."""
    detail = detail or {}
    there = {str(p) for p in await db.scalars(select(Person.id))}
    for kind in KINDS:
        row = await db.get(Snapshot, kind, with_for_update=True, populate_existing=True)
        if row is None:
            continue
        now = await roster_ids(db, row.provider)
        true_at = _judged_at(detail[kind]) if detail.get(kind, {}).get("used") else row.generated_at
        waits = held(detail.get("roster", {}), true_at)
        # an address stays with who had the id, also when they are gone
        people = {e: p for e, p in row.people.items() if p in there or kind == "contacts"}
        fresh = {e: now[e] for e in KINDS[kind].ids(row.doc) if e in now and e not in people}
        came = KINDS[kind].gives(row.doc, fresh)
        if kind == "groups":
            ids = {d.external_id for d in decisions if d.provider == row.provider}
            other = {e: now[e] for e in ids & people.keys() & now.keys() if people[e] != now[e]}
            alarms = {**row.doc, "groups": [g for g in row.doc["groups"] if g["kind"] == "alarm"]}
            for person_id, theirs in _groups_of(alarms, other).items():
                came.setdefault(person_id, {}).update(theirs)
            fresh |= other
        now_given = {p: theirs for p, theirs in given_by(row).items() if p in there}
        for person_id, theirs in came.items():
            if person_id not in waits:
                now_given[person_id] = {**theirs, **now_given.get(person_id, {})}
        row.people, row.given = people | fresh, now_given
    await db.flush()


class Match(BaseModel):
    """A file in use beside the roster of now."""

    #: ⚠️ People in the file whom the roster knows by another id by now, or whose id is somebody else's.
    #: They stay in their groups; the roster and the file no longer belong together.
    changed: int
    #: ids in the file that nobody on the roster has
    unknown: int


async def compare_with_roster(db: AsyncSession) -> dict[str, Match]:
    out = {}
    for kind in KINDS:
        if (row := await stored(db, kind)) is None:
            continue
        now = await roster_ids(db, row.provider)
        there = await on_roster(db, row.people)
        changed = {p for e, p in there.items() if now.get(e) != str(p)}
        out[kind] = Match(changed=len(changed), unknown=len(KINDS[kind].ids(row.doc) - row.people.keys()))
    return out


def allowed(before: int) -> int:
    """How many of ``before`` a file may take away unasked. At least one, unless the share is 0 %: a small
    station can lose somebody too."""
    share = settings.station_max_lost_percent
    return max(1, before * share // 100) if share else 0


def check(kind: str, old: Snapshot | None, new: _File, now: datetime) -> None:
    """Raise when ``new`` must not replace ``old``, by its time."""
    if new.generated_at > now + FUTURE:
        raise RefusedError("future", f"{kind} file is from the future – check the publisher's clock")
    if old is None:
        return
    if new.provider == old.provider and new.generated_at < old.generated_at:
        raise RefusedError("older", f"held: {kind} file is older than the one in use", held=True)


def check_loss(
    old: Snapshot, doc: dict[str, Any], who: Known, after: Given, active: set[str], frozen: set[str], now: datetime
) -> None:
    """Raise when too much of what people have now would go. ⚠️ By what holds afterwards, not by the file."""
    kind = old.kind
    had, have = ({p: theirs for p, theirs in g.items() if p in active} for g in (given_by(old), after))
    if kind == "groups":
        _lost_group(old.doc, doc, had, have, frozen)
    known = old.people.keys() | who.keys()
    before = _entries(old.doc, had, KINDS[kind].ids(old.doc) - known, now)
    gone = before - _entries(doc, have, KINDS[kind].ids(doc) - known, now)
    lost = len(gone)
    fine = kind == "agenda" and _one_cancelled(gone, doc)
    if lost and (lost == len(before) or lost > allowed(len(before))) and not fine:
        raise RefusedError(
            "shrinks",
            f"held: {kind} file would remove {lost} of {len(before)} entries",
            held=True,
            lost=lost,
            before=len(before),
        )


async def stored(db: AsyncSession, kind: str) -> Snapshot | None:
    return await db.get(Snapshot, kind)


async def _take_roster(
    db: AsyncSession, raw: bytes, sha256: str, last: dict[str, Any], released: bool, decision: roster.Decision | None
) -> dict[str, Any]:
    file = _parse("roster", roster.RosterSnapshot, raw)
    if file.generated_at > datetime.now(UTC) + FUTURE:
        raise RefusedError("future", "roster file is from the future – check the publisher's clock")
    if not released and last.get("provider") == file.provider and str(last.get("generated_at")) > _stamp(file):
        raise RefusedError("older", "held: roster file is older than the one in use", held=True)
    row = await db.get(Snapshot, "roster", populate_existing=True)
    pending: list[roster.Decision] = []
    if row and last.get("used") == sha256:
        case = roster.Case.model_validate(row.doc)
        pending = [roster.Decision.model_validate(d) for d in last.get("pending", ())]
        case.decisions += pending
    else:
        same = last.get("provider") == file.provider
        open_before = {c["external_id"]: [p["person_id"] for p in c["people"]] for c in last.get("conflicts", ())}
        case = await roster.match(db, file, sha256, open_before if same else {}, last.get("lost", ()) if same else ())
    if decision:
        if not any(map(decision.fits, roster.settle(case, file).conflicts)):
            raise roster.DecisionOverError
        pending.append(decision)
        case.decisions.append(decision)
    todo = roster.settle(case, file)
    if todo.active_before and todo.active_after <= 0:
        raise RefusedError("nobody_left", "roster file would leave nobody")
    if not released and len(todo.leaving) > allowed(todo.active_before):
        held_back = RefusedError(
            "shrinks",
            f"held: roster file would remove {len(todo.leaving)} of {todo.active_before} people",
            held=True,
            lost=len(todo.leaving),
            before=todo.active_before,
        )
        held_back.pending = pending
        raise held_back
    await roster.apply(db, file, case, todo)
    row = row or Snapshot(kind="roster", people={})
    row.provider, row.generated_at, row.doc = file.provider, file.generated_at, case.model_dump(mode="json")
    db.add(row)
    over = dict.fromkeys(set(last.get("frozen", ())) - todo.frozen, datetime.now(UTC).isoformat())
    return {
        "state": "applied",
        "count": file.count,
        "unclear": len(todo.conflicts),
        "conflicts": [c.model_dump(mode="json") for c in todo.conflicts],
        "frozen": sorted(todo.frozen),
        "closed": {p: at for p, at in (last.get("closed", {}) | over).items() if p not in todo.frozen},
        "lost": sorted(todo.lost),
        "provider": file.provider,
        "generated_at": _stamp(file),
    }


def _stamp(file: roster.RosterSnapshot) -> str:
    """In UTC, so that two of them compare as text."""
    return file.generated_at.astimezone(UTC).isoformat()


async def _take(
    db: AsyncSession, kind: str, raw: bytes, checked_at: datetime | None, released: bool, roster_state: dict[str, Any]
) -> dict[str, Any]:
    old = await db.get(Snapshot, kind, populate_existing=True)
    new, now = _parse(kind, KINDS[kind].model, raw), datetime.now(UTC)
    doc = new.model_dump(mode="json", by_alias=True)
    # An id that the roster lacks right now, for example in the middle of an import, stays who it was.
    known = (old.people if old and old.provider == new.provider else {}) | await roster_ids(db, new.provider)
    who = {e: known[e] for e in KINDS[kind].ids(doc) if e in known}
    true_at = checked_at or new.generated_at
    after, frozen = dict(KINDS[kind].gives(doc, who)), held(roster_state, true_at)
    if old:
        before = given_by(old)
        uids = {e["uid"] for e in doc.get("events", ())}
        for person_id in frozen:
            theirs = before.get(person_id, {})
            after[person_id] = {k: v for k, v in theirs.items() if kind != "agenda" or k in uids}
    result: dict[str, Any] = {
        "state": "applied",
        "count": new.count,
        "generated_at": doc["generated_at"],
        "true_at": true_at.isoformat(),
    }
    try:
        check(kind, old, new, now)
        if old:
            check_loss(old, doc, who, after, await _active(db), frozen, now)
    except RefusedError as e:
        if not (e.held and released):
            raise
        result["released"] = str(e)
        logger.warning("Station files: an admin released the %s file (%s)", kind, e.code)
    if old and kind == "groups":
        keys, kept = {g["key"] for g in doc["groups"]}, {k for p in frozen for k in after[p]}
        doc["groups"] += [{**g, "members": []} for g in old.doc["groups"] if g["key"] in kept - keys]
    if old and kind == "agenda":
        _keep_removed(old.doc, given_by(old), doc, after, now)
    row = old or Snapshot(kind=kind)
    row.provider, row.generated_at, row.doc, row.people, row.given = new.provider, new.generated_at, doc, who, after
    db.add(row)
    return result


Raw = bytes | index.SourceError


async def _fetch(before: dict[str, Any], *, again: bool) -> tuple[index.Index, dict[str, Raw]]:
    """The index, and by kind each listed file that is to be taken, or why it could not be read. ``again``: the
    roster too, also when it is in use."""
    listed = await index.read_index()

    async def one(entry: index.IndexFile) -> Raw:
        try:
            return await index.read_entry(entry)
        except index.SourceError as e:
            return e

    def wanted(e: index.IndexFile) -> bool:
        last = before.get(e.kind, {})
        if last.get("used") != e.sha256 or (again and e.kind == "roster"):
            return True
        return _judge_again(e, last, before.get("roster", {}))

    new = [e for e in listed.files if e.kind in ("roster", *KINDS) and wanted(e)]
    return listed, dict(zip((e.kind for e in new), await asyncio.gather(*map(one, new)), strict=True))


async def _read(
    db: AsyncSession,
    entry: index.IndexFile,
    raw: Raw | None,
    last: dict[str, Any],
    released: bool,
    decision: roster.Decision | None,
    roster_state: dict[str, Any],
) -> dict[str, Any]:
    """One listed file. ``last`` = what the run before said about this kind. ``decision``: about the roster."""
    schema = "roster-snapshot/1" if entry.kind == "roster" else KINDS[entry.kind].schema
    if entry.schema_ != schema:
        raise RefusedError(
            "other_version", f"index lists {entry.kind} as {entry.schema_!r}; this version reads {schema!r}"
        )
    again = decision is not None or (released and last.get("pending")) or _judge_again(entry, last, roster_state)
    if last.get("used") == entry.sha256 and not again:
        if last.get("pending"):  # ⚠️ still to be released, whatever happened since
            waits = {"code": "shrinks", "numbers": last["pending_numbers"], "sha256": entry.sha256}
            return {**last, "state": "held", **NO_PROBLEM, **waits}
        return {**last, "state": "unchanged", **NO_PROBLEM}
    if raw is None:  # another run took a newer one meanwhile
        return last
    if isinstance(raw, index.SourceError):
        raise raw
    if entry.kind == "roster":
        result = await _take_roster(db, raw, entry.sha256, last, released, decision)
    else:
        result = await _take(db, entry.kind, raw, entry.checked_at, released, roster_state)
    return {**result, "used": entry.sha256, "at": datetime.now(UTC).isoformat()}


#: beside the kinds: what was wrong with the index itself
INDEX = "index"
NO_PROBLEM: dict[str, Any] = {"reason": None, "code": None, "numbers": {}, "group": None, "sha256": None}


#: What needs a person, the worst first. ``missing``: the index lists a file no more that is still in use.
#: ``conflicts``: entries of the roster wait for a decision.
Weak = Literal["refused", "held", "missing", "unreadable", "too_old", "conflicts"]
#: the files that say who rings; they have to be there and renewed
REQUIRED = ("roster", "groups")


def weak(detail: dict[str, Any]) -> Weak | None:
    """The one word for the state of the station's files, by the detail of the last run. ⚠️ Until it is None, who is
    new may be missing in an alarm, and who left may still get one."""
    states = [state for kind, state in detail.items() if kind != INDEX]
    in_use = [detail[kind] for kind in REQUIRED if detail.get(kind, {}).get("used")]
    ages = [s.get("checked_at") or s.get("generated_at") for s in (detail.get(INDEX, {}), *in_use)]
    oldest = datetime.now(UTC) - timedelta(days=settings.station_max_age_days)
    unreadable = {s.get("code") for s in detail.values()} & {"unreadable", "needs_https"}
    found: dict[Weak, bool] = {
        "refused": any(s.get("state") == "refused" and s.get("code") != "unreadable" for s in states),
        "held": any(s.get("state") == "held" for s in states),
        "missing": any(s.get("state") == "not_listed" for s in in_use),
        "unreadable": bool(unreadable or detail.get(INDEX, {}).get("code")),
        "too_old": any(datetime.fromisoformat(at) < oldest for at in ages if at),
        "conflicts": any(s.get("conflicts") for s in states),
    }
    return next((word for word, yes in found.items() if yes), None)


def _problem(e: ValueError) -> dict[str, Any]:
    known = e if isinstance(e, index.SourceError) else index.SourceError("invalid", str(e))
    return {
        **NO_PROBLEM,
        "reason": str(e)[:400],
        "code": known.code,
        "numbers": known.numbers,
        "group": getattr(e, "group", None),
    }


async def run(
    db: AsyncSession, *, release: Release | None = None, decision: roster.Decision | None = None
) -> dict[str, Any]:
    """Read every kind once and record the outcome (``door_states``). One bad file does not stop the others.
    ``decision``: read the roster once more, with an admin's word about one of its entries; DecisionOverError, and
    nothing is written, when it is not the file they saw. Commits.

    Returns ``{kind: {state, reason, code, numbers, group, count, generated_at, at, used, sha256}}``: ``used`` is
    the checksum of the file in use and ``at`` when it came; ``sha256`` names a held one."""
    if not index.configured():
        raise ValueError("no station index configured")
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    await db.commit()  # no transaction waits for the downloads
    fetched: tuple[index.Index, dict[str, Raw]] | index.SourceError
    try:
        seen = door.detail if door else {}
        again = decision is not None or (release is not None and release.kind == "roster")
        fetched = await _fetch(seen, again=again)
    except index.SourceError as e:
        fetched = e
    await db.execute(text("select pg_advisory_xact_lock(:lock)"), {"lock": LOCK})
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    before: dict[str, Any] = door.detail if door else {}
    detail: dict[str, Any] = {**before, INDEX: NO_PROBLEM}
    error: str | None = None
    codes: list[str] = []  # ⚠️ for the log: ``error`` can quote the publisher, and is for the admin page
    try:
        if isinstance(fetched, index.SourceError):
            raise fetched
        listed, raws = fetched
        detail[INDEX] = {**NO_PROBLEM, "generated_at": listed.generated_at.isoformat()}
        for kind in ("roster", *KINDS):
            last = before.get(kind, {})
            entry = listed.entry(kind)
            if entry and entry.sha256 != last.get("used"):  # what waits is about a file that is gone
                last = {k: v for k, v in last.items() if not k.startswith("pending")}
            word = decision if kind == "roster" else None
            seen_now = (last.get("provider"), last.get("used"), entry and entry.sha256)
            if word and seen_now != (word.provider, word.sha256, word.sha256):
                raise roster.DecisionOverError
            if entry is None:
                detail[kind] = {**last, "state": "not_listed", **NO_PROBLEM}
                continue
            released = release is not None and (release.kind, release.sha256) == (kind, entry.sha256)
            try:
                async with db.begin_nested():
                    detail[kind] = await _read(
                        db, entry, raws.get(kind), last, released, word, detail.get("roster", {})
                    )
            except ValueError as e:
                waits = isinstance(e, RefusedError) and e.held
                detail[kind] = {
                    **last,
                    "state": "held" if waits else "refused",
                    **_problem(e),
                    "sha256": entry.sha256 if waits else None,
                }
                if isinstance(e, RefusedError) and e.pending:
                    detail[kind]["pending"] = [d.model_dump(mode="json") for d in e.pending]
                    detail[kind]["pending_numbers"] = e.numbers
                error = error or str(e)[:400]
                codes.append(f"{kind} {detail[kind]['code']}")
            if detail[kind].get("used") == entry.sha256:
                detail[kind]["checked_at"] = entry.checked_at.isoformat() if entry.checked_at else None
        state, taken = detail.get("roster", {}), []
        if state.get("state") == "applied" and (row := await stored(db, "roster")):
            taken = roster.Case.model_validate(row.doc).decisions
        await complete(db, detail, taken)
    except ValueError as e:
        error = str(e)[:400]
        detail[INDEX] = _problem(e)
        codes.append(f"index {detail[INDEX]['code']}")
    for kind, match in (await compare_with_roster(db)).items():
        if match.changed:
            codes.append(f"{kind}: {match.changed} by other ids")
            error = error or f"{kind} file: the roster knows {match.changed} of its people by other ids now"
    if weak(detail) in ("too_old", "missing"):
        error = error or f"the publisher left out a file, or made it more than {settings.station_max_age_days} days ago"
        codes.append(str(weak(detail)))
    await doors.came(db, doors.PEOPLE, error=error, detail=detail)
    await db.commit()
    if codes:
        logger.warning("Station files: %s", ", ".join(codes))
    return {kind: state for kind, state in detail.items() if kind != INDEX}


async def due(db: AsyncSession) -> bool:
    """``STATION_INDEX_MINUTES`` passed since the last attempt."""
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    return door is None or datetime.now(UTC) - door.last_attempt >= timedelta(minutes=settings.station_index_minutes)
