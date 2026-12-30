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
import logging
import time
from collections.abc import Coroutine, Sequence
from contextlib import suppress
from typing import Any
from uuid import uuid4

import httpx

from . import rules
from .book import SEND_LIMIT_S, Book, Check, Copy, Done, Event, Order, Reply, again, due_at, notice, whom
from .fcm import Fcm
from .store import Station, Store

logger = logging.getLogger(__name__)

# How often the sender looks for pushes and checks that wait for a process.
TAKE_S = 15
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
# How often an update looks whether another process still sends the alarm.
OTHER_PROCESS_S = 0.5
# Without a new look at the phones for this long `maintain` hangs, or the database does not answer it.
LOOP_LIMIT_S = 180
SHUTDOWN_S = 5
# Then it writes the results and sends the notices that wait, all within this.
LAST_WORDS_S = 4


class Sender:
    """One per process. Every method that a task runs may raise: `_run` logs it.

    `mode` is off, shadow (decides and records, sends to no phone) or live. While it is off only `earlier`
    may be called."""

    def __init__(
        self, url: str, station: Station, mode: str, service_account: str = "", client: httpx.AsyncClient | None = None
    ) -> None:
        self.mode = mode
        self.store = Store(url, station)
        self.book = Book(uuid4().hex, mode)
        self.directory: rules.Directory | None = None
        self._station = station
        self._read_at = float("-inf")  # when `directory` was read
        self._reading: asyncio.Task[None] | None = None
        self._store_error = ""
        self._turn = asyncio.Lock()  # one step at a time
        self._unwritten: list[Event] = []  # events that the database did not take
        self._copies: list[Copy] = []  # alarms that it does not have
        self._results: dict[rules.PushKey, rules.Push] = {}  # pushes that it does not have yet
        self._saver: asyncio.Task[None] | None = None
        self._sending: dict[rules.PushKey, asyncio.Task[None]] = {}
        self._checks: set[float] = set()  # that this process has begun
        self._notices: dict[str, str] = {}  # alarm -> notice not sent yet
        # Few connections at a time, so that a hundred handshakes hold up nothing else.
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(8, connect=3, pool=SEND_LIMIT_S), limits=httpx.Limits(max_connections=100)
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
                if one.check_at and (text := notice(one, {})):
                    texts[alarm_id] = f"{text} (Neustart, nicht gespeichert)"
        if self.mode != "live":
            return
        for alarm_id, text in texts.items():
            open_ = self.book.open.get(alarm_id)
            if await self._tell(text) and saved and open_:
                await self._write([_event("checked", alarm_id=alarm_id, until=open_.check_at, text=text)])

    async def maintain(self) -> None:
        """For the life of the server: what waits for a process, and a fresh copy of the phones and a valid
        Google token before an alarm needs them."""
        while True:
            await self._run("phones", self._read())
            if self._fcm:
                await self._run("Google sign-in", self._fcm.warm())
            for _ in range(REFRESH_S // TAKE_S):
                await self._run("take", self.take())
                await asyncio.sleep(TAKE_S)

    # -- the phones ---------------------------------------------------------------------

    async def _read(self) -> None:
        started = time.monotonic()
        self._take_over(await self.store.directory(), started)

    def _take_over(self, directory: rules.Directory, started: float) -> None:
        """An older read that ends later changes nothing."""
        if started >= self._read_at:
            self.directory, self._read_at = directory, started

    def ready(self) -> bool:
        """An alarm would ring, also when the database goes away now: the phones were read, and Google knows us."""
        return self.directory is not None and (self._fcm is None or self._fcm.signed_in)

    def hindered(self) -> str:
        """Why an alarm of now would not go out as it should, for the ping to the watch outside; "" when it would."""
        if time.monotonic() - self._read_at > LOOP_LIMIT_S:
            return "the phones were not read lately"
        if self._unwritten:
            return "an alarm is not stored"
        if self._fcm and not self._fcm.token_valid:
            return "Google does not sign us in"
        phones = self.directory
        if self.mode == "live" and not (phones and phones.would_ring(phones.everybody())):
            return "nobody has a phone that rings"
        return ""

    async def _phone(self, person_id: str, device_id: str | None, since: float | None = None) -> rules.Device | None:
        """The phone as it is now – or by a read that began after `since` – and None when it is not this person's
        or must not ring any more. While the database does not answer: as it was last, without a wait."""
        since = time.monotonic() - FRESH_S if since is None else since
        for _ in range(2):  # the read that runs can have begun too early
            if self._read_at >= since or self._store_error:
                break
            if self._reading is None or self._reading.done():
                self._reading = self.spawn("phones", self._read())
            await asyncio.wait({self._reading}, timeout=STEP_LIMIT_S)
        for d in self.directory.devices if self.directory else ():
            if (d.person_id, d.device_id) == (person_id, device_id):
                return d
        return None

    # -- one step -----------------------------------------------------------------------

    async def _write(self, events: Sequence[Event]) -> list[Done] | None:
        """Give the database `events`, after what it did not take before. None when it does not answer within
        STEP_LIMIT_S. The results of the earlier events come first."""

        async def write() -> list[Done]:
            async with self._turn:
                results, self._results = self._results, {}
                before, copies = list(self._unwritten), list(self._copies)
                started = time.monotonic()
                try:
                    step = await self.store.step([*before, *events], results.values(), copies, self.book)
                except BaseException:
                    self._results = {**results, **self._results}
                    raise
                # No await from here on: a caller that gave up has not got this far.
                del self._unwritten[: len(before)]
                del self._copies[: len(copies)]
                old, self.book = self.book, step.book
                if step.directory:
                    self._take_over(step.directory, started)
                for push in self._results.values():  # they ended meanwhile
                    self.book.put(push, old.open.get(push.alarm_id))
                self._store_error = ""
                return step.done

        task = asyncio.create_task(self._quiet(write()))
        try:
            # A cancelled database call can take long to end: nobody waits for it.
            await asyncio.wait({task}, timeout=STEP_LIMIT_S)
        finally:
            if not task.done():
                task.cancel()
                self._store_failed("TimeoutError")
        return task.result() if task.done() and not task.cancelled() else None

    async def _quiet(self, coro: Coroutine[Any, Any, list[Done]]) -> list[Done] | None:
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
        """Decide one event, in the database or, when it does not answer, in memory; then do what it asks for.
        Returns the part of this event, and whether the database has it."""
        arrived = time.monotonic()
        done = await self._write([event])
        stored = done is not None
        if done is None:
            now = time.time()
            event["memory"] = self.directory is not None
            if event["name"] != "take":
                self._unwritten.append(event)
            self.book.forget(now)
            done = [self.book.apply(event, self.directory, now)]
            for order in done[0]:
                if isinstance(order, Order):
                    self._results |= {p.key: p for p in order.pushes}
                    self._copies += [order.copy] if order.copy else []
        self._do(done, arrived)
        return done[-1], stored

    def _do(self, done: list[Done], arrived: float) -> None:
        for each in (each for part in done for each in part):
            if isinstance(each, Order):
                self._carry_out(each, arrived)
            elif isinstance(each, Check):
                self._checks.add(each.until)
                self.spawn(f"check {each.alarm_id}", self._check(each))

    async def take(self) -> None:
        """Take up what no process does: pushes of one that ended, checks that are due, and what the database
        did not get."""
        now = time.time()
        ours = [one for one in self.book.open.values() if one.mode == self.mode]
        due = [t for t in map(due_at, ours) if t is not None]
        waiting = self._unwritten or self._results or self._copies
        if min(due, default=now + 1) > now and not waiting and not await self.store.is_due(self.book.mode):
            return
        done, _ = await self._step(_event("take"))
        for each in done:
            if isinstance(each, Order):
                logger.warning("Alarm %s: %d pushes taken up", each.alarm_id, len(each.pushes))

    # -- the door -----------------------------------------------------------------------

    async def intake(
        self, source: str, number: str, kind: str, codes: list[str], content: dict[str, Any], dispatched_at: float
    ) -> Reply:
        """What a source says about an alarm. Returns when it is stored, before the pushes end. When the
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
    ) -> Reply:
        """An alarm, a test or a message by hand. The same `external_ref` gets the first result again
        (`repeated`), also after a restart or in another mode, and rings nobody; for other people it is
        refused. A new one is refused when the mode is not `expected_mode` (None for any), when a target is not
        there, or when `device_ids` are not the phones of `person_id`. All this is decided in the step that
        takes the order. When the database does not answer it is `unknown` whether it was sent: the same
        `external_ref` again tells it, or sends it.
        `named`: what the caller called some of `person_ids`; a repeat is compared by that. `unknown`: whom of
        them nobody knows, for the result.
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
        )
        arrived = time.monotonic()
        done = await self._write([order])
        if done is None:
            self._unwritten.append(_event("resume", alarm_id=order["alarm_id"], order=order["id"]))
            return Reply(refused="unknown")
        self._do(done, arrived)
        return next(each for each in done[-1] if isinstance(each, Reply))

    async def earlier(
        self, external_ref: str, kind: str, group_keys: Sequence[str], named: Sequence[str]
    ) -> Reply | None:
        """What `dispatch` answers to a repeat, without a new order; None when this reference was never taken.
        Raises when the database does not answer."""
        first = await self.store.first(rules.dispatch_id(external_ref))
        return again(first, kind, whom(group_keys, named)) if first else None

    # -- sending ------------------------------------------------------------------------

    def _carry_out(self, order: Order, arrived: float) -> None:
        pushes = [p for p in order.pushes if p.outcome == rules.PENDING]
        if pushes:
            self.spawn(f"push {order.alarm_id}", self._push(order, pushes, arrived + SEND_LIMIT_S), alarm=True)

    async def _push(self, order: Order, pushes: list[rules.Push], deadline: float) -> None:
        """Send all pushes of one order at the same time."""
        tasks = {p.key: asyncio.create_task(self._push_to(order, p, deadline)) for p in pushes}
        self._sending |= tasks
        try:
            await asyncio.wait(tasks.values())
        finally:
            for key, task in tasks.items():
                task.cancel()
                self._sending.pop(key, None)
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        sent = sum(1 for p in pushes if self._now(p).outcome == rules.SENT)
        kinds = "/".join(sorted({p.kind for p in pushes}))
        logger.info("%s %s rev %d: %d of %d phones", kinds, order.alarm_id, order.rev, sent, len(pushes))
        if any(self._now(p).outcome == rules.PENDING for p in pushes):
            self.spawn("retry", self._retry())

    async def _retry(self) -> None:
        await asyncio.sleep(RETRY_S)
        await self.take()

    async def _push_to(self, order: Order, push: rules.Push, deadline: float) -> None:
        """One push to its end. A shutdown leaves it pending, for the next process."""
        result: tuple[str, int | None]
        try:
            await self._after_the_alarm(push, deadline)
            async with asyncio.timeout_at(deadline):
                result = await self._push_one(order, push, deadline)
        except TimeoutError:
            result = rules.TIMEOUT, None
        except Exception as e:  # noqa: BLE001 — one phone stops no other
            logger.error("Push for %s failed: %s", push.alarm_id, type(e).__name__)
            result = rules.FAILED, None
        self._ended(push, *result)

    def _now(self, push: rules.Push) -> rules.Push:
        """The push as the newest book has it."""
        one = self.book.open.get(push.alarm_id)
        return (one and one.pushes.get(push.key)) or push

    def _ended(self, push: rules.Push, outcome: str, status: int | None = None) -> None:
        """Keep a result, for the book and soon for the database."""
        now = self._now(push)
        if now.outcome != rules.PENDING:
            return
        at = time.time()
        if outcome == rules.TIMEOUT and at + RETRY_S < push.at + rules.TTL_S:
            now.until = at + RETRY_S  # still pending: this process tries again, or any other one
        else:
            now.outcome = outcome
        now.http_status = status
        now.duration_ms = int((at - push.at) * 1000)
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
        """An update never overtakes the alarm on its way to the same phone."""
        while push.kind == rules.UPDATE and (left := deadline - time.monotonic()) > 0:
            one = self.book.open.get(push.alarm_id)
            alarm = next(
                (
                    p
                    for p in (one.pushes.values() if one else ())
                    if (p.person_id, p.device_id) == (push.person_id, push.device_id)
                    and p.outcome == rules.PENDING
                    and p.kind != rules.UPDATE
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

    async def _push_one(self, order: Order, push: rules.Push, deadline: float) -> tuple[str, int | None]:
        assert self._fcm  # noqa: S101 — in shadow mode no push is pending
        one = self.book.open.get(push.alarm_id)
        if push.kind == rules.UPDATE and one and not one.latest(push.person_id, push.device_id):
            # A phone whose alarm failed must not ring.
            return rules.SUPERSEDED, None
        full = {k: order.content[k] for k in ("title", "address", "text", "lat", "lng")}
        full["group"] = order.groups[push.person_id]
        used: rules.Device | None = None
        too_late = False

        async def message() -> dict[str, Any] | None:
            nonlocal used, too_late
            if too_late := time.time() - push.at > rules.TTL_S:
                return None
            if (used := await self._phone(push.person_id, push.device_id)) is None:
                return None
            data = rules.payload(used, order.alarm_id, order.rev, push.kind, int(push.at), full)
            return rules.fcm_message(used, data, push.at + rules.TTL_S, time.time())

        while True:
            outcome, status = await self._fcm.send(message, deadline)
            if too_late:
                return rules.EXPIRED, None
            if outcome != rules.DEAD_TOKEN or used is None:
                return outcome, status
            dead = used
            self.spawn("dead token", self.store.forget_token(dead.device_id, dead.push_token), alarm=True)
            phone = await self._phone(push.person_id, push.device_id, since=time.monotonic())
            if phone is None or phone.push_token == dead.push_token:
                return outcome, status
            # The phone got a new token meanwhile: that one is still to try.

    # -- afterwards ---------------------------------------------------------------------

    async def _rang(self, one: rules.Incident) -> dict[str, int] | None:
        if one.kind != rules.ALARM or not any(p.outcome == rules.SENT for p in one.pushes.values()):
            return {}
        try:
            return await self.store.rang(one.alarm_id)
        except Exception as e:  # noqa: BLE001 — the notice says it
            logger.error("Receipts of %s not read: %s", one.alarm_id, type(e).__name__)
            return None

    async def _check(self, check: Check) -> None:
        """Some minutes after an alarm: one notice with everything that is wrong with it. One that did not go
        out is tried again by the next check."""
        one, text = self.book.open.get(check.alarm_id), ""
        if one and self.mode == "live":
            text = notice(one, await self._rang(one))
        if text and one and text != one.told:
            self._notices[check.alarm_id] = text
            if not await self._tell(text):
                return
            self._notices.pop(check.alarm_id, None)
        self._checks.discard(check.until)
        await self._step(_event("checked", alarm_id=check.alarm_id, until=check.until, text=text))

    async def _tell(self, text: str) -> bool:
        logger.error("%s", text)
        return await self._station.tell(text)


def _event(name: str, **args: Any) -> Event:
    """Its time counts from here, the wait for the database included."""
    return {"name": name, "id": uuid4().hex, "at": time.time(), **args}
