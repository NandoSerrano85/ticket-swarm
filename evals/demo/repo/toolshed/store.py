"""The data: one JSON file with the tools, the open loans and what each member owes."""

import json
from pathlib import Path


def load(path):
    if not Path(path).exists():
        return {"tools": {}, "loans": [], "owed": {}}
    return json.loads(Path(path).read_text())


def save(path, shed):
    with open(path, "w") as f:
        json.dump(shed, f, indent=1, sort_keys=True)
