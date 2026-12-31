"""The server: the API, sending, and the web part beside it."""

import asyncio
import logging
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import backup, brand, heartbeat, jobs, limits, mail, quiet, ringing, web
from .admin import alarms as admin_alarms
from .admin import api as admin_api
from .admin import restored
from .clock import every_minute
from .crew import agenda_api, alarm_api
from .crew import api as crew_api
from .db import engine, sessions
from .doors import consumers, intake
from .settings import Center, settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
# httpx logs whole addresses at INFO
logging.getLogger("httpx").setLevel(logging.WARNING)

HEALTH_LIMIT_S = 3


def without_secrets(record: logging.LogRecord) -> bool:
    """A filter for the access log: the address of a calendar is its key."""
    if isinstance(record.args, tuple):
        record.args = tuple(
            re.sub(r"(/calendar/)[^/?\s]+", r"\1…", a) if isinstance(a, str) else a for a in record.args
        )
    return True


logging.getLogger("uvicorn.access").addFilter(without_secrets)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    running = [asyncio.create_task(job) for job in (jobs.run(), heartbeat.run(), every_minute(backup.tick))]
    if settings.push_mode != "off":
        running += [asyncio.create_task(job) for job in (ringing.sender().maintain(), quiet.run())]
    logging.getLogger(__name__).info("Sending is %s", settings.push_mode.upper())
    yield
    for task in running:
        task.cancel()
    # The alarms are handed over at once: nothing else that ends holds that up.
    await asyncio.gather(ringing.stop(), *running, return_exceptions=True)
    await engine.dispose()


app = FastAPI(title=brand.NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
limits.guard(app)
web.guard(app)
for part in (crew_api, alarm_api, agenda_api, intake, consumers, admin_api, admin_alarms, restored):
    app.include_router(part.router)


class HealthOut(BaseModel):
    #: ``memory``: the database does not answer, and an alarm would ring from memory
    status: Literal["ok", "memory"]


@app.get("/api/health", response_model=HealthOut, responses={503: {"description": "It cannot take an alarm"}})
async def health() -> HealthOut:
    """Whether this process can ring. A new one cannot until it has read the phones and Google took its account.
    ⚠️ One that can stays healthy without the database: a host restarts what is not, and a new process would have
    nothing to ring from."""
    can_ring = settings.push_mode != "off" and ringing.sender().ready()
    try:
        async with asyncio.timeout(HEALTH_LIMIT_S), sessions() as db:
            await db.execute(text("select 1"))
    except (SQLAlchemyError, OSError, TimeoutError):
        if can_ring:
            return HealthOut(status="memory")
    else:
        if can_ring or settings.push_mode == "off":
            return HealthOut(status="ok")
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Not ready")


class MinAppOut(BaseModel):
    """Build numbers. An older app says «Bitte aktualisieren», and rings."""

    android: int
    ios: int


class ConfigOut(BaseModel):
    """What the station says about itself to anybody. Never anything about people or doors."""

    #: how an app knows that this address is a server of its kind
    app: Literal["kp-alarm"] = "kp-alarm"
    name: str
    locale: str
    logo_url: str | None
    #: None = the app's own colour
    accent: str | None
    center: Center | None
    play_store_url: str | None = None
    app_store_url: str | None = None
    min_app: MinAppOut | None = None
    #: it can send a new personal link by mail
    mail: bool = False
    privacy_contact: str | None = None
    privacy_hosting: str | None = None


@app.get("/api/config", response_model=ConfigOut)
async def config() -> ConfigOut:
    """Before anybody signs in, and without the database."""
    oldest = settings.min_app_android, settings.min_app_ios
    return ConfigOut(
        name=settings.station_name,
        locale=settings.locale,
        logo_url=settings.logo_url or None,
        accent=settings.accent or None,
        center=settings.center,
        play_store_url=settings.play_store_url or None,
        app_store_url=settings.app_store_url or None,
        min_app=None if oldest == (None, None) else MinAppOut(android=oldest[0] or 0, ios=oldest[1] or 0),
        mail=mail.available(),
        privacy_contact=settings.privacy_contact or None,
        privacy_hosting=settings.privacy_hosting or None,
    )


if settings.web_dir:
    web.serve(app, settings.web_dir)
