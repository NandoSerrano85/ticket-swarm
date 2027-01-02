"""The harness modules are loaded once and shared by all tests. A fake that one test leaves in them would reach the next."""

import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NAMES = [f.stem for f in ROOT.glob("*.py") if f.stem not in ("swarm", "install")]
LOADED = {m: dict(vars(m)) for m in map(importlib.import_module, NAMES)}

# git tidies in the background after a commit or a push, and its lock file goes while a test copies or deletes the folder.
# These settings take the place of the computer's own. Your `~/.gitconfig` still counts
os.environ.setdefault("GIT_CONFIG_SYSTEM", str(ROOT / "tests/gitconfig"))


def modules():
    """Put every module back as it was loaded. Each test starts with this, so their order does not matter."""
    for m, was in LOADED.items():
        for k in set(vars(m)) - set(was):
            delattr(m, k)
        vars(m).update(was)


if __name__ == "__main__":  # `python3 -B tests/fresh.py backwards` runs all tests in one process, the last one first
    import unittest

    sys.path.insert(0, str(ROOT / "tests"))
    sys.modules["fresh"] = sys.modules["__main__"]
    todo, every = [unittest.defaultTestLoader.discover(str(ROOT / "tests"))], []
    while todo:
        x = todo.pop()
        todo += x if isinstance(x, unittest.TestSuite) else []
        every += [] if isinstance(x, unittest.TestSuite) else [x]
    if sys.argv[1:] != ["backwards"]:
        every.reverse()
    sys.exit(not unittest.TextTestRunner().run(unittest.TestSuite(every)).wasSuccessful())
