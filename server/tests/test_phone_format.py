"""The way of an alarm from its source to the push, against the file the phone apps are tested with."""

import json

from tests.google import decrypt
from tests.support import SOURCE_KEY, bearer
from tests.test_intake import fire
from tests.test_rules import VECTOR


async def test_an_alarm_arrives_in_the_format_the_phones_read(client, google, village):
    r = await client.put("/api/intake/alarms/A-1", json=fire("RIC-1"), headers=bearer(SOURCE_KEY))
    assert r.status_code == 200
    await google.settled()
    assert len(google.messages) == 2
    for message in google.messages:
        data = message["data"]
        assert data.keys() == VECTOR["payload"].keys()
        assert (data["v"], data["k"], data["id"]) == (VECTOR["payload"]["v"], "alarm", r.json()["alarm_id"])
        assert decrypt(data).keys() == json.loads(VECTOR["plaintext"]).keys()
