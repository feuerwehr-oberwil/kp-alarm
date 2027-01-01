"""Request and answer bodies: members, alarms, messages."""

import base64
import binascii
import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from ..outbox import State as PushState
from ..settings import PushMode
from ..station.area import HomeArea
from ..texts import CleanModel, titled
from .people import PhoneState

Platform = Literal["android", "ios", "web"]
DeviceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]


class SessionIn(BaseModel):
    invite: str = Field(min_length=20, max_length=200)


class LinkByMailIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class Checks(BaseModel):
    """What the phone found out about itself. None = not known. crew/people.py · ``phone_rings`` says which count."""

    model_config = ConfigDict(extra="forbid")
    notifications: bool | None = None
    loud: bool | None = None
    battery: bool | None = None
    location: bool | None = None
    #: iPhone: alarms may come through a focus
    time_sensitive: bool | None = None
    #: Android: the system does not pause the app when nobody opens it
    unused: bool | None = None


class DeviceIn(BaseModel):
    platform: Platform
    #: None = this phone has none, e.g. without the permission
    #: None = the phone has none to tell; the stored one stays
    push_token: str | None = Field(default=None, min_length=1, max_length=2000)
    #: 32 random bytes made on the phone, base64
    payload_key: str
    app_version: str = Field(max_length=32)
    #: maker and model; never a serial number, or the name that the owner gave the phone
    model: str | None = Field(default=None, max_length=1000)
    #: the build number of the app, and the format of the pushes that it reads
    build: int | None = Field(default=None, ge=0, lt=2**31)
    proto: int | None = Field(default=None, ge=0, lt=2**31)
    checks: Checks
    #: The member switched the alarms off on this phone. None = it does not say: a new phone is not
    #: muted, a known one stays as it is.
    muted: bool | None = None
    #: the end of it, ``MUTED_AT_MOST`` away at the latest (crew/devices.py); None = the app knows none
    muted_until: AwareDatetime | None = None

    @field_validator("model")
    @classmethod
    def _model(cls, v: str | None) -> str | None:
        """Cut, not refused: a phone must not stay silent for its name."""
        return "".join(c for c in v or "" if unicodedata.category(c)[0] != "C").strip()[:60] or None

    @field_validator("payload_key")
    @classmethod
    def _key(cls, v: str) -> str:
        try:
            raw = base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError):
            raw = b""
        if len(raw) != 32:
            raise ValueError("payload_key must be 32 bytes in base64")
        return base64.b64encode(raw).decode()


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    platform: Platform
    model: str | None = None
    app_version: str
    build: int | None = None
    proto: int | None = None
    checks: Checks
    #: what a page says about this phone
    state: PhoneState = "unknown"
    #: an alarm makes a tone on it, by its ``checks``
    rings: bool
    #: it has a push token, so an alarm can be sent to it at all
    registered: bool
    #: switched off by the member; then ``rings`` is false
    muted: bool
    #: signed in on it since
    created_at: datetime | None = None
    #: its last word of any kind
    last_seen_at: datetime
    #: when it last said that it rang; on an iPhone that is not ``ready``, that it showed the alarm
    last_rang_at: datetime | None = None


class PersonOut(BaseModel):
    id: uuid.UUID
    name: str
    first_name: str | None


class GroupOut(BaseModel):
    key: str
    name: str
    short: str | None
    kind: str


class InviteIn(BaseModel):
    """One person, or everybody who has no phone yet."""

    #: made by the page for one click; the same one again makes no new link
    operation_id: uuid.UUID
    person_id: uuid.UUID | None = None
    all_without_phone: bool = False
    #: «Neuer Link»: the ``invite_id`` that a new link shall end
    replaces: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one(self) -> "InviteIn":
        if (self.person_id is None) == (not self.all_without_phone):
            raise ValueError("give person_id or all_without_phone")
        if self.replaces is not None and self.person_id is None:
            raise ValueError("replaces needs person_id")
        return self


