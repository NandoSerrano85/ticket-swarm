"""Installs into a throwaway home with a fake `hermes`. Touches nothing real."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import fresh  # noqa: F401  the git settings of the tests

HERE = Path(__file__).resolve().parent.parent


class Install(unittest.TestCase):
    def setUp(self):
        self.h = Path(tempfile.mkdtemp())
        (self.h / ".hermes").mkdir()
        (self.h / "bin").mkdir()
        (self.h / ".hermes/config.yaml").write_text(
            "model:\n  default: big\n  provider: openrouter\nplugins:\n  enabled: []\nother: 1\n"
        )
        (self.h / ".hermes/.env").write_text(
            "OPENROUTER_API_KEY=tok-123\nDISCORD_BOT_TOKEN=tok-456\nDB_PASSWORD=tok-789\n"
        )
        f = self.h / "bin/hermes"
        f.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n')
        f.chmod(0o755)

    def go(self, *a):
        env = {"HOME": str(self.h), "PATH": f"{self.h}/bin:{os.environ['PATH']}"}
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "install.py"), *a], env=env, capture_output=True, text=True
        )

    def test_install_use_and_uninstall(self):
        r = self.go("--fast", "small", "--deliver", "discord")
        self.assertEqual(r.returncode, 0, r.stderr)
        p = self.h / ".hermes/profiles"
        self.assertIn("default: small", (p / "builder/config.yaml").read_text())
        self.assertIn("default: big", (p / "checker/config.yaml").read_text())
        self.assertNotIn("other:", (p / "builder/config.yaml").read_text())
        for b in ("builder", "senior", "checker"):  # screen work loads a skill and looks at screenshots
            tools = re.search(r"cli: \[(.*)\]", (p / b / "config.yaml").read_text()).group(1).split(", ")
            self.assertLessEqual({"skills", "vision"}, set(tools))
            self.assertNotIn("messaging", tools)
        for b in ("planner", "builder", "checker", "officer"):
            self.assertEqual((p / b / ".env").read_text(), "OPENROUTER_API_KEY=tok-123\n")
            self.assertEqual((p / b / ".env").stat().st_mode & 0o77, 0)
        self.assertIn("default: big", (p / "senior/config.yaml").read_text())
        self.assertEqual((p / "senior/SOUL.md").read_text(), (p / "builder/SOUL.md").read_text())
        self.assertIn("--deliver discord", (self.h / "calls").read_text())
        s = subprocess.run(
            ["bash", str(self.h / ".local/bin/swarm"), "status"],
            env={"HOME": str(self.h), "PATH": os.environ["PATH"]},
            capture_output=True,
            text=True,
        )
        self.assertIn("Scheduler: off", s.stdout, s.stderr)
        self.assertNotEqual(self.go().returncode, 0)  # never overwrites
        self.assertEqual(self.go("--uninstall").returncode, 0)
        self.assertFalse((p / "planner").exists() or (p / "senior").exists())
        self.assertFalse((self.h / ".hermes/swarm").exists())

    def test_senior_only_when_it_is_stronger_and_can_be_added_later(self):
        self.assertNotEqual(self.go("--add-senior").returncode, 0)  # nothing installed yet
        self.assertEqual(self.go().returncode, 0)
        p = self.h / ".hermes/profiles"
        self.assertFalse((p / "senior").exists())
        self.assertIn("already uses big", self.go("--add-senior").stderr)
        self.assertEqual(self.go("--add-senior", "--strong", "huge").returncode, 0)
        self.assertIn("default: huge", (p / "senior/config.yaml").read_text())
        self.assertEqual((p / "senior/.env").stat().st_mode & 0o77, 0)
        self.assertNotEqual(self.go("--add-senior", "--strong", "huge").returncode, 0)  # never overwrites

    def test_someone_elses_bot_is_left_alone(self):
        mine = self.h / ".hermes/profiles/builder"
        mine.mkdir(parents=True)
        (mine / "SOUL.md").write_text("mine")
        r = self.go()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exist", r.stderr)
        self.assertFalse((self.h / ".hermes/swarm").exists())
        self.go("--uninstall")
        self.assertEqual((mine / "SOUL.md").read_text(), "mine")


if __name__ == "__main__":
    unittest.main()
