"""Firebase Cloud Messaging, HTTP v1: one push to one phone.

Google signs in a service account with a JWT that the account's own key signs; the answer is
an access token for one hour. `warm` gets it before an alarm needs it.
Tokens, keys and Google's texts never reach the log: an error is named by its type.
"""

import asyncio
import base64
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
SEND_HOST = "https://fcm.googleapis.com"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# A token with less life than this is replaced by `warm`, in quiet times.
WARM_S = 20 * 60
RETRY_FIRST_S = 0.5
RETRY_MAX_S = 4.0
# With these Google never saw the push.
NOT_ASKED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class Fcm:
    """Sends through one service account. Raises ValueError for an unusable account."""

    def __init__(self, service_account: str, client: httpx.AsyncClient):
        try:
            account = json.loads(service_account)
            self._email: str = account["client_email"]
            self._key: str = account["private_key"]
            self._url = f"{SEND_HOST}/v1/projects/{account['project_id']}/messages:send"
        except (ValueError, KeyError, TypeError):
            raise ValueError("FCM_SERVICE_ACCOUNT is not a service account JSON") from None
        self._client = client
        self._token = ""
        self._expires = 0.0
        self._fetching: asyncio.Task[None] | None = None

    @property
    def signed_in(self) -> bool:
        """Google took this account at least once."""
        return bool(self._token)

    @property
    def token_valid(self) -> bool:
        """A push could go out now."""
        return bool(self._token) and self._expires > time.time()

    def _assertion(self) -> str:
        """The signed JWT. Reading the key takes some milliseconds: call it in a thread."""

        def part(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

        now = int(time.time())
        claims = {
            "iss": self._email,
            "scope": SCOPE,
            "aud": TOKEN_URL,
            "iat": now,
            "exp": now + 3600,
        }
        head = part(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        signed = f"{head}.{part(json.dumps(claims).encode())}"
        key = serialization.load_pem_private_key(self._key.encode(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("the key of the service account is not an RSA key")
        return f"{signed}.{part(key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256()))}"

    async def _fetch_token(self) -> None:
        response = await self._client.post(
            TOKEN_URL,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": await asyncio.to_thread(self._assertion),
            },
        )
        response.raise_for_status()
        answer = response.json()
        self._token = answer["access_token"]
        self._expires = time.time() + float(answer["expires_in"])

    async def warm(self, left_s: float = WARM_S) -> None:
        """Get a new token when the one we have ends within `left_s`. Callers at the same
        time share one request."""
        if self._token and self._expires - time.time() > left_s:
            return
        if self._fetching is None or self._fetching.done():
            self._fetching = asyncio.create_task(self._fetch_token())
        await asyncio.shield(self._fetching)

    async def send(
        self, message: Callable[[], Awaitable[dict[str, Any] | None]], deadline: float
    ) -> tuple[str, int | None]:
        """(outcome, HTTP status): `sent`, `dead_token` (the app is gone from the phone),
        `failed` or `timeout`. Tries again after 429, 5xx and network errors, but starts no try
        after `deadline` (time.monotonic). The caller ends a try that hangs. `message` is asked
        right before each try, and None ends it: the phone is not this person's any more."""
        delay = RETRY_FIRST_S
        while time.monotonic() < deadline:
            try:
                await self.warm(left_s=60)
                if time.monotonic() >= deadline:
                    break
                if (body := await message()) is None:
                    return "failed", None
                response = await self._client.post(
                    self._url, json=body, headers={"Authorization": f"Bearer {self._token}"}
                )
                status = response.status_code
                if status == 200:
                    return "sent", status
                if _unregistered(response):
                    return "dead_token", status
                if status == 401:
                    self._expires = 0.0
                elif status != 429 and status < 500:
                    return "failed", status
            except httpx.HTTPError:
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX_S)
        return "timeout", None

    async def once(self, body: dict[str, Any]) -> Literal["sent", "failed", "waiting", "unsure"]:
        """One try of a push that must not come twice; the caller has called `warm`. `waiting`: Google did not take it.
        `unsure`: it can have it, also when something between Google and us says 5xx."""
        try:
            response = await self._client.post(self._url, json=body, headers={"Authorization": f"Bearer {self._token}"})
        except NOT_ASKED:
            return "waiting"
        except httpx.HTTPError:
            return "unsure"
        status = response.status_code
        if status == 401:
            self._expires = 0.0
        if status in (401, 429):
            return "waiting"
        return "sent" if status == 200 else "unsure" if status >= 500 else "failed"


def _unregistered(response: httpx.Response) -> bool:
    if response.status_code != 404:
        return False
    try:
        details = response.json()["error"]["details"]
        return any(d.get("errorCode") == "UNREGISTERED" for d in details)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
