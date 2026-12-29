"""The shown name, from ``brand.json`` at the root of the repository."""

import json
from pathlib import Path

NAME: str = json.loads((Path(__file__).parents[2] / "brand.json").read_text())["name"]