class InviteOut(BaseModel):
    person_id: uuid.UUID
    name: str
    invite_id: uuid.UUID
    #: ``new``: made by this click. ``open``: the person had one that still works, this is it. For a click
    #: sent again also ``used``: they are signed in with it, or ``ended``: replaced, run out or taken back.
    state: Literal["new", "open", "used", "ended"]
    #: ``sent``: the station's mail service took it. ``off``: there is no mail service. None without a link.
    mail: Literal["sent", "no_address", "not_sent", "off"] | None
    #: the personal link, for the QR code or another way; None when used or ended
    url: str | None
    expires_at: datetime | None


class BrowserOut(BaseModel):
    """A sign-in without a phone: a browser, or an app that never registered. It shows a member's page and rings
    nowhere."""

    session_id: uuid.UUID
    signed_in_at: datetime
    last_seen_at: datetime


class MemberOut(BaseModel):
    person_id: uuid.UUID
    name: str
    groups: list[str]
    rings: bool
    #: Name of the admin who last decided ``rings``. None = nobody did, or that person is gone.
    rings_set_by: str | None = None
    #: An admin decided that this person does not ring. «Switch everybody on» leaves them out.
    off_on_purpose: bool = False
    #: ⚠️ They have a phone that an alarm could reach, and the station does not ring them.
    phone_but_off: bool = False
    has_email: bool
    rank: str | None
    #: may open the admin page
    admin: bool
    #: at least one phone that an alarm makes ring, by its checks
    phone_ready: bool
    #: the best of the phones, None = no phone
    phone_state: PhoneState | None = None
    #: by their own word, an absence or the phone's fence; decides nothing about the alarm
    available: bool
    #: The member switched the alarms off on every phone that could receive them. No alarm names
    #: them then; ``rings`` here stays the station's own switch.
    muted: bool
    #: when an unused link that is still good runs out
    invite_open_until: datetime | None
    last_contact_at: datetime | None
    devices: list[DeviceOut]
    #: signed in without a phone
    browsers: list[BrowserOut] = []


class RingAllOut(BaseModel):
    """``GET``: what the switch would do. ``POST``: what it did."""

    switched_on: int
    #: ⚠️ Who they are, by name. Nobody knows of them whether an admin once switched them off.
    undecided: list[str] = []
    #: people whom an admin switched off, by name: they stay off
    left_off: list[str]


class MemberIn(BaseModel):
    """Only what is given changes."""

    rings: bool | None = None
    admin: bool | None = None


# --- alarms -----------------------------------------------------------------------------------

AlarmKind = Literal["alarm", "test"]
Answer = Literal["coming", "not_coming"]


class AlarmCounts(BaseModel):
    coming: int
    not_coming: int
    open: int


class AlarmGroupOut(BaseModel):
    """An alarm group on the page of a running alarm."""

    key: str
    name: str
    short: str | None
    available: int
    #: everybody in the group, also who never said a word
    total: int
    #: this alarm went to the group
    alarmed: bool


class DeliveryOut(BaseModel):
    """Whether an alarm by hand reached the phones."""

    #: people it was for
    people: int
    #: those of them with a phone that confirmed it
    heard: int
    #: no phone has it or can still get it: Google refused every push, or nobody had a phone
    unreached: bool


class AlarmOut(BaseModel):
    """An alarm as the member's phone shows it."""

    id: str
    rev: int
    kind: AlarmKind
    title: str
    address: str
    text: str
    lat: float | None
    lng: float | None
    #: names of the alarmed groups
    groups: list[str]
    dispatched_at: datetime
    closed_at: datetime | None
    #: it still asks for an answer. The server says it, no phone reckons it.
    open: bool = False
    my_answer: Answer | None
    counts: AlarmCounts
    #: names of who comes, for an officer; None for everybody else, who gets the counts
    coming: list[str] | None
    #: every alarm group, for an officer while the alarm runs; else None
    alarm_groups: list[AlarmGroupOut] | None
    #: Key of the group the station would call next (``NEXT_GROUP``), under the same condition. A
    #: hint; None also when the station has no rule or nobody is left to call.
    next_group: str | None
    #: False: it did not go to this member, who only ordered it. Then it asks no answer from them.
    mine: bool = True
    #: of an alarm by hand, for an officer; else None
    delivery: DeliveryOut | None = None


class EndIn(BaseModel):
    #: ``rev`` of the alarm that the person saw. A further group that opened it again after that keeps it open.
    rev: int = Field(ge=0, lt=2**63)


