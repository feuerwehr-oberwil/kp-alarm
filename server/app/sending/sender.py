"""Ringing the phones, once and also after a crash.

An alarm names codes; the directory says which groups that is, who is in them and which phones they have. Who
rings is in rules.py, what an event does in book.py.

The tables are the only truth (store.py): each push is a row before it is sent, and it belongs to one process
for a short time. A copy stays in memory (`book`, `directory`), for the case that the database does not answer:
then an alarm of a source rings from it, and the database gets the event later.

The rest of this file: `maintain` runs for the life of the server, `_step` is one event, `_carry_out` sends
what it asks for, `_check` looks afterwards.
"""

import asyncio
import heapq
import logging
import time
from collections.abc import AsyncGenerator, Coroutine, Sequence
from contextlib import asynccontextmanager, nullcontext, suppress
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import uuid4

import httpx

from . import rules
from .book import (
    HOLD_S,
    INCIDENT_TTL_S,
    NO_PHONE_REACHED,
    SEND_LIMIT_S,
    Book,
    Check,
    Copy,
    Done,
    Event,
    Order,
    Reply,
    Tell,
    again,
    due_at,
    notice,
    whom,
)
from .fcm import Fcm
from .store import Station, Store, away

logger = logging.getLogger(__name__)

# How often the sender looks for pushes and checks that wait for a process. With LEASE_S it says how long an alarm
# waits when a process is killed before it sends.
TAKE_S = 5
# Connections to Google at a time: few, so that a hundred handshakes hold up nothing else.
CONNECTIONS = 100
# Of these, what everything but a first ring may use, and in which order. Each step of the order leaves SPARE more places
# free, so that slow ones hold up nothing before them.
BACKGROUND = 30
SPARE = 6
ORDER = {rules.ENDED: 0, rules.UPDATE: 1, rules.MESSAGE: 1, rules.ALARM: 2, rules.CHECK: 3}
# And for a fresh copy of the phones, and a valid Google token.
REFRESH_S = 60
# The phones are read again right before each try, but not more often than this for a hundred of them.
FRESH_S = 1
# An event that the database did not take after this is decided from memory.
STEP_LIMIT_S = 2
# Results of pushes within this time go to the database together.
SAVE_GATHER_S = 0.2
# A push that Google did not take in SEND_LIMIT_S is tried again after this, until the alarm is TTL_S old.
RETRY_S = 3
#: A further try of a push looks again at the phones, the answers and the alarm, when the last look began longer ago than
#: the first, and waits for it no longer than the second.
AGAIN_FRESH_S, AGAIN_WAITS_S = 0.1, 0.5
# How often an update looks whether another process still sends the alarm.
OTHER_PROCESS_S = 0.5
# How long the end of an alarm waits for the alarm on its way to the same phone. Then it goes all the same.
END_WAITS_S = 10
# Before rings that are due go out, so that those of one moment go together.
RING_GATHER_S = 0.5
# Google takes our sign-in no more for this long: IT hears of it, also without an alarm.
SIGN_IN_S = 300
# Without a new look at the phones for this long `maintain` hangs, or the database does not answer it.
LOOP_LIMIT_S = 180
SHUTDOWN_S = 5
# Then it writes the results and sends the notices that wait, all within this.
LAST_WORDS_S = 4


Hindrance = Literal["", "off", "old_list", "not_stored", "no_sign_in", "no_phone", "refused"]


@dataclass(frozen=True)
class State:
    """`reason`: why an alarm of now might not ring as it should. The rest is what this process holds for an alarm without
    the database: the phones (None = never read), how old that list is, and a sign-in at Google that is valid now."""

    reason: Hindrance
    phones: int | None
    phones_read_s: int | None
    signed_in: bool


