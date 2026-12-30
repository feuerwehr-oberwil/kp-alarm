"""Bring a copy of the database back (backup.py), into an EMPTY database:

    RESTORE_DATABASE_URL=postgresql://… python -m app.restore kp-alarm_<name>_….dump.age --key age-key.txt

``--check`` only proves that the copy can be read. It needs ``age`` and the client programs of PostgreSQL; the image
has them. All of it is one transaction: a restore that fails leaves the database empty.

The copy brings back what somebody ended since it was made. So admin sessions, sign-in links and open invitations
do not come back, no push that waited goes out, and the database is marked as restored until an admin confirms it (admin/restored.py). With
``OLD_DATABASE_URL``, when the lost database can still be read, the command lists whom the copy is wrong about."""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import make_url
from sqlalchemy.exc import ArgumentError

from . import brand

NAME = re.compile(rf"{re.escape(brand.REPO)}_[a-z0-9-]+_(\d{{4}}-\d\d-\d\dT\d{{6}}Z)\.dump\.age")
STAMP = "%Y-%m-%dT%H%M%SZ"
#: the row in ``door_states``
DOOR = "restored"
#: outbox.py · ``RESTORED``
OUTBOX = "outbox:restored"
#: migrate.py · ``LOCK``: a server that starts and a restore wait for each other. That module needs the server's settings
LOCK = 0x4B50414D
LIMIT_S = 60

_TABLES = "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
_PEOPLE = """SELECT coalesce(json_object_agg(p.id, json_build_object('name', p.display_name, 'active', p.is_active,
  'phones', (SELECT coalesce(json_agg(s.token_hash), '[]') FROM phone_sessions s WHERE s.person_id = p.id))), '{}')
  FROM persons p"""


#: What a program of PostgreSQL or ``age`` can say without quoting data.
REASONS = (
    "server version mismatch",
    "password authentication failed",
    "connection refused",
    "could not translate host name",
    "timeout expired",
    "does not exist",
    "no identity matched",
    "no such file",
    "permission denied",
    "no space left",
    "canceling statement due to lock timeout",
    "the database has tables",
)


class BackupError(Exception):
    """A copy or a restore that did not work. Its text has no address and no secret. ``code``: of the program."""

    code = 0


def copied_at(name: str) -> datetime:
    """When the copy with this file name was made."""
    if not (match := NAME.fullmatch(name)):
        raise BackupError(f"{name} is not the name of a copy ({brand.REPO}_<name>_….dump.age)")
    return datetime.strptime(match[1], STAMP).replace(tzinfo=UTC)


def pg_environment(url: str) -> dict[str, str]:
    """The environment for PostgreSQL's own programs. No password on a command line, and nothing from the environment
    of the caller: a part that is missing would lead to another database."""
    try:
        at = make_url(url)
    except ArgumentError:
        raise BackupError("the address of the database cannot be read") from None
    if not (at.host and at.database):
        raise BackupError("the address of the database needs a host and a name")
    given = {
        "PGHOST": at.host,
        "PGPORT": at.port,
        "PGUSER": at.username,
        "PGPASSWORD": at.password,
        "PGDATABASE": at.database,
        "PGSSLMODE": at.query.get("sslmode") or at.query.get("ssl"),
        "PGCONNECT_TIMEOUT": 10,
    }
    ours = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
    return {**ours, **{name: str(value) for name, value in given.items() if value}}


def failed(program: str, said: bytes) -> BackupError:
    """⚠️ What a program says can quote a row, so only a reason that is known is passed on."""
    known = [reason for reason in REASONS if reason.lower().encode() in said.lower()]
    return BackupError(f"{program} failed: {known[0] if known else 'for a reason it alone knows'}")


def run(*command: str, url: str = "", limit_s: float | None = None) -> str:
    """One program of the image, without a shell."""
    environment = pg_environment(url) if url else None
    try:
        done = subprocess.run(  # noqa: S603
            command, env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=limit_s
        )
    except FileNotFoundError:
        raise BackupError(f"{command[0]} is not installed") from None
    except subprocess.TimeoutExpired:
        raise BackupError(f"{command[0]} took too long") from None
    if done.returncode:
        error = failed(command[0], done.stderr)
        error.code = done.returncode
        raise error
    return done.stdout.decode()


