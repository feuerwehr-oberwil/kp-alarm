"""Every table but the ones of sending (sending/tables.py). Imported by Alembic."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    ColumnElement,
    Connection,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    event,
    exists,
    func,
    inspect,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, Insert, insert
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .sending import tables as sending_tables  # noqa: F401 – registers them


def _person_fk() -> ForeignKey:
    return ForeignKey("persons.id", ondelete="CASCADE")


class Person(Base):
    """Somebody on the station's roster (station/roster.py). Never deleted by a file: who left is
    ``is_active = False`` and signed out, and goes some time later (crew/people.py · ``clean_up``)."""

    __tablename__ = "persons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: how the app greets them; None = the roster file gives none
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: the publisher's own key of a rank
    rank: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    #: alarms go to this person's phones; the station decides it
    rings: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    #: ``persons.id`` of the admin who last decided ``rings``; None = nobody did, it is as the file brought it
    rings_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    #: may open the admin page
    admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    #: when they left the roster
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Identity(Base):
    """One person's id at one provider, among them the publisher of the station's files."""

    __tablename__ = "identities"
    __table_args__ = (UniqueConstraint("person_id", "provider"),)

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False)


class DoorState(Base):
    """When something last came through one door of the server, for the admin page (doors/state.py).
    No text of an alarm and no address."""

    __tablename__ = "door_states"

    #: ``people``, ``intake:<source>``, ``notice``
    door: Mapped[str] = mapped_column(String(100), primary_key=True)
    last_attempt: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_success: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Notice(Base):
    """One telling of something that lasts, to one recipient (notices.py). No name, no address."""

    __tablename__ = "notices"

    #: the same for every try. ⚠️ It goes into mails and logs, so it does not name the recipient.
    ref: Mapped[str] = mapped_column(String(120), primary_key=True)
    #: what it is about, and whom it goes to
    key: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    tried_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: None = not yet taken
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: when what it is about was over; None = it lasts
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminLink(Base):
    """A one-use sign-in link for the admin page. Only the hash of its secret is stored."""

    __tablename__ = "admin_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdminSession(Base):
    """One browser signed in to the admin page. Only the hash of the cookie is stored."""

    __tablename__ = "admin_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Snapshot(Base):
    """The last good file of one kind the station publishes, whole (station/files.py).

    ``doc`` names people by the publisher's ``external_id``. Who that is was decided when the file was
    taken and stands in ``people``, so a later change of the ids on the roster takes nobody out of a
    group. Only an id that nobody had is filled in later (station/files.py · ``complete``).
    """

    __tablename__ = "snapshots"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    doc: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: ``external_id`` → ``persons.id``. None = nobody: an address of who had the id before, or a Termin of
    #: an id that is not clear.
    people: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class Invite(Base):
    """One personal sign-in link. Only the hash of its secret is stored."""

    __tablename__ = "invites"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InviteClick(Base):
    """One click on «Einladen» and what it answered. It outlives the links, so a late repeat neither makes
    nor mails a new one, and a click for everybody stays with the same people."""

    __tablename__ = "invite_clicks"

    #: made by the page
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    #: a person's id, or ``all``
    target: Mapped[str] = mapped_column(String(36), nullable=False)
    #: person → ``[invite id, state]``
    made: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PhoneSession(Base):
    """One signed-in phone. Only the hash of the cookie is stored."""

    __tablename__ = "phone_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EndedSession(Base):
    """The cookie of a session that somebody ended or that ran out, as a hash. Only for these a phone hears
    «signed out» and deletes what it has; one the server never saw can be a database that was restored."""

    __tablename__ = "ended_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Device(Base):
    """A phone that can receive alarms. It goes with the session that registered it.

    ``payload_key`` is readable on purpose: it hides alarm texts from the push services, and whoever
    holds this database has the texts anyway. Sealed under SECRET_KEY, a rotated key would silence
    every phone.
    """

    __tablename__ = "devices"

    #: made by the phone, kept for as long as the app is installed
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("phone_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    #: None = the phone has none, or the push service called it dead
    push_token: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    payload_key: Mapped[str] = mapped_column(String(64), nullable=False)
    app_version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: maker and model, so that a lost phone can be told from the new one
    model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    #: the build number of the app, and the format of the pushes it reads; None = it did not say
    build: Mapped[int | None] = mapped_column(Integer, nullable=True)
    proto: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: what the phone says about itself (crew/schemas.py · ``Checks``)
    checks: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: What the phone said last about its member's switch: the alarms are off, and until when (None = an app that
    #: knows no end). ⚠️ Whoever asks whether it is off now asks ``off``.
    muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    muted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: since when this person is signed in on it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    #: its last word of any kind
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    #: when it last said that it rang
    last_rang_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: the last silent question of the server, and the first one since the phone's last word (crew/watch.py)
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    asked_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Since when Google takes no push for it: its token is dead, or the silent question failed. None = it took the last
    #: question, or the phone has a new token since
    refused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: since when the server looks whether this person's phone goes silent
    watched_since: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    @property
    def off(self) -> bool:
        """The member switched the alarms off on this phone, and that time is not over. It ends by the server's clock: a
        phone that nobody opens cannot say that it rings again."""
        return self.muted and (self.muted_until is None or datetime.now(UTC) < self.muted_until)


class Alarm(Base):
    """One alarm as its people see it (crew/alarms.py). Sending writes it in the step that decides who
    rings (ringing.py).

    The people are only added to: an alarm somebody has seen never disappears from their phone.
    """

    __tablename__ = "alarms"

    #: of this one alarm only (sending/rules.py · ``occurrence_id``, ``dispatch_id``)
    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    #: what its source calls it, and can use again later; by hand the same as ``id``
    number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    #: Only grows (sending/rules.py); the higher one wins
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: Every revision that phones got. A receipt of any other one is not counted.
    revs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: ``shadow`` = only for the record, no phone sees it. It stays what it was when the alarm began.
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    group_keys: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    #: it rang everybody, because of a code that nobody knows
    everybody: Mapped[bool] = mapped_column(Boolean, nullable=False)
    #: the name of the source that first told of it, or ``by_hand``
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    #: when it first came here
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    #: when its source sent it
    dispatched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: who ordered it by hand, ``person:<id>`` or ``key:<name>``. For admins only
    ordered_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: when somebody ended it, and who, like ``ordered_by``
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: it rang, and the database refused what it said
    failed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    #: the revision with which a test became real, 0 = it never was one (sending/rules.py)
    real_rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")


class Comparison(Base):
    """Whom another alarm system addressed for an alarm (comparison.py): its last word. No names."""

    __tablename__ = "comparisons"

    alarm_id: Mapped[str] = mapped_column(ForeignKey("alarms.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: id at the provider → why this person rings here or not
    reasons: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: id at the provider → ``persons.id``
    people: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: ``persons.id`` of who rings here and was not named there
    extra: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)


class AlarmPerson(Base):
    """One person an alarm went to, and their answer. No answer = ``answer`` is None."""

    __tablename__ = "alarm_people"

    alarm_id: Mapped[str] = mapped_column(ForeignKey("alarms.id", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), primary_key=True, index=True)
    #: coming | not_coming
    answer: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: when they pressed it (crew/press.py)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The revision that they had before them then. 0 = an older app did not say: it holds back no ring with news.
    answered_rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    #: crew/press.py · Early
    early: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    #: the last presses that became an answer (crew/press.py · name)
    presses: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")


class Receipt(Base):
    """A phone's word that a push arrived. ``device_id`` stays when the phone is gone: the row is the
    proof that the alarm got through."""

    __tablename__ = "receipts"

    alarm_id: Mapped[str] = mapped_column(ForeignKey("alarms.id", ondelete="CASCADE"), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rev: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: ⚠️ An iPhone says it when iOS has the notice: with its ring switch on silent nobody hears that
    #: (admin/alarms.py · ``Sign``)
    rang: Mapped[bool] = mapped_column(Boolean, nullable=False)
    #: the newest ring of the alarm that it confirmed (sending/rules.py · ``Push.r``)
    r: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class Status(Base):
    """What a person said about their availability, and what their phone's fence said.
    crew/availability.py decides which of the two holds."""

    __tablename__ = "statuses"

    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), primary_key=True)
    manual: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    manual_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    manual_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: ⚠️ in or out, never a place
    location: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    location_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: crew/press.py · Early
    early: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")


class Absence(Base):
    """A planned absence. Deleted when it is over."""

    __tablename__ = "absences"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Calendar(Base):
    """A member's calendar address. Only the hash of its secret is stored; a new one replaces it."""

    __tablename__ = "calendars"

    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


