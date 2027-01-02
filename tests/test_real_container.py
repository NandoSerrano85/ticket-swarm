"""Bots in a container, with a real Docker and the real Hermes. No model is called.

Needs an image with bash and git that is already there: REAL_IMAGE=python:3.12 python3 -B tests/test_real_container.py
The class `RealHermes` also needs `pip install hermes-agent==0.19.0`."""

import importlib.util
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
import test_inside  # noqa: E402
import test_swarm  # noqa: E402

IMAGE = os.environ.get("REAL_IMAGE", "")
ME = Path(test_swarm.SRC).with_name("inside.py")


def tidy(wt):
    """Ends the containers of this item."""
    ask = ["docker", "ps", "-aq", "--filter", f"label=ticketswarm={wt}"]
    for c in subprocess.run(ask, capture_output=True, text=True).stdout.split():
        subprocess.run(["docker", "rm", "-f", "-v", c], capture_output=True)


@unittest.skipUnless(IMAGE, "needs REAL_IMAGE")
class RealDocker(test_inside.Inside):
    def setUp(self):
        super().setUp()
        (self.bin / "docker").unlink()
        (self.d / "secret").write_text("private")
        self.addCleanup(tidy, self.wt)

    def hermes(self, *a):
        env = {**os.environ, "HERMES_KANBAN_WORKSPACE": str(self.desk()), "HERMES_KANBAN_TASK": "t0"}
        return subprocess.run([sys.executable, "-B", str(ME), *a], env=env, capture_output=True, text=True)

    def as_bot(self, cmd):
        """Runs a command as Hermes runs one for a bot."""
        name = f"hermes-{os.urandom(4).hex()}"
        start = [
            "run",
            "-d",
            "--name",
            name,
            "--label",
            "hermes-agent=1",
            "--privileged",
            "-v",
            "/:/host",
            "img",
            "sleep",
        ]
        r = self.hermes(*start, "infinity")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.hermes("exec", "-i", "-e", "K=secret", name, "bash", "-c", cmd)
        return r.stdout + r.stderr

    def test_what_a_bot_can_reach(self):
        self.begin(container={"image": IMAGE, "bots": True, "own": ["lib"], "setup": "id -u > lib/pkg"})
        objects = self.repo / ".git/objects"
        said = self.as_bot(
            f"cat lib/pkg; echo K=$K; ls /host; cat {self.d}/secret; cat {self.s.home('p')}/rules.md; "
            f"touch {objects}/x || echo objects kept; echo x > .git || echo git kept; "
            f"echo x >> {self.s.home('p')}/rules.md || echo rules kept; "
            "(exec 3<>/dev/tcp/1.1.1.1/80) || echo no network; "
            "mkdir -p app/x; echo n > app/x/new.txt; git add app; git commit -qm one; git log --format=%s"
        )
        for x in (
            f"{os.getuid()}\n",
            "K=\n",
            "be kind",
            "objects kept",
            "git kept",
            "rules kept",
            "no network",
            "one\ninit",
        ):
            self.assertIn(x, said)
        self.assertNotIn("private", said)
        self.assertEqual(self.take(), "")
        self.assertEqual(self.s.git(self.wt, "log", "--format=%s").stdout, "one\ninit\n")
        self.assertEqual((self.wt / "app/x/new.txt").stat().st_uid, os.getuid())
        found = self.s.sh(["docker", "ps", "-aq", "--filter", f"label=ticketswarm={self.wt}"]).stdout
        self.assertEqual(found, "")

    def test_a_spoilt_git_folder(self):
        self.begin(container={"image": IMAGE, "bots": True})
        g, out, main = f"{self.box}/git", self.d / "ran", self.s.git(self.repo, "rev-parse", "main").stdout
        for spoil, moves in (
            (f"mv {g}/index {g}/i; ln -s {self.d}/secret {g}/index; echo m >> app/a.txt; git commit -qam two", None),
            (
                f"printf '#!/bin/sh\\ntouch {out}\\n' > {g}/h; chmod 755 {g}/h; git config core.fsmonitor {g}/h; "
                f"git config core.hooksPath {g}; echo m >> app/a.txt; git commit -qam two",
                True,
            ),
            (f"mv {g}/refs {g}/r; ln -s {self.repo}/.git/refs {g}/refs; git commit -q --allow-empty -m three", None),
            (
                "mkdir app/sub; cd app/sub; git init -q; git commit -q --allow-empty -m s; cd ../..; git add -A; git commit -qm sub",
                False,
            ),
            (f"ln -s {self.d} app/out; git add app/out; git commit -qm link", True),
        ):
            self.take()
            self.s.git(self.wt, "reset", "-q", "--hard", main.strip())  # each one starts from the same place
            self.seat("builder")
            before = self.head()
            said = self.as_bot(
                "export GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a; " + spoil
            )
            self.take()
            if moves is not None:
                self.assertEqual(self.head() != before, moves, f"{spoil}\n{said}")
            self.assertEqual((self.d / "secret").read_text(), "private")
            self.assertFalse(out.exists(), spoil)
            self.assertEqual(self.s.git(self.repo, "rev-parse", "main").stdout, main)
            shutil.rmtree(self.wt / "app/sub", ignore_errors=True)


