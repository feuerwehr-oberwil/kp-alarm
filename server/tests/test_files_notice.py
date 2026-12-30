"""What the server does when the station's files need a person: a word for the admin page, and one notice."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import jobs, ringing
from app.db import sessions
from app.models import DoorState, Notice
from app.station import files
from tests.support import admin_browser, configure, group, publish

CREW = [{"external_id": str(n), "display_name": f"Muster {n}"} for n in range(1, 11)]


@pytest.fixture
def told(monkeypatch) -> list[str]:
    got: list[str] = []

    async def tell(_self, text: str) -> bool:
        got.append(text)
        return True

    monkeypatch.setattr(ringing.ThisStation, "tell", tell)
    return got


@pytest.fixture
async def read(db, monkeypatch, tmp_path):
    """Publish these entries, read them, and let the job look. Returns the word of the admin page."""
    page = await admin_browser(db)

    async def go(*entries: dict, **how) -> str | None:
        configure(monkeypatch, station_index_url=publish(tmp_path, roster=list(entries), **how))
        await files.run(db)
        await jobs._files_notice(db)
        await db.commit()
        return (await page.get("/api/admin/overview")).json()["people"]["weak"]

    return go


def last_notice():
    return select(Notice).order_by(Notice.tried_at.desc()).limit(1).execution_options(populate_existing=True)


async def _later(db, **time: float) -> None:
    """So much time passed for the notice, and the job looks again."""
    back = timedelta(**time)
    row = await db.get_one(DoorState, jobs.FILES_NOTICE, populate_existing=True)
    row.detail = {**row.detail, "since": (datetime.fromisoformat(row.detail["since"]) - back).isoformat()}
    if notice := await db.scalar(last_notice()):
        notice.tried_at -= back
        notice.sent_at = notice.sent_at and notice.sent_at - back
    await db.commit()
    await jobs._files_notice(db)
    await db.commit()


async def test_a_held_file_is_told_once_and_again_after_a_week(db, read, told):
    assert await read(*CREW) is None and told == []
    assert await read(*CREW[:5]) == "held"
    assert await read(*CREW[:5]) == "held"
    assert len(told) == 1 and "Muster" not in told[0] and "Freigabe" in told[0]
    await _later(db, days=6)
    assert len(told) == 1
    await _later(db, days=2)
    assert len(told) == 2
    # well again, and the next time is a new one
    assert await read(*CREW) is None
    assert await read(*CREW[:5]) == "held" and len(told) == 3


@pytest.mark.parametrize(
    ("entries", "how", "word"),
    [
        ([{**CREW[0], "blood_group": "0"}], {}, "refused"),
        ([*CREW[:9], {**CREW[9], "external_id": "99"}], {}, "held"),
        (
            CREW,
            {"at": datetime.now(UTC) + timedelta(minutes=1), "renewed": datetime(2020, 1, 1, tzinfo=UTC)},
            "too_old",
        ),
    ],
)
async def test_each_fault_has_a_word_and_is_told(read, told, entries, how, word):
    await read(*CREW)
    assert await read(*entries, **how) == word and len(told) == 1


async def test_a_fresh_index_hides_no_old_or_missing_roster(read, told, monkeypatch, tmp_path, db):
    old = datetime.now(UTC) - timedelta(days=4)
    assert await read(*CREW, at=old, renewed=datetime.now(UTC)) == "too_old" and len(told) == 1
    assert await read(*CREW) is None
    configure(monkeypatch, station_index_url=publish(tmp_path, contacts=[]))
    await files.run(db)
    door = await db.get_one(DoorState, "people", populate_existing=True)
    assert files.weak(door.detail) == "missing"
    # groups that wait for it hide nothing
    publish(tmp_path, groups=[group("g1", "1")])
    await files.run(db)
    door = await db.get_one(DoorState, "people", populate_existing=True)
    assert door.detail["groups"]["state"] == "held" and files.weak(door.detail) == "missing"


@pytest.mark.parametrize(
    ("checked", "word"),
    [
        (timedelta(0), None),
        (timedelta(days=-4), "too_old"),
        # no use: then the file's own time counts
        (timedelta(days=1), "too_old"),
        ("yesterday", "too_old"),
        ("no zone", "too_old"),
        (1798600000, "too_old"),
    ],
)
async def test_an_old_file_is_fine_while_the_index_says_that_it_is_true(read, checked, word):
    now = datetime.now(UTC)
    said = (now + checked).isoformat() if isinstance(checked, timedelta) else checked
    if said == "no zone":
        said = now.replace(tzinfo=None).isoformat()
    assert await read(*CREW, at=now - timedelta(days=200), renewed=now, checked=said) == word


async def test_a_notice_that_failed_goes_again_and_two_processes_send_one(db, read, told, monkeypatch):
    await read(*CREW)
    works = ringing.ThisStation.tell

    async def fails(_self, _text: str) -> bool:
        return False

    monkeypatch.setattr(ringing.ThisStation, "tell", fails)
    await read(*CREW[:5])
    ref = (await db.scalar(last_notice())).ref
    monkeypatch.setattr(ringing.ThisStation, "tell", works)
    await jobs._files_notice(db)  # the other process, while the first is at it
    assert told == []
    await _later(db, hours=1)
    assert len(told) == 1 and (await db.scalar(last_notice())).ref == ref


async def test_two_processes_that_see_a_new_fault_send_one_notice(db, read, told):
    await read(*CREW)
    await read(*CREW[:5])
    row = await db.get_one(DoorState, jobs.FILES_NOTICE, populate_existing=True)
    row.detail = {**row.detail, "what": "refused"}  # what both read before
    await db.execute(update(Notice).values(key=f"{jobs.FILES_NOTICE}:refused"))
    await db.commit()
    told.clear()

    async def job() -> None:
        async with sessions() as other:
            await jobs._files_notice(other)
            await other.commit()

    await asyncio.gather(job(), job())
    assert len(told) == 1


async def test_the_log_quotes_nothing_of_the_files(db, monkeypatch, tmp_path, caplog):
    for groups in ([{**group("g1"), "name": "Secret name"}, group("g2")], [group("g2")]):
        configure(monkeypatch, station_index_url=publish(tmp_path, groups=groups))
        await files.run(db)
    assert "group_gone" in caplog.text and "Secret" not in caplog.text and "g1" not in caplog.text


async def test_files_that_cannot_be_read_are_told_after_a_day(db, read, told, monkeypatch, tmp_path):
    await read(*CREW)
    configure(monkeypatch, station_index_url=str(tmp_path / "gone" / "index.json"))
    await files.run(db)
    await jobs._files_notice(db)
    await db.commit()
    assert told == []
    await _later(db, hours=25)
    assert len(told) == 1
