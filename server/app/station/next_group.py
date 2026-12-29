"""Which alarm group an officer would call next. A hint only: nothing is alarmed by it.

The station chooses the rule (``NEXT_GROUP``). Without one there is no hint.
"""

from collections.abc import Collection, Mapping
from datetime import datetime, time, timedelta
from typing import Annotated, Literal, get_args
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
#: in the order of ``date.weekday()``
WEEKDAYS: tuple[Weekday, ...] = get_args(Weekday)
ClockTime = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
GroupKey = Annotated[str, Field(min_length=1)]


class NextGroupWindow(BaseModel):
    """Hours of the week in which one group is called first."""

    # ``from`` is a Python keyword; the stored document says ``from``
    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)
    key: GroupKey = Field(description="The alarm group.")
    days: list[Weekday] = Field(min_length=1, max_length=7, description="The days on which the window starts.")
    from_: ClockTime = Field(alias="from", description="Start, HH:MM in the station's time zone.")
    to: ClockTime = Field(description="End, not included. Not after `from` = the next day.")


class NextByOrder(BaseModel):
    """The groups take turns."""

    model_config = ConfigDict(extra="forbid")
    system: Literal["order"] = Field(description="One group after the other.")
    order: list[GroupKey] = Field(min_length=1, max_length=50, description="Keys of alarm groups, first to last.")
    everybody: GroupKey | None = Field(
        default=None, description="The group of everybody: called when the whole order has the alarm."
    )
    windows: list[NextGroupWindow] = Field(
        default_factory=list, max_length=20, description="Hours in which one group goes first."
    )

    @model_validator(mode="after")
    def _each_group_once(self) -> "NextByOrder":
        if len(set(self.order)) < len(self.order) or self.everybody in self.order:
            raise ValueError("a group stands in `order` once, and `everybody` is not part of it")
        return self


class NextByAvailable(BaseModel):
    """The group with the most people available."""

    model_config = ConfigDict(extra="forbid")
    system: Literal["available"] = Field(description="The group with the most people available.")


NextGroupRule = Annotated[NextByOrder | NextByAvailable, Field(discriminator="system")]


def _open(window: NextGroupWindow, local: datetime) -> bool:
    """``from`` belongs to the window, ``to`` does not. One that ends before it starts runs past
    midnight and belongs to the day it starts on."""
    clock, start, end = local.time(), time.fromisoformat(window.from_), time.fromisoformat(window.to)
    if start < end:
        return start <= clock < end and WEEKDAYS[local.weekday()] in window.days
    if clock >= start:
        return WEEKDAYS[local.weekday()] in window.days
    return clock < end and WEEKDAYS[(local - timedelta(days=1)).weekday()] in window.days


def next_group(
    rule: NextByOrder | NextByAvailable | None,
    available: Mapping[str, int],
    alarmed: Collection[str],
    now: datetime,
    zone: str = "Europe/Zurich",
) -> str | None:
    """``available``: how many people of each alarm group are available, in the station's order. A key
    of the rule that is not in it is skipped: the station has no such group any more."""
    if rule is None:
        return None
    left = {key: n for key, n in available.items() if key not in alarmed}
    if isinstance(rule, NextByAvailable):
        best = max(left, key=left.__getitem__, default=None)
        return best if best is not None and left[best] else None
    if rule.everybody in alarmed:
        return None
    for window in rule.windows:
        if window.key in left and _open(window, now.astimezone(ZoneInfo(zone))):
            return window.key
    last = max((i for i, key in enumerate(rule.order) if key in alarmed), default=-1)
    around = rule.order[last + 1 :] + rule.order[: last + 1]
    return next((key for key in around if key in left), rule.everybody if rule.everybody in left else None)
