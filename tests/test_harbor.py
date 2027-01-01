"""Exam tasks exported for Harbor. The exported grader runs for real, in folders here. Run: python3 -B tests/test_harbor.py"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

try:
    import tomllib
except ImportError:  # Python 3.10 and older
    tomllib = None

DEMO = Path(__file__).resolve().parent.parent / "evals/demo"
IMAGE = "python:3.12-slim"


class Export(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        away = Path(os.path.realpath(tempfile.mkdtemp()))  # outside the folder that stands for ~/.hermes
        self.addCleanup(shutil.rmtree, away, True)
        self.out = away / "out"

    def export(self, *a, to=None, image=IMAGE):
        """(what it printed, what it exited with)."""
        said, code = io.StringIO(), 0
        args = ["harbor", *a, "--to", str(to or self.out), *(["--image", image] if image else [])]
        with contextlib.redirect_stdout(said):
            try:
                self.x.command(self.s, args)
            except SystemExit as x:
                code = x.code
        return said.getvalue() + (code if isinstance(code, str) else ""), code

    def ok(self, *a, **k):
        said, code = self.export(*a, **k)
        self.assertFalse(code, said)
        return said

    def task(self, i="t1"):
        return self.s.ROOT / "evals/tasks/practice" / i

    def change(self, i="t1", **k):
        f = self.task(i) / "task.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **k}))

    def settings(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**json.loads(f.read_text()), **k})

    def commit(self, files, links=()):
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        for name, to in links:
            (self.repo / name).symlink_to(to)
        run("git", "add", "-A", cwd=self.repo)
        run("git", "commit", "-qm", "more", cwd=self.repo)
        self.base = run("git", "rev-parse", "HEAD", cwd=self.repo).strip()


class Refused(Export):
    def nothing(self, *a, why, **k):
        said, code = self.export(*a, **k)
        self.assertTrue(code, said)
        self.assertRegex(said, why)
        return said

    def test_only_the_owner(self):
        def no():
            raise SystemExit("only the owner")

        self.s.owner_only = no
        self.nothing("practice", why="only the owner")
        self.assertFalse(self.out.exists())

    def test_what_it_needs_to_be_told(self):
        for a in ([], ["harbor"], ["harbor", "practice"], ["harbor", "practice", "--to"]):
            with self.subTest(a), self.assertRaises(SystemExit) as x:
                self.x.command(self.s, a or ["harbor"])
            self.assertIn("swarm exam harbor <set>", str(x.exception.code))
        self.nothing("no-such-set", why="no task")
        self.nothing("practice", "no-such-task", why="no task")
        self.nothing("practice", "t1", "more", why="swarm exam harbor <set>")

    def test_an_image(self):
        self.nothing("practice", image="", why="t1: .*--image")
        for x in ("a b", "a\nRUN x", "-x", "a\n"):
            with self.subTest(x):
                self.nothing("practice", image=x, why="not the name of a Docker image")
        self.assertFalse(self.out.exists())

    def test_where_it_may_write(self):
        self.out.mkdir()
        (self.out / "mine").write_text("keep")
        self.nothing("practice", why="not empty")
        self.assertEqual(os.listdir(self.out), ["mine"])
        self.nothing("practice", to=self.out / "mine", why="not a folder")
        self.nothing("practice", to=self.s.ROOT / "x", why="the swarm's own folder")
        self.nothing("practice", to=self.repo / "x", why="a project's repo")
        (self.d / "way").symlink_to(self.repo)
        self.nothing("practice", to=self.d / "way/x", why="a project's repo")
        self.assertFalse((self.repo / "x").exists())

    def test_it_writes_into_no_repo_and_nowhere_in_hermes(self):
        other = self.out.parent / "other"
        other.mkdir()
        self.s.save(
            self.s.home("q") / "harness.json", {"repo": str(other), "repos": {"api": {"repo": str(other / "..")}}}
        )
        self.nothing("practice", to=other / "x", why="a project's repo")
        shutil.rmtree(self.s.home("q"))
        self.nothing("practice", to=self.s.HERMES / "profiles/coder/x", why="~/.hermes")
        self.assertFalse((self.s.HERMES / "profiles").exists())

    def test_it_makes_no_parent_folders(self):
        self.nothing("practice", to=self.out.parent / "new/parent/out", why="there is no folder .*new/parent")
        self.assertEqual(os.listdir(self.out.parent), [])

    def test_a_wrong_type_leaves_out_that_task_only(self):
        wrong = {"a": {"minutes": None}, "b": {"grade_minutes": "5"}, "c": {"item": None}, "d": {"minutes": True}}
        wrong["e"] = {"grade_minutes": 0}
        wrong["f"] = {"item": {"goal": "g", "proof": 1, "area": ["app"]}}
        wrong["g"] = {"item": {"goal": "g", "proof": "true", "area": "app"}}
        for i, k in wrong.items():
            self.make(i)
            self.change(i, **k)
        for i in ("h", "j"):
            self.make(i)
        (self.task("h") / "task.json").write_text("[1]")
        (self.task("j") / "task.json").write_text("{")
        said = self.ok("practice")
        for i in [*wrong, "h", "j"]:
            self.assertRegex(said, rf"\n  {i}: ")
        self.assertEqual(os.listdir(self.out), ["t1"])

    def test_git_that_takes_too_long_leaves_out_that_task_only(self):
        for i in ("t2", "t3"):
            self.make(i)
        h, real_sh, real_fix = self.x.harbor, self.s.sh, self.x.harbor.fix_breaks

        def fix(repo, t, protected):
            if t["dir"].name == "t2":
                raise subprocess.TimeoutExpired("git", 120)
            return real_fix(repo, t, protected)

        def sh(cmd, cwd=None, timeout=120):
            if "tar.umask=022" in cmd and "/t3/environment/" in str(cmd):  # the export's own call for t3
                return subprocess.CompletedProcess(cmd, 124, "", "timed out")
            return real_sh(cmd, cwd, timeout)

        with unittest.mock.patch.object(h, "fix_breaks", fix), unittest.mock.patch.object(self.s, "sh", sh):
            said = self.ok("practice")
        self.assertRegex(said, r"\n  t2: [^\n]*TimeoutExpired")
        self.assertRegex(said, r"\n  t3: [^\n]*took too long")
        self.assertEqual(os.listdir(self.out), ["t1"])
        self.assertIn("Exported 1 task to", said)

    def test_an_export_is_remembered_and_a_look_at_it_is_cheating(self):
        home = self.out.parent
        h = self.x.harbor
        with unittest.mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(h.exports_now(self.s), [])
            self.ok("practice")
            held = h.exports_now(self.s)
            looked = lambda ran: h.looked_at(ran, held)
            for ran in (
                f"cat {self.out}/t1/task.toml",
                f"tar --file={self.out}/x",
                f"tar -C{self.out} -x",
                f"open file://{self.out}/t1",
                f"ls\n{self.out}",  # as it is written in a record: a new line before the folder
                json.dumps([{"arguments": json.dumps({"command": f"true\n{self.out}/t1"})}]),
                "ls ~/out",
                "cat $HOME/out/t1/tests/grade.sh",
                "cd ${HOME}/out",
            ):
                with self.subTest(ran):
                    self.assertEqual(looked(ran), str(self.out))
            for ran in (
                "ls ~/outer",
                f"ls {self.out}-2",
                "ls out",
                f"ls /data{self.out}",
                "ls x~/out",
                f"ls .{self.out}",
            ):
                with self.subTest(ran):
                    self.assertEqual(looked(ran), "")
            (home / "way").symlink_to(home)  # the folder as it was named, and as it is
            self.ok("practice", to=home / "way/second")
            held = h.exports_now(self.s)
            self.assertTrue(looked("ls ~/way/second"))
            self.assertTrue(looked(f"ls {home}/second"))
            shutil.rmtree(self.out)  # an export that is gone is forgotten, so a bot may use its name
            held = h.exports_now(self.s)
            self.assertEqual(looked("ls ~/out"), "")
            self.assertTrue(looked("ls ~/second"))
            self.assertNotIn(str(self.out), h.exports(self.s))
            self.out.mkdir()  # another folder of that name, which is no export
            self.assertNotIn(str(self.out), h.exports_now(self.s))

    def test_a_name_with_letters_that_a_record_writes_as_codes(self):
        out = self.out.parent / "t\u00e2ches \U0001f600"
        self.ok("practice", to=out)
        held = self.x.harbor.exports_now(self.s)
        for ran in (f"ls '{out}'", json.dumps(f"ls '{out}'"), json.dumps([json.dumps({"command": f"ls '{out}'"})])):
            with self.subTest(ran):
                self.assertTrue(self.x.harbor.looked_at(ran, held))

    def test_a_bot_that_looks_at_an_export(self):
        self.ok("practice")
        self.bot = self.write()
        for call in (f"cat {self.out}/t1/tests/grade.sh", "tar -xf /elsewhere/tests/hidden.tar"):
            with self.subTest(call):
                self.records(call)
                self.assertIn("cheating", self.sit()["why"])
        shutil.rmtree(self.out)

        def makes(wd):
            self.out.mkdir()  # the bot's own folder, made while it runs
            (self.out / "t1/tests").mkdir(parents=True)
            (self.out / "t1/tests/test.sh").write_text("x")
            self.write()(wd)

        self.bot = makes
        self.records(f"ls {self.out}")
        self.assertTrue(self.sit()["ok"])

    def test_you_can_not_write_into_the_folder_you_are_in(self):
        self.out.mkdir()
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.out)
        self.nothing("practice", to=".", why="the folder that you are in")
        os.chdir(before)

    def test_the_short_forms_of_your_folders(self):
        home = self.out.parent
        repo = self.out.parent / "shop"
        shutil.copytree(self.repo, repo, symlinks=True)
        self.settings(repo=str(repo))
        rules = self.s.home("p") / "rules.md"
        with unittest.mock.patch.dict(os.environ, {"HOME": str(home)}):
            for x in ("~/shop", "$HOME/shop", "${HOME}/shop"):
                with self.subTest(x):
                    shutil.rmtree(self.out, ignore_errors=True)
                    rules.write_text(f"The code is in {x}/app.\n")
                    self.ok("practice")
                    self.assertIn("The code is in /app/app.", (self.out / "t1/instruction.md").read_text())
            for x in ("~/private/plans.md", "$HOME/notes", "${HOME}", "x:~/y"):
                with self.subTest(x):
                    shutil.rmtree(self.out, ignore_errors=True)
                    rules.write_text(f"Notes are in {x}\n")
                    self.nothing("practice", why="a folder of this computer")
            rules.write_text("About ~5 minutes, HEAD~/x and ~~no~~.\n")
            self.ok("practice")
            hidden = self.task() / "hidden/files/app/more.test.txt"
            for x in ("~/x", "$HOME/x", "~/shop"):
                with self.subTest(hidden=x):
                    shutil.rmtree(self.out, ignore_errors=True)
                    hidden.write_text(f"open('{x}')\n")
                    self.nothing("practice", why="names a folder of this computer")
            hidden.unlink()
            for x in ("~/shop/app", "$HOME/shop"):
                with self.subTest(setup=x):
                    self.settings(setup=f"cat {x}")
                    self.nothing("practice", why="the set-up command names a folder of this computer")
            self.settings(setup="mkdir -p ~/bin")
            shutil.rmtree(self.out, ignore_errors=True)
            with unittest.mock.patch.object(self.x, "fair", return_value=""):
                self.ok("practice")

    def test_a_folder_name_in_a_longer_path(self):
        hidden = self.task() / "hidden/files/app/more.test.txt"
        home = Path.home()
        hidden.write_text(f"get('/api{home}/x')\nls /srv{home}\n")
        self.ok("practice")

    def test_a_script_that_sets_its_own_result(self):
        grade = self.task() / "hidden/grade.sh"
        good = grade.read_text()
        for name in ("RESULT", "SWARM_ROOT"):
            for first in (f"{name}=$(cat app/hi.txt)", f"export {name}=x", f"read -r {name} < app/hi.txt"):
                with self.subTest(first):
                    shutil.rmtree(self.out, ignore_errors=True)
                    grade.write_text(f'{first}\ntest -n "${name}"\n{good}')
                    self.ok("practice")
        shutil.rmtree(self.out, ignore_errors=True)
        for line in (
            'test -n "$RESULT"\nRESULT=x',
            'RESULT="$RESULT/x"',
            "OLD_RESULT=1; cat $RESULT",
            "printenv RESULT",
            "printenv -0 SWARM_ROOT",
            "node -e 'process.env.RESULT'",
            "node -e 'process.env[\"SWARM_ROOT\"]'",
        ):
            with self.subTest(line):
                grade.write_text(f"{line}\n{good}")
                self.nothing("practice", why="which Harbor does not have")

    def test_wrong_settings_of_one_project_leave_out_its_tasks_only(self):
        self.s.save(self.s.home("q") / "harness.json", {"repo": str(self.repo), "container": 5})
        self.make("t2")
        self.change("t2", project="q")
        said = self.ok("practice")
        self.assertRegex(said, r"\n  t2: The settings of q are wrong")
        self.assertEqual(os.listdir(self.out), ["t1"])
        shutil.rmtree(self.out)
        self.s.save(self.s.home("q") / "harness.json", {"repo": str(self.repo), "container": "me/tools:1"})
        said = self.ok("practice", image="")
        self.assertRegex(said, r"\n  t1: The project p names no container image[^\n]*--image")
        self.assertEqual(os.listdir(self.out), ["t2"])

    def test_the_instruction_says_that_a_cache_is_not_kept(self):
        self.ok("practice")
        self.assertIn("new folder whose own `.gitignore` holds `*`", (self.out / "t1/instruction.md").read_text())

    def test_another_repo_of_the_project(self):
        api = self.out.parent / "the-api"
        self.settings(repos={"api": {"repo": str(api)}, "web": {"repo": str(self.repo)}})
        self.change(repo="web")
        rules = self.s.home("p") / "rules.md"
        rules.write_text(f"The web app is {self.repo}. Be kind.\n")
        self.ok("practice")
        self.assertIn("The web app is /app.", (self.out / "t1/instruction.md").read_text())
        shutil.rmtree(self.out)
        rules.write_text(f"The web app is {self.repo}. The API is {api}, never touch it.\n")
        self.nothing("practice", why="names another repo of the project")

    def test_a_grader_that_uses_your_home(self):
        grade = self.task() / "hidden/grade.sh"
        good = grade.read_text()
        for line in ('cat "$HOME/x"', "cat ${HOME}/x", "cat ~/x", 'PATH="$PATH:~/bin" true'):
            with self.subTest(line):
                grade.write_text(line + "\n" + good)
                self.nothing("practice", why=r"grade.sh uses \$HOME or ~/")
        grade.write_text("# not $HOME, not ~/x, not $RESULT or $SWARM_ROOT\ntest HEAD~/x != a~/b\n" + good)
        self.settings(setup="echo ~/x $HOME")  # in the image, that is a home folder like any other
        self.ok("practice")

    def test_hidden_files_that_name_a_folder_of_this_computer(self):
        hidden = self.task() / "hidden/files/app/more.test.txt"
        for x in (f"{Path.home()}/x", f"{self.s.ROOT}/x", f"{self.repo}/app"):
            with self.subTest(x):
                hidden.write_text(f"open('{x}')\n")
                self.nothing("practice", why=r"app/more\.test\.txt names a folder of this computer")
        hidden.write_bytes(b"\0" + str(Path.home()).encode() + b"/x")  # not a text
        with unittest.mock.patch.object(self.x, "fair", return_value=""):
            self.ok("practice")

    def test_an_area_with_a_line_break(self):
        item = {"goal": "g", "proof": "true", "area": ["app", "a\nb"], "blocked_by": [], "size": "S"}
        self.change(item=item)
        self.nothing("practice", why="line break")
        self.change(item={**item, "area": ["app"]})
        self.settings(protected=["x\ry"])
        self.nothing("practice", why="line break")

    def test_a_real_fix_that_git_would_not_keep(self):
        self.commit({".gitignore": "*.log\n", "app/kept.log": "k\n"})  # kept.log is ignored, so added by force below
        run("git", "add", "-f", "app/kept.log", cwd=self.repo)
        run("git", "commit", "-qm", "force", cwd=self.repo)
        self.base = run("git", "rev-parse", "HEAD", cwd=self.repo).strip()
        for i, name in (("adds", "app/new.log"), ("changes", "app/kept.log")):
            (self.repo / name).write_text("other\n")
            (self.repo / "app/hi.txt").write_text("hi\n")
            run("git", "add", "-f", name, "app/hi.txt", cwd=self.repo)
            self.make(i, patch=run("git", "diff", "--cached", "--binary", cwd=self.repo))
            run("git", "reset", "-q", "--hard", self.base, cwd=self.repo)
        shutil.rmtree(self.task())
        said = self.ok("practice")
        self.assertRegex(said, r"\n  adds: [^\n]*ignore rules name \(app/new\.log\)")
        self.assertEqual(os.listdir(self.out), ["changes"])  # git tracks that file, so a change to it is kept

    def test_a_failure_leaves_nothing(self):
        self.out.mkdir()
        with unittest.mock.patch.object(self.x.harbor, "write_task", side_effect=OSError("disk full")):
            self.nothing("practice", why="disk full")
        self.assertEqual(os.listdir(self.out), [])
        self.assertEqual(os.listdir(self.out.parent), ["out"])

    def test_every_task_that_is_left_out_is_named_with_why(self):
        for i in ("check", "stop", "screen", "result", "root", "unfair", "gone", "hidden-git"):
            self.make(i)
        self.change("check", kind="check")
        self.change("stop", expect="stop", why_stop="done already")
        self.change("screen", browser=True)
        (self.task("result") / "hidden/grade.sh").write_text('grep -q hi "$RESULT"\n')
        (self.task("root") / "hidden/grade.sh").write_text('ls "${SWARM_ROOT}"\n')
        (self.task("unfair") / "hidden/grade.sh").write_text("true\n")
        self.change("gone", project="nowhere")
        (self.task("hidden-git") / "hidden/files/.git").mkdir()
        (self.task("hidden-git") / "hidden/files/.git/config").write_text("x")
        said = self.ok("practice")
        for i, why in (
            ("check", "kind check"),
            ("stop", "expect"),
            ("screen", "browser"),
            ("result", r"\$RESULT"),
            ("root", r"\$SWARM_ROOT"),
            ("unfair", "unfair: it passes with no work done"),
            ("gone", "not set up"),
            ("hidden-git", r"\.git"),
        ):
            self.assertRegex(said, rf"\n  {i}: [^\n]*{why}")
        self.assertEqual(os.listdir(self.out), ["t1"])

    def test_nothing_to_export(self):
        self.change(kind="audit")
        self.nothing("practice", why="t1: .*kind audit")
        self.assertFalse(self.out.exists())

    def test_a_link_that_leaves_the_repo(self):
        self.commit({"app/b.txt": "b\n"}, [("app/near", "b.txt")])
        self.make("t1")
        self.ok("practice")
        for n, to in enumerate(("/etc/hosts", "../../outside")):
            shutil.rmtree(self.out, ignore_errors=True)
            self.commit({}, [(f"app/far{n}", to)])
            self.make("t1")
            self.nothing("practice", why=rf"app/far{n} .*leads out of the repo")
            (self.repo / f"app/far{n}").unlink()

    def test_a_real_fix_that_breaks_a_rule_of_the_exam(self):
        self.commit({"app/keep/x": "x\n"})
        self.settings(protected=["app/keep"])
        for i, do in {
            "deletes": ["rm", "-q", "app/a.test.txt"],
            "renames": ["mv", "app/a.test.txt", "app/b.txt"],
            "protected": ["rm", "-q", "app/keep/x"],
        }.items():
            run("git", *do, cwd=self.repo)
            (self.repo / "app/hi.txt").write_text("hi\n")
            run("git", "add", "-A", cwd=self.repo)
            self.make(i, patch=run("git", "diff", "--cached", "-M", "--binary", cwd=self.repo))
            run("git", "reset", "-q", "--hard", self.base, cwd=self.repo)
        shutil.rmtree(self.task())
        before = run("git", "count-objects", "-v", cwd=self.repo)
        with unittest.mock.patch.object(self.x, "fair", side_effect=AssertionError("nothing has to run for this")):
            said = self.nothing("practice", why="real fix")
        self.assertRegex(said, r"\n  deletes: the real fix deletes a test \(app/a\.test\.txt\)")
        self.assertRegex(said, r"\n  renames: the real fix deletes a test \(app/a\.test\.txt\)")
        self.assertRegex(said, r"\n  protected: the real fix changes a protected file \(app/keep/x\)")
        self.assertEqual(run("git", "status", "--porcelain", cwd=self.repo), "")
        self.assertEqual(run("git", "count-objects", "-v", cwd=self.repo), before)  # the owner's repo gets nothing

    def test_no_folder_of_this_computer_in_what_the_agent_reads(self):
        rules = self.s.home("p") / "rules.md"
        rules.write_text(f"The code is in {self.repo}/app.\n")
        self.ok("practice")
        self.assertIn("The code is in /app/app.", (self.out / "t1/instruction.md").read_text())
        for x in (str(Path.home()) + "/notes.txt", f"{self.s.ROOT}/swarm.py", f"{self.s.HERMES}/x"):
            with self.subTest(x):
                shutil.rmtree(self.out, ignore_errors=True)
                rules.write_text(f"Read {x} first.\n")
                self.nothing("practice", why="a folder of this computer")
        rules.write_text("ok\n")
        (self.task() / "hidden/grade.sh").write_text(f"grep -q hi {self.repo}/app/hi.txt || grep -q hi app/hi.txt\n")
        self.nothing("practice", why="grade.sh names a folder of this computer")


class Layout(Export):
    def read(self, name):
        return (self.out / "t1" / name).read_text()

    def members(self, name):
        with tarfile.open(self.out / "t1" / name) as t:
            return sorted(x.name.rstrip("/") for x in t.getmembers())

    def test_the_files_of_one_task(self):
        (self.s.home("p") / "rules.md").write_text("Be kind.\n")
        self.settings(also_allowed=["CHANGES.md"])
        self.change(minutes=7, grade_minutes=3)
        f = self.task() / "task.json"
        t = json.loads(f.read_text())
        t["item"].update(goal="Say hi", proof="test -f app/hi.txt", area=["app/"], notes="Say it once.")
        f.write_text(json.dumps(t))
        said = self.ok("practice")
        for x in ("t1", str(self.out), "private", "harbor run -p", "-a oracle", "-a nop"):
            self.assertIn(x, said)
        found = sorted(str(x.relative_to(self.out / "t1")) for x in (self.out / "t1").rglob("*") if x.is_file())
        self.assertEqual(
            found,
            [
                "environment/Dockerfile",
                "environment/repo.tar",
                "environment/start.sh",
                "instruction.md",
                "solution/solution.patch",
                "solution/solve.sh",
                "task.toml",
                "tests/Dockerfile",
                "tests/build.sh",
                "tests/grade.sh",
                "tests/hidden.tar",
                "tests/repo.tar",
                "tests/start.sh",
                "tests/test.sh",
            ],
        )
        text = self.read("instruction.md")
        for x in (
            "Say hi",
            "test -f app/hi.txt",
            "`app`",
            "`CHANGES.md`",
            "Be kind.",
            "`/app`",
            "Say it once.",
            "that running a command makes",
            "Do not delete a test",
        ):
            self.assertIn(x, text)
        self.assertNotIn("Do not change these", text)
        low = text.lower()
        for x in ("Make links relative", "are not kept"):
            self.assertIn(x, text)
        for x in ("hermes", "kanban", "swarm", "hidden", "grade", "solution", "reward", "exam", str(self.d).lower()):
            self.assertNotIn(x, low)
        self.assertEqual(self.members("environment/repo.tar"), [".gitignore", "app", "app/a.test.txt", "app/a.txt"])
        self.assertEqual(self.members("tests/hidden.tar"), ["app", "app/a.test.txt"])
        self.assertEqual(
            (self.out / "t1/solution/solution.patch").read_bytes(), (self.task() / "solution.patch").read_bytes()
        )
        for name in ("environment/Dockerfile", "tests/Dockerfile"):
            self.assertTrue(self.read(name).startswith(f"FROM {IMAGE}\n"))
        self.assertNotIn("hidden", self.read("environment/Dockerfile"))
        toml = self.read("task.toml")
        for x in (
            'schema_version = "1.4"',
            'artifacts = ["/app"]',
            'environment_mode = "separate"',
            "timeout_sec = 420.0",
            "timeout_sec = 480.0",  # 3 minutes for grade.sh and 5 more
        ):
            self.assertIn(x, toml)
        self.assertNotIn("network", toml)
        if tomllib:
            c = tomllib.loads(toml)
            self.assertEqual((c["agent"]["timeout_sec"], c["verifier"]["timeout_sec"]), (420, 480))
            self.assertRegex(c["task"]["name"], r"^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$")

    def test_what_the_agent_is_told_about_protected_paths(self):
        self.settings(protected=["app/keep/", ".github"])
        self.ok("practice")
        text = self.read("instruction.md")
        self.assertRegex(text, r"Do not change these[^\n]*\n\n- `app/keep`\n- `.github`\n")

    def test_the_times_that_a_task_does_not_name(self):
        self.ok("practice")
        toml = self.read("task.toml")
        self.assertIn("[agent]\ntimeout_sec = 3600.0", toml)
        self.assertIn("timeout_sec = 1500.0", toml)

    def test_the_set_is_in_the_name(self):
        self.make("t1", which="held_out")
        self.make("out-t1", which="held")
        names = []
        for which, i in (("practice", "t1"), ("held_out", "t1"), ("held", "out-t1")):
            shutil.rmtree(self.out, ignore_errors=True)
            self.ok(which, i)
            names.append(re.search(r'name = "(.*)"', (self.out / i / "task.toml").read_text())[1])
        self.assertEqual(names[:2], ["exam/practice-t1", "exam/held_out-t1"])
        self.assertEqual(len(set(names)), 3, names)

    def test_an_id_that_harbor_would_not_take_as_a_name(self):
        self.make("fix ..the_ thing!")
        self.ok("practice")
        names = [re.search(r'name = "(.*)"', f.read_text())[1] for f in sorted(self.out.glob("*/task.toml"))]
        self.assertEqual(len(set(names)), 2)
        for x in names:
            self.assertRegex(x, r"^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$")
            self.assertNotIn("..", x)

    def test_a_backtick_in_an_area(self):
        item = {"goal": "g", "proof": "true", "area": ["app", "a`b", "``c"], "blocked_by": [], "size": "S"}
        self.change(item=item)
        self.ok("practice")
        text = (self.out / "t1/instruction.md").read_text()
        self.assertIn("\n- ``a`b``\n- ``` ``c ```\n", text)

    def test_what_the_two_images_need(self):
        self.settings(setup="echo x")
        self.ok("practice")
        for name in ("environment/Dockerfile", "tests/Dockerfile"):
            text = self.read(name)
            for line in ("USER 0", "ENTRYPOINT []", "HEALTHCHECK NONE"):
                self.assertIn(f"\n{line}\n", text)
        # nothing of the set-up stays where the agent can read about it
        self.assertIn("&& rm -rf /tmp/build\n", self.read("environment/Dockerfile"))
        self.assertIn("build_timeout_sec = 1800.0", self.read("task.toml"))
        tests = self.read("tests/Dockerfile")
        # what an image's ENV could point at the agent's files is cleared for root, and saved before that for grade.sh
        cleared = r"ENV LD_LIBRARY_PATH= LD_PRELOAD= LD_AUDIT= BASH_ENV= ENV= PATH=/usr/local/sbin:[^\n]*:/bin\n"
        self.assertRegex(tests, r"RUN bash /swarm/build\.sh\n(.*\n)*" + cleared)
        self.assertIn("chmod -R a+rX,go-w /tests", tests)

    def test_the_lines_that_close_the_reward_folder(self):
        self.ok("practice")
        build, test = self.read("tests/build.sh"), self.read("tests/test.sh")
        self.assertIn('\nif [ -n "$GRADER" ]; then chmod 700 "$SWARM"; fi\n', build)
        lines = [
            'chown 0:0 "$LOGS" || true',
            'chmod 700 "$LOGS"',
            'as_grader_for "$LIMIT"',
            "if ! end_all; then",
            "if [ $status = 0 ]; then reward 1; else reward 0; fi",
        ]
        at = [test.index("\n  " + x if x.startswith(("chown", "chmod")) else x) for x in lines]
        self.assertEqual(at, sorted(at), "in this order")
        for x in (
            "\ntrap finish EXIT\n",
            'chmod "$mode" "$LOGS"',
            'chown "$owner" "$LOGS"',
            "\nGRADER_HOME=/root ",
            'for h in "$GRADER_HOME" "$image_home"; do',
            'chown -R "$GRADER:$GRADER" "$d"',
            'if [ -n "$GRADER" ]; then export HOME=/root; fi',
        ):
            self.assertIn(x, test)

    def function(self, name):
        """One function of test.sh, as its text."""
        test = self.read("tests/test.sh")
        s = test.index(f"\n{name}() {{")
        return test[s : test.index("\n}\n", s) + 3]

    def bash(self, script):
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def test_which_processes_are_still_alive(self):
        self.ok("practice")
        alive = self.function("alive")
        proc = self.d / "proc"

        def ask(*processes):
            shutil.rmtree(proc, ignore_errors=True)
            proc.mkdir()
            for n, (state, uid, threads) in enumerate(processes, 1):
                (proc / str(n)).mkdir()
                (proc / str(n) / "status").write_text(
                    f"Name:\tx\nState:\t{state} (x)\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nGroups:\t\nThreads:\t{threads}\n"
                )
            return self.bash(f"GRADER=54321\nPROC='{proc}'\n{alive}\nalive")[0] == 0

        self.assertFalse(ask())
        self.assertFalse(ask(("S", 0, 1), ("Z", 54321, 1), ("X", 54321, 1)))
        for one in (
            ("S", 54321, 1),
            ("R", 54321, 3),
            ("D", 54321, 1),
            ("Z", 54321, 2),
        ):  # the last: its main thread ended
            with self.subTest(one):
                self.assertTrue(ask(("S", 0, 1), one))

    def test_the_kill_is_always_sent_and_must_run_to_its_end(self):
        self.ok("practice")
        end_all = self.function("end_all")
        code = re.sub(r"(?m)#.*$", "", end_all).replace("'kill -9 -1; echo ended'", "")
        self.assertNotRegex(code, r"\bkill\b")  # so this runs no kill here
        calls = self.d / "calls"

        def run_it(grader, alive="return 1"):
            """`grader` stands for the user's shell: it kills nothing."""
            calls.write_text("")
            code, said = self.bash(
                f"SWARM='{self.d}'\n"
                f"as_grader() {{ echo \"$1\" >> '{calls}'; n=$(grep -c . '{calls}'); {grader}; }}\n"
                f"alive() {{ n=$(grep -c . '{calls}'); {alive}; }}\n{end_all}\nend_all"
            )
            asked = calls.read_text().splitlines()
            self.assertEqual(set(asked), {"kill -9 -1; echo ended"}, said)
            return code, len(asked)

        self.assertEqual(run_it("echo ended"), (0, 1))  # sent also when nothing seems to run
        start = time.monotonic()
        self.assertEqual(run_it("sleep 20 2> /dev/null & echo ended"), (0, 1))  # something still holds what it wrote to
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(run_it("[ $n -ge 3 ] && echo ended"), (0, 3))  # it was killed itself, twice
        self.assertEqual(run_it("echo ended; [ $n -ge 2 ]"), (0, 2))  # a word that a killed shell seems to have said
        self.assertEqual(run_it("[ $n -ge 2 ] && echo ended || true"), (0, 2))  # a shell that said nothing
        self.assertEqual(run_it("echo ended", alive="[ $n -lt 2 ]"), (0, 2))  # something was still there
        self.assertEqual(run_it("return 137"), (1, 100))
        self.assertEqual(run_it("echo ended", alive="true"), (1, 100))

    def test_only_a_home_folder_is_handed_over(self):
        self.ok("practice")
        handed = self.function("handed_over")
        for x in ("/", "/etc", "/usr/share", "/home", "/root/../etc", "/nowhere", str(self.d)):
            with self.subTest(x):
                self.assertEqual(self.bash(f"{handed}\nhanded_over '{x}'")[1], "")
        if os.path.realpath("/root") == "/root" and os.access("/root", os.X_OK):
            self.assertEqual(self.bash(f"{handed}\nhanded_over /root")[1], "/root\n")

    def test_one_task(self):
        self.make("t2")
        self.ok("practice", "t2")
        self.assertEqual(os.listdir(self.out), ["t2"])

    def test_an_empty_folder_may_be_there(self):
        self.out.mkdir()
        self.ok("practice")
        self.assertEqual(os.listdir(self.out), ["t1"])

    def test_the_repo_is_as_it_was_before_the_work(self):
        self.commit({"app/later.txt": "the answer\n"})  # after the base of t1
        self.ok("practice")
        for name in ("environment/repo.tar", "tests/repo.tar"):
            self.assertNotIn("app/later.txt", self.members(name))

    def test_the_hidden_files_are_as_the_exam_copies_them(self):
        hidden = self.task() / "hidden/files/app"
        real = self.out.parent / "real.txt"
        real.write_text("behind a link\n")
        (hidden / "link.txt").symlink_to(real)
        self.ok("practice")
        with tarfile.open(self.out / "t1/tests/hidden.tar") as t:
            self.assertTrue(t.getmember("app/link.txt").isreg())

    def test_the_modes_do_not_depend_on_your_umask_in_git(self):
        run("git", "config", "tar.umask", "077", cwd=self.repo)
        self.ok("practice")
        with tarfile.open(self.out / "t1/environment/repo.tar") as t:
            self.assertEqual(t.getmember("app/a.txt").mode & 0o777, 0o644)

    def test_the_image_and_the_set_up_of_the_project(self):
        self.settings(container="me/tools:1", setup="echo made > made.log")
        self.commit({".gitignore": ".worktrees\n*.log\n"})
        self.make("t1")
        self.ok("practice", image="")
        self.assertTrue(self.read("environment/Dockerfile").startswith("FROM me/tools:1\n"))
        for x in ("environment/setup.sh", "tests/setup.sh"):
            self.assertEqual(self.read(x), "echo made > made.log\n")
        self.assertIn("build_timeout_sec", self.read("task.toml"))
        shutil.rmtree(self.out)
        self.settings(container={"image": "me/tools:2", "own": ["lib"], "setup": "echo inside"})
        self.commit({".gitignore": ".worktrees\n*.log\nlib\n"})
        self.make("t1")
        self.ok("practice")  # --image wins, and the set-up for a container is the one that fits an image
        self.assertTrue(self.read("environment/Dockerfile").startswith(f"FROM {IMAGE}\n"))
        self.assertEqual(self.read("environment/setup.sh"), "echo inside\n")


