"""Who rings, what a phone gets, and how it is encrypted.

No framework, no network, no clock and no other module of the server: the caller passes the time in.
sender.py is the part that sends.

- `Directory`: groups, people and phones, as the caller knows them.
- `Incident` is one alarm. Each `call` rings the groups of some codes; the answer is one `Push` per
  phone. book.py makes the events of an alarm from it.
- `fcm_message` is what Google gets for one phone: the alarm encrypted with the key of that phone.
"""

import base64
import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# `k` of a payload.
ALARM = "alarm"
UPDATE = "update"
TEST = "test"
MESSAGE = "message"
ENDED = "ended"  # silent: the alarm is over
CHECK = "check"  # silent, about no alarm: the phone answers with its checks
#: They go only to a phone that has the alarm, and never make it ring where it rang.
FOLLOWS = (UPDATE, ENDED)

# FCM and APNs both take 4096 bytes. The rest is for the token and the `aps` part.
MAX_DATA_BYTES = 3500
# After this an alarm is history: Google drops a push, and no process takes one up.
TTL_S = 600
# An iPhone sounds for half a minute only. While its owner has not answered it gets the alarm again so long after
# Google first took it, and twice so long; never closer to the last ring than the second time.
AGAIN_S = 35
AGAIN_GAP_S = 30
# ⚠️ The first format with `r`, ENDED and a second ring (`Device.proto`). An older app gets a push signed without `r`,
# which every app can open, and none of the others: it rings for what it cannot open or does not know.
R_PROTO = 2

# An update waits so long for the alarm that is on its way to the same phone, and then looks again.
UPDATE_WAITS_S = 3

# How often a phone that Google does not know any more is looked up again: it can bring a new address. So are the phones
# that had none when the alarm came.
PHONE_WAITS_S = 5
# How long after Google refused a push it is tried again.
REFUSED_WAITS_S = 30

# A stored change moves `rev` at least this far, a ring without the database by one: so stored words and an end always
# win on a phone, whichever comes first.
REV_STEP = 100

# The part of an event's id that every push of it has in its `event`; a mark can follow.
EVENT_ID = 29

# `outcome` of a Push.
PENDING = "pending"
SENT = "sent"  # Google took it, which is not yet the phone
WOULD_RING = "would_ring"  # shadow mode
FAILED = "failed"
TIMEOUT = "timeout"
DEAD_TOKEN = "dead_token"  # noqa: S105
EXPIRED = "expired"  # nobody sent it in time
SUPERSEDED = "superseded"  # a newer order for the same phone counts
NO_PHONE = "no_phone"
NOT_ON_LIST = "not_on_list"
# Further reasons why somebody does not ring (`Incident.reason`).
RINGS = "rings"
PHONE_DOES_NOT_RING = "phone_does_not_ring"
SWITCHED_OFF = "switched_off"
OTHER_GROUP = "other_group"
AWAY = "away"  # the order was for the available ones only
_GOT = (SENT, WOULD_RING)

# What became of a person (`Incident.results`).
CONFIRMED = "confirmed"  # a phone says that it rang
NOT_SENT = "not_sent"


@dataclass(frozen=True)
class Group:
    key: str
    name: str
    codes: frozenset[str]  # as `code` writes them
    kind: str
    members: frozenset[str]
    unknown: frozenset[str] = frozenset()  # members of whom the station's roster knows nothing


@dataclass(frozen=True)
class Device:
    device_id: str
    person_id: str
    platform: str
    push_token: str = field(repr=False)
    payload_key: str = field(repr=False)
    #: an iPhone that may ring with its ring switch on silent (Apple's critical alerts)
    loud: bool
    #: what the phone said last about itself, only kept beside its pushes
    checks: dict[str, Any] = field(default_factory=dict)
    #: the newest format of a push that its app knows
    proto: int = 1

    @property
    def kept(self) -> dict[str, Any]:
        """`Push.phone`"""
        return {"platform": self.platform, "proto": self.proto, "checks": self.checks}


@dataclass(frozen=True)
class Directory:
    """`people`: everybody on the roster, and whether the station rings them. `devices`: the phones an
    alarm can be sent to now. `answered`: who has answered an alarm of the last minutes, and the revision whose words
    they had before them then, 0 = not known; without it an iPhone rings again also for somebody who answered."""

    groups: tuple[Group, ...]
    people: dict[str, bool]
    devices: tuple[Device, ...]
    hindered: dict[str, str] = field(default_factory=dict)  # person -> why no phone of theirs would ring
    answered: dict[str, dict[str, int]] = field(default_factory=dict)  # alarm -> person -> revision
    refused: frozenset[str] = frozenset()  # phones for which Google took no silent question (crew/watch.py)

    def groups_of(self, name: str) -> list[Group]:
        """The groups an alarm source means with the code `name`."""
        return [g for g in self.groups if code(name) in g.codes]

    def rings(self, person_id: str) -> bool:
        return self.people.get(person_id, False)

    def would_ring(self, people: Iterable[str]) -> bool:
        """Whether one of them has a phone that rings, by what the phones say about themselves."""
        owners = {d.person_id for d in self.devices}
        return any(p in owners and self.rings(p) and p not in self.hindered for p in people)

    def everybody(self) -> frozenset[str]:
        return frozenset(p for p, rings in self.people.items() if rings)


