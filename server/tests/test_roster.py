"""The station's roster file: who an entry is, and who falls out."""

import pytest
from sqlalchemy import select

from app.models import Identity, Person, PhoneSession
from tests.support import configure, person, publish, read_files, sign_in


def entry(external_id: str, name: str, **over) -> dict:
    return {"external_id": external_id, "display_name": name, **over}


@pytest.fixture
def roster(db, monkeypatch, tmp_path):
    """Publish these entries and read them. Returns the state of the file and the names on the roster."""

    async def read(*entries: dict, release: bool = False) -> tuple[dict, list[str]]:
        configure(monkeypatch, station_index_url=publish(tmp_path, roster=list(entries)))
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
