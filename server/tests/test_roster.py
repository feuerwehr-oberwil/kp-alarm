"""The station's roster file: who an entry is, and who falls out."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.crew import agenda, people
from app.crew.auth import mint_invite
from app.models import DoorState, Identity, Invite, Person, PhoneSession
from app.station import files
from app.station.roster import Decision, DecisionError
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
    assert (state["code"], state["unclear"], names) == ("unclear", 1, ["Muster Doppelt"] * 2)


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
    assert state["code"] == "unclear" and names.count("Muster 10") == 1 and await _signed_in(phone)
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


async def _decide(page, what: str, entry_id: str, person_id=None, **over):
    """As the page does it: about the held file whose conflicts it shows."""
    seen = (await page.get("/api/admin/overview")).json()["people"]["files"]["roster"]
    word = {"provider": PROVIDER, "sha256": seen["sha256"] or "0" * 64, "external_id": entry_id, "what": what, **over}
    if person_id:
        word["person_id"] = str(person_id)
    return await page.post("/api/admin/sync", json={"decision": word})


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
    assert state["state"] == "applied" and names.count("Muster 10") == 1 and await _signed_in(phone) is stays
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
    # or none can be read
    (tmp_path / "roster.json").unlink()
    assert (await _decide(page, "new", "99")).status_code == 409
    assert await _named(db, "Muster Neu") is None and (await _named(db, "Muster 10")).is_active


async def test_a_decision_never_leaves_nobody(roster, db):
    await roster(two("1", "Muster 1", "o-1"))
    who = (await _named(db, "Muster 1")).id
    state, _ = await roster(two("1", "Muster 1", "o-2", active=False))
    word = Decision(provider=PROVIDER, sha256=state["sha256"], external_id="1", what="left", person_id=who)
    with pytest.raises(DecisionError, match="nobody_left"):
        await files.run(db, decision=word)
    await db.rollback()
    assert (await _named(db, "Muster 1")).is_active


async def test_who_has_a_new_record_beside_the_closed_one_stays(roster, db):
    await roster(*CREW)
    page, phone = await admin_browser(db), await _phone_of(db, "Muster 10")
    ten = (await _named(db, "Muster 10")).id
    file = [*CREW[:9], entry("10", "Muster 10", active=False), entry("99", "Muster 10")]
    await roster(*file)
    assert (await _decide(page, "same", "99", ten)).json()["files"]["roster"]["state"] == "applied"
    state, names = await roster(*file, entry("50", "Muster Neu"))
    assert state["state"] == "applied" and await _signed_in(phone) and names.count("Muster 10") == 1


def g(*members: str, **more: tuple) -> dict:
    """The groups file: ``g1`` with these, and further ones by key."""
    named = {"g1": members, **more}
    return {"groups": [group(k, *m, kind="function" if k == "officers" else "alarm") for k, m in named.items() if m]}


#: two entries that can both mean Muster 10
PAIR = [*CREW[:9], entry("99", "Muster 10"), entry("98", "Muster 10", active=False)]


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize(
    ("words", "stays"),
    [
        # None: they cannot both be true
        ({"99": "same", "98": "same"}, None),
        ({"99": "same", "98": "left"}, None),
        ({"99": "same", "98": "new"}, True),
        ({"99": "new", "98": "left"}, False),
        ({"99": "left", "98": "same"}, False),
        ({"99": "new", "98": "new"}, False),
    ],
)
async def test_the_order_of_the_decisions_changes_nothing(roster, db, words, stays, turned):
    await roster(*CREW, **g("1", "10"))
    page, phone = await admin_browser(db), await _phone_of(db, "Muster 10")
    ten = (await _named(db, "Muster 10")).id
    await roster(*PAIR, **g("1", "99"))
    (one, first), (other, second) = sorted(words.items(), reverse=turned)
    r = await _decide(page, first, one, None if first == "new" else ten)
    assert r.json()["files"]["roster"]["code"] == "unclear" and await _signed_in(phone)
    r = await _decide(page, second, other, None if second == "new" else ten)
    if stays is None:
        assert r.status_code == 409 and "Diese Person" in r.json()["detail"] and await _signed_in(phone)
        seen = (await page.get("/api/admin/overview")).json()["people"]["files"]["roster"]
        assert seen["unclear"] == 1 and [d["external_id"] for d in seen["pending"]] == [one]
        return
    assert r.json()["files"]["roster"]["state"] == "applied" and await _signed_in(phone) is stays
    (members,) = [x.members for x in await people.groups(db)]
    assert len(members) == 2 and (ten in members) is stays


async def test_nobody_leaves_whom_a_clear_entry_names(roster, db):
    await roster(*BOTH)
    page, ten = await admin_browser(db), (await _named(db, "Muster 10")).id
    await roster(*BOTH[:9], entry("10", "Muster 10"), two("98", "Muster 98", "o-10"))
    for what in ("left", "same"):
        assert (await _decide(page, what, "98", ten)).status_code == 409
    assert (await _decide(page, "new", "98")).json()["files"]["roster"]["state"] == "applied"
    assert (await _named(db, "Muster 10")).is_active and (await _named(db, "Muster 98")).is_active


MAILS = [{"external_id": str(n), "email": f"p{n}@example.org"} for n in range(1, 11)]
OPEN = [*CREW[:9], entry("99", "Muster 10")]
REUSED = [*BOTH[:9], two("10", "Muster Neu", "o-77")]
TWICE = [*OPEN, entry("98", "Muster 10")]
SHORT = [*CREW[:5], entry("99", "Muster 10")]
MORE = entry("50", "Muster 50")
AHEAD = timedelta(minutes=1)
BASE = ({"roster": BOTH, **g("1", "10"), "contacts": MAILS}, None, {"g1": "1 10"})


@pytest.mark.parametrize(
    "steps",
    [
        # What is published, decided («entry what») or released, why a file waits then, and who is in the groups:
        # «10» is Muster 10, «neu» somebody new. While the roster waits, nothing else changes either.
        pytest.param(
            [
                BASE,
                ({"roster": OPEN, **g("1", "99")}, "unclear", {"g1": "1 10"}),
                ("99 same", None, {"g1": "1 10"}),
                ({"roster": OPEN, **g("1")}, None, {"g1": "1"}),
            ],
            id="the same person under a new id",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": [*OPEN, MORE], **g("1", "50")}, "unclear", {"g1": "1 10"}),
                ("99 same", None, {"g1": "1 50"}),
            ],
            id="the groups follow with the last decision, and who is new waits until then",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": OPEN, **g("1")}, "unclear", {"g1": "1 10"}),
                ({"roster": CREW, **g("1")}, None, {"g1": "1"}),
            ],
            id="an open entry that vanishes",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": REUSED, **g("1", "10")}, "unclear", {"g1": "1 10"}),
                ("10 new", None, {"g1": "1 neu"}),
            ],
            id="the id is of somebody new, and the groups file is the same",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": OPEN, **g(g2=("2", "99"))}, "unclear", {"g1": "1 10"}),
                ("release groups", "unclear", {"g1": "1 10"}),
                ("99 same", "group_gone", {"g1": "1 10"}),
                ("release groups", None, {"g2": "2 10"}),
            ],
            id="the guard of the groups comes after the roster",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": SHORT, **g("1")}, "unclear", {"g1": "1 10"}),
                ("release roster", "unclear", {"g1": "1 10"}),
                ("99 same", "shrinks", {"g1": "1 10"}),
                ({"roster": SHORT, **g("1")}, "shrinks", {"g1": "1 10"}),
                ("release roster", None, {"g1": "1"}),
            ],
            id="a short roster with an open entry",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": CREW[:5], **g("1")}, "shrinks", {"g1": "1 10"}),
                ({"roster": [{**CREW[0], "blood_group": "0"}], **g("1")}, "invalid", {"g1": "1 10"}),
                ({"roster": CREW, **g("1")}, None, {"g1": "1"}),
            ],
            id="a roster that is short or no use",
        ),
        pytest.param(
            [BASE, (g("1"), None, {"g1": "1 10"}), ({"roster": BOTH, **g("1")}, None, {"g1": "1"})],
            id="a roster that is missing",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": OPEN, **g("1"), "checked": AHEAD}, "unclear", {"g1": "1 10"}),
                ("99 same", None, {"g1": "1"}),
                ({"roster": OPEN, **g("1", "99"), "checked": AHEAD}, None, {"g1": "1 10"}),
            ],
            id="a publisher whose clock runs ahead",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": TWICE, **g("1", "99", "98")}, "unclear", {"g1": "1 10"}),
                ("99 same", "unclear", {"g1": "1 10"}),
                ({"roster": [*TWICE, MORE], **g("1", "99", "98")}, "unclear", {"g1": "1 10"}),
                ("98 new", None, {"g1": "1 10 neu"}),
            ],
            id="a decision holds for the next file, and settles no other entry",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": TWICE, **g("1", "99")}, "unclear", {"g1": "1 10"}),
                ("99 same", "unclear", {"g1": "1 10"}),
                (
                    {"roster": [*CREW[:9], entry("99", "Muster 10", rank="hptm"), TWICE[-1]], **g("1", "99")},
                    "unclear",
                    {"g1": "1 10"},
                ),
                ("98 new", "unclear", {"g1": "1 10"}),
                ("99 same", None, {"g1": "1 10"}),
            ],
            id="an entry that changed is asked again",
        ),
        pytest.param(
            [
                BASE,
                ({"roster": [*TWICE[:5], *TWICE[-2:]], **g("1", "99")}, "unclear", {"g1": "1 10"}),
                ("99 new", "unclear", {"g1": "1 10"}),
                ("99 same", "unclear", {"g1": "1 10"}),
                ("99 new", "unclear", {"g1": "1 10"}),
                ("98 new", "shrinks", {"g1": "1 10"}),
                ("99 same", "shrinks", {"g1": "1 10"}),
                ("release roster", None, {"g1": "1 10"}),
            ],
            id="while the roster waits, the last word about an entry counts",
        ),
        pytest.param(
            [
                ({"roster": BOTH}, None, {}),
                ({"roster": OPEN, **g("1", "10", officers=("10", "99")), "contacts": MAILS}, "unclear", {}),
                ("99 new", None, {"g1": "1", "officers": "neu"}),
            ],
            id="the first groups and contacts",
        ),
        pytest.param(
            [
                ({"roster": BOTH, **g("1", officers=("10",))}, None, {"g1": "1", "officers": "10"}),
                (
                    {"roster": BOTH, "groups": [group("g1", "1"), group("officers", "10", kind="test")]},
                    "group_kind",
                    {"g1": "1", "officers": "10"},
                ),
            ],
            id="a group of another kind",
        ),
    ],
)
async def test_the_set_after_each_step(roster, db, tmp_path, steps):
    page, at = await admin_browser(db), datetime.now(UTC)  # the same content has the same bytes
    admins, ten, phone = set(await db.scalars(select(Person.id))), None, None
    for step, why, want in steps:
        mails = await people.emails(db)
        if isinstance(step, dict):
            others = {k: v for k, v in step.items() if k != "roster"}
            if "checked" in others:
                others["checked"] = (datetime.now(UTC) + others["checked"]).isoformat()
            if "roster" in step:
                await roster(*step["roster"], at=at, **others)
            else:
                publish(tmp_path, at=at, **others)
                await read_files(db)
        elif step.startswith("release"):
            kind = step.split()[1]
            seen = (await page.get("/api/admin/overview")).json()["people"]["files"][kind]
            body = {"release": {"kind": kind, "sha256": seen["sha256"] or "0" * 64}}
            assert (await page.post("/api/admin/sync", json=body)).status_code == 200
        else:
            entry_id, what = step.split()
            assert (await _decide(page, what, entry_id, None if what == "new" else ten)).status_code == 200
        ten = ten or (await _named(db, "Muster 10")).id
        phone = phone or await _phone_of(db, "Muster 10")
        state = (await db.get_one(DoorState, "people", populate_existing=True)).detail
        assert next((s["code"] for s in state.values() if s.get("code")), None) == why, step
        crew = [p for p in await db.scalars(select(Person)) if p.id not in admins]
        names = {p.id: p.display_name.removeprefix("Muster ") for p in crew}
        names = {i: "10" if i == ten else "neu" if n in ("Neu", "10") else n for i, n in names.items()}
        got = {x.key: {names[m] for m in x.members} for x in await people.groups(db)}
        assert got == {k: set(v.split()) for k, v in want.items()}, step
        if state["roster"]["state"] in ("held", "refused", "not_listed"):
            assert len(crew) == 10 and all(p.is_active for p in crew) and await _signed_in(phone)
            assert await people.emails(db) == mails


async def test_a_roster_taken_by_an_older_version_is_matched_anew(roster, db):
    """That one left unclear entries out, and said only how many."""
    at = datetime.now(UTC)
    await roster(*BOTH, at=at, **g("1", "10"))
    state, _ = await roster(*OPEN, at=at, **g("1", "10"))
    old = {k: v for k, v in state.items() if k not in ("lost", "conflicts", "pending")}
    door = await db.get_one(DoorState, "people", populate_existing=True)
    door.detail = {**door.detail, "roster": {**old, "state": "applied", "unclear": 1, "used": state["sha256"]}}
    await db.commit()
    for _ in range(2):
        state, names = await roster(*OPEN, at=at, **g("1"))
        assert (state["code"], len(names)) == ("unclear", 10)
        assert [len(x.members) for x in await people.groups(db)] == [2]


async def test_first_names_come_also_from_a_file_that_an_older_version_took(roster, db):
    at, named = datetime.now(UTC), [entry("1", "Muster Eva", first_name="Eva"), *CREW[1:]]
    await roster(*named, at=at)
    door = await db.get_one(DoorState, "people", populate_existing=True)
    door.detail = {**door.detail, "roster": {k: v for k, v in door.detail["roster"].items() if k != "first_names"}}
    await db.execute(update(Person).values(first_name=None))
    await db.commit()
    await roster(*named, at=at)
    assert await db.scalar(select(Person.first_name).where(Person.display_name == "Muster Eva")) == "Eva"


async def test_an_id_for_somebody_new_brings_no_old_address_and_ends_the_links(roster, db):
    """The contacts file did not change: its address is of who had the id before."""
    at = datetime.now(UTC)
    await roster(*BOTH, at=at, contacts=MAILS)
    page, old = await admin_browser(db), await _named(db, "Muster 10")
    await mint_invite(db, old.id)
    await db.commit()
    await roster(*REUSED, at=at, contacts=MAILS)
    assert (await _decide(page, "new", "10")).status_code == 200
    new = await _named(db, "Muster Neu")
    # also after the next roster
    for more in ([], [MORE]):
        await roster(*REUSED, *more, at=at, contacts=MAILS)
        mails = await people.emails(db)
        assert new.id not in mails and "p10@example.org" not in mails.values()
    assert (await db.scalars(select(Invite))).all() == []
    await roster(*REUSED, contacts=[*MAILS[:9], {"external_id": "10", "email": "neu@example.org"}])
    assert (await people.emails(db))[new.id] == "neu@example.org"


async def test_an_address_stays_with_who_got_a_new_id(roster, db):
    """The contacts file did not change, and nobody else has the old id."""
    at = datetime.now(UTC)
    await roster(*BOTH, at=at, contacts=MAILS)
    ten = await _named(db, "Muster 10")
    for more in ([], [MORE]):
        await roster(*BOTH[:9], two("99", "Muster 10", "o-10"), *more, at=at, contacts=MAILS)
        assert (await people.emails(db))[ten.id] == "p10@example.org"


async def test_an_old_groups_file_takes_no_member_out_when_their_id_goes_to_somebody_else(roster, db):
    """An admin takes it, or the publisher sends the new one."""
    at, moved = datetime.now(UTC), [*BOTH[:9], two("99", "Muster 10", "o-10"), two("10", "Muster Neu", "o-77")]
    await roster(*BOTH, at=at, **g("1", "10"))
    page, ten = await admin_browser(db), (await _named(db, "Muster 10")).id
    await roster(*moved, at=at, **g("1", "10"))
    assert (await _decide(page, "same", "99", ten)).status_code == 200
    r = await _decide(page, "new", "10")
    assert r.json()["files"]["roster"]["state"] == "applied"
    assert (r.json()["files"]["groups"]["state"], r.json()["files"]["groups"]["code"]) == ("held", "shrinks")
    assert ten in (await people.groups(db))[0].members
    await roster(*moved, at=at, **g("1", "99", "10"))
    assert {ten, (await _named(db, "Muster Neu")).id} < set((await people.groups(db))[0].members)


async def test_the_agenda_goes_on_and_an_open_entry_names_nobody_in_it(roster, db):
    day = datetime.now(UTC) + timedelta(days=3)
    event = {
        "uid": "a",
        "title": "Übung",
        "start": day.isoformat(),
        "end": (day + timedelta(hours=2)).isoformat(),
        "all_day": False,
        "place": "",
        "text": "",
        "cancelled": False,
        "attachments": [],
        "people": ["1", "10"],
        "notes": [],
    }

    async def seen_by(name: str) -> int:
        return len(await agenda.of_person(db, (await _named(db, name)).id))

    at = datetime.now(UTC)
    await roster(*BOTH, at=at)
    page = await admin_browser(db)
    state, _ = await roster(*REUSED, at=at, agenda=[event])
    assert state["code"] == "unclear" and (await seen_by("Muster 1"), await seen_by("Muster 10")) == (1, 0)
    # the publisher takes that roster back
    await roster(*BOTH, at=at, agenda=[event])
    assert await seen_by("Muster 10") == 1
    await roster(*REUSED, agenda=[{**event, "title": "Probe"}])
    assert await seen_by("Muster 10") == 0
    assert (await _decide(page, "new", "10")).status_code == 200
    assert (await seen_by("Muster Neu"), await seen_by("Muster 10")) == (1, 0)
