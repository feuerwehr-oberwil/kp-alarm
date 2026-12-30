"""On the server, when somebody asks what is stored about them: ``python -m app.person show "Muster Anna"`` prints it
as JSON, and ``forget`` deletes it. By name, or by an id that a provider has for them.

``forget`` is for who left the roster. Somebody who is on it would only lose their phones, and with them the alarms:
the station takes them off the roster first."""

import argparse
import asyncio
import json
import uuid
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .crew import people
from .db import Base, engine, sessions
from .models import Identity, Person
from .sending.tables import SendPush
from .station import files

#: Said to be there, never shown: they sign in, or open the texts of alarms.
SECRET = {"token_hash", "push_token", "payload_key"}


async def _find(db: AsyncSession, who: str, *, left: bool = False) -> Person:
    """SystemExit when nobody or several people fit."""
    has_id = select(Identity.person_id).where(Identity.external_id == who)
    fits = select(Person).where(or_(Person.display_name == who, Person.id.in_(has_id)))
    found = (await db.scalars(fits)).all()
    if left and found and all(p.is_active for p in found):
        raise SystemExit("still on the roster: only who left can be forgotten")
    found = [p for p in found if not (left and p.is_active)]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} people fit" + (", an id names one of them" if found else ""))
    return found[0]


async def _from_files(db: AsyncSession, person_id: uuid.UUID) -> dict[str, Any]:
    """What the station's files say about this person."""
    out: dict[str, Any] = {}
    for kind in files.KINDS:
        if (row := await files.stored(db, kind)) is None:
            continue
        me = {e for e, p in row.people.items() if p == str(person_id)}
        if kind == "groups":
            out[kind] = [g["name"] for g in row.doc["groups"] if me.intersection(g["members"])]
        elif kind == "contacts":
            out[kind] = [p["email"] for p in row.doc["people"] if p["external_id"] in me]
        else:
            out[kind] = [
                {
                    "title": e["title"],
                    "start": e["start"],
                    "note": "\n".join(n["text"] for n in e["notes"] if n["external_id"] in me),
                }
                for e in row.doc["events"]
                if me.intersection(e["people"])
            ]
    return out


async def show(who: str) -> str:
    """Every row that belongs to this person, table by table."""
    async with sessions() as db:
        person_id = (await _find(db, who)).id
        out: dict[str, Any] = {"files": await _from_files(db, person_id)}
        for table in Base.metadata.sorted_tables:
            mine = [c == person_id for c in table.c if any(f.column is Person.__table__.c.id for f in c.foreign_keys)]
            if table is Person.__table__:
                mine = [table.c.id == person_id]
            elif table is SendPush.__table__:
                mine = [table.c.person_id == str(person_id)]
            if mine and (rows := (await db.execute(select(table).where(or_(*mine)))).mappings().all()):
                out[table.name] = [
                    {k: ("stored" if v else None) if k in SECRET else v for k, v in row.items()} for row in rows
                ]
    return json.dumps(out, default=str, ensure_ascii=False, indent=2)


async def forget(who: str) -> str:
    async with sessions.begin() as db:
        person_id = (await _find(db, who, left=True)).id
        if await people.lock(db, [person_id]):
            raise SystemExit("back on the roster meanwhile: nothing was deleted")
        await db.execute(delete(SendPush).where(SendPush.person_id == str(person_id)))
        await db.execute(delete(Person).where(Person.id == person_id, Person.is_active.is_(False)))
    return "Deleted, with every answer and receipt."


async def _main(what: str, who: str) -> None:
    said = await (show if what == "show" else forget)(who)
    await engine.dispose()
    print(said)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.person", description="What is stored about one person.")
    parser.add_argument("what", choices=("show", "forget"))
    parser.add_argument("who", help="the name as on the roster, or an id")
    given = parser.parse_args()
    asyncio.run(_main(given.what, given.who))
