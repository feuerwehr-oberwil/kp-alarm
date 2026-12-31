"""The station's files, the phones of its people, and what the admin page says and does about both."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app import mail, ringing
from app import person as person_command
from app.crew import availability, devices, people
from app.crew.auth import Member
from app.crew.schemas import AbsenceIn, StatusIn
from app.db import sessions
from app.keys import hash_secret
from app.models import Absence, Device, DoorState, Identity, Invite, Person, PhoneSession, Snapshot, Status
from app.person import forget, show
from app.refusals import Refusal
from app.station import files
from tests.support import (
    FIXTURES,
    GOOD_CHECKS,
    PAYLOAD_KEY,
    PROVIDER,
    SOURCE_KEY,
    admin_browser,
    bearer,
    browser,
    configure,
    device,
    group,
    invitation,
    person,
    publish,
    read_files,
    sign_in,
)
from tests.test_intake import fire

MAIL_KEY = "mail-key-0123456789-abcdefghijk"  # gitleaks:allow


@pytest.fixture
async def station(client, db, tmp_path, monkeypatch):
    """Three people, two alarm groups, the officers – published and read."""
    crew = {
        "anna": await person(db, "Muster Anna", "1", other="4711"),
        "beat": await person(db, "Muster Beat", "2"),
        "cleo": await person(db, "Muster Cleo", "3"),
    }
    source = publish(
        tmp_path,
        groups=[
            group("ag1", "1", "2", codes=["RIC-A"]),
            group("ag2", "2", "3", "99"),
            group("officers", "3", kind="function"),
        ],
        contacts=[{"external_id": e, "email": f"p{e}@example.org"} for e in ("1", "2", "3")],
    )
    configure(monkeypatch, station_index_url=source)
    assert {k: v["state"] for k, v in (await files.run(db)).items()} == {
        "roster": "not_listed",
        "groups": "applied",
        "contacts": "applied",
        "agenda": "not_listed",
    }
    return crew


async def _groups(db) -> dict[str, set]:
    for row in (await db.execute(select(Snapshot))).scalars():
        await db.refresh(row)
    return {g.key: set(g.members) for g in await people.groups(db)}


async def test_me_shows_the_own_groups(station, db):
    cleo = await sign_in(db, station["cleo"])
    me = (await cleo.get("/api/crew/me")).json()
    assert [g["key"] for g in me["groups"]] == ["ag2", "officers"] and me["officer"] is True
    beat = (await (await sign_in(db, station["beat"])).get("/api/crew/me")).json()
    assert [g["key"] for g in beat["groups"]] == ["ag1", "ag2"] and beat["officer"] is False
    assert "example.org" not in json.dumps(me) + json.dumps(beat)


async def test_a_person_joins_the_groups_with_the_roster(station, db):
    assert await _groups(db) == {
        "ag1": {station["anna"].id, station["beat"].id},
        "ag2": {station["beat"].id, station["cleo"].id},
        "officers": {station["cleo"].id},
    }
    late = await person(db, "Muster Dora", "99")
    assert (await files.compare_with_roster(db))["groups"].unknown == 1
    await files.complete(db)
    assert late.id in (await _groups(db))["ag2"]
    assert (await files.compare_with_roster(db))["groups"].unknown == 0


@pytest.mark.parametrize(
    ("content", "why"),
    [
        ({"groups": b"{"}, "invalid"),
        ({"groups": []}, "group_gone"),
        ({"groups": [group("ag1", "1", "2"), group("ag2"), group("officers", "3", kind="function")]}, "group_empty"),
        # 1 of 6 memberships is below the limit, but the group is gone
        ({"groups": [group("ag1", "1", "2"), group("ag2", "2", "3", "99")]}, "group_gone"),
        # a group of people nobody on the roster is
        (
            {
                "groups": [
                    group("ag1", "1", "2"),
                    group("ag2", "2", "3", "99"),
                    group("officers", "77", kind="function"),
                ]
            },
            "group_empty",
        ),
        (
            {"groups": [group("ag1", "1"), group("ag2", "2", "3", "99"), group("officers", kind="function")]},
            "group_empty",
        ),
        ({"at": datetime(2020, 1, 1, tzinfo=UTC), "groups": [group("ag1", "1", "2")]}, "older"),
        ({"at": datetime.now(UTC) + timedelta(days=2), "groups": [group("ag1", "1", "2")]}, "future"),
        ({"groups": [group("ag1", "1")], "schemas": {"groups": "groups-snapshot/2"}}, "other_version"),
        ({"contacts": [{"external_id": "1", "email": "not-an-address"}]}, "invalid"),
        ({"contacts": [{"external_id": "1", "email": "p1@example.org"}]}, "shrinks"),
    ],
)
async def test_a_broken_or_short_file_changes_nothing(station, db, tmp_path, content, why):
    groups, mails = await _groups(db), await people.emails(db)
    publish(tmp_path, **content)
    detail = await files.run(db)
    (bad,) = [d for d in detail.values() if d["code"]]
    assert bad["code"] == why
    if why == "shrinks":
        assert bad["numbers"] == {"lost": 2, "before": 3}
    assert "not-an-address" not in json.dumps(detail)
    assert await _groups(db) == groups and await people.emails(db) == mails
    door = await db.get_one(DoorState, "people", populate_existing=True)
    assert door.last_error == bad["reason"] and door.last_success


async def test_a_group_without_members_waits_for_an_admin_and_is_named(station, db, tmp_path):
    before = await _groups(db)
    officers = {**group("officers", kind="function"), "name": "Offiziere"}
    publish(tmp_path, groups=[{**group("ag1"), "name": "Gruppe 1"}, group("ag2", "2", "3", "99"), officers])
    detail = (await files.run(db))["groups"]
    assert detail["state"] == "held" and (detail["code"], detail["group"]) == ("group_empty", "Gruppe ag1")
    assert await _groups(db) == before
    detail = await read_files(db, release=True)
    assert detail["groups"]["state"] == "applied"
    assert (await _groups(db))["ag1"] == set()


async def test_a_file_of_another_publisher_does_not_empty_the_groups(station, db, tmp_path):
    before = await _groups(db)
    publish(
        tmp_path, groups=[group("ag1", "1", "2"), group("ag2", "2", "3", "99"), group("officers", "3", kind="function")]
    )
    doc = json.loads((tmp_path / "groups.json").read_text())
    publish(tmp_path, groups=json.dumps({**doc, "provider": "anderswo"}).encode())
    assert (await files.run(db))["groups"]["state"] == "held"
    assert await _groups(db) == before


@pytest.mark.parametrize(
    ("target", "taken"),
    [
        ("https://data.example.org/station/v2/groups.json", True),
        ("https://evil.example.org/station/groups.json", False),
        ("http://data.example.org/station/groups.json", False),
        ("https://data.example.org/other/groups.json", False),
        ("https://data.example.org/station/%2e%2e/other/groups.json", False),
        ("https://data.example.org/station-old/groups.json", False),
    ],
)
async def test_a_station_file_never_redirects_out_of_its_folder(client, db, tmp_path, monkeypatch, target, taken):
    await person(db, "Muster Anna", "1")
    publish(tmp_path, groups=[group("ag1", "1")])
    got: list[str] = []

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        got.append(str(request.url))
        if request.url.path == "/station/groups.json" and len(got) == 2:
            return httpx.Response(302, headers={"location": target}, request=request)
        name = request.url.path.rsplit("/", 1)[1]
        return httpx.Response(200, content=(tmp_path / name).read_bytes(), request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    configure(monkeypatch, station_index_url="https://data.example.org/station/index.json")
    state = (await files.run(db))["groups"]["state"]
    assert (state == "applied", len(got)) == ((True, 3) if taken else (False, 2))


async def test_the_reader_takes_an_exporters_files_as_they_are(client, db, tmp_path, monkeypatch):
    """The fixtures have an old ``generated_at``, groups without codes or a short name, and a member
    without an address."""
    crew = {str(n): await person(db, f"Muster {n}", str(n)) for n in range(1, 10)}
    content = {k: (FIXTURES / f"{k}.json").read_bytes() for k in ("groups", "contacts")}
    configure(monkeypatch, station_index_url=publish(tmp_path, **content))
    states = await files.run(db)
    assert [states[k]["state"] for k in content] == ["applied", "applied"]
    groups = {g.key: g for g in await people.groups(db)}
    assert groups["group-1"].codes == ["code-1"] and groups["group-3"].codes == []
    assert groups["group-1"].short == "Gr. 1" and groups["drivers"].short is None
    assert groups["officers"].officers and groups["officers"].members == {crew["1"].id}
    mails = await people.emails(db)
    assert mails[crew["1"].id] == "Person1@example.org" and crew["8"].id not in mails


async def test_a_partial_or_miscounted_file_is_refused(station, db, tmp_path):
    before = await _groups(db)
    for change in ({"complete": False}, {"count": 7}):
        publish(tmp_path, groups=[group("ag1", "1", "2")])
        doc = json.loads((tmp_path / "groups.json").read_text())
        publish(tmp_path, groups=json.dumps({**doc, **change}).encode())
        assert (await files.run(db))["groups"]["state"] == "refused"
    assert await _groups(db) == before


async def test_one_bad_file_does_not_stop_the_other_and_a_person_releases_a_held_one(station, db, tmp_path):
    client = await admin_browser(db)
    publish(
        tmp_path,
        groups=[group("ag1", "1")],
        contacts=[{"external_id": e, "email": f"new{e}@example.org"} for e in ("1", "2", "3")],
    )
    seen = (await client.post("/api/admin/sync", json={})).json()["files"]
    assert (seen["groups"]["state"], seen["contacts"]["state"]) == ("held", "applied")
    held = seen["groups"]["sha256"]
    # an admin releases the file they looked at, not a newer one and not another kind
    for release in ({"kind": "contacts", "sha256": held}, {"kind": "groups", "sha256": "0" * 64}):
        r = (await client.post("/api/admin/sync", json={"release": release})).json()
        assert r["files"]["groups"]["state"] == "held"
    publish(tmp_path, groups=[group("ag1", "1")], contacts=[{"external_id": "1", "email": "p1@example.org"}])
    held = (await client.post("/api/admin/sync", json={})).json()["files"]["groups"]["sha256"]
    r = (await client.post("/api/admin/sync", json={"release": {"kind": "groups", "sha256": held}})).json()
    assert r["files"]["groups"]["state"] == "applied"
    assert r["files"]["contacts"]["state"] == "held"
    assert await _groups(db) == {"ag1": {station["anna"].id}}
    assert len(await people.emails(db)) == 3


async def _new_ids(db, crew, **ids: str) -> None:
    for name, external_id in ids.items():
        row = (
            await db.execute(
                select(Identity).where(
                    Identity.person_id == crew[name].id,
                    Identity.provider == PROVIDER,
                )
            )
        ).scalar_one()
        row.external_id = external_id
    await db.commit()


async def test_other_ids_on_the_roster_take_nobody_out_of_a_group(station, db):
    """Also not when the person's old id is somebody else's by then."""
    client = await admin_browser(db)
    before = await _groups(db)
    await _new_ids(db, station, beat="502")
    await _new_ids(db, station, cleo="2")
    await files.complete(db)
    await db.commit()
    assert await _groups(db) == before
    assert (await people.emails(db))[station["beat"].id] == "p2@example.org"
    state = (await client.get("/api/admin/overview")).json()["people"]
    assert state["roster"]["groups"] == {"changed": 2, "unknown": 1}
    r = (await client.post("/api/admin/sync", json={})).json()
    assert r["files"]["groups"]["state"] == "unchanged" and "other ids" in r["last_error"]
    # only who left the roster falls out
    station["beat"].is_active = False
    await db.commit()
    assert await _groups(db) == {k: v - {station["beat"].id} for k, v in before.items()}


async def test_a_new_file_during_a_half_import_keeps_everybody(station, db, tmp_path):
    before = await _groups(db)
    await _new_ids(db, station, beat="502")
    groups = [group("ag1", "1", "2"), group("ag2", "2", "3"), group("officers", "3", kind="function")]
    publish(tmp_path, groups=groups)
    assert (await files.run(db))["groups"]["state"] == "applied"
    assert await _groups(db) == before
    # and the file with the new ids is the same people
    groups = [group("ag1", "1", "502"), group("ag2", "502", "3"), group("officers", "3", kind="function")]
    publish(tmp_path, groups=groups)
    assert (await files.run(db))["groups"]["state"] == "applied"
    assert await _groups(db) == before
    assert (await files.compare_with_roster(db))["groups"].changed == 0


# --- phones -----------------------------------------------------------------------------------


async def test_a_phone_says_whether_it_rings_and_hides_its_secrets(station, db):
    member = await sign_in(db, station["anna"])
    r = await member.put("/api/crew/devices/phone-0001", json=device())
    assert r.status_code == 200 and r.json()["rings"] is True
    mute = {**GOOD_CHECKS, "loud": False}
    assert (await member.put("/api/crew/devices/phone-0001", json=device(checks=mute))).json()["rings"] is False
    assert (await member.put("/api/crew/devices/phone-0002", json=device(push_token=None))).json()["rings"] is False
    assert (await member.put("/api/crew/devices/phone-0001", json=device(push_token="secret-token"))).status_code == 200
    me = await member.get("/api/crew/me")
    assert len(me.json()["devices"]) == 2
    assert "secret-token" not in me.text and PAYLOAD_KEY not in me.text


@pytest.mark.parametrize("key", ["", "AAAA", "not base64!", PAYLOAD_KEY + "AAAA"])
async def test_a_payload_key_is_32_bytes(station, db, key):
    member = await sign_in(db, station["anna"])
    r = await member.put("/api/crew/devices/phone-0001", json=device(payload_key=key))
    assert r.status_code == 422


async def test_another_member_cannot_take_a_phone_by_its_id(station, db):
    anna = await sign_in(db, station["anna"])
    beat = await sign_in(db, station["beat"])
    mine = device()
    await anna.put("/api/crew/devices/phone-0001", json=mine)
    assert (await beat.put("/api/crew/devices/phone-0001", json=device())).status_code == 409
    assert (await beat.put("/api/crew/devices/phone-0001", json=device(push_token=None))).status_code == 409
    # the phone itself, handed on: it holds the token
    assert (await beat.put("/api/crew/devices/phone-0001", json=mine)).status_code == 200
    assert (await anna.get("/api/crew/me")).json()["devices"] == []


async def test_a_phone_without_a_token_cannot_be_taken_either(station, db):
    anna, beat = await sign_in(db, station["anna"]), await sign_in(db, station["beat"])
    mute = device(push_token=None)
    assert (await anna.put("/api/crew/devices/phone-0001", json=mute)).status_code == 200
    assert (await beat.put("/api/crew/devices/phone-0001", json=mute)).status_code == 409
    assert (await anna.put("/api/crew/devices/phone-0001", json=device())).status_code == 200


async def test_the_tenth_phone_can_still_be_installed_again(station, db):
    member = await sign_in(db, station["anna"])
    phones = [device() for _ in range(10)]
    for n, body in enumerate(phones):
        assert (await member.put(f"/api/crew/devices/phone-000{n}", json=body)).status_code == 200
    assert (await member.put("/api/crew/devices/phone-new1", json=device())).status_code == 409
    assert (await member.put("/api/crew/devices/phone-new1", json=phones[0])).status_code == 200


async def test_a_new_install_replaces_the_old_entry_of_the_same_token(station, db):
    member = await sign_in(db, station["anna"])
    mine = device()
    await member.put("/api/crew/devices/phone-0001", json=mine)
    await member.put("/api/crew/devices/phone-0002", json=mine)
    assert [d["id"] for d in (await member.get("/api/crew/me")).json()["devices"]] == ["phone-0002"]


async def test_a_lost_phone_can_be_told_from_the_new_one(station, db):
    client, member = await admin_browser(db), await sign_in(db, station["anna"])
    # characters that a database or a page cannot show, and too much of it, do not keep the phone from ringing
    for name, model in (("phone-0001", "Muster\u0000 Phone 5\n"), ("phone-0002", "x" * 200), ("phone-0003", None)):
        r = await member.put(f"/api/crew/devices/{name}", json=device(model=model))
        assert r.status_code == 200
    row = next(m for m in (await client.get("/api/admin/people")).json() if m["name"] == "Muster Anna")
    for phones in (row["devices"], (await member.get("/api/crew/me")).json()["devices"]):
        assert [d["model"] for d in phones] == ["Muster Phone 5", "x" * 60, None]
        assert all(d["created_at"] and d["state"] == "ready" for d in phones)


async def test_a_phone_handed_on_does_not_stay_muted(station, db):
    anna, beat = await sign_in(db, station["anna"]), await sign_in(db, station["beat"])
    mine = device()
    assert (await anna.put("/api/crew/devices/phone-0001", json={**mine, "muted": True})).json()["muted"] is True
    assert (await beat.put("/api/crew/devices/phone-0001", json=mine)).json()["muted"] is False


async def test_switched_off_ends_by_the_servers_clock(station, db):
    """Nobody has to open the phone for it. An app cannot ask for more than two weeks."""
    member, mine, now = await sign_in(db, station["anna"]), device(), datetime.now(UTC)
    anna = str(station["anna"].id)
    station["anna"].rings = True
    await db.commit()

    async def off(until: datetime | None) -> Device:
        body = {**mine, "muted": True, "muted_until": until and until.isoformat()}
        assert (await member.put("/api/crew/devices/phone-0001", json=body)).status_code == 200
        db.expire_all()
        return await db.get(Device, "phone-0001")

    async def rings() -> bool:
        directory = await ringing.ThisStation().directory(db)
        return [d.device_id for d in directory.devices] == ["phone-0001"] and directory.rings(anna)

    assert (await off(now + timedelta(hours=2))).off
    assert not await rings()
    assert not (await off(now - timedelta(seconds=1))).off
    assert await rings()
    assert (await member.get("/api/crew/me")).json()["devices"][0]["muted"] is False
    longest = (await off(now + timedelta(days=90))).muted_until
    assert longest is not None and longest - now < timedelta(days=14, minutes=5)
    assert (await off(None)).off, "an app that knows no end"
    await member.put("/api/crew/devices/phone-0001", json={**mine, "muted": False})
    assert await rings()


async def test_a_silence_that_ends_while_the_directory_loads_counts_as_one_thing(station, db, monkeypatch):
    """The phone gets no push in that moment, so nobody may count on it: else a group that no one hears would not ring everybody."""
    member, mine = await sign_in(db, station["anna"]), device()
    anna = str(station["anna"].id)
    station["anna"].rings = True
    await db.commit()
    deaf = {**mine, "checks": {**mine["checks"], "notifications": False}}
    await member.put("/api/crew/devices/phone-0001", json=deaf)
    until = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    second = {**mine, "push_token": "token-second", "muted": True, "muted_until": until}
    assert (await member.put("/api/crew/devices/phone-0002", json=second)).status_code == 200
    db.expire_all()
    groups = people.groups

    async def ends_meanwhile(session):
        (await session.get(Device, "phone-0002")).muted_until = datetime.now(UTC) - timedelta(seconds=1)
        return await groups(session)

    monkeypatch.setattr(ringing.people, "groups", ends_meanwhile)
    directory = await ringing.ThisStation().directory(db)
    assert [d.device_id for d in directory.devices] == ["phone-0001"]
    assert not directory.would_ring([anna])


async def test_one_rule_says_which_phone_rings(station, db):
    """An iPhone needs no critical alerts for it, an Android phone also its battery. Both pages get the same word."""
    client = await admin_browser(db)
    member = await sign_in(db, station["anna"])
    old = datetime.now(UTC) - timedelta(days=31)
    phones = {
        "phone-0001": (device(platform="ios", checks={**GOOD_CHECKS, "loud": False}), True, "shown_only"),
        "phone-0002": (device(platform="ios"), True, "ready"),
        "phone-0003": (device(platform="ios", checks={**GOOD_CHECKS, "notifications": False}), False, "silent"),
        "phone-0004": (device(build=7, proto=2), True, "ready"),
        "phone-0005": (device(checks={**GOOD_CHECKS, "battery": False}), False, "silent"),
        "phone-0006": (device(checks={**GOOD_CHECKS, "loud": None}), False, "unknown"),
        "phone-0007": (device(push_token=None), False, "silent"),
        "phone-0008": (device(), True, "unknown"),
    }
    for name, (body, _rings, _state) in phones.items():
        assert (await member.put(f"/api/crew/devices/{name}", json=body)).status_code == 200
    quiet = await db.get_one(Device, "phone-0008")
    quiet.last_seen_at = quiet.watched_since = old
    await db.commit()
    row = next(m for m in (await client.get("/api/admin/people")).json() if m["name"] == "Muster Anna")
    assert row["phone_state"] == "ready"
    for seen in (row["devices"], (await member.get("/api/crew/me")).json()["devices"]):
        assert {d["id"]: (d["rings"], d["state"]) for d in seen} == {n: p[1:] for n, p in phones.items()}
        assert next((d["build"], d["proto"]) for d in seen if d["id"] == "phone-0004") == (7, 2)


async def test_a_group_of_iphones_alone_does_not_ring_everybody(google, village, client, db):
    for name in ("anna", "beat"):
        phone = await db.get_one(Device, f"phone-{name}")
        phone.platform, phone.checks = "ios", {**GOOD_CHECKS, "loud": False}
    await db.commit()
    await client.put("/api/intake/alarms/A-1", json=fire(), headers=bearer(SOURCE_KEY))
    await google.settled()
    assert {name for name, _kind in google.took()} == {"anna", "beat"}


# --- the admin page -----------------------------------------------------------------------------


async def test_the_list_says_who_has_a_phone_that_rings(station, db):
    client = await admin_browser(db)
    member = await sign_in(db, station["anna"])
    await member.put("/api/crew/devices/phone-0001", json=device())
    rows = {r["name"]: r for r in (await client.get("/api/admin/people")).json()}
    anna, beat = rows["Muster Anna"], rows["Muster Beat"]
    assert anna["phone_ready"] and anna["last_contact_at"] and anna["groups"] == ["ag1"]
    assert anna["rings"] is False  # nobody is on the pilot list until a person puts them there
    assert not beat["phone_ready"] and beat["last_contact_at"] is None and beat["has_email"]


async def test_inviting_everybody_skips_who_has_a_phone(station, db):
    client = await admin_browser(db)
    member = await sign_in(db, station["anna"])
    await member.put("/api/crew/devices/phone-0001", json=device())
    made = (await client.post("/api/admin/invites", json=invitation())).json()
    assert [(m["name"], m["mail"]) for m in made] == [("Muster Beat", "off"), ("Muster Cleo", "off")]
    assert all(m["url"] for m in made)
    beat, op = str(station["beat"].id), str(uuid.uuid4())
    for body in (
        {"operation_id": op},
        {"operation_id": op, "person_id": beat, "all_without_phone": True},
        {"person_id": beat},
        {"operation_id": op, "all_without_phone": True, "replaces": op},
    ):
        assert (await client.post("/api/admin/invites", json=body)).status_code == 422
    assert len((await db.execute(select(PhoneSession.id))).all()) == 2  # and the admin


async def _click(client, body: dict) -> dict:
    r = await client.post("/api/admin/invites", json=body)
    assert r.status_code == 200, r.text
    (made,) = r.json()
    return made


def _target(who) -> dict:
    return {"person_id": str(who.id)}


async def _opens(who, made: dict) -> int:
    return (await who.post("/api/crew/session", json={"invite": made["url"].partition("#")[2]})).status_code


async def test_the_same_click_again_gives_the_same_link(db, station):
    client = await admin_browser(db)
    click = invitation(station["anna"])
    first, again = await _click(client, click), await _click(client, click)
    assert first == again and first["state"] == "new"
    assert await _opens(browser(), first) == 204
    # the answer was lost and the member was quicker: no second link
    late = await _click(client, click)
    assert (late["invite_id"], late["state"], late["url"]) == (first["invite_id"], "used", None)
    # and the admin ended the phone: still no new link
    assert (await client.delete(f"/api/admin/people/{station['anna'].id}/phones")).status_code == 204
    gone = await _click(client, click)
    assert (gone["invite_id"], gone["state"], gone["url"], gone["mail"]) == (first["invite_id"], "ended", None, None)
    assert (await client.post("/api/admin/invites", json={**click, **_target(station["beat"])})).status_code == 409
    # a later click is for another phone
    assert (await _click(client, invitation(station["anna"])))["invite_id"] != first["invite_id"]


async def test_a_second_admin_gets_the_open_link(station, db):
    client = await admin_browser(db)
    first, second = await asyncio.gather(*(_click(client, invitation(station["anna"])) for _ in range(2)))
    assert first["url"] == second["url"] and {first["state"], second["state"]} == {"new", "open"}
    assert await _opens(browser(), first) == 204


async def test_a_new_link_is_asked_for_by_name(db, station):
    client = await admin_browser(db)
    old_click = invitation(station["anna"])
    first = await _click(client, old_click)
    click = invitation(station["anna"], replaces=first["invite_id"])
    new = await _click(client, click)
    assert new["state"] == "new" and new["url"] != first["url"]
    assert await _click(client, click) == new
    # the other admin asked at the same moment: the first one's new link stays
    other = await _click(client, invitation(station["anna"], replaces=first["invite_id"]))
    assert (other["url"], other["state"]) == (new["url"], "open")
    assert await _opens(browser(), first) == 401
    # a late repeat of the click whose link was replaced does not hand out the new one
    late = await _click(client, old_click)
    assert (late["invite_id"], late["state"], late["url"]) == (first["invite_id"], "ended", None)
    assert await _opens(browser(), new) == 204


async def test_a_click_for_everybody_stays_with_the_same_people(station, db):
    client = await admin_browser(db)
    everybody = invitation()
    first = (await client.post("/api/admin/invites", json=everybody)).json()
    assert len(first) == 3
    await person(db, "Muster Dora", "4")
    beat = next(m for m in first if m["name"] == "Muster Beat")
    assert await _opens(browser(), beat) == 204
    again = (await client.post("/api/admin/invites", json=everybody)).json()
    assert [(m["name"], m["state"]) for m in again] == [
        ("Muster Anna", "new"),
        ("Muster Beat", "used"),
        ("Muster Cleo", "new"),
    ]
    assert [m["url"] for m in again if m["url"]] == [m["url"] for m in first if m is not beat]


async def test_a_link_from_before_a_new_server_key_is_replaced(station, db):
    """The server can no longer show it."""
    client = await admin_browser(db)
    first = await _click(client, invitation(station["anna"]))
    row = (await db.execute(select(Invite))).scalar_one()
    row.token_hash = hash_secret("made under another key")
    await db.commit()
    again = await _click(client, invitation(station["anna"]))
    assert again["invite_id"] != first["invite_id"] and await _opens(browser(), again) == 204


# --- the station's mail service ---------------------------------------------------------------


@pytest.fixture
async def mail_service(station, db, monkeypatch):
    """The station's mail service, as answers from memory: ``answers[address]``, otherwise 202."""

    class Service:
        answers: dict[str, list[httpx.Response | Exception]]
        got: list[httpx.Request]

    Service.answers, Service.got = {}, []

    async def _handle(request: httpx.Request) -> httpx.Response:
        Service.got.append(request)
        body = json.loads(request.content)
        # The link is stored before the mail goes out: a quick tap must find it.
        async with sessions() as other:
            secret = body["link"].partition("#")[2]
            assert await other.scalar(select(Invite.id).where(Invite.token_hash == hash_secret(secret)))
        answer = (Service.answers.get(body["to"]) or [httpx.Response(202)]).pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    real = httpx.AsyncClient
    monkeypatch.setattr(mail.httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(_handle)))
    configure(monkeypatch, mail_url="https://mail.example.org/invitation", mail_key=MAIL_KEY)
    return Service


