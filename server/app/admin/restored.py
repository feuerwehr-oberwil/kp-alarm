"""``/api/admin/restored`` – the mark that restore.py leaves on a database. Until an admin confirms it, the admin page
says that people, phones and sign-ins are those of an older day."""

from fastapi import APIRouter, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Db, execute_dml
from ..models import DoorState
from ..restore import DOOR
from .auth import CurrentAdmin
from .schemas import RestoredOut

router = APIRouter(prefix="/api/admin", tags=["admin"])


async def mark(db: AsyncSession) -> RestoredOut | None:
    door = await db.get(DoorState, DOOR)
    return RestoredOut(at=door.last_attempt, copied_at=door.detail["copied_at"]) if door else None


@router.delete("/restored", status_code=status.HTTP_204_NO_CONTENT)
async def confirm(_admin: CurrentAdmin, db: Db) -> None:
    """An admin has checked who left, signed out or signed in since the copy."""
    await execute_dml(db, delete(DoorState).where(DoorState.door == DOOR))