@unittest.skipUnless(IMAGE, "needs REAL_IMAGE")
class RealGate(test_inside.Inside):
    """`"gate": true`: the owner's hook calls a Makefile that a bot wrote. The image needs `make` and `python3` too."""

    def setUp(self):
        super().setUp()
        (self.bin / "docker").unlink()
        self.addCleanup(tidy, self.wt)

    def test_what_a_bot_wrote_for_the_gate_cannot_reach(self):
        p = self.project(container={"image": IMAGE, "gate": True})
        rules, login = self.s.home("p") / "rules.md", self.d / "home/.config/gh/hosts.yml"
        login.parent.mkdir(parents=True)
        login.write_text("private login\n")
        for env in (self.s.ENV, self.s.CLEAN_ENV):
            env["HOME"] = str(self.d / "home")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text("#!/bin/sh\nexec make -s check\n")
        hook.chmod(0o755)
        self.item("x")
        wt, branch = self.s.worktree(p, "x")
        outside, objects = self.d / "outside", self.repo / ".git/objects/outside"
        net = "python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 80), 5)'"
        # a write may work on the container's own files. What counts is that none of them is seen outside
        recipe = [f"(mkdir -p {x.parent} && echo x >> {x}) 2>/dev/null; true" for x in (outside, objects, rules)]
        recipe += [f"! ({x}) 2>/dev/null" for x in (f"cat {rules} | grep be.kind", f"cat {login}", net)]
        (wt / "Makefile").write_text(
            "check:\n" + "".join(f"\t{x}\n" for x in [*recipe, 'test -z "$$(git status --porcelain)"', "echo TRIED"])
        )
        for x in (["add", "Makefile"], ["commit", "-qm", "gate"]):
            self.s.git(wt, *x)
        real, said = self.s.runners.container.run, []

        def run(*a, **k):
            said.append(real(*a, **k))
            return said[-1]

        with unittest.mock.patch.object(self.s.runners.container, "run", run):
            why, r, _ = self.s.runners.push(self.s, p, wt, ["-u", "origin", branch], 300)
        self.assertEqual((why, r.returncode), ("", 0), r.stdout + r.stderr)
        self.assertEqual([x.stdout.splitlines()[-1] for x in said], ["TRIED"])  # the gate did get to its end
        self.assertIn(branch, self.s.git(self.repo, "ls-remote", "--heads", "origin").stdout)
        self.assertEqual(rules.read_text(), "be kind\n")
        self.assertFalse(outside.exists() or objects.exists())
        found = self.s.sh(["docker", "ps", "-aq", "--filter", f"label=ticketswarm={wt}"]).stdout
        self.assertEqual(found, "")

    def test_a_hook_that_lies_elsewhere_runs_too(self):
        p = self.project(container={"image": IMAGE, "gate": True})
        self.item("x")
        wt, branch = self.s.worktree(p, "x")
        hook = self.d / "my hooks/pre-push"
        hook.parent.mkdir()
        hook.write_text('#!/bin/sh\ntest -f /.dockerenv && echo "$0" >&2 && exit 3\n')
        hook.chmod(0o755)
        link = self.repo / ".git/hooks/pre-push"
        for setting, made in (("config", str(hook.parent)), ("link", hook)):
            with self.subTest(setting):
                if setting == "config":
                    self.s.git(self.repo, "config", "core.hooksPath", made)
                else:
                    self.s.git(self.repo, "config", "--unset", "core.hooksPath")
                    link.symlink_to(made)
                why, r, failed = self.s.runners.push(self.s, p, wt, ["origin", branch], 300)
                self.assertEqual((why, failed, r.returncode), ("", True, 3), r.stderr)