async def test_each_invitation_goes_to_the_mail_service(station, db, mail_service):
    await person(db, "Muster Dora", "4")  # no address
    client = await admin_browser(db)
    mail_service.answers = {
        "p2@example.org": [httpx.ReadTimeout("slow"), httpx.Response(200)],
        "p3@example.org": [httpx.Response(503), httpx.Response(503)],
    }
    made = {m["name"]: m for m in (await client.post("/api/admin/invites", json=invitation())).json()}
    assert {n: m["mail"] for n, m in made.items()} == {
        "Muster Anna": "sent",
        "Muster Beat": "sent",
        "Muster Cleo": "not_sent",
        "Muster Dora": "no_address",
    }
    assert all(m["url"].startswith("https://alarm.example.org/crew#") for m in made.values())

    bodies = [json.loads(r.content) for r in mail_service.got]
    assert {r.headers["authorization"] for r in mail_service.got} == {f"Bearer {MAIL_KEY}"}
    (anna,) = [b for b in bodies if b["to"] == "p1@example.org"]
    assert anna == {
        "purpose": "invitation",
        "external_ref": anna["external_ref"],
        "to": "p1@example.org",
        "name": "Muster Anna",
        "link": made["Muster Anna"]["url"],
        "expires_at": anna["expires_at"],
    }
    assert datetime.fromisoformat(anna["expires_at"]) > datetime.now(UTC) + timedelta(days=13)
    # A second try is the same mail, another person is another one.
    first, second = [b for b in bodies if b["to"] == "p2@example.org"]
    assert first == second
    assert len({b["external_ref"] for b in bodies}) == 3
    assert not any(b["external_ref"] in b["link"] for b in bodies)


