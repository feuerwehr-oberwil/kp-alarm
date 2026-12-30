"""Bring a copy of the database back (backup.py), into an EMPTY database:

    RESTORE_DATABASE_URL=postgresql://… python -m app.restore kp-alarm_….dump.age --key age-key.txt

``--check`` only proves that the copy can be read. It needs ``age`` and the client programs of PostgreSQL; the image
has them. All of it is one transaction: a restore that fails leaves the database empty.

The copy brings back what somebody ended since it was made. So admin sessions, sign-in links and open invitations
do not come back, and the database is marked as restored until an admin confirms it (admin/restored.py). With
``OLD_DATABASE_URL``, when the lost database can still be read, the command lists whom the copy is wrong about."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import make_url

from . import brand

NAME = re.compile(rf"{re.escape(brand.REPO)}_(\d{{4}}-\d\d-\d\dT\d{{6}}Z)\.dump\.age")
STAMP = "%Y-%m-%dT%H%M%SZ"
#: the row in ``door_states``
DOOR = "restored"

_TABLES = "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
_PEOPLE = """SELECT coalesce(json_object_agg(p.id, json_build_object('name', p.display_name, 'active', p.is_active,
  'phones', (SELECT coalesce(json_agg(s.token_hash), '[]') FROM phone_sessions s WHERE s.person_id = p.id))), '{}')
  FROM persons p"""


class BackupError(Exception):
    """A copy or a restore that did not work. Its text has no address and no secret."""


def copied_at(name: str) -> datetime:
    """When the copy with this file name was made."""
    if not (match := NAME.fullmatch(name)):
        raise BackupError(f"{name} is not the name of a copy ({brand.REPO}_….dump.age)")
    return datetime.strptime(match[1], STAMP).replace(tzinfo=UTC)


def pg_environment(url: str) -> dict[str, str]:
    """The environment for PostgreSQL's own programs. No password on a command line."""
    at = make_url(url)
    given = {
        "PGHOST": at.host,
        "PGPORT": at.port,
        "PGUSER": at.username,
        "PGPASSWORD": at.password,
        "PGDATABASE": at.database,
        "PGSSLMODE": at.query.get("sslmode") or at.query.get("ssl"),
    }
    return {**os.environ, **{name: str(value) for name, value in given.items() if value}}


def run(*command: str, url: str = "") -> str:
    """One program of the image, without a shell."""
    environment = pg_environment(url) if url else None
    try:
        done = subprocess.run(command, env=environment, stdin=subprocess.DEVNULL, capture_output=True)  # noqa: S603
    except FileNotFoundError:
        raise BackupError(f"{command[0]} is not installed") from None
    if done.returncode:
        raise BackupError(f"{command[0]}: {done.stderr.decode(errors='replace').strip()[:500]}")
    return done.stdout.decode()


def ask(url: str, sql: str) -> str:
    return run("psql", "--no-psqlrc", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", sql, url=url).strip()


def after(copied: datetime) -> str:
    """What a restored database must not bring back, and the mark on it. ⚠️ Whole names: the dump clears the search
    path."""
    return f"""
DELETE FROM public.admin_sessions;
DELETE FROM public.admin_links;
DELETE FROM public.invites WHERE used_at IS NULL;
DELETE FROM public.door_states WHERE door = '{DOOR}';
INSERT INTO public.door_states (door, last_attempt, last_success, detail)
  VALUES ('{DOOR}', now(), now(), '{{"copied_at": "{copied.isoformat()}"}}');
"""  # noqa: S608 – a time and a constant


def differences(copy: dict[str, Any], old: dict[str, Any]) -> dict[str, list[str]]:
    """Names of the people the copy is wrong about."""
    gone: dict[str, Any] = {"active": False, "phones": []}
    found: dict[str, list[str]] = {"left": [], "signed_out": [], "sign_in_again": []}
    for person_id, was in copy.items():
        now = old.get(person_id, gone)
        if was["active"] and not now["active"]:
            found["left"].append(was["name"])
        elif set(was["phones"]) - set(now["phones"]):
            found["signed_out"].append(was["name"])
    for person_id, now in old.items():
        if now["active"] and set(now["phones"]) - set(copy.get(person_id, gone)["phones"]):
            found["sign_in_again"].append(now["name"])
    return {why: sorted(names) for why, names in found.items()}


SAY = {
    "left": "Left the roster since. The station's files take them out again; check that they did",
    "signed_out": "A phone was signed out since, and is signed in again now. End it on the admin page if it was lost",
    "sign_in_again": "⚠️ Signed in since: this phone does NOT ring until its owner signs in again. Send a new link",
}


def report(copied: datetime, url: str, old_url: str) -> str:
    lines = [f"Restored: the database as it was on {copied:%d.%m.%Y %H:%M} UTC."]
    if not old_url:
        return "\n".join(
            [
                *lines,
                "Not known without OLD_DATABASE_URL: who left, signed out or signed in after that.",
                "⚠️ A phone that signed in after that does NOT ring until its owner signs in again.",
            ]
        )
    found = differences(json.loads(ask(url, _PEOPLE)), json.loads(ask(old_url, _PEOPLE)))
    for why, names in found.items():
        lines += [f"{SAY[why]}: {', '.join(names) or 'nobody'}"]
    return "\n".join(lines)


def restore(copy: Path, key: Path, url: str, old_url: str = "", *, check_only: bool = False) -> str:
    """Returns what to tell the person who runs it."""
    copied = copied_at(copy.name)
    if not check_only and ask(url, _TABLES) != "0":
        raise BackupError("refused: the target database already has tables")
    with tempfile.TemporaryDirectory() as folder:  # only its owner can read it
        dump, sql, then = (Path(folder) / name for name in ("db.dump", "db.sql", "after.sql"))
        run("age", "--decrypt", "--identity", str(key), "--output", str(dump), str(copy))
        run("pg_restore", "--no-owner", "--no-acl", f"--file={sql}", str(dump))
        if check_only:
            return f"The copy of {copied:%d.%m.%Y %H:%M} UTC can be read. Nothing restored."
        then.write_text(after(copied))
        once = ("--no-psqlrc", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-o", os.devnull)
        run("psql", *once, "-f", str(sql), "-f", str(then), url=url)
    return report(copied, url, old_url)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.restore", description="Restore a copy of the database.")
    parser.add_argument("copy", type=Path, help="the file from the backup folder, under its own name")
    parser.add_argument("--key", required=True, type=Path, help="the file with the private age key")
    parser.add_argument("--check", action="store_true", help="only prove that the copy can be read")
    given = parser.parse_args()
    url = os.environ.get("RESTORE_DATABASE_URL", "")
    if not url and not given.check:
        parser.error("set RESTORE_DATABASE_URL to the empty database")
    try:
        print(restore(given.copy, given.key, url, os.environ.get("OLD_DATABASE_URL", ""), check_only=given.check))
    except (BackupError, OSError) as e:
        sys.exit(f"Restore stopped: {e}")


if __name__ == "__main__":
    main()
