import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.settings import Settings
from tests.support import SOURCE_KEY, configure

SERVER = Path(__file__).parents[1]


async def test_the_server_answers_with_its_database(client):
    assert (await client.get("/api/health")).json() == {"status": "ok"}


async def test_anybody_reads_which_station_this_is(client, monkeypatch):
    assert (await client.get("/api/config")).json() == {
        "app": "kp-alarm",
        "name": "KP Alarm",
        "locale": "de-CH",
        "logo_url": None,
        "accent": None,
        "center": None,
        "play_store_url": None,
        "app_store_url": None,
        "min_app": None,
        "mail": False,
        "privacy_contact": None,
        "privacy_hosting": None,
    }
    store = "https://play.example.org/app"
    configure(
        monkeypatch,
        station_name="Feuerwehr Musterdorf",
        accent="#aa0000",
        center=[7.5, 47.5],
        play_store_url=store,
        min_app_ios=7,
    )
    configure(monkeypatch, privacy_contact="datenschutz@example.org")
    got = (await client.get("/api/config")).json()
    assert (got["name"], got["accent"], got["center"]) == ("Feuerwehr Musterdorf", "#aa0000", [7.5, 47.5])
    assert (got["play_store_url"], got["privacy_contact"]) == (store, "datenschutz@example.org")
    configure(
        monkeypatch, mail_url="https://mail.example.org/send", mail_key="key", public_url="https://alarm.example.org"
    )
    assert (await client.get("/api/config")).json()["mail"] is True
    configure(monkeypatch, min_app_ios=7)
    assert (await client.get("/api/config")).json()["min_app"] == {"android": 0, "ios": 7}


def test_sending_needs_nothing_of_the_server():
    """Another program runs it: no setting, no other module."""
    code = "import app.sending.sender, sys; print(*sorted(m for m in sys.modules if m.startswith('app')))"
    run = subprocess.run([sys.executable, "-c", code], env={}, cwd=SERVER, capture_output=True, text=True, check=True)  # noqa: S603
    assert [m for m in run.stdout.split() if m != "app" and not m.startswith("app.sending")] == []


@pytest.mark.parametrize(
    "wrong",
    [
        {"secret_key": "short"},
        {"public_url": "http://alarm.example.org"},
        {"mail_url": "http://localhost:8080"},
        {"push_mode": "live"},
        {"push_mode": "live", "fcm_service_account": "{}"},
        {"intake_keys": {"centre": "short"}},
        {"intake_keys": {"by_hand": SOURCE_KEY}},
        {"intake_keys": {"centre": SOURCE_KEY}, "consumer_keys": {"wall": {"key": SOURCE_KEY, "rights": ["read"]}}},
        {"consumer_keys": {"wall": {"key": SOURCE_KEY, "rights": ["everything"]}}},
        {"center": [47.5, 97.5]},
        {"accent": "red;"},
        {"heartbeat_url": "http://watch.example.org/ping"},
        {"offsite_backup": {"tenant_id": "t"}},
    ],
)
def test_a_wrong_setting_stops_the_start(wrong):
    with pytest.raises(ValidationError):
        Settings(**wrong)


def test_the_address_a_host_hands_out_is_taken():
    assert Settings(database_url="postgres://a:b@db/x").database_url == "postgresql+asyncpg://a:b@db/x"
