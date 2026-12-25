"""Runs the real command on a data file in a new folder."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DAY = "2030-01-01"


class Case(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "shed.json"

    def go(self, *words, today=DAY):
        cmd = [sys.executable, "-m", "toolshed", "--file", str(self.file), "--today", today, *map(str, words)]
        return subprocess.run(cmd, capture_output=True, text=True)

    def ok(self, *words, today=DAY):
        """The lines it prints. It must not fail."""
        r = self.go(*words, today=today)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def data(self):
        return json.loads(self.file.read_text()) if self.file.exists() else None

    def refused(self, *words, today=DAY):
        """It says why on stderr, ends with exit code 1 and changes nothing."""
        before = self.data()
        r = self.go(*words, today=today)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        self.assertTrue(r.stderr.strip())
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.data(), before)
