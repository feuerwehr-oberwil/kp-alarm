"""The station's files that the server keeps whole: alarm groups, contacts and Termine – and the run that
reads them all, the roster (roster.py) first.

A bad file changes nothing. The last good one stays when the new one cannot be read, does not validate, is
incomplete, is older than the last or comes from the future – and when it is short: it would take away more
than ``STATION_MAX_LOST_PERCENT`` of what is there, or a whole group. A short or older file waits for a person
(``release``, POST /api/admin/sync).

⚠️ The roster decides for the whole set. While it is held – one entry that is not clear is enough – or cannot be used,
nobody and no group or address changes: everybody rings as before, and who is new waits. When it is applied, the
other files are taken once more, because an id can be somebody else's by then. Only Termine do not wait.

Who an ``external_id`` is gets decided when a file is taken, and is stored with it.
"""

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import doors, outbox
from ..models import DoorState, Identity, Person, Snapshot
from ..settings import settings
from . import changes, index, roster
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


#: ``external_id`` → the person on the roster
Who = dict[str, uuid.UUID]
#: ``Snapshot.people``: ``external_id`` → our id. None = nobody, also when the roster knows the id by now.
Known = Mapping[str, str | None]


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


def _memberships(doc: dict[str, Any], who: Who, _now: datetime) -> set[str]:
    return {f"{g['key']}\n{who[m]}" for g in doc["groups"] for m in g["members"] if m in who}


def _contacts(doc: dict[str, Any], who: Who, _now: datetime) -> set[str]:
    return {str(who[p["external_id"]]) for p in doc["people"] if p["external_id"] in who}


def _lost_group(old: dict[str, Any], new: dict[str, Any], old_who: Who, new_who: Who) -> None:
    """Hold a file without a group that is there, with one that is of another kind now, so that it rings others or
    gives another right, or with one whose members in the file are nobody on the roster any more."""
    kinds = {g["key"]: g["kind"] for g in new["groups"]}
    members = {g["key"]: new_who.keys() & g["members"] for g in new["groups"]}
    for group in old["groups"]:
        name = f"held: group «{group['name']}» ({group['key']})"
        if group["key"] not in members:
            raise RefusedError("group_gone", f"{name} is not in the file", held=True, group=group["name"])
        if group["kind"] != kinds[group["key"]]:
            reason = f"{name} would be {kinds[group['key']]}, not {group['kind']}"
            raise RefusedError("group_kind", reason, held=True, group=group["name"])
        if old_who.keys() & group["members"] and not members[group["key"]]:
            reason = f"{name} would have no member on the roster"
            raise RefusedError("group_empty", reason, held=True, group=group["name"])


def _coming_events(doc: dict[str, Any], who: Who, now: datetime) -> set[str]:
    """Who is expected at what is still to come and not cancelled. Single ones may go; many at once mean a broken
    file."""
    coming = (e for e in doc["events"] if not e["cancelled"] and datetime.fromisoformat(e["end"]) > now)
    return {f"{e['uid']}\n{who.get(p, p)}" for e in coming for p in e["people"]}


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


def _keep_removed(
    old: dict[str, Any], old_people: Known, new: dict[str, Any], new_people: Known, now: datetime
) -> None:
    """Add ``removed`` to the new agenda: who is no longer expected at what, until its day is over.
    A calendar program only drops an entry that it sees cancelled (crew/calendar.py). ``persons`` are ids of
    our own, so one entry per ``uid`` is enough whichever publisher it came from."""

    def _persons(ids: list[str], people: Known) -> set[str]:
        return {p for i in ids if (p := people.get(i))}

    expected = {e["uid"]: _persons(e["people"], new_people) for e in new["events"]}
    was = [({**e, "people": []}, _persons(e["people"], old_people)) for e in old["events"]]
    gone: dict[str, dict[str, Any]] = {}
    for event, persons in [*((e, set(e["persons"])) for e in old.get("removed", [])), *was]:
        left = persons - expected.get(event["uid"], set())
        start, end = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        if left and not day_over(start, end, now):
            left |= set(gone.get(event["uid"], {}).get("persons", ()))
            gone[event["uid"]] = {**event, "persons": sorted(left), "text": "", "notes": [], "attachments": []}
    new["removed"] = list(gone.values())