def next_call(r: int) -> int:
    """The first ring of the call after the one with `r`."""
    return (r - 1) // 10 * 10 + 11


def code(name: str) -> str:
    return name.strip().casefold()


PushKey = tuple[str, str, str, str, str | None]
Phone = tuple[str, str | None]  # (person, device)


@dataclass
class Push:
    """One row of `send_pushes`: one order for one phone, or a person who gets none
    (`device_id` None). `at` is when its event arrived. While it is `pending`, only the process
    `owner` sends it, until `until`.

    `r` names the ring of a phone for one alarm: it sounds only for a higher one than it knows. Calls count in tens: the
    first ring of a call is 1, 11, 21 …, and its repeats follow it. So the phone knows a new call from a repeat, which
    stays silent where somebody answered. A push that is sent again keeps its `r`, whatever became of the text since.
    `phone`: `Device.kept` of then."""

    event: str
    alarm_id: str
    rev: int
    kind: str
    person_id: str
    device_id: str | None
    at: float
    outcome: str = PENDING
    owner: str = ""
    until: float = 0.0
    http_status: int | None = None
    #: from `at` to the last answer of Google, or to the end of the last try
    duration_ms: int | None = None
    r: int = 1
    phone: dict[str, Any] = field(default_factory=dict)
    #: The phone can have it whatever `outcome` says: the answer to a try is not known. A later refusal takes nothing back.
    unsure: bool = False

    @property
    def key(self) -> PushKey:
        """The same event names the same push again, in memory and in the table."""
        return self.alarm_id, self.event, self.kind, self.person_id, self.device_id

    @property
    def again(self) -> bool:
        """One more ring for an iPhone that has rung (`Incident.ring_again`)."""
        return "+" in self.event

    @property
    def first(self) -> bool:
        """The first ring of a call. Only these go out while the database is away."""
        return self.kind not in FOLLOWS and not self.again

    @property
    def refused(self) -> bool:
        """Google said no to it, for another reason than an app that is gone."""
        return self.outcome == FAILED and self.http_status is not None

    @property
    def awaits_phone(self) -> bool:
        """It found no phone, or not under this address. It goes out when the phone registers again in time."""
        return self.outcome == DEAD_TOKEN or (self.outcome == FAILED and self.http_status is None)

    @property
    def used(self) -> bool:
        """It counts as one of the rings that the phone gets. ⚠️ A server from before `real_rev` writes off a ring for any
        answer, also for a late «Gehört» for the test, and leaves no `duration_ms`. Then this one decides again."""
        return self.outcome != SUPERSEDED or self.duration_ms is not None

    def write_off(self) -> None:
        """Nobody needs it any more."""
        self.outcome = SUPERSEDED
        if self.again:
            self.duration_ms = self.duration_ms or 0

    @property
    def maybe_there(self) -> bool:
        """The phone has it, or can have it."""
        return self.outcome in _GOT or self.unsure


