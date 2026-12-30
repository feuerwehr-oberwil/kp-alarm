"""What the server does when the station's files need a person: a word for the admin page, and one notice."""

from datetime import UTC, datetime, timedelta

import pytest

from app import jobs, ringing
from app.models import DoorState
from app.station import files
from tests.support import admin_browser, configure, publish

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


async def _later(db, **time: float) -> None:
    """So much time passed for the notice, and the job looks again."""
    row = await db.get_one(DoorState, jobs.FILES_NOTICE, populate_existing=True)
    back = {k: datetime.fromisoformat(v) - timedelta(**time) for k, v in row.detail.items() if k != "what"}
    row.detail = {**row.detail, **{k: v.isoformat() for k, v in back.items()}}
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
        ([*CREW[:9], {**CREW[9], "external_id": "99"}], {}, "conflicts"),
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


async def test_files_that_did_not_change_for_long_are_fine_while_the_index_is_renewed(read, told):
    old = datetime.now(UTC) - timedelta(days=200)
    assert await read(*CREW, at=old, renewed=datetime.now(UTC)) is None and told == []


async def test_files_that_cannot_be_read_are_told_after_a_day(db, read, told, monkeypatch, tmp_path):
    await read(*CREW)
    configure(monkeypatch, station_index_url=str(tmp_path / "gone" / "index.json"))
    await files.run(db)
    await jobs._files_notice(db)
    await db.commit()
    assert told == []
    await _later(db, hours=25)
    assert len(told) == 1