class AnswerIn(BaseModel):
    answer: Answer
    #: when it was pressed; the newest wins
    at: AwareDatetime
    #: The revision that the phone showed then. An older app leaves it out.
    rev: int | None = Field(default=None, ge=0, lt=2**63)
    #: Whether the phone showed a test. ⚠️ `rev` cannot say it: a correction can reach a phone before the real call does.
    test: bool | None = None
    #: The press, the same each time that the phone sends it. An older app leaves it out.
    press: str | None = Field(default=None, max_length=100)


class ReceiptIn(BaseModel):
    alarm_id: str = Field(max_length=120)
    rev: int = Field(ge=0, lt=2**63)
    device_id: DeviceId
    received_at: AwareDatetime
    #: an iPhone says it when iOS has the notice
    rang: bool
    #: ``r`` of the push
    r: int = Field(default=1, ge=1, lt=2**31)


class ReceiptsOut(BaseModel):
    stored: int
    #: Alarms the server does not have for this person, or not at this revision (yet): keep these and
    #: send them again.
    unknown: list[str]
    #: phones that are not this member's; their receipts are dropped
    refused: list[str]


class ExternalId(BaseModel):
    """One person's id at one provider, as the station's roster has it."""

    provider: str = Field(min_length=1, max_length=32)
    external_id: str = Field(min_length=1, max_length=255)


class AnsweredPerson(BaseModel):
    person_id: uuid.UUID
    name: str
    #: the ids that providers have for this person
    identities: list[ExternalId]
    answer: Answer | None
    answered_at: datetime | None
    #: one of this person's phones confirmed the alarm, at any ``rev``
    received: bool
    #: the newest ``rev`` one of them confirmed
    rev: int | None
    #: the first receipt
    received_at: datetime | None
    #: One of them made its tone, at any ``rev``. ⚠️ An iPhone that may not ring on silent says it when iOS has the
    #: notice.
    rang: bool
    #: the newest ``rev`` for which one of them made its tone
    rang_rev: int | None


class AnswersOut(BaseModel):
    """Who answered what. An answer is never presence."""

    alarm_id: str
    kind: AlarmKind
    mode: Literal["live", "shadow"]
    counts: AlarmCounts
    people: list[AnsweredPerson]


class StationAnswersOut(BaseModel):
    """What a program of the station shows of one alarm."""

    alarm_id: str
    kind: AlarmKind
    mode: Literal["live", "shadow"]
    #: it still asks for an answer; a test never does
    open: bool
    counts: AlarmCounts
    #: Every alarm group while the alarm is open, else None
    groups: list[AlarmGroupOut] | None
    #: as in ``AlarmOut``
    next_group: str | None
    #: everybody it went to; None without the right to read names
    people: list[AnsweredPerson] | None


class StationAlarm(BaseModel):
    id: str
    #: what its source calls it; a later alarm can have the same
    number: str
    kind: AlarmKind
    #: ``shadow``: only for the record, no member sees it
    mode: Literal["live", "shadow"]
    #: the name of the source that first told of it, or ``by_hand``
    origin: str
    title: str
    address: str
    dispatched_at: datetime
    closed_at: datetime | None
    counts: AlarmCounts
    #: phones that Google took it for; in shadow mode, that would have rung
    phones: int
    #: people with a phone that confirmed it, and with one that rang
    received: int
    rang: int
    #: when somebody first answered
    first_answer_at: datetime | None


class ExpectedMode(CleanModel):
    """What the page showed when the person tapped. It rings only when the server still runs like that."""

    expected_mode: PushMode


class StationDispatchIn(ExpectedMode):
    """An alarm by hand for the whole groups. The caller makes ``external_ref``: the same one is the same alarm."""

    external_ref: str = Field(min_length=8, max_length=200)
    #: a ``test`` rings the same, and phones show it as a test that asks for no answer
    kind: AlarmKind = "alarm"
    title: Annotated[str, titled("Alarm")] = Field(max_length=200)
    address: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=4000)
    lat: FiniteFloat | None = None
    lng: FiniteFloat | None = None
    group_keys: list[str] = Field(default_factory=list, max_length=500)
    person_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    #: People by an id of a provider. One that nobody has stops no alarm: it comes back in ``unknown``.
    identities: list[ExternalId] = Field(default_factory=list, max_length=5000)

    @model_validator(mode="after")
    def _somebody(self) -> Self:
        if not (self.group_keys or self.person_ids or self.identities):
            raise ValueError("give group_keys, person_ids or identities")
        return self