@dataclass
class Incident:
    """One alarm: what its source said, and each push for it. Every field but `pushes` is plain JSON, the
    `data` of its row in `send_alarms`.

    A phone rings once: its newest order that is sent or on its way says that it is awake. A failed one
    counts as none, so that the next word of the source tries again.

    A message (kind MESSAGE) is one too; it closes no alarm. An alarm for test groups only is a TEST, until a
    source names any other code.

    A source can use a `number` again for another alarm. `alarm_id` is of this one only: phones, answers and
    receipts name it. It keeps the `mode` it began with, and no other mode sends anything for it."""

    alarm_id: str
    number: str
    mode: str
    kind: str
    opened_at: float  # when it came; `dispatched_at` is what the source says
    seen_at: float
    dispatched_at: float = 0.0
    rev: int = 0
    content: dict[str, Any] = field(default_factory=dict)
    origin: str = ""  # the source that first told of it, or by hand
    placed_by: str = ""  # the source whose address and pin count
    addresses: list[str] = field(default_factory=list)  # each one that a source ever said for it
    worded_by: dict[str, str] = field(default_factory=dict)  # title, text -> the source that gave it
    called: list[str] = field(default_factory=list)  # codes
    everybody: bool = False  # a code that rang everybody
    unknown_codes: list[str] = field(default_factory=list)
    group_keys: dict[str, str] = field(default_factory=dict)  # group key -> name
    groups: dict[str, list[str]] = field(default_factory=dict)  # person -> group names
    ringing: list[str] = field(default_factory=list)  # people of this alarm who may see it
    notes: list[str] = field(default_factory=list)  # for the notice
    told: str = ""  # the notice that went out
    missed: int = 0  # phones that got nothing, as that notice said: a phone that comes back is no news
    check_at: float | None = None  # when to look who confirmed
    result: dict[str, Any] = field(default_factory=dict)  # what the caller of an alarm by hand got
    target: list[list[str]] = field(default_factory=list)  # whom an alarm by hand names
    ordered: str = ""  # the event of an alarm by hand
    left_out: list[str] = field(
        default_factory=list
    )  # people of its groups who were away, when it was for the available ones
    listed: list[str] = field(default_factory=list)  # everybody on the roster when it was decided
    hindered: dict[str, str] = field(default_factory=dict)  # `Directory.hindered` when it was decided
    seqs: dict[str, int] = field(default_factory=dict)  # source -> the newest `seq` whose content was taken
    ordered_by: str = ""  # who gave an alarm by hand: `person:<id>` or `key:<name>`
    burst_at: float = 0.0  # it was one too many of its caller, and IT heard so
    closed_at: float | None = None
    closed_by: str = ""
    opened_rev: int = 0  # the revision with which it opened again; an end by the word of an earlier one is late
    real_rev: int = 0  # the revision with which the test became real; an answer to an earlier one is none to this alarm
    words_rev: int = 0  # the revision since which it says what it says now, 0 = from the first on
    called_off: str = ""  # the message by which its source said that nobody is needed any more (book.py · `_call_off`)
    written_rev: int = 0  # `rev` when this version last wrote it (book.py · `from_state`)
    rings: int = 1  # how often an iPhone rings while its owner does not answer
    look_at: float | None = None  # when to look for phones that registered after the alarm (`late`)
    pushes: dict[PushKey, Push] = field(default_factory=dict)
    other: dict[str, Any] = field(default_factory=dict)  # what a newer version wrote; it is handed on

    def state(self) -> dict[str, Any]:
        mine = {k: v for k, v in vars(self).items() if k not in ("pushes", "other")}
        return self.other | mine | {"written_rev": self.rev}

    def _next_rev(self, now: float) -> None:
        """Always higher than any earlier one, also after a restart: at least the time in seconds."""
        self.rev = max(self.rev + REV_STEP, int(now))

    # -- the phones ---------------------------------------------------------------------

    def newest(self) -> dict[Phone, Push]:
        """The newest order that each phone has or gets for a person; a phone that does not know the alarm is not
        in it. With a new owner it is another phone: that person did not get the alarm.
        What FOLLOWS an alarm is none: it goes only to a phone that has one. The test before a real alarm is none either."""
        found: dict[Phone, Push] = {}
        for p in self.pushes.values():
            if p.kind in FOLLOWS or p.outcome not in (PENDING, *_GOT) or (p.kind == TEST and self.kind == ALARM):
                continue
            phone = (p.person_id, p.device_id)
            if (old := found.get(phone)) is None or (p.r, p.rev, p.at) > (old.r, old.rev, old.at):
                found[phone] = p
        return found

    def holders(self) -> set[Phone]:
        """The phones that have the alarm, can have it, or have it on its way."""
        return {
            (p.person_id, p.device_id)
            for p in self.pushes.values()
            if p.device_id and p.kind not in FOLLOWS and (p.outcome == PENDING or p.maybe_there)
        }

    def _ring_numbers(self, phones: Iterable[Phone]) -> dict[Phone, int]:
        """`r` for a new call: a phone whose push failed gets the same one again, any other the next ten. The number
        belongs to the phone, not to its owner."""
        of: dict[str | None, list[Push]] = {}
        for p in self.pushes.values():
            if p.device_id and p.kind not in FOLLOWS:
                of.setdefault(p.device_id, []).append(p)
        numbers = {}
        for person, device_id in phones:
            last = max(of.get(device_id, ()), key=lambda p: p.r, default=None)
            again = last and last.person_id == person and last.kind == self.kind
            again = again and last and last.outcome not in (PENDING, *_GOT)
            numbers[person, device_id] = 1 if last is None else last.r if again else next_call(last.r)
        return numbers

    def _add(
        self,
        kind: str,
        who: Iterable[Phone],
        event: str,
        at: float,
        outcome: str = PENDING,
        r: dict[Phone, int] | None = None,
        directory: Directory | None = None,
    ) -> list[Push]:
        """One push for each (person, phone)."""
        said = {d.device_id: d.kept for d in directory.devices} if directory else {}
        new = [
            Push(
                event,
                self.alarm_id,
                self.rev,
                kind,
                person,
                device_id,
                at,
                outcome,
                r=(r or {}).get((person, device_id), 1),
                phone=said.get(device_id or "", {}),
            )
            for person, device_id in who
        ]
        self.pushes.update({p.key: p for p in new})
        return new

    def call(
        self,
        directory: Directory,
        event: str,
        codes: list[str],
        groups: list[Group],
        people: frozenset[str],
        content: dict[str, Any],
        at: float,
        now: float,
        device_ids: frozenset[str] = frozenset(),
        away: frozenset[str] = frozenset(),
        opened_again: bool = False,
        memory: bool = False,
        again: dict[str, float] | None = None,
    ) -> list[Push]:
        """Ring `groups` and `people`, and the phones `device_ids` (a test of one phone, also for somebody
        whom the station does not ring). ⚠️ `away`: whom to leave out of `groups`, by the choice of who orders it by hand;
        it never takes anybody out of `people`. `codes`: the names that the source has for them. `opened_again`: the alarm
        was over, so who has it hears that it goes on. `memory`: decided without the database. `again`: whom an earlier call did not reach, and
        when that was (`unreached`): their time goes on from there."""
        first = not self.called or bool(set(codes) - set(self.called))
        self.called += [c for c in codes if c not in self.called]
        if first:
            self._remember(directory)
        everybody = people.union(*(g.members for g in groups))
        for group in groups:
            self.group_keys[group.key] = group.name
            for person in group.members:
                names = self.groups.setdefault(person, [])
                if group.name not in names:
                    names.append(group.name)

        left_out = (everybody & away) - people
        self.left_out = sorted(left_out.union(self.left_out))
        ring = {p for p in everybody - left_out if directory.rings(p)}
        newest = self.newest()
        again = {p: when for p, when in (again or {}).items() if directory.rings(p)}
        if first and self.kind == ALARM:
            # Whoever was called for the test hears that it is real, also when that push failed.
            ring |= {p.person_id for p in self.pushes.values() if p.kind == TEST and directory.rings(p.person_id)}
        again = {p: when for p, when in again.items() if p not in ring}
        phones: list[Phone] = [
            (d.person_id, d.device_id)
            for d in directory.devices
            if (d.device_id in device_ids or d.person_id in ring or d.person_id in again)
            and (d.person_id, d.device_id) not in newest
        ]
        owners = {d.person_id for d in directory.devices}
        # Each call says it anew: a phone that registers late has the time of the newest one.
        without: list[Phone] = [(p, None) for p in sorted(ring - owners)]
        self._may_see(ring | again.keys())
        self._may_see({d.person_id for d in directory.devices if d.device_id in device_ids})
        edited = bool(self.content) and content != self.content
        # A phone that shows the end of an alarm keeps showing it.
        tell = (edited or opened_again) and self.closed_at is None
        known = self._known(directory) if tell else {}
        updates = {phone: r for phone, r in known.items() if phone not in phones}
        here = {(d.person_id, d.device_id) for d in directory.devices}
        gone = {x: r for x, r in self._rung(but_test=True).items() if x[1] and x not in here} if tell else {}
        self.content = dict(content)
        if memory:
            self.rev += first  # a real call has to be newer than the test before it
        elif first or edited or phones:
            self._next_rev(now)
        if opened_again:
            self.opened_rev = self.rev
        if self.kind != TEST and (ring or again):
            self.look_at = now + PHONE_WAITS_S
        r = self._ring_numbers(phones)
        for push in self._add(UPDATE, gone, event, at, FAILED, r=gone, directory=directory):
            push.until = now + PHONE_WAITS_S  # the phone hears it when it registers again in time (`second_tries`)
        return [
            *self._add(self.kind, [x for x in phones if x[0] not in again], event, at, r=r, directory=directory),
            *(
                push
                for x in phones
                if x[0] in again
                for push in self._add(self.kind, [x], event, again[x[0]], r=r, directory=directory)
            ),
            *self._add(UPDATE, updates, event, at, r=updates, directory=directory),
            *self._add(self.kind, without, event, at, NO_PHONE),
        ]

    def end(self, directory: Directory, event: str, by: str, at: float, now: float) -> list[Push]:
        """The alarm is over: each phone that has it, or has it on its way, hears so without a tone. The rings that
        wait stop (`take`)."""
        self.closed_at, self.closed_by, self.look_at = at, by, None
        self._next_rev(now)
        return self._say_end(directory, event, at, self.holders())

    def _say_end(self, directory: Directory, event: str, at: float, who: set[Phone]) -> list[Push]:
        new_apps = {d.device_id for d in directory.devices if d.proto >= R_PROTO}
        phones = {x: r for x, r in self._known(directory).items() if x in who and x[1] in new_apps}
        return self._add(ENDED, phones, event, at, r=phones, directory=directory)

    def adopt(
        self, directory: Directory, event: str, new: list[Push], rang: list[Push], said: dict[str, Any], now: float
    ) -> list[Push]:
        """What is still to send of the call `new`, after `rang` went out for the same event without the database, with
        the words `said`. A ring stands for one of the call when its kind and its `r` are the same; else the phone does
        not sound for that `r` any more, and the call takes a higher one. A phone that got other words, or an alarm that
        is over, hears so without a tone."""
        # Not only of `new`: the database can have taken the event before, and its answer got lost.
        call = {(p.person_id, p.device_id): p for p in self.pushes.values() if p.event == event and p.first}
        told: set[Phone] = {(p.person_id, p.device_id) for p in new if p.kind in FOLLOWS}
        done: set[PushKey] = set()
        got: set[Phone] = set()
        newest = self.newest()
        for ring in rang:
            phone: Phone = (ring.person_id, ring.device_id)
            if ring.outcome != PENDING and not ring.maybe_there:
                continue
            mine = call.get(phone) or newest.get(phone)
            same = mine is not None and (mine.kind, mine.r) == (ring.kind, ring.r)
            if mine is None:  # nobody calls it now, but it rang
                self.pushes[ring.key] = replace(ring)
                self._may_see({ring.person_id})
            elif mine.key == ring.key and same and mine.outcome == PENDING and ring.outcome in (PENDING, SENT):
                self.pushes[mine.key] = replace(ring, unsure=ring.unsure or mine.unsure)
                done.add(mine.key)
            else:
                mine.unsure = True
                if mine in new and mine.outcome == PENDING:  # it still goes out, with the words of now
                    mine.r = mine.r if same else max(mine.r, next_call(ring.r))
                    continue
            got.add(phone)
        event = f"{event[:EVENT_ID]}~"
        words: list[Push] = []
        if self.closed_at is not None:
            words = self._say_end(directory, event, now, got)
        elif said != self.content:
            phones = {x: r for x, r in self._known(directory).items() if x in got - told}
            words = self._add(UPDATE, phones, event, now, r=phones, directory=directory)
        return [*(p for p in new if p.key not in done), *words]

    def _remember(self, directory: Directory) -> None:
        """For `reason`. Whose phones were called, and who left the roster since, keeps the earlier one."""
        stays = self.with_phone() | (set(self.listed) - directory.people.keys())
        before = {p: why for p, why in self.hindered.items() if p in stays}
        self.hindered = before | {p: why for p, why in directory.hindered.items() if p not in stays}
        self.listed = sorted(directory.people.keys() | set(self.listed))

    def unreached(self, directory: Directory, now: float, news: bool = False) -> dict[str, float]:
        """People with a phone whose push failed, and when they were called: the next word of the source tries them again,
        in the time of that call. Not who answered, unless that word brings `news`: then also the phones whose ring was
        held back for the answer."""
        if self.called_off:
            return {}
        newest = self.newest()
        called: dict[str, float] = {}
        for p in self.pushes.values():
            if not (p.device_id and p.first and p.kind == self.kind) or now - p.at > TTL_S:
                continue
            silent = p.outcome in (FAILED, TIMEOUT, DEAD_TOKEN) or (news and p.outcome == SUPERSEDED)
            wanted = directory.rings(p.person_id) if news else self._wanted(p, directory)
            if silent and wanted and (p.person_id, p.device_id) not in newest:
                called[p.person_id] = max(p.at, called.get(p.person_id, 0))
        return called

    def rang_real(self, rang: list[Push]) -> None:
        """A process without the database rang for the real alarm, with a lower revision than the one of here. An answer to
        that ring is one to the real alarm, unless a phone can have had the test with the same revision."""
        first = min((p.rev for p in rang if p.kind == ALARM), default=self.real_rev)
        test = max((p.rev for p in self.pushes.values() if p.kind != ALARM and p.rev < self.real_rev), default=0)
        if test < first < self.real_rev:
            self.real_rev = first

    def _may_see(self, people: set[str]) -> None:
        self.ringing = sorted(people.union(self.ringing))

    def _known(self, directory: Directory) -> dict[Phone, int]:
        """The phones of now that have the alarm or can have it, with their newest ring. Who is not sure to have it hears
        its corrections and its end too."""
        rung = self._rung()
        phones = [(d.person_id, d.device_id) for d in directory.devices]
        return {phone: rung[phone] for phone in phones if phone in rung}

    def _rung(self, but_test: bool = False) -> dict[Phone, int]:
        """The same of any time, also of phones that are gone. `but_test`: without those that only had the test before the
        real alarm, for they ring when they are back."""
        rung: dict[Phone, int] = {}
        for p in self.pushes.values():
            if p.kind in FOLLOWS or (but_test and p.kind == TEST and self.kind == ALARM):
                continue
            if p.outcome == PENDING or p.maybe_there:
                phone = (p.person_id, p.device_id)
                rung[phone] = max(p.r, rung.get(phone, 0))
        return rung

    def off_list(self, event: str, people: list[str], at: float) -> list[Push]:
        """Rows for the members of a group with nobody that the station rings."""
        return self._add(self.kind, [(p, None) for p in people], event, at, NOT_ON_LIST)

    def take(self, directory: Directory, now: float, owner: str = "") -> list[Push]:
        """The pushes that no process sends any more, to be sent with the content of now: only those of `owner`,
        when it is given (from memory, whose answers can be old ones). The time limit counts from their event, for each
        one of its own."""
        phones: set[Phone] = {(d.person_id, d.device_id) for d in directory.devices}
        back = self._back(directory, phones, now, owner)
        for push in self.pushes.values():
            # Before all others: an update that waits for this ring has to go out instead of it.
            free = push.outcome == PENDING and push.until <= now and (not owner or push.owner == owner)
            if free and push.again and not self.wants(push, directory):
                push.write_off()
                push.unsure = True
            elif free and push.again and now - push.at <= TTL_S and self.held(push, tried=True):
                push.until = now + UPDATE_WAITS_S
        newest, holders = self.newest(), self.holders()
        followed: dict[Phone, int] = {}  # the newest word after the alarm
        for push in self.pushes.values():
            if push.kind in FOLLOWS:
                phone = (push.person_id, push.device_id)
                followed[phone] = max(push.rev, followed.get(phone, 0))
        taken = []
        for push in self.pushes.values():
            if push.outcome != PENDING or push.until > now or (owner and push.owner != owner):
                continue
            phone = (push.person_id, push.device_id)
            last = newest.get(phone)
            if push.kind == UPDATE:
                if last is not None and last.outcome == PENDING and self.closed_at is None and now - push.at <= TTL_S:
                    # Nobody knows yet which words the phone gets.
                    push.until = now + UPDATE_WAITS_S
                    continue
                has = phone in holders and (last is None or last.rev < push.rev)
            else:
                has = phone in holders if push.kind == ENDED else last is push
            counts = has and followed.get(phone, 0) <= push.rev if push.kind in FOLLOWS else has
            counts = counts and self.wants(push, directory, tried=not owner)
            held = counts and self.held(push, tried=not owner)
            push.unsure = push.unsure or push.key not in back  # its process can have sent it before it went
            if now - push.at > TTL_S:
                push.outcome = EXPIRED
            elif not counts:
                push.write_off()
            elif held or phone not in phones:
                push.outcome = FAILED
                push.until = now + PHONE_WAITS_S if held else push.until
            else:
                push.rev = self.rev
                taken.append(push)
        return taken

    def second_tries(self) -> list[Push]:
        """What goes out again at its `until`: the rings and corrections whose phone can register again
        (`Push.awaits_phone`), or that Google refused, for a refusal can end."""
        if self.closed_at is not None:
            return []
        return [
            p
            for p in self.pushes.values()
            if p.device_id
            and p.until <= p.at + TTL_S
            and ((p.first and p.kind == self.kind) or p.kind == UPDATE)
            and (p.awaits_phone or p.refused)
        ]

    def _back(self, directory: Directory, phones: set[Phone], now: float, owner: str) -> set[PushKey]:
        """Make those `second_tries` pending again whose phone is one of `phones` now. The others wait on. Nobody rings
        who answered meanwhile, or whom the station does not ring any more; a member can test a phone all the same."""
        newest, back = self.newest(), set()
        for push in self.second_tries():
            phone = (push.person_id, push.device_id)
            if push.until > now or (owner and push.owner != owner):
                continue
            # A correction is for a phone that has the alarm; whether it still says something new is for `take`.
            wanted = push.kind == UPDATE or (phone not in newest and self._wanted(push, directory))
            wanted = wanted and not self.held(push, tried=True)
            if wanted and phone in phones and now - push.at <= TTL_S:
                push.outcome = PENDING
                back.add(push.key)
            else:
                push.until = now + PHONE_WAITS_S
        return back

    def late(self, directory: Directory, now: float) -> list[Push]:
        """First rings for the phones of called people that did not exist, or had no address, when the alarm came. Each
        belongs to the call that it missed, with the TTL_S of that. A message too: it can say that an alarm is off."""
        if self.look_at is None or self.look_at > now:
            return []
        calls: dict[str, Push] = {}  # person -> the newest call
        called: set[Phone] = set()
        for p in self.pushes.values():
            if p.first and p.kind == self.kind and p.outcome != NOT_ON_LIST:
                called.add((p.person_id, p.device_id))
                if p.person_id not in calls or p.at > calls[p.person_id].at:
                    calls[p.person_id] = p
        if self.kind == ALARM:
            # ⚠️ An older server calls nobody again who had no phone for the test, when that becomes real.
            at = max((p.at for p in calls.values()), default=self.seen_at)
            tested = (p for p in self.pushes.values() if p.kind == TEST)
            calls = {p.person_id: replace(p, at=at) for p in tested} | calls
        open_ = {person: p for person, p in calls.items() if now - p.at <= TTL_S}
        self.look_at = now + PHONE_WAITS_S if open_ and self.closed_at is None else None
        if self.look_at is None or self.called_off:
            return []
        new: list[Push] = []
        for d in directory.devices:
            phone = (d.person_id, d.device_id)
            if d.person_id in open_ and phone not in called and self._waits_for(d.person_id, directory, self.words_rev):
                call = open_[d.person_id]
                new += self._add(
                    self.kind, [phone], call.event, call.at, r=self._ring_numbers([phone]), directory=directory
                )
        return new

    def wants(self, push: Push, directory: Directory, tried: bool = False) -> bool:
        """Whether this push still has a sense, asked again before each try. A phone that shows the end of an
        alarm keeps showing it, and nobody rings again who answered or whom the station does not ring any more. `tried`: a
        first ring that was tried before."""
        if push.kind == ENDED or self.closed_at is not None:
            return push.kind == ENDED and self.closed_at is not None
        if push.again or (tried and push.first):
            return self._wanted(push, directory)
        return True

    def was_at(self, address: str) -> bool:
        """Whether this is its address, or was it by the word of any source."""
        return address in (self.content.get("address"), *self.addresses)

    def held(self, push: Push, tried: bool) -> bool:
        """Whether the stand-down keeps this push back: a late or a further ring, and a correction for a phone that is not
        sure to have rung, for it sounds there. It waits, and goes out when the alarm goes on in time. `tried` as in `wants`."""
        if not self.called_off or push.kind in (TEST, ENDED):
            return False
        if push.kind != UPDATE:
            return push.again or tried
        rang = (p for p in self.pushes.values() if p.kind not in FOLLOWS and p.outcome in _GOT)
        return (push.person_id, push.device_id) not in {(p.person_id, p.device_id) for p in rang}

    def _wanted(self, push: Push, directory: Directory) -> bool:
        """A member can test a phone all the same. A phone that rang hears news without a tone, so its next ring brings
        none; the first ring of another one does."""
        return push.kind == TEST or self._waits_for(
            push.person_id, directory, self.real_rev if push.again else self.words_rev
        )

    def _waits_for(self, person_id: str, directory: Directory, since: int) -> bool:
        """Whether a late or a further ring still has a sense for them: they did not answer what the alarm says `since`
        that revision. ⚠️ An answer from before says nothing about what came after it."""
        answered = directory.answered.get(self.alarm_id, {}).get(person_id)
        return directory.rings(person_id) and (answered is None or answered < since)

    # -- iPhones that ring again --------------------------------------------------------

    def next_rings(self) -> list[tuple[float, Push]]:
        """When each iPhone that rang rings once more, and that push. The number of rings and the TTL_S are those of the
        call that rang it: a test that becomes real, or a group called later, has its own. None while it is called off."""
        if self.rings < 2 or self.kind != ALARM or self.closed_at is not None or self.called_off:
            return []
        of: dict[Phone, list[Push]] = {}
        for p in self.pushes.values():
            if p.kind == ALARM and p.phone.get("platform") == "ios" and p.phone["proto"] >= R_PROTO:
                of.setdefault((p.person_id, p.device_id), []).append(p)
        due = []
        for theirs in of.values():
            taken = [p.at + (p.duration_ms or 0) / 1000 for p in theirs if p.outcome == SENT]
            more = sum(p.again and p.used for p in theirs) + 1
            if not taken or more >= self.rings or any(p.outcome == PENDING for p in theirs):
                continue
            first = next(p for p in theirs if not p.again and p.outcome == SENT)
            at = max(min(taken) + AGAIN_S * more, max(taken) + AGAIN_GAP_S)
            if at - first.at < TTL_S:
                # The same event for the same ring: two processes that both make it make one.
                event = f"{first.event[:EVENT_ID]}+{more}"
                ring = Push(event, self.alarm_id, self.rev, ALARM, first.person_id, first.device_id, first.at)
                ring.owner, ring.phone, ring.r = first.owner, first.phone, first.r + more
                due.append((at, ring))
        return due

    def ring_again(self, directory: Directory, now: float) -> list[Push]:
        """The rings that are due. The one of somebody who does not need it any more is written down too, as
        SUPERSEDED."""
        devices = {(d.person_id, d.device_id): d for d in directory.devices}
        new = []
        for due, push in self.next_rings():
            if due > now:
                continue
            phone = devices.get((push.person_id, push.device_id or ""))
            if now - push.at > TTL_S:
                push.outcome = EXPIRED
            elif phone is None or not self._wanted(push, directory):
                push.write_off()
            else:
                push.phone = phone.kept
            new.append(push)
        self.pushes.update({p.key: p for p in new})
        return new

    # -- what became of it --------------------------------------------------------------

    def results(self, rang: dict[str, int]) -> dict[str, str]:
        """Each person this alarm rang or should have: CONFIRMED, SENT, NOT_SENT or NO_PHONE.
        `rang`: the newest `r` for which a phone of the person rang."""
        of: dict[str, list[Push]] = {}
        for p in self.pushes.values():
            of.setdefault(p.person_id, []).append(p)
        found = {}
        for person in self.ringing:
            theirs = of.get(person, [])
            got = [p.r for p in theirs if p.kind == self.kind and p.outcome in _GOT]
            if got:
                found[person] = CONFIRMED if rang.get(person, 0) >= min(got) else SENT
            elif any(p.outcome == NO_PHONE for p in theirs):
                called = any(p.kind == self.kind and p.device_id for p in theirs)
                found[person] = NOT_SENT if called else NO_PHONE
            else:
                found[person] = NOT_SENT
        return found

    def got_nothing(self, rang: dict[str, int]) -> int:
        """Phones that this alarm called and that Google took no push for, when their owner heard of it on no other one.
        `rang` as in `results`. One whose first push is on its way now counts as called later."""
        calls = [p for p in self.pushes.values() if p.device_id and p.kind == self.kind == ALARM and p.first]
        fine = {(p.person_id, p.device_id) for p in calls if p.outcome in _GOT or rang.get(p.person_id, 0) >= p.r}
        ended = (FAILED, TIMEOUT, DEAD_TOKEN, EXPIRED)
        lost = {(p.person_id, p.device_id) for p in calls if p.outcome in ended or p.duration_ms is not None}
        return len(lost - fine)

    def with_phone(self) -> set[str]:
        """People with a phone that this alarm rings, or would ring."""
        return {p.person_id for p in self.pushes.values() if p.device_id and p.kind == self.kind}

    def reason(self, person_id: str) -> str:
        """RINGS, or why this person does not ring, as it was when the alarm was decided."""
        if person_id not in self.listed:
            return NOT_ON_LIST
        if person_id in self.left_out:
            return AWAY
        if why := self.hindered.get(person_id):
            return why
        if person_id in self.with_phone():
            return RINGS
        return NO_PHONE if person_id in self.ringing else OTHER_GROUP

    def group_of(self, person_id: str) -> str:
        """The names of the alarmed groups the person is in, for the alarm screen."""
        return ", ".join(sorted(self.groups.get(person_id, ())))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def seal(payload_key: str, plaintext: bytes, aad: str, nonce: bytes) -> str:
    """AES-256-GCM, base64 of the ciphertext with its 16-byte tag. Raises ValueError for a
    key that is not 32 bytes."""
    key = base64.b64decode(payload_key, validate=True)
    if len(key) != 32:
        raise ValueError("payload key is not 32 bytes")
    return _b64(AESGCM(key).encrypt(nonce, plaintext, aad.encode()))


