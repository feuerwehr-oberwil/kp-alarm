"""The doors for programs – alarms in, and consumers that read, ring or write – and when something last came
through each one, for the admin page."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import DoorState

PEOPLE = "people"


def of_source(source: str) -> str:
    return f"intake:{source}"


async def came(db: AsyncSession, door: str, *, error: str | None = None, detail: dict[str, Any]) -> None:
    """Something came through this door now, with ``error`` in vain. The caller commits."""
    now = datetime.now(UTC)
    values: dict[str, Any] = {"last_attempt": now, "last_error": error, "detail": detail}
    if error is None:
        values["last_success"] = now
    stmt = insert(DoorState).values(door=door, **values)
    await db.execute(stmt.on_conflict_do_update(index_elements=["door"], set_=values))
