"""The open alarms, and what each event makes of them.

A `Book` is what the tables `send_alarms` and `send_pushes` hold about the open alarms. `Book.apply` takes
one event – the word of a source, an alarm by hand, a result – and returns what the process must do.
store.py calls it within one database step, for one process at a time; sender.py calls the same on its last
copy when the database does not answer, and gives the event to the database later. So an event can come
twice, and the second time it changes nothing.

No clock, no network and no database here. An event has `name`, `id`, `at` (when it arrived) and what its method below
reads. One that was decided without the database is decided again when that is back, as if it came then. Two things
stay of the first time: `rang`, the first rings that went out for it, and `sent`, the `Copy` with their words.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, fields, replace
from typing import Any

from . import rules
from .rules import Directory, Incident, Push, PushKey

Event = dict[str, Any]

# All pushes of one event end this long after it arrived, waits and tries included.
SEND_LIMIT_S = 20
# The process that has a push says so again every HOLD_S while it sends. When it did not for LEASE_S it is gone, and any
# other takes the push.
LEASE_S = 10
HOLD_S = 3
# When to look who confirmed, and tell IT what is wrong with the alarm.
CHECK_AFTER_S = 180
# How long one process has for a check before another repeats it.
JOB_LEASE_S = 300
# A source may give a number to a new alarm two hours after the old one. By then this module must have
# forgotten the old one, or the new one would not ring.
INCIDENT_TTL_S = 100 * 60
# `due_at` once more, in the `data` of the row: an older server writes the column without what only this one plans, and
# hands this on as it was (store.py · `is_due`).
DUE = "due"

# `Incident.origin` of an alarm by hand, and the code its groups are called with.
BY_HAND = "by_hand"
# More new alarms than this of one source, key or admin within BURST_S: IT hears of it, once in BURST_QUIET_S. A
# program that runs wild or a key in wrong hands looks like that. Nothing is refused.
BURST = 5
BURST_S = 600
BURST_QUIET_S = 3600
NO_PHONE_REACHED = "kein Telefon erreicht"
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
    ordered_by: str = ""  # `person:<id>` or `key:<name>`, for an alarm by hand
    closed_at: float | None = None
    closed_by: str = ""
    revs: tuple[int, ...] = ()  # every one that phones can have
    failed: bool = False  # it rang and the database refused it: this is all that it has
    real_rev: int = 0  # `Incident.real_rev`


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
class Tell:
    """Something is wrong with this alarm that IT must hear at once."""

    alarm_id: str


@dataclass(frozen=True)
class Reply:
    """The answer to whoever sent the event: its `result`, or why an alarm by hand was `refused` (`mode`,
    `person`, `target`, `other_target`; `away`: of its groups nobody with a phone is available; `alarm`: there is none to end; `reopened`: not the one that they saw). A refused one rings nobody, also later.
    `store`: the database did not take the event. `unknown`: it did not answer, so an order by hand can ring all the same."""

    result: dict[str, Any] = field(default_factory=dict)
    refused: str = ""
    detail: str = ""


Done = list[Order | Check | Tell | Reply]


def whom(
    group_keys: Iterable[str], named: Iterable[str], device_ids: Iterable[str] = (), *, available_only: bool = False
) -> list[list[str]]:
    """What an alarm by hand names, to compare a repeat with the first one."""
    target = [sorted(set(each)) for each in (group_keys, named, device_ids)]
    return [*target, ["available_only"]] if available_only else target


def again(first: Incident, kind: str, target: list[list[str]]) -> Reply:
    """A reference that was taken before gets its first result, whatever has changed since – but not for other
    people, and a test is no alarm."""
    if first.target != target or first.kind != kind:
        return Reply(refused="other_target")
    return Reply({**first.result, "repeated": True})


@dataclass
class Book:
    """`owner` is this process, `mode` shadow or live. `open` has the alarms of the other mode too: they are
    known, and nothing is sent for them. `rings`: how often an iPhone rings for a new alarm (rules.py)."""

    owner: str
    mode: str
    rings: int = 1
    open: dict[str, Incident] = field(default_factory=dict)

    # -- keeping it -----------------------------------------------------------------------

    def put(self, push: Push) -> None:
        """What became of a push that this process sent. One that is another ring in the book was planned without the
        database, and counts for nothing."""
        one = self.open.get(push.alarm_id)
        if one is None:
            return
        known = one.pushes.setdefault(push.key, replace(push))  # it can have begun while the database decided its event
        if known.r != push.r:
            return
        one.rev = max(one.rev, push.rev)
        known.unsure = known.unsure or push.unsure
        if known.outcome == rules.PENDING or push.outcome == rules.SENT:
            if push.outcome == rules.SENT:  # the words that the phone has
                known.rev = max(known.rev, push.rev) if known.outcome == rules.SENT else push.rev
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
            "end": self._on_end,
            "note": self._on_note,
            "resume": self._on_resume,
            "take": self._on_take,
            "checked": self._on_checked,
            "release": self._on_release,
        }
        return handlers[event["name"]](event, directory, now)

    def _order(
        self, one: Incident, pushes: list[Push], rev: int, now: float, again: bool = False, sent: int = 0
    ) -> Done:
        """The order for new pushes, or none when `rev` is still the one of the alarm. They belong to this
        process from now on. `again`: for pushes of before, which do not put off the check that is planned. `sent`: the revision that
        phones got from memory."""
        for push in pushes:
            if push.outcome == rules.PENDING and now - push.at > rules.TTL_S:
                push.outcome = rules.EXPIRED
                _note(one, TOO_LATE, now)
            elif push.outcome == rules.PENDING:
                push.owner, push.until = self.owner, now + LEASE_S
                if self.mode != "live":
                    push.outcome = rules.WOULD_RING
        if any(p.device_id and p.kind not in rules.FOLLOWS for p in pushes) and not (again and one.check_at):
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
                copy=self._copy(one, {one.rev, sent, *(p.rev for p in one.pushes.values() if p.device_id)} - {0}),
            )
        ]

    def _copy(self, one: Incident, revs: set[int]) -> Copy | None:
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
            ordered_by=one.ordered_by,
            closed_at=one.closed_at,
            closed_by=one.closed_by,
            revs=tuple(sorted(revs)),
            real_rev=one.real_rev,
        )

    def _on_intake(self, event: Event, directory: Directory, now: float) -> Done:
        """The word of one source about one alarm. New codes ring their people who did not ring yet, a
        better place is a silent update, and anything else is nothing new. In doubt it rings: a code that
        nobody knows, or whose people have no phone that rings, rings everybody. An alarm that somebody ended
        opens again for a further code only."""
        one = self._opened(event, now)
        if one.mode != self.mode:
            return [Reply(self._intake_result(one))]
        one.origin = one.origin or event["source"]
        sent: Copy | None = event.get("sent")
        rang: list[Push] = event.get("rang", [])
        before = one.rev
        if sent and rang:
            one.rev = max(one.rev, sent.rev, *(p.rev for p in rang)) + 1
        content = self._content(one, event)
        codes = list(dict.fromkeys(rules.code(c) for c in event["codes"])) or [""]
        new, rev, notes = [c for c in codes if c not in one.called], before, len(one.notes)
        edited, was = bool(one.content) and content != one.content, one.kind
        if one.kind != rules.MESSAGE and new:
            tests = all(gs and all(g.kind == "test" for g in gs) for gs in map(directory.groups_of, new))
            one.kind = rules.TEST if tests and (not one.called or was == rules.TEST) else rules.ALARM
        real = was == rules.TEST and one.kind == rules.ALARM
        goes_on = bool(new) or edited or event["source"] != one.origin
        news = edited or real or (goes_on and bool(one.called_off))
        if goes_on:
            one.called_off = ""
        address = event["content"].get("address") or ""
        if address and address not in one.addresses:
            one.addresses.append(address)
        if one.kind != rules.MESSAGE and (new or edited):
            self._one_more_at(address, one)
        opened_again = bool(new) and one.closed_at is not None
        if opened_again:
            one.closed_at, one.closed_by = None, ""
        if not one.called:
            self._count(one, now)
        groups, everybody, why, off_list, unknown = [], False, [], set[str](), False
        for code in new:
            named = directory.groups_of(code)
            members = frozenset[str]().union(*(g.members for g in named))
            listed = {p for p in members if directory.rings(p)}
            groups += [g for g in named if g not in groups]
            said = ""
            if not named:
                one.unknown_codes.append(code)
                everybody = unknown = True
            elif not members:
                said = f"Gruppe «{code}» ohne Mitglieder"
            elif not listed:
                # The station rings nobody of this group: so this wakes nobody.
                off_list |= members
            elif not directory.would_ring(listed):
                said = f"Gruppe «{code}» ohne Telefon, das klingelt"
            if said:
                # A test alarm wakes nobody else.
                all_ = not (named and all(g.kind == "test" for g in named))
                everybody = everybody or all_
                informed = "informiert" if one.kind == rules.MESSAGE else "alarmiert"
                why.append(f"{said} – {'alle' if all_ else 'niemand sonst'} {informed}")
        if unknown:
            # ⚠️ Only how many: it is free text of the source, and can be a name.
            many = sum(1 for c in one.unknown_codes if c)
            said = f"{many} unbekannte{'r Code' if many == 1 else ' Codes'}" if many else "ohne Gruppe"
            why.append(f"{said} – alle {'informiert' if one.kind == rules.MESSAGE else 'alarmiert'}")
        one.everybody = one.everybody or everybody
        people = directory.everybody() if everybody else frozenset[str]()
        pushes = one.call(
            directory,
            event["id"],
            codes,
            groups,
            people,
            content,
            event["at"],
            now,
            opened_again=opened_again,
            memory=event.get("memory", False),
            again=one.unreached(directory, now, news) if one.closed_at is None else {},
        )
        if real:
            one.real_rev = one.rev
        if real or edited:
            # What rang from memory said the same with its own revision, and can be answered already. Words that only the
            # memory has got no revision of their own: no answer is one to them yet.
            same = sent and rang and sent.rev > before and sent.content == one.content
            one.words_rev = sent.rev if sent and same else one.rev + (not new and event.get("memory", False))
        one.rang_real(rang)
        if event.get("calls_off") and one.kind == rules.MESSAGE and new:
            self._call_off(event["calls_off"], one)
        if off_list:
            pushes += one.off_list(event["id"], sorted(off_list - set(one.ringing)), event["at"])
        for text in why:
            phones = sum(1 for p in pushes if p.device_id and p.kind not in rules.FOLLOWS)
            _note(one, f"{text} ({phones} Telefone)", now)
        if sent and rang:
            pushes = one.adopt(directory, event["id"], pushes, rang, sent.content, now)
        orders = self._order(one, pushes, rev, now, sent=sent.rev if sent and rang else 0)
        return [*orders, *self._tell(one, notes, bool(new), now), Reply(self._intake_result(one))]

    def _call_off(self, address: str, said: Incident) -> None:
        """The message `said` calls off the alarm at `address`: nobody rings late or again for it. It stays open, and
        whoever it has not reached gets the message. ⚠️ Only when it is sure which alarm is meant: just one was ever at this
        address, also among those that are over or a test, and it is there, open, of the same source and with exactly the same
        groups. In doubt it rings on. The message can name its groups one after the other: each time it lets go of the
        alarm that it called off, so it never holds two."""
        for one in self.open.values():
            if one.called_off == said.alarm_id:
                one.called_off = ""
        there = [o for o in self.open.values() if o.kind != rules.MESSAGE and o.was_at(address)]
        if len(there) != 1:
            return
        (one,) = there
        fits = one.kind == rules.ALARM and one.closed_at is None and one.mode == self.mode
        fits = fits and one.content.get("address") == address
        if fits and one.origin == said.origin and set(one.called) == set(said.called):
            one.called_off = said.alarm_id

    def _one_more_at(self, address: str, new: Incident) -> None:
        """A further alarm at this address, or new words of it: nobody knows any more which one was called off."""
        for one in self.open.values():
            if one is not new and one.called_off and one.was_at(address):
                one.called_off = ""

    def _tell(self, one: Incident, notes: int, decided: bool, now: float) -> list[Tell]:
        """Whether IT must hear of this alarm now: a further note since there were `notes`, or nobody was rung."""
        nobody = decided and one.kind == rules.ALARM and not one.with_phone()
        if nobody:
            _check(one, now)  # a notice that does not go out is tried again
        return [Tell(one.alarm_id)] if _reported(one) and (nobody or len(one.notes) > notes) else []

    def _count(self, one: Incident, now: float) -> None:
        """A note when this new alarm is one too many of its caller."""
        if one.kind == rules.MESSAGE or (one.ordered and not one.ordered_by):  # a member tests the own phone
            return
        caller = one.ordered_by or one.origin
        theirs = [o for o in self.open.values() if (o.ordered_by or o.origin) == caller and o.kind != rules.MESSAGE]
        many = sum(1 for o in theirs if now - o.opened_at <= BURST_S)
        if many > BURST and not any(now - o.burst_at < BURST_QUIET_S for o in theirs):
            one.burst_at = now
            kind, _, name = caller.rpartition(":")
            who = "einer Person" if kind == "person" else f"«{name}»"
            _note(one, f"{many} neue Alarme in {BURST_S // 60} Minuten von {who}", now)

    def _content(self, one: Incident, event: Event) -> dict[str, Any]:
        """What the alarm says after this event. An older word of the same source that comes late changes nothing."""
        source, seq = event["source"], event.get("seq")
        if seq is not None:
            if one.content and seq < one.seqs.get(source, seq):
                return one.content
            one.seqs[source] = seq
        return _with_place(one, source, event["content"])

    def _opened(self, event: Event, now: float) -> Incident:
        """The alarm that a source means. An `occurrence` is its id, whatever its number is. Without one it is the last
        alarm with the number, until INCIDENT_TTL_S after its last word. A message never stands for an alarm."""
        number, occurrence = event["number"], event.get("occurrence")
        known = event["sent"].alarm_id if event.get("rang") else None  # phones have it by this id
        message = event["kind"] == rules.MESSAGE
        alike = [o for o in self.open.values() if (o.kind == rules.MESSAGE) == message and not o.ordered]
        one: Incident | None
        if own := known or occurrence:
            one = self.open.get(own)
        else:
            same = [o for o in alike if o.number == number and now - o.seen_at <= INCIDENT_TTL_S]
            one = max(same, key=lambda o: o.opened_at, default=None)
        if one is None:
            alarm_id = own or rules.numbered_id(event["kind"], number, event["at"])
            one = Incident(alarm_id, number, self.mode, event["kind"], event["at"], now, event["dispatched_at"])
            one.rings = self.rings
            self.open[alarm_id] = one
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
        away = event.get("away")  # None = the whole groups
        target = whom(event["group_keys"], event["named"], event["device_ids"], available_only=away is not None)
        if first := self.open.get(event["alarm_id"]):
            return [again(first, event["kind"], target)]
        if refused := self._refuse(event, directory):
            return [refused]
        groups = [g for g in directory.groups if g.key in event["group_keys"]]
        named = frozenset(event["person_ids"])
        members = frozenset[str]().union(*(g.members for g in groups))
        left_out = members.intersection(away or ()) - named
        people = (members | named) - left_out
        listed = {p for p in people if directory.rings(p)}
        owners = {d.person_id for d in directory.devices}
        if left_out and not listed & owners:
            return [Reply(refused="away")]
        alarm_id = event["alarm_id"]
        one = Incident(alarm_id, alarm_id, self.mode, event["kind"], event["at"], now, event["at"])
        self.open[one.alarm_id] = one
        one.origin, one.ordered, one.target = BY_HAND, event["id"], target
        one.ordered_by, one.rings = event.get("by", ""), self.rings
        rev = one.rev
        self._count(one, now)
        pushes = one.call(
            directory,
            event["id"],
            [BY_HAND],
            groups,
            named,
            event["content"],
            event["at"],
            now,
            device_ids=frozenset(event["device_ids"]),
            away=left_out,
        )
        unknown = frozenset[str]().union(*(g.unknown for g in groups))
        one.result = {
            "alarm_id": one.alarm_id,
            "rev": one.rev,
            "mode": self.mode,
            "phones": sum(1 for p in pushes if p.device_id),
            "without_phone": len(listed - owners),
            "not_on_list": len(people - listed) + len(unknown),
            "away": sum(1 for p in left_out if directory.rings(p)),
            "unknown": event["unknown"],
        }
        orders = self._order(one, pushes, rev, now)
        return [*orders, *self._tell(one, 0, True, now), Reply({**one.result, "repeated": False})]

    def _on_end(self, event: Event, directory: Directory, now: float) -> Done:
        """Somebody ends the alarm that they see at revision `rev`. Again changes nothing: the first one counts, and it
        never ends what opened again since."""
        one = self.open.get(event["alarm_id"])
        if one is None or one.kind == rules.MESSAGE:
            return [Reply(refused="alarm")]
        if one.closed_at is not None:
            return [Reply()]
        if event["rev"] < one.opened_rev:
            return [Reply(refused="reopened")]
        rev = one.rev
        pushes = one.end(directory, event["id"], event["by"], event["at"], now)
        if one.mode != self.mode:
            for push in pushes:
                del one.pushes[push.key]
            pushes = []
        return [*self._order(one, pushes, rev, now), Reply()]

    def _on_note(self, event: Event, _directory: Directory, now: float) -> Done:
        """Sending found something wrong with an alarm."""
        one = self.open.get(event["alarm_id"])
        if one is None:
            return []
        notes = len(one.notes)
        _note(one, event["text"], now)
        return list(self._tell(one, notes, False, now))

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
        """What no process does any more, and the checks that are due. `holds`: the pushes that this process is
        sending. Without the database (`memory`) it knows only of its own."""
        done: Done = []
        for key in event["holds"]:
            push = one.pushes.get(key) if (one := self.open.get(key[0])) else None
            if push and push.outcome == rules.PENDING and (push.owner == self.owner or push.until <= now):
                push.owner, push.until = self.owner, now + LEASE_S
        for one in [o for o in self.open.values() if o.mode == self.mode]:
            pushes = one.take(directory, now, self.owner if event.get("memory") else "")
            if not event.get("memory"):  # its copy of the phones is an old one
                pushes += one.late(directory, now)
            if pushes := [*pushes, *one.ring_again(directory, now)]:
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
            one.missed = max(one.missed, event.get("missed", 0))
            if event["until"] is not None and one.check_at == event["until"]:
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
    """The content of an alarm after a source said `said` about it. Two sources write their words differently, and each
    would undo the other: so a title, a text, an address or a pin counts when there was none, or when it comes from the
    source that gave the present one. What a source leaves out stays."""
    old = one.content
    if not old:
        one.placed_by = source
        one.worded_by = {name: source for name in ("title", "text") if said[name]}
        return said
    content = dict(old)
    for name in ("title", "text"):
        # an alarm of an earlier version does not say who worded it
        if said[name] and (not old[name] or one.worded_by.get(name, one.origin) == source):
            content[name], one.worded_by[name] = said[name], source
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


def _reported(one: Incident) -> bool:
    """Nobody waits for a report about a test or a message by hand."""
    return one.kind == rules.ALARM or not one.ordered or one.burst_at > 0


def _note(one: Incident, text: str, now: float) -> None:
    """A line for the notice of this alarm."""
    if text not in one.notes:
        one.notes.append(text)
        _check(one, now)


def _check(one: Incident, now: float) -> None:
    if _reported(one):
        one.check_at = now + CHECK_AFTER_S


def due_at(one: Incident) -> float | None:
    """When `take` has something to do for this alarm."""
    times = [at for at in (one.check_at, one.look_at) if at]
    times += [p.until for p in one.pushes.values() if p.outcome == rules.PENDING]
    times += [p.until for p in one.second_tries()]
    times += [at for at, _push in one.next_rings()]
    return min(times, default=None)


def from_state(state: dict[str, Any]) -> Incident:
    """A row of `send_alarms`. During a deploy it can have fields of a newer version: they stay in it. ⚠️ A server that
    knows no `words_rev` can have changed it since: then no answer of before is one to what it says now, and it did not
    plan to look for phones that come late."""
    known = {f.name for f in fields(Incident)} - {"pushes", "other"}
    one = Incident(**{k: v for k, v in state.items() if k in known})
    one.other = {k: v for k, v in state.items() if k not in known and k != DUE}
    if one.written_rev != one.rev:
        one.words_rev, one.real_rev = one.rev, one.rev if one.kind == rules.ALARM else 0
        one.called_off, one.written_rev = "", one.rev
        if one.kind != rules.TEST and one.closed_at is None:
            one.look_at = one.seen_at
    return one


def notice(one: Incident, rang: dict[str, int] | None, below: int | None = None) -> str:
    """What is wrong with an alarm, in one text without names; "" for nothing. `rang`: person to the newest `r` for
    which a phone rang, None when that cannot be read. `below`: say it when less than so many percent of the people
    confirmed; None while it is too early for that."""
    parts = list(one.notes)
    missed = max(one.missed, 0 if below is None else one.got_nothing(rang or {}))
    if missed and not any(NO_PHONE_REACHED in note for note in one.notes):
        parts.append(f"{f'{missed} Telefone haben' if missed > 1 else '1 Telefon hat'} den Alarm nicht bekommen")
    if one.kind == rules.ALARM and not one.with_phone():
        parts.append("niemand wurde alarmiert")
    elif below is not None and one.kind != rules.MESSAGE:
        results = list(one.results(rang or {}).values())
        confirmed = results.count(rules.CONFIRMED)
        if confirmed * 100 < below * len(results):
            why = " (Quittungen nicht lesbar)" if rang is None else ""
            parts.append(f"nur {confirmed} von {len(results)} Personen bestätigt{why}")
    if not parts:
        return ""
    name = {rules.MESSAGE: "Mitteilung", rules.TEST: "Testalarm"}.get(one.kind, "Alarm")
    return f"{name} {one.number}: {' · '.join(parts)}"


__all__ = [
    "Book",
    "Check",
    "Copy",
    "Done",
    "Event",
    "Order",
    "PushKey",
    "Reply",
    "Tell",
    "due_at",
    "from_state",
    "notice",
]