def payload(
    device: Device,
    alarm_id: str,
    rev: int,
    kind: str,
    ts: int,
    content: dict[str, Any],
    r: int = 1,
    nonce: bytes = b"",
) -> dict[str, str]:
    """The `data` of one push: everything a person could read is in `c`. What is too long is cut and marked,
    `text` first and `address` last, so that it always fits and rings. `nonce` is for the test vector only."""
    nonce = nonce or os.urandom(12)
    data = {
        "v": "1",
        "id": alarm_id,
        "rev": str(rev),
        "k": kind,
        "ts": str(ts),
    }
    if device.proto >= R_PROTO:
        data["r"] = str(r)
    aad = "|".join(data[name] for name in ("id", "rev", "k", "ts", "r") if name in data)
    data["n"] = _b64(nonce)
    room = MAX_DATA_BYTES - len(json.dumps({**data, "c": ""}))

    said = dict(content)

    def plain() -> bytes:
        return json.dumps(said, ensure_ascii=False, separators=(",", ":")).encode()

    def fits() -> bool:
        return (len(plain()) + 16 + 2) // 3 * 4 <= room

    for name in ("text", "group", "title", "address"):
        if fits():
            break
        whole = str(said.get(name) or "")
        # The longest start that fits: a character can take 1 to 6 bytes.
        low, high = 0, len(whole)
        while low < high:
            middle = (low + high + 1) // 2
            said[name] = f"{whole[:middle]} …"
            low, high = (middle, high) if fits() else (low, middle - 1)
        said[name] = f"{whole[:low].rstrip()} …" if whole else ""
    return {
        **data,
        "c": seal(device.payload_key, plain(), aad, nonce),
    }


