"""The station's roster file: who an entry is, and who falls out."""

import pytest
from sqlalchemy import select

from app.crew import people
from app.models import Identity, Person, PhoneSession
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


@pytest.mark.parametrize(("what", "stays"), [("same", True), ("new", False), ("left", False)])
async def test_an_admin_decides_who_an_entry_is(roster, db, what, stays):
    await roster(*CREW)
    phone, page = await _phone_of(db, "Muster 10"), await admin_browser(db)
    file = [*CREW[:9], entry("99", "Muster 10")]
    state, _ = await roster(*file)
    (one,) = state["conflicts"]
    word = {"external_id": "99", "what": what}
    if what != "new":
        word["person_id"] = one["people"][0]["person_id"]
    after = (await page.post("/api/admin/sync", json={"decision": word})).json()["files"]["roster"]
    assert (after["state"], after["unclear"], after["conflicts"]) == ("applied", 0, [])
    # asked twice, or by another admin
    assert (await page.post("/api/admin/sync", json={"decision": word})).status_code == 409
    # it holds for the next file too
    state, names = await roster(*file, entry("50", "Muster Neu"))
    assert state["unclear"] == 0 and names.count("Muster 10") == 1 and await _signed_in(phone) is stays
    owner = await db.scalar(
        select(Identity.person_id).where(Identity.provider == PROVIDER, Identity.external_id == "99")
    )
    assert (str(owner) == one["people"][0]["person_id"]) is stays


async def test_who_is_in_conflict_stays_in_their_group_until_it_is_decided(roster, db):
    """The files name them by the new id by then. Their mail address waits: it can be somebody else's."""
    mails = [{"external_id": str(n), "email": f"p{n}@example.org"} for n in range(1, 11)]
    await roster(*CREW, groups=[group("g1", "1", "10")], contacts=mails)
    old = await db.scalar(select(Person).where(Person.display_name == "Muster 10"))
    page = await admin_browser(db)

    async def members() -> set:
        (g1,) = await people.groups(db)
        return set(g1.members)

    before = await members()
    changed = [*mails[:9], {"external_id": "99", "email": "new@example.org"}]
    state, _ = await roster(*CREW[:9], entry("99", "Muster 10"), groups=[group("g1", "1", "99")], contacts=changed)
    assert state["unclear"] == 1 and await members() == before
    assert "new@example.org" not in (await people.emails(db)).values()
    await page.post("/api/admin/sync", json={"decision": {"external_id": "99", "what": "new"}})
    after = await members()
    assert len(after) == 2 and old.id not in after
    assert "new@example.org" in (await people.emails(db)).values()
