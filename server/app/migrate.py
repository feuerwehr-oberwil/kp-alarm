"""Before the server starts: ``python -m app.migrate`` brings the tables up to date.

Alembic runs in one transaction: a failed migration changes nothing, and the start stops. One case goes on: the
database is newer than this version, because somebody went back one release or the old process restarted during a
deploy. A migration only adds, so this version runs on the newer tables. ⚠️ That holds only for tables that have
everything it uses; any other unknown revision is a wrong database, and stops the start too."""

import asyncio
import logging
import sys
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect, pool
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command

from . import models  # noqa: F401 – registers the tables
from .db import Base
from .settings import settings

logger = logging.getLogger(__name__)
SERVER = Path(__file__).parents[1]


def _look(connection: Connection) -> tuple[set[str], list[str]]:
    """The revision of the database, and what of the models it does not have."""
    has = inspect(connection)
    there = {table: {c["name"] for c in has.get_columns(table)} for table in has.get_table_names()}
    missing = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if column.name not in there.get(table.name, ())
    ]
    return set(MigrationContext.configure(connection).get_current_heads()), missing


async def _state() -> tuple[set[str], list[str]]:
    engine = create_async_engine(settings.database_url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(_look)
    finally:
        await engine.dispose()


def main() -> None:
    config = Config(SERVER / "alembic.ini")
    config.set_main_option("script_location", str(SERVER / "alembic"))
    revisions, missing = asyncio.run(_state())
    known = {script.revision for script in ScriptDirectory.from_config(config).walk_revisions()}
    if not (unknown := ", ".join(sorted(revisions - known))):
        command.upgrade(config, "head")
    elif missing:
        sys.exit(f"The database is at the unknown revision {unknown} and lacks {', '.join(missing[:5])}: a wrong one?")
    else:
        logger.warning("The database is newer than this version (revision %s): started without migrating", unknown)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    main()