async def test_the_same_invitation_is_the_same_mail(db, station, mail_service):
    client = await admin_browser(db)
    click = invitation(station["anna"])
    for body in (click, click, invitation(station["anna"])):
        assert (await _click(client, body))["mail"] == "sent"
    refs = [json.loads(r.content)["external_ref"] for r in mail_service.got]
    assert len(refs) == 3 and len(set(refs)) == 1


async def _in_background() -> None:
    for task in list(mail._later):
        await task


async def test_a_member_with_a_new_phone_gets_a_link_by_mail(client, db, station, mail_service, caplog):
    old = await sign_in(db, station["anna"])
    (await db.scalar(select(Invite))).created_at = datetime.now(UTC) - timedelta(minutes=11)
    await db.commit()
    wishes = ("P1@example.org ", "nobody@example.org")
    answers = [await client.post("/api/crew/invites/mail", json={"email": e}) for e in wishes]
    # the same answer, and nothing of the work is done before it
    assert [(r.status_code, r.text) for r in answers] == [(202, "null")] * 2 and mail_service.got == []
    await _in_background()
    (sent,) = [json.loads(r.content) for r in mail_service.got]
    # to the address of the file, not as it was typed
    assert (sent["purpose"], sent["to"], sent["name"]) == ("invitation", "p1@example.org", "Muster Anna")
    assert await _opens(browser(), {"url": sent["link"]}) == 204
    # used already, and the old phone goes on
    assert await _opens(browser(), {"url": sent["link"]}) == 401
    assert (await old.get("/api/crew/me")).status_code == 200
    assert "example.org" not in caplog.text


