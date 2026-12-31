"""Write the formats of the station's files as JSON Schemas: ``python -m app.station.contract [--check] ../docs/station-files``.

A publisher tests its files against them. They are made from the models that read the files. What only code checks
is not in them: that `count` is right, that no id is used twice, that an event ends after it starts.
"""

import json
import sys
from pathlib import Path

from pydantic import BaseModel

from .files import AgendaFile, ContactsFile, GroupsFile
from .index import Index
from .roster import RosterSnapshot

FORMATS: dict[str, type[BaseModel]] = {
    "station-index": Index,
    "roster-snapshot": RosterSnapshot,
    "groups-snapshot": GroupsFile,
    "contacts-snapshot": ContactsFile,
    "agenda-snapshot": AgendaFile,
}


def main() -> int:
    folder = Path(sys.argv[-1])
    stale = False
    for name, model in FORMATS.items():
        target = folder / f"{name}.schema.json"
        schema = json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False) + "\n"
        if "--check" not in sys.argv:
            target.write_text(schema)
        elif not target.exists() or target.read_text() != schema:
            print(f"{target} is out of date: run `just station-files`", file=sys.stderr)
            stale = True
    return int(stale)


if __name__ == "__main__":
    sys.exit(main())
