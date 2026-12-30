"""The ping to the watch outside goes out only while an alarm would."""

import logging
import time

import httpx
import pytest
from sqlalchemy import select

from app import heartbeat, ringing
from app.models import Device
from tests.support import configure

SECRET = "https://watch.example.org/ping/0123456789"


@pytest.fixture
def ping(google, village, monkeypatch, caplog):
    """One minute: whether the ping arrived."""
    caplog.set_level(logging.DEBUG)
    configure(monkeypatch, heartbeat_url=SECRET)
    came: list[str] = []

    def watch(request: httpx.Request) -> httpx.Response:
        came.append(str(request.url))
        return httpx.Response(200)

    async def minute() -> bool:
        came.clear()
        await heartbeat.ping(httpx.AsyncClient(transport=httpx.MockTransport(watch)))
        return came == [SECRET]

    return minute


async def well() -> None:
    """What `maintain` does each minute."""
    await ringing.sender()._read()
    await ringing.sender()._fcm.warm()


async def test_it_goes_out_while_an_alarm_would(ping, db, monkeypatch, caplog):
    assert not await ping()  # it has read no phones yet
    await well()
    assert await ping()

    with monkeypatch.context() as m:
        m.setattr(ringing.sender()._fcm, "_expires", time.time() - 1)
        assert not await ping()
    with monkeypatch.context() as m:
        m.setattr(ringing.sender(), "_read_at", time.monotonic() - 600)  # the loop hangs
        assert not await ping()
    assert await ping()
    for d in await db.scalars(select(Device)):
        d.muted = True
    await db.commit()
    await well()
    assert not await ping()  # nobody would hear an alarm
    configure(monkeypatch, push_mode="off")
    assert not await ping()
    assert SECRET not in "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")


async def test_a_database_that_takes_no_write_stops_it(ping, monkeypatch):
    await well()

    class ReadOnly:
        def begin(self):
            raise OSError

    monkeypatch.setattr(heartbeat, "sessions", ReadOnly())
    assert not await ping()


async def test_an_address_that_fails_is_not_in_the_log(ping, caplog):
    await well()

    def broken(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"no way to {SECRET}")

    assert not await heartbeat.ping(httpx.AsyncClient(transport=httpx.MockTransport(broken)))
    assert "ConnectError" in caplog.text and SECRET not in caplog.text
