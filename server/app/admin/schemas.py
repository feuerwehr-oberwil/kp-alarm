"""Request and answer bodies of the admin page."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..crew.schemas import StationAlarm
from ..settings import PushMode
from ..station.files import Match, Release, Weak
from ..station.index import Problem
from ..station.roster import Conflict, Decision


class LinkIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class SignIn(BaseModel):
    #: what stands after the «#» of the link
    secret: str = Field(min_length=20, max_length=200)


class AdminOut(BaseModel):
    person_id: uuid.UUID
    name: str
    #: the server's present mode; only its environment changes it
    mode: PushMode
    #: ``TRIAL``: who is new does not ring until an admin switches them on
    trial: bool = True
    #: ``OTHER_ALARM_SYSTEM``, empty = there is none
    other_alarm_system: str = ""


class ReadProblem(BaseModel):
    """Why something was not taken. The page makes the sentence from the code."""

    code: Problem | None = None
    #: ``shrinks``: ``lost`` and ``before``. ``unreadable``: ``status``, when there is one.
    numbers: dict[str, int] = {}
    #: name of the group of ``group_gone`` and ``group_empty``
    group: str | None = None
    #: the same in English, for IT
    reason: str | None = None


class FileState(ReadProblem):
    """One file of the station."""

    #: ``applied``: taken by the last read. ``unchanged``: the same as before. ``held``: short or older, an admin
    #: can release it, or the roster is ``unclear``: an admin decides each of ``conflicts``. Without ``sha256`` it
    #: waits for the roster of the same index. ``refused``: not usable, the last good one stays. ``not_listed``: the station has none.
    state: Literal["applied", "unchanged", "held", "refused", "not_listed"]
    #: entries of the file in use
    count: int | None = None
    #: when the publisher made the file in use, and when it came here
    generated_at: datetime | None = None
    at: datetime | None = None
    #: names a held file, for ``release`` and ``decision``
    sha256: str | None = None
    #: Entries of the held roster that fit nobody for sure: how many are open, and all of them. Until the roster is
    #: taken, an admin can decide each again.
    unclear: int = 0
    conflicts: list[Conflict] = []
    #: Decisions about the held roster that are made. They hold when no entry is open any more; when they would
    #: take too many away, the file waits for a ``release`` too.
    pending: list[Decision] = []


class PeopleDoor(BaseModel):
    """The station's files."""

    configured: bool
    last_attempt: datetime | None
    last_success: datetime | None
    #: of the last read, in English, for IT
    last_error: str | None
    #: What needs a person, the worst of it; None = all is well. ``missing``: the index lists the roster or the groups
    #: no more. ``unreadable``: a file, or the index. ``too_old``: the index, the roster or the groups can be read, and
    #: the publisher renews them no more.
    weak: Weak | None = None
    #: when the publisher last renewed the index
    published_at: datetime | None = None
    #: the index itself; what is wrong with one file stands there
    index: ReadProblem
    #: by kind: ``roster``, ``groups``, ``contacts``, ``agenda``
    files: dict[str, FileState]
    #: by kind that names people
    roster: dict[str, Match]


class SyncIn(BaseModel):
    release: Release | None = None
    #: about one of the ``conflicts`` of the roster
    decision: Decision | None = None


class SourceState(BaseModel):
    """One source of alarms."""

    name: str
    #: the last alarm or message that it brought, None = none yet
    last_at: datetime | None
    alarm_id: str | None


class PushState(BaseModel):
    """The last push that ended."""

    at: datetime
    kind: Literal["alarm", "update", "test", "message", "ended"]
    #: ``sent``: Google took it. ``would_ring``: shadow mode, nothing was sent.
    outcome: Literal["sent", "would_ring", "failed", "timeout", "dead_token"]


class RestoredOut(BaseModel):
    """The database is a copy that somebody brought back."""

    at: datetime
    #: when the copy was made: everything after that is lost
    copied_at: datetime


class OverviewOut(BaseModel):
    """The way of an alarm: people, sources, phones, answers. Phones and open invitations: ``GET people``."""

    mode: PushMode
    people: PeopleDoor
    sources: list[SourceState]
    last_push: PushState | None
    #: a mail service is set up
    mail: bool
    #: with its receipts and the time of the first answer; no tests
    last_alarm: StationAlarm | None
    #: until an admin confirms it (``DELETE restored``)
    restored: RestoredOut | None = None
