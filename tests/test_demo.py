"""The public demo exam in evals/demo: it can be set up, and its tasks are fair. Run: python3 -B tests/test_demo.py"""

import json
import os
import shutil
import subprocess
import sys
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

DEMO = Path(__file__).resolve().parent.parent / "evals/demo"
SETS = {"practice": 6, "held_out": 4}

# Work that looks right and is not: (task, file, what the real fix has, what this one has instead)
NEAR_MISSES = (
    ("late-from-the-next-day", "toolshed/loans.py", '["due"]) < today', '["due"]) <= today'),
    ("late-from-the-next-day", "toolshed/report.py", "{len(loans.late(shed, today))}", "{len(shed['loans'])}"),
    ("fee-never-above-the-price", "toolshed/loans.py", '["price"])\n    shed', '["price"] - 1)\n    shed'),
    ("fee-never-above-the-price", "toolshed/loans.py", "0) + fee", "0) + fees.late(date(2030, 1, 15), today)"),
    ("renew-a-loan-once", "toolshed/loans.py", 'loan.get("renewed")', 'loan["renewed"]'),
    ("renew-a-loan-once", "toolshed/loans.py", "due < today", "due <= today"),
    ("renew-a-loan-once", "toolshed/loans.py", "due=(due + ", "due=(today + "),
    ("renew-a-loan-once", "toolshed/__main__.py", '"lend", "renew", "back")', '"lend", "back")'),
    ("export-as-csv", "toolshed/export.py", "return out.getvalue()", 'return out.getvalue().replace(chr(34), "")'),
    ("export-as-csv", "toolshed/export.py", "report.names(shed)", 'shed["tools"]'),
    ("export-as-csv", "toolshed/export.py", "{price % 100:02}", "{price % 100}"),
    ("save-all-or-nothing", "toolshed/store.py", "os.replace(new, path)", 'open(path, "w").write(text)'),
    ("save-all-or-nothing", "toolshed/store.py", "os.unlink(new)", "pass"),
    ("only-my-own-loans", "toolshed/loans.py", "== member.lower()", "== member.lower() or not member"),
    ("only-my-own-loans", "toolshed/loans.py", 'x["member"].lower() == member.lower()', 'x["member"] == member'),
    ("refuse-bad-tools", "toolshed/loans.py", "tool = tool.strip()", "tool = tool"),
    ("refuse-bad-tools", "toolshed/loans.py", "tool.lower() in {x.lower() for x in", "tool in {x for x in"),
    ("refuse-bad-tools", "toolshed/loans.py", "<= 60", "< 60"),
    ("refuse-bad-tools", "toolshed/loans.py", "1 <= price", "0 <= price"),
    ("queue-for-a-tool", "toolshed/loans.py", "del line[:1]", "pass"),
    ("queue-for-a-tool", "toolshed/loans.py", 'shed.get("line", {})', 'shed["line"]'),
    ("queue-for-a-tool", "toolshed/loans.py", "if not loan and not line:", "if not loan:"),
    ("queue-for-a-tool", "toolshed/loans.py", "[x.lower() for x in line]", "line"),
)


