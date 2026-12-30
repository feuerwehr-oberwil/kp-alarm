"""An invented station for the tests: its people, phones and files, and the settings of one test."""

import asyncio
import base64
import hashlib
import json
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app import restore
from app.admin import auth as admin_auth
from app.crew.auth import mint_invite
from app.keys import hash_secret
from app.main import app
from app.models import Device, Identity, Person, PhoneSession, Snapshot
from app.settings import Settings, settings
from app.station import files
from app.station.files import Release

FIXTURES = Path(__file__).parent / "fixtures"
PROVIDER = "musterdorf"
URL = "https://alarm.example.org"
SOURCE_KEY = "centre-key-0123456789-abcdefghij"  # gitleaks:allow
OTHER_SOURCE_KEY = "pager-key-0123456789-abcdefghijk"  # gitleaks:allow
PAYLOAD_KEY = base64.b64encode(bytes(range(32))).decode()
GOOD_CHECKS = {"notifications": True, "loud": True, "battery": True, "location": None}


def configure(monkeypatch: pytest.MonkeyPatch, **values: Any) -> None:
    """Other settings for one test, checked like those of the environment."""
    checked = Settings(**values)
    for name in values:
        monkeypatch.setattr(settings, name, getattr(checked, name))


def consumer(name: str, *rights: str) -> dict[str, Any]:
    """The value of ``consumer_keys`` for one program. Its key is ``key_of(name)``."""
    return {name: {"key": key_of(name), "rights": list(rights)}}


def key_of(name: str) -> str:
    return f"{name}-key-".ljust(32, "0")


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# --- people and phones ------------------------------------------------------------------------


async def person(db, name: str, external_id: str, *, rings: bool = False, **identities: str) -> Person:
    row = Person(display_name=name, is_active=True, rings=rings)
    db.add(row)
    await db.flush()
    for provider, ext in {PROVIDER: external_id, **identities}.items():
        db.add(Identity(person_id=row.id, provider=provider, external_id=ext))
    await db.commit()
    return row


def browser() -> AsyncClient:
    """A browser of its own."""
    return AsyncClient(transport=ASGITransport(app=app), base_url=URL)


async def sign_in(db, who: Person) -> AsyncClient:
    secret = (await mint_invite(db, who.id)).secret
    await db.commit()
    c = browser()
    r = await c.post("/api/crew/session", json={"invite": secret})
    assert r.status_code == 204, r.text
    return c


async def admin_browser(db, who: Person | None = None) -> AsyncClient:
    """Somebody with the mark ``admin``, signed in by a link. Without ``who``: one more person,
    whom nobody has to invite."""
    if who is None:
        who = Person(display_name="Muster Zora", is_active=True)
        db.add(who)
        await db.flush()
        await give_phone(db, who, "zora", muted=True)
    who.admin = True
    await db.flush()
    _, url = await admin_auth.new_link(db, who)
    await db.commit()
    c = browser()
    r = await c.post("/api/admin/session", json={"secret": url.partition("#")[2]})
    assert r.status_code == 204, r.text
    return c


def device(**over: Any) -> dict[str, Any]:
    """What a phone says when it registers."""
    return {
        "platform": "android",
        "push_token": f"token-{uuid.uuid4().hex}",
        "payload_key": PAYLOAD_KEY,
        "app_version": "1.1.0",
        "checks": GOOD_CHECKS,
        **over,
    }


async def give_phone(db, who: Person, name: str, **over: Any) -> Device:
    """A phone ``phone-<name>`` with the token ``token-<name>``, signed in."""
    session = PhoneSession(
        person_id=who.id, token_hash=hash_secret(name), expires_at=datetime.now(UTC) + timedelta(days=9)
    )
    db.add(session)
    await db.flush()
    row = Device(
        id=f"phone-{name}",
        person_id=who.id,
        session_id=session.id,
        **{**device(push_token=f"token-{name}"), "muted": False, "last_seen_at": datetime.now(UTC), **over},
    )
    db.add(row)
    await db.commit()
    return row


# --- the station's files ----------------------------------------------------------------------


def group(key: str, *members: str, kind: str = "alarm", codes: list[str] | None = None) -> dict[str, Any]:
    return {"key": key, "name": f"Gruppe {key}", "codes": codes or [], "kind": kind, "members": list(members)}


async def set_groups(db, groups: Iterable[dict[str, Any]]) -> None:
    """The groups as if a file had brought them. Members are ids of ``PROVIDER``."""
    doc = {"groups": [{"short": None, **g} for g in groups]}
    await db.merge(Snapshot(kind="groups", provider=PROVIDER, generated_at=datetime.now(UTC), doc=doc, people={}))
    await db.flush()
    await files.complete(db)
    await db.commit()


def publish(
    folder: Path,
    *,
    at: datetime | None = None,
    renewed: datetime | None = None,
    schemas: dict[str, str] | None = None,
    checked: Any = None,
    **kinds: Any,
) -> str:
    """Write a station folder: ``groups=[…]``, ``contacts=[…]``, ``agenda=[…]``, ``roster=[…]`` or raw bytes.
    ``at``: when the files were made; ``renewed``: the index, unless with them; ``checked``: the
    ``checked_at`` of each entry. Returns the path of the index."""
    stamp = (at or datetime.now(UTC)).isoformat()
    listed = []
    for kind, content in kinds.items():
        raw = content
        if not isinstance(content, bytes):
            field = {"groups": "groups", "contacts": "people", "agenda": "events", "roster": "people"}[kind]
            envelope = {"schema": f"{kind}-snapshot/1", "generated_at": stamp, "provider": PROVIDER}
            raw = json.dumps({**envelope, "complete": True, "count": len(content), field: content}).encode()
        (folder / f"{kind}.json").write_bytes(raw)
        listed.append(
            {
                "kind": kind,
                "path": f"{kind}.json",
                "schema": (schemas or {}).get(kind, f"{kind}-snapshot/1"),
                "sha256": hashlib.sha256(raw).hexdigest(),
                **({"checked_at": checked} if checked is not None else {}),
            }
        )
    made = renewed.isoformat() if renewed else stamp
    index = {"schema": "station-index/1", "generated_at": made, "provider": PROVIDER, "files": listed}
    (folder / "index.json").write_text(json.dumps(index))
    return str(folder / "index.json")


async def read_files(db, *, release: bool = False) -> dict[str, Any]:
    """Read the station's files; ``release``: as an admin who takes each one that is held."""
    detail = await files.run(db)
    for kind, seen in detail.items():
        if release and seen["state"] == "held":
            detail = await files.run(db, release=Release(kind=kind, sha256=seen["sha256"]))
    await db.commit()
    return detail


def invitation(who: Person | None = None, **over: Any) -> dict[str, Any]:
    """The body of one click on «Einladen»: one person, or everybody without a phone."""
    target = {"person_id": str(who.id)} if who else {"all_without_phone": True}
    return {"operation_id": str(uuid.uuid4()), **target, **over}


async def as_restored(db) -> None:
    """The database as if it came from a copy of now. The script goes whole, as ``psql`` sends it."""
    await db.execute(text("select 1"))  # begins the transaction
    raw = await (await db.connection()).get_raw_connection()
    await raw.driver_connection.execute(restore.after(datetime.now(UTC)))
    await db.commit()


async def until(done: Callable[[], Any]) -> None:
    for _ in range(500):
        if done():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError
