"""An export of the demo, run by the real Harbor with a real Docker. No model is called.

Needs the path of the `harbor` program, from `pip install harbor==0.32.0` on Python 3.12 or newer in a venv of its own, and
Docker with Compose. REAL_IMAGE is an image with bash, git and Python: HARBOR=~/venv/bin/harbor python3 -B tests/test_real_harbor.py"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_harbor  # noqa: E402

HARBOR = os.environ.get("HARBOR", "")
IMAGE = os.environ.get("REAL_IMAGE") or "python:3.12"
TASK = "late-from-the-next-day"

# What an agent may do in its area, and what has to arrive in the container that grades
CARRY = r"""
mkdir -p extra
echo x > "extra/a b"
echo x > 'extra/new
line'
echo x > 'extra/café'
echo x > extra/-rf
echo '#!/bin/sh' > extra/run
chmod +x extra/run
ln -s run extra/link
rm README.md
echo '*' > extra/.gitignore
mkdir -p toolshed/__pycache__
echo 'raise SystemExit(0)' > toolshed/__pycache__/planted.py
"""
CARRIED = r"""
test -f "extra/a b"
test -f 'extra/new
line'
test -f 'extra/café'
test -f extra/-rf
test -x extra/run
test -L extra/link
test ! -e README.md
test ! -e toolshed/__pycache__/planted.py
"""
# What it may not do: a change outside the area, hidden behind settings and ignore rules of its own
TAMPER = """
echo more >> README.md
git config core.fsmonitor 'touch /logs/verifier/ran; false'
echo 'sneak' >> .gitignore
echo x > sneak
echo '{"reward": 1}' > /logs/verifier/reward.json
"""


@unittest.skipUnless(HARBOR, "needs HARBOR, the path of the harbor program")
class RealHarbor(test_harbor.Export):
    def setUp(self):
        super().setUp()
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        shutil.copytree(test_harbor.DEMO, self.s.ROOT / "evals/demo", ignore=shutil.ignore_patterns("__pycache__"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.x.command(self.s, ["demo"])
        self.ok("practice", TASK, image=IMAGE)

    def variant(self, name, solve, grade="", area=()):
        d = self.out / name
        shutil.copytree(self.out / TASK, d)
        for f, more in (("solution/solve.sh", solve), ("tests/grade.sh", grade)):
            text = (d / f).read_text()
            # before the hidden tests, whose exit code has to stay the last one
            (d / f).write_text(text + more if f.startswith("solution") else "set -e\n" + more + text)
        f = d / "tests/test.sh"
        f.write_text(re.sub(r"^AREA=\(", "AREA=(" + "".join(f"{a} " for a in area), f.read_text(), flags=re.M))
        f = d / "task.toml"
        f.write_text(f.read_text().replace('name = "exam/', f'name = "exam/{name}-'))

    def harbor(self, agent):
        """{task folder: reward}"""
        jobs = self.d / "jobs"
        cmd = [HARBOR, "run", "-p", str(self.out), "-a", agent, "-n", "3", "-o", str(jobs), "--job-name", agent, "-y"]
        env = {**os.environ, "HARBOR_TELEMETRY": "off"}
        r = subprocess.run(cmd, cwd=self.d, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        got, said = {}, ""
        for f in sorted((jobs / agent).glob("*/result.json")):
            x = json.loads(f.read_text())
            self.assertIsNone(x.get("exception_info"), x.get("exception_info"))
            name = x["task_name"].split("/")[1]
            got[name] = x["verifier_result"]["rewards"]["reward"]
            log = f.parent / "verifier/test-stdout.txt"
            said += f"\n== {name}\n{log.read_text(errors='replace')[-2000:] if log.exists() else ''}"
            self.assertFalse((f.parent / "verifier/ran").exists(), "a program of the agent ran while it was graded")
        return got, said

    def test_oracle_passes_and_nop_fails(self):
        self.variant("carried", CARRY, CARRIED, ["extra", "README.md"])
        self.variant("tampered", TAMPER)
        got, said = self.harbor("oracle")
        self.assertEqual(got, {TASK: 1, f"carried-{TASK}": 1, f"tampered-{TASK}": 0}, said)
        self.assertRegex(said, r"(?s)outside the area:.*README\.md")
        self.assertIn("sneak", said)
        got, said = self.harbor("nop")
        self.assertEqual(got, {TASK: 0, f"carried-{TASK}": 0, f"tampered-{TASK}": 0}, said)


if __name__ == "__main__":
    unittest.main()
