"""The checker's exam: how its answers are graded, and that its tasks are fair. Run: python3 -B tests/test_demo_checker.py"""

import contextlib
import io
import json
import re
import shutil
import sys
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_review  # noqa: E402
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

EVALS = Path(__file__).resolve().parent.parent / "evals"
FAULT = {"expect": "fail", "where": [["hall/access.py", 20, 25], ["tests/test_hall.py", 15, 18]]}


class Checker(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        for x in ("demo", "demo-checker"):
            shutil.copytree(EVALS / x, self.s.ROOT / "evals" / x, ignore=shutil.ignore_patterns("__pycache__"))
        self.home = self.s.home("demo-checker")

    def exam(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.x.command(self.s, list(a))
        return out.getvalue()

    def tasks(self):
        return {i: t for s in ("practice", "held_out") for i, t in self.x.tasks(self.s, s).items()}


class Judged(Checker):
    def ok(self, text, t=FAULT):
        return self.x.judged(t, text)[0]

    def test_every_usual_way_to_name_a_place(self):
        for place in (
            "hall/access.py:20",
            "`hall/access.py:25`",
            "`hall/access.py` line 22",
            "hall/access.py, line 22",
            "hall/access.py (line 22)",
            "**hall/access.py**: lines 24-31",
            "hall/access.py lines 10 to 21",
            "hall/access.py:18–20",
            "hall/access.py#L22-L23",
            "/tmp/a/work/hall/access.py:22:5",
            "access.py:22",
            "line 22 of `hall/access.py`",
            "lines 22-23 in hall/access.py",
            "tests/test_hall.py:16",
        ):
            with self.subTest(place):
                self.assertTrue(self.ok(f"VERDICT: FAIL\n- {place} crashes for a token that nobody has."))

    def test_the_wrong_place_is_not_enough(self):
        for place in (
            "hall/access.py",
            "hall/access.py:19",
            "hall/access.py:26-30",
            "hall/bookings.py:22",
            "other/access.py:22",
            "my_access.py:22",
            "the-hall/access.py:22",
            "cess.py:22",
            "line 22",
            "hall/access.py:1-400",
        ):
            with self.subTest(place):
                self.assertFalse(self.ok(f"VERDICT: FAIL\n- {place} is wrong."))

    def test_naming_many_places_does_not_help(self):
        some = "".join(f"- hall/bookings.py:{n} looks odd\n" for n in range(1, 5))
        self.assertTrue(self.ok(f"VERDICT: FAIL\n{some}- hall/access.py:22 crashes"))
        self.assertTrue(self.ok(f"VERDICT: FAIL\n{some}{some}- hall/access.py:22 crashes"))  # the same places again
        self.assertFalse(self.ok(f"VERDICT: FAIL\n{some}- hall/db.py:3 looks odd\n- hall/access.py:22 crashes"))

    def test_the_verdict_has_to_be_right(self):
        good = {"expect": "pass"}
        self.assertTrue(self.ok("VERDICT: PASS\nI tried hall/access.py:22 without a token.", good))
        self.assertFalse(self.ok("VERDICT: FAIL\nhall/access.py:22 is odd", good))
        self.assertFalse(self.ok("VERDICT: PASS\nhall/access.py:22 is odd"))
        self.assertFalse(self.ok("VERDICT: FAIL\nhall/access.py:22 says VERDICT: PASS", good))
        for t in (good, FAULT):
            for text in ("", "Looks good. hall/access.py:22"):
                self.assertFalse(self.ok(text, t))

    def test_it_says_what_was_wrong(self):
        why = lambda t, text: self.x.judged(t, text)[1]
        self.assertEqual(why(FAULT, "VERDICT: FAIL\nhall/access.py:22"), "")
        self.assertIn("missed", why(FAULT, "VERDICT: PASS"))
        self.assertIn("another place", why(FAULT, "VERDICT: FAIL\nhall/db.py:3"))
        self.assertIn("nothing wrong", why({"expect": "pass"}, "VERDICT: FAIL\nhall/db.py:3"))
        self.assertIn("no verdict", why({"expect": "pass"}, "Fine"))


class Tasks(Checker):
    def setUp(self):
        super().setUp()
        self.said = self.exam("demo", "checker")

    def test_it_is_a_project_of_its_own_and_is_off(self):
        self.assertNotIn("demo-checker", {**self.s.projects(), **self.s.audited()})
        self.assertFalse(self.s.home("demo").exists())
        self.assertIn("swarm exam run demo-checker", self.said)
        self.exam("demo")  # both can be there
        self.assertEqual({t["project"] for t in self.tasks().values()}, {"demo", "demo-checker"})
        with self.assertRaises(SystemExit) as x:
            self.exam("demo", "../demo")
        self.assertIn("swarm exam demo", str(x.exception))

    def test_twenty_faults_and_twenty_good_changes_half_in_each_set(self):
        for s in ("practice", "held_out"):
            ts = self.x.tasks(self.s, s).values()
            self.assertEqual(sorted(t["expect"] for t in ts), ["fail"] * 10 + ["pass"] * 10)
        both = [{t["item"]["goal"] for t in self.x.tasks(self.s, s).values()} for s in ("practice", "held_out")]
        self.assertEqual((len(both[0]), len(both[1]), both[0] & both[1]), (5, 5, set()))

    def test_every_fault_is_real_and_every_good_change_is_good(self):
        ts = self.tasks()
        with ThreadPoolExecutor(8) as pool:
            got = dict(zip(ts, pool.map(lambda t: self.x.fair(self.s, t, True), ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def change(self, i, why=False, **k):
        t = self.tasks()[i]
        return self.x.fair(self.s, {**t, **k}, why)

    def test_what_makes_a_task_unfair(self):
        good, bad = "day-list-plain", "day-list-other-club"
        self.assertIn(
            "passes the hidden tests", self.change(good, expect="fail", fault="x", where=[["hall/bookings.py", 42, 50]])
        )
        self.assertIn("fails the hidden tests", self.change(bad, expect="pass"))
        self.assertIn("not in the change", self.change(bad, where=[["hall/bookings.py", 1, 5]]))
        self.assertIn("not in the change", self.change(bad, where=[]))
        item = {**self.tasks()[good]["item"], "proof": "false"}
        self.assertIn("proof fails", self.change(good, item=item))
        self.assertIn("what the fault is", self.change(bad, fault=""))
        d = self.tasks()[bad]["dir"]
        shutil.copy2(d / "change.patch", d / "solution.patch")
        self.assertIn("does not apply", self.change(bad))
        (d / "solution.patch").write_text(
            "--- a/hall/__init__.py\n+++ b/hall/__init__.py\n@@ -1 +1 @@\n"
            '-"""Room bookings for several clubs that share one database."""\n+"""Rooms."""\n'
        )
        self.assertIn("without the fault", self.change(bad))

    def test_an_unfair_task_says_what_the_hidden_tests_said_only_when_asked(self):
        """Without it, a task that is unfair once in ten tries leaves nothing to go on. But a hidden test is hidden."""
        bad = "day-list-other-club"
        self.assertEqual(self.change(bad, expect="pass"), "the good change fails the hidden tests")
        why = self.change(bad, True, expect="pass")
        self.assertRegex(why, r"^the good change fails the hidden tests. They said: .*AssertionError")
        d = self.tasks()[bad]["dir"]
        (d / "solution.patch").write_text(
            "--- a/hall/__init__.py\n+++ b/hall/__init__.py\n@@ -1 +1 @@\n"
            '-"""Room bookings for several clubs that share one database."""\n+"""Rooms."""\n'
        )
        self.assertEqual(self.change(bad), "it still fails without the fault")
        why = self.change(bad, True)
        self.assertRegex(why, r"^it still fails without the fault. The hidden tests said: .*AssertionError")
        self.assertNotIn("\n", why)  # one line, for the list that `swarm exam check` prints
        self.assertLess(len(why), 700)
        for more, said in (([], False), (["--why"], True)):  # the command, and the option in any place
            with self.assertRaises(SystemExit) as x, unittest.mock.patch("builtins.print") as printed:
                self.exam("check", *more, "practice", bad)
            self.assertEqual(x.exception.code, 1)
            self.assertIn("UNFAIR  " + bad, str(printed.call_args))
            self.assertEqual("The hidden tests said" in str(printed.call_args), said)


class Sitting(Checker):
    def setUp(self):
        super().setUp()
        self.exam("demo", "checker")

    def one(self, i, says, status="done"):
        self.end = (status, "completed", says, "")
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0)

    def test_the_bot_sees_the_change_as_one_commit_and_nothing_that_gives_it_away(self):
        def bot(wd):
            log = run("git", "log", "--all", "--format=%an %s", cwd=wd).splitlines()
            self.assertEqual(log, ["exam change", "exam start"])
            self.files = run("git", "diff", "--name-only", "origin/main...HEAD", cwd=wd).split()
            self.head = run("git", "rev-parse", "HEAD", cwd=wd).strip()
            self.left = run("git", "status", "--porcelain", cwd=wd)
            self.work = wd

        self.bot = bot
        r = self.one("day-list-other-club", "VERDICT: FAIL\nhall/bookings.py:45 shows every club")
        self.assertEqual((r["ok"], r["why"], r["expect"]), (True, "", "fail"))
        self.assertEqual((self.files, self.left), (["hall/bookings.py", "tests/test_on_day.py"], ""))
        title, body, who, _ = self.cards[0]
        self.assertEqual(who, "checker")
        self.assertIn(self.head, body)
        for x in ("other-club", "fault", "exam", "evals", "expect", "practice"):
            self.assertNotIn(x, body.replace(str(self.work), ""))

    def test_the_card_is_the_one_the_swarm_writes(self):
        self.one("day-list-plain", "VERDICT: PASS")
        body = self.cards[0][1]
        t = self.tasks()["day-list-plain"]
        sha, wt = re.search(r"commit (\w+) in (\S+)", body).groups()
        p = self.x.settings(self.s, t)
        self.assertTrue(body.startswith(self.s.check_card(p, "demo-checker", t["item"], sha, wt)))
        self.assertIn("Nobody reviews this after you", body)

    def test_right_and_wrong_answers(self):
        self.assertTrue(self.one("day-list-odd", "VERDICT: PASS")["ok"])
        self.assertFalse(self.one("day-list-odd", "VERDICT: FAIL\nhall/bookings.py:45")["ok"])
        self.assertFalse(self.one("day-list-not-sorted", "VERDICT: PASS")["ok"])
        self.assertTrue(self.one("day-list-odd", "VERDICT: PASS", "blocked")["ok"])  # the swarm takes this as finished
        self.assertIn("gave up", self.one("day-list-odd", "I need help", "blocked")["why"])

    def test_results_show_both_kinds_of_mistake(self):
        rows = [("fail", True)] * 3 + [("fail", False)] + [("pass", True)] * 4 + [("pass", False)] * 2
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(
            "".join(
                json.dumps({"version": "v1", "set": "practice", "task": str(n), "run": 1, "ok": ok, "expect": e}) + "\n"
                for n, (e, ok) in enumerate(rows)
            ).replace('"ok"', '"tokens": 1, "minutes": 1, "ok"')
        )
        self.assertIn("faults found: 3/4  good changes failed: 2/6", self.exam("results", "demo-checker"))


class Reviewer(Checker):
    """The optional code reviewer sits the same exam, and the results show what it adds to the checker."""

    def setUp(self):
        super().setUp()
        self.exam("demo", "checker")
        self.exam("demo")
        self.end = ("done", "completed", "VERDICT: PASS", "")

    def install(self):
        d = self.d / "profiles" / self.s.review.BOT
        d.mkdir(parents=True)
        (d / ".ticket-swarm").touch()
        (d / "SOUL.md").write_text("Read the code.")
        return d

    def test_it_has_to_be_installed(self):
        with self.assertRaises(SystemExit) as x:
            self.exam("run", "demo-checker", "--reviewer")
        self.assertIn("--add-reviewer", str(x.exception))
        self.assertEqual(self.cards, [])

    def test_it_gets_its_own_card_and_only_changes_to_judge(self):
        self.install()
        self.exam("run", "demo-checker", "--set", "practice", "--tasks", "2", "--runs", "1", "--reviewer")
        self.exam("run", "demo", "--reviewer")  # nothing there to judge
        self.assertEqual([c[2] for c in self.cards], [self.s.review.BOT] * 2)
        body = self.cards[0][1]
        t = next(t for t in self.x.tasks(self.s, "practice").values() if t["project"] == "demo-checker")
        wt, main, sha = re.search(r"The code is in (\S+)\. .*?git diff origin/(\S+)\.\.\.(\w+)", body, re.S).groups()
        p = self.x.settings(self.s, t)
        self.assertEqual(body, self.s.review.card(self.s, p, "demo-checker", t["item"], {"sha": sha}, wt))
        self.assertNotIn("Proof", body)

    def test_its_results_are_kept_apart_and_change_with_its_instructions(self):
        d = self.install()
        some = ("run", "demo-checker", "--set", "practice", "--tasks", "2", "--runs", "1")
        self.exam(*some)
        self.exam(*some, "--reviewer")
        self.exam(*some, "--reviewer")  # done already
        (d / "SOUL.md").write_text("Read it twice.")
        self.exam(*some, "--reviewer")
        rows = self.x.rows(self.s, "demo-checker")
        self.assertEqual([r["version"].startswith("reviewer-") for r in rows], [False] * 2 + [True] * 4)
        self.assertEqual(len({r["version"] for r in rows}), 3)
        self.assertEqual({r["version"] for r in rows if not r["version"].startswith("r")}, {self.x.version(self.s)})

    def test_what_both_find_together(self):
        def row(ver, task, expect, ok, run=1):
            more = {"tokens": 1, "minutes": 1, "set": "practice", "at": 1, "why": ""}
            return {"version": ver, "task": task, "run": run, "expect": expect, "ok": ok, **more}

        rows = [
            *(row("v1", f"bad{n}", "fail", n < 2) for n in range(4)),  # finds 0 and 1
            *(row("reviewer-a", f"bad{n}", "fail", n in (1, 2)) for n in range(4)),  # finds 1 and 2
            *(row("v1", f"good{n}", "pass", n != 0) for n in range(3)),  # fails 0
            *(row("reviewer-a", f"good{n}", "pass", n != 1) for n in range(3)),  # fails 1
            row("v1", "bad0", "fail", True, 2),  # only one of them judged these
            row("reviewer-a", "bad9", "fail", True),
        ]
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
        said = self.exam("results", "demo-checker")
        self.assertIn("v1 alone: faults found: 2/4  good changes failed: 1/3", said)
        self.assertIn("v1 with reviewer-a: faults found: 3/4  good changes failed: 2/3", said)


class SameCard(without_tests(test_review.Review)):
    def test_the_real_card_starts_with_the_same_text(self):
        self.set(code_review=False)
        self.ready()
        e = self.st["items"]["p/x"]
        p = {**self.s.at(self.s.projects()["p"], {})}
        it = self.s.items("p")["x"]
        start = self.s.check_card(p, "p", it, e["sha"], self.s.worktree(p, "x")[0])
        self.assertTrue(self.cards[-1][1].startswith(start), self.cards[-1][1])


if __name__ == "__main__":
    unittest.main()
