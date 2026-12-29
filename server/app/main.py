"""The server: the API, and the web part beside it."""

import logging

from fastapi import FastAPI
from sqlalchemy import text

from . import brand
from .db import Db

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
# httpx logs whole addresses at INFO
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(title=brand.NAME, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/health")
async def health(db: Db) -> dict[str, str]:
    """Up, and the database answers."""
    await db.execute(text("select 1"))
    return {"status": "ok"}
