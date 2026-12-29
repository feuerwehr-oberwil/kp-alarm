"""The server: the API, sending, and the web part beside it."""

import asyncio
import logging
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy import text

from . import brand, jobs, limits, ringing, web
from .admin import api as admin_api
from .crew import agenda_api, alarm_api
from .crew import api as crew_api
from .db import Db, engine
from .doors import consumers, intake
from .settings import Center, settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
# httpx logs whole addresses at INFO
logging.getLogger("httpx").setLevel(logging.WARNING)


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
    running = [asyncio.create_task(jobs.run())]
    if settings.push_mode != "off":
        running.append(asyncio.create_task(ringing.sender().maintain()))
    logging.getLogger(__name__).info("Sending is %s", settings.push_mode.upper())
    yield
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)
    await ringing.stop()
    await engine.dispose()


app = FastAPI(title=brand.NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
limits.guard(app)
web.guard(app)
for part in (crew_api, alarm_api, agenda_api, intake, consumers, admin_api):
    app.include_router(part.router)


@app.get("/api/health")
async def health(db: Db) -> dict[str, str]:
    """Up, and the database answers."""
    await db.execute(text("select 1"))
    return {"status": "ok"}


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


@app.get("/api/config", response_model=ConfigOut)
async def config() -> ConfigOut:
    """Before anybody signs in, and without the database."""
    return ConfigOut(
        name=settings.station_name,
        locale=settings.locale,
        logo_url=settings.logo_url or None,
        accent=settings.accent or None,
        center=settings.center,
        play_store_url=settings.play_store_url or None,
        app_store_url=settings.app_store_url or None,
    )


if settings.web_dir:
    web.serve(app, settings.web_dir)
