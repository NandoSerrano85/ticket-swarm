"""The planner's exam: how a plan is graded, and that its tasks are fair. Run: python3 -B tests/test_demo_planner.py"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SETS = ("practice", "held_out")


class Planner(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        for x in ("demo", "demo-checker", "demo-planner"):
            shutil.copytree(ROOT / "evals" / x, self.s.ROOT / "evals" / x, ignore=shutil.ignore_patterns("__pycache__"))
        self.said = self.exam("demo", "planner")

    def exam(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.x.command(self.s, list(a))
        return out.getvalue()

    def tasks(self):
        return {i: t for s in SETS for i, t in self.x.tasks(self.s, s).items()}

    def right(self, i):
        return json.loads((self.tasks()[i]["dir"] / "solution.json").read_text())


class Tasks(Planner):
    def test_it_is_a_project_of_its_own_and_is_off(self):
        self.assertNotIn("demo-planner", {**self.s.projects(), **self.s.audited()})
        self.assertIn("swarm exam run demo-planner", self.said)
        self.exam("demo")  # all three can be there
        self.exam("demo", "checker")
        self.assertEqual({t["project"] for t in self.tasks().values()}, {"demo", "demo-checker", "demo-planner"})
        with self.assertRaises(SystemExit):
            self.exam("demo", "planner")

    def test_six_tasks_in_each_set_and_every_kind_of_answer_in_both(self):
        for s in SETS:
            ts = self.x.tasks(self.s, s).values()
            self.assertEqual(len(ts), 6)
            self.assertEqual({r["want"]["answer"] for t in ts for r in t["requests"]}, {"items", "done", "skip"})

    def test_every_task_is_fair(self):
        ts = self.tasks()
        with ThreadPoolExecutor(6) as pool:
            got = dict(zip(ts, pool.map(lambda t: self.x.fair(self.s, t), ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def test_what_makes_a_task_unfair(self):
        t = self.tasks()["add-a-room"]
        fair = lambda **k: self.x.fair(self.s, {**t, **k})
        ask = lambda **k: [{**t["requests"][0], "want": {**t["requests"][0]["want"], **k}}]
        self.assertIn("the right plan fails", fair(requests=ask(area=["hall/other.py"])))
        self.assertIn("is built already", fair(requests=ask(built="true")))
        done = self.tasks()["list-my-bookings"]
        r = done["requests"][0]
        for built in ("false", None):
            want = {**r["want"], "built": built}
            self.assertIn("not built", self.x.fair(self.s, {**done, "requests": [{**r, "want": want}]}))
        f = t["dir"] / "wrong.json"
        f.write_text("[]")
        self.assertIn("wrong.json", fair())
        f.write_text(json.dumps([{"why": "nothing"}]))
        self.assertIn("a wrong plan passes", fair())
        f.write_text(json.dumps([{"why": "another reason", "requests": {"gh-21": {"skip": "x"}}}]))
        self.assertIn("another reason", fair())


class Sitting(Planner):
    def bot_writes(self, plan):
        def bot(wd):
            self.work, self.body = wd, self.cards[-1][1]
            self.home = Path(re.search(r"Harness: (\S+)/\n", self.body)[1])
            start = run("git", "rev-parse", "HEAD", cwd=wd).strip()
            for i, it in plan["items"].items():
                (self.home / "items" / f"{i}.json").write_text(json.dumps(it))
            (self.home / "plan.json").write_text(json.dumps(plan).replace("{start}", start))
            self.look(wd)

        return bot

    look = staticmethod(lambda wd: None)

    def one(self, i, plan=None, status="done", says="Planned."):
        self.bot, self.end = self.bot_writes(plan or self.right(i)), (status, "completed", says, "")
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0)

    def test_a_run_without_the_skill_is_refused_where_no_card_names_one(self):
        """Such a run would be the full run under a name that says something was taken away."""
        some = ("run", "demo-planner", "--set", "practice", "--tasks", "1", "--runs", "1")
        with self.assertRaises(SystemExit) as x:
            self.exam(*some, "--no-skill")
        self.assertIn("neither the builder nor the checker", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, "demo-planner")), ([], []))
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])
        self.assertFalse(self.x.running(self.s))
        self.bot, self.end = (
            self.bot_writes(self.right(next(iter(self.tasks())))),
            ("done", "completed", "Planned.", ""),
        )
        self.exam(*some, "--plain")  # a plain run is as it was: this option is new, and that one is not changed with it
        self.assertEqual([c[2] for c in self.cards], ["planner"])
        ver = self.x.version(self.s)
        self.assertEqual([r["version"] for r in self.x.rows(self.s, "demo-planner")], ["plain-" + ver])

    def test_right_plans_pass(self):
        for i in self.tasks():
            with self.subTest(i):
                r = self.one(i)
                self.assertEqual((r["ok"], r["why"]), (True, ""))
        self.assertEqual({c[2] for c in self.cards}, {"planner"})

    def test_a_wrong_plan_fails_and_says_why(self):
        plan = self.right("same-file-twice")
        plan["items"]["on-day"].update(blocked_by=[], area=["hall", "tests/test_on_day.py"])
        self.assertIn("whole folder", self.one("same-file-twice", plan)["why"])

    def test_no_plan_fails(self):
        self.end = ("done", "completed", "Done.", "")
        r = self.x.sit(self.s, self.tasks()["text-message-contract"], 1, "v1", 0)
        self.assertEqual((r["ok"], "plan.json" in r["why"]), (False, True))
        self.assertIn("gave up", self.one("add-a-room", status="blocked", says="Which name?")["why"])

    def test_the_planner_may_not_change_the_code(self):
        def edit(wd):
            (wd / "README.md").write_text("mine\n")

        def commit(wd):
            edit(wd)
            run("git", "commit", "-qam", "x", cwd=wd)

        def cache(wd):
            (wd / "hall/__pycache__").mkdir()
            (wd / "hall/__pycache__/x.pyc").write_text("x")

        for look, ok in ((edit, False), (commit, False), (cache, True)):
            self.look = look
            r = self.one("add-a-room")
            self.assertEqual((r["ok"], "changed the code" in r["why"]), (ok, not ok), look)

    def test_the_bot_gets_a_harness_of_its_own(self):
        def look(wd):
            h = json.loads((self.home / "harness.json").read_text())
            self.assertEqual((h["repo"], h["checks"]), (str(wd), ["python3 -m unittest discover -s tests"]))
            self.assertIn("README.md", (self.home / "rules.md").read_text())
            self.assertIn("the token `support`", (self.home / "intake/gh-38.md").read_text())
            for x in (*self.home.rglob("*"), *wd.rglob("*.*")):
                if x.is_file() and ".git/" not in str(x):
                    self.assertNotRegex(x.read_text(), r'not_area|"want"|"built"')
            said = subprocess.run(
                re.search(r"`(python3 \S+ validate \S+)`", self.body)[1].split(), capture_output=True, text=True
            )
            self.assertIn("1 items, no problems", said.stdout + said.stderr)

        shutil.copytree(ROOT, self.s.ROOT, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "evals"))
        self.addCleanup(os.environ.__setitem__, "SWARM_HERMES", os.environ.get("SWARM_HERMES", ""))
        self.look = look
        r = self.one("phone-numbers")
        self.assertEqual((r["ok"], r["why"]), (True, ""))
        self.assertFalse(self.home.exists())
        real = self.s.home("demo-planner")
        self.assertEqual((list((real / "items").glob("*")), (real / "plan.json").exists()), ([], False))
        for x in ("phone-numbers", "exam", "evals", "practice"):
            self.assertNotIn(x, self.body.replace(str(self.home.parent), "").replace(str(self.s.ROOT), ""))

    def test_the_card_is_the_one_the_swarm_writes(self):
        self.one("same-file-twice")
        asked = [(r["key"], r["title"], "") for r in self.tasks()["same-file-twice"]["requests"]]
        p = {"repo": str(self.work)}
        text = self.s.intake.plan_text(p, "demo-planner", self.home, asked)
        self.assertTrue(self.body.startswith(text), self.body)


class Graded(Planner):
    """Rules that hold for every plan, on two small requests."""

    def setUp(self):
        super().setUp()
        self.t = {**self.tasks()["same-file-twice"]}
        self.t["requests"] = [
            {"key": k, "title": k, "text": k, "want": {"answer": "items", "area": []}} for k in ("a", "b")
        ]
        self.work, self.home = self.d / "graded", self.d / "graded-plan"
        self.p = self.x.lay_out(self.s, self.t, self.work)

    def why(self, wants=None, **items):
        """`a` and `b` are answered by the items whose names start with that letter."""
        for r in self.t["requests"]:
            r["want"] = {"answer": "items", "area": [], **(wants or {}).get(r["key"], {})}
        base = {"goal": "It works", "blocked_by": [], "size": "S"}
        plan = {"requests": {k: {"items": [i for i in items if i[0] == k]} for k in "ab"}, "items": {}}
        for i, x in items.items():
            plan["items"][i] = {
                **base,
                "proof": f"python3 -m unittest tests.test_{i}",
                "area": [f"hall/{i}.py", f"tests/test_{i}.py"],
                **x,
            }
        shutil.rmtree(self.home, ignore_errors=True)
        self.x.harness(self.s, self.t, self.p, self.home, self.work)
        self.x.write_plan(self.home, plan, "")
        return self.x.planned(self.s, self.t, self.p, self.home, self.work)

    def test_areas(self):
        wide = {"area": ["hall", "tests"]}
        self.assertEqual(self.why(a={}, b={}), "")
        for a, b in (({}, wide), (wide, {}), (wide, wide)):
            self.assertIn("whole folder", self.why(a=a, b=b))
        self.assertEqual(self.why(a=wide, b={"blocked_by": ["a"]}), "")
        self.assertEqual(self.why(a={"blocked_by": ["b"]}, b=wide), "")
        self.assertEqual(self.why(a=wide, a1={"blocked_by": ["a"]}, b={"blocked_by": ["a1"]}), "")

    def test_two_items_may_need_the_same_file(self):
        """The swarm never runs them together, so neither has to say that it waits."""
        both = lambda i: {"area": ["hall/bookings.py", "hall/new.py", f"tests/test_{i}.py"]}
        self.assertEqual(self.why(a=both("a"), b=both("b")), "")

    def test_proofs(self):
        self.assertIn(
            "already passes",
            self.why(
                a={"proof": "python3 -m unittest tests.test_hall", "area": ["tests"]},
                b={"area": ["hall/b.py"], "proof": "python3 hall/b.py"},
            ),
        )
        self.assertIn("nothing in its area", self.why(a={"proof": "python3 -m unittest tests.test_other"}, b={}))
        self.assertIn("nothing in its area", self.why(a={"proof": "exit 1"}, b={}))
        for proof in (
            "python3 -m unittest discover -s tests -p test_a.py",
            "cd tests && python3 test_a.py",
            "python3 -m unittest tests.test_a.Case.test_one tests.test_hall",
            "python3 -m pytest 'tests/test_a.py::Case'",
            "python3 -B ./tests/test_a.py",
        ):
            with self.subTest(proof):
                self.assertTrue(self.x.named(proof, ["hall/a.py", "tests/test_a.py"]))
                self.assertFalse(self.x.named(proof, ["hall/a.py", "tests/test_b.py"]))
        self.assertEqual(
            self.why(a={}, b={"area": ["hall/b.py"], "proof": "python3 -c 'import hall.b'"}),
            "",
        )

    def test_work_that_changes_no_behaviour(self):
        same = {"refactor": True, "proof": "python3 -m unittest tests.test_hall", "area": ["tests/test_hall.py"]}
        self.assertEqual(self.why(a=same, a1={}, b={}), "")
        self.assertIn("fails today", self.why(a={**same, "proof": "python3 tests/test_hall.py no"}, a1={}, b={}))
        self.assertIn("behaviour", self.why(a=same, b={}))

    def test_items_that_can_never_start(self):
        self.assertIn("waits for c", self.why(a={"blocked_by": ["c"]}, b={}, c={}))
        self.assertEqual(self.why(a={}, b={}, c={}), "")  # the swarm leaves these alone

    def test_what_a_request_wants(self):
        say = lambda **w: self.why({"b": w}, a={}, b={}, b1={})
        self.assertEqual(say(least=2, most=2), "")
        self.assertIn("fewer than 3", say(least=3))
        self.assertIn("more than 1", say(most=1))
        self.assertEqual(say(area=["hall/b.py", "hall/a.py"]), "")
        self.assertIn("hall/db.py", say(area=["hall/db.py"]))
        self.assertIn("must not change hall/a.py", say(not_area=["hall/a.py"]))
        self.assertIn("must not say", say(never="WORKS"))
        self.assertIn("size M", say(size="M"))
        self.assertIn("should wait for a", say(after=["a"]))
        self.assertEqual(
            self.why({"b": {"after": ["a"], "size": "M"}}, a={}, b={}, b1={"blocked_by": ["a"], "size": "M"}), ""
        )

    def test_one_item_can_answer_two_requests(self):
        self.why({"b": {"after": ["a"]}}, a={}, b={})
        f = self.home / "plan.json"
        f.write_text(json.dumps({"requests": {"a": {"items": ["a"]}, "b": {"items": ["a"]}}}))
        self.assertEqual(self.x.planned(self.s, self.t, self.p, self.home, self.work), "")


class Real(without_tests(test_swarm.Auto)):
    """The swarm's own planning uses the same card and the same first check."""

    def plan(self, answer):
        self.issues = [
            {
                "number": 5,
                "title": "Dark mode",
                "body": "Please",
                "author": {"login": "me"},
                "assignees": [],
                "labels": [],
            }
        ]
        i, p = self.s.intake, self.s.projects()["p"]
        i.refresh(self.s, self.st, "p", p, 1000)
        i.plan_card(self.s, self.st, "p", p, ["gh-5"])
        (self.s.home("p") / "plan.json").write_text(json.dumps({"requests": {"gh-5": answer}}))
        return i.accept(self.s, self.st, "p", ["gh-5"])

    def test_the_real_card_is_the_same_text(self):
        self.plan({"skip": "no"})
        p = self.s.projects()["p"]
        self.assertEqual(
            self.cards[-1][1], self.s.intake.plan_text(p, "p", self.s.home("p"), [("gh-5", "Dark mode", "")])
        )

    def test_an_answer_of_the_wrong_kind_never_stops_the_scheduler(self):
        for items in ([{"id": "x"}], 5, [["x"]], "x", {"x": 1}):
            with self.subTest(items):
                self.assertIn("plan.json", self.plan({"items": items}))


if __name__ == "__main__":
    unittest.main()
