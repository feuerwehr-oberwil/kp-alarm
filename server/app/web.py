"""What goes around every answer – who may write, and the headers – and the built web part."""

import base64
import hashlib
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse

from .admin.auth import COOKIE as ADMIN_COOKIE
from .crew.auth import CREW_COOKIE
from .settings import settings

_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", re.DOTALL)


def _policy(web: Path | None) -> str:
    """Scripts of our own only, plus the inline ones of the built pages by their hash. Pictures and map data
    come from map services."""
    pages = web.glob("*.html") if web else ()
    inline = {
        base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        for page in pages
        for script in _INLINE_SCRIPT.findall(page.read_text())
    }
    scripts = " ".join(["'self'", "'wasm-unsafe-eval'", *(f"'sha256-{h}'" for h in sorted(inline))])
    return (
        f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; "
        "font-src 'self' data:; connect-src 'self' https:; worker-src 'self' blob:; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )


def _foreign(request: Request) -> bool:
    """A write with a session cookie from a page of another origin. ``SameSite`` stops most of them, but not
    one of a neighbour under the same domain. Programs send no ``Origin``."""
    if request.method in ("GET", "HEAD", "OPTIONS") or not {CREW_COOKIE, ADMIN_COOKIE} & request.cookies.keys():
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site", "none") not in ("same-origin", "none")
    host = request.headers.get("host", "")
    return origin.lower() not in {settings.public_url.lower(), f"https://{host}".lower(), f"http://{host}".lower()}


def guard(app: FastAPI) -> None:
    policy = _policy(settings.web_dir)

    @app.middleware("http")
    async def around(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if _foreign(request):
            return JSONResponse({"detail": "Anfrage von einer fremden Herkunft"}, status.HTTP_403_FORBIDDEN)
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("Content-Security-Policy", policy)
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        if settings.public_url.startswith("https://"):
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/"):
            headers.setdefault("Cache-Control", "no-store")
        return response


def serve(app: FastAPI, web: Path) -> None:
    """The built web part. A path without a file is a page: ``admin.html`` under /admin if there is one, else
    ``index.html``."""
    root = web.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            forever = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if forever else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            # an open page of an older build asks for it: a page in its place would not run as a script
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        admin = root / "admin.html"
        name = admin if path.split("/")[0] == "admin" and admin.exists() else root / "index.html"
        return FileResponse(name, headers={"Cache-Control": "no-cache"})