async def test_asking_for_a_link_again_sends_few_mails_and_ends_no_link(client, db, station, mail_service):
    given = await _click(await admin_browser(db), invitation(station["anna"]))

    async def ask(times: int = 1) -> list[str]:
        mail_service.got.clear()
        for _ in range(times):
            assert (await client.post("/api/crew/invites/mail", json={"email": "p1@example.org"})).status_code == 202
        await _in_background()
        return [json.loads(r.content)["link"] for r in mail_service.got]

    async def later(**time: float) -> None:
        await db.execute(update(Invite).values(created_at=Invite.created_at - timedelta(**time)))
        await db.commit()

    assert await ask(3) == []  # the mail of the admin is on its way
    links = []
    for _ in range(4):
        await later(minutes=11)
        links += await ask(2)
    await later(minutes=11)
    assert len(set(links)) == len(links) == 4 and await ask() == []  # five in a day
    await later(days=1)
    assert len(await ask()) == 1
    # the first one still works, and ends the others
    assert await _opens(browser(), given) == 204
    assert [await _opens(browser(), {"url": u}) for u in links] == [401] * 4


async def test_who_left_gets_no_link_by_mail(client, db, station, mail_service):
    station["anna"].is_active = False
    await db.commit()
    await client.post("/api/crew/invites/mail", json={"email": "p1@example.org"})
    await _in_background()
    assert mail_service.got == []


