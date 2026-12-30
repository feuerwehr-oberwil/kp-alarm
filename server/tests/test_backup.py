"""The nightly copy, the way back, and what a restored server says."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, make_url, select, text

from app import backup, migrate, outbox, restore, ringing
from app.models import AdminLink, AdminSession, DoorState, Invite, PhoneSession
from app.sending.sender import _event
from app.settings import settings
from tests.sharepoint import AT, SharePoint
from tests.support import SOURCE_KEY, admin_browser, bearer, browser, configure, invitation, person, sign_in
from tests.test_intake import fire

NOW = datetime(2026, 7, 15, 2, 0, tzinfo=UTC)


def copy_of(day: str, server: str = "musterdorf") -> str:
    return f"kp-alarm_{server}_{day}T020000Z.dump.age"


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
    """Also of two servers that run side by side during a deploy."""
    made: list[None] = []
    monkeypatch.setattr(backup, "dump", lambda _url, _recipient, to: made.append(to.write_bytes(b"encrypted")))
    others = {copy_of("2020-01-02", "beispielwil"), "somebody-elses.txt"}
    for name in (copy_of("2020-01-02"), copy_of("2020-01-03"), *others):
        (folder.root / name).write_bytes(b"old")
    await asyncio.gather(backup.tick(folder.client()), backup.tick(folder.client()))
    kept = folder.names()
    assert len(made) == 1 and len(kept) == 3 and others < set(kept)
    await backup.tick(folder.client(), datetime.now(UTC) + timedelta(hours=2))
    assert folder.names() == kept
    assert told == []


async def test_old_copies_stay_when_the_new_one_did_not_arrive_whole(folder, monkeypatch, told, db):
    monkeypatch.setattr(backup, "dump", lambda _url, _recipient, to: to.write_bytes(b"encrypted"))
    (folder.root / copy_of("2020-01-02")).write_bytes(b"old")
    folder.takes = 3
    await backup.tick(folder.client())
    assert copy_of("2020-01-02") in folder.names()
    assert (await db.get(DoorState, backup.DOOR)).last_success is None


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


async def test_no_push_of_a_copy_goes_out(client, google, village, db):
    google.hangs = {"anna", "beat"}
    r = await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))
    assert r.json()["phones"] == 2
    google.crash()
    await db.execute(text("update send_pushes set until = 0"))
    for statement in filter(str.strip, restore.after(NOW).split(";")):
        await db.execute(text(statement.replace(":", r"\:")))
    await db.commit()
    google.hangs = set()
    await ringing.sender().take()
    await ringing.sender()._step(_event("take"))  # as when another alarm has something to do
    await google.settled()
    assert google.took() == []


def test_a_target_without_a_name_is_refused_and_no_other_is_taken(monkeypatch):
    monkeypatch.setenv("PGHOST", "live.example.org")
    assert restore.pg_environment("postgresql://a:b@db/x")["PGHOST"] == "db"
    for url in ("postgresql:///x", "postgresql://db", "secret"):
        with pytest.raises(restore.BackupError) as refused:
            restore.pg_environment(url)
        assert "secret" not in str(refused.value)


def test_only_a_statement_that_failed_says_that_nothing_happened(tmp_path, monkeypatch):
    """A connection that is lost while the database commits, and a stop from outside, leave it open."""
    ends: list[BaseException] = []

    def run(program: str, *_: str, **__: object) -> str:
        if program == "psql":
            raise ends.pop()
        return ""

    monkeypatch.setattr(restore, "run", run)
    monkeypatch.setattr(restore, "ask", lambda *_: "0")
    copy = tmp_path / copy_of("2026-01-02")
    for end in (restore.BackupError("psql failed"), SystemExit("Interrupted")):
        ends.append(end)
        with pytest.raises(SystemExit, match="door_states WHERE door = 'restored'"):
            restore.restore(copy, tmp_path, "postgresql://db/x")
    undone = restore.BackupError("psql failed")
    undone.code = restore.SCRIPT_FAILED
    ends.append(undone)
    with pytest.raises(restore.BackupError):
        restore.restore(copy, tmp_path, "postgresql://db/x")


def test_a_start_and_a_restore_wait_for_each_other():
    assert restore.LOCK == migrate.LOCK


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
    configure(monkeypatch, push_mode="shadow", offsite_backup={**AT, "age_recipient": said.split()[-1]})
    return path


@pytest.mark.skipif("IN_IMAGE" not in os.environ, reason="needs age and pg_dump of the image")
async def test_a_copy_comes_back_into_an_empty_database(folder, key, db, monkeypatch, capsys):
    anna, beat = await person(db, "Muster Anna", "1", rings=True), await person(db, "Muster Beat", "2")
    await sign_in(db, anna)
    await admin_browser(db, beat)
    later = datetime.now(UTC) + timedelta(days=1)
    await outbox.add(db, "message:1", {anna.id: outbox.Words("Sperrung", "Bachweg")}, page="messages", until=later)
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
        restore.restore(folder.root / name, key, "", check_only=True)
        assert "can be read" in capsys.readouterr().out
        nowhere = server.set(database="nowhere").render_as_string(hide_password=False)
        restore.restore(folder.root / name, key, new)
        assert capsys.readouterr().out.startswith("Restored")
        assert "could not be compared (psql failed: does not exist)" in restore.comparison(new, nowhere)
        restore.ask(new, "drop schema public cascade; create schema public")
        # Another program was faster: the check of the transaction itself holds.
        restore.ask(new, "create table others (id int)")
        with monkeypatch.context() as m, pytest.raises(restore.BackupError, match="the database has tables"):
            m.setattr(restore, "ask", lambda *_: "0")
            restore.restore(folder.root / name, key, new)
        restore.ask(new, "drop table others")
        restore.restore(folder.root / name, key, new)
        told = restore.comparison(new, old)
        assert "does NOT ring until its owner signs in again. Send a new link: Muster Beat" in told
        people = "select json_agg(array[display_name, rings::text] order by display_name) from persons"
        assert json.loads(restore.ask(new, people)) == [["Muster Anna", "true"], ["Muster Beat", "false"]]
        counts = [f"(select count(*) from {t.__tablename__})" for t in (PhoneSession, AdminSession)]  # noqa: S608
        assert restore.ask(new, f"select {', '.join(counts)}") == "1|0"
        assert restore.ask(new, "select door from door_states where door = 'restored'") == "restored"
        assert restore.ask(new, "select state || title from outbox") == "expired"
        with pytest.raises(restore.BackupError, match="already has tables"):
            restore.restore(folder.root / name, key, new)
    finally:
        restore.ask(old, f'drop database "{target}" with (force)')
