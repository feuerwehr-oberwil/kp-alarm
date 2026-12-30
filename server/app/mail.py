"""Handing mails to the station's own mail service. This server sends none itself.

``MAIL_URL`` is a service of the station: it gets one ``POST`` per person with the key ``MAIL_KEY``, and any 2xx means
it took the mail over. It writes the text for each ``purpose``: ``invitation`` and ``admin`` carry a link that signs
in, until ``expires_at``; ``phone_silent`` tells a member that nothing is heard of their phone, ``silent_phones`` an
admin of how many people that is so (``count``). A second mail with the same ``external_ref`` is dropped there. ⚠️ ``to`` and
``link`` never go into a log or an error text: the link signs a person in.
"""

import asyncio
import contextlib
import logging
from collections.abc import Coroutine, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal

import httpx

from .settings import settings

logger = logging.getLogger(__name__)

TIMEOUT_S = 8.0
#: For all mails of one call: the caller waits for the answer.
TOTAL_S = 45.0
AT_ONCE = 5
ATTEMPTS = 2


@dataclass(frozen=True)
class Mail:
    purpose: Literal["invitation", "admin", "phone_silent", "silent_phones"]
    external_ref: str
    to: str
    name: str
    link: str
    #: of a link that signs in
    expires_at: datetime | None = None
    #: ``silent_phones``: how many people
    count: int | None = None

    def body(self) -> dict[str, Any]:
        """Without what this mail does not have."""
        given = {k: v for k, v in asdict(self).items() if v is not None}
        return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in given.items()}


def available() -> bool:
    return bool(settings.mail_url and settings.mail_key and settings.public_url)


async def _send(client: httpx.AsyncClient, mail: Mail) -> bool:
    failure = ""
    for _ in range(ATTEMPTS):
        try:
            r = await client.post(
                settings.mail_url,
                json=mail.body(),
                headers={"Authorization": f"Bearer {settings.mail_key.get_secret_value()}"},
            )
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            failure = type(e).__name__
            continue
        if r.is_success:
            return True
        failure = f"HTTP {r.status_code}"
        if not r.is_server_error:
            break
    logger.warning("Link %s was not handed to the mail service: %s", mail.external_ref, failure)
    return False


async def send(mails: Sequence[Mail]) -> set[str]:
    """Hand the mails over and return the ``external_ref`` of each one the service took."""
    taken: set[str] = set()
    slots = asyncio.Semaphore(AT_ONCE)

    # No redirects: they would carry the key and the link to another address.
    async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:

        async def _one(mail: Mail) -> None:
            async with slots:
                if await _send(client, mail):
                    taken.add(mail.external_ref)

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(TOTAL_S):
                await asyncio.gather(*(_one(m) for m in mails))
    if len(taken) < len(mails):
        logger.warning("Links: the mail service took %d of %d", len(taken), len(mails))
    return taken


_later: set[asyncio.Task[None]] = set()


def later(work: Coroutine[Any, Any, object]) -> None:
    """Something with a mail in the background, when the time of the answer must not tell what it is."""

    async def run() -> None:
        try:
            await work
        except Exception as e:  # noqa: BLE001 – nobody waits for it, and the text can quote a row
            logger.error("A mail in the background failed: %s", type(e).__name__)

    task = asyncio.create_task(run())
    _later.add(task)
    task.add_done_callback(_later.discard)
