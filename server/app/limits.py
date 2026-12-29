"""Limits for what a stranger can call – how often, and how much – and who a request comes from."""

import ipaddress
import time

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import refusals
from .settings import settings

#: bytes of a request's body
BODY = 128 * 1024
#: for the ones that name many people, and for an alarm: it is never refused for the length of its text
LONG_BODY = 1024 * 1024
_LONG = ("/api/intake/", "/api/station/", "/api/admin/dispatch")

#: whose refusals carry a code
_CODED = ("/api/crew/", "/api/station/", "/api/admin/dispatch")


class BodyLimit:
    """Reads the whole body before anybody parses it, and answers 413 to one that is too long."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        limit = LONG_BODY if scope["path"].startswith(_LONG) else BODY
        body, more = bytearray(), True
        while more:
            message = await receive()
            if message["type"] != "http.request":  # the caller is gone
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > limit:
                coded = scope["path"].startswith(_CODED)
                detail = refusals.body("too_long", "Too long") if coded else "Too long"
                await JSONResponse({"detail": detail}, status.HTTP_413_CONTENT_TOO_LARGE)(scope, receive, send)
                return
        whole: Message | None = {"type": "http.request", "body": bytes(body), "more_body": False}

        async def replay() -> Message:
            nonlocal whole
            message, whole = whole, None
            return message or await receive()

        await self._app(scope, replay, send)


async def _invalid(request: Request, error: Exception) -> JSONResponse:
    """Where a request is wrong and why, without what it said: that can be a secret."""
    assert isinstance(error, RequestValidationError)  # noqa: S101
    errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in error.errors()]
    coded = request.url.path.startswith(_CODED)
    detail = refusals.body("invalid", "Diese Angaben sind ungültig", errors=errors) if coded else errors
    return JSONResponse({"detail": detail}, status.HTTP_422_UNPROCESSABLE_CONTENT)


def guard(app: FastAPI) -> None:
    app.add_middleware(BodyLimit)
    app.add_exception_handler(RequestValidationError, _invalid)


class Limiter:
    """A token bucket per key, in the memory of this process: ``burst`` at once, then ``per_second``."""

    def __init__(self, burst: float, per_second: float) -> None:
        self._burst, self._rate = burst, per_second
        self._left: dict[str, tuple[float, float]] = {}  # key → what is left, and when that was

    def check(self, key: str) -> None:
        """Take one, or 429 with the seconds until the next."""
        now = time.monotonic()
        left, then = self._left.get(key, (self._burst, now))
        left = min(self._burst, left + (now - then) * self._rate)
        if left < 1:
            self._left[key] = (left, now)
            wait = max(1, int((1 - left) / self._rate + 0.999))
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Bitte kurz warten", headers={"Retry-After": str(wait)}
            )
        self._left[key] = (left - 1, now)
        if len(self._left) > 10_000:
            full = [k for k, (n, t) in self._left.items() if n + (now - t) * self._rate >= self._burst]
            for k in full:
                del self._left[k]

    def reset(self) -> None:
        self._left.clear()


def _address(value: str) -> str | None:
    """One name per subscriber: IPv4 as it is, IPv6 by its /64, because a device picks the rest itself."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def client_ip(request: Request) -> str:
    """The key for a limit, never a permission.

    A caller can write anything into X-Forwarded-For. Each of our ``trusted_forwarded_hops`` proxies adds
    the peer it saw at the right end, so exactly that many entries from the right are believed. With no
    proxy, or a shorter list than promised, it is the peer itself."""
    peer = request.client.host if request.client else "unknown"
    hops = settings.trusted_forwarded_hops
    chain = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    seen = _address(chain[-hops]) if 0 < hops <= len(chain) else None
    return seen or _address(peer) or peer