class Message(Base):
    """A message to some people, with or without a question. Written by an officer or a program."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("program", "external_ref"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: the program that wrote it, by the name of its key; None = an officer
    program: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: the program's own id
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("persons.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: what one can choose; empty = no question
    choices: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    answer_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: ids the program gave that nobody had, for a call that comes again
    unknown: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class MessagePerson(Base):
    """One person a message went to: whether they read it and what they chose. Set when it is
    written, so who joins a group later does not get its old messages."""

    __tablename__ = "message_people"

    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), primary_key=True, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    choice: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Outbox(Base):
    """One quiet push for one person (outbox.py, quiet.py), written in the transaction of what it tells."""

    __tablename__ = "outbox"
    __table_args__ = (UniqueConstraint("key", "person_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: what it tells: ``message:<id>``, ``reminder:<uid of the Termin>``, ``changes:<id>``. Nobody gets one twice
    key: Mapped[str] = mapped_column(String(250), nullable=False)
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _person_fk(), nullable=False, index=True)
    #: The words of a Mitteilung, only until it ended. Those of a Termin are made when it is sent
    title: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: what a tap opens: ``messages`` | ``events``
    page: Mapped[str] = mapped_column(String(16), nullable=False)
    #: of ``changes``: uid → the Termin as this person knows it (station/changes.py), until it ended
    before: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: not before, and not after
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: outbox.py · ``State``
    state: Mapped[str] = mapped_column(String(16), nullable=False, index=True)


#: What signs a person in or reads their data without a session. It ends with a lost phone too.
PERSONAL_SECRETS = (Invite, Calendar)


#: What a person said or did as a member. It goes when they leave the roster.
OF_MEMBERS = (*PERSONAL_SECRETS, Status, Absence)


def end_sessions(*which: ColumnElement[bool]) -> Insert:
    """The one way a phone's session ends, but for a new sign-in on the same phone: its cookie is known as ended from
    then on. The phones of the session go with it (foreign key). ``rowcount`` = how many."""
    gone = delete(PhoneSession).where(*which).returning(PhoneSession.token_hash).cte("gone")
    return insert(EndedSession).from_select(["token_hash"], select(gone.c.token_hash)).on_conflict_do_nothing()


@event.listens_for(Person, "before_update")
def _leaves_or_comes_back(_mapper: Any, _connection: Connection, person: Person) -> None:
    """⚠️ The mark ``admin`` does not wait for somebody who comes back years later."""
    if inspect(person).attrs.is_active.history.has_changes():
        person.left_at = None if person.is_active else datetime.now(UTC)
        person.admin = person.admin and person.is_active


@event.listens_for(Person, "after_update")
def _sign_out_who_left(_mapper: Any, connection: Connection, person: Person) -> None:
    """End a person's sessions, phones and links in the same transaction that takes them off the roster,
    whoever writes it. So somebody who comes back needs a new invitation. The UPDATE of the row is the
    lock of crew/people.py · ``lock``. Without the mark ``admin`` the admin page ends the same way."""
    changed = inspect(person).attrs
    if not person.is_active and changed.is_active.history.has_changes():
        connection.execute(end_sessions(PhoneSession.person_id == person.id))
        tables: tuple[type[Base], ...] = (*OF_MEMBERS, AdminLink, AdminSession)
    elif not person.admin and changed.admin.history.has_changes():
        tables = (AdminLink, AdminSession)
    else:
        return
    columns = [t.__table__.c.person_id for t in tables]
    if connection.scalar(select(or_(*(exists().where(c == person.id) for c in columns)))):
        for column in columns:
            connection.execute(delete(column.table).where(column == person.id))
