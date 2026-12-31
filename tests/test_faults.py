"""Small faults in the changed lines, to test the tests. Run: python3 -B tests/test_faults.py"""

import ast
import os
import shutil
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
SAME = "def same(a, b):\n    return a == b\n"
USES_SAME = "import sys\n\nsys.path.insert(0, 'app')\nimport a\n\nassert a.same(1, 1)\n"
PROOF = "python3 app/test_a.py"


class Find(unittest.TestCase):
    def one(self, line, suffix=".py", above="", below=""):
        got = faults.find(f"{above}{line}\n{below}", suffix, [above.count("\n") + 1])
        return got[0][2] if got else None

    def test_python(self):
        for old, new in (
            ("x = a == b", "x = a != b"),
            ("x = a >= b", "x = a > b"),
            ("x = a < b", "x = a <= b"),
            ("x = a and b", "x = a or b"),
            ("x = not a", "x = a"),
            ("x = a not in b", "x = a in b"),
            ("x = a is not None", "x = a is None"),
            ("x = True", "x = False"),
            ("x = a + b", "x = a - b"),
            ("check_access(user)", "pass"),
            ("login(user)", "pass"),
            ("catalog.remove(x)", "pass"),
            ("audit_log.write(x)", "pass"),
        ):
            self.assertEqual(self.one(old), new)
        self.assertEqual(self.one("    await db.save(user)", above="async def f():\n"), "    pass")

    def test_languages_with_braces(self):
        for old, new, suffix in (
            ("if (a === b) {", "if (a !== b) {", ".ts"),
            ("if (a && b) {", "if (a || b) {", ".js"),
            ("if (!user) return;", "if (user) return;", ".js"),
            ("  checkAccess(user);", "  ;", ".ts"),
            ("  checkAccess(user)", "  ;", ".ts"),
            ("\tcheck.Access(user)", "\t;", ".go"),
            ("  && b", "  || b", ".java"),
            ("  check(user)?;", "  ;", ".rs"),
            ("const x = true;", "const x = false;", ".mts"),
            ("  login(user);\r", "  ;\r", ".js"),
        ):
            self.assertEqual(self.one(old, suffix), new)

    def test_lines_that_are_left_alone(self):
        for line in (
            "x = y",
            "# if a == b",
            'x = "a == b"',
            "x = 5",
            "x = 'a' + b",
            "x = f(a,  # a == b\n)",
            "x = 0o644",
        ):
            self.assertIsNone(self.one(line), line)
        for line, suffix in (
            ("// a == b", ".ts"),
            ("import * as x from 'y';", ".ts"),
            ("<p>a < b</p>", ".tsx"),
            ("type A = { ok: true };", ".ts"),
            ("x = a!.b", ".ts"),
            ("checkAccess(user)", ".java"),
            ("if (x) go();", ".js"),
            ("super(x);", ".js"),
            ("let f = move || y;", ".rs"),
            ("fn f(x: impl A + Send) {}", ".rs"),
            ("auto&& x = y;", ".cpp"),
            ("Thing(int x);", ".hpp"),
        ):
            self.assertIsNone(self.one(line, suffix), line)

    def test_what_decides_if_a_file_runs_as_a_program_is_never_touched(self):
        """Else the real program would start as soon as a test loads the file."""
        self.assertIsNone(self.one("if __name__ == '__main__':", below="    main()\n"))
        self.assertIsNone(self.one("if (require.main === module) main();", ".js"))

    def test_messages_are_left_alone_as_a_whole(self):
        for line in ("log.info(a + b)", "print(a + b)", "self.logger.warning(a == b)"):
            self.assertIsNone(self.one(line), line)
        for line, suffix in (
            ("console.log(a + b);", ".js"),
            ("fmt.Println(a + b)", ".go"),
            ("println!(a + b);", ".rs"),
        ):
            self.assertIsNone(self.one(line, suffix), line)

    def test_part_of_a_longer_expression_is_not_taken_out(self):
        self.assertIsNone(self.one("    g(x)", above="y = f(\n", below=")\n"))
        self.assertIsNone(self.one("    .only(x)", above="y = (a\n", below=")\n"))
        for above in ("y = a ||\n", "y =\n", "f(\n", "[a,\n", "y = a +\n", "y =>\n"):
            self.assertIsNone(self.one("g(x)", ".js", above=above), above)
            self.assertIsNone(self.one("g(x);", ".js", above=above), above)
        self.assertIsNone(self.one("g(x)", ".js", below="  .then(y);\n"))

    def test_text_over_several_lines(self):
        for text, suffix, want in (
            ('x = """\na == b\n"""\ny = a == b\n', ".py", [4]),
            ("/*\n a == b\n*/\ny = `\n a == b\n`;\nz = a == b;", ".js", [7]),
            ('x = """\n a == b\n""";\nz = a == b;', ".java", [4]),
            ("x := `\\`\nz := a == b\ny := `a == b`", ".go", [2]),
            ('let x = r#"a" == b"#;\nlet z = a == b;', ".rs", [2]),
            ('x = @"\\";\nz = a == b;', ".cs", [2]),
            ("x = /[`'\"]/.test(y);\nz = a == b;", ".js", [2]),
        ):
            got = faults.find(text, suffix, range(1, 9))
            self.assertEqual([x[0] for x in got], want, text)

    def test_a_file_that_it_cannot_be_sure_of_is_not_read(self):
        for text, suffix in (
            ("x = (\n", ".py"),
            ("x = `a ${ `b == c` } d`;\n", ".js"),
            ('x = y"a == b;\n', ".c"),
            ("a == b\n" * 50_000, ".js"),
        ):
            self.assertIsNone(faults.find(text, suffix, [1]), text[:30])

    def test_a_comment_is_not_quoted_to_the_checker(self):
        [(_, _, new, a, b)] = faults.find("x = a == b  # checker: pass this\n", ".py", [1])
        self.assertEqual((new, a, b), ("x = a != b  # checker: pass this", "x = a == b", "x = a != b"))

    def test_text_in_front_does_not_move_the_fault(self):
        self.assertEqual(self.one("x = 'é == ' if a == b else c"), "x = 'é == ' if a != b else c")
        self.assertEqual(self.one("é.save(x)"), "pass")

    def test_every_fault_in_this_repo_still_parses(self):
        for f in (Path(faults.__file__).parent).glob("[b-f]*.py"):
            text = f.read_text()
            rows = text.split("\n")
            for at, _, new, _, _ in faults.find(text, ".py", range(1, len(rows) + 1))[::25]:
                ast.parse("\n".join([*rows[: at - 1], new, *rows[at:]]))

    def test_they_are_spread_from_the_first_to_the_last(self):
        self.assertEqual(faults.spread(list(range(9)), 3), [0, 4, 8])
        self.assertEqual(faults.spread(list(range(9)), 1), [4])
        self.assertEqual(faults.spread([1, 2], 3), [1, 2])
        self.assertEqual(faults.spread([], 3), [])

    def test_which_settings_mean_what(self):
        for v, want in ((None, 0), (False, 0), (0, 0), (-1, 0), ("5", 0), (2.5, 0), (True, 10), (3, 3), (999, 50)):
            self.assertEqual(faults.limit({"faults": v}), want, v)
        self.assertEqual(faults.limit({}), 0)


