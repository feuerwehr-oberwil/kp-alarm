"""Every night a copy of the database outside the host: dumped, encrypted, and put into a folder on SharePoint.

The server has only the PUBLIC key of ``age``: whoever takes the server cannot read a copy, and without the private
key nobody can. One file per night, whole or not there. The way back is restore.py."""

import asyncio
import logging
import re
import subprocess
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import brand, doors, ringing
from .db import sessions
from .models import DoorState
from .restore import NAME, STAMP, BackupError, copied_at, pg_environment
from .settings import BackupFolder, settings

logger = logging.getLogger(__name__)

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
#: its row in ``door_states``
DOOR = "backup"

#: The hours of the night, in the station's time zone. One attempt in each until one works.
NIGHT = range(1, 5)
AGAIN = timedelta(minutes=50)
#: How long a copy counts as the one of tonight.
FRESH = timedelta(hours=20)
#: Without a copy for this long it is no single bad night: IT hears of it, and again after NOTICE_AGAIN.
LATE = timedelta(hours=44)
NOTICE_AGAIN = timedelta(days=7)

#: Every copy of the last KEEP days, and the first one of each month for a year.
KEEP = timedelta(days=30)
KEEP_MONTHLY = timedelta(days=366)
#: What SharePoint takes in one request.
MAX_BYTES = 250_000_000
DUMP_LIMIT_S = 900


def dump(url: str, recipient: str, to: Path) -> None:
    """``pg_dump`` straight into ``age``: no readable copy touches the disk."""
    command = ["pg_dump", "--no-password", "--format=custom", "--lock-wait-timeout=60s"]
    with tempfile.TemporaryFile() as said:
        try:
            with subprocess.Popen(command, env=pg_environment(url), stdout=subprocess.PIPE, stderr=said) as source:  # noqa: S603
                try:
                    age = subprocess.run(  # noqa: S603
                        ["age", "--encrypt", "--recipient", recipient, "--output", str(to)],  # noqa: S607
                        stdin=source.stdout,
                        stderr=said,
                        timeout=DUMP_LIMIT_S,
                    )
                except BaseException:
                    source.kill()
                    raise
        except FileNotFoundError as e:
            raise BackupError(f"{e.filename} is not installed") from None
        except subprocess.TimeoutExpired:
            raise BackupError("the dump took too long") from None
        if source.returncode or age.returncode:
            said.seek(0)
            raise BackupError(f"the dump failed: {said.read(300).decode(errors='replace').strip()}")


class Folder:
    """The folder for the copies, by its ids: the program that signs in here may open this one folder only."""

    def __init__(self, client: httpx.AsyncClient, at: BackupFolder) -> None:
        self._client = client
        self._at = at
        self._items = f"{GRAPH}/drives/{at.drive_id}/items"
        self._headers: dict[str, str] = {}

    async def _ask(self, what: str, method: str, url: str, **more: Any) -> httpx.Response:
        try:
            answer = await self._client.request(method, url, headers=self._headers, **more)
        except httpx.HTTPError as e:
            raise BackupError(f"{what}: {type(e).__name__}") from None
        if not answer.is_success:
            # Only Microsoft's own number, never its text: that can repeat the request.
            reason = re.search(r"AADSTS\d+", answer.text)
            raise BackupError(f"{what}: HTTP {answer.status_code}{f' {reason[0]}' if reason else ''}")
        return answer

    async def sign_in(self) -> None:
        answer = await self._ask(
            "sign-in",
            "POST",
            f"{LOGIN}/{self._at.tenant_id}/oauth2/v2.0/token",
            data={
                "client_id": self._at.client_id,
                "client_secret": self._at.client_secret.get_secret_value(),
                "grant_type": "client_credentials",
                "scope": "https://graph.microsoft.com/.default",
            },
        )
        self._headers = {"Authorization": f"Bearer {answer.json()['access_token']}"}

    async def put(self, name: str, content: bytes) -> None:
        answer = await self._ask(
            "upload", "PUT", f"{self._items}/{self._at.folder_id}:/{name}:/content", content=content
        )
        if answer.json().get("size") != len(content):
            raise BackupError("upload: not all of it arrived")

    async def copies(self) -> dict[str, str]:
        """Name → id of each copy. Any other file in the folder is not ours."""
        found: dict[str, str] = {}
        url = f"{self._items}/{self._at.folder_id}/children?$select=id,name&$top=999"
        while url:
            page = (await self._ask("list", "GET", url)).json()
            found |= {item["name"]: item["id"] for item in page["value"] if NAME.fullmatch(item["name"])}
            url = page.get("@odata.nextLink", "")
        return found

    async def delete(self, item_id: str) -> None:
        await self._ask("delete", "DELETE", f"{self._items}/{item_id}")


def too_old(names: Iterable[str], now: datetime) -> list[str]:
    """The copies that KEEP and KEEP_MONTHLY do not cover any more."""
    made = {name: copied_at(name) for name in sorted(names)}
    first = {f"{at:%Y-%m}": name for name, at in reversed(made.items())}
    return [name for name, at in made.items() if now - at > (KEEP_MONTHLY if name in first.values() else KEEP)]


async def take(client: httpx.AsyncClient, at: BackupFolder, now: datetime) -> str:
    """Make one copy, then remove the ones that are too old. Returns its name."""
    name = f"{brand.REPO}_{now.astimezone(UTC):{STAMP}}.dump.age"
    folder = Folder(client, at)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / name
        await asyncio.to_thread(dump, settings.database_url, at.age_recipient, path)
        if path.stat().st_size > MAX_BYTES:
            raise BackupError("the copy is too large for one upload")
        await folder.sign_in()
        await folder.put(name, path.read_bytes())
    try:
        copies = await folder.copies()
        for old in too_old(copies, now):
            await folder.delete(copies[old])
    except BackupError as e:  # tonight's copy is there; the next night cleans up
        logger.error("Old copies not removed: %s", e)
    return name


async def tick(client: httpx.AsyncClient | None = None, now: datetime | None = None) -> None:
    """Each minute: make the copy of tonight when there is none yet."""
    at, now = settings.offsite_backup, now or datetime.now(UTC)
    if at is None or now.astimezone(ZoneInfo(settings.time_zone)).hour not in NIGHT:
        return
    async with sessions() as db:
        door = await db.get(DoorState, DOOR)
    last = door.last_success if door else None
    if door and (now - door.last_attempt < AGAIN or (last and now - last < FRESH)):
        return
    detail, error = {}, None
    try:
        async with client or httpx.AsyncClient(timeout=120) as http:
            detail = {"name": await take(http, at, now)}
        logger.info("Copy of the database: %s", detail["name"])
    except Exception as e:  # noqa: BLE001 – the text of any other error can quote anything
        error = str(e) if isinstance(e, BackupError) else type(e).__name__
        logger.error("No copy of the database: %s", error)
        detail = dict(door.detail) if door else {}
        told = detail.get("told_at")
        late = last is None or now - last > LATE
        if late and (told is None or now - datetime.fromisoformat(told) > NOTICE_AGAIN):
            text = "Die nächtliche Sicherung der Datenbank gelingt nicht. Der Grund steht im Protokoll des Servers."
            if await ringing.ThisStation().tell(text):
                detail["told_at"] = now.isoformat()
    async with sessions.begin() as db:
        await doors.came(db, DOOR, error=error, detail=detail)
