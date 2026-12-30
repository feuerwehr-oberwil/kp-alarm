import pytest
from pydantic import ValidationError

from app.settings import Settings
from tests.support import SOURCE_KEY, configure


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
        "privacy_contact": None,
        "privacy_hosting": None,
    }
    store = "https://play.example.org/app"
    configure(
        monkeypatch, station_name="Feuerwehr Musterdorf", accent="#aa0000", center=[7.5, 47.5], play_store_url=store
    )
    configure(monkeypatch, privacy_contact="datenschutz@example.org")
    got = (await client.get("/api/config")).json()
    assert (got["name"], got["accent"], got["center"]) == ("Feuerwehr Musterdorf", "#aa0000", [7.5, 47.5])
    assert (got["play_store_url"], got["privacy_contact"]) == (store, "datenschutz@example.org")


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