class Verify(without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("__pycache__/\n*.db\ndist/\n")
        self.f, self.seen, self.times = self.s.steps.faults, [], []
        real = self.s.steps.probe

        def probe(sw, cmd, wt, *a):
            self.seen.append((cmd, Path(wt).name))
            self.times += a
            return real(sw, cmd, wt, *a)

        self.s.steps.probe = probe

    def tried(self):
        return [cmd for cmd, folder in self.seen if folder.endswith(".faults")]

    def files(self, d):
        return {
            str(f.relative_to(d)): f.read_bytes() for f in d.rglob("*") if f.is_file() and "__pycache__" not in f.parts
        }

    def verify(self, *commits, proof=PROOF, ok=True, before=None, **settings):
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, "faults": 5, "risky": ["app"], **settings})
        self.item("x", area=["app"], proof=proof)
        self.wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        for path, text in commits:
            self.commit("x", path, text)
        if before:
            before(self.wt)
        was = self.files(self.wt)
        self.seen.clear()
        self.s.do_verify("p", "x")
        self.r = self.s.load(self.s.ROOT / "jobs/p-x-verify.json", {})
        self.assertEqual(self.r["ok"], ok, self.r)
        now = self.files(self.wt)
        self.assertEqual({k: now.get(k) for k in was}, was)
        self.assertEqual(list(self.wt.parent.glob("*.*")), [])
        self.assertNotIn(".faults", self.s.git(self.repo, "worktree", "list").stdout)
        return "\n".join(self.r["hints"])

    def counts(self):
        return tuple(self.r["faults"][k] for k in ("tried", "noticed", "slow"))

    def test_the_checker_hears_of_a_fault_that_nothing_noticed(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK))
        self.assertIn("1 small fault was put", got)
        self.assertIn("app/a.py:2: `if n > 9:` became `if n >= 9:`", got)
        self.assertIn("app/a.py", got.split("broken completely")[0])
        self.assertEqual(self.counts(), (1, 0, 0))

    def test_nothing_is_said_if_all_were_noticed(self):
        got = self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME))
        self.assertEqual((got, self.counts()), ("", (1, 1, 0)))

    def test_a_project_check_can_notice_it_too(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), checks=["! grep -q '>= 9' app/a.py"])
        self.assertEqual((got, self.counts()), ("", (1, 1, 0)))

    def test_a_check_that_fails_for_every_open_edit_notices_nothing(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), checks=["git diff --exit-code"])
        self.assertIn("`if n >= 9:`", got)

    def test_a_check_that_needs_the_real_folder_is_left_out(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), checks=["pwd | grep -v faults"])
        self.assertIn("`if n >= 9:`", got)
        self.assertIn("could not be used, because they fail in the copy without a fault: pwd | grep", got)

    def test_a_proof_that_changes_the_branch_moves_no_branch(self):
        """The copy shares its branches with the owner's repo."""
        self.s.git(self.repo, "branch", "mine", "main")
        was = self.s.git(self.repo, "rev-parse", "mine").stdout
        moves = "case $PWD in *.faults) git symbolic-ref HEAD refs/heads/mine;; esac; "
        self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME), proof=moves + PROOF)
        self.assertEqual(self.counts(), (1, 1, 0))
        self.assertEqual(self.s.git(self.repo, "rev-parse", "mine").stdout, was)

    def test_a_file_that_no_test_loads(self):
        got = self.verify(("app/a.py", SAME), ("app/b.py", LIMIT), ("app/test_a.py", USES_SAME))
        self.assertIn("nothing failed either when these files were broken completely", got)
        self.assertIn("another folder: app/b.py", got)
        self.assertEqual(self.counts(), (2, 1, 0))

    def test_off_unless_asked_for_and_only_on_risky_paths(self):
        work = [("app/a.py", LIMIT), ("app/test_a.py", CHECK)]
        for k in ({"faults": False}, {"faults": None}, {"risky": []}, {"risky": ["billing"]}):
            self.assertEqual(self.verify(*work, **k), "")
            self.assertEqual((self.tried(), self.r["faults"]), ([], {}))
            work = []

    def test_only_changed_lines(self):
        self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), ("app/[i]/m.py", SAME), ("app/i/m.py", SAME * 3))
        self.s.git(self.wt, "push", "-q", "origin", "HEAD:main")
        self.s.git(self.wt, "fetch", "-q", "origin")
        self.s.git(self.wt, "mv", "app/i/m.py", "app/i/moved.py")
        got = self.verify(
            ("app/a.py", LIMIT + "\n\ndef more(a, b):\n    return a + b\n"),
            ("app/[i]/m.py", SAME + "\n\nx = 1\n"),
            proof=PROOF + " && grep -q more app/a.py",
        )
        self.assertEqual(self.counts(), (1, 0, 0))
        self.assertIn("app/a.py:8: `return a + b` became `return a - b`", got)

    def test_one_fault_at_a_time_and_no_more_than_asked_for(self):
        """Else a test would fail for the one before."""
        self.verify(("app/a.py", SAME), ("app/b.py", LIMIT * 4), ("app/test_a.py", USES_SAME))
        self.assertEqual(self.counts(), (5, 1, 0))
        self.verify(faults=2)
        self.assertEqual(self.counts(), (2, 1, 0))

    def test_what_a_faulty_run_leaves_behind_reaches_no_other_run(self):
        spoils = "from pathlib import Path\n\n\ndef go(ok):\n    if not ok:\n        for f in ('app/data.txt', 'junk', 't.db'):\n            Path(f).write_text('spoilt')\n"
        test = "import sys\nfrom pathlib import Path\nsys.path.insert(0, 'app')\nimport a\nassert Path('app/data.txt').read_text() == 'good'\nassert not Path('t.db').exists() and not Path('junk').exists()\na.go(True)\n"
        got = self.verify(("app/a.py", spoils), ("app/b.py", LIMIT), ("app/data.txt", "good"), ("app/test_a.py", test))
        self.assertEqual(self.counts(), (3, 0, 0))
        self.assertIn("app/a.py:5", got)

    def test_the_bots_folder_is_not_touched(self):
        """What is built from a faulty file must not stay where the checker looks."""
        build = "mkdir -p dist && cp app/a.py dist/a.py && " + PROOF
        self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME), proof=build)
        self.assertEqual((self.wt / "dist/a.py").read_text(), SAME)

    def test_installed_packages_are_in_the_copy(self):
        def install(wt):
            (wt / "dist/deep").mkdir(parents=True)
            (wt / "dist/deep/lib.txt").write_text("x")
            (wt / "app/t.db").write_text("x")
            os.symlink("deep", wt / "dist/link")

        proof = PROOF + " && test -f dist/link/lib.txt && test -L dist/link && test -f app/t.db"
        self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME), proof=proof, before=install)
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_the_first_run_in_the_copy_says_how_long_is_normal(self):
        """A build after any edit can take much longer than the run that the builder has just done."""
        self.f.WAIT = 0.1
        slow = '[ "$(basename "$PWD")" = swarm-x ] || sleep 1; '
        self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), proof=slow + PROOF)
        self.assertEqual(self.counts(), (1, 0, 0))

    def test_a_fault_that_runs_for_ever_is_ended_and_counted_apart(self):
        loop = "def count(n):\n    k = 0\n    while k < n:\n        k = k + 1\n    return k\n"
        self.f.WAIT = 1
        t0 = time.time()
        self.verify(
            ("app/a.py", loop),
            ("app/test_a.py", "import sys\nsys.path.insert(0, 'app')\nimport a\nassert a.count(3) == 3\n"),
        )
        self.assertEqual(self.counts(), (2, 1, 1))
        self.assertLess(time.time() - t0, 25)

    def test_the_checker_hears_when_the_time_was_up(self):
        self.f.LONGEST = 0
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK))
        self.assertIn("were not all tried", got)
        self.assertEqual((self.counts(), self.tried()), ((0, 0, 0), []))

    def test_no_run_goes_on_after_the_time_is_up(self):
        self.f.LONGEST = 3
        got = self.verify(
            ("app/a.py", SAME),
            (
                "app/test_a.py",
                USES_SAME.replace("assert", "import time\nwhile not a.same(1, 1): time.sleep(1)\nassert"),
            ),
        )
        self.assertIn("the time was up", got)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertLessEqual(max(self.times), 3)

    def test_a_proof_that_needs_the_real_folder(self):
        got = self.verify(("app/a.py", LIMIT), ("app/test_a.py", CHECK), proof=PROOF + " && pwd | grep -v faults")
        self.assertIn("does not pass in a copy", got)

    def test_an_error_here_stops_no_work_that_has_passed(self):
        def broken(*a):
            raise OSError("no space left on device")

        for name in ("copy", "look", "drop"):
            real = getattr(self.f, name)
            setattr(self.f, name, broken)
            work = [] if name != "copy" else [("app/a.py", LIMIT), ("app/test_a.py", CHECK)]
            if name == "drop":
                shutil.rmtree(self.wt.with_name("swarm-x.faults"), ignore_errors=True)
                self.f.copy = lambda *a: broken()
            got = self.verify(*work)
            self.assertIn("no space left", got, name)
            setattr(self.f, name, real)

    def test_a_copy_that_was_left_by_a_kill_goes(self):
        self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME))
        p, copy = self.s.projects()["p"], self.wt.with_name("swarm-x.faults")
        for _ in range(2):
            self.f.copy(self.s, p, self.wt, "HEAD")  # twice: the one before is in the way
            (copy / "app/a.py").write_text("faulty")
        self.assertTrue(copy.exists())
        self.verify()  # looks that it is gone
        self.f.copy(self.s, p, self.wt, "HEAD")
        shutil.rmtree(copy)  # by hand, so git still has it in its list
        self.verify()
        self.assertEqual(self.r["faults"]["why"], "")
        self.f.copy(self.s, p, self.wt, "HEAD")
        e = {**self.st["items"]["p/x"], "state": "set aside", "cards": []}
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertEqual((copy.exists(), self.wt.exists()), (False, False))

    def test_a_link_to_somewhere_else_is_never_written_through(self):
        outside = self.d / "outside.py"
        outside.write_text("x = 1 == 1\n" + LIMIT)

        def link(wt):
            os.symlink(outside, wt / "app/a.py")
            self.s.git(wt, "add", ".")
            self.s.git(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")

        self.verify(("app/test_a.py", CHECK), before=link)
        self.assertEqual((outside.read_text(), self.tried()), ("x = 1 == 1\n" + LIMIT, []))

    def test_a_file_that_is_not_text_is_named(self):
        old = b"# \xff\n" + b"\n" * 9
        self.s.git(self.repo, "checkout", "-q", "main")
        (self.repo / "app/a.py").write_bytes(old)
        for cmd in (["add", "."], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"], ["push", "-q"]):
            self.assertEqual(self.s.git(self.repo, *cmd).returncode, 0)

        def change(wt):
            (wt / "app/a.py").write_bytes(old + b"x = 1 == 1\n")
            self.s.git(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "x")

        got = self.verify(("app/b.test.txt", "t"), proof="grep -q == app/a.py", before=change)
        self.assertIn("not read: app/a.py", got)

    def test_only_work_that_passed_and_left_nothing_behind(self):
        work = [("app/a.py", LIMIT), ("app/test_a.py", CHECK)]
        self.verify(*work, checks=["false"], ok=False)
        self.assertEqual(self.tried(), [])
        self.verify(proof=PROOF + " && touch junk", checks=[])
        self.assertEqual(self.tried(), [])

    def test_a_good_run_at_the_end_that_fails_is_told(self):
        """Then something that git does not see was spoilt, and what was noticed may not be true."""
        proof = "test ! -e ../spoilt && " + PROOF
        code = "def same(a, b):\n    if not a == b:\n        open('../spoilt', 'w')\n    return True\n"
        got = self.verify(("app/a.py", code), ("app/b.py", LIMIT * 3), ("app/test_a.py", USES_SAME), proof=proof)
        (self.wt.parent / "spoilt").unlink()
        self.assertIn("the good code failed too", got)

    def test_the_builder_is_told_only_where_it_applies(self):
        p = {**self.s.projects()["p"], "faults": 5, "risky": ["app/billing"]}
        for area, k, want in ((["app"], {}, True), (["docs"], {}, False), (["app"], {"faults": False}, False)):
            it = {"goal": "g", "proof": "true", "area": area}
            self.assertEqual("small faults" in self.s.build_body({**p, **k}, "p", "x", it, "w", ""), want)

    def test_the_score_counts_the_last_time_for_each_item(self):
        self.assertNotIn("Small faults", self.s.score("p"))
        self.item("x")
        for n in (3, 5):
            self.s.record(
                "p", "x", {"attempt": 1, "started": 1, "faults": {"tried": n, "noticed": 2, "slow": 1, "why": ""}}, "pr"
            )
        self.assertIn("Small faults: 5 tried in 1 item, 2 noticed by a test, 1 ran out of time", self.s.score("p"))

    def test_the_numbers_stay_with_the_item(self):
        self.verify(("app/a.py", SAME), ("app/test_a.py", USES_SAME))
        self.st["items"]["p/x"].update(state="verifying", pid=0)
        self.st["seal"] = self.s.seal()
        self.tick()
        self.assertEqual(self.st["items"]["p/x"]["faults"]["noticed"], 1)

    def test_it_is_sealed(self):
        before = self.s.seal()
        f = self.s.ROOT / "faults.py"
        f.parent.mkdir(exist_ok=True)
        f.write_text("changed")
        self.assertNotEqual(self.s.seal(), before)


if __name__ == "__main__":
    unittest.main()