async def test_inviting_again_is_a_new_link_and_a_new_mail(db, station, mail_service):
    client = await admin_browser(db)
    first = await _click(client, invitation(station["anna"]))
    (await db.scalar(select(Invite))).created_at = datetime.now(UTC) - timedelta(minutes=2)
    await db.commit()
    again = await _click(client, invitation(station["anna"]))
    assert (again["state"], again["mail"]) == ("new", "sent") and again["url"] != first["url"]
    assert len({json.loads(r.content)["external_ref"] for r in mail_service.got}) == 2
    assert await _opens(browser(), first) == 401
    # everybody without a phone: not who has an open link
    made = (await client.post("/api/admin/invites", json=invitation())).json()
    assert [m["name"] for m in made] == ["Muster Beat", "Muster Cleo"]


async def test_a_refused_mail_names_no_address_and_no_link(db, station, mail_service, caplog):
    client = await admin_browser(db)
    evil = httpx.Response(302, headers={"location": "https://evil.example.org"})
    for answer, tries in (
        ([evil], 1),
        ([httpx.Response(422, text="p1@example.org is unknown")], 1),
        ([httpx.ConnectError("p1@example.org")] * 2, 2),
    ):
        mail_service.got.clear()
        mail_service.answers = {"p1@example.org": answer}
        r = await client.post("/api/admin/invites", json=invitation(station["anna"]))
        (made,) = r.json()
        assert r.status_code == 200 and made["mail"] == "not_sent"
        assert [q.url.host for q in mail_service.got] == ["mail.example.org"] * tries
        assert made["url"].partition("#")[2] not in caplog.text
    assert "HTTP 422" in caplog.text and "ConnectError" in caplog.text
    assert "@example.org" not in caplog.text and MAIL_KEY not in caplog.text