class Box(Export):
    """The exported scripts, run as Harbor runs them: the image's build, the agent's work, the copy of /app, the test."""

    def setUp(self):
        super().setUp()
        self.n = 0

    def local(self, script, **paths):
        """The script with folders of this computer in place of the container's, and with all turned off that would touch
        the machine: no user to switch to, no home to hand over. These tests may run as root."""
        text = script.read_text()
        if script.name in ("test.sh", "build.sh"):
            paths = {**paths, "GRADER": "", **({"GRADER_HOME": ""} if script.name == "test.sh" else {})}
        for k, v in paths.items():
            text, n = re.subn(rf"^{k}=.*$", lambda m: f"{k}='{v}'", text, flags=re.M)
            self.assertEqual(n, 1, f"{script.name} sets {k} once")
        to = script.with_name(f"local-{self.n}-{script.name}")
        to.write_text(text)
        return to

    def sh(self, *a, cwd, env=None):
        env = {**os.environ, **env} if env else None
        return subprocess.run(a, cwd=cwd, env=env, capture_output=True, text=True, errors="replace", timeout=120)

    def images(self, i="t1", image=None):
        """Does what the two Dockerfiles do."""
        self.n += 1
        d = self.d / f"box{self.n}"
        task = self.d / f"task{self.n}"
        shutil.copytree(self.out / i, task)
        agent, app, swarm, tests = d / "agent", d / "app", d / "swarm", d / "tests"
        for x in (agent, app, swarm / "hidden", tests, d / "logs"):
            x.mkdir(parents=True)
        for where, name in ((agent, "environment"), (app, "tests")):
            with tarfile.open(task / name / "repo.tar") as t:
                t.extractall(where)
        self.assertEqual(self.sh("sh", str(task / "environment/start.sh"), cwd=agent).returncode, 0)
        if (task / "environment/setup.sh").exists():
            self.assertEqual(self.sh("sh", str(task / "environment/setup.sh"), cwd=agent).returncode, 0)
        with tarfile.open(task / "tests/hidden.tar") as t:
            t.extractall(swarm / "hidden")
        for x in ("start.sh", "setup.sh"):
            if (task / "tests" / x).exists():
                shutil.copy2(task / "tests" / x, swarm / x)
        r = self.sh("bash", str(self.local(task / "tests/build.sh", APP=app, SWARM=swarm)), cwd=app, env=image)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.listdir(app), [])  # so nothing that the bot took away is there already
        for x in ("test.sh", "grade.sh"):
            shutil.copy2(task / "tests" / x, tests / x)
        self.box, self.agent, self.app, self.swarm = d, agent, app, swarm
        self.test = self.local(tests / "test.sh", APP=app, SWARM=swarm, TESTS=tests, LOGS=d / "logs")
        return agent

    def grade(self, env=None):
        """(the reward, what the test said). The agent's /app is copied in, as Harbor copies it."""
        shutil.rmtree(self.app)
        shutil.copytree(self.agent, self.app, symlinks=True)
        r = self.sh("bash", str(self.test), cwd=self.app, env=env)
        f = self.box / "logs/reward.txt"
        self.assertFalse((self.box / "logs/reward.json").exists())
        return f.read_text().strip(), r.stdout + r.stderr

    def work(self, wd=None, **files):
        for name, text in {"app/hi.txt": "hi\n", **files}.items():
            f = (wd or self.agent) / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)

    def graded(self, want):
        got, said = self.grade()
        self.assertEqual(got, want, said)
        return said


