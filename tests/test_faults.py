"""Small faults in the changed lines, to test the tests. Run: python3 -B tests/test_faults.py"""

import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402

import faults  # noqa: E402

LIMIT = "def limit(n):\n    if n > 9:\n        return 9\n    return n\n"
CHECK = "import sys\n\nsys.path.insert(0, 'app')\nimport a\n\nassert a.limit(50) == 9\nassert a.limit(3) == 3\n"
PROOF = "python3 app/test_a.py"


class Faulty(unittest.TestCase):
    def one(self, line, suffix=".py", above=""):
        got = list(faults.find(above + line, suffix, [above.count("\n") + 1]))
        return got[0][2] if got else None

    def test_python(self):
        for old, new in (
            ("if a == b:", "if a != b:"),
            ("if a >= b:", "if a > b:"),
            ("if a < b:", "if a <= b:"),
            ("if a and b:", "if a or b:"),
            ("if not a:", "if a:"),
            ("if a not in b:", "if a in b:"),
            ("if a is not None:", "if a is None:"),
            ("x = True", "x = False"),
            ("x = a + b", "x = a - b"),
            ("x = f(9)", "x = f(10)"),
            ("    check_access(user)", "    pass"),
            ("    await db.save(user)", "    pass"),
        ):
            self.assertEqual(self.one(old), new)

    def test_other_languages(self):
        for old, new in (
            ("if (a === b) {", "if (a !== b) {"),
            ("if (a && b) {", "if (a || b) {"),
            ("if (!user) return;", "if (user) return;"),
            ("  checkAccess(user);", "  ;"),
            ("const x = true;", "const x = false;"),
        ):
            self.assertEqual(self.one(old, ".ts"), new)

    def test_lines_that_are_left_alone(self):
        for line in (
            "x = y",
            "",
            "# if a == b",
            'x = "a == b"',
            "x = v2",
            "x = 1.5",
            "def f(a, *b):",
            "    a.b,",
        ):
            self.assertIsNone(self.one(line), line)
        for line in ("// a == b", "import * as x from 'y';", "  checkAccess(user)", "<b>a</b>", "x = a!.b"):
            self.assertIsNone(self.one(line, ".ts"), line)

    def test_text_over_several_lines(self):
        text = 'x = """\na == b\n"""\ny = a == b\n'
        self.assertEqual([n for n, _, _ in faults.find(text, ".py", [1, 2, 3, 4])], [4])
        text = "/*\n a == b\n*/\ny = `\n a == b\n`;\n"
        self.assertEqual(list(faults.find(text, ".js", range(1, 7))), [])

    def test_part_of_a_longer_expression_is_not_taken_out(self):
        self.assertIsNone(self.one("    g(x)", above="y = f(\n"))
        self.assertIsNone(self.one("    g(x)", above="y = [\n  # first\n"))
        self.assertIsNone(self.one("    g(x))", above="y = f(a if b else\n"))

    def test_messages_are_left_alone(self):
        for line in ("    log.info(a)", "    print(a)"):
            self.assertIsNone(self.one(line), line)
        self.assertIsNone(self.one("  console.log(a);", ".js"))

    def test_text_in_front_does_not_move_the_fault(self):
        self.assertEqual(self.one("x = 'é == ' if a == b else c"), "x = 'é == ' if a != b else c")

    def test_they_are_spread_over_the_change(self):
        self.assertEqual(faults.spread(list(range(9)), 3), [0, 3, 6])
        self.assertEqual(faults.spread([1, 2], 3), [1, 2])

    def test_which_settings_mean_what(self):
        for v, want in ((None, 0), (False, 0), (0, 0), (-1, 0), ("5", 0), (2.5, 0), (True, 10), (3, 3), (999, 50)):
            self.assertEqual(faults.limit({"faults": v}), want, v)
        self.assertEqual(faults.limit({}), 0)