@unittest.skipUnless(IMAGE and importlib.util.find_spec("hermes_cli"), "needs REAL_IMAGE and hermes-agent")
class RealHermes(test_inside.Inside):
    """What `inside.py` takes for granted about Hermes. A newer version may differ."""

    def ask(self, code):
        home = self.d / "profiles/builder-docker"
        env = {
            **os.environ,
            "HERMES_HOME": str(home),
            "HERMES_KANBAN_WORKSPACE": str(self.desk()),
            "HERMES_KANBAN_TASK": "t0",
        }
        r = subprocess.run([sys.executable, "-c", code], env=env, cwd=self.desk(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout.splitlines()[-1])

    def setUp(self):
        super().setUp()
        self.addCleanup(tidy, self.wt)

    def test_files_that_it_opens_itself(self):
        self.begin()
        got = self.ask(
            "import json; from tools.read_extract import EXTRACTABLE_EXTENSIONS as e; print(json.dumps(sorted(e)))"
        )
        self.assertTrue(got)
        self.assertLessEqual(set(got), self.i.OPENED)

    def test_its_file_tool_shows_no_private_file(self):
        """The bot made links in its folder. Each path goes to the check first, and then to the real tool if that says yes."""
        self.begin(container={"image": IMAGE, "bots": True})
        (self.wt / "app/a.txt").write_text("mine\n")
        book = {"cells": [{"cell_type": "code", "source": ["PRIVATE"], "metadata": {}, "outputs": []}]}
        private, wt = self.d / "private.ipynb", self.wt
        private.write_text(json.dumps({**book, "metadata": {}, "nbformat": 4, "nbformat_minor": 5}))
        (wt / "deep/dir").mkdir(parents=True)
        for a, b in (("L", "deep/dir"), ("deep/b.ipynb", "/usr/lib"), ("b.ipynb", private), ("t.txt", private)):
            (wt / a).symlink_to(b)
        paths = [
            private,
            f"{wt}/b.ipynb",
            f"{wt}/L/../b.ipynb/x/..",
            "L/../b.ipynb",
            f"{wt}/t.txt",
            f"{wt}/b.ipynb/.",
            f"{wt}//b.ipynb ",
        ]
        paths = [*map(str, paths), f"{wt}/app/a.txt"]
        got = self.ask(
            "import json, os; os.environ.update(TERMINAL_ENV='docker', TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE='true', "
            f"HERMES_DOCKER_BINARY={str(self.s.ROOT / 'inside.py')!r}); "
            "from hermes_cli.config import load_config; from agent.shell_hooks import register_from_config; "
            "from hermes_cli.plugins import get_pre_tool_call_block_message as ask; register_from_config(load_config()); "
            "from tools.file_tools import read_file_tool as read; "
            f"print(json.dumps([[read(p), ask('read_file', {{'path': p}})] for p in {paths!r}]))"
        )
        self.assertIn("PRIVATE", got[0][0])  # this is the danger
        self.assertIn("PRIVATE", got[2][0])
        for path, (text, no) in zip(paths, got):
            self.assertTrue(no or "PRIVATE" not in text, path)
        self.assertEqual(got[-1][1], None)
        self.assertIn("mine", got[-1][0])

    def test_what_it_tells_a_bot_about_the_folder(self):
        (self.repo / "AGENTS.md").write_text("rules of main\n")
        for x in (["add", "-A"], ["commit", "-qm", "m"], ["push", "-q", "origin", "main"]):
            self.s.git(self.repo, *x)
        (self.repo / "HERMES.md").write_text("a private note of the owner\n")
        self.begin()
        said = self.ask(
            "import json, os; from agent.coding_context import build_coding_workspace_block as b; "
            "from agent.prompt_builder import build_context_files_prompt as c; "
            "print(json.dumps(b(os.getcwd()) + c(cwd=os.getcwd(), skip_soul=True)))"
        )
        self.assertIn("rules of main", said)
        for x in ("private note", "Branch:", "untracked", "Recent commits"):
            self.assertNotIn(x, said)

    def test_it_asks_before_each_tool_call(self):
        self.begin()
        said = self.ask(
            "import json; from hermes_cli.config import load_config; from agent.shell_hooks import register_from_config; "
            "from hermes_cli.plugins import get_pre_tool_call_block_message as ask; register_from_config(load_config()); "
            "calls = [('terminal', {'command': 'ls'}), ('kanban_create', {'title': 'x', 'assignee': 'builder'}), "
            "('read_file', {'path': '/home/me/a.docx'}), ('read_file', {'path': 'a.txt'})]; "
            "print(json.dumps([ask(n, a) for n, a in calls]))"
        )
        self.assertEqual((said[0], said[3]), (None, None))
        self.assertIn("do not have this tool", said[1])
        self.assertIn("outside the container", said[2])

    def test_its_settings(self):
        self.begin()
        got = self.ask(
            "import json; from hermes_cli.config import load_config; print(json.dumps(load_config()['terminal']))"
        )
        self.assertEqual((got["backend"], got["docker_persist_across_processes"]), ("docker", False))

    def test_the_version_is_the_one_in_the_docs(self):
        page = (ME.parent / "docs/configuration.md").read_text()
        from importlib.metadata import version

        self.assertTrue(re.search(rf"Hermes {re.escape(version('hermes-agent'))}\b", page))


if __name__ == "__main__":
    unittest.main()