async def test_a_slow_mail_service_does_not_hold_the_admin(db, station, monkeypatch, mail_service):
    async def _hang(*_: object) -> bool:
        await asyncio.Event().wait()
        return True

    monkeypatch.setattr(mail, "_send", _hang)
    monkeypatch.setattr(mail, "TOTAL_S", 0.05)
    client = await admin_browser(db)
    made = (await client.post("/api/admin/invites", json=invitation())).json()
    assert [m["mail"] for m in made] == ["not_sent"] * 3 and all(m["url"] for m in made)


async def test_an_admin_ends_a_lost_phone_or_all_of_them(station, db):
    lost, kept = await sign_in(db, station["anna"]), await sign_in(db, station["anna"])
    beat = await sign_in(db, station["beat"])
    for n, who in enumerate((lost, kept, beat)):
        assert (await who.put(f"/api/crew/devices/phone-000{n}", json=device())).status_code == 200
    client = await admin_browser(db)
    link = await _click(client, invitation(station["anna"]))
    path = f"/api/admin/people/{station['anna'].id}/phones"
    assert (await client.delete(f"{path}/phone-0002")).status_code == 404  # somebody else's
    assert (await client.delete(f"{path}/phone-0000")).status_code == 204
    assert (await lost.get("/api/crew/me")).status_code == 401
    assert (await kept.get("/api/crew/me")).status_code == 200
    assert await _opens(lost, link) == 401
    # a browser that is signed in without a phone goes too
    page = await sign_in(db, station["anna"])
    assert (await client.delete(path)).status_code == 204
    assert [(await who.get("/api/crew/me")).status_code for who in (kept, page, beat)] == [401, 401, 200]