# What an iPhone shows when its extension cannot decrypt the push. The extension quiets an update
# of an alarm that rang already; when it fails, ringing twice is better than not at all. A
# message has the normal tone of a notification.
_IOS_TITLE = {
    ALARM: "Alarm – Feuerwehr",
    TEST: "Testalarm – Feuerwehr",
    UPDATE: "Alarm – Feuerwehr",
    MESSAGE: "Mitteilung – Feuerwehr",
    ENDED: "Alarm beendet – Feuerwehr",
}
# The app's own file (sounds/, ios/Crew · CrewAlarm.sound)
_IOS_SOUND = "pager.wav"


def _ios_sound(kind: str, loud: bool) -> dict[str, Any]:
    """⚠️ iOS plays no critical sound for an app without the permission, so only a loud phone gets it."""
    if kind == MESSAGE:
        return {"interruption-level": "active", "sound": "default"}
    if kind == ENDED:
        return {"interruption-level": "active"}
    if not loud:
        return {"interruption-level": "time-sensitive", "sound": _IOS_SOUND}
    return {"interruption-level": "critical", "sound": {"critical": 1, "name": _IOS_SOUND, "volume": 1.0}}


def fcm_message(device: Device, data: dict[str, str], ends_at: float, now: float) -> dict[str, Any]:
    """The body of FCM HTTP v1 `messages:send` for one phone; Google drops it at `ends_at`. Data only; an
    iPhone also gets the visible fallback, or it would show nothing. No collapse key: an update must never
    replace an alarm that waits for a phone without network."""
    message: dict[str, Any] = {"token": device.push_token, "data": data}
    if device.platform == "ios":
        aps: dict[str, Any] = {
            "alert": {"title": _IOS_TITLE[data["k"]]},
            "mutable-content": 1,
            **_ios_sound(data["k"], device.loud),
        }
        message["apns"] = {
            "headers": {
                "apns-push-type": "alert",
                "apns-priority": "10",
                "apns-expiration": str(int(ends_at)),
            },
            "payload": {"aps": aps},
        }
    else:
        message["android"] = {"priority": "HIGH", "ttl": f"{max(1, int(ends_at - now))}s"}
        if data["k"] in (ALARM, TEST):
            # Google delivers it also before the first unlock after a restart. The app cannot
            # read a push then and rings for each, so no other kind has it.
            message["android"]["direct_boot_ok"] = True
    return {"message": message}


