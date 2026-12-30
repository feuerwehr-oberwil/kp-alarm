"""The tables of sending: the only truth about its open alarms. store.py is the one way to change them."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Identity, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class SendAlarm(Base):
    """One alarm: what its source said and what was decided, without its pushes (rules.py · `Incident`).
    Holds the address and the text."""

    __tablename__ = "send_alarms"

    alarm_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    #: shadow | live
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    #: ``time.time()`` of the last event
    seen_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    #: when a process must look at it again (book.py · ``due_at``); None = never
    due_at: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class SendPush(Base):
    """One push to one phone (rules.py · `Push`), written before it is sent. In shadow mode the same rows
    say ``would_ring`` and nothing is sent. No name, text or address."""

    __tablename__ = "send_pushes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    #: arrival of the event
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    alarm_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    person_id: Mapped[str] = mapped_column(String(64), nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: which ring of the phone for this alarm it is
    r: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    #: the phone can have it whatever ``outcome`` says
    unsure: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    #: the platform and the checks of the phone at that moment
    phone: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    #: the event that made it, the process that sends it, and until when that process may
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    owner: Mapped[str] = mapped_column(String(32), nullable=False)
    until: Mapped[float] = mapped_column(Float, nullable=False)