async def test_a_member_ends_one_of_their_own_phones(station, db):
    lost, kept, beat = [await sign_in(db, station[n]) for n in ("anna", "anna", "beat")]
    for n, who in enumerate((lost, kept, beat)):
        await who.put(f"/api/crew/devices/phone-000{n}", json=device())
    assert (await kept.delete("/api/crew/devices/phone-0002")).status_code == 404
    assert (await kept.delete("/api/crew/devices/phone-0000")).status_code == 204
    assert (await lost.get("/api/crew/me")).json()["detail"]["code"] == "signed_out"
    assert [d["id"] for d in (await kept.get("/api/crew/me")).json()["devices"]] == ["phone-0001"]
    assert (await beat.get("/api/crew/me")).status_code == 200


async def test_ending_one_phone_leaves_another_of_the_same_sign_in(station, db):
    member = await sign_in(db, station["anna"])
    for n in (1, 2):
        await member.put(f"/api/crew/devices/phone-000{n}", json=device())
    assert (await member.delete("/api/crew/devices/phone-0001")).status_code == 204
    assert [d["id"] for d in (await member.get("/api/crew/me")).json()["devices"]] == ["phone-0002"]
    assert (await member.delete("/api/crew/devices/phone-0002")).status_code == 204
    assert (await member.get("/api/crew/me")).json()["detail"]["code"] == "signed_out"


async def test_a_word_that_was_under_way_does_not_outlive_who_leaves(station, db):
    anna = station["anna"]
    await sign_in(db, anna)
    member = Member(person=anna, session=await db.scalar(select(PhoneSession)))
    anna.is_active = False
    await db.commit()
    now = datetime.now(UTC)
    say = StatusIn(available=False, source="manual", at=now)
    away = AbsenceIn.model_validate({"from": now, "to": now + timedelta(days=1)})
    for word in (availability.put(db, member, say), availability.add_absence(db, member, away)):
        with pytest.raises(Refusal):
            await word
    assert not await db.scalar(select(Absence)) and not await db.scalar(select(Status))


