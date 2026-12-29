import pytest
from pydantic import ValidationError

from app.settings import Settings


async def test_the_server_answers_with_its_database(client):
    assert (await client.get("/api/health")).json() == {"status": "ok"}


@pytest.mark.parametrize("wrong", [{"secret_key": "short"}, {"public_url": "http://alarm.example.org"}])
def test_a_wrong_setting_stops_the_start(wrong):
    with pytest.raises(ValidationError):
        Settings(**wrong)


def test_the_address_a_host_hands_out_is_taken():
    assert Settings(database_url="postgres://a:b@db/x").database_url == "postgresql+asyncpg://a:b@db/x"