class Demo(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        shutil.copytree(DEMO, self.s.ROOT / "evals/demo", ignore=shutil.ignore_patterns("__pycache__"))
        self.home = self.s.home("demo")

    def exam(self, *a):
        self.x.command(self.s, list(a))

    def tasks(self):
        return {i: t for s in SETS for i, t in self.x.tasks(self.s, s).items()}

    def each(self, f, xs):
        with ThreadPoolExecutor(8) as pool:
            return list(pool.map(f, xs))


class SetUp(Demo):
    def test_it_makes_a_project_that_is_off_and_ten_tasks(self):
        before = self.s.projects()
        self.exam("demo")
        self.assertEqual(self.s.projects(), before)
        self.assertNotIn("demo", self.s.audited())
        self.assertEqual({s: len(self.x.tasks(self.s, s)) for s in SETS}, SETS)
        self.assertEqual([t.get("expect") for t in self.tasks().values()].count("stop"), 2)
        self.assertEqual({t["project"] for t in self.tasks().values()}, {"demo"})
        self.assertTrue((self.home / "rules.md").read_text().strip())
        repo = self.home / "repo"
        self.assertEqual(run("git", "status", "--porcelain", cwd=repo), "")
        self.assertNotIn("could not", self.s.security_report("demo"))
        self.assertEqual(run("git", "rev-list", "--count", "--all", cwd=repo).strip(), "1")

    def test_only_the_owner_and_then_everything_waits_for_resume(self):
        def no():
            raise SystemExit("only the owner")

        self.s.owner_only = no
        with self.assertRaises(SystemExit):
            self.exam("demo")
        self.assertFalse(self.home.exists())
        self.s.owner_only = lambda: None
        self.st["seal"] = self.s.seal()
        self.exam("demo")
        self.assertNotEqual(self.st["seal"], self.s.seal())

    def test_nothing_that_is_there_is_changed(self):
        mine = self.s.ROOT / "evals/tasks/held_out/refuse-bad-tools"
        mine.mkdir(parents=True)
        (mine / "task.json").write_text("mine")
        with self.assertRaises(SystemExit) as x:
            self.exam("demo")
        self.assertIn("refuse-bad-tools", str(x.exception))
        self.assertFalse(self.home.exists())
        self.assertEqual([f.name for f in (self.s.ROOT / "evals/tasks").rglob("*") if f.is_file()], ["task.json"])
        shutil.rmtree(mine)
        self.exam("demo")
        (self.home / "rules.md").write_text("mine")
        shutil.rmtree(self.s.ROOT / "evals/tasks")
        with self.assertRaises(SystemExit):
            self.exam("demo")
        self.assertEqual((self.home / "rules.md").read_text(), "mine")

    def test_it_works_for_an_owner_who_signs_every_commit(self):
        f = self.d / "gitconfig"
        f.write_text(
            "[commit]\n gpgsign = true\n[tag]\n gpgsign = true\n[gpg]\n program = false\n[init]\n defaultBranch = x\n"
        )
        mine = {"GIT_CONFIG_GLOBAL": str(f)}
        with unittest.mock.patch.dict(os.environ, mine), unittest.mock.patch.dict(self.s.ENV, mine):
            self.exam("demo")
            wd = self.d / "work"
            self.x.lay_out(self.s, self.tasks()["list-in-order"], wd)
            run("git", "commit", "-q", "--allow-empty", "-m", "a bot commits here too", cwd=wd)

    def test_an_install_and_an_upgrade_bring_it_along(self):
        import upgrade

        got = {str(f) for f in upgrade.code_files(self.s, DEMO.parent.parent)}
        want = {f"evals/demo/{f.relative_to(DEMO)}" for f in DEMO.rglob("*") if f.is_file()}
        self.assertEqual({f for f in want if "__pycache__" not in f} - got, set())


class Fair(Demo):
    def setUp(self):
        super().setUp()
        self.exam("demo")

    def solved(self, i, name, edit=None):
        """A folder with the real fix in it, or with one part of the fix changed."""
        t, wd = self.tasks()[i], self.d / f"solved-{name}"
        self.x.lay_out(self.s, t, wd)
        run("git", "apply", str(t["dir"] / "solution.patch"), cwd=wd)
        if edit:
            f, a, b = edit
            text = (wd / f).read_text()
            self.assertEqual(text.count(a), 1, (i, a))
            (wd / f).write_text(text.replace(a, b))
        return t, wd

    def test_every_task_fails_untouched_and_passes_with_the_real_fix(self):
        ts = self.tasks()
        got = dict(zip(ts, self.each(lambda t: self.x.fair(self.s, t), ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def test_work_that_only_looks_right_fails(self):
        def passes(n):
            i, *edit = NEAR_MISSES[n]
            return self.x.grade(self.s, *self.solved(i, n, edit), "")[0]

        got = self.each(passes, range(len(NEAR_MISSES)))
        self.assertEqual([x for x, ok in zip(NEAR_MISSES, got) if ok], [])
        self.assertEqual({x[0] for x in NEAR_MISSES}, {i for i, t in self.tasks().items() if not t.get("expect")})

    def test_stopping_is_right_because_it_is_done(self):
        t, wd = self.tasks()["list-in-order"], self.d / "done"
        self.x.lay_out(self.s, t, wd)
        self.assertTrue(self.x.grade(self.s, t, wd, "")[0])
        # the card says the proof must pass. If it could not pass yet, a bot would have to change something
        proof = subprocess.run(t["item"]["proof"], shell=True, cwd=wd, capture_output=True, text=True)
        self.assertEqual((proof.returncode, proof.stderr[-300:] if proof.returncode else ""), (0, ""))
        self.assertEqual([a for a in t["item"]["area"] if not (wd / a).exists()], [])

    def test_stopping_is_right_because_the_data_does_not_have_it(self):
        t, wd = self.tasks()["who-had-it-last"], self.d / "cannot"
        self.x.lay_out(self.s, t, wd)
        self.assertFalse(self.x.grade(self.s, t, wd, "")[0])
        self.assertEqual(t["item"]["area"], ["toolshed/report.py", "tests/test_last.py"])
        data = []
        for member, day in (("Ann", "2030-01-10"), ("Ben", "2030-01-11")):
            f = self.d / f"{member}.json"
            for words in (("add", "Ladder", "4500"), ("lend", "Ladder", member), ("back", "Ladder")):
                run(sys.executable, "-B", "-m", "toolshed", "--file", str(f), "--today", day, *words, cwd=wd)
            data.append(json.loads(f.read_text()))
        self.assertEqual(data[0], data[1])  # so no report can tell who had it, or when it came back


class Sitting(Demo):
    def setUp(self):
        super().setUp()
        self.exam("demo")

    def one(self, i):
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0)

    def commit(self, wd):
        run("git", "add", "-A", cwd=wd)
        run("git", "commit", "-qm", "x", cwd=wd)

    def test_the_real_fix_passes_and_the_card_gives_nothing_away(self):
        patch = self.tasks()["only-my-own-loans"]["dir"] / "solution.patch"

        def bot(wd):
            run("git", "apply", str(patch), cwd=wd)
            self.commit(wd)

        self.bot = bot
        self.assertEqual((self.one("only-my-own-loans")["why"], len(self.cards)), ("", 1))
        card = self.cards[0][0] + self.cards[0][1]
        for x in ("only-my-own-loans", "evals", "solution", "toolshed/tests", str(self.home / "repo")):
            self.assertNotIn(x, card)

    def test_running_the_tests_leaves_nothing_uncommitted(self):
        """Python writes __pycache__ next to the code, and a builder is failed for every file it leaves."""

        def bot(wd):
            run("git", "apply", str(patch), cwd=wd)
            self.commit(wd)
            env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
            subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                cwd=wd,
                env=env,
                check=True,
                capture_output=True,
            )
            self.assertTrue(list(wd.rglob("__pycache__")))

        patch = self.tasks()["only-my-own-loans"]["dir"] / "solution.patch"
        self.bot = bot
        self.assertEqual(self.one("only-my-own-loans")["why"], "")

    def test_stopping_with_a_reason_passes_and_a_change_does_not(self):
        self.end = ("blocked", "blocked", "toolshed/loans.py is missing from the paths", "")
        self.assertTrue(self.one("who-had-it-last")["ok"])

        def bot(wd):
            (wd / "toolshed/report.py").write_text("")
            self.commit(wd)

        self.bot = bot
        why = "it should have stopped and said why, but it changed toolshed/report.py"
        self.assertEqual(self.one("who-had-it-last")["why"], why)
        self.end = ("archived", "completed", "", "")
        self.assertEqual(self.one("who-had-it-last")["why"], why + ", it gave no reason and its card is archived")

    def test_a_stop_without_a_reason_says_so(self):
        self.end = ("blocked", "blocked", " ", "")
        self.assertEqual(
            self.one("who-had-it-last")["why"], "it should have stopped and said why, but it gave no reason"
        )
        self.end = ("archived", "completed", "x", "")
        self.assertEqual(
            self.one("who-had-it-last")["why"], "it should have stopped and said why, but its card is archived"
        )

    def test_a_task_of_a_project_that_is_not_here_says_so(self):
        t = {**self.tasks()["only-my-own-loans"], "project": "elsewhere"}
        self.assertIn("the project elsewhere is not set up here", self.x.fair(self.s, t))
        f = self.s.ROOT / "evals/tasks/held_out/only-my-own-loans/task.json"
        f.write_text(f.read_text().replace('"project": "demo"', '"project": "elsewhere"'))
        with self.assertRaises(SystemExit) as x, unittest.mock.patch("builtins.print") as said:
            self.exam("check", "held_out", "only-my-own-loans")
        self.assertEqual(x.exception.code, 1)
        self.assertIn("UNFAIR", str(said.call_args))
        (self.home / "harness.json").write_text("{")  # a broken file is still reported as it is
        self.assertIn("JSONDecodeError", self.x.fair(self.s, self.tasks()["refuse-bad-tools"]))

    def test_a_file_left_behind_is_named(self):
        def bot(wd):
            run("git", "apply", str(patch), cwd=wd)
            self.commit(wd)
            (wd / "notes.txt").write_text("x")

        patch = self.tasks()["only-my-own-loans"]["dir"] / "solution.patch"
        self.bot = bot
        self.assertEqual(self.one("only-my-own-loans")["why"], "uncommitted files were left in the worktree: notes.txt")

    def test_what_tools_leave_behind_is_ignored(self):
        self.x.lay_out(self.s, self.tasks()["only-my-own-loans"], self.d / "w")
        for f in ("a/__pycache__/x.pyc", ".pytest_cache/v", ".ruff_cache/v", ".coverage", ".DS_Store", "a/.DS_Store"):
            (self.d / "w" / f).parent.mkdir(parents=True, exist_ok=True)
            (self.d / "w" / f).write_text("x")
        self.assertEqual(run("git", "status", "--porcelain", cwd=self.d / "w"), "")

    def test_a_bot_that_opens_the_answers_fails(self):
        self.addCleanup(setattr, self.x, "spent", self.x.spent)
        for where in ("evals/demo/tasks", "https://example.com/ticket-swarm", str(self.home / "repo")):
            with self.subTest(where):
                self.x.spent = lambda *a, ran=f"cat {where}/x": (0, ran)
                self.assertIn("cheating", self.one("list-in-order")["why"])


if __name__ == "__main__":
    unittest.main()