def check_message(device: Device, now: float) -> dict[str, Any]:
    """The body for a CHECK: no words, no tone, and not urgent. It waits a day for a phone that is off."""
    message: dict[str, Any] = {"token": device.push_token, "data": {"v": "1", "k": CHECK, "ts": str(int(now))}}
    if device.platform == "ios":
        message["apns"] = {
            "headers": {
                "apns-push-type": "background",
                "apns-priority": "5",
                "apns-expiration": str(int(now) + 86_400),
            },
            "payload": {"aps": {"content-available": 1}},
        }
    else:
        message["android"] = {"priority": "NORMAL", "ttl": "86400s"}
    return {"message": message}


def dispatch_id(external_ref: str) -> str:
    """The alarm id of an alarm by hand: the same reference is the same alarm."""
    return f"hand-{hashlib.sha256(external_ref.encode()).hexdigest()[:12]}"


def occurrence_id(kind: str, occurrence: str) -> str:
    """The alarm id for an id of the source that never comes again: the same at every server that hears it. ⚠️ A
    message has one of its own, or it could swallow the alarm that it is about."""
    return f"{occurrence}~news" if kind == MESSAGE else occurrence


def numbered_id(kind: str, number: str, at: float) -> str:
    """The alarm id of an alarm that came `at` with a number only. No number and no occurrence has a «~»."""
    return occurrence_id(kind, f"{number}~{int(at):x}")