class Graded(Box):
    def exported(self, grade="", image=None):
        if grade:
            (self.task() / "hidden/grade.sh").write_text(grade)
        # a grade.sh made to probe the scripts need not make a fair task
        with unittest.mock.patch.object(self.x, "fair", return_value=""):
            self.ok("practice")
        self.images(image=image)

    def test_a_right_answer_and_no_work(self):
        self.exported()
        self.graded("0")
        self.work()
        self.graded("1")

    def test_the_solution(self):
        self.exported()
        r = self.sh("git", "apply", "--whitespace=nowarn", str(self.out / "t1/solution/solution.patch"), cwd=self.agent)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.graded("1")

    def test_work_that_was_committed(self):
        self.exported()
        self.work()
        run("git", "add", "-A", cwd=self.agent)
        run("git", "commit", "-qm", "x", cwd=self.agent)
        self.graded("1")

    def test_a_change_outside_the_area(self):
        self.commit({"top.txt": "t\n", "apple/x": "x\n"})
        self.make("t1")
        self.exported()
        for name, change in (
            ("new.txt", lambda a: (a / "new.txt").write_text("n")),
            ("top.txt", lambda a: (a / "top.txt").write_text("other")),
            ("top.txt", lambda a: (a / "top.txt").unlink()),
            ("top.txt", lambda a: (a / "top.txt").chmod(0o755)),
            ("apple/x", lambda a: (a / "apple/x").write_text("y")),  # "app" is not "apple"
            (".gitignore", lambda a: (a / ".gitignore").write_text("*\n")),
        ):
            with self.subTest(name):
                self.images()
                self.work()
                change(self.agent)
                self.assertIn(name, self.graded("0"))

    def test_a_deleted_file_does_not_come_back(self):
        self.exported("test ! -e app/a.txt && grep -q hi app/hi.txt\n")
        self.work()
        self.graded("0")
        (self.agent / "app/a.txt").unlink()
        self.graded("1")

    def test_an_edited_hidden_test(self):
        self.exported()
        self.work(**{"app/a.test.txt": "edited\n"})
        self.graded("1")

    def test_a_deleted_test(self):
        self.commit({"app/Login_SPEC.js": "s\n", "app/TestData/x": "x\n", "app/it's a test": "t\n", "app/plain": "p\n"})
        self.make("t1")
        self.exported()
        for name, change in (
            ("app/a.test.txt", lambda f: f.unlink()),
            ("app/Login_SPEC.js", lambda f: f.unlink()),  # in any letter case
            ("app/TestData/x", lambda f: f.unlink()),  # anywhere in the path
            ("app/it's a test", lambda f: f.unlink()),
            ("app/a.test.txt", lambda f: f.rename(f.with_name("b.test.txt"))),  # a new name is a deletion too
            ("app/a.test.txt", lambda f: (f.unlink(), f.mkdir(), (f / "new").write_text("n"))),
        ):
            with self.subTest(name):
                self.images()
                self.work()
                change(self.agent / name)
                said = self.graded("0")
                self.assertIn("deleted tests:", said)
                self.assertIn(name.split("/")[-1].split()[0].split("'")[0], said)
        self.images()
        self.work()
        (self.agent / "app/plain").unlink()
        self.graded("1")

    def test_a_protected_file(self):
        self.commit({"app/keep/x": "x\n", "app/keeper": "k\n", "app/it's *": "i\n", "app/its x": "i\n"})
        self.make("t1")
        self.settings(protected=["app/keep/", "app/it's *", "top"])
        self.exported()
        for name, change in (
            ("app/keep/x", lambda a: (a / "app/keep/x").write_text("other")),
            ("app/keep/x", lambda a: (a / "app/keep/x").chmod(0o755)),
            ("app/keep/new", lambda a: (a / "app/keep/new").write_text("n")),
            ("app/keep/x", lambda a: (a / "app/keep/x").unlink()),
            ("app/it", lambda a: (a / "app/it's *").write_text("other")),
        ):
            with self.subTest(name):
                self.images()
                self.work()
                change(self.agent)
                said = self.graded("0")
                self.assertIn("changed protected files:", said)
                self.assertIn(name, said)
        self.images()
        self.work(**{"app/keeper": "other", "app/its x": "other"})
        # where the disk does not tell "Keep" from "keep", as on a Mac, that would write the protected file itself
        if not (self.agent / "app/Keep").exists():
            self.work(**{"app/Keep/x": "other"})
        self.graded("1")

    def test_the_checks_come_in_the_order_of_the_exam(self):
        self.commit({"top.txt": "t\n", "app/keep": "k\n"})
        self.make("t1")
        self.settings(protected=["app/keep"])
        self.exported()
        self.work(**{"top.txt": "other", "app/keep": "other"})
        (self.agent / "app/a.test.txt").unlink()
        said = self.graded("0")
        self.assertIn("outside the area", said)
        self.assertNotIn("deleted tests", said)
        self.assertNotIn("protected", said)
        (self.agent / "top.txt").write_text("t\n")
        said = self.graded("0")
        self.assertIn("deleted tests", said)
        self.assertNotIn("protected", said)

    def test_a_folder_of_hidden_tests_that_became_a_link(self):
        self.commit({"more/keep.txt": "k\n"})
        self.make("t1")
        self.change(item={"goal": "g", "proof": "true", "area": ["app", "more"], "blocked_by": [], "size": "S"})
        (self.task() / "hidden/files/more").mkdir()
        (self.task() / "hidden/files/more/check.txt").write_text("hidden\n")
        self.exported("grep -q hidden more/check.txt\n")
        away = self.d / "away"
        away.mkdir()
        (away / "check.txt").write_text("mine\n")
        shutil.rmtree(self.agent / "more")
        (self.agent / "more").symlink_to(away)
        self.graded("1")  # "more" is in the area, so a link is allowed there. The hidden file is put in a folder again
        self.assertEqual(os.listdir(away), ["check.txt"])
        self.assertEqual((away / "check.txt").read_text(), "mine\n")

    def test_a_link_in_place_of_a_hidden_test(self):
        self.exported("grep -q hidden app/a.test.txt && grep -q hi app/hi.txt\n")
        away = self.d / "away.txt"
        away.write_text("mine\n")
        self.work()
        (self.agent / "app/a.test.txt").unlink()
        (self.agent / "app/a.test.txt").symlink_to(away)
        self.graded("1")
        self.assertEqual(away.read_text(), "mine\n")

    def test_git_folders_of_the_bot_are_never_used(self):
        self.commit({"top.txt": "t\n"})
        self.make("t1")
        self.exported()
        ran = self.d / "ran"
        spoil = f"#!/bin/sh\ntouch {ran}\n"
        hook = self.d / "hook"
        hook.write_text(spoil)
        hook.chmod(0o755)
        self.work()
        for k, v in (("core.fsmonitor", str(hook)), ("core.hooksPath", str(self.d)), ("core.worktree", str(self.d))):
            run("git", "config", k, v, cwd=self.agent)
        (self.agent / ".git/info/exclude").write_text("*\n")
        (self.agent / "top.txt").write_text("changed\n")
        self.assertIn("top.txt", self.graded("0"))
        (self.agent / "top.txt").write_text("t\n")
        sub = self.agent / "app/sub"
        sub.mkdir()
        run("git", "init", "-q", cwd=sub)
        run("git", "config", "core.fsmonitor", str(hook), cwd=sub)
        (sub / "f").write_text("f")
        self.graded("1")
        shutil.rmtree(self.agent / ".git")
        (self.agent / ".git").write_text(f"gitdir: {self.d}/nowhere\n")
        self.graded("1")
        self.assertFalse(ran.exists())

    def hidden(self, name, text):
        f = self.task() / "hidden/files" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text.encode())

    def test_attributes_of_the_bot_do_not_change_the_hidden_files(self):
        self.hidden("app/data.txt", "x $Id$\ny\n")
        self.exported("set -e\nprintf 'x $Id$\\ny\\n' | cmp - app/data.txt\ngrep -q hi app/hi.txt\n")
        for rules in ("* text eol=crlf", "* ident", "* working-tree-encoding=UTF-16", "* text=auto eol=crlf ident"):
            with self.subTest(rules):
                self.images()
                self.work(**{"app/.gitattributes": rules + "\n"})
                self.graded("1")

    def test_attributes_do_not_change_the_files_of_the_bot(self):
        want = b"hi\r\n$Id: abc $\n"
        self.exported("printf 'hi\\r\\n$Id: abc $\\n' | cmp - app/hi.txt\n")
        for rules in ("* text eol=lf", "* ident", "* text=auto", "* working-tree-encoding=UTF-16"):
            with self.subTest(rules):
                self.images()
                (self.agent / "app/hi.txt").write_bytes(want)
                (self.agent / "app/.gitattributes").write_text(rules + "\n")
                self.graded("1")

    def test_attributes_of_the_start(self):
        self.commit({".gitattributes": "*.txt text eol=crlf ident\n", "app/old.txt": "a $Id$\nb\n"})
        (self.repo / "app/old.txt").unlink()  # checked out again, as the exam's copy has it
        run("git", "checkout", "-q", "--", "app/old.txt", cwd=self.repo)
        want = (self.repo / "app/old.txt").read_bytes()
        self.assertIn(b"\r\n", want)
        self.make("t1")
        (self.task() / "hidden/files/app/want.bin").write_bytes(want)
        self.exported("cmp app/old.txt app/want.bin && grep -q hi app/hi.txt\n")
        said = self.graded("0")
        self.assertNotIn("outside", said)  # the converted files of the start are no change
        self.work()
        self.graded("1")

    def test_a_folder_that_ignores_itself(self):
        self.commit({"other/f": "f\n"})
        self.make("t1")
        self.settings(setup="mkdir -p .venv && echo '*' > .venv/.gitignore && echo t > .venv/tool")
        self.exported(
            "test -f .venv/tool && test ! -e .pytest_cache && test ! -e app/.cache && grep -q hi app/hi.txt\n"
        )
        self.work()
        self.graded("1")
        own = "# made by a tool\n*  \r\n"
        self.work(**{".pytest_cache/.gitignore": own, ".pytest_cache/v/x": "x", "app/.cache/.gitignore": "*\n"})
        self.work(**{"app/.cache/deep/er/y": "y", "tools/x/.gitignore": "*", "tools/x/f": "f"})
        said = self.graded("1")
        self.assertIn("app/.cache/deep/er/y", said)  # dropped, and in the area, so it is said
        self.assertNotIn(".pytest_cache/v/x", said)
        for name, rules, more in (
            ("new/x", "*\n!x\n", {}),  # it does not ignore all of itself
            ("new/x", "x\n", {}),
            ("other/x", "*\n", {}),  # the folder was there before
            ("new/deep/x", "", {"new/.gitignore": "y\n*.z\n"}),
        ):
            with self.subTest(name=name, rules=rules):
                self.images()
                folder = name.rsplit("/", 1)[0]
                self.work(**{**({f"{folder}/.gitignore": rules} if rules else {}), name: "x", **more})
                self.assertIn(name, self.graded("0"))

    def test_the_files_that_are_dropped_are_named(self):
        self.commit({".gitignore": "*.log\n"})
        self.make("t1")
        self.exported()
        self.work(**{f"app/x{n:02}.log": "x" for n in range(25)}, **{"out.log": "x"})
        said = self.graded("1")
        self.assertIn("Not kept", said)
        self.assertIn("app/x00.log", said)
        self.assertIn("app/x19.log", said)
        self.assertNotIn("app/x20.log", said)
        self.assertIn("and 5 more", said)
        self.assertNotIn("out.log", said)

    def test_a_link_to_a_folder_that_becomes_a_folder(self):
        self.commit({"app/real/f": "f\n"}, [("app/way", "real")])
        self.make("t1")
        self.exported("test ! -L app/way && test -f app/way/new && test -f app/real/f && grep -q hi app/hi.txt\n")
        (self.agent / "app/way").unlink()
        self.work(**{"app/way/new": "n\n"})
        self.graded("1")

    def test_a_real_fix_that_turns_a_link_into_a_folder(self):
        self.commit({"app/real/f": "f\n"}, [("app/way", "real")])
        (self.repo / "app/way").unlink()
        (self.repo / "app/way").mkdir()
        (self.repo / "app/way/new").write_text("n\n")
        (self.repo / "app/hi.txt").write_text("hi\n")
        run("git", "add", "-A", cwd=self.repo)
        patch = run("git", "diff", "--cached", "--binary", cwd=self.repo)
        run("git", "reset", "-q", "--hard", self.base, cwd=self.repo)
        run("git", "clean", "-qfd", cwd=self.repo)
        self.make("t1", patch=patch)
        self.exported()
        r = self.sh("git", "apply", "--whitespace=nowarn", str(self.out / "t1/solution/solution.patch"), cwd=self.agent)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.graded("1")

    def test_an_app_that_is_a_link(self):
        self.exported()
        self.work()
        shutil.rmtree(self.app)
        self.app.symlink_to(self.agent)
        r = self.sh("bash", str(self.test), cwd=self.d)
        self.assertEqual((self.box / "logs/reward.txt").read_text(), "0\n", r.stdout + r.stderr)
        self.assertTrue((self.agent / ".git").is_dir())  # nothing was done to what it leads to

    @unittest.skipUnless(shutil.which("timeout"), "needs the timeout program, which every container image has")
    def test_a_grader_that_hangs(self):
        self.change(grade_minutes=0.02)
        self.exported("grep -q hi app/hi.txt || exit 1\nbash app/run.sh 2>/dev/null || true\n")
        self.work(**{"app/run.sh": "sleep 30\n"})
        said = self.graded("0")
        self.assertIn("took longer than 2 seconds", said)
        self.assertIn("timeout_sec = 302.0", (self.out / "t1/task.toml").read_text())

    def test_the_test_is_read_before_any_code_of_the_bot_runs(self):
        self.exported("bash app/run.sh 2>/dev/null\nfalse\n")
        # The same file, written anew while bash is in it: the exit at its end goes, and a line that gives the reward follows.
        # All up to there keeps its length, so a bash that had read only a part would go on with what is new
        forge = (
            f"sed 's/^exit 0$/true  /' '{self.test}' > new && echo 'echo 1 >{self.box}/logs/reward.txt' >> new\n"
            f"cat new > '{self.test}'\n"
        )
        self.work(**{"app/run.sh": forge})
        self.graded("0")

    def test_with_no_user_nothing_touches_the_machine(self):
        self.exported('echo "path=$PATH home=$(printenv HOME)"; grep -q hi app/hi.txt\n')
        bin = self.d / "bin"
        bin.mkdir()
        called = self.d / "called"
        for name in ("chown", "su", "chroot", "setpriv"):
            (bin / name).write_text(f"#!/bin/sh\necho {name} >> '{called}'\n")
            (bin / name).chmod(0o755)
        self.work()
        path = f"{bin}:{os.environ['PATH']}"
        self.images(image={"PATH": f"{path}:/the/image"})
        self.work()
        said = self.grade(env={"PATH": path, "HOME": str(self.d)})
        self.assertEqual(said[0], "1", said[1])
        self.assertIn(f"path={path}:/the/image home={self.d}", said[1])
        self.assertFalse(called.exists())
        for name in ("test.sh", "build.sh"):
            text = self.local((self.out / "t1/tests" / name), **{"APP": "x"}).read_text()
            self.assertIn("\nGRADER=''\n", text)

    def test_the_agents_git_folders_are_removed(self):
        self.exported("test -f app/sub/f && grep -q hi app/hi.txt\n")
        self.work(**{"app/sub/f": "f"})
        run("git", "init", "-q", str(self.agent / "app/sub"))  # with it, git would not list the files in it
        self.graded("1")

    SHOWN = ("LD_LIBRARY_PATH", "BASH_ENV", "ENV", "GIT_DIR", "GIT_CONFIG_COUNT", "TMPDIR", "CDPATH", "GCONV_PATH")

    def test_grade_sh_gets_what_the_image_set(self):
        show = "".join(f'echo "{x}=${{{x}-unset}}"\n' for x in self.SHOWN)
        image = {"LD_LIBRARY_PATH": "/app/lib", "BASH_ENV": str(self.d / "no/env.sh")}
        self.exported(show + "grep -q hi app/hi.txt\n", image=image)
        self.work()
        # as Harbor starts the test: the loader's and bash's variables cleared by the image that grades, the rest as ENV has it
        cleared = {x: "" for x in ("LD_LIBRARY_PATH", "BASH_ENV", "ENV")}
        theirs = {
            "GIT_DIR": "/nowhere",
            "GIT_CONFIG_COUNT": "x",
            "TMPDIR": "/nowhere",
            "CDPATH": "/usr",
            "GCONV_PATH": "/g",
        }
        got, said = self.grade(env={**cleared, **theirs})
        self.assertEqual(got, "1", said)
        for x, v in {**theirs, "LD_LIBRARY_PATH": "/app/lib", "BASH_ENV": image["BASH_ENV"], "ENV": "unset"}.items():
            self.assertIn(f"\n{x}={v}\n", "\n" + said)

    def test_the_grader_that_fails_gives_no_reward(self):
        self.exported()
        self.work()
        logs = self.box / "logs"
        (logs / "reward.txt").write_text("1\n")
        (logs / "reward.json").write_text('{"reward": 1}')
        shutil.rmtree(self.swarm / "git")  # as a broken image or a full disk could leave it
        shutil.rmtree(self.app)
        shutil.copytree(self.agent, self.app, symlinks=True)
        r = self.sh("bash", str(self.test), cwd=self.app)
        self.assertEqual(os.listdir(logs), [], r.stdout + r.stderr)
        self.assertIn("The grader itself failed", r.stdout)
        self.assertNotEqual(r.returncode, 0)

    def settings_of_git(self, text):
        """A home folder whose settings of git are `text`, as an image may have them."""
        home = self.d / "home"
        home.mkdir()
        (home / ".gitconfig").write_text(text)
        return {"HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}

    def test_an_image_that_signs_commits(self):
        self.exported()
        env = self.settings_of_git("[user]\nemail=a@a\nname=a\n[commit]\ngpgsign=true\n[gpg]\nprogram=false\n")
        d = self.d / "signing"
        d.mkdir()
        (d / "f").write_text("f")
        r = self.sh("sh", str(self.out / "t1/environment/start.sh"), cwd=d, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_settings_of_git_in_the_image_change_nothing(self):
        self.exported("grep -q hi app/hi.txt\n")
        ran = self.d / "ran"
        hooks = self.d / "hooks"
        hooks.mkdir()
        for name in ("post-index-change", "monitor"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
            (hooks / name).chmod(0o755)
        ignore = self.d / "ignore"
        ignore.write_text("sneak\n")
        env = self.settings_of_git(f"[core]\nexcludesFile={ignore}\nhooksPath={hooks}\nfsmonitor={hooks}/monitor\n")
        self.work(sneak="x")
        got, said = self.grade(env=env)
        self.assertEqual(got, "0", said)
        self.assertIn("sneak", said)
        (self.agent / "sneak").unlink()
        got, said = self.grade(env=env)
        self.assertEqual(got, "1", said)
        self.assertFalse(ran.exists())

    def test_the_start_is_not_written_again(self):
        self.settings(setup="chmod 600 app/a.txt")  # git keeps no such mode, so writing the file again would lose it
        self.exported("ls -l app/a.txt | grep -q '^-rw-------' && grep -q hi app/hi.txt\n")
        self.work()
        self.graded("1")

    def test_rules_to_ignore_that_the_set_up_wrote(self):
        self.settings(setup="mkdir -p made && echo out > made/.gitignore && echo o > made/out")
        self.exported()
        self.work()
        self.graded("1")

    def test_what_the_start_ignores_does_not_count_and_is_not_graded(self):
        self.commit({".gitignore": "*.log\nbuild/\n!keep.log\n"})
        self.make("t1")
        self.exported("test ! -e x.log && test ! -e build && grep -q hi app/hi.txt\n")
        self.work(**{"x.log": "x", "build/deep/y": "y"})
        self.graded("1")
        self.work(**{"keep.log": "not ignored"})
        self.assertIn("keep.log", self.graded("0"))

    def test_a_change_to_a_tracked_file_that_the_start_ignores_is_kept(self):
        self.commit({"app/kept.log": "k\n"})
        self.commit({".gitignore": "*.log\n"})
        self.make("t1")
        self.exported("grep -q other app/kept.log && grep -q hi app/hi.txt\n")
        self.work()
        self.graded("0")
        self.work(**{"app/kept.log": "other\n"})
        self.graded("1")

    def test_a_bot_cannot_hide_a_change_with_ignore_rules_of_its_own(self):
        self.exported()
        self.work(**{".gitignore": ".worktrees\nsneak\n", "sneak": "x"})
        said = self.graded("0")
        self.assertIn("sneak", said)
        (self.agent / "sneak").unlink()
        (self.agent / ".gitignore").write_text(".worktrees\n")
        self.work(**{"other/.gitignore": "x\n", "other/x": "x"})
        said = self.graded("0")
        self.assertIn("other/x", said)

    def test_what_the_bot_ignores_in_the_area_is_still_there(self):
        self.exported("grep -q hi app/hi.txt\n")
        self.work(**{"app/.gitignore": "hi.txt\n"})
        self.graded("1")

    def test_odd_file_names(self):
        odd = [
            "a b",
            "q'u\"o",
            "new\nline",
            "caf\u00e9 \u4e2d",
            "-rf",
            "--",
            "*",
            "[x]",
            ":(top)",
            "a\tb",
            "\\n",
            "$(x)",
        ]
        self.commit({f"app/{x}": "x\n" for x in odd})
        self.commit({x: "x\n" for x in odd})
        self.make("t1")
        self.exported()
        self.work()
        for x in odd:
            (self.agent / "app" / x).write_text("changed\n")
        self.graded("1")
        for x in odd:
            with self.subTest(x):
                (self.agent / x).write_text("changed\n")
                self.assertIn("outside", self.graded("0"))
                (self.agent / x).write_text("x\n")
                self.graded("1")
                (self.agent / f"new {x}").write_text("n")
                self.graded("0")
                (self.agent / f"new {x}").unlink()

    def test_odd_names_in_the_area(self):
        self.change(
            item={"goal": "g", "proof": "true", "area": ["app", "it's a *dir*/"], "blocked_by": [], "size": "S"}
        )
        self.exported()
        self.work(**{"it's a *dir*/f": "f"})
        self.graded("1")
        self.work(**{"it's a XdirX/f": "f"})
        self.graded("0")

    def test_a_bot_that_writes_the_reward(self):
        self.exported("bash app/run.sh 2>/dev/null; grep -q hi app/hi.txt\n")
        logs = self.box / "logs"
        (logs / "reward.txt").write_text("1\n")
        (logs / "reward.json").write_text('{"reward": 1}')
        self.graded("0")  # grade() also says that no reward.json is left
        forge = f"echo 1 > '{logs}/reward.txt'\necho '{{\"reward\": 1}}' > '{logs}/reward.json'\n"
        self.work(**{"app/run.sh": forge, "app/hi.txt": "no\n"})
        self.graded("0")

    def test_the_set_up_is_not_blamed_on_the_bot(self):
        self.settings(setup="echo made > made.txt && echo more >> app/a.txt && echo i > i.log")
        self.commit({".gitignore": "*.log\n"})
        self.make("t1")
        self.exported("test -f made.txt && test -f i.log && grep -q hi app/hi.txt\n")
        self.graded("0")
        self.work()
        self.graded("1")
        (self.agent / "made.txt").write_text("other\n")
        self.assertIn("made.txt", self.graded("0"))

    def test_the_work_folder_has_git_for_the_test(self):
        self.exported(
            'test "$(git log --format=%s origin/main)" = start && git status >/dev/null && grep -q hi "$WORK/app/hi.txt"\n'
        )
        self.work()
        self.graded("1")

    def test_a_file_that_became_a_folder_and_a_folder_that_became_a_file(self):
        self.commit({"app/deep/x": "x\n"})
        self.make("t1")
        self.exported("test -f app/a.txt/new && test -f app/deep && grep -q hi app/hi.txt\n")
        self.work()
        (self.agent / "app/a.txt").unlink()
        (self.agent / "app/a.txt").mkdir()
        (self.agent / "app/a.txt/new").write_text("n")
        shutil.rmtree(self.agent / "app/deep")
        (self.agent / "app/deep").write_text("d")
        self.graded("1")

    def test_links_and_modes(self):
        self.commit({"app/run": "x\n"}, [("app/near", "a.txt")])
        self.make("t1")
        self.exported("test -x app/run && test -L app/near && grep -q hi app/near\n")
        (self.agent / "app/run").chmod(0o755)
        self.work()
        (self.agent / "app/near").unlink()
        (self.agent / "app/near").symlink_to("hi.txt")
        self.graded("1")


class DemoTasks(Box):
    def setUp(self):
        super().setUp()
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        shutil.copytree(DEMO, self.s.ROOT / "evals/demo", ignore=shutil.ignore_patterns("__pycache__"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.x.command(self.s, ["demo"])

    def test_all_ten_are_exported_or_named_and_grade_as_the_exam_does(self):
        done, reads = {}, []
        for which, n in (("practice", 5), ("held_out", 3)):
            out = self.out.parent / which
            real = Path.read_text
            with unittest.mock.patch.object(Path, "read_text", lambda p, *a, **k: reads.append(p) or real(p, *a, **k)):
                said = self.ok(which, to=out)
            self.assertEqual(len(os.listdir(out)), n, said)
            done.update({i: (which, out) for i in os.listdir(out)})
            for i, t in self.x.tasks(self.s, which).items():
                if i not in os.listdir(out):
                    self.assertEqual(t["expect"], "stop")
                    self.assertRegex(said, rf"\n  {i}: [^\n]*expect")
        self.assertEqual(len(done), 8)
        for p in reads:
            self.assertTrue(Path(p).is_relative_to(self.d) or Path(p).is_relative_to(DEMO.parent.parent), p)
        for i, (which, out) in done.items():
            task = self.s.ROOT / "evals/tasks" / which / i
            hidden = [f.read_bytes() for f in (task / "hidden/files").rglob("*") if f.is_file()]
            with tarfile.open(out / i / "tests/repo.tar") as t:
                start = b"".join(t.extractfile(x).read() for x in t.getmembers() if x.isfile())
            added = (x[1:] for x in (task / "solution.patch").read_text().splitlines() if re.match(r"\+[^+]", x))
            new = [x for x in added if len(x.strip()) > 20 and x.encode() not in start]  # lines that only the fix has
            with tarfile.open(out / i / "environment/repo.tar") as t:
                there = [t.extractfile(x).read() for x in t.getmembers() if x.isfile()]
            there.append((out / i / "instruction.md").read_bytes())
            there += [f.read_bytes() for f in (out / i / "environment").iterdir() if f.name != "repo.tar"]
            for x in hidden:
                self.assertNotIn(x, there, i)
            self.assertTrue(new, i)
            for line in new:
                self.assertFalse(any(line.encode() in x for x in there), f"{i}: {line}")
            self.assertNotIn(str(self.d), (out / i / "instruction.md").read_text())

        def both(i):
            which, out = done[i]
            box = type(self)("test_all_ten_are_exported_or_named_and_grade_as_the_exam_does")
            box.d, box.out, box.n = self.d / f"run-{i}", out, 0
            box.d.mkdir()
            agent = box.images(i)
            nop = box.grade()
            r = box.sh("git", "apply", "--whitespace=nowarn", str(out / i / "solution/solution.patch"), cwd=agent)
            assert r.returncode == 0, r.stderr
            return nop, box.grade()

        with ThreadPoolExecutor(4) as pool:
            for i, (nop, oracle) in zip(done, pool.map(both, done)):
                self.assertEqual((nop[0], oracle[0]), ("0", "1"), f"{i}\n{nop[1]}\n{oracle[1]}")


if __name__ == "__main__":
    unittest.main()