class DispatchIn(StationDispatchIn):
    """The same from a person, who alone may choose to leave people out."""

    #: ⚠️ Leaves out who of ``group_keys`` is away at this moment. Whom the order names rings all the same.
    available_only: bool = False


class DispatchOut(BaseModel):
    """To how many phones the alarm was sent. Sent is not received: ``GET …/alarms/{id}/answers`` says who
    confirmed it. ``mode`` other than ``live`` = no phone rings."""

    alarm_id: str
    mode: str
    #: phones it is sent to now
    phones: int
    #: people it would ring who have no phone
    without_phone: int
    #: People it names whom the station does not ring (``rings: false``), who switched all their phones off,
    #: or whom the roster does not have.
    not_on_list: int = 0
    #: people of its groups who were left out as away (``available_only``)
    away: int = 0
    #: ``identities`` that nobody on the roster has
    unknown: list[ExternalId] = []
    #: this ``external_ref`` was sent before; the rest is the result of that time
    repeated: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def outcome(self) -> Literal["all", "partial", "none"]:
        """``all``: sent to everybody it is for, so without who is ``away``. ``partial``: not to some, see ``without_phone`` and
        ``not_on_list`` and ``unknown``. ``none``: sent to nobody."""
        if self.mode != "live" or not self.phones:
            return "none"
        return "partial" if self.without_phone or self.not_on_list or self.unknown else "all"


class PhoneTestOut(BaseModel):
    in_seconds: int


# --- availability -----------------------------------------------------------------------------


class StatusIn(BaseModel):
    # An app that sends a place by mistake must notice.
    model_config = ConfigDict(extra="forbid")
    available: bool
    #: only with ``manual``
    until: AwareDatetime | None = None
    source: Literal["manual", "location"]
    at: AwareDatetime

    @model_validator(mode="after")
    def _until(self) -> "StatusIn":
        if self.until is not None and self.source == "location":
            raise ValueError("until belongs to manual")
        return self


class AbsenceIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: AwareDatetime = Field(alias="from")
    to: AwareDatetime

    @model_validator(mode="after")
    def _order(self) -> "AbsenceIn":
        if self.to <= self.from_:
            raise ValueError("to must be after from")
        return self


class AbsenceOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: uuid.UUID
    from_: datetime = Field(alias="from")
    to: datetime


class StatusOut(BaseModel):
    available: bool
    source: Literal["absence", "manual", "location", "default"]
    #: when they said so or left; None for the default
    since: datetime | None
    #: when this state ends by itself
    until: datetime | None
    #: running and coming ones
    absences: list[AbsenceOut]


# --- Termine ----------------------------------------------------------------------------------


class EventOut(BaseModel):
    uid: str
    title: str
    #: with the station's own offset, so an all-day event keeps its day
    start: datetime
    #: 23:59 of the last day when ``all_day``
    end: datetime
    all_day: bool
    place: str
    text: str
    cancelled: bool
    #: the line for this one member
    note: str | None
    #: names; ``GET …/events/{uid}/attachments/{name}`` gives the file
    attachments: list[str]


class CalendarOut(BaseModel):
    #: Shown this once. Whoever has it reads this member's Termine.
    url: str


# --- messages ---------------------------------------------------------------------------------

Choice = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class MessageIn(CleanModel):
    """An officer gives ``group_keys``; a program also ``external_ref`` and may name people."""

    external_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    #: made by an officer's page for one message: sent again after a lost answer, it makes no second one
    operation_id: uuid.UUID | None = None
    title: Annotated[str, titled("Mitteilung")] = Field(max_length=200)
    text: str = Field(default="", max_length=4000)
    group_keys: list[str] = Field(default_factory=list, max_length=500)
    person_external_ids: list[str] = Field(default_factory=list, max_length=5000)
    choices: list[Choice] = Field(default_factory=list, max_length=10)
    answer_until: AwareDatetime | None = None
    #: only in the list, no push
    quiet: bool = False

    @model_validator(mode="after")
    def _check(self) -> "MessageIn":
        if not (self.group_keys or self.person_external_ids):
            raise ValueError("give group_keys or person_external_ids")
        if self.choices and (len(self.choices) < 2 or len(set(self.choices)) != len(self.choices)):
            raise ValueError("a question needs at least two different choices")
        if self.answer_until and not self.choices:
            raise ValueError("answer_until needs choices")
        return self


