"""The nightly copy, the way back, and what a restored server says."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, make_url, select, text

from app import backup, restore, ringing
from app.models import AdminLink, AdminSession, DoorState, Invite, PhoneSession
from app.settings import settings
from tests.sharepoint import AT, SharePoint
from tests.support import admin_browser, browser, configure, invitation, person, sign_in

NOW = datetime(2026, 7, 15, 2, 0, tzinfo=UTC)


def copy_of(day: str) -> str:
    return f"kp-alarm_{day}T020000Z.dump.age"


@pytest.fixture
def folder(monkeypatch, tmp_path) -> SharePoint:
    """It is night, and a folder is set up."""
    configure(monkeypatch, offsite_backup=AT)
    monkeypatch.setattr(backup, "NIGHT", range(24))
    (root := tmp_path / "sharepoint").mkdir()
    return SharePoint(root)


@pytest.fixture
def told(monkeypatch) -> list[str]:
    """The notices for IT."""
    texts: list[str] = []

    async def tell(_self, text: str) -> bool:
        texts.append(text)
        return True

    monkeypatch.setattr(ringing.ThisStation, "tell", tell)
    return texts


def test_a_month_of_copies_stays_and_the_first_one_of_each_month_for_a_year():
    days = ["2025-05-01", "2025-08-03", "2025-08-04", "2026-05-02", "2026-06-01", "2026-06-14", "2026-06-16"]
    gone = [copy_of(day) for day in ("2025-05-01", "2025-08-04", "2026-06-14")]
    assert backup.too_old(map(copy_of, days), NOW) == gone


async def test_one_copy_a_night_and_other_files_stay(folder, monkeypatch, told):
    monkeypatch.setattr(backup, "dump", lambda _url, _recipient, to: to.write_bytes(b"encrypted"))
    for name in (copy_of("2020-01-02"), copy_of("2020-01-03"), "somebody-elses.txt"):
        (folder.root / name).write_bytes(b"old")
    await backup.tick(folder.client())
    kept = folder.names()
    assert len(kept) == 2 and "somebody-elses.txt" in kept
    await backup.tick(folder.client(), datetime.now(UTC) + timedelta(hours=2))
    assert folder.names() == kept
    assert told == []


async def test_a_night_without_a_copy_is_told_and_says_no_secret(folder, monkeypatch, told, db, caplog):
    monkeypatch.setattr(backup, "dump", lambda _url, _recipient, to: to.write_bytes(b"encrypted"))
    folder.refuses = True
    now = datetime.now(UTC)
    for hours in (0, 2, 26):
        await backup.tick(folder.client(), now + timedelta(hours=hours))
    assert len(told) == 1
    door = await db.get(DoorState, backup.DOOR)
    assert door.last_error == "sign-in: HTTP 401 AADSTS7000222"
    assert "a-secret" not in caplog.text


async def test_a_restored_server_ends_sign_ins_and_says_so_until_an_admin_confirms(db):
    anna = await person(db, "Muster Anna", "1")
    beat = await person(db, "Muster Beat", "2")
    phone, admin = await sign_in(db, anna), await admin_browser(db, beat)
    assert (await admin.post("/api/admin/invites", json=invitation(anna))).status_code == 200
    assert (await admin.get("/api/admin/overview")).json()["restored"] is None
    for statement in filter(str.strip, restore.after(NOW).split(";")):
        await db.execute(text(statement.replace(":", r"\:")))
    await db.commit()

    assert (await admin.get("/api/admin/me")).status_code == 401
    assert await db.scalar(select(func.count()).select_from(AdminLink)) == 0
    assert await db.scalar(select(func.count()).select_from(Invite).where(Invite.used_at.is_(None))) == 0
    assert (await phone.get("/api/crew/me")).status_code == 200  # it goes on ringing

    admin = await admin_browser(db, beat)
    mark = (await admin.get("/api/admin/overview")).json()["restored"]
    assert datetime.fromisoformat(mark["copied_at"]) == NOW
    assert (await browser().delete("/api/admin/restored")).status_code == 401
    assert (await admin.delete("/api/admin/restored")).status_code == 204
    assert (await admin.get("/api/admin/overview")).json()["restored"] is None


def test_whom_the_copy_is_wrong_about():
    def who(name: str, *phones: str, active: bool = True):
        return {"name": name, "active": active, "phones": list(phones)}

    copy = {"a": who("Anna", "1"), "b": who("Beat", "2"), "c": who("Carla", "3"), "d": who("Dora", "4")}
    old = {"a": who("Anna", "1"), "b": who("Beat", active=False), "c": who("Carla", "9"), "e": who("Eva", "5")}
    assert restore.differences(copy, old) == {
        "left": ["Beat", "Dora"],
        "signed_out": ["Carla"],
        "sign_in_again": ["Carla", "Eva"],
    }


# --- with the real programs: `just image-test` runs this in the image ----------------------------


@pytest.fixture
def key(tmp_path, monkeypatch) -> Path:
    """The private key; the server gets the public one."""
    path = tmp_path / "key.txt"
    said = restore.run("sh", "-c", f"age-keygen -o {path} 2>&1")
    configure(monkeypatch, offsite_backup={**AT, "age_recipient": said.split()[-1]})
    return path


@pytest.mark.skipif("IN_IMAGE" not in os.environ, reason="needs age and pg_dump of the image")
async def test_a_copy_comes_back_into_an_empty_database(folder, key, db):
    anna, beat = await person(db, "Muster Anna", "1", rings=True), await person(db, "Muster Beat", "2")
    await sign_in(db, anna)
    await admin_browser(db, beat)
    await db.commit()
    await backup.tick(folder.client())
    (name,) = folder.names()
    assert b"Muster" not in (folder.root / name).read_bytes()
    lost = await sign_in(db, beat)  # after the copy
    assert (await lost.get("/api/crew/me")).status_code == 200

    server = make_url(settings.database_url).set(drivername="postgresql")
    target = f"{server.database}_restored"
    old, new = (server.set(database=n).render_as_string(hide_password=False) for n in (server.database, target))
    restore.ask(old, f'create database "{target}"')
    try:
        assert "can be read" in restore.restore(folder.root / name, key, "", check_only=True)
        told = restore.restore(folder.root / name, key, new, old)
        assert "does NOT ring until its owner signs in again. Send a new link: Muster Beat" in told
        people = "select json_agg(array[display_name, rings::text] order by display_name) from persons"
        assert json.loads(restore.ask(new, people)) == [["Muster Anna", "true"], ["Muster Beat", "false"]]
        counts = [f"(select count(*) from {t.__tablename__})" for t in (PhoneSession, AdminSession)]  # noqa: S608
        assert restore.ask(new, f"select {', '.join(counts)}") == "1|0"
        assert restore.ask(new, "select door from door_states where door = 'restored'") == "restored"
        with pytest.raises(restore.BackupError, match="already has tables"):
            restore.restore(folder.root / name, key, new)
    finally:
        restore.ask(old, f'drop database "{target}" with (force)')
