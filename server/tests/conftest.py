"""A real Postgres for every test: one database per worker, emptied after each test."""

import asyncio
import os
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

SERVER = os.environ["TEST_DATABASE_URL"].rstrip("/")
NAME = f"alarm_test_{os.environ.get('PYTEST_XDIST_TESTRUNUID', str(os.getpid()))[:12]}_{os.environ.get('PYTEST_XDIST_WORKER', 'gw')}"
# before the app is imported: it reads its settings at import
os.environ |= {
    "DATABASE_URL": f"{SERVER}/{NAME}",
    "SECRET_KEY": "a-key-for-tests-a-key-for-tests-a-key",
    "PUBLIC_URL": "https://alarm.example.org",
}

import httpx

from app import models  # noqa: F401 – registers the tables
from app.db import Base, engine, sessions
from app.main import app


async def _admin(sql: str) -> None:
    admin = create_async_engine(make_url(f"{SERVER}/postgres"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(sql))
    await admin.dispose()


async def _create() -> None:
    await _admin(f'create database "{NAME}"')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _database():
    asyncio.run(_create())
    yield
    asyncio.run(_admin(f'drop database if exists "{NAME}" with (force)'))


@pytest.fixture(autouse=True)
async def _empty(_database) -> AsyncGenerator[None]:
    yield
    if tables := ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables):
        async with engine.begin() as connection:
            await connection.execute(text(f"truncate {tables} cascade"))
    await engine.dispose()  # the next test has its own event loop


@pytest.fixture
async def db() -> AsyncGenerator[AsyncSession]:
    async with sessions() as session:
        yield session


@pytest.fixture
async def client() -> AsyncGenerator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://alarm.example.org") as http:
        yield http
