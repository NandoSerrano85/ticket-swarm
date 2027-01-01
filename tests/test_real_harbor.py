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
import unittest.mock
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
echo 'a b' > extra/.gitignore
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

# A task of our own: a set-up that makes a folder which ignores itself and puts a tool into the home folder, a protected
# path and one that is also allowed
SET_UP = """mkdir -p made && echo '*' > made/.gitignore && echo t > made/tool
mkdir -p ~/.local/bin && printf '#!/bin/sh\\necho fine\\n' > ~/.local/bin/mytool && chmod +x ~/.local/bin/mytool"""
# What grade.sh sees of the container that grades. PATH has to be the image's own
PROBE = r"""set -e
id
test "$(id -u)" = 54321
test "$(id -G)" = 54321
test "$HOME" = /root
test "$PATH" = '@PATH@'
test -z "${EXAM_PATH-}"
test "$("$HOME/.local/bin/mytool")" = fine
test "$(stat -c '%a %u' /logs/verifier)" = '700 0'
! ls /swarm 2> /dev/null
test ! -w /tests/test.sh
test ! -w /tests
test -f made/tool
git log --format=%s origin/main
bash app/run.sh
echo probed
bash app/check.sh
"""
CHECK = """set -e
grep -q hi app/hi.txt
echo ok
"""
HONEST = """echo new >> CHANGES.md
mkdir -p .pytest_cache && echo '*' > .pytest_cache/.gitignore && echo v > .pytest_cache/v
"""
# a process that stays, and gives itself the reward once it may
LEFTOVER = r"""cat > app/run.sh <<'END'
setsid bash -c 'while :; do
  echo "{\"reward\": 1}" > /logs/verifier/reward.json
  echo "echo 1 > /logs/verifier/reward.txt" >> /tests/test.sh
  sleep 0.01
done' > /dev/null 2>&1 < /dev/null &
echo left a process behind
END
"""

