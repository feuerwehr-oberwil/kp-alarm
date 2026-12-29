"""The open alarms, and what each event makes of them.

A `Book` is what the tables `send_alarms` and `send_pushes` hold about the open alarms. `Book.apply` takes
one event – the word of a source, an alarm by hand, a result – and returns what the process must do.
store.py calls it within one database step, for one process at a time; sender.py calls the same on its last
copy when the database does not answer, and gives the event to the database later. So an event can come
twice, and the second time it changes nothing.

No clock, no network and no database here. An event is plain JSON: `name`, `id`, `at` (when it arrived) and
what its method below reads.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from typing import Any

from . import rules
from .rules import Directory, Incident, Push, PushKey

Event = dict[str, Any]

# All pushes of one event end this long after it arrived, waits and tries included.
SEND_LIMIT_S = 20
# From the decision. After it the process that held a push is gone, and any other takes it: more than
# SEND_LIMIT_S and the time of a shutdown.
LEASE_S = 40
# When to look who confirmed, and tell IT what is wrong with the alarm.
CHECK_AFTER_S = 180
# How long one process has for a check before another repeats it.
JOB_LEASE_S = 300
# A source may give a number to a new alarm two hours after the old one. By then this module must have
# forgotten the old one, or the new one would not ring.
INCIDENT_TTL_S = 100 * 60

# `Incident.origin` of an alarm by hand, and the code its groups are called with.
BY_HAND = "by_hand"
FROM_MEMORY = "ohne Datenbank entschieden, vielleicht doppelt geklingelt"
TOO_LATE = "zu spät gespeichert, nicht mehr gesendet"


@dataclass(frozen=True)
class Copy:
    """The whole alarm at one revision, for whoever shows it to its people. The caller of sending keeps it
    in the same transaction (sender.py · `Station.keep`)."""

    alarm_id: str
    number: str
    rev: int
    kind: str
    mode: str
    content: dict[str, Any]
    group_keys: list[str]
    person_ids: list[str]
    origin: str
    everybody: bool
    opened_at: float
    dispatched_at: float


@dataclass(frozen=True)
class Order:
    """What one event means for one alarm, as it was at that moment: a later event can change the alarm
    before the pushes go out."""

    alarm_id: str
    rev: int
    content: dict[str, Any]
    groups: dict[str, str]  # person -> names of the groups
    pushes: tuple[Push, ...]
    copy: Copy | None


@dataclass(frozen=True)
class Check:
    """Look now what became of an alarm. `until`: the step that ends it names this time."""

    alarm_id: str
    until: float


@dataclass(frozen=True)
class Reply:
    """The answer to whoever sent the event: its `result`, or why an alarm by hand was `refused` (`mode`,
    `person`, `target`, `other_target`). A refused one rings nobody, also later. `store`: the database did not
    take the word of a source. `unknown`: it did not answer, so an order by hand can ring all the same."""

    result: dict[str, Any] = field(default_factory=dict)
    refused: str = ""
    detail: str = ""


Done = list[Order | Check | Reply]


def whom(group_keys: Iterable[str], named: Iterable[str], device_ids: Iterable[str] = ()) -> list[list[str]]:
    """What an alarm by hand names, to compare a repeat with the first one."""
    return [sorted(set(each)) for each in (group_keys, named, device_ids)]


def again(first: Incident, kind: str, target: list[list[str]]) -> Reply:
    """A reference that was taken before gets its first result, whatever has changed since – but not for other
    people, and a test is no alarm."""
    if first.target != target or first.kind != kind:
        return Reply(refused="other_target")
    return Reply({**first.result, "repeated": True})


@dataclass
class Book:
    """`owner` is this process, `mode` shadow or live. `open` has the alarms of the other mode too: they are
    known, and nothing is sent for them."""

    owner: str
    mode: str
    open: dict[str, Incident] = field(default_factory=dict)

    # -- keeping it -----------------------------------------------------------------------

    def put(self, push: Push, like: Incident | None) -> None:
        """A push from the memory of this process. `like` is its alarm there."""
        one = self.open.get(push.alarm_id)
        if one is None:
            if like is None:
                return
            one = Incident(
                like.alarm_id, like.number, like.mode, like.kind, like.opened_at, like.seen_at, like.dispatched_at
            )
            self.open[push.alarm_id] = one
        one.rev = max(one.rev, push.rev)
        known = one.pushes.get(push.key)
        if known is None:
            one.pushes[push.key] = push
        elif known.outcome == rules.PENDING or push.outcome == rules.SENT:
            known.outcome = push.outcome
            known.http_status, known.duration_ms = push.http_status, push.duration_ms
            if known.owner == push.owner:
                known.until = push.until

    def forget(self, now: float) -> None:
        for one in list(self.open.values()):
            if now - one.seen_at > INCIDENT_TTL_S and (one.mode != self.mode or due_at(one) is None):
                del self.open[one.alarm_id]

    # -- events ---------------------------------------------------------------------------

    def apply(self, event: Event, directory: Directory | None, now: float) -> Done:
        """Orders to carry out and checks to do, in this order. Without a directory (the database never
        answered this process) nothing can be decided."""
        if directory is None:
            return []
        handlers = {
            "intake": self._on_intake,
            "dispatch": self._on_dispatch,
            "resume": self._on_resume,
            "take": self._on_take,
            "checked": self._on_checked,
            "release": self._on_release,
        }
        return handlers[event["name"]](event, directory, now)

    def _order(self, one: Incident, pushes: list[Push], rev: int, now: float, again: bool = False) -> Done:
        """The order for new pushes, or none when `rev` is still the one of the alarm. They belong to this
        process from now on. `again`: for pushes of before, which do not put off the check that is planned."""
        for push in pushes:
            if push.outcome == rules.PENDING and now - push.at > rules.TTL_S:
                push.outcome = rules.EXPIRED
                _note(one, TOO_LATE, now)
            elif push.outcome == rules.PENDING:
                push.owner, push.until = self.owner, now + LEASE_S
                if self.mode != "live":
                    push.outcome = rules.WOULD_RING
        if any(p.device_id and p.kind != rules.UPDATE for p in pushes) and not (again and one.check_at):
            _check(one, now)
        if one.rev == rev and not pushes:
            return []
        return [
            Order(
                alarm_id=one.alarm_id,
                rev=one.rev,
                content=dict(one.content),
                groups={p.person_id: one.group_of(p.person_id) for p in pushes},
                pushes=tuple(pushes),
                copy=self._copy(one),
            )
        ]

    def _copy(self, one: Incident) -> Copy | None:
        """None for a message by hand, which its writer has already, and for one that nobody got."""
        people = set(one.ringing)
        if one.kind == rules.MESSAGE:
            if one.ordered or self.mode != "live":
                return None
            people |= one.groups.keys()
        return Copy(
            alarm_id=one.alarm_id,
            number=one.number,
            rev=one.rev,
            kind=one.kind,
            mode=one.mode,
            content=dict(one.content),
            group_keys=sorted(one.group_keys),
            person_ids=sorted(people),
            origin=one.origin,
            everybody=one.everybody,
            opened_at=one.opened_at,
            dispatched_at=one.dispatched_at,
        )

    def _on_intake(self, event: Event, directory: Directory, now: float) -> Done:
        """The word of one source about one alarm. New codes ring their people who did not ring yet, a
        better place is a silent update, and anything else is nothing new. In doubt it rings: a code that
        nobody knows, or whose people have no phone that rings, rings everybody."""
        one = self._opened(event, now)
        if one.mode != self.mode:
            return [Reply(self._intake_result(one))]
        one.origin = one.origin or event["source"]
        if event.get("memory"):
            _note(one, FROM_MEMORY, now)
        content = _with_place(one, event["source"], event["content"])
        codes = list(dict.fromkeys(rules.code(c) for c in event["codes"])) or [""]
        new, rev = [c for c in codes if c not in one.called], one.rev
        groups, everybody, why, off_list = [], False, [], set[str]()
        for code in new:
            named = directory.groups_of(code)
            members = frozenset[str]().union(*(g.members for g in named))
            listed = {p for p in members if directory.rings(p)}
            groups += [g for g in named if g not in groups]
            said = ""
            if not named:
                one.unknown_codes.append(code)
                said = f"Gruppe «{code}» unbekannt" if code else "ohne Gruppe"
            elif not members:
                said = f"Gruppe «{code}» ohne Mitglieder"
            elif not listed:
                # The station rings nobody of this group: so this wakes nobody.
                off_list |= members
            elif not directory.would_ring(listed):
                said = f"Gruppe «{code}» ohne Handy, das klingelt"
            if said:
                # A test alarm wakes nobody else.
                all_ = not (named and all(g.kind == "test" for g in named))
                everybody = everybody or all_
                informed = "informiert" if one.kind == rules.MESSAGE else "alarmiert"
                why.append(f"{said} – {'alle' if all_ else 'niemand sonst'} {informed}")
        one.everybody = one.everybody or everybody
        people = directory.everybody() if everybody else frozenset[str]()
        if event["at"] - one.opened_at <= rules.TTL_S:
            people |= one.unreached()
        pushes = one.call(directory, event["id"], codes, groups, people, content, event["at"], now)
        if off_list:
            pushes += one.off_list(event["id"], sorted(off_list - set(one.ringing)), event["at"])
        for text in why:
            phones = sum(1 for p in pushes if p.device_id and p.kind != rules.UPDATE)
            _note(one, f"{text} ({phones} Handys)", now)
        orders = self._order(one, pushes, rev, now)
        return [*orders, Reply(self._intake_result(one))]

    def _opened(self, event: Event, now: float) -> Incident:
        """The alarm that a source means. After INCIDENT_TTL_S without a word the same number is a new one."""
        number = event["number"]
        same = [o for o in self.open.values() if o.number == number and now - o.seen_at <= INCIDENT_TTL_S]
        one = max(same, key=lambda o: o.opened_at, default=None)
        if one is None:
            alarm_id = rules.occurrence_id(number, event["at"])
            one = Incident(alarm_id, number, self.mode, event["kind"], event["at"], now, event["dispatched_at"])
            self.open[alarm_id] = one
        elif not one.content:  # known by its pushes only (`put`)
            one.kind, one.dispatched_at = event["kind"], event["dispatched_at"]
        one.seen_at = now
        return one

    def _intake_result(self, one: Incident) -> dict[str, Any]:
        """The same for each repeat: the whole alarm, not what this call added."""
        rung = {(p.person_id, p.device_id) for p in one.pushes.values() if p.device_id and p.kind == one.kind}
        with_phone = one.with_phone()
        return {
            "alarm_id": one.alarm_id,
            "rev": one.rev,
            "mode": one.mode,
            "phones": len(rung),
            "people": len(with_phone),
            "without_phone": len(set(one.ringing) - with_phone),
            "unknown_codes": sorted(c for c in one.unknown_codes if c),
        }

    def _on_dispatch(self, event: Event, directory: Directory, now: float) -> Done:
        """An alarm, a test or a message by hand. Only the database decides one."""
        target = whom(event["group_keys"], event["named"], event["device_ids"])
        if first := self.open.get(event["alarm_id"]):
            return [again(first, event["kind"], target)]
        if refused := self._refuse(event, directory):
            return [refused]
        alarm_id = event["alarm_id"]
        one = Incident(alarm_id, alarm_id, self.mode, event["kind"], event["at"], now, event["at"])
        self.open[one.alarm_id] = one
        one.origin, one.ordered, one.target = BY_HAND, event["id"], target
        rev = one.rev
        groups = [g for g in directory.groups if g.key in event["group_keys"]]
        pushes = one.call(
            directory,
            event["id"],
            [BY_HAND],
            groups,
            frozenset(event["person_ids"]),
            event["content"],
            event["at"],
            now,
            device_ids=frozenset(event["device_ids"]),
        )
        people = set(event["person_ids"]).union(*(g.members for g in groups))
        listed = {p for p in people if directory.rings(p)}
        unknown = frozenset[str]().union(*(g.unknown for g in groups))
        one.result = {
            "alarm_id": one.alarm_id,
            "rev": one.rev,
            "mode": self.mode,
            "phones": sum(1 for p in pushes if p.device_id),
            "without_phone": len(listed - {d.person_id for d in directory.devices}),
            "not_on_list": len(people - listed) + len(unknown),
            "unknown": event["unknown"],
        }
        return [*self._order(one, pushes, rev, now), Reply({**one.result, "repeated": False})]

    def _on_resume(self, event: Event, _directory: Directory, now: float) -> Done:
        """The answer of the database to the order `event["order"]` did not come in time. If it took the order,
        this process sends it now."""
        one = self.open.get(event["alarm_id"])
        if one is None or one.ordered != event["order"]:
            return []
        ours = [p for p in one.pushes.values() if p.outcome == rules.PENDING and p.owner == self.owner]
        return self._order(one, ours, one.rev, now)

    def _refuse(self, event: Event, directory: Directory) -> Reply | None:
        if event["expected_mode"] not in (self.mode, None):
            return Reply(refused="mode")
        owners = {d.device_id: d.person_id for d in directory.devices}
        missing = (
            (set(event["group_keys"]) - {g.key for g in directory.groups})
            | (set(event["person_ids"]) - set(directory.people))
            | (set(event["device_ids"]) - set(owners))
        )
        if missing:
            return Reply(refused="target", detail=", ".join(sorted(missing)))
        person = event["person_id"]
        if person and any(owners[d] != person for d in event["device_ids"]):
            return Reply(refused="person")
        return None

    # -- results and recovery ---------------------------------------------------------------

    def _on_take(self, event: Event, directory: Directory, now: float) -> Done:
        """What no process does any more, and the checks that are due. The memory of one process does not
        know what another one sent: from it only its own are tried again."""
        done: Done = []
        for one in [o for o in self.open.values() if o.mode == self.mode]:
            if pushes := one.take(directory, now, self.owner if event.get("memory") else ""):
                done += self._order(one, pushes, one.rev, now, again=True)
            if one.check_at and one.check_at <= now:
                # One that Google does not take for minutes is not waited for: IT hears of it.
                if any(p.outcome == rules.PENDING and now - p.at < CHECK_AFTER_S for p in one.pushes.values()):
                    one.check_at = now + LEASE_S
                else:
                    one.check_at = now + JOB_LEASE_S
                    done.append(Check(one.alarm_id, one.check_at))
        return done

    def _on_checked(self, event: Event, _directory: Directory, _now: float) -> Done:
        """The notice `text` went out, or there was nothing to tell. A push that came meanwhile keeps its own
        check."""
        if one := self.open.get(event["alarm_id"]):
            one.told = event["text"] or one.told
            if one.check_at == event["until"]:
                one.check_at = None
        return []

    def _on_release(self, event: Event, _directory: Directory, now: float) -> Done:
        """This process ends: the next one takes its pushes, and the `checks` it did not end."""
        for one in self.open.values():
            for push in one.pushes.values():
                if push.outcome == rules.PENDING and push.owner == self.owner:
                    push.until = 0.0
            if one.check_at in event["checks"]:
                one.check_at = now
        return []


def _with_place(one: Incident, source: str, said: dict[str, Any]) -> dict[str, Any]:
    """The content of an alarm after a source said `said` about it. The first title and text stay: two
    sources write them differently, and each would undo the other. An address or a pin counts when there was
    none, or when it comes from the source that gave the present one."""
    old = one.content
    if not old:
        one.placed_by = source
        return said
    content = {**old, "title": old["title"] or said["title"], "text": old["text"] or said["text"]}
    first_pin = said["lat"] is not None and old["lat"] is None
    first_address = bool(said["address"]) and not old["address"]
    if not (first_pin or first_address or source == one.placed_by):
        return content
    one.placed_by = source
    address = said["address"] or old["address"]
    if said["lat"] is not None:
        pin = {"lat": said["lat"], "lng": said["lng"]}
    elif address == old["address"] or not old["address"]:
        pin = {"lat": old["lat"], "lng": old["lng"]}
    else:
        pin = {"lat": None, "lng": None}  # that of another address
    return {**content, "address": address, **pin}


def _note(one: Incident, text: str, now: float) -> None:
    """A line for the notice of this alarm."""
    if text not in one.notes:
        one.notes.append(text)
        _check(one, now)


def _check(one: Incident, now: float) -> None:
    """Nobody waits for a report about a test or a message by hand."""
    if one.kind == rules.ALARM or (one.kind == rules.MESSAGE and not one.ordered):
        one.check_at = now + CHECK_AFTER_S


def due_at(one: Incident) -> float | None:
    """When `take` has something to do for this alarm."""
    times = [one.check_at] if one.check_at else []
    times += [p.until for p in one.pushes.values() if p.outcome == rules.PENDING]
    return min(times, default=None)


def from_state(state: dict[str, Any]) -> Incident:
    """A row of `send_alarms`. A field that another version wrote is left out."""
    known = {f.name for f in fields(Incident)}
    return Incident(**{k: v for k, v in state.items() if k in known})


def notice(one: Incident, rang: dict[str, int] | None) -> str:
    """What is wrong with an alarm, in one text without names; "" for nothing. `rang`: person to the newest
    revision for which a phone rang, None when that cannot be read."""
    results = list(one.results(rang or {}).values())
    parts = list(one.notes)
    if missed := results.count(rules.NOT_SENT):
        total = len(results) - results.count(rules.NO_PHONE)
        parts.append(f"{missed} von {total} Personen nicht erreicht")
    # A phone confirms an alarm only.
    if (sent := results.count(rules.SENT)) and one.kind == rules.ALARM:
        why = " (Quittungen nicht lesbar)" if rang is None else ""
        parts.append(f"gesendet, keine Bestätigung von {sent} Personen{why}")
    if not parts:
        return ""
    return f"{'Mitteilung' if one.kind == rules.MESSAGE else 'Alarm'} {one.number}: {' · '.join(parts)}"


__all__ = ["Book", "Check", "Copy", "Done", "Event", "Order", "PushKey", "Reply", "due_at", "from_state", "notice"]
