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
from dataclasses import dataclass, field
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# `k` of a payload.
ALARM = "alarm"
UPDATE = "update"
TEST = "test"
MESSAGE = "message"

# FCM and APNs both take 4096 bytes. The rest is for the token and the `aps` part.
MAX_DATA_BYTES = 3500
# After this an alarm is history: Google drops a push, and no process takes one up.
TTL_S = 600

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


@dataclass(frozen=True)
class Directory:
    """`people`: everybody on the roster, and whether the station rings them. `devices`: the phones an
    alarm can be sent to now."""

    groups: tuple[Group, ...]
    people: dict[str, bool]
    devices: tuple[Device, ...]
    hindered: dict[str, str] = field(default_factory=dict)  # person -> why no phone of theirs would ring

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


def code(name: str) -> str:
    return name.strip().casefold()


PushKey = tuple[str, str, str, str, str | None]
Phone = tuple[str, str | None]  # (person, device)


@dataclass
class Push:
    """One row of `send_pushes`: one order for one phone, or a person who gets none
    (`device_id` None). `at` is when its event arrived. While it is `pending`, only the process
    `owner` sends it, until `until`."""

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
    duration_ms: int | None = None

    @property
    def key(self) -> PushKey:
        """The same event names the same push again, in memory and in the table."""
        return self.alarm_id, self.event, self.kind, self.person_id, self.device_id


