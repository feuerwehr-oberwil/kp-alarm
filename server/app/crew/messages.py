"""Messages to the crew, with or without a question.

Officers write them on their phone, programs with their key. ⚠️ A member reads a message that went to
them or that they wrote; anything else answers 404. A program reads the answers of its own only.
"""

import contextlib
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import Result, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import outbox
from ..db import execute_dml
from ..limits import Limiter
from ..models import Identity, Message, MessagePerson, Person, Snapshot
from ..refusals import Refusal
from ..sending.book import Copy
from ..station import files
from . import people
from .auth import Member
from .schemas import ChosenPerson, MessageAnswersOut, MessageIn, MessageOut, MessageSentOut

KEEP = timedelta(days=400)
LIST_LIMIT = 50
#: After this a push that nobody could send is not worth it: the message stands in the app.
PUSH_FOR = timedelta(days=1)
#: Per officer: ten at once, then one a minute.
write_limiter = Limiter(10, 1 / 60)

#: ``Message.program`` of what came through the intake; no key can have this name
INTAKE = ":intake"

#: without a code, as in alarms.py
_not_found = HTTPException(status.HTTP_404_NOT_FOUND, "Mitteilung nicht gefunden")


@dataclass(frozen=True)
class Program:
    """A consumer that writes messages, by the name of its key. ``asks``: it may ask questions and read the
    answers to its own."""

    name: str
    asks: bool


async def _recipients(db: AsyncSession, body: MessageIn) -> tuple[set[uuid.UUID], list[str]]:
    """The people of the groups and ids, and the ids nobody on the roster has.

    While the station changes its publisher, two of them can use one id for different people. Then nobody
    is asked, rather than the wrong person."""
    groups = {g.key: g for g in await people.groups(db)}
    if missing := sorted(set(body.group_keys) - set(groups)):
        raise Refusal(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown_group", f"Unbekannte Gruppe: {', '.join(missing)}"
        )
    who = {p for key in body.group_keys for p in groups[key].members}
    found: dict[str, uuid.UUID] = {}
    if body.person_external_ids:
        owners: dict[str, set[str]] = defaultdict(set)
        # The ids of the publisher of the station's files, as in those files.
        for provider in (await db.execute(select(Snapshot.provider).distinct())).scalars().all():
            ids = await files.roster_ids(db, provider)
            for e in body.person_external_ids:
                if e in ids:
                    owners[e].add(ids[e])
        if several := sorted(e for e, of in owners.items() if len(of) > 1):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Kennung passt auf mehrere Personen: {', '.join(several)}"
            )
        found = await files.on_roster(db, {e: person_id for e, (person_id,) in owners.items()})
    unknown = [e for e in body.person_external_ids if e not in found]
    return who | {found[e] for e in body.person_external_ids if e in found}, unknown


async def _left(db: AsyncSession, group_keys: list[str]) -> list[str]:
    """Names of who left the roster and still stands in one of these groups of the station's file."""
    if not group_keys or (file := await files.stored(db, "groups")) is None:
        return []
    named = {m for g in file.doc["groups"] if g["key"] in group_keys for m in g["members"]}
    ids = [uuid.UUID(p) for m in named if (p := file.people.get(m))]
    gone = select(Person.display_name).where(Person.id.in_(ids), Person.is_active.is_(False))
    return list(await db.scalars(gone.order_by(Person.display_name)))


