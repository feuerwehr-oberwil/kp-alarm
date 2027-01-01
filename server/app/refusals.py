"""Refusals that a phone or a program can tell apart.

A phone keeps what a member pressed until the server took it, or refused it for good. ⚠️ Only a 4xx with a
``detail.code`` is for good: a proxy on the way refuses without one, and so does this server when the same call can
succeed later (an alarm it does not know yet, too many calls).

A 401 speaks of the sign-in, not of what was pressed. ``signed_out``: it is over, the phone deletes what it has.
``session_unknown``: this server never saw it, the phone keeps everything and asks for a new sign-in.

An order to ring by hand names every refusal, also a 503.
"""

from typing import Any, Literal

from fastapi import HTTPException

#: README.md lists them
Code = Literal[
    "absence_over",
    "absence_unknown",
    "alarm_is_over",
    "alarm_is_real",
    "alarm_reopened",
    "answer_closed",
    "attachment_unknown",
    "bad_invite",
    "calendar_exists",
    "calendar_unknown",
    "crew_other_target",
    "crew_sender_mode",
    "event_unknown",
    "invalid",
    "key_wrong",
    "no_consumer",
    "no_home_area",
    "no_mail",
    "nobody",
    "nobody_available",
    "not_a_choice",
    "not_sent",
    "officers_only",
    "phone_muted",
    "phone_not_registered",
    "phone_of_another",
    "phone_unknown",
    "right_missing",
    "session_unknown",
    "sending_off",
    "signed_out",
    "too_long",
    "too_many_absences",
    "too_many_phones",
    "unknown",
    "unknown_group",
    "unknown_target",
]


def body(code: Code, message: str, **more: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **more}


class Refusal(HTTPException):
    """``message`` is for people, ``code`` for the apps."""

    def __init__(self, status: int, code: Code, message: str, **more: Any) -> None:
        super().__init__(status, body(code, message, **more))