@dataclass(frozen=True)
class Kind:
    model: type[_File]
    schema: str
    #: what must not disappear in number
    items: Callable[[dict[str, Any], Who, datetime], set[str]]
    #: the ids that are resolved when the file is taken
    ids: Callable[[dict[str, Any]], set[str]]
    #: raises for a further reason to hold a file back: the old and the new file, and who is who in each
    hold: Callable[[dict[str, Any], dict[str, Any], Who, Who], None] = lambda *_: None
    #: whether these lost ``items`` may go whatever their share is, by the new file
    may_go: Callable[[set[str], dict[str, Any]], bool] = lambda *_: False
    #: What the stored file keeps of the one before: the old and the new file, each with its ``people``.
    carry: Callable[[dict[str, Any], Known, dict[str, Any], Known, datetime], None] = lambda *_: None


KINDS: dict[str, Kind] = {
    "groups": Kind(
        GroupsFile,
        "groups-snapshot/1",
        _memberships,
        lambda doc: {m for g in doc["groups"] for m in g["members"]},
        _lost_group,
    ),
    "contacts": Kind(
        ContactsFile, "contacts-snapshot/1", _contacts, lambda doc: {p["external_id"] for p in doc["people"]}
    ),
    "agenda": Kind(
        AgendaFile,
        "agenda-snapshot/1",
        _coming_events,
        lambda doc: {p for e in doc["events"] for p in e["people"]},
        may_go=_one_cancelled,
        carry=_keep_removed,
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
        #: what else the state of the file says: open entries and decisions of the roster
        self.more: dict[str, Any] = {}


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


async def on_roster(db: AsyncSession, resolved: Known) -> Who:
    """``Snapshot.people`` without who left the roster."""
    active = set((await db.execute(select(Person.id).where(Person.is_active.is_(True)))).scalars())
    return {e: p for e, p in ((e, uuid.UUID(p)) for e, p in resolved.items() if p) if p in active}


async def complete(db: AsyncSession) -> None:
    """Fill in who came to the roster after the file that names them. Nobody is taken out or
    exchanged. The caller commits."""
    for kind in KINDS:
        row = await db.get(Snapshot, kind, with_for_update=True, populate_existing=True)
        if row is None:
            continue
        there = {str(p) for p in await db.scalars(select(Person.id))}
        # an address stays with who had the id, also when they are deleted
        kept = {e: p for e, p in row.people.items() if p is None or p in there or kind == "contacts"}
        now = await roster_ids(db, row.provider)
        row.people = {e: now[e] for e in KINDS[kind].ids(row.doc) if e in now} | kept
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
        changed = {p for e, p in (await on_roster(db, row.people)).items() if now.get(e) != str(p)}
        out[kind] = Match(changed=len(changed), unknown=len(KINDS[kind].ids(row.doc) - row.people.keys()))
    return out


def allowed(before: int) -> int:
    """How many of ``before`` a file may take away unasked. At least one, unless the share is 0 %: a small
    station can lose somebody too."""
    share = settings.station_max_lost_percent
    return max(1, before * share // 100) if share else 0


async def check(
    db: AsyncSession, kind: str, old: Snapshot | None, new: _File, who: Who, *, now: datetime, again: bool = False
) -> None:
    """Raise when ``new`` must not replace ``old``. ``who`` is who is on the roster by its ids. ``again``: they are the
    same file. Then a group loses a member only because their id is somebody else's now, and that waits."""
    if new.generated_at > now + FUTURE:
        raise RefusedError("future", f"{kind} file is from the future – check the publisher's clock")
    if old is None:
        return
    if new.provider == old.provider and new.generated_at < old.generated_at:
        raise RefusedError("older", f"held: {kind} file is older than the one in use", held=True)
    doc = new.model_dump(mode="json", by_alias=True)
    old_who = await on_roster(db, old.people)
    KINDS[kind].hold(old.doc, doc, old_who, who)
    before = KINDS[kind].items(old.doc, old_who, now)
    gone = before - KINDS[kind].items(doc, who, now)
    lost = len(gone)
    many = lost == len(before) or lost > allowed(len(before)) or (again and kind == "groups")
    if lost and many and not KINDS[kind].may_go(gone, doc):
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
    same = last.get("provider") == file.provider
    case = await roster.match(db, file, last.get("lost", ()) if same else ())
    decided = case.recall([roster.Decided.model_validate(d) for d in last.get("pending", ())])
    if decision:
        if (decision.provider, decision.sha256) != (file.provider, sha256):
            raise roster.DecisionError("over")
        decided = case.decide(decision, decided)
    try:
        if still_open := case.still_open(decided):
            reason = f"held: {still_open} entries of the roster file are not clear"
            raise RefusedError("unclear", reason, held=True, entries=still_open)
        todo = case.settle(decided)
        if todo.active_before and todo.active_after <= 0:
            if decision:
                raise roster.DecisionError("nobody_left")
            raise RefusedError("nobody_left", "roster file would leave nobody")
        if not released and same and str(last.get("generated_at")) > _stamp(file):
            raise RefusedError("older", "held: roster file is older than the one in use", held=True)
        if not released and len(todo.leaving) > allowed(todo.active_before):
            raise RefusedError(
                "shrinks",
                f"held: roster file would remove {len(todo.leaving)} of {todo.active_before} people",
                held=True,
                lost=len(todo.leaving),
                before=todo.active_before,
            )
    except RefusedError as e:
        e.more = {
            "unclear": still_open,
            "conflicts": [c.model_dump(mode="json") for c in case.conflicts],
            "pending": [d.model_dump(mode="json") for d in decided],
        }
        raise
    await roster.apply(db, case, todo, decided)
    return {
        "state": "applied",
        "count": file.count,
        "lost": sorted(todo.lost),
        "first_names": True,
        "provider": file.provider,
        "generated_at": _stamp(file),
    }


def _stamp(file: roster.RosterSnapshot) -> str:
    """In UTC, so that two of them compare as text."""
    return file.generated_at.astimezone(UTC).isoformat()


async def _take(
    db: AsyncSession, kind: str, raw: bytes, released: bool, *, again: bool, unclear: set[str]
) -> dict[str, Any]:
    """``again``: the file in use, by the roster of now. ``unclear``: ids that name nobody for now."""
    old = await db.get(Snapshot, kind, populate_existing=True)
    new, now = _parse(kind, KINDS[kind].model, raw), datetime.now(UTC)
    doc = new.model_dump(mode="json", by_alias=True)
    before: Known = old.people if old and old.provider == new.provider else {}
    known: Known = await roster_ids(db, new.provider)
    if kind != "contacts":
        # an id that the roster lacks right now stays who it was
        known = {**before, **known}
    elif again:
        # ⚠️ an address in a file that did not change is of who had the id then, also when they have another one by
        # now, and never of who has it now
        known = {**before, **{e: p if before.get(e, p) == p else None for e, p in known.items()}}
    who: Known = {e: known[e] for e in KINDS[kind].ids(doc) if e in known}
    result: dict[str, Any] = {"state": "applied", "count": new.count, "generated_at": doc["generated_at"]}
    try:
        await check(db, kind, old, new, await on_roster(db, who), now=now, again=again)
    except RefusedError as e:
        if not (e.held and released):
            raise
        result["released"] = str(e)
        logger.warning("Station files: an admin released the %s file (%s)", kind, e.code)
    if old:
        KINDS[kind].carry(old.doc, old.people, doc, who, now)
    if kind == "agenda":
        try:
            await changes.tell(db, old, new.provider, doc, who)
        except Exception as e:  # noqa: BLE001 – the old file stays, so the next run finds the same changes
            logger.error("Changes of Termine not stored: %s", type(e).__name__)
            raise RefusedError("unreadable", "the changes of its Termine could not be stored") from None
    row = old or Snapshot(kind=kind)
    row.provider, row.generated_at, row.doc = new.provider, new.generated_at, doc
    row.people = {**who, **dict.fromkeys(unclear & KINDS[kind].ids(doc))}
    db.add(row)
    if unclear:
        result["again"] = True  # until the roster says who they are
    return result


Raw = bytes | index.SourceError


def _is_used(entry: index.IndexFile, last: dict[str, Any]) -> bool:
    """Nothing is to be done about this file. ``again``: the roster changed since, or was not clear. A roster without
    ``lost`` was taken by a version that left unclear entries out, one without ``first_names`` by a version that did not
    keep them: both are matched anew."""
    fine = {"lost", "first_names"} <= last.keys() if entry.kind == "roster" else not last.get("again")
    return last.get("used") == entry.sha256 and fine


async def _fetch(before: dict[str, Any]) -> tuple[index.Index, dict[str, Raw]]:
    """The index, and by kind each listed file that is not in use yet, or why it could not be read. With another
    roster all of them: they are taken with it."""
    listed = await index.read_index()

    async def one(entry: index.IndexFile) -> Raw:
        try:
            return await index.read_entry(entry)
        except index.SourceError as e:
            return e

    wanted = {e.kind for e in listed.files if not _is_used(e, before.get(e.kind, {}))}
    new = [e for e in listed.files if e.kind in ("roster", *KINDS) and wanted & {e.kind, "roster"}]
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
    """One listed file. ``last`` = what the run before said about this kind. ``decision``: about the roster.
    ``roster_state``: of this run."""
    schema = "roster-snapshot/1" if entry.kind == "roster" else KINDS[entry.kind].schema
    if entry.schema_ != schema:
        raise RefusedError(
            "other_version", f"index lists {entry.kind} as {entry.schema_!r}; this version reads {schema!r}"
        )
    if _is_used(entry, last):
        return {**last, "state": "unchanged", **NO_PROBLEM, "pending": []}
    if entry.kind in ("groups", "contacts") and not roster_state["in_use"]:
        return {**last, "state": "held", **NO_PROBLEM}  # without ``sha256``: there is nothing to release
    if raw is None:  # another run took a newer one meanwhile
        return last
    if isinstance(raw, index.SourceError):
        raise raw
    if entry.kind == "roster":
        result = await _take_roster(db, raw, entry.sha256, last, released, decision)
    else:
        unclear = {c["external_id"] for c in roster_state.get("conflicts", ())} if entry.kind == "agenda" else set()
        again = last.get("used") == entry.sha256
        result = await _take(db, entry.kind, raw, released, again=again, unclear=unclear)
    return {**NO_PROBLEM, **result, "used": entry.sha256, "at": datetime.now(UTC).isoformat()}


#: beside the kinds: what was wrong with the index itself
INDEX = "index"
NO_PROBLEM: dict[str, Any] = {
    "reason": None,
    "code": None,
    "numbers": {},
    "group": None,
    "sha256": None,
    "unclear": 0,
    "conflicts": [],
}


#: What needs a person, the worst first. ``missing``: the index lists a file no more that is still in use.
Weak = Literal["refused", "held", "missing", "unreadable", "too_old"]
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
        "held": any(s.get("state") == "held" and s.get("sha256") for s in states),
        "missing": any(s.get("state") == "not_listed" for s in in_use),
        "unreadable": bool(unreadable or detail.get(INDEX, {}).get("code")),
        "too_old": any(datetime.fromisoformat(at) < oldest for at in ages if at),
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
        **getattr(e, "more", {}),
    }


async def run(
    db: AsyncSession, *, release: Release | None = None, decision: roster.Decision | None = None
) -> dict[str, Any]:
    """Read every kind once and record the outcome (``door_states``). One bad file does not stop the others, but for the
    roster. ``decision``: an admin's word about an open entry of the roster that waits; DecisionError, and nothing is
    written, when it cannot be taken. Commits.

    Returns ``{kind: {state, reason, code, numbers, group, count, generated_at, at, used, sha256}}``: ``used`` is
    the checksum of the file in use and ``at`` when it came; ``sha256`` names a held one."""
    if not index.configured():
        raise ValueError("no station index configured")
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    await db.commit()  # no transaction waits for the downloads
    fetched: tuple[index.Index, dict[str, Raw]] | index.SourceError
    try:
        fetched = await _fetch(door.detail if door else {})
    except index.SourceError as e:
        fetched = e
    if decision:
        got = fetched if isinstance(fetched, index.SourceError) else fetched[1].get("roster")
        if not isinstance(got, bytes):
            raise roster.DecisionError("unreadable" if got else "over")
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
        # A station without a roster file has nobody who could be unclear. One that is missing now is another thing.
        roster_state: dict[str, Any] = {"in_use": not before.get("roster", {}).get("used")}
        for kind in ("roster", *KINDS):
            last = before.get(kind, {})
            entry = listed.entry(kind)
            if entry is None:
                detail[kind] = {**last, "state": "not_listed", **NO_PROBLEM}
                continue
            if roster_state.get("state") == "applied" and last.get("used"):
                last = {**last, "again": True}
            released = release is not None and (release.kind, release.sha256) == (kind, entry.sha256)
            word = decision if kind == "roster" else None
            try:
                async with db.begin_nested():
                    detail[kind] = await _read(db, entry, raws.get(kind), last, released, word, roster_state)
            except ValueError as e:
                held = isinstance(e, RefusedError) and e.held
                detail[kind] = {
                    **last,
                    "state": "held" if held else "refused",
                    **_problem(e),
                    "sha256": entry.sha256 if held else None,
                }
                error = error or str(e)[:400]
                codes.append(f"{kind} {detail[kind]['code']}")
            if detail[kind].get("used") == entry.sha256:
                detail[kind]["checked_at"] = entry.checked_at.isoformat() if entry.checked_at else None
            if kind == "roster":
                taken = detail[kind].get("state") in ("applied", "unchanged")
                roster_state = {**detail[kind], "in_use": taken and detail[kind].get("used") == entry.sha256}
        if detail["agenda"]["state"] in ("applied", "unchanged") and (mark := await outbox.restored(db)):
            mark.detail = {}  # from here on a change is one that nobody told
        await complete(db)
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
