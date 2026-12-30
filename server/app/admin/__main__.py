"""On the server: ``python -m app.admin "Muster Anna"`` gives somebody of the roster the mark ``admin`` and prints
a sign-in link. By name, or by an id that a provider has for them. The first admin starts like this; the others
get the mark on the admin page. It ends every older sign-in of this person to the admin page."""

import argparse
import asyncio
import sys

from sqlalchemy import delete, or_, select

from ..db import engine, sessions
from ..models import AdminLink, AdminSession, Identity, Person
from ..settings import settings
from . import auth


async def grant(who: str) -> str:
    """The link. SystemExit when nobody or several people fit."""
    has_id = select(Identity.person_id).where(Identity.external_id == who)
    async with sessions.begin() as db:
        found = (
            await db.scalars(
                select(Person).where(Person.is_active.is_(True), or_(Person.display_name == who, Person.id.in_(has_id)))
            )
        ).all()
        if len(found) != 1:
            raise SystemExit(f"{len(found)} active people on the roster fit")
        found[0].admin = True
        await db.flush()
        # The way out for an only admin who lost a phone: nobody else could end its session.
        for table in (AdminSession, AdminLink):
            await db.execute(delete(table).where(table.person_id == found[0].id))
        return (await auth.new_link(db, found[0]))[1]


async def _main(who: str) -> None:
    link = await grant(who)
    await engine.dispose()
    print(f"Works once, for {auth.LINK_TTL.seconds // 60} minutes:\n{link}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.admin", description="Give somebody the admin page.")
    parser.add_argument("who", help="the name as on the roster, or an id")
    if not settings.public_url:
        sys.exit("PUBLIC_URL is not set")
    asyncio.run(_main(parser.parse_args().who))