class Verify(without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("__pycache__/\n")

    def verify(self, *commits, proof=PROOF, **settings):
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, "faults": 5, "risky": ["app"], **settings})
        self.item("x", area=["app"], proof=proof)
        self.wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        for path, text in commits:
            self.commit("x", path, text)
        head = self.s.git(self.wt, "rev-parse", "HEAD").stdout
        self.s.do_verify("p", "x")
        self.assertEqual(self.s.git(self.wt, "status", "--porcelain").stdout, "")
        self.assertEqual(self.s.git(self.wt, "rev-parse", "HEAD").stdout, head)
        self.assertEqual(list(self.wt.parent.glob("*.undone")), [])
        r = self.s.load(self.s.ROOT / "jobs/p-x-verify.json", {})
        self.assertTrue(r["ok"], r)
        return "\n".join(r["hints"])

    def test_the_checker_hears_of_a_fault_that_nothing_noticed(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK))
        self.assertIn("noticed 1 of 2", got)
        self.assertIn("app/a.py:2: `if n > 9:` became `if n >= 9:`", got)

    def test_one_fault_at_a_time(self):
        """Else the proof would fail for the one before."""
        same = "def same(a, b):\n    return a == b\n"
        got = self.verify(("app/a.py", LIMIT), ("app/b.py", same), ("app/test_a.py", CHECK), faults=9)
        self.assertIn("noticed 1 of 3", got)
        self.assertIn("app/b.py:2", got)
        got = self.verify(faults=1)
        self.assertIn("noticed 0 of 1", got)

    def test_only_work_that_passed_and_left_nothing_behind(self):
        self.item("x", area=["app"])
        h = self.s.load(self.s.home("p") / "harness.json", {})
        for proof, checks, runs in ((PROOF + " && touch junk", [], 0), (PROOF, ["false"], 2)):
            self.s.save(self.s.home("p") / "harness.json", {**h, "faults": 5, "risky": ["app"], "checks": checks})
            self.item("x", area=["app"], proof=proof)
            self.s.worktree(self.s.projects()["p"], "x")
            if not runs:
                self.commit("x", "app/a.py", LIMIT)
                self.commit("x", "app/test_a.py", CHECK)
            seen = []
            with self.watch(seen):
                self.s.do_verify("p", "x")
            self.assertEqual(len(seen), runs)  # without the change: the proof, and a check that failed
            (self.repo / ".worktrees/swarm-x/junk").unlink(missing_ok=True)

    def test_nothing_is_said_if_all_were_noticed(self):
        self.assertEqual(
            self.verify(
                ("app/a.py", LIMIT.replace("> 9", "> 8")), ("app/test_a.py", CHECK + "assert a.limit(8) == 8\n")
            ),
            "",
        )

    def test_a_project_check_can_notice_it_too(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), checks=["! grep -q '>= 9' app/a.py"])
        self.assertEqual(got, "")

    def test_off_unless_asked_for_and_only_on_risky_paths(self):
        work = [("app/a.py", LIMIT), ("app/test_a.py", CHECK)]
        for k in ({"faults": False}, {"risky": []}, {"risky": ["billing"]}):
            seen = []
            with self.watch(seen):
                self.assertEqual(self.verify(*work, **k), "")
            self.assertEqual(len(seen), 1)  # only the one without the change
            work = []

    def watch(self, seen):
        real = self.s.steps.probe
        case = self

        class Watch:
            def __enter__(self):
                case.s.steps.probe = lambda *a: seen.append(a) or real(*a)

            def __exit__(self, *a):
                case.s.steps.probe = real

        return Watch()

    def test_only_changed_lines(self):
        self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK))
        self.s.git(self.wt, "push", "-q", "origin", "HEAD:main")
        self.s.git(self.wt, "fetch", "-q", "origin")
        got = self.verify(
            ("app/a.py", LIMIT + "\n\ndef more(a):\n    return a + 1\n"), proof=PROOF + " && grep -q more app/a.py"
        )
        self.assertIn("noticed 0 of 1", got)
        self.assertIn("app/a.py:8: `return a + 1` became `return a - 1`", got)

    def test_a_fault_that_runs_for_ever_is_ended(self):
        loop = "def count(n):\n    k = 0\n    while k < n:\n        k = k + 1\n    return k\n"
        self.s.steps.faults.WAIT = 1
        self.addCleanup(setattr, self.s.steps.faults, "WAIT", 10)
        t0 = time.time()
        self.verify(
            ("app/a.py", loop),
            ("app/test_a.py", "import sys\nsys.path.insert(0, 'app')\nimport a\nassert a.count(3) == 3\n"),
        )
        self.assertLess(time.time() - t0, 25)

    def test_no_new_one_is_tried_once_the_time_is_up(self):
        self.s.steps.faults.LONGEST = -1
        self.addCleanup(setattr, self.s.steps.faults, "LONGEST", 600)
        seen = []
        with self.watch(seen):
            self.assertEqual(self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK)), "")
        self.assertEqual(len(seen), 1)

    def test_a_link_to_somewhere_else_is_never_written_through(self):
        outside = self.d / "outside.py"
        outside.write_text("x = 1 == 1\n" + LIMIT)
        self.item("x", area=["app"])
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "app").mkdir(exist_ok=True)
        os.symlink(outside, wt / "app/a.py")
        seen = []
        with self.watch(seen):
            self.verify(("app/test_a.py", CHECK), proof=PROOF)
        self.assertEqual((outside.read_text(), len(seen)), ("x = 1 == 1\n" + LIMIT, 1))

    def test_a_file_that_is_not_text_is_left_out(self):
        old = b"# \xff\n" + b"\n" * 9
        self.s.git(self.repo, "checkout", "-q", "main")
        (self.repo / "app/a.py").write_bytes(old)
        for cmd in (["add", "."], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"], ["push", "-q"]):
            self.assertEqual(self.s.git(self.repo, *cmd).returncode, 0)
        self.item("x", area=["app"])
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "app/a.py").write_bytes(old + b"x = 1 == 1\n")
        seen = []
        with self.watch(seen):
            self.verify(("app/b.test.txt", "t"), proof="grep -q == app/a.py")
        self.assertEqual(len(seen), 1)

    def test_a_fault_is_seen_though_python_has_compiled_the_file(self):
        """Python takes what it has compiled if size and time, in whole seconds, are the same."""
        got = self.verify(
            ("app/a.py", "def same(a, b):\n    return a == b\n"),
            ("app/test_a.py", "import sys\nsys.path.insert(0, 'app')\nimport a\nassert a.same(1, 1)\n"),
        )
        self.assertEqual(got, "")

    def test_a_check_that_was_cut_off_leaves_no_fault(self):
        real, calls = self.s.steps.probe, []

        def probe(sw, cmd, wt, *a):
            calls.append(cmd)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(sw, cmd, wt, *a)

        self.s.steps.probe = probe
        self.addCleanup(setattr, self.s.steps, "probe", real)
        with self.assertRaises(KeyboardInterrupt):
            self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK))
        self.assertEqual((self.wt / "app/a.py").read_text(), LIMIT)

    def test_a_project_without_the_setting_runs_nothing_more(self):
        seen = []
        with self.watch(seen):
            self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), faults=None)
        self.assertEqual(len(seen), 1)

    def test_it_is_sealed(self):
        before = self.s.seal()
        f = self.s.ROOT / "faults.py"
        f.parent.mkdir(exist_ok=True)
        f.write_text("changed")
        self.assertNotEqual(self.s.seal(), before)


if __name__ == "__main__":
    unittest.main()
