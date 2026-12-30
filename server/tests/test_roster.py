"""The station's roster file: who an entry is, and who falls out."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.crew import people
from app.crew.auth import mint_invite
from app.models import Identity, Invite, Person, PhoneSession, Snapshot
from app.station.roster import Decision, RosterSnapshot, plan
from tests.support import PROVIDER, admin_browser, configure, group, person, publish, read_files, sign_in


def entry(external_id: str, name: str, **over) -> dict:
    return {"external_id": external_id, "display_name": name, **over}


@pytest.fixture
def roster(db, monkeypatch, tmp_path):
    """Publish these entries and read them. Returns the state of the file and the names on the roster."""

    async def read(*entries: dict, release: bool = False, **others) -> tuple[dict, list[str]]:
        configure(monkeypatch, station_index_url=publish(tmp_path, roster=list(entries), **others))
        state = (await read_files(db, release=release))["roster"]
        names = await db.scalars(select(Person.display_name).where(Person.is_active.is_(True)).order_by("display_name"))
        return state, list(names)

    return read


CREW = [entry(str(n), f"Muster {n}") for n in range(1, 11)]


async def test_new_people_ring_nobody_until_an_admin_says_so(roster, db):
    state, names = await roster(*CREW, entry("11", "Muster Anna", rank="hptm", active=True))
    assert state["state"] == "applied" and len(names) == 11
    assert not any(await db.scalars(select(Person.rings)))


async def test_an_id_counts_more_than_a_name(roster, db):
    """And a person who came by hand or from another provider is found by the name once."""
    await person(db, "Müller Hans", "x", other="o-1")
    await db.execute(Identity.__table__.delete().where(Identity.external_id == "x"))
    await db.commit()
    await roster(*CREW, entry("20", "Hans Muller", first_name="Hans", last_name="Müller"))
    await roster(*CREW, entry("20", "Müller-Muster Hans"))
    rows = await db.execute(select(Person.display_name).join(Identity).where(Identity.external_id.in_(["20", "o-1"])))
    assert [name for (name,) in rows] == ["Müller-Muster Hans"] * 2


async def test_an_entry_that_fits_two_people_changes_nobody(roster, db):
    for n in ("a", "b"):
        await person(db, "Muster Doppelt", n)
    await db.execute(Identity.__table__.delete())
    await db.commit()
    state, names = await roster(*CREW, entry("20", "Muster Doppelt"))
    assert (state["state"], state["unclear"]) == ("applied", 1) and names.count("Muster Doppelt") == 2


async def test_who_is_not_in_the_file_any_more_is_signed_out(roster, db):
    await roster(*CREW)
    leaves = await db.scalar(select(Person).where(Person.display_name == "Muster 10"))
    phone = await sign_in(db, leaves)
    state, names = await roster(*CREW[:9])
    assert state["state"] == "applied" and "Muster 10" not in names
    assert (await phone.get("/api/crew/me")).status_code == 401
    assert list(await db.scalars(select(PhoneSession.id))) == []
    # back again: the same person, without the old sign-in
    await roster(*CREW)
    assert (await phone.get("/api/crew/me")).status_code == 401
    assert len(list(await db.scalars(select(Person.id)))) == 10


async def test_a_short_roster_waits_for_an_admin(roster):
    await roster(*CREW)
    state, names = await roster(*CREW[:5])
    assert state["state"] == "held" and len(names) == 10
    state, names = await roster(*CREW[:5], release=True)
    assert state["state"] == "applied" and len(names) == 5


async def test_a_field_that_does_not_belong_there_stops_the_file(roster):
    await roster(*CREW)
    state, names = await roster(*CREW, entry("11", "Muster Neu", blood_group="0"))
    assert state["state"] == "refused" and len(names) == 10
    assert "Muster" not in state["reason"]


# --- entries in conflict ----------------------------------------------------------------------


def two(external_id: str, name: str, second: str, **over) -> dict:
    return entry(external_id, name, identities=[{"provider": "other", "external_id": second}], **over)


BOTH = [two(str(n), f"Muster {n}", f"o-{n}") for n in range(1, 11)]


async def _phone_of(db, name: str):
    return await sign_in(db, await db.scalar(select(Person).where(Person.display_name == name)))


async def _signed_in(phone) -> bool:
    return (await phone.get("/api/crew/me")).status_code == 200


async def test_a_new_id_with_the_same_second_one_is_the_same_person(roster, db):
    await roster(*BOTH)
    phone = await _phone_of(db, "Muster 10")
    state, names = await roster(*BOTH[:9], two("99", "Muster 10", "o-10"))
    assert (state["unclear"], len(names)) == (0, 10) and await _signed_in(phone)
    # and it holds without the second id
    state, names = await roster(*BOTH[:9], entry("99", "Muster 10"))
    assert (state["unclear"], len(names)) == (0, 10) and await _signed_in(phone)


@pytest.mark.parametrize(
    ("unclear", "reason"),
    [
        # nothing but the name says that it is Muster 10, whom the file leaves out
        ([entry("99", "Muster 10")], "name"),
        ([entry("99", "Muster 10", active=False)], "name"),
        ([two("10", "Muster 10", "o-10", active=False), entry("99", "Muster 10")], "name"),
        # the ids speak of two people, or of one who has another id
        ([two("10", "Muster 10", "o-77")], "ids"),
        ([two("10", "Muster 10", "o-77", active=False)], "ids"),
        ([two("98", "Muster 10", "o-10", active=False), entry("10", "Muster 10", active=False)], "ids"),
    ],
)
async def test_whom_an_unclear_entry_can_mean_stays_signed_in_and_is_named(roster, db, unclear, reason):
    await roster(*BOTH)
    phone = await _phone_of(db, "Muster 10")
    state, names = await roster(*BOTH[:9], *unclear)
    assert state["state"] == "applied" and names.count("Muster 10") == 1 and await _signed_in(phone)
    (one,) = state["conflicts"]
    assert (one["reason"], [p["name"] for p in one["people"]]) == (reason, ["Muster 10"])


async def test_two_entries_for_one_name_link_nobody(roster, db):
    anna = await person(db, "Muster Anna", "x")
    await db.execute(Identity.__table__.delete())
    await db.commit()
    state, _names = await roster(*CREW, entry("20", "Muster Anna"), entry("21", "Muster Anna"))
    assert state["unclear"] == 2
    assert not await db.scalar(select(Identity).where(Identity.person_id == anna.id))


async def test_somebody_with_the_name_of_who_stays_is_new(roster):
    state, names = await roster(*CREW)
    state, names = await roster(*CREW, entry("99", "Muster 10"))
    assert state["unclear"] == 0 and names.count("Muster 10") == 2


async def _decide(page, what: str, entry_id: str, person_id=None, *, release: bool = False, **over):
    """As the page does it: about the file whose conflicts it shows."""
    seen = (await page.get("/api/admin/overview")).json()["people"]["files"]["roster"]
    word = {"provider": seen["provider"], "sha256": seen["used"], "external_id": entry_id, "what": what, **over}
    if person_id:
        word["person_id"] = str(person_id)
    body = {"decision": word}
    if release:
        body["release"] = {"kind": "roster", "sha256": seen["sha256"]}
    return await page.post("/api/admin/sync", json=body)


async def _named(db, name: str) -> Person:
    return await db.scalar(select(Person).where(Person.display_name == name).execution_options(populate_existing=True))


@pytest.mark.parametrize(("what", "stays"), [("same", True), ("new", False), ("left", False)])
async def test_an_admin_decides_who_an_entry_is(roster, db, what, stays):
    await roster(*CREW)
    phone, page = await _phone_of(db, "Muster 10"), await admin_browser(db)
    file = [*CREW[:9], entry("99", "Muster 10")]
    state, _ = await roster(*file)
    (one,) = state["conflicts"]
    who = None if what == "new" else one["people"][0]["person_id"]
    after = (await _decide(page, what, "99", who)).json()["files"]["roster"]
    assert (after["state"], after["unclear"], after["conflicts"]) == ("applied", 0, [])
    # asked twice, or by another admin
    assert (await _decide(page, what, "99", who)).status_code == 409
    # it holds for the next file too
    state, names = await roster(*file, entry("50", "Muster Neu"))
    assert state["unclear"] == 0 and names.count("Muster 10") == 1 and await _signed_in(phone) is stays
    owner = await db.scalar(
        select(Identity.person_id).where(Identity.provider == PROVIDER, Identity.external_id == "99")
    )
    assert (str(owner) == one["people"][0]["person_id"]) is stays


async def test_a_decision_is_about_the_file_that_the_admin_saw(roster, db, tmp_path):
    await roster(*CREW)
    page, file = await admin_browser(db), [*CREW[:9], entry("99", "Muster 10")]
    await roster(*file)
    for over in ({"sha256": "0" * 64}, {"provider": "elsewhere"}):
        assert (await _decide(page, "new", "99", **over)).status_code == 409
    # a newer one is there, and nobody read it yet
    publish(tmp_path, roster=[*file, entry("50", "Muster Neu")])
    assert (await _decide(page, "new", "99")).status_code == 409
    assert await _named(db, "Muster Neu") is None and (await _named(db, "Muster 10")).is_active


async def test_who_loses_their_id_to_somebody_new_leaves(roster, db):
    await roster(*BOTH)
    page, old = await admin_browser(db), await _named(db, "Muster 10")
    phone = await _phone_of(db, "Muster 10")
    file = [*BOTH[:9], two("10", "Muster Neu", "o-77")]
    await roster(*file)
    assert (await _decide(page, "new", "10")).status_code == 200
    assert not await _signed_in(phone) and (await _named(db, "Muster Neu")).is_active
    await db.refresh(old)
    assert old.is_active is False


async def test_who_leaves_by_a_decision_counts_for_the_guards(roster, db, monkeypatch):
    await roster(*CREW)
    page = await admin_browser(db)
    await roster(*CREW[:9], entry("99", "Muster 10"))
    configure(monkeypatch, station_max_lost_percent=0)
    r = (await _decide(page, "new", "99")).json()["files"]["roster"]
    assert r["state"] == "held" and r["conflicts"] and (await _named(db, "Muster 10")).is_active
    r = (await _decide(page, "new", "99", release=True)).json()["files"]["roster"]
    assert (r["state"], r["conflicts"]) == ("applied", [])


async def test_a_decision_about_the_last_one_leaves_nobody_and_the_plan_says_so(roster, db):
    await roster(two("1", "Muster 1", "o-1"))
    who = await _named(db, "Muster 1")
    await roster(two("1", "Muster 1", "o-2", active=False))
    todo = {"provider": PROVIDER, "sha256": "0" * 64, "external_id": "1", "what": "left", "person_id": who.id}
    file = RosterSnapshot.model_validate(
        {
            "schema": "roster-snapshot/1",
            "generated_at": "2026-01-01T00:00:00Z",
            "provider": PROVIDER,
            "complete": True,
            "count": 1,
            "people": [two("1", "Muster 1", "o-2", active=False)],
        }
    )
    planned = await plan(db, file, Decision.model_validate(todo))
    assert (planned.active_before, planned.active_after, [p.id for p in planned.leaving]) == (1, 0, [who.id])


async def _of_group(db, key: str) -> set[str]:
    ids = next(set(g.members) for g in await people.groups(db) if g.key == key)
    return set(await db.scalars(select(Person.display_name).where(Person.id.in_(ids))))


MAILS = [{"external_id": str(n), "email": f"p{n}@example.org"} for n in range(1, 11)]


async def test_an_open_entry_takes_nothing_and_gives_nothing_new(roster, db):
    """The files name them by the new id by then. It gives no group, no right and no address to anybody."""
    officers = group("officers", "1", kind="function")
    await roster(*CREW, groups=[group("g1", "1", "10"), officers], contacts=MAILS)
    page = await admin_browser(db)
    changed = [*MAILS[:9], {"external_id": "99", "email": "new@example.org"}]
    files = {
        "groups": [group("g1", "1", "99"), group("officers", "1", "99", kind="function")],
        "contacts": changed,
    }
    state, _ = await roster(*CREW[:9], entry("99", "Muster 10"), **files)
    old = (await _named(db, "Muster 10")).id
    for _again in range(2):  # and through one more file
        assert await _of_group(db, "g1") == {"Muster 1", "Muster 10"}
        assert await _of_group(db, "officers") == {"Muster 1"}
        assert (await people.emails(db))[old] == "p10@example.org"
        files["groups"].append(group("g2", "2"))
        state, _ = await roster(*CREW[:9], entry("99", "Muster 10"), **files)
    assert state["unclear"] == 1
    await _decide(page, "new", "99")
    new = await db.scalar(select(Identity.person_id).where(Identity.external_id == "99"))
    assert await _of_group(db, "g1") == {"Muster 1", "Muster 10"}
    assert (await people.emails(db)).get(new) == "new@example.org" and old not in await people.emails(db)
    assert not any("~" in str(row.doc) for row in await db.scalars(select(Snapshot)))


async def test_an_entry_that_fits_two_takes_none_of_them_out_of_an_alarm(roster, db):
    both = [entry("20", "Muster Doppelt"), entry("21", "Muster Doppelt")]
    await roster(*CREW, *both, groups=[group("g1", "1", "20", "21")])
    before = {p.id for p in await db.scalars(select(Person).where(Person.display_name == "Muster Doppelt"))}
    await roster(*CREW, entry("99", "Muster Doppelt"), groups=[group("g1", "1", "99")])
    (g1,) = await people.groups(db)
    assert before < g1.members and len(g1.members) == 3


async def test_an_id_for_somebody_new_brings_no_old_address_and_ends_the_links(roster, db):
    """The contacts file did not change since: its address is of who had the id before."""
    files = {"groups": [group("g1", "1", "10")], "contacts": MAILS}
    at = datetime.now(UTC)
    await roster(*BOTH, at=at, **files)
    page, old = await admin_browser(db), await _named(db, "Muster 10")
    await mint_invite(db, old.id)
    await db.commit()
    crew = [*BOTH[:9], two("10", "Muster Neu", "o-77")]
    await roster(*crew, at=at, **files)
    assert (await _decide(page, "new", "10")).status_code == 200
    new = await _named(db, "Muster Neu")
    assert new.id not in await people.emails(db) and "p10@example.org" not in (await people.emails(db)).values()
    assert (await db.scalars(select(Invite))).all() == []
    # an alarm for the group rings the one whom the id means now
    assert await _of_group(db, "g1") == {"Muster 1", "Muster Neu"}
    files["contacts"] = [*MAILS[:9], {"external_id": "10", "email": "neu@example.org"}]
    await roster(*crew, **files)
    assert (await people.emails(db))[new.id] == "neu@example.org"
