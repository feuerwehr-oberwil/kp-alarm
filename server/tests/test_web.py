"""What stands around every answer: writes from other pages, the headers, the built web part, the callers' limits."""

import pytest
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient

from app import web
from app.limits import Limiter, client_ip
from tests.support import URL, admin_browser, configure, person, sign_in


@pytest.mark.parametrize(
    ("headers", "taken"),
    [
        ({"Origin": URL}, True),
        ({}, True),
        ({"Origin": "https://evil.example.org"}, False),
        ({"Origin": "null"}, False),
        ({"Sec-Fetch-Site": "same-site"}, False),
    ],
)
async def test_another_page_cannot_write_with_a_session(db, headers, taken):
    who = await person(db, "Muster Anna", "1")
    for page, path in (
        (await admin_browser(db, who), "/api/admin/session"),
        (await sign_in(db, who), "/api/crew/session"),
    ):
        assert (await page.delete(path, headers=headers)).status_code == (204 if taken else 403)


async def test_the_built_pages_and_nothing_beside_them(tmp_path):
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<script>start()</script>member")
    (root / "admin.html").write_text("admin")
    (root / "assets/a.js").write_text("js")
    (tmp_path / "secret").write_text("secret")
    app = FastAPI()
    web.serve(app, root)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=URL) as c:
        for path, text in (("/", "member"), ("/crew", "member"), ("/admin", "admin"), ("/admin/people", "admin")):
            assert text in (await c.get(path)).text
        assert "immutable" in (await c.get("/assets/a.js")).headers["cache-control"]
        assert "secret" not in (await c.get("/%2e%2e/secret")).text
        assert (await c.get("/api/nothing")).status_code == 404
        assert (await c.get("/assets/of-an-older-build.js")).status_code == 404
    policy = web._policy(root)
    assert "'sha256-" in policy and "'unsafe-inline'" not in policy.split("style-src")[0]


async def test_a_body_is_limited_before_it_is_read(client, monkeypatch):
    async def chunks():
        for _ in range(3):
            yield b"x" * 60_000

    for body in (b"x" * 200_000, chunks()):
        r = await client.post("/api/crew/session", content=body)
        assert (r.status_code, r.json()["detail"]["code"]) == (413, "too_long")
    # an alarm may be longer
    r = await client.put("/api/intake/alarms/A-1", content=b"x" * 200_000)
    assert r.status_code == 403
    assert (await client.put("/api/intake/alarms/A-1", content=b"x" * 2_000_000)).status_code == 413


async def test_a_refused_request_is_not_quoted(client):
    r = await client.post("/api/crew/session", json={"invite": "too-short-secret"})
    assert (
        r.status_code == 422 and "secret" not in r.text and r.json()["detail"]["errors"][0]["loc"] == ["body", "invite"]
    )


def _request(peer: str, forwarded: str | None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1), "headers": headers})


@pytest.mark.parametrize(
    ("hops", "forwarded", "want"),
    [
        (0, "192.0.2.9", "198.51.100.1"),
        (1, "192.0.2.9, 203.0.113.5", "203.0.113.5"),
        (2, "192.0.2.9, 203.0.113.5", "192.0.2.9"),
        (2, "203.0.113.5", "198.51.100.1"),
        (1, "not an address", "198.51.100.1"),
        (1, "2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ],
)
def test_a_caller_does_not_choose_their_own_address(monkeypatch, hops, forwarded, want):
    configure(monkeypatch, trusted_forwarded_hops=hops)
    assert client_ip(_request("198.51.100.1", forwarded)) == want


def test_a_limit_is_per_caller():
    limiter = Limiter(2, 0.001)
    for _ in range(2):
        limiter.check("a")
    with pytest.raises(HTTPException) as refused:
        limiter.check("a")
    assert refused.value.status_code == 429 and int(refused.value.headers["Retry-After"]) > 1
    limiter.check("b")