class MessageSentOut(BaseModel):
    id: uuid.UUID
    recipients: int
    #: ``person_external_ids`` that nobody on the roster has, also of who left it. They get nothing
    unknown: list[str]
    #: For an officer: names in the chosen groups of who left the roster. They get nothing. A program finds none here
    left: list[str] = []


class MessageOut(BaseModel):
    id: uuid.UUID
    title: str
    text: str
    #: None = a program of the station, or somebody whose record is gone
    author: str | None
    #: this member wrote it
    mine: bool
    created_at: datetime
    #: what this member can choose; empty = nothing to answer
    choices: list[str]
    answer_until: datetime | None
    read: bool
    my_choice: str | None


class ChoiceIn(BaseModel):
    choice: str = Field(max_length=80)


class ChosenPerson(BaseModel):
    person_id: uuid.UUID
    #: for a program: the id it knows the person by
    external_id: str | None
    name: str
    read: bool
    choice: str | None
    answered_at: datetime | None
    #: What became of the push (outbox.py); None = there was none, as for a quiet message
    push: PushState | None = None


class MessageAnswersOut(BaseModel):
    id: uuid.UUID
    external_ref: str | None
    title: str
    choices: list[str]
    answer_until: datetime | None
    people: list[ChosenPerson]


class TargetGroup(BaseModel):
    key: str
    name: str
    short: str | None
    kind: str
    #: how many are in it
    people: int
    #: phones that an alarm for it would ring now
    phones: int
    #: people it would ring now who have no phone
    without_phone: int


class TargetPerson(BaseModel):
    """Somebody whom an officer can alarm by name."""

    person_id: uuid.UUID
    name: str
    #: keys of their groups
    groups: list[str]
    #: False: the station does not ring them, or they switched all their phones off
    rings: bool
    #: how many phones an alarm of now goes to, if they ring
    phones: int
    #: False: ``available_only`` leaves them out of their groups. True also for who never said a word.
    available: bool


class DispatchFormOut(BaseModel):
    """What the form for an alarm by an officer shows. The order itself is decided by the server's data of then."""

    mode: PushMode
    #: ``OTHER_ALARM_SYSTEM``, empty = there is none
    other_alarm_system: str
    groups: list[TargetGroup]
    people: list[TargetPerson]


class GroupAvailability(BaseModel):
    key: str
    name: str
    short: str | None
    available: int
    away: int
    #: no phone and no word from them
    unknown: int


class PersonAvailability(BaseModel):
    person_id: uuid.UUID
    name: str
    #: None = no phone and no word from them
    available: bool | None
    since: datetime | None
    until: datetime | None


class AvailabilityOut(BaseModel):
    """Who is there, for officers: numbers per alarm group, and the names."""

    groups: list[GroupAvailability]
    people: list[PersonAvailability]


class HomeAreaOut(BaseModel):
    version: str
    area: HomeArea


# --- the one page ------------------------------------------------------------------------------


class MeOut(BaseModel):
    """Everything the member's one page shows."""

    person: PersonOut
    groups: list[GroupOut]
    officer: bool
    #: the station rings this person's phones
    rings: bool
    devices: list[DeviceOut]
    status: StatusOut
    #: alarms that still ask for an answer, newest first
    alarms_open: list[AlarmOut]
    #: the next Termine, cancelled ones too
    next_events: list[EventOut]
    #: the newest ones
    messages: list[MessageOut]
    #: a calendar address exists; a new one would end it
    has_calendar: bool

    #: where «Einsatz öffnen» leads without the app; for an officer, when the station has one
    einsatz_url: str | None
    #: changes with the station's home area (``GET /api/crew/home-area``); None = it has none
    home_area_version: str | None
