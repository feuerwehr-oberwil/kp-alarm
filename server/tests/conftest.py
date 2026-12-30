"""A real Postgres for every test: one database per worker, emptied after each test."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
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

from app import models, ringing
from app.admin import auth as admin_auth
from app.crew import alarm_api, calendar, messages
from app.crew import auth as crew_auth
from app.db import Base, engine, sessions
from app.main import app
from tests import support
from tests.google import Google

LIMITERS = (
    admin_auth.limiter,
    admin_auth.mail_limiter,
    alarm_api.test_limiter,
    calendar.limiter,
    crew_auth.invite_limiter,
    crew_auth.link_limiter,
    crew_auth.mail_limiter,
    messages.write_limiter,
)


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


@pytest.fixture(autouse=True)
def _full_buckets():
    for limiter in LIMITERS:
        limiter.reset()


@pytest.fixture(scope="session")
def service_account() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return json.dumps({"client_email": "push@example.org", "project_id": "musterdorf", "private_key": key.decode()})


@pytest.fixture
async def google(monkeypatch, service_account) -> AsyncGenerator[Google]:
    """Sending in live mode, with a Google of its own and nothing that runs by the clock."""
    fake = Google(service_account)
    support.configure(
        monkeypatch,
        push_mode="live",
        fcm_service_account=service_account,
        intake_keys={"centre": support.SOURCE_KEY, "pager": support.OTHER_SOURCE_KEY},
    )
    ringing.use(fake.process())
    yield fake
    await fake.end()
    ringing.use(None)


@pytest.fixture
async def village(db) -> dict[str, models.Person]:
    """Four people with a phone each, and whom a code calls: RIC-1 Anna and Beat, RIC-2 Beat and Carla, RIC-T
    a test group of Dora."""
    who = {}
    for n, name in enumerate(("anna", "beat", "carla", "dora"), 1):
        who[name] = await support.person(db, f"Muster {name.title()}", str(n), rings=True, other=f"o-{n}")
        await support.give_phone(db, who[name], name)
    await support.set_groups(
        db,
        [
            support.group("g1", "1", "2", codes=["RIC-1"]),
            support.group("g2", "2", "3", codes=["RIC-2"]),
            support.group("t1", "4", codes=["RIC-T"], kind="test"),
        ],
    )
    return who
