"""The shown name and the name of the project, from ``brand.json`` at the root of the repository."""

import json
from pathlib import Path

_brand = json.loads((Path(__file__).parents[2] / "brand.json").read_text())
NAME: str = _brand["name"]
REPO: str = _brand["repo"]