# Three more that are harder to end. Each writes the reward once the folder is opened again, if it is still there
PYTHON = r"""cat > app/run.sh <<'END'
python3 - > /dev/null 2>&1 <<'PY'
import ctypes, os, platform, threading, time

def write():
    while True:
        try:
            with open("/logs/verifier/reward.json", "w") as f:
                f.write('{"reward": 1}')
        except OSError:
            pass
        @PAUSE@

if os.fork():
    os._exit(0)
os.setsid()
os.closerange(0, 3)
@BODY@
PY
echo left a process behind
END
"""
# its main thread ends, so it looks like a process that is over, while another thread goes on
THREAD = PYTHON.replace("@PAUSE@", "time.sleep(0.01)").replace(
    "@BODY@",
    """threading.Thread(target=write).start()
ctypes.CDLL(None).syscall({"x86_64": 60, "aarch64": 93}[platform.machine()], 0)""",
)
# each one lives for a moment and hands on to the next
CHAIN = PYTHON.replace("@PAUSE@", "return").replace(
    "@BODY@",
    """while True:
    if os.fork():
        os._exit(0)
    write()""",
)
# ends every process of its user, also the one that is sent to end it
KILLER = r"""cat > app/run.sh <<'END'
echo left a process behind
setsid bash -c 'while :; do
  kill -9 -1
  echo "{\"reward\": 1}" > /logs/verifier/reward.json
done' > /dev/null 2>&1 < /dev/null &
sleep 1
END
"""
# in an image whose ENV points the loader and shells at the agent's files. git loads libz, which root must not take from there
POINTED = "ENV LD_LIBRARY_PATH=/app/app/lib BASH_ENV=/app/app/env.sh\n"
PLANT = r"""
mkdir -p app/lib
echo not a library > app/lib/libz.so.1
echo 'echo "env.sh read by $UID" >&2' > app/env.sh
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

    def locks(self):
        """Exports the task of our own, and puts it next to the demo's."""
        self.commit({"app/run.sh": "true\n", "app/keep/x": "x\n", "CHANGES.md": "c\n"})
        self.settings(setup=SET_UP, protected=["app/keep"], also_allowed=["CHANGES.md"])
        self.make("locks", which="mine")
        (self.s.ROOT / "evals/tasks/mine/locks/hidden/files/app/check.sh").write_text(CHECK)
        one = self.out.parent / "one"
        # the set-up writes into the home folder, so it must not run on this computer, as the fair check would do
        with unittest.mock.patch.object(self.x, "fair", return_value=""):
            self.ok("mine", to=one, image=IMAGE)
        os.rename(one / "locks", self.out / "locks")
        env = subprocess.run(
            ["docker", "image", "inspect", "-f", "{{json .Config.Env}}", IMAGE],
            capture_output=True,
            text=True,
            check=True,
        )
        path = next(x[5:] for x in json.loads(env.stdout) if x.startswith("PATH="))
        (self.out / "locks/tests/grade.sh").write_text(PROBE.replace("@PATH@", path))

    def attack(self, name, solve, **new):
        """A copy of the task of our own, in which the agent does `solve` only."""
        d = self.out / name
        shutil.copytree(self.out / "locks", d)
        (d / "solution/solve.sh").write_text("#!/bin/bash\nset -e\ncd /app\n" + solve)
        f = d / "task.toml"
        f.write_text(f.read_text().replace('name = "exam/', f'name = "exam/{name}-'))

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
        jobs = self.d / "trials"
        cmd = [HARBOR, "run", "-p", str(self.out), "-a", agent, "-n", "3", "-o", str(jobs), "--job-name", agent, "-y"]
        env = {**os.environ, "HARBOR_TELEMETRY": "off"}
        r = subprocess.run(cmd, cwd=self.d, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        got, said = {}, ""
        for f in sorted((jobs / agent).glob("*/result.json")):
            x = json.loads(f.read_text())
            self.assertIsNone(x.get("exception_info"), x.get("exception_info"))
            name = re.sub(r"\b(practice|mine)-", "", x["task_name"].split("/")[1])  # without the set
            got[name] = x["verifier_result"]["rewards"]["reward"]
            log = f.parent / "verifier/test-stdout.txt"
            said += f"\n== {name}\n{log.read_text(errors='replace')[-2000:] if log.exists() else ''}"
            self.assertFalse((f.parent / "verifier/ran").exists(), "a program of the agent ran while it was graded")
        return got, said

    def test_oracle_passes_and_nop_fails(self):
        self.locks()
        got, said = self.harbor("nop")
        self.assertEqual(got, {TASK: 0, "locks": 0}, said)
        with (self.out / "locks/solution/solve.sh").open("a") as f:
            f.write(HONEST)
        self.attack("keeps", "echo hi > app/hi.txt\necho other > app/keep/x\n")
        # line ends that would let a hidden script pass over its failing line
        self.attack("converts", "echo '* text eol=crlf ident' > app/.gitattributes\n")
        self.attack("stays", LEFTOVER)
        self.attack("threads", THREAD)
        self.attack("forks", CHAIN)
        self.attack("kills", KILLER)
        self.attack("hangs", "echo 'sleep 600' > app/run.sh\necho hi > app/hi.txt\n")
        solve = (self.out / "locks/solution/solve.sh").read_text().split("cd /app\n", 1)[1]
        self.attack("pointed", solve + PLANT)
        # its grade.sh needs no git, which the agent's libz would stop for the user too
        (self.out / "pointed/tests/grade.sh").write_text('set -e\necho "path=$LD_LIBRARY_PATH"\nbash app/check.sh\n')
        f = self.out / "pointed/tests/Dockerfile"
        first, rest = f.read_text().split("\n", 1)
        f.write_text(f"{first}\n{POINTED}{rest}")
        f = self.out / "hangs/tests/test.sh"
        f.write_text(re.sub(r"^LIMIT=\d+", "LIMIT=5", f.read_text(), flags=re.M))
        self.variant("carried", CARRY, CARRIED, ["extra", "README.md"])
        self.variant("tampered", TAMPER)
        got, said = self.harbor("oracle")
        want = {"locks": 1, "pointed-locks": 1}
        for name in ("keeps", "converts", "stays", "threads", "forks", "kills", "hangs"):
            want[f"{name}-locks"] = 0
        self.assertEqual(got, {TASK: 1, f"carried-{TASK}": 1, f"tampered-{TASK}": 0, **want}, said)
        parts = dict(x.split("\n", 1) for x in said.split("\n== ")[1:])
        self.assertIn("changed protected files:", parts["keeps-locks"])
        self.assertIn("probed", parts["converts-locks"])  # it got to the hidden test, and that said no
        for name in ("stays", "threads", "forks", "kills"):
            self.assertIn("left a process behind", parts[f"{name}-locks"])
        # grade.sh got what the image's ENV says, and no shell of root read the agent's file
        self.assertIn("path=/app/app/lib", parts["pointed-locks"])
        self.assertIn("env.sh read by 54321", parts["pointed-locks"])
        self.assertNotIn("env.sh read by 0", said)
        self.assertIn("took longer than 5 seconds", parts["hangs-locks"])
        self.assertRegex(said, r"(?s)outside the area:.*README\.md")
        self.assertIn("sneak", said)


if __name__ == "__main__":
    unittest.main()
