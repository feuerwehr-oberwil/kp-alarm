"""Bearer keys, the hashes of random secrets, and the cookies that hold one."""

import hashlib
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import Response

from .settings import settings


def hash_secret(secret: str) -> str:
    # 256 random bits: nothing to stretch, unlike a PIN
    return hashlib.sha256(secret.encode()).hexdigest()


def matches(given: str | None, expected: str) -> bool:
    """Constant time. As bytes: ``compare_digest`` raises on a ``str`` with an umlaut."""
    return bool(given and expected) and secrets.compare_digest((given or "").encode(), expected.encode())


def bearer(authorization: str | None) -> str | None:
    return authorization[7:].strip() if authorization and authorization[:7].lower() == "bearer " else None


def set_cookie(
    response: Response, name: str, secret: str, ttl: timedelta, path: str, samesite: Literal["lax", "strict"]
) -> None:
    """``path``: the browser sends it nowhere else."""
    response.set_cookie(
        name,
        secret,
        max_age=int(ttl.total_seconds()),
        path=path,
        httponly=True,
        samesite=samesite,
        # http is for a developer's own machine only (settings.py · ``public_url``)
        secure=not settings.public_url.startswith("http://"),
    )
