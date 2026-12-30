"""``/api/admin`` – the admin page: people and phones, invitations, who rings, alarms by hand, and the doors."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Path, Query, Request, Response, status
from sqlalchemy import String, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import comparison, doors, mail, ringing
from ..crew import alarms, availability, devices, people
from ..crew import auth as crew_auth
from ..crew.schemas import (
    BrowserOut,
    DeviceId,
    DispatchIn,
    DispatchOut,
    InviteIn,
    InviteOut,
    MemberIn,
    MemberOut,
    RingAllOut,
    StationAlarm,
    TargetGroup,
)
from ..db import Db
from ..limits import client_ip
from ..models import AdminSession, Device, DoorState, Invite, Person, PhoneSession
from ..sending.store import last_push
from ..settings import settings
from ..station import files, index
from ..station.roster import DecisionError
from . import auth
from .auth import CurrentAdmin
from .schemas import (
    AdminOut,
    AlarmAnswersOut,
    FileState,
    LinkIn,
    OverviewOut,
    PeopleDoor,
    PushState,
    ReadProblem,
    SignIn,
    SourceState,
    SyncIn,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


# --- signing in -------------------------------------------------------------------------------


@router.post("/link", status_code=status.HTTP_202_ACCEPTED)
async def ask_for_link(body: LinkIn, request: Request) -> None:
    """Mail a sign-in link. The answer is the same for every address, and as fast: it tells nobody who is an admin."""
    auth.limiter.check(client_ip(request))
    if not mail.available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Es ist kein Mailversand eingerichtet")
    mail.later(auth.mail_link(body.email))


@router.post("/session", status_code=status.HTTP_204_NO_CONTENT)
async def open_session(body: SignIn, request: Request, response: Response, db: Db) -> None:
    """Exchange a link for a session. The page asks for a tap first: a mail scanner must not use it up."""
    auth.limiter.check(client_ip(request))
    await auth.redeem(db, response, body.secret)


@router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
async def close_session(admin: CurrentAdmin, response: Response, db: Db) -> None:
    session = await db.get(AdminSession, admin.session_id)
    if session:
        await db.delete(session)
    response.delete_cookie(auth.COOKIE, path=auth.COOKIE_PATH)


@router.get("/me", response_model=AdminOut)
async def me(admin: CurrentAdmin) -> AdminOut:
    return AdminOut(
        person_id=admin.person.id, name=admin.person.display_name, mode=settings.push_mode, trial=settings.trial
    )


# --- people and phones ------------------------------------------------------------------------


@router.get("/people", response_model=list[MemberOut])
async def list_people(_admin: CurrentAdmin, db: Db) -> list[MemberOut]:
    """Everybody on the roster: who has a phone that rings, and when it was last heard."""
    roster = (await db.scalars(select(Person).where(Person.is_active.is_(True)).order_by(Person.display_name))).all()
    status_of = await availability.of_people(db, [p.id for p in roster])
    addresses = await people.emails(db)
    in_groups: dict[uuid.UUID, list[str]] = defaultdict(list)
    for group in await people.groups(db):
        for person_id in group.members:
            in_groups[person_id].append(group.key)
    phones: dict[uuid.UUID, list[Device]] = defaultdict(list)
    all_phones = (await db.scalars(people.live_phones())).all()
    missed = await devices.missed_alarms(db, all_phones)
    for device in all_phones:
        phones[device.person_id].append(device)
    seen_rows = await db.execute(
        select(PhoneSession.person_id, func.max(PhoneSession.last_seen_at)).group_by(PhoneSession.person_id)
    )
    seen = dict(seen_rows.all())
    browsers: dict[uuid.UUID, list[BrowserOut]] = defaultdict(list)
    without_phone = select(PhoneSession).where(
        PhoneSession.expires_at > datetime.now(UTC), PhoneSession.id.not_in(select(Device.session_id))
    )
    for one in await db.scalars(without_phone.order_by(PhoneSession.created_at)):
        browsers[one.person_id].append(
            BrowserOut(session_id=one.id, signed_in_at=one.created_at, last_seen_at=one.last_seen_at)
        )
    open_links = await db.execute(
        select(Invite.person_id, func.max(Invite.expires_at))
        .where(Invite.used_at.is_(None), Invite.expires_at > datetime.now(UTC))
        .group_by(Invite.person_id)
    )
    invited = dict(open_links.all())
    deciders = select(Person.id, Person.display_name).where(cast(Person.id, String).in_({p.rings_by for p in roster}))
    names = {str(person_id): name for person_id, name in await db.execute(deciders)}
    return [
        MemberOut(
            person_id=p.id,
            name=p.display_name,
            rank=p.rank,
            groups=in_groups[p.id],
            rings=p.rings,
            rings_set_by=names.get(p.rings_by or ""),
            off_on_purpose=not p.rings and p.rings_by is not None,
            phone_but_off=not p.rings and any(d.push_token for d in phones[p.id]),
            admin=p.admin,
            has_email=p.id in addresses,
            phone_ready=any(people.phone_rings(d) for d in phones[p.id]),
            phone_state=people.best_state(people.phone_state(d, missed=d.id in missed) for d in phones[p.id]),
            available=status_of[p.id].available,
            muted=people.all_muted(phones[p.id]),
            invite_open_until=invited.get(p.id),
            last_contact_at=max(
                [*(d.last_seen_at for d in phones[p.id]), *filter(None, [seen.get(p.id)])], default=None
            ),
            devices=[devices.device_out(d, missed) for d in phones[p.id]],
            browsers=browsers[p.id],
        )
        for p in roster
    ]


async def _lock_person(db: AsyncSession, person_id: uuid.UUID) -> None:
    if person_id not in await people.lock(db, [person_id]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Person nicht gefunden")


@router.put("/people/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
async def put_person(person_id: uuid.UUID, body: MemberIn, admin: CurrentAdmin, db: Db) -> None:
    """Who rings, and who opens this page. An admin cannot take their own mark: so there is always one."""
    if body.admin is False and person_id == admin.person.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Das eigene Admin-Recht kann nur jemand anders wegnehmen")
    await _lock_person(db, person_id)
    person = await db.get_one(Person, person_id, populate_existing=True)
    if body.rings is not None:
        person.rings, person.rings_by = body.rings, str(admin.person.id)
    if body.admin is not None:
        person.admin = body.admin


async def _off(db: AsyncSession) -> tuple[RingAllOut, list[Person]]:
    off = select(Person).where(Person.is_active.is_(True), Person.rings.is_(False)).order_by(Person.display_name)
    those = (await db.scalars(off.execution_options(populate_existing=True))).all()
    undecided = [p for p in those if p.rings_by is None]
    out = RingAllOut(
        switched_on=len(undecided),
        undecided=[p.display_name for p in undecided],
        left_off=[p.display_name for p in those if p.rings_by],
    )
    return out, undecided


@router.get("/people/ring-all", response_model=RingAllOut)
async def whom_ring_all_means(_admin: CurrentAdmin, db: Db) -> RingAllOut:
    """What «switch everybody on» would do now, for the question before it."""
    return (await _off(db))[0]


@router.post("/people/ring-all", response_model=RingAllOut)
async def ring_all(admin: CurrentAdmin, db: Db) -> RingAllOut:
    """After the trial: switch on everybody but whom an admin switched off. 409 while ``TRIAL`` is on."""
    if settings.trial:
        raise HTTPException(status.HTTP_409_CONFLICT, "Der Probebetrieb läuft noch (TRIAL)")
    on_roster = select(Person).where(Person.is_active.is_(True))
    await people.lock(db, await db.scalars(on_roster.with_only_columns(Person.id)))
    out, undecided = await _off(db)
    for person in undecided:
        person.rings, person.rings_by = True, str(admin.person.id)
    return out


@router.delete("/people/{person_id}/phones", status_code=status.HTTP_204_NO_CONTENT)
async def end_all_phones(person_id: uuid.UUID, _admin: CurrentAdmin, db: Db) -> None:
    """Sign this member out everywhere, also in browsers and on the admin page. They need a new invitation."""
    await _lock_person(db, person_id)
    await people.end_phones(db, person_id)


@router.delete("/people/{person_id}/phones/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def end_one_phone(person_id: uuid.UUID, device_id: DeviceId, _admin: CurrentAdmin, db: Db) -> None:
    """A lost phone: it stops ringing and is signed out. The member's other phones stay."""
    if not await people.end_phones(db, person_id, device_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Gerät nicht gefunden")


@router.delete("/people/{person_id}/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def end_one_browser(person_id: uuid.UUID, session_id: uuid.UUID, _admin: CurrentAdmin, db: Db) -> None:
    """One of ``browsers``."""
    if not await people.end_phones(db, person_id, session_id=session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Anmeldung nicht gefunden")


async def _new_invitations(db: AsyncSession, body: InviteIn) -> dict[uuid.UUID, crew_auth.Invitation]:
    if body.person_id is not None:
        await _lock_person(db, body.person_id)
        return {body.person_id: await crew_auth.invite(db, body.person_id, body.replaces)}
    with_phone = people.live_phones().order_by(None).with_only_columns(Device.person_id)
    # who has an open link has its mail too: «again» is asked for by name
    with_link = select(Invite.person_id).where(Invite.used_at.is_(None), Invite.expires_at > datetime.now(UTC))
    wanted = select(Person.id).where(
        Person.is_active.is_(True), Person.id.not_in(with_phone), Person.id.not_in(with_link)
    )
    locked = await people.lock(db, (await db.execute(wanted)).scalars().all())
    # asked again: somebody may have signed in while this call waited
    who = (await db.execute(wanted.where(Person.id.in_(locked)))).scalars().all()
    return {person_id: await crew_auth.mint_invite(db, person_id) for person_id in who}


@router.post("/invites", response_model=list[InviteOut])
async def invite(body: InviteIn, _admin: CurrentAdmin, db: Db) -> list[InviteOut]:
    """Make personal links, and mail them where the station has a mail service (mail.py). The
    admin gets each link too, for the QR code. For one person it is a new link, and ends an open one; everybody
    without a phone leaves out who has an open link. The same ``operation_id`` again answers for the same people and
    makes no new link."""
    click, first = await crew_auth.click(db, body.operation_id, body.person_id)
    if first:
        made = await _new_invitations(db, body)
        click.made = {str(person_id): [str(i.id), i.state] for person_id, i in made.items()}
    else:
        made = await crew_auth.made_before(db, click)
    mail_way = mail.available()
    addresses = await people.emails(db) if mail_way else {}
    who = await db.execute(select(Person).where(Person.id.in_(made)).order_by(Person.display_name))
    out: list[InviteOut] = []
    mails: dict[uuid.UUID, mail.Mail] = {}
    for person in who.scalars():
        link = made[person.id]
        url = crew_auth.link_url(link.secret) if link.secret else None
        # Again with the same reference for the same link: the mail service sends it once.
        if url and link.expires_at and (address := addresses.get(person.id)):
            mails[person.id] = mail.Mail(
                "invitation", f"invite:{link.id}", address, person.display_name, url, link.expires_at
            )
        out.append(
            InviteOut(
                person_id=person.id,
                name=person.display_name,
                invite_id=link.id,
                state=link.state,
                mail=None if url is None else "no_address" if mail_way else "off",
                url=url,
                expires_at=link.expires_at if url else None,
            )
        )
    if mails:
        # A mail must not carry a link that is not stored, and no lock waits for the mail service.
        await db.commit()
        taken = await mail.send(list(mails.values()))
        for row in out:
            if letter := mails.get(row.person_id):
                row.mail = "sent" if letter.external_ref in taken else "not_sent"
    return out


# --- alarms -----------------------------------------------------------------------------------


@router.get("/groups", response_model=list[TargetGroup])
async def groups(_admin: CurrentAdmin, db: Db) -> list[TargetGroup]:
    """The groups an alarm by hand can go to."""
    return await ringing.targets(db)


@router.get("/alarms", response_model=list[StationAlarm])
async def last_alarms(
    _admin: CurrentAdmin, db: Db, days: Annotated[int, Query(ge=1, le=400)] = 14
) -> list[StationAlarm]:
    """The alarms of the last days, newest first, also those of a trial (``shadow``)."""
    return await alarms.of_station(db, days=days)


@router.get("/alarms/{alarm_id}/answers", response_model=AlarmAnswersOut)
async def alarm_answers(
    alarm_id: Annotated[str, Path(max_length=120)], _admin: CurrentAdmin, db: Db
) -> AlarmAnswersOut:
    """Per person: the answer, and whether a phone of theirs confirmed the alarm and rang. Also whom other alarm
    systems addressed, and why they did not ring here."""
    answers = await alarms.answers(db, alarm_id)
    return AlarmAnswersOut(**dict(answers), comparisons=await comparison.of_alarm(db, alarm_id))


async def _who_rings(db: Db, admin_session: Annotated[str | None, Cookie()] = None) -> auth.Admin:
    try:
        return await auth.get_admin(db, admin_session)
    except (SQLAlchemyError, OSError, TimeoutError) as e:
        raise ringing.unknown() from e


@router.post("/dispatch", response_model=DispatchOut)
async def dispatch(body: DispatchIn, _admin: Annotated[auth.Admin, Depends(_who_rings)]) -> DispatchOut:
    """Ring groups or people by hand. Safe to repeat with the same ``external_ref``; other groups or people
    need a new one. ``expected_mode`` is what the page showed: nobody rings in a trial by mistake."""
    return await ringing.by_hand(body)


# --- the doors --------------------------------------------------------------------------------


async def _people_door(db: AsyncSession) -> PeopleDoor:
    door = await db.get(DoorState, doors.PEOPLE, populate_existing=True)
    detail: dict[str, Any] = door.detail if door else {}
    return PeopleDoor(
        configured=index.configured(),
        last_attempt=door.last_attempt if door else None,
        last_success=door.last_success if door else None,
        last_error=door.last_error if door else None,
        weak=files.weak(detail) if index.configured() else None,
        published_at=detail.get(files.INDEX, {}).get("generated_at"),
        index=ReadProblem.model_validate(detail.get(files.INDEX, {})),
        files={kind: FileState.model_validate(state) for kind, state in detail.items() if kind != files.INDEX},
        roster=await files.compare_with_roster(db),
    )


@router.get("/overview", response_model=OverviewOut)
async def overview(_admin: CurrentAdmin, db: Db) -> OverviewOut:
    push = await last_push(db)
    came = {name: await db.get(DoorState, doors.of_source(name)) for name in settings.intake_keys}
    last = next((a for a in await alarms.of_station(db) if a.kind == "alarm"), None)
    return OverviewOut(
        mode=settings.push_mode,
        people=await _people_door(db),
        sources=[
            SourceState(
                name=name,
                last_at=door.last_success if door else None,
                alarm_id=door.detail.get("alarm_id") if door else None,
            )
            for name, door in came.items()
        ],
        last_push=PushState.model_validate({"at": push.at, "kind": push.kind, "outcome": push.outcome})
        if push
        else None,
        mail=mail.available(),
        last_alarm=last,
    )


NOT_DECIDED = {
    "over": "Dieser Eintrag ist nicht mehr offen",
    "unreadable": "Die Personalliste ist gerade nicht lesbar",
    "taken": "Diese Person ist schon ein anderer Eintrag der Liste",
    "still_there": "Diese Person ist nach einem anderen Eintrag der Liste noch dabei",
    "nobody_left": "Danach wäre niemand mehr auf der Liste",
}


@router.post("/sync", response_model=PeopleDoor)
async def sync_now(body: SyncIn, _admin: CurrentAdmin, db: Db) -> PeopleDoor:
    """Read the station's files now. ``release`` takes one file that was held back, and only that one. ``decision``
    says who an open entry of the held roster is; the file is taken with the last one. 409, with the reason, when it
    cannot be taken."""
    if not index.configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Es ist keine Stationsablage eingerichtet")
    try:
        await files.run(db, release=body.release, decision=body.decision)
    except DecisionError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_DECIDED[e.why]) from e
    return await _people_door(db)
