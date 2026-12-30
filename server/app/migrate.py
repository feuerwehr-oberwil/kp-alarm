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
from sqlalchemy import Connection, inspect, pool, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command

from . import models  # noqa: F401 – registers the tables
from .db import Base
from .settings import settings

logger = logging.getLogger(__name__)
SERVER = Path(__file__).parents[1]
#: Names the lock of the tables in Postgres.
LOCK = 0x4B50414D
#: How long a start waits for a lock, its own and those of a migration. Then it ends, and the host starts it again.
WAIT_S = 60


def _missing(connection: Connection) -> list[str]:
    """What of the models the database does not have."""
    has = inspect(connection)
    there = {table: {c["name"] for c in has.get_columns(table)} for table in has.get_table_names()}
    return [
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if column.name not in there.get(table.name, ())
    ]


def bring_up(connection: Connection) -> None:
    """The look and the migration are one transaction under one lock: a second server that starts at the same time
    waits for it."""
    connection.execute(text(f"SET LOCAL lock_timeout = '{WAIT_S}s'"))
    connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK})
    config = Config(SERVER / "alembic.ini")
    config.set_main_option("script_location", str(SERVER / "alembic"))
    config.attributes["connection"] = connection
    revisions = set(MigrationContext.configure(connection).get_current_heads())
    known = {script.revision for script in ScriptDirectory.from_config(config).walk_revisions()}
    unknown = ", ".join(sorted(revisions - known))
    if not unknown:
        command.upgrade(config, "head")
    elif revisions & known:
        sys.exit(f"The database is at known and unknown revisions at once ({unknown}): it needs a person")
    elif missing := _missing(connection):
        sys.exit(f"The database is at the unknown revision {unknown} and lacks {', '.join(missing[:5])}: a wrong one?")
    else:
        logger.warning("The database is newer than this version (revision %s): started without migrating", unknown)


async def main() -> None:
    engine = create_async_engine(settings.database_url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(bring_up)
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) == "55P03":  # lock_not_available
            sys.exit(f"Somebody else held the tables for {WAIT_S} seconds: nothing was changed, start again")
        raise
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(main())