async def write(db: AsyncSession, author: Member | Program, body: MessageIn) -> MessageSentOut:
    """Store a message with a push for each of its people (outbox.py), none for a ``quiet`` one.
    A program's ``external_ref`` again gives the message it already made, also for two calls at once. An officer's
    ``operation_id`` does the same: it is the id of the message."""
    program = author if isinstance(author, Program) else None
    writer = author.person.id if isinstance(author, Member) else None
    if program is None and (body.external_ref or body.person_external_ids):
        raise Refusal(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", "external_ref und person_external_ids sind für Programme"
        )
    if program and body.operation_id:
        raise Refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", "operation_id ist für Offiziere")
    if program and not program.asks and body.choices:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Dieser Schlüssel stellt keine Fragen")
    if program is not None:
        if not body.external_ref:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "external_ref fehlt")
        if done := await _by_ref(db, program, body.external_ref):
            return await _made_before(db, done)
    elif done := await _by_operation(db, writer, body.operation_id):
        return await _made_before(db, done, await _left(db, body.group_keys))
    else:
        write_limiter.check(str(writer))
    who, unknown = await _recipients(db, body)
    if not who:
        raise Refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "nobody", "Niemand empfängt diese Mitteilung")
    message_id = body.operation_id or uuid.uuid4()
    stmt = insert(Message).values(
        id=message_id,
        program=program.name if program else None,
        external_ref=body.external_ref,
        author_id=writer,
        title=body.title,
        text=body.text,
        choices=body.choices,
        answer_until=body.answer_until,
        unknown=unknown,
    )
    made = await db.execute(stmt.on_conflict_do_nothing().returning(Message.id))
    if made.scalar_one_or_none() is None:
        # A call with the same reference was faster. The insert waited for its end.
        if program is None:
            done = await _by_operation(db, writer, body.operation_id)
        else:
            done = await _by_ref(db, program, body.external_ref)
        assert done is not None  # noqa: S101 – nothing else can conflict
        return await _made_before(db, done, [] if program else await _left(db, body.group_keys))
    await db.execute(insert(MessagePerson), [{"message_id": message_id, "person_id": p} for p in sorted(who)])
    if not body.quiet:
        said = dict.fromkeys(who - {writer}, outbox.Words(body.title, body.text))
        await outbox.add(db, _key(message_id), said, page="messages", until=datetime.now(UTC) + PUSH_FOR)
    left = [] if program else await _left(db, body.group_keys)
    return MessageSentOut(id=message_id, recipients=len(who), unknown=unknown, left=left)


def _key(message_id: uuid.UUID) -> str:
    return f"message:{message_id}"


async def keep(db: AsyncSession, copy: Copy) -> None:
    """A message that came through the intake: in the list of its people, in the step that tells their phones.
    A later word about it adds people and changes no text."""
    ref = f"{copy.alarm_id}@{int(copy.opened_at)}"
    text = "\n".join(line for line in (copy.content["address"], copy.content["text"]) if line)
    values = {"title": copy.content["title"], "text": text, "choices": [], "unknown": []}
    await db.execute(insert(Message).values(program=INTAKE, external_ref=ref, **values).on_conflict_do_nothing())
    this = select(Message.id).where(Message.program == INTAKE, Message.external_ref == ref).scalar_subquery()
    people_ = select(this, Person.id).where(Person.id.in_(map(uuid.UUID, copy.person_ids)))
    await db.execute(insert(MessagePerson).from_select(["message_id", "person_id"], people_).on_conflict_do_nothing())


async def _by_ref(db: AsyncSession, program: Program | None, external_ref: str | None) -> Message | None:
    mine = select(Message).where(
        Message.program == (program.name if program else None), Message.external_ref == external_ref
    )
    return (await db.execute(mine)).scalar_one_or_none()


async def _by_operation(db: AsyncSession, writer: uuid.UUID | None, operation_id: uuid.UUID | None) -> Message | None:
    if operation_id is None or (message := await db.get(Message, operation_id)) is None:
        return None
    if message.author_id != writer:
        raise Refusal(status.HTTP_409_CONFLICT, "invalid", "operation_id gehört zu einer anderen Mitteilung")
    return message


async def _made_before(db: AsyncSession, message: Message, left: list[str] | None = None) -> MessageSentOut:
    recipients = len((await _rows(db, message.id)).all())
    return MessageSentOut(id=message.id, recipients=recipients, unknown=message.unknown, left=left or [])


