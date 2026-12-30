"""Google's push service and the phones behind it, in this process."""

import asyncio
import base64
import json
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import quiet, ringing
from app.db import sessions
from app.sending.fcm import Fcm
from app.sending.sender import Sender
from app.settings import settings
from tests.support import PAYLOAD_KEY

GONE = (404, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}})


def decrypt(data: dict[str, str], key: str = PAYLOAD_KEY) -> dict[str, Any]:
    """The content as the phone reads it."""
    aad = "|".join(data[k] for k in ("id", "rev", "k", "ts", "r") if k in data).encode()
    plain = AESGCM(base64.b64decode(key)).decrypt(base64.b64decode(data["n"]), base64.b64decode(data["c"]), aad)
    return json.loads(plain)


class Google:
    """``answers[name]``: what the next pushes for the phone ``token-<name>`` get, then 200. ``hangs``: names whose
    pushes wait before the phone gets them. ``lost``: names whose phone gets the push while the answer to us is lost. ``told``: the notices for IT."""

    def __init__(self, account: str) -> None:
        self._account = account
        self.processes: list[Sender] = []
        self.answers: dict[str, list[tuple[int, Any]]] = {}
        self.hangs: set[str] = set()
        self.lost: set[str] = set()
        self.messages: list[dict[str, Any]] = []
        self.told: list[str] = []
        self._quiet = Fcm(account, httpx.AsyncClient(transport=httpx.MockTransport(self._handle)))

    def process(self) -> Sender:
        """One more process of the server on the same database."""

        class Station(ringing.ThisStation):
            async def tell(_self, text: str, alarm_id: str = "") -> bool:  # noqa: N805
                self.told.append(text)
                return True

        client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        sender = Sender(
            settings.database_url,
            Station(),
            settings.push_mode,
            self._account,
            client,
            iphone_rings=settings.iphone_rings,
            notice_below=settings.notice_below_percent,
        )
        self.processes.append(sender)
        return sender

    def crash(self) -> Sender:
        """The process of now is gone without a word; the next one takes its place."""
        for task in ringing.sender()._tasks:
            task.cancel()
        ringing.use(new := self.process())
        return new

    async def restart(self) -> Sender:
        await ringing.sender().shutdown()
        ringing.use(new := self.process())
        return new

    async def end(self) -> None:
        self.hangs = self.lost = set()
        for sender in self.processes:
            for task in sender._tasks:
                task.cancel()
            await sender._client.aclose()
            await sender.store.close()

    async def quiet(self) -> None:
        """Send the quiet pushes that are due."""
        await quiet.tick(sessions, self._quiet if settings.push_mode == "live" else None)

    async def settled(self) -> None:
        for sender in self.processes:
            await sender.settled()

    def took(self) -> list[tuple[str, str]]:
        """(phone, kind) of each push since the last call, sorted."""
        got = sorted((m["token"].removeprefix("token-"), m["data"]["k"]) for m in self.messages)
        self.messages.clear()
        return got

    def rings(self) -> list[tuple[str, int]]:
        """(phone, ``r``) of each alarm since the last call, sorted."""
        got = sorted(
            (m["token"].removeprefix("token-"), int(m["data"]["r"])) for m in self.messages if m["data"]["k"] == "alarm"
        )
        self.messages.clear()
        return got

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "google", "expires_in": 3600})
        assert request.url.path == "/v1/projects/musterdorf/messages:send"
        assert request.headers["authorization"] == "Bearer google"
        message = json.loads(request.content)["message"]
        name = message["token"].removeprefix("token-")
        while name in self.hangs:  # noqa: ASYNC110 — a test sets it anew
            await asyncio.sleep(0.01)
        if waiting := self.answers.get(name):
            code, body = waiting.pop(0)
            return httpx.Response(code, json=body)
        self.messages.append(message)
        if name in self.lost:
            await asyncio.sleep(3600)
        return httpx.Response(200, json={"name": "1"})
