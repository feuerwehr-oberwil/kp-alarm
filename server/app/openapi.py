"""Write the API's schema: ``python -m app.openapi [--check] openapi.json``."""

import json
import sys
from pathlib import Path

from .main import app


def main() -> int:
    target = Path(sys.argv[-1])
    schema = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    if "--check" not in sys.argv:
        target.write_text(schema)
    elif not target.exists() or target.read_text() != schema:
        print(f"{target} is out of date: run `just openapi`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