@dataclass
class Incident:
    """One alarm: what its source said, and each push for it. Every field but `pushes` is plain JSON, the
    `data` of its row in `send_alarms`.

    A phone rings once: its newest order that is sent or on its way says that it is awake. A failed one
    counts as none, so that the next word of the source tries again.

    A message (kind MESSAGE) is one too; it closes no alarm.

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
    called: list[str] = field(default_factory=list)  # codes
    everybody: bool = False  # a code that rang everybody
    unknown_codes: list[str] = field(default_factory=list)
    group_keys: dict[str, str] = field(default_factory=dict)  # group key -> name
    groups: dict[str, list[str]] = field(default_factory=dict)  # person -> group names
    ringing: list[str] = field(default_factory=list)  # people of this alarm who may see it
    notes: list[str] = field(default_factory=list)  # for the notice
    told: str = ""  # the notice that went out
    check_at: float | None = None  # when to look who confirmed
    result: dict[str, Any] = field(default_factory=dict)  # what the caller of an alarm by hand got
    target: list[list[str]] = field(default_factory=list)  # whom an alarm by hand names
    ordered: str = ""  # the event of an alarm by hand
    listed: list[str] = field(default_factory=list)  # everybody on the roster when it was decided
    hindered: dict[str, str] = field(default_factory=dict)  # `Directory.hindered` when it was decided
    pushes: dict[PushKey, Push] = field(default_factory=dict)

    def state(self) -> dict[str, Any]:
        return {k: v for k, v in vars(self).items() if k != "pushes"}

    def _next_rev(self, now: float) -> None:
        """Always higher than any earlier one, also after a restart: at least the time in seconds."""
        self.rev = max(self.rev + 1, int(now))

    # -- the phones ---------------------------------------------------------------------

    def latest(self, person_id: str, device_id: str | None) -> Push | None:
        """The newest order that this phone has or gets for this person, None when it does not know the alarm.
        With a new owner it is another phone: that person did not get the alarm.
        An update is none: it goes only to a phone that has one, or it would ring there."""
        return max(
            (
                p
                for p in self.pushes.values()
                if (p.person_id, p.device_id) == (person_id, device_id)
                and p.kind != UPDATE
                and p.outcome in (PENDING, *_GOT)
            ),
            key=lambda p: (p.rev, p.at),
            default=None,
        )

    def _add(self, kind: str, who: Iterable[Phone], event: str, at: float, outcome: str = PENDING) -> list[Push]:
        """One push for each (person, phone)."""
        new = [Push(event, self.alarm_id, self.rev, kind, person, device_id, at, outcome) for person, device_id in who]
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
    ) -> list[Push]:
        """Ring `groups` and `people`, and the phones `device_ids` (a test of one phone, also for somebody
        whom the station does not ring). `codes`: the names that the source has for them."""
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

        ring = {p for p in everybody if directory.rings(p)}
        phones: list[Phone] = [
            (d.person_id, d.device_id)
            for d in directory.devices
            if (d.device_id in device_ids or d.person_id in ring) and self.latest(d.person_id, d.device_id) is None
        ]
        owners = {d.person_id for d in directory.devices}
        named = {p.person_id for p in self.pushes.values() if p.outcome == NO_PHONE}
        without: list[Phone] = [(p, None) for p in sorted(ring - owners - named)]
        self._may_see(ring)
        self._may_see({d.person_id for d in directory.devices if d.device_id in device_ids})
        edited = bool(self.content) and content != self.content
        updates = self._to_update(directory, phones) if edited else []
        self.content = dict(content)
        if first or edited or phones:
            self._next_rev(now)
        return [
            *self._add(self.kind, phones, event, at),
            *self._add(UPDATE, updates, event, at),
            *self._add(self.kind, without, event, at, NO_PHONE),
        ]

    def _remember(self, directory: Directory) -> None:
        """For `reason`. Whose phones were called, and who left the roster since, keeps the earlier one."""
        stays = self.with_phone() | (set(self.listed) - directory.people.keys())
        before = {p: why for p, why in self.hindered.items() if p in stays}
        self.hindered = before | {p: why for p, why in directory.hindered.items() if p not in stays}
        self.listed = sorted(directory.people.keys() | set(self.listed))

    def unreached(self) -> frozenset[str]:
        """People with a phone whose push failed: the next word of the source tries them again."""
        failed = [p for p in self.pushes.values() if p.device_id and p.outcome in (FAILED, TIMEOUT, DEAD_TOKEN)]
        return frozenset(
            p.person_id for p in failed if p.kind == self.kind and self.latest(p.person_id, p.device_id) is None
        )

    def _may_see(self, people: set[str]) -> None:
        self.ringing = sorted(people.union(self.ringing))

    def _to_update(self, directory: Directory, but: Iterable[Phone] = ()) -> list[Phone]:
        phones: list[Phone] = [
            (d.person_id, d.device_id) for d in directory.devices if self.latest(d.person_id, d.device_id)
        ]
        return [p for p in phones if p not in but]

    def off_list(self, event: str, people: list[str], at: float) -> list[Push]:
        """Rows for the members of a group with nobody that the station rings."""
        return self._add(self.kind, [(p, None) for p in people], event, at, NOT_ON_LIST)

    def take(self, directory: Directory, now: float, owner: str = "") -> list[Push]:
        """The pushes that no process sends any more, to be sent with the content of now: only those of `owner`,
        when it is given. The time limit counts from their event, for each one of its own."""
        phones = {(d.person_id, d.device_id) for d in directory.devices}
        taken = []
        for push in self.pushes.values():
            if push.outcome != PENDING or push.until > now or (owner and push.owner != owner):
                continue
            latest = self.latest(push.person_id, push.device_id)
            if push.kind == UPDATE:
                newer = any(
                    p.kind == UPDATE and p.key[3:] == push.key[3:] and p.rev > push.rev for p in self.pushes.values()
                )
                counts = not newer and latest is not None and latest.outcome == SENT
            else:
                counts = latest is push
            if now - push.at > TTL_S:
                push.outcome = EXPIRED
            elif not counts:
                push.outcome = SUPERSEDED
            elif (push.person_id, push.device_id) not in phones:
                push.outcome = FAILED
            else:
                push.rev = self.rev
                taken.append(push)
        return taken

    # -- what became of it --------------------------------------------------------------

    def results(self, rang: dict[str, int]) -> dict[str, str]:
        """Each person this alarm rang or should have: CONFIRMED, SENT, NOT_SENT or NO_PHONE.
        `rang`: the newest revision for which a phone of the person rang."""
        found = {}
        for person in self.ringing:
            theirs = [p for p in self.pushes.values() if p.person_id == person]
            got = [p.rev for p in theirs if p.kind == self.kind and p.outcome in _GOT]
            if got:
                found[person] = CONFIRMED if rang.get(person, -1) >= min(got) else SENT
            elif any(p.outcome == NO_PHONE for p in theirs):
                called = any(p.kind == self.kind and p.device_id for p in theirs)
                found[person] = NOT_SENT if called else NO_PHONE
            else:
                found[person] = NOT_SENT
        return found

    def with_phone(self) -> set[str]:
        """People with a phone that this alarm rings, or would ring."""
        return {p.person_id for p in self.pushes.values() if p.device_id and p.kind == self.kind}

    def reason(self, person_id: str) -> str:
        """RINGS, or why this person does not ring, as it was when the alarm was decided."""
        if person_id not in self.listed:
            return NOT_ON_LIST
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
    device: Device, alarm_id: str, rev: int, kind: str, ts: int, content: dict[str, Any], nonce: bytes = b""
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
        "n": _b64(nonce),
    }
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
        "c": seal(device.payload_key, plain(), f"{alarm_id}|{rev}|{kind}|{ts}", nonce),
    }


# What an iPhone shows when its extension cannot decrypt the push. The extension quiets an update
# of an alarm that rang already; when it fails, ringing twice is better than not at all. A
# message has the normal tone of a notification.
_IOS_TITLE = {
    ALARM: "Alarm – Feuerwehr",
    TEST: "Testalarm – Feuerwehr",
    UPDATE: "Alarm – Feuerwehr",
    MESSAGE: "Mitteilung – Feuerwehr",
}
# The app's own file (sounds/, ios/Crew · CrewAlarm.sound)
_IOS_SOUND = "pager.wav"


def _ios_sound(kind: str, loud: bool) -> dict[str, Any]:
    """⚠️ iOS plays no critical sound for an app without the permission, so only a loud phone gets it."""
    if kind == MESSAGE:
        return {"interruption-level": "active", "sound": "default"}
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


def dispatch_id(external_ref: str) -> str:
    """The alarm id of an alarm by hand: the same reference is the same alarm."""
    return f"hand-{hashlib.sha256(external_ref.encode()).hexdigest()[:12]}"


def occurrence_id(number: str, at: float) -> str:
    """The alarm id of an alarm of a source that came `at`. No number has a «~»."""
    return f"{number}~{int(at):x}"
