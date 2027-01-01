"""Who may call which route: every route of the server, by everybody who has some key or session."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

import pytest
from fastapi.routing import APIRoute

from app import refusals
from app.admin import auth as admin_auth
from app.main import app
from tests.support import (
    SOURCE_KEY,
    admin_browser,
    bearer,
    browser,
    configure,
    consumer,
    group,
    key_of,
    person,
    set_groups,
    sign_in,
)

NIL = "00000000-0000-0000-0000-000000000000"
RIGHTS = ("read", "names", "dispatch", "messages", "notices")
EVERYBODY = {"nobody", "member", "officer", "admin", "source", *RIGHTS}
CREW = {"member", "officer"}
READERS = {"read"}

#: A new route needs a row here. ``EVERYBODY`` = it asks for no session: it checks a secret in the call, or tells
#: nothing.
MAY = {
    "GET /api/health": EVERYBODY,
    "GET /api/config": EVERYBODY,
    # the phones of the members
    "POST /api/crew/session": EVERYBODY,
    "DELETE /api/crew/session": EVERYBODY,
    "POST /api/crew/invites/mail": EVERYBODY,
    "GET /api/crew/calendar/{token}.ics": EVERYBODY,
    "GET /api/crew/me": CREW,
    "PUT /api/crew/devices/{device_id}": CREW,
    "DELETE /api/crew/devices/{device_id}": CREW,
    "POST /api/crew/devices/{device_id}/test": CREW,
    "GET /api/crew/alarms": CREW,
    "GET /api/crew/alarms/{alarm_id}": CREW,
    "PUT /api/crew/alarms/{alarm_id}/answer": CREW,
    "POST /api/crew/alarms/{alarm_id}/end": {"officer"},
    "POST /api/crew/receipts": CREW,
    "GET /api/crew/dispatch": {"officer"},
    "POST /api/crew/dispatch": {"officer"},
    "GET /api/crew/availability": {"officer"},
    "GET /api/crew/home-area": CREW,
    "PUT /api/crew/status": CREW,
    "POST /api/crew/absences": CREW,
    "DELETE /api/crew/absences/{absence_id}": CREW,
    "GET /api/crew/events": CREW,
    "GET /api/crew/events.ics": CREW,
    "GET /api/crew/events/{uid}/attachments/{name}": CREW,
    "POST /api/crew/calendar-token": CREW,
    "DELETE /api/crew/calendar-token": CREW,
    "GET /api/crew/messages": CREW,
    "PUT /api/crew/messages/{message_id}/read": CREW,
    "PUT /api/crew/messages/{message_id}/answer": CREW,
    "POST /api/crew/messages": {"officer"},
    "GET /api/crew/messages/groups": {"officer"},
    "GET /api/crew/messages/{message_id}/answers": {"officer"},
    # programs
    "GET /api/intake/state": {"source"},
    "PUT /api/intake/alarms/{number}": {"source"},
    "POST /api/intake/alarms/{number}/compare": {"source"},
    "GET /api/station/state": set(RIGHTS),
    "GET /api/station/groups": set(RIGHTS),
    "GET /api/station/alarms": READERS,
    "GET /api/station/alarms/{number}/answers": READERS,
    "POST /api/station/dispatch": {"dispatch"},
    "POST /api/station/messages": {"messages", "notices"},
    "GET /api/station/messages/{external_ref}/answers": {"messages"},
    # the admin page
    "POST /api/admin/link": EVERYBODY,
    "POST /api/admin/session": EVERYBODY,
    "DELETE /api/admin/session": {"admin"},
    "GET /api/admin/me": {"admin"},
    "GET /api/admin/people": {"admin"},
    "PUT /api/admin/people/{person_id}": {"admin"},
    "GET /api/admin/people/ring-all": {"admin"},
    "POST /api/admin/people/ring-all": {"admin"},
    "DELETE /api/admin/people/{person_id}/phones": {"admin"},
    "DELETE /api/admin/people/{person_id}/phones/{device_id}": {"admin"},
    "DELETE /api/admin/people/{person_id}/sessions/{session_id}": {"admin"},
    "POST /api/admin/invites": {"admin"},
    "GET /api/admin/groups": {"admin"},
    "GET /api/admin/alarms": {"admin"},
    "GET /api/admin/alarms/{alarm_id}/answers": {"admin"},
    "GET /api/admin/alarms/proof": {"admin"},
    "POST /api/admin/alarms/{alarm_id}/end": {"admin"},
    "POST /api/admin/dispatch": {"admin"},
    "GET /api/admin/overview": {"admin"},
    "POST /api/admin/sync": {"admin"},
    "DELETE /api/admin/restored": {"admin"},
}


@dataclass
class Caller:
    cookies: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)


def _routes() -> set[str]:
    return {f"{m} {path}" for path, operations in app.openapi()["paths"].items() for m in map(str.upper, operations)}


def test_the_readme_lists_every_code_of_a_refusal():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    assert set(re.findall(r"^\| `(\w+)` \| \d{3} \|", readme, re.M)) == set(get_args(refusals.Code))


def test_every_route_has_a_row():
    assert _routes() == MAY.keys()
    hidden = [r.path for r in app.routes if isinstance(r, APIRoute) and not r.include_in_schema]
    assert hidden == []


@pytest.mark.parametrize("who", sorted(EVERYBODY))
async def test_a_route_opens_only_for_whom_it_is(client, db, monkeypatch, who):
    """Also with the caller's secret in the cookies and the header of all others."""
    configure(
        monkeypatch,
        intake_keys={"centre": SOURCE_KEY},
        consumer_keys={k: v for right in RIGHTS for k, v in consumer(right, right).items()},
    )
    anna = await person(db, "Muster Anna", "1")
    beat = await person(db, "Muster Beat", "2")
    await set_groups(db, [group("officers", "2", kind="function")])

    async def caller() -> Caller:
        """Signed in anew for each call: some calls end the session."""
        if who in CREW:
            return Caller(cookies=dict((await sign_in(db, beat if who == "officer" else anna)).cookies))
        if who == "admin":
            admin_auth.limiter.reset()
            return Caller(cookies=dict((await admin_browser(db, anna)).cookies))
        if who == "nobody":
            return Caller()
        return Caller(headers=bearer(SOURCE_KEY if who == "source" else key_of(who)))

    everywhere = await caller()
    if secret := next(iter([*everywhere.cookies.values(), *everywhere.headers.values()]), ""):
        secret = secret.removeprefix("Bearer ")
        everywhere = Caller({"crew_session": secret, "admin_session": secret}, bearer(secret))
    for row, may in MAY.items():
        if may == EVERYBODY:
            continue
        method, path = row.split()
        path = re.sub(r"\{[^}]*\}", NIL, path)
        for one in (await caller(),) if who in may else (await caller(), everywhere):
            async with browser() as c:
                c.cookies.update(one.cookies)
                answer = await c.request(method, path, headers=one.headers, json={} if method != "GET" else None)
            assert (answer.status_code in (401, 403)) is (who not in may), (who, row, answer.status_code)
