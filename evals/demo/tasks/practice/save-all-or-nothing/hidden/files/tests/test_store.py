import json
import subprocess
import sys

from tests.helper import Case
from toolshed import store

OLD = {"tools": {"Ladder": {"price": 4500}}, "loans": [], "owed": {}}
FULL = """
import resource, signal, sys
from toolshed import store
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (200, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
try:
    store.save(sys.argv[1], {"tools": {f"Tool {n}": {"price": 1} for n in range(5000)}, "loans": [], "owed": {}})
except OSError:
    sys.exit(7)
"""


class Store(Case):
    def setUp(self):
        super().setUp()
        store.save(self.file, OLD)
        self.before = self.file.read_bytes()

    def unharmed(self):
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual([x.name for x in self.file.parent.iterdir()], [self.file.name])

    def test_a_value_that_json_cannot_hold(self):
        with self.assertRaises(TypeError):
            store.save(self.file, {**OLD, "zzz": object()})
        self.unharmed()

    def test_a_full_disk(self):  # no file may grow past 200 bytes
        r = subprocess.run([sys.executable, "-B", "-c", FULL, str(self.file)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 7, r.stderr)
        self.unharmed()

    def test_a_save_that_works(self):
        new = {**OLD, "owed": {"Ann": 150}}
        store.save(str(self.file), new)
        self.assertEqual(json.loads(self.file.read_text()), new)
        self.assertEqual(store.load(self.file), new)
        self.assertEqual([x.name for x in self.file.parent.iterdir()], [self.file.name])
