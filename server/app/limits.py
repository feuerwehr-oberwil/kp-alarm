"""Rate limits for what a stranger can call, and who a request comes from."""

import ipaddress
import time

from fastapi import HTTPException, Request, status

from .settings import settings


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