async def test_an_admin_sees_and_ends_a_browser(station, db):
    client = await admin_browser(db)
    phone, page = await sign_in(db, station["anna"]), await sign_in(db, station["anna"])
    await phone.put("/api/crew/devices/phone-0001", json=device())

    async def seen() -> tuple[int, list]:
        row = next(m for m in (await client.get("/api/admin/people")).json() if m["name"] == "Muster Anna")
        return len(row["devices"]), row["browsers"]

    phones, (one,) = await seen()
    path = f"sessions/{one['session_id']}"
    assert phones == 1 and (await client.delete(f"/api/admin/people/{station['beat'].id}/{path}")).status_code == 404
    assert (await client.delete(f"/api/admin/people/{station['anna'].id}/{path}")).status_code == 204
    assert (await page.get("/api/crew/me")).json()["detail"]["code"] == "signed_out"
    assert (await phone.get("/api/crew/me")).status_code == 200 and await seen() == (1, [])


async def test_a_call_without_a_token_keeps_the_one_that_works(station, db):
    member = await sign_in(db, station["anna"])
    mine = device()
    await member.put("/api/crew/devices/phone-0001", json=mine)
    without = {k: v for k, v in mine.items() if k != "push_token"}
    for body in ({**mine, "push_token": None}, without):
        assert (await member.put("/api/crew/devices/phone-0001", json=body)).json()["rings"] is True
    # a refused one does not come back
    await devices.forget_token(db, "phone-0001", "an-older-one")
    await db.commit()
    assert (await member.put("/api/crew/devices/phone-0001", json=without)).json()["rings"] is True
    await devices.forget_token(db, "phone-0001", mine["push_token"])
    await db.commit()
    assert (await member.put("/api/crew/devices/phone-0001", json=without)).json()["rings"] is False


async def test_a_member_mutes_a_phone(station, db):
    """The station's list keeps its word; the page says that nothing rings."""
    client = await admin_browser(db)
    anna = station["anna"]
    assert (await client.put(f"/api/admin/people/{anna.id}", json={"rings": True})).status_code == 204
    member, first, second = await sign_in(db, anna), device(), device()

    async def seen(name: str, body: dict, **over) -> tuple:
        assert (await member.put(f"/api/crew/devices/{name}", json={**body, **over})).status_code == 200
        row = next(m for m in (await client.get("/api/admin/people")).json() if m["person_id"] == str(anna.id))
        directory = await ringing.ThisStation().directory(db)
        phones = [d.device_id for d in directory.devices]
        return phones, directory.rings(str(anna.id)), row["rings"], row["phone_ready"], row["muted"]

    await seen("phone-0001", first)
    await seen("phone-0003", device(push_token=None))
    assert await seen("phone-0002", second, muted=True) == (["phone-0001"], True, True, True, False)
    # the phone without a token could not ring anyway
    assert await seen("phone-0001", first, muted=True) == ([], False, True, False, True)
    # an app that says nothing about it changes nothing
    assert await seen("phone-0001", first) == ([], False, True, False, True)
    assert await seen("phone-0001", first, muted=False) == (["phone-0001"], True, True, True, False)


async def test_who_leaves_keeps_nothing_for_a_return_and_goes_after_a_while(station, db):
    anna = station["anna"]
    page, member = await admin_browser(db, anna), await sign_in(db, anna)
    until = datetime.now(UTC) + timedelta(days=9)
    away = {"from": datetime.now(UTC).isoformat(), "to": until.isoformat()}
    assert (await member.post("/api/crew/absences", json=away)).status_code == 201
    anna.is_active = False
    await db.commit()
    assert anna.left_at and anna.admin is False and (await db.scalars(select(Absence))).all() == []
    assert "Muster Anna" in await show("1")
    anna.is_active = True
    await db.commit()
    assert (anna.left_at, anna.admin) == (None, False)
    assert (await page.get("/api/admin/me")).status_code == 401

    for days, there in ((399, 3), (401, 2)):
        anna.is_active = False
        await db.commit()
        anna.left_at = datetime.now(UTC) - timedelta(days=days)
        await db.commit()
        await people.clean_up(db)
        await db.commit()
        assert len((await db.scalars(select(Person.id))).all()) == there


async def test_only_who_left_can_be_forgotten(station, db, monkeypatch):
    member = await sign_in(db, station["anna"])
    await member.put("/api/crew/devices/phone-0001", json=device(push_token="secret-token"))
    told = await show("Muster Anna")
    assert "p1@example.org" in told and "phone-0001" in told
    assert "secret-token" not in told and PAYLOAD_KEY not in told
    with pytest.raises(SystemExit):
        await forget("Muster Anna")
    station["anna"].is_active = False
    await db.commit()
    # back at the very moment
    looked_up = person_command._find

    async def comes_back(*args, **how):
        found = await looked_up(*args, **how)
        station["anna"].is_active = True
        await db.commit()
        return found

    monkeypatch.setattr(person_command, "_find", comes_back)
    with pytest.raises(SystemExit):
        await forget("Muster Anna")
    monkeypatch.setattr(person_command, "_find", looked_up)
    station["anna"].is_active = False
    await db.commit()
    await forget("Muster Anna")
    assert "Muster Anna" not in (await db.scalars(select(Person.display_name))).all()


async def test_a_phone_whose_session_is_over_does_not_ring(station, db):
    member = await sign_in(db, station["anna"])
    await member.put("/api/crew/devices/phone-0001", json=device())
    session = await db.scalar(select(PhoneSession))
    session.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert (await ringing.ThisStation().directory(db)).devices == ()
    client = await admin_browser(db)
    rows = {m["name"]: m for m in (await client.get("/api/admin/people")).json()}
    assert rows["Muster Anna"]["devices"] == [] and rows["Muster Anna"]["phone_ready"] is False
    made = (await client.post("/api/admin/invites", json=invitation())).json()
    assert "Muster Anna" in [m["name"] for m in made]
