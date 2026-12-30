"""The folder for the copies, on this machine's disk behind an ``httpx`` transport."""

import json
from pathlib import Path
from urllib.parse import unquote

import httpx

AT = {
    "name": "musterdorf",
    "tenant_id": "tenant",
    "client_id": "client",
    "client_secret": "a-secret-of-the-program",
    "drive_id": "b!drive",
    "folder_id": "folder",
    "age_recipient": "age1" + "q" * 58,
}
ITEMS = "/v1.0/drives/b!drive/items/"


class SharePoint:
    """``refuses``: the sign-in fails, with a text that nobody may repeat. ``takes``: at most so many bytes of a file."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.refuses = False
        self.takes: int | None = None

    def names(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir())

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        if request.url.host == "login.microsoftonline.com":
            if self.refuses:
                return httpx.Response(401, json={"error_description": "AADSTS7000222: expired a-secret-of-the-program"})
            return httpx.Response(200, json={"access_token": "token"})
        assert request.headers["authorization"] == "Bearer token"
        path = unquote(request.url.path).removeprefix(ITEMS)
        if request.method == "PUT":
            name = path.removeprefix("folder:/").removesuffix(":/content")
            assert request.url.params["@microsoft.graph.conflictBehavior"] == "fail"
            if (self.root / name).exists():
                return httpx.Response(409)
            # what is cut on the way
            (self.root / name).write_bytes(request.content[: self.takes])
            return httpx.Response(201, json={})
        if request.method == "DELETE":
            (self.root / bytes.fromhex(path).decode()).unlink()
            return httpx.Response(204)
        assert path == "folder/children"
        # one file per page
        at = int(request.url.params.get("skip", "0"))
        names = self.names()
        page = {
            "value": [
                {"name": n, "id": n.encode().hex(), "size": (self.root / n).stat().st_size} for n in names[at : at + 1]
            ]
        }
        if at + 1 < len(names):
            page["@odata.nextLink"] = str(request.url.copy_set_param("skip", at + 1))
        return httpx.Response(200, content=json.dumps(page))