def ask(url: str, sql: str) -> str:
    return run("psql", "--no-psqlrc", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", sql, url=url, limit_s=LIMIT_S).strip()


#: Before the copy, in its transaction: nobody else fills this database meanwhile.
BEFORE = f"""
SET LOCAL lock_timeout = '{LIMIT_S}s';
SELECT pg_advisory_xact_lock({LOCK});
DO $$ BEGIN IF ({_TABLES}) > 0 THEN RAISE EXCEPTION 'the database has tables'; END IF; END $$;
"""


def after(copied: datetime) -> str:
    """What a restored database must not bring back, and the mark on it. No push of the copy goes out, also no Mitteilung,
    no phone rings again for its alarms, and no notice comes about them. The lost server may have told members of their Termine since: the
    first file with Termine tells nothing, and there is no reminder on this day. ⚠️ Whole names: the dump clears the search path. And only
    what the oldest copy has too, or a look before."""
    return f"""
UPDATE public.send_pushes SET outcome = 'expired' WHERE outcome = 'pending';
UPDATE public.send_alarms SET due_at = NULL, data = data || '{{"check_at": null, "rings": 1}}';
DO $$ BEGIN IF to_regclass('public.outbox') IS NOT NULL THEN
  UPDATE public.outbox SET state = 'expired', title = '', text = '', before = '{{}}' WHERE state IN ('waiting', 'sending');
END IF; END $$;
DELETE FROM public.admin_sessions;
DELETE FROM public.admin_links;
DELETE FROM public.invites WHERE used_at IS NULL;
DELETE FROM public.door_states WHERE door IN ('{DOOR}', '{OUTBOX}');
INSERT INTO public.door_states (door, last_attempt, last_success, detail)
  VALUES ('{DOOR}', now(), now(), '{{"copied_at": "{copied.isoformat()}"}}'),
  ('{OUTBOX}', now(), now(), '{{"agenda": true}}');
"""  # noqa: S608 – a time and constants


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


ENDED = "Ended: every sign-in to the admin page, every link to it, every open invitation. No waiting push goes out."


UNKNOWN = """Unknown whether it is restored. Wait a minute, then look for the marker in the target:
  psql "$RESTORE_DATABASE_URL" -c "SELECT detail FROM door_states WHERE door = 'restored'"
One row: it is restored. «relation does not exist»: the database is empty, and nothing happened."""
#: How ``psql`` ends when a statement fails: then the transaction is undone for sure. Not so when the connection is lost.
SCRIPT_FAILED = 3


def comparison(url: str, old_url: str) -> str:
    """After the restore: whom the copy is wrong about."""
    why = "OLD_DATABASE_URL is not set"
    if old_url:
        try:
            found = differences(json.loads(ask(url, _PEOPLE)), json.loads(ask(old_url, _PEOPLE)))
            return "\n".join(f"{SAY[what]}: {', '.join(names) or 'nobody'}" for what, names in found.items())
        except (BackupError, ValueError) as e:
            why = f"the old database could not be compared ({e if isinstance(e, BackupError) else 'no answer'})"
    return (
        f"Not known, because {why}: who left, signed out or signed in after that.\n"
        "⚠️ A phone that signed in after that does NOT ring until its owner signs in again."
    )


def restore(copy: Path, key: Path, url: str, *, check_only: bool = False) -> None:
    """Says that it is done as soon as it is. When it raises a BackupError, the target is as it was; SystemExit with
    UNKNOWN when it was stopped while the database worked."""
    copied = copied_at(copy.name)
    if not check_only and ask(url, _TABLES) != "0":
        raise BackupError("refused: the target database already has tables")
    with tempfile.TemporaryDirectory() as folder:  # only its owner can read it
        dump, before, sql, then = (Path(folder) / name for name in ("db.dump", "before.sql", "db.sql", "after.sql"))
        run("age", "--decrypt", "--identity", str(key), "--output", str(dump), str(copy))
        run("pg_restore", "--no-owner", "--no-acl", f"--file={sql}", str(dump))
        if check_only:
            print(f"The copy of {copied:%d.%m.%Y %H:%M} UTC can be read. Nothing restored.")
            return
        before.write_text(BEFORE)
        then.write_text(after(copied))
        once = ("--no-psqlrc", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-o", os.devnull)
        try:
            run("psql", *once, "-f", str(before), "-f", str(sql), "-f", str(then), url=url)
            print(f"Restored: the database as it was on {copied:%d.%m.%Y %H:%M} UTC.\n{ENDED}", flush=True)
        except BackupError as e:
            if e.code == SCRIPT_FAILED:
                raise
            sys.exit(f"{e}\n{UNKNOWN}")
        except SystemExit:
            sys.exit(UNKNOWN)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.restore", description="Restore a copy of the database.")
    parser.add_argument("copy", type=Path, help="the file from the backup folder, under its own name")
    parser.add_argument("--key", required=True, type=Path, help="the file with the private age key")
    parser.add_argument("--check", action="store_true", help="only prove that the copy can be read")
    given = parser.parse_args()
    url = os.environ.get("RESTORE_DATABASE_URL", "")
    if not url and not given.check:
        parser.error("set RESTORE_DATABASE_URL to the empty database")
    # Whoever stops it, the readable files go too.
    for stop in (signal.SIGTERM, signal.SIGINT):
        signal.signal(stop, lambda *_: sys.exit("Interrupted"))
    try:
        if not given.check:
            at = pg_environment(url)
            print(f"Into the database {at['PGDATABASE']} on {at['PGHOST']}", flush=True)
        restore(given.copy, given.key, url, check_only=given.check)
        if not given.check:
            print(comparison(url, os.environ.get("OLD_DATABASE_URL", "")))
    except (BackupError, OSError) as e:
        sys.exit(f"Restore stopped: {e}")


if __name__ == "__main__":
    main()