class Sender:
    """One per process. Every method that a task runs may raise: `_run` logs it.

    `mode` is off, shadow (decides and records, sends to no phone) or live. While it is off only `earlier`
    may be called. `iphone_rings`: how often an iPhone rings while its owner does not answer. `notice_below`: IT
    hears of an alarm that less than so many percent of its people confirmed."""

    def __init__(
        self,
        url: str,
        station: Station,
        mode: str,
        service_account: str = "",
        client: httpx.AsyncClient | None = None,
        *,
        iphone_rings: int = 1,
        notice_below: int = 70,
    ) -> None:
        self.mode = mode
        self.store = Store(url, station)
        self.book = Book(uuid4().hex, mode, iphone_rings)
        self._notice_below = notice_below
        self.directory: rules.Directory | None = None
        self._phones: dict[tuple[str, str], rules.Device] = {}  # of `directory`
        self._station = station
        self._read_at = float("-inf")  # when `directory` was read
        self._reading: asyncio.Task[None] | None = None
        self._looked_at = float("-inf")  # when the last `_look` that ended began
        self._looking: asyncio.Task[None] | None = None
        self._store_error = ""
        self._turn = asyncio.Lock()  # one step at a time
        self._unwritten: list[Event] = []  # events that the database did not take
        self._results: dict[rules.PushKey, rules.Push] = {}  # pushes that it does not have yet
        self._saver: asyncio.Task[None] | None = None
        self._sending: dict[rules.PushKey, asyncio.Task[None]] = {}
        self._checks: set[float] = set()  # that this process has begun
        self._notices: dict[str, str] = {}  # alarm -> notice not sent yet
        # What the database refuses: when an alarm last came, and the codes that rang for it. Its repeats ring nobody.
        self._refused: dict[tuple[str, str], tuple[float, set[str]]] = {}
        self._aside: set[str] = set()  # the refused events: no result of theirs is stored
        self._holding: asyncio.Task[None] | None = None
        self._places = _Places(BACKGROUND)
        self._renewing: asyncio.Task[None] | None = None
        self._ringing: asyncio.Task[None] | None = None
        self._no_sign_in: float | None = None  # since when Google refuses the sign-in
        self._told_sign_in = False
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(8, connect=3, pool=SEND_LIMIT_S), limits=httpx.Limits(max_connections=CONNECTIONS)
        )
        self._fcm = Fcm(service_account, self._client) if mode == "live" else None
        self._tasks: set[asyncio.Task[None]] = set()
        self._alarm_tasks: set[asyncio.Task[None]] = set()  # a shutdown gives them SHUTDOWN_S

    # -- tasks --------------------------------------------------------------------------

    def spawn(self, name: str, coro: Coroutine[Any, Any, Any], alarm: bool = False) -> asyncio.Task[None]:
        """Run `coro` as a task of its own; an error in it ends in the log."""
        task = asyncio.create_task(self._run(name, coro), name=f"sending:{name}")
        for tasks in (self._tasks, self._alarm_tasks) if alarm else (self._tasks,):
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return task

    async def _run(self, name: str, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            await coro
        except Exception as e:  # noqa: BLE001 — the text of an error can quote a row
            logger.error("%s failed: %s", name, type(e).__name__)

    async def settled(self) -> None:
        """Until the pushes of now have ended."""
        while tasks := set(self._alarm_tasks):
            await asyncio.wait(tasks)

    async def shutdown(self) -> None:
        """Let running pushes end for a moment, then stop everything and give the rest to the next process."""
        with suppress(TimeoutError):
            async with asyncio.timeout(SHUTDOWN_S):
                await self.settled()
        tasks = set(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with suppress(TimeoutError):
            async with asyncio.timeout(LAST_WORDS_S):
                await self._run("last words", self._last_words())
        await self._client.aclose()
        with suppress(TimeoutError):
            async with asyncio.timeout(1):
                await self._run("database close", self.store.close())

    async def _last_words(self) -> None:
        """The next process sends what this one leaves, and the notices of its checks. A notice that is
        already due goes out now; so does each one that the database does not hold."""
        if not (self.book.open or self._unwritten):
            return
        saved = await self._write([_event("release", checks=list(self._checks))]) is not None
        texts = dict(self._notices)
        if not saved:
            for alarm_id, one in self.book.open.items():
                if one.check_at and (text := notice(one, {}, self._notice_below)):
                    texts[alarm_id] = f"{text} (Neustart, nicht gespeichert)"
        if self.mode != "live":
            return
        for alarm_id, text in texts.items():
            open_ = self.book.open.get(alarm_id)
            if await self._tell(text, alarm_id) and saved and open_:
                await self._write([_event("checked", alarm_id=alarm_id, until=open_.check_at, text=text)])

    async def maintain(self) -> None:
        """For the life of the server: what waits for a process, and a fresh copy of the phones and a valid
        Google token before an alarm needs them."""
        while True:
            await self._run("phones", self._read())
            if self._fcm:
                await self._run("Google sign-in", self._sign_in(self._fcm))
            for _ in range(REFRESH_S // TAKE_S):
                await self._run("take", self.take())
                await asyncio.sleep(TAKE_S)

    async def _sign_in(self, fcm: Fcm) -> None:
        """A valid Google token. Without one no phone rings, so IT hears of it before an alarm needs it."""
        try:
            await fcm.warm()
        except Exception:
            self._no_sign_in = self._no_sign_in or time.monotonic()
            if not self._told_sign_in and time.monotonic() - self._no_sign_in >= SIGN_IN_S:
                self._told_sign_in = await self._tell(
                    "Google nimmt die Anmeldung nicht an: kein Telefon würde klingeln"
                )
            raise
        self._no_sign_in = None
        if self._told_sign_in:
            self._told_sign_in = not await self._tell("Google nimmt die Anmeldung wieder an")

    # -- the phones ---------------------------------------------------------------------

    async def _read(self) -> None:
        started = time.monotonic()
        self._take_over(await self.store.directory(), started)

    def _take_over(self, directory: rules.Directory, started: float) -> None:
        """An older read that ends later changes nothing."""
        if started >= self._read_at:
            self.directory, self._read_at = directory, started
            self._phones = {(d.person_id, d.device_id): d for d in directory.devices}

    def ready(self) -> bool:
        """An alarm would ring, also when the database goes away now: the phones were read, and Google knows us."""
        return self.directory is not None and (self._fcm is None or self._fcm.signed_in)

    def hindered(self) -> Hindrance:
        """What is wrong with the next alarm by what this process knows, for the ping to the watch outside; "" = nothing.
        ⚠️ No proof that it would not ring: an alarm reads the phones and signs in itself."""
        if time.monotonic() - self._read_at > LOOP_LIMIT_S:
            return "old_list"
        if self._unwritten:
            return "not_stored"
        if self._fcm and not self._fcm.token_valid:
            return "no_sign_in"
        phones = self.directory
        if self.mode == "live" and not (phones and phones.would_ring(phones.everybody())):
            return "no_phone"
        return ""

    def state(self) -> State:
        """What this process can say between two alarms, without the database."""
        refused = self.mode == "live" and self._google_refused()
        age = time.monotonic() - self._read_at
        return State(
            reason="off" if self.mode == "off" else self.hindered() or ("refused" if refused else ""),
            phones=len(self.directory.devices) if self.directory else None,
            phones_read_s=int(age) if self.directory else None,
            signed_in=self._fcm is not None and self._fcm.token_valid,
        )

    def _google_refused(self) -> bool:
        """Google took the last alarm for no phone at all, or the last silent question of every phone. A new alarm can
        find that this is over."""
        phones = {d.device_id for d in self.directory.devices} if self.directory else set()
        if self.directory and phones and phones <= self.directory.refused:
            return True
        for one in sorted(self.book.open.values(), key=lambda o: o.opened_at, reverse=True):
            answered = [p for p in one.pushes.values() if p.device_id and (p.refused or p.outcome == rules.SENT)]
            if answered and one.kind == rules.ALARM and one.mode == self.mode:
                return all(p.refused for p in answered)
        return False

    async def _phone(
        self, person_id: str, device_id: str | None, left: float, since: float | None = None
    ) -> rules.Device | None:
        """The phone as it is now – or by a read that began after `since` – and None when it is not this person's
        or must not ring any more. While the database does not answer: as it was last, without a wait. `left`: the
        seconds in which the push can still go out; at most half of them are for this."""
        since = time.monotonic() - FRESH_S if since is None else since
        end = time.monotonic() + min(STEP_LIMIT_S, left / 2)
        for _ in range(2):  # the read that runs can have begun too early
            if self._read_at >= since or self._store_error or (wait := end - time.monotonic()) <= 0:
                break
            if self._reading is None or self._reading.done():
                self._reading = self.spawn("phones", self._read())
            await asyncio.wait({self._reading}, timeout=wait)
        return self._phones.get((person_id, device_id or ""))

    async def _look_again(self, left: float) -> None:
        """Before a further try: the phones, who answered, and what another process took meanwhile. All pushes share one
        look. It waits AGAIN_WAITS_S at most, and then goes on with what is here. `left` as in `_phone`."""
        since = time.monotonic() - AGAIN_FRESH_S
        end = time.monotonic() + min(AGAIN_WAITS_S, left / 2)
        for _ in range(2):  # as in `_phone`
            if self._looked_at >= since or self._store_error or (wait := end - time.monotonic()) <= 0:
                break
            if self._looking is None or self._looking.done():
                self._looking = self.spawn("look", self._look())
            await asyncio.wait({self._looking}, timeout=wait)

    async def _look(self) -> None:
        started = time.monotonic()
        _, done = await asyncio.gather(self._read(), self._write([]))
        self._do(done or [], started)
        self._looked_at = started

    # -- one step -----------------------------------------------------------------------

    async def _write(self, events: Sequence[Event]) -> list[Done] | None:
        """Give the database `events`, after what it did not take before. None when it does not answer within
        STEP_LIMIT_S, or refuses one of them: that one is marked `refused`."""

        async def write() -> list[Done] | None:
            async with self._turn:
                before = list(self._unwritten)
                try:
                    done = await self._store([*before, *events], dict(self._results))
                except Exception as e:
                    if away(e):
                        raise
                    return await self._apart(before, events)
                self._store_error = ""
                self._do(done[: len(before)], time.monotonic())
                return done[len(before) :]

        task = asyncio.create_task(self._quiet(write()))
        try:
            # A cancelled database call can take long to end: nobody waits for it.
            await asyncio.wait({task}, timeout=STEP_LIMIT_S)
        finally:
            if not task.done():
                task.cancel()
                self._store_failed("TimeoutError")
        return task.result() if task.done() and not task.cancelled() else None

    async def _store(self, events: Sequence[Event], results: dict[rules.PushKey, rules.Push]) -> list[Done]:
        """One step in the database, and what it has then is no longer waiting here."""
        for key in results:
            self._results.pop(key, None)  # one that ends meanwhile adds itself again
        of = {e["id"][: rules.EVENT_ID]: e for e in events}
        for event in events:
            event |= {"rang": [], "memory": False}
        others = []
        for push in results.values():
            if theirs := of.get(push.event[: rules.EVENT_ID]):
                theirs["rang"].append(push)
            else:
                others.append(push)
        started = time.monotonic()
        try:
            step = await self.store.step(events, others, self.book)
        except BaseException:
            self._results = {**results, **self._results}
            raise
        # No await from here on: a caller that gave up has not got this far.
        ids = {e["id"] for e in events}
        self._unwritten = [e for e in self._unwritten if e["id"] not in ids]
        self.book = step.book
        if step.directory:
            self._take_over(step.directory, started)
        for push in self._results.values():  # they ended meanwhile
            self.book.put(push)
        return step.done

    async def _apart(self, before: Sequence[Event], events: Sequence[Event]) -> list[Done] | None:
        """The database answers, but something in the step is not for it, and would hold up everything after it. So each
        event goes alone, with the results of its own pushes, and what is refused then is set aside."""
        await self._store([], {})  # raises when it takes nothing at all
        self._store_error = ""
        others: dict[str, dict[rules.PushKey, rules.Push]] = {}
        for key, push in self._results.items():
            if not self._is_waiting(push):
                others.setdefault(push.alarm_id, {})[key] = push
        for alarm_id, results in others.items():
            try:
                await self._store([], results)
            except Exception as e:
                if away(e):
                    raise
                logger.error("The database refuses results of %s: %s", alarm_id, type(e).__name__)
                for key in results:
                    self._results.pop(key, None)
        done: list[Done] | None = []
        for event in [*before, *events]:
            theirs = {k: p for k, p in self._results.items() if p.event.startswith(event["id"][: rules.EVENT_ID])}
            try:
                (part,) = await self._store([event], theirs)
            except Exception as e:
                if away(e):
                    raise
                # The text of the error can quote a row, so only its type is said.
                logger.error("The database refuses an event %s: %s", event["name"], type(e).__name__)
                event["refused"] = True
                if event in before:
                    self._unwritten = [w for w in self._unwritten if w is not event]
                    self._set_aside(event, bool(self._further_codes(event)))
                else:
                    done = None
                continue
            if event in before or done is None:
                self._do([part], time.monotonic())
            else:
                done.append(part)
        return done

    def _further_codes(self, event: Event) -> list[str]:
        """The codes of a refused event that did not ring yet. They count as rung from now on."""
        if event["name"] != "intake":
            return []
        name, now = (event["kind"], event["occurrence"] or event["number"]), time.time()
        at, rung = self._refused.get(name, (0.0, set[str]()))
        rung = rung if now - at <= INCIDENT_TTL_S else set()
        codes = {rules.code(c) for c in event["codes"]} or {""}
        self._refused[name] = now, rung | codes
        return sorted(codes - rung)

    def _set_aside(self, event: Event, first: bool) -> None:
        """An event that the database refuses: nothing of it stays in the queue. What rang shows as failed."""
        mark = event["id"][: rules.EVENT_ID]
        self._aside.add(mark)
        self._results = {k: p for k, p in self._results.items() if not p.event.startswith(mark)}
        copy: Copy | None = event.get("sent")
        if copy and first and copy.kind != rules.MESSAGE:
            self.spawn("failed alarm", self._failed(copy))

    async def _failed(self, copy: Copy) -> None:
        """Keep that this alarm rang, without its words, and tell IT."""
        words = {"title": "Alarm", "address": "", "text": "", "lat": None, "lng": None}
        await self._run("failed alarm", self.store.keep(replace(copy, content=words, failed=True)))
        if self.mode == "live":
            text = f"Alarm {copy.number}: die Datenbank nimmt ihn nicht an. Er klingelt, auf der Seite fehlt sein Text"
            await self._tell(text, copy.alarm_id)

    async def _quiet(self, coro: Coroutine[Any, Any, list[Done] | None]) -> list[Done] | None:
        try:
            return await coro
        except Exception as e:  # noqa: BLE001 — the caller goes on from memory
            self._store_failed(type(e).__name__)
            return None

    def _store_failed(self, why: str) -> None:
        """Log a new reason once, not with each push."""
        if why != self._store_error:
            self._store_error = why
            logger.error("The database does not answer: %s", why)

    async def _step(self, event: Event) -> tuple[Done, bool]:
        """Decide one event and do what it asks for. When the database does not answer: from memory, first rings only,
        for in doubt it rings. Everything else waits for the database, which then decides the event itself.
        Returns the part of this event, and whether the database has it."""
        arrived = time.monotonic()
        done = await self._write([event])
        stored = done is not None
        if done is None:
            now, refused = time.time(), event.get("refused")
            if refused and event["name"] == "intake":
                event["codes"] = self._further_codes(event)
                if not event["codes"]:
                    return [], False
            event["memory"] = self.directory is not None
            if event["name"] != "take" and not refused:
                self._unwritten.append(event)
            self.book.forget(now)
            done = [[]]
            for each in self.book.apply(event, self.directory, now):
                if isinstance(each, Order):
                    event["sent"] = each.copy
                    each = replace(each, pushes=tuple(p for p in each.pushes if p.first))
                done[0].append(each)
            if refused:
                self._set_aside(event, True)
        self._do(done, arrived)
        return done[-1], stored

    def _is_waiting(self, push: rules.Push) -> bool:
        """The database does not have the event of this push yet."""
        return any(e["id"][: rules.EVENT_ID] == push.event[: rules.EVENT_ID] for e in self._unwritten)

    def _is_aside(self, push: rules.Push) -> bool:
        return push.event[: rules.EVENT_ID] in self._aside

    def _do(self, done: list[Done], arrived: float) -> None:
        for each in (each for part in done for each in part):
            if isinstance(each, Order):
                self._carry_out(each, arrived)
            elif isinstance(each, Check):
                self._checks.add(each.until)
                self.spawn(f"check {each.alarm_id}", self._check(each))
            elif isinstance(each, Tell):
                self.spawn(f"notice {each.alarm_id}", self._tell_now(each.alarm_id))
        self._plan_rings()

    async def take(self) -> None:
        """Take up what no process does: pushes of one that ended, checks that are due, and what the database
        did not get."""
        now = time.time()
        ours = [one for one in self.book.open.values() if one.mode == self.mode]
        due = [t for t in map(due_at, ours) if t is not None]
        waiting = self._unwritten or self._results
        if min(due, default=now + 1) > now and not waiting and not await self.store.is_due(self.book.mode):
            return
        done, _ = await self._step(self._take_event())
        for each in done:
            if isinstance(each, Order):
                logger.warning("Alarm %s: %d pushes taken up", each.alarm_id, len(each.pushes))

    def _take_event(self) -> Event:
        return _event("take", holds=list(self._sending))

    async def _hold(self) -> None:
        """Say that this process still sends what it has, so that no other takes it."""
        while self._sending:
            await asyncio.sleep(HOLD_S)
            if self._sending:
                await self._step(self._take_event())

    def _next_ring(self) -> float | None:
        """When the next iPhone rings again."""
        now = time.time()
        ours = [one for one in self.book.open.values() if one.mode == self.mode]
        rings = [each for one in ours for each in one.next_rings()]
        return min((at for at, push in rings if now - push.at <= rules.TTL_S), default=None)

    def _plan_rings(self) -> None:
        if self.mode == "live" and self.book.rings > 1 and (self._ringing is None or self._ringing.done()):
            self._ringing = self.spawn("rings", self._ring_again())

    async def _ring_again(self) -> None:
        """To the second, while this process lives. When it is gone, the `take` of another one finds what is due."""
        while (at := self._next_ring()) is not None:
            await asyncio.sleep(max(at - time.time(), 0) + (RETRY_S if self._store_error else RING_GATHER_S))
            await self.take()

    # -- the door -----------------------------------------------------------------------

    async def intake(
        self,
        source: str,
        number: str,
        kind: str,
        codes: list[str],
        content: dict[str, Any],
        dispatched_at: float,
        occurrence: str | None = None,
        seq: int | None = None,
        calls_off: str = "",
    ) -> Reply:
        """What a source says about an alarm. `occurrence`: its own id for it that never comes again. `seq`: grows
        with each change that this source makes to the alarm. `calls_off`: a message says that nobody is needed any more at
        the alarm with this address. Returns when it is stored, before the pushes end. When the
        database does not answer the reply is `refused="store"`, and the phones ring from memory all the same:
        the source says it again, and then the database learns who has rung."""
        event = _event(
            "intake",
            source=source,
            number=number,
            kind=kind,
            codes=codes,
            content=content,
            dispatched_at=dispatched_at,
            occurrence=rules.occurrence_id(kind, occurrence) if occurrence else "",
            seq=seq,
            calls_off=calls_off,
        )
        done, stored = await self._step(event)
        return next(r for r in done if isinstance(r, Reply)) if stored else Reply(refused="store")

    async def decided(self, name: str) -> rules.Incident | None:
        """The alarm with this id, or the last one with this number, as it was decided. Raises when the database
        does not answer."""
        return await self.store.latest(name)

    async def dispatch(
        self,
        external_ref: str,
        expected_mode: str | None,
        kind: str,
        content: dict[str, Any],
        group_keys: Sequence[str] = (),
        person_ids: Sequence[str] = (),
        device_ids: Sequence[str] = (),
        person_id: str | None = None,
        named: Sequence[str] = (),
        unknown: Sequence[Any] = (),
        by: str = "",
        away: Sequence[str] | None = None,
    ) -> Reply:
        """An alarm, a test or a message by hand. The same `external_ref` gets the first result again
        (`repeated`), also after a restart or in another mode, and rings nobody; for other people it is
        refused. A new one is refused when the mode is not `expected_mode` (None for any), when a target is not
        there, or when `device_ids` are not the phones of `person_id`. All this is decided in the step that
        takes the order. When the database does not answer it is `unknown` whether it was sent: the same
        `external_ref` again tells it, or sends it.
        `named`: what the caller called some of `person_ids`; a repeat is compared by that. `unknown`: whom of
        them nobody knows, for the result. `by`: who orders it, `person:<id>` or `key:<name>`.
        `away`: the order is for the available ones only, and these people of its groups are left out; whom it names
        rings all the same. None = the whole groups. It is refused when nobody with a phone is left.
        Returns before the pushes end: `phones` ring now, and of the people it names `without_phone` have none
        and `not_on_list` are not rung by the station."""
        order = _event(
            "dispatch",
            alarm_id=rules.dispatch_id(external_ref),
            expected_mode=expected_mode,
            kind=kind,
            content=content,
            group_keys=list(group_keys),
            person_ids=list(person_ids),
            device_ids=list(device_ids),
            person_id=person_id,
            named=list(named),
            unknown=list(unknown),
            by=by,
            away=None if away is None else list(away),
        )
        arrived = time.monotonic()
        done = await self._write([order])
        if order.get("refused"):
            return Reply(refused="store")
        if done is None:
            self._unwritten.append(_event("resume", alarm_id=order["alarm_id"], order=order["id"]))
            return Reply(refused="unknown")
        self._do(done, arrived)
        return next(each for each in done[-1] if isinstance(each, Reply))

    async def end(self, alarm_id: str, by: str, rev: int) -> Reply:
        """The alarm is over, by the word of `by`, who saw it at revision `rev`: the phones that have it hear so without
        a tone, and no further ring goes out. Safe to repeat. `alarm`: there is none with this id. `reopened`: a further
        code opened it after `rev`, and it goes on. `unknown`: the database did not answer."""
        arrived = time.monotonic()
        done = await self._write([_event("end", alarm_id=alarm_id, by=by, rev=rev)])
        if done is None:
            return Reply(refused="unknown")
        self._do(done, arrived)
        return next(each for each in done[-1] if isinstance(each, Reply))

    async def send_check(self, devices: Sequence[rules.Device]) -> dict[str, str]:
        """Ask phones for their checks, unseen and unheard. Returns phone -> what became of the push (rules.py ·
        `outcome`); a DEAD_TOKEN is forgotten like that of an alarm. A phone with an older app is left out: it would
        ring. {} when no phone rings in this mode."""
        if self._fcm is None:
            return {}
        devices = [d for d in devices if d.proto >= rules.R_PROTO]
        fcm, deadline = self._fcm, time.monotonic() + SEND_LIMIT_S

        async def one(device: rules.Device) -> str:
            async def message() -> dict[str, Any]:
                return rules.check_message(device, time.time())

            try:
                async with asyncio.timeout_at(deadline), self._places.one(rules.CHECK):
                    outcome, _status = await fcm.send(message, deadline)
            except TimeoutError:
                return rules.TIMEOUT
            if outcome == rules.DEAD_TOKEN:
                await self._run("dead token", self.store.forget_token(device.device_id, device.push_token))
            return outcome

        return dict(zip((d.device_id for d in devices), await asyncio.gather(*map(one, devices)), strict=True))

    async def earlier(
        self,
        external_ref: str,
        kind: str,
        group_keys: Sequence[str],
        named: Sequence[str],
        *,
        available_only: bool = False,
    ) -> Reply | None:
        """What `dispatch` answers to a repeat, without a new order; None when this reference was never taken.
        Raises when the database does not answer."""
        first = await self.store.first(rules.dispatch_id(external_ref))
        return again(first, kind, whom(group_keys, named, available_only=available_only)) if first else None

    # -- sending ------------------------------------------------------------------------

    def _carry_out(self, order: Order, arrived: float) -> None:
        pushes = [p for p in order.pushes if p.outcome == rules.PENDING]
        if pushes:
            planned = {p.key for p in pushes if self._is_waiting(p)}
            push = self._push(order, pushes, arrived + SEND_LIMIT_S, planned)
            self.spawn(f"push {order.alarm_id}", push, alarm=True)

    async def _push(self, order: Order, pushes: list[rules.Push], deadline: float, planned: set[rules.PushKey]) -> None:
        """Send all pushes of one order at the same time. `planned`: those that the database does not know."""
        tasks = {p.key: asyncio.create_task(self._push_to(order, p, deadline, p.key in planned)) for p in pushes}
        self._sending |= tasks
        if self._holding is None or self._holding.done():
            self._holding = self.spawn("hold", self._hold())
        try:
            await asyncio.wait(tasks.values())
        finally:
            for key, task in tasks.items():
                task.cancel()
                if self._sending.get(key) is task:  # the database can have sent it anew
                    del self._sending[key]
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        sent = sum(1 for p in pushes if self._now(p).outcome == rules.SENT)
        kinds = "/".join(sorted({p.kind for p in pushes}))
        logger.info("%s %s rev %d: %d of %d phones", kinds, order.alarm_id, order.rev, sent, len(pushes))
        if any(self._now(p).outcome == rules.PENDING for p in pushes):
            self.spawn("retry", self._retry())
        self._plan_rings()
        await self._hear_google(order.alarm_id, pushes)

    async def _hear_google(self, alarm_id: str, pushes: list[rules.Push]) -> None:
        """What IT must know at once, in one line: Google does not take our pushes, or no phone got the alarm."""
        ended = [self._now(p) for p in pushes]
        one = self.book.open.get(alarm_id)
        parts = []
        if refused := sorted({p.http_status for p in ended if p.refused and p.http_status}):
            parts.append(f"Google lehnt Pushes ab (HTTP {', '.join(map(str, refused))})")
        late = any(p.outcome in (rules.PENDING, rules.TIMEOUT) for p in ended)
        if late and self._fcm and not self._fcm.token_valid:
            parts.append("Google nimmt die Anmeldung nicht an")
        if one and one.kind == rules.ALARM and one.closed_at is None and not one.holders():
            parts.append(NO_PHONE_REACHED)
        text = " · ".join(parts)
        if (
            one and text and not any(text in note for note in one.notes)
        ):  # a second try can find less wrong than the first
            await self._step(_event("note", alarm_id=alarm_id, text=text))

    async def _retry(self) -> None:
        await asyncio.sleep(RETRY_S)
        await self.take()

    async def _push_to(self, order: Order, push: rules.Push, deadline: float, planned: bool) -> None:
        """One push to its end. A shutdown leaves it pending, for the next process."""
        result: tuple[str, int | None]
        tried = _Tried()
        try:
            await self._after_the_alarm(push, deadline)
            at_once = push.first and push.kind != rules.MESSAGE
            async with asyncio.timeout_at(deadline), nullcontext() if at_once else self._places.one(push.kind):
                result = await self._push_one(order, push, deadline, tried, planned)
        except TimeoutError:
            result = rules.TIMEOUT, None
        except Exception as e:  # noqa: BLE001 — one phone stops no other
            logger.error("Push for %s failed: %s", push.alarm_id, type(e).__name__)
            result = rules.FAILED, None
        if result[0] != rules.PENDING and (tried.times or not planned):
            self._ended(push, *result, rev=tried.rev or order.rev, tries=tried.times)
        elif result[0] == rules.TIMEOUT:
            push.until = time.time() + RETRY_S

    def _now(self, push: rules.Push) -> rules.Push:
        """The push as the newest book has it."""
        one = self.book.open.get(push.alarm_id)
        return (one and one.pushes.get(push.key)) or push

    def _ended(self, push: rules.Push, outcome: str, status: int | None, rev: int, tries: int) -> None:
        """Keep a result, for the book and soon for the database. `rev`: the words that went out. `tries`: how often
        Google was asked. Only the answer to the last one is known here."""
        now = self._now(push)
        if now.outcome != rules.PENDING:
            return
        at = time.time()
        if outcome == rules.TIMEOUT and at + RETRY_S < push.at + rules.TTL_S:
            now.until = at + RETRY_S  # still pending: this process tries again, or any other one
        else:
            now.outcome = outcome
            if outcome == rules.FAILED and status is not None:
                now.until = at + rules.REFUSED_WAITS_S
        if outcome == rules.SENT:
            now.rev = rev
        now.http_status = status
        now.unsure = now.unsure or tries > 1 or (tries == 1 and status is None)
        if tries:
            now.duration_ms = int((at - push.at) * 1000)
        if outcome == rules.SUPERSEDED:
            now.write_off()
        if self._is_aside(push):
            return
        self._results[push.key] = now
        if self._saver is None or self._saver.done():
            self._saver = self.spawn("results", self._save_results(), alarm=True)

    async def _save_results(self) -> None:
        """The first result at once, then the ones of each moment together. What fails stays for the next
        step."""
        while self._results:
            if (done := await self._write([])) is None:
                return
            self._do(done, time.monotonic())
            await asyncio.sleep(SAVE_GATHER_S)

    async def _after_the_alarm(self, push: rules.Push, deadline: float) -> None:
        """What follows an alarm never overtakes it on its way to the same phone. The end waits a while only: it
        must not get lost when the process with the alarm is gone."""
        if push.kind == rules.ENDED:
            deadline = min(deadline, time.monotonic() + END_WAITS_S)
        while push.kind in rules.FOLLOWS and (left := deadline - time.monotonic()) > 0:
            one = self.book.open.get(push.alarm_id)
            alarm = next(
                (
                    p
                    for p in (one.pushes.values() if one else ())
                    if (p.person_id, p.device_id) == (push.person_id, push.device_id)
                    and p.outcome == rules.PENDING
                    and p.kind not in rules.FOLLOWS
                    and p.rev <= push.rev
                ),
                None,
            )
            if alarm is None:
                return
            if task := self._sending.get(alarm.key):
                await asyncio.wait({task}, timeout=left)
                await asyncio.sleep(0)  # wait() does not yield for a task that has ended
            else:
                await asyncio.sleep(OTHER_PROCESS_S)
                self._do(await self._write([]) or [], time.monotonic())  # reads what the other process wrote

    async def _push_one(
        self, order: Order, push: rules.Push, deadline: float, tried: "_Tried", planned: bool
    ) -> tuple[str, int | None]:
        """Its outcome. PENDING: this process does not send it, or not now, and says nothing about it."""
        assert self._fcm  # noqa: S101 — in shadow mode no push is pending
        phone = (push.person_id, push.device_id)
        one = self.book.open.get(push.alarm_id)
        if one and push.kind in rules.FOLLOWS and phone not in one.holders():
            # A phone whose alarm failed must not ring, and has no alarm to end.
            return rules.SUPERSEDED, None
        # Nothing of them is there when the database refused the text (`_apart`): it rings all the same.
        group = order.groups[push.person_id]
        used: rules.Device | None = None
        stopped = ""

        async def message() -> dict[str, Any] | None:
            nonlocal used, stopped
            left = min(deadline - time.monotonic(), push.at + rules.TTL_S - time.time())
            if tried.times:
                await self._look_again(left)
                used = self._phones.get((push.person_id, push.device_id or ""))
            else:
                used = await self._phone(*phone, left)
            mine = await self._is_mine(push, planned, tried.times > 0, left)
            now = self.book.open.get(push.alarm_id)
            if not mine:
                stopped = rules.PENDING
            elif time.time() - push.at > rules.TTL_S:
                stopped = rules.EXPIRED
            elif now and self.directory and not now.wants(push, self.directory, tried.times > 0):
                stopped = rules.SUPERSEDED
            elif now and now.held(push, tried.times > 0):
                stopped = rules.PENDING if push.again else rules.FAILED  # it waits (`Incident.take`)
            elif used is None:
                stopped = rules.FAILED
            elif used.proto < rules.R_PROTO and (push.again or push.kind == rules.ENDED):
                stopped = rules.SUPERSEDED  # its app went back to an older one, which would ring for it
            if stopped or used is None:
                return None
            tried.times += 1
            # ⚠️ The words of now: the alarm can have been corrected since the order, or since the last try.
            newer = now and now.rev >= order.rev and push.kind in (now.kind, rules.UPDATE) and not self._is_aside(push)
            tried.rev, content = (now.rev, now.content) if now and newer else (order.rev, order.content)
            if self._is_waiting(push):  # all that stays of the plan: this ring can be on its way
                push.rev = tried.rev
                self._results[push.key] = push
            data = rules.payload(
                used, order.alarm_id, tried.rev, push.kind, int(push.at), _words(content, group), push.r
            )
            return rules.fcm_message(used, data, push.at + rules.TTL_S, time.time())

        while True:
            outcome, status = await self._fcm.send(message, deadline)
            if stopped:
                return stopped, None
            if outcome != rules.DEAD_TOKEN or used is None:
                return outcome, status
            dead = used
            self.spawn("dead token", self.store.forget_token(dead.device_id, dead.push_token), alarm=True)
            new = await self._phone(*phone, deadline - time.monotonic(), since=time.monotonic())
            if new is None or new.push_token == dead.push_token:
                return outcome, status
            # The phone got a new token meanwhile: that one is still to try.

    async def _is_mine(self, push: rules.Push, planned: bool, tried: bool, left: float) -> bool:
        """Whether this process still has to send it, looked up right before it does. `planned` without the database:
        when that has the event now, it sent anew what had not begun. `left` as in `_phone`: a ring too many is better
        than none."""
        if self._is_aside(push):
            return True
        if self._now(push).until <= time.time():  # another process can have it
            if self._renewing is None or self._renewing.done():
                self._renewing = self.spawn("lease", self._step(self._take_event()))
            await asyncio.wait({self._renewing}, timeout=max(left / 2, 0))
        now = self._now(push)
        if planned and not self._is_waiting(push) and (not tried or now is push or now.r != push.r):
            return False
        return now.outcome == rules.PENDING and now.owner == self.book.owner

    # -- afterwards ---------------------------------------------------------------------

    async def _rang(self, one: rules.Incident) -> dict[str, int] | None:
        if one.kind == rules.MESSAGE or not any(p.outcome == rules.SENT for p in one.pushes.values()):
            return {}
        try:
            return await self.store.rang(one.alarm_id)
        except Exception as e:  # noqa: BLE001 — the notice says it
            logger.error("Receipts of %s not read: %s", one.alarm_id, type(e).__name__)
            return None

    async def _check(self, check: Check) -> None:
        """Some minutes after an alarm: one notice with everything that is wrong with it. One that did not go
        out is tried again by the next check."""
        one, text, missed = self.book.open.get(check.alarm_id), "", 0
        if one and self.mode == "live":
            rang = await self._rang(one)
            text, missed = notice(one, rang, self._notice_below), one.got_nothing(rang or {})
        if text and one and text != one.told:
            self._notices[check.alarm_id] = text
            if not await self._tell(text, check.alarm_id):
                return
            self._notices.pop(check.alarm_id, None)
        self._checks.discard(check.until)
        await self._step(_event("checked", alarm_id=check.alarm_id, until=check.until, text=text, missed=missed))

    async def _tell_now(self, alarm_id: str) -> None:
        """What is wrong already. One that does not go out comes with the check."""
        one = self.book.open.get(alarm_id)
        if one is None or self.mode != "live":
            return
        text = notice(one, None)
        if text and text != one.told and await self._tell(text, alarm_id):
            await self._step(_event("checked", alarm_id=alarm_id, until=None, text=text))

    async def _tell(self, text: str, alarm_id: str = "") -> bool:
        logger.error("%s", text)
        return await self._station.tell(text, alarm_id)


class _Places:
    """Who may talk to Google beside the first rings, in the ORDER of their kinds."""

    def __init__(self, free: int) -> None:
        self._free = free
        self._waiting: list[tuple[int, int, asyncio.Future[None]]] = []
        self._count = 0

    @asynccontextmanager
    async def one(self, kind: str) -> AsyncGenerator[None]:
        self._count += 1
        turn = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waiting, (ORDER[kind], self._count, turn))
        self._next()
        try:
            await turn
            yield
        finally:
            if turn.done() and not turn.cancelled():
                self._free += 1
            self._next()

    def _next(self) -> None:
        while self._waiting:
            rank, _count, turn = self._waiting[0]
            if not turn.done():
                if self._free <= rank * SPARE:
                    return
                self._free -= 1
                turn.set_result(None)
            heapq.heappop(self._waiting)


@dataclass
class _Tried:
    """How often Google was asked to send a push, and the revision of the words that went out last."""

    times: int = 0
    rev: int = 0


def _words(content: dict[str, Any], group: str) -> dict[str, Any]:
    """What a push says."""
    full = {k: content.get(k, "") for k in ("title", "address", "text")}
    full |= {k: content.get(k) for k in ("lat", "lng")}
    if page := content.get("page"):  # what a tap on a message opens
        full["page"] = page
    return full | {"group": group}


def _event(name: str, **args: Any) -> Event:
    """Its time counts from here, the wait for the database included."""
    return {"name": name, "id": uuid4().hex, "at": time.time(), **args}