async def _rows(db: AsyncSession, message_id: uuid.UUID) -> Result[MessagePerson, str]:
    return await db.execute(
        select(MessagePerson, Person.display_name)
        .join(Person, Person.id == MessagePerson.person_id)
        .where(MessagePerson.message_id == message_id)
        .order_by(Person.display_name)
    )


async def of_member(db: AsyncSession, member: Member, limit: int = LIST_LIMIT) -> list[MessageOut]:
    """Newest first."""
    me = member.person.id
    rows = await db.execute(
        select(Message, MessagePerson, Person.display_name)
        .outerjoin(MessagePerson, (MessagePerson.message_id == Message.id) & (MessagePerson.person_id == me))
        .outerjoin(Person, Person.id == Message.author_id)
        .where(or_(MessagePerson.person_id.is_not(None), Message.author_id == me))
        .order_by(Message.created_at.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return [
        MessageOut(
            id=m.id,
            title=m.title,
            text=m.text,
            author=author,
            mine=m.author_id == me,
            created_at=m.created_at,
            choices=m.choices if mine else [],
            answer_until=m.answer_until,
            read=mine is None or m.author_id == me or mine.read_at is not None,
            my_choice=mine.choice if mine else None,
        )
        for m, mine, author in rows
    ]


async def _addressed(db: AsyncSession, member: Member, message_id: uuid.UUID) -> MessagePerson:
    row = await db.get(MessagePerson, (message_id, member.person.id), with_for_update=True)
    if row is None:
        raise _not_found
    return row


async def mark_read(db: AsyncSession, member: Member, message_id: uuid.UUID) -> None:
    row = await _addressed(db, member, message_id)
    row.read_at = row.read_at or datetime.now(UTC)


async def choose(db: AsyncSession, member: Member, message_id: uuid.UUID, choice: str) -> None:
    """Answer the question; until its end the answer can change."""
    row = await _addressed(db, member, message_id)
    message = await db.get_one(Message, message_id)
    now = datetime.now(UTC)
    if choice not in message.choices:
        raise Refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "not_a_choice", "Diese Antwort steht nicht zur Wahl")
    if message.answer_until and message.answer_until < now:
        raise Refusal(status.HTTP_409_CONFLICT, "answer_closed", "Die Antwortfrist ist vorbei")
    row.choice, row.answered_at = choice, now
    row.read_at = row.read_at or now


async def answers(db: AsyncSession, reader: Member | Program, ref: str) -> MessageAnswersOut:
    """Who chose what. A program names its ``external_ref``, an officer the id of a message an
    officer wrote."""
    message: Message | None = None
    if isinstance(reader, Program):
        message = await _by_ref(db, reader, ref)
    else:
        with contextlib.suppress(ValueError):
            message = await db.get(Message, uuid.UUID(ref))
        if message is not None and message.program is not None:
            message = None
    if message is None:
        raise _not_found
    ids: dict[uuid.UUID, str] = {}
    if isinstance(reader, Program):
        for provider in (await db.execute(select(Snapshot.provider).distinct())).scalars().all():
            ids |= dict(
                (
                    await db.execute(
                        select(Identity.person_id, Identity.external_id).where(Identity.provider == provider)
                    )
                ).all()
            )
    pushes = await outbox.states(db, _key(message.id))
    return MessageAnswersOut(
        id=message.id,
        external_ref=message.external_ref,
        title=message.title,
        choices=message.choices,
        answer_until=message.answer_until,
        people=[
            ChosenPerson(
                person_id=row.person_id,
                external_id=ids.get(row.person_id),
                name=name,
                read=row.read_at is not None,
                choice=row.choice,
                answered_at=row.answered_at,
                push=pushes.get(row.person_id),
            )
            for row, name in (await _rows(db, message.id))
        ],
    )


async def prune(db: AsyncSession) -> None:
    """Delete messages past ``KEEP`` with their answers. The caller commits."""
    await execute_dml(
        db,
        delete(Message)
        .where(Message.created_at < datetime.now(UTC) - KEEP)
        .execution_options(synchronize_session=False),
    )
