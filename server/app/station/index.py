"""Reading the station's files: one folder, whose ``index.json`` lists each file by kind.

A listed file is read only when it is the one the index promised (its sha256), and never from outside the
folder: a path has no «..» and no address of its own, and a redirect that leaves the folder is refused, because
the token and the station's data belong to that one place.

⚠️ No error here names the address, the token or a value of a file: admins see it, and logs keep it.
"""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from ..settings import settings

MAX_BYTES = 5_000_000
#: for one whole file, however slowly it comes
LIMIT_S = 30.0
#: how far the clock of a publisher may run ahead
FUTURE = timedelta(minutes=5)

Provider = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,31}$")]
#: segments of letters, digits, «.», «_» and «-», none of them «.» or «..»
RelativePath = Annotated[
    str,
    Field(
        max_length=300,
        pattern=r"^(?:[A-Za-z0-9_-]|\.+[A-Za-z0-9_-])[A-Za-z0-9._-]*(?:/(?:[A-Za-z0-9_-]|\.+[A-Za-z0-9_-])[A-Za-z0-9._-]*)*$",
    ),
]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


#: What is wrong with a file. The page makes the sentence of it, with the numbers.
Problem = Literal[
    "unreadable",  # {status} when the publisher's server gave one
    "needs_https",  # a token goes over https:// only
    "too_large",
    "invalid",
    "not_as_listed",  # another checksum than in the index
    "other_version",  # of the format
    "future",
    "older",
    "shrinks",  # {lost, before}
    "group_gone",
    "group_empty",
    "group_kind",  # it was an alarm group, a function or a test, and is another of them now
    "nobody_left",
    "unclear",  # {entries} of the roster that fit nobody for sure
]


class SourceError(ValueError):
    """A file could not be read. The text is for the log and for IT."""

    def __init__(self, code: Problem, reason: str, **numbers: int) -> None:
        super().__init__(reason)
        self.code = code
        self.numbers = numbers


def _time_or_none(value: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return at if at and at.tzinfo and at <= datetime.now(UTC) + FUTURE else None


class IndexFile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,31}$")
    path: RelativePath
    #: the contract the file is written to, e.g. ``roster-snapshot/1``
    schema_: str = Field(alias="schema", max_length=64)
    sha256: Sha256
    #: When the publisher last found this file to be true; it need not write the file again for that. A value that is
    #: no time with a zone, or of the future, is as good as none.
    checked_at: Annotated[datetime | None, BeforeValidator(_time_or_none)] = None


class Index(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schema_: Literal["station-index/1"] = Field(alias="schema")
    generated_at: AwareDatetime
    provider: Provider
    files: list[IndexFile] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def _one_per_kind(self) -> "Index":
        if len({f.kind for f in self.files}) != len(self.files):
            raise ValueError("a kind is listed twice")
        return self

    def entry(self, kind: str) -> IndexFile | None:
        return next((f for f in self.files if f.kind == kind), None)


class _Folder(httpx.AsyncHTTPTransport):
    """Refuses every request outside the folder of the index. httpx asks it again for each redirect."""

    def __init__(self, index_url: str) -> None:
        super().__init__()
        self._folder = httpx.URL(index_url).join(".")

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url, folder = request.url, self._folder
        same_origin = (url.scheme, url.host, url.port) == (folder.scheme, folder.host, folder.port)
        # ``path`` is decoded, so «%2e%2e» counts as well
        if not same_origin or not url.path.startswith(folder.path) or ".." in url.path.split("/"):
            raise httpx.TransportError("outside the station's folder")
        return await super().handle_async_request(request)


def configured() -> bool:
    return bool(settings.station_index_url)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def why(error: ValidationError) -> str:
    """The first problem of a file: the place and the rule, never the value."""
    first = error.errors(include_input=False, include_url=False)[0]
    return f"{'.'.join(map(str, first['loc'])) or '(root)'}: {first['type']}"


def _is_url(source: str) -> bool:
    return source.startswith(("https://", "http://"))


def resolve(path: str) -> str:
    """Where a listed file lies. ``path`` is a ``RelativePath``."""
    source = settings.station_index_url
    return str(httpx.URL(source).join(path)) if _is_url(source) else str(Path(source).parent / path)


async def read(source: str) -> bytes:
    """The bytes of a file of the folder, or SourceError. ⚠️ Without an open transaction: it can take LIMIT_S."""
    if not _is_url(source):
        try:
            if Path(source).stat().st_size > MAX_BYTES:  # noqa: ASYNC240 – one call, of a local file
                raise SourceError("too_large", "the file is too large")
            return await asyncio.to_thread(Path(source).read_bytes)
        except OSError as e:
            raise SourceError("unreadable", f"file not readable ({type(e).__name__})") from None
    headers = {}
    if token := settings.station_index_token.get_secret_value():
        if not source.startswith("https://"):
            raise SourceError("needs_https", "a token goes over https:// only")
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with (
            asyncio.timeout(LIMIT_S),
            httpx.AsyncClient(
                timeout=LIMIT_S, follow_redirects=True, transport=_Folder(settings.station_index_url)
            ) as client,
            client.stream("GET", source, headers=headers) as response,
        ):
            if response.status_code != 200:
                raise SourceError("unreadable", f"HTTP {response.status_code}", status=response.status_code)
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise SourceError("too_large", "the file is too large")
            return bytes(raw)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as e:
        raise SourceError("unreadable", f"not readable ({type(e).__name__})") from None


async def read_index() -> Index:
    raw = await read(settings.station_index_url)
    try:
        return Index.model_validate_json(raw)
    except ValidationError as e:
        raise SourceError("invalid", f"the index is not valid at {why(e)}") from None


async def read_entry(entry: IndexFile) -> bytes:
    raw = await read(resolve(entry.path))
    if digest(raw) != entry.sha256:
        raise SourceError("not_as_listed", f"the {entry.kind} file is not the one the index lists")
    return raw
