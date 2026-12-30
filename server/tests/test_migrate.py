"""The step before the start, against databases of every kind."""

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app import migrate as migrate_module
from app import restore
from tests.conftest import SERVER, _admin

FOLDER = Path(__file__).parents[1]


@pytest.fixture
async def empty() -> AsyncConnection:
    """A connection to a database without tables."""
    name = f"alarm_migrate_{uuid.uuid4().hex[:12]}"
    await _admin(f'create database "{name}"')
    engine = create_async_engine(make_url(f"{SERVER}/{name}"), isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        yield connection
    await engine.dispose()
    await _admin(f'drop database "{name}" with (force)')


@pytest.fixture
def migrate(empty) -> Callable[[], subprocess.CompletedProcess[str]]:
    env = {**os.environ, "DATABASE_URL": empty.engine.url.render_as_string(hide_password=False)}
    command = [sys.executable, "-m", "app.migrate"]
    return lambda: subprocess.run(command, cwd=FOLDER, env=env, capture_output=True, text=True)  # noqa: S603


async def test_it_starts_on_the_tables_of_a_newer_version_and_on_no_other(empty, migrate):
    assert migrate().returncode == 0
    await empty.execute(text("alter table persons add column of_the_next_version int"))
    await empty.execute(text("update alembic_version set version_num = 'ffff'"))
    newer = migrate()
    assert (newer.returncode, newer.stderr.count("started without migrating")) == (0, 1)
    assert await empty.scalar(text("select version_num from alembic_version")) == "ffff"

    await empty.execute(text("alter table persons drop column rings"))
    wrong = migrate()
    assert wrong.returncode != 0 and "persons.rings" in wrong.stderr


async def test_several_servers_start_at_once(empty, migrate):
    done = await asyncio.gather(*(asyncio.to_thread(migrate) for _ in range(3)))
    assert [d.returncode for d in done] == [0, 0, 0]


async def test_a_start_does_not_wait_for_ever(empty, monkeypatch):
    engine = create_async_engine(empty.engine.url)
    await empty.execute(text(f"select pg_advisory_lock({migrate_module.LOCK})"))
    monkeypatch.setattr(migrate_module, "WAIT_S", 1)
    monkeypatch.setattr(migrate_module, "create_async_engine", lambda *_a, **_k: engine)
    with pytest.raises(SystemExit, match="nothing was changed, start again"):
        await migrate_module.main()


async def test_known_and_unknown_revisions_at_once_stop_the_start(empty, migrate):
    assert migrate().returncode == 0
    await empty.execute(text("insert into alembic_version values ('ffff')"))
    mixed = migrate()
    assert mixed.returncode != 0 and "known and unknown" in mixed.stderr


async def test_a_migration_that_fails_stops_the_start(empty, migrate):
    await empty.execute(text("create table persons (id int)"))
    assert migrate().returncode != 0


async def test_a_copy_of_the_first_release_is_restored_and_starts(empty, migrate):
    """It has none of the tables and columns that came later."""
    env = {**os.environ, "DATABASE_URL": empty.engine.url.render_as_string(hide_password=False)}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0003"], cwd=FOLDER, env=env, check=True)  # noqa: ASYNC221
    raw = await empty.get_raw_connection()
    await raw.driver_connection.execute(restore.after(datetime.now(UTC)))
    assert await empty.scalar(text("select count(*) from door_states where door like '%restored'")) == 2
    assert migrate().returncode == 0
