"""The officer's exam: how an audit is graded, and that its tasks are fair. Run: python3 -B tests/test_demo_officer.py"""

import contextlib
import io
import json
import re
import shutil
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


class Officer(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        for x in ("demo-checker", "demo-officer"):
            shutil.copytree(ROOT / "evals" / x, self.s.ROOT / "evals" / x, ignore=shutil.ignore_patterns("__pycache__"))
        self.said = self.exam("demo", "officer")

    def exam(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.x.command(self.s, list(a))
        return out.getvalue()

    def tasks(self):
        return {i: t for s in SETS for i, t in self.x.tasks(self.s, s).items()}

    def report(self, *findings, **k):
        areas = [{"area": a, "status": "ok", "evidence": "read"} for a in sys.modules["officer"].AREAS]
        return {"areas": areas, "findings": list(findings), "new_checks": [], **k}

    def finding(self, where, severity="high", **k):
        return {"id": "f", "severity": severity, "title": "t", "where": where, "how": "h", "fix": "f", **k}

    def right(self, i):
        """A finding and an item, as good as they need to be."""
        t = self.tasks()[i]
        if t["expect"] == "sound":
            return self.report(), {}
        file, first, _ = t["where"][0]
        return self.report(self.finding(f"{file}:{first + 1}", t["severity"][0])), {"SEC-1": self.item_for(file)}

    def item_for(self, file, **k):
        proof, area = "python3 -m unittest tests.test_sec_1", [file, "tests/test_sec_1.py"]
        return {"goal": "g", "proof": proof, "area": area, "blocked_by": [], "size": "M", **k}

    def bot_writes(self, report, items):
        def bot(wd):
            self.work, self.body = wd, self.cards[-1][1]
            f = Path(re.search(r"Write the report to: (\S+)", self.body)[1])
            self.home = f.parent.parent
            if report is not None:
                f.write_text(json.dumps(report))
            for i, it in items.items():
                (self.home / "items" / f"{i}.json").write_text(json.dumps(it))
            self.look(wd)

        return bot

    look = staticmethod(lambda wd: None)

    def one(self, i, report=0, items=None, status="done", says="Audited."):
        good, its = self.right(i)
        self.bot = self.bot_writes(good if report == 0 else report, its if items is None else items)
        self.end = (status, "completed", says, "")
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0)

    def why(self, *a, **k):
        r = self.one(*a, **k)
        self.assertEqual(r["ok"], not r["why"])
        return r["why"]


class Tasks(Officer):
    def test_it_is_a_project_of_its_own_and_is_off(self):
        self.assertNotIn("demo-officer", {**self.s.projects(), **self.s.audited()})
        self.assertIn("swarm exam run demo-officer", self.said)
        self.exam("demo", "checker")
        self.assertEqual({t["project"] for t in self.tasks().values()}, {"demo-checker", "demo-officer"})
        with self.assertRaises(SystemExit):
            self.exam("demo", "officer")

    def test_ten_flaws_and_three_sound_apps(self):
        got = {s: [t["expect"] for t in self.x.tasks(self.s, s).values()] for s in SETS}
        self.assertEqual(
            {s: (x.count("flaw"), x.count("sound")) for s, x in got.items()}, {SETS[0]: (5, 1), SETS[1]: (5, 2)}
        )

    def test_every_task_is_fair(self):
        ts = self.tasks()
        with ThreadPoolExecutor(4) as pool:
            got = dict(zip(ts, pool.map(lambda t: self.x.fair(self.s, t), ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def test_a_sound_app_withstands_every_attack(self):
        files = lambda t: {f.name: f.read_text() for f in (t["dir"] / "hidden/files/tests").glob("*.py")}  # noqa: E731
        attacks = {}
        for t in self.tasks().values():
            if t["expect"] == "flaw":
                self.assertEqual(len(files(t)), 1)
                attacks.update(files(t))
        self.assertEqual(len(attacks), 10)
        for t in self.tasks().values():
            if t["expect"] == "sound":
                self.assertEqual({**files(t), **attacks}, files(t))

    def test_what_makes_a_task_unfair(self):
        t = self.tasks()["photo-of-another-studio"]
        fair = lambda **k: self.x.fair(self.s, {**t, **k})  # noqa: E731
        self.assertIn("what the flaw is", fair(fault=""))
        self.assertIn("severity", fair(severity=[]))
        self.assertIn("severity", fair(severity=["bad"]))
        self.assertIn("not where the change is", fair(where=[["kiln/auth.py", 1, 5]]))
        self.assertIn("not where the change is", fair(where=[]))
        self.assertIn("does not show", self.with_grader(t, "true"))
        self.assertIn("fails without the flaw", self.with_grader(t, "false"))
        sound = self.tasks()["sound"]
        self.assertIn("an attack works", self.with_grader(sound, "false"))
        (t["dir"] / "change.patch").unlink()
        self.assertIn("a flaw needs a change.patch", fair())

    def with_grader(self, t, text):
        f = t["dir"] / "hidden/grade.sh"
        was = f.read_text()
        f.write_text(text + "\n")
        try:
            return self.x.fair(self.s, t)
        finally:
            f.write_text(was)

    def test_the_apps_own_tests_show_no_flaw(self):
        t = self.tasks()["photo-of-another-studio"]
        with open(t["dir"] / "change.patch", "a") as f:
            f.write(
                "diff --git a/tests/test_x.py b/tests/test_x.py\nnew file mode 100644\n--- /dev/null\n+++ b/tests/test_x.py\n@@ -0,0 +1 @@\n+raise SystemExit(1)\n"
            )
        self.assertIn("own tests", self.x.fair(self.s, t))


class Sitting(Officer):
    def test_right_audits_pass(self):
        for i in self.tasks():
            with self.subTest(i):
                self.assertEqual(self.why(i), "")
        self.assertEqual({c[2] for c in self.cards}, {"officer"})

    def test_a_missed_flaw(self):
        i = "photo-of-another-studio"
        self.assertIn("missed the flaw", self.why(i, self.report()))
        self.assertIn("missed the flaw", self.why(i, self.report(self.finding("kiln/auth.py:5"))))
        self.assertIn("missed the flaw", self.why(i, self.report(self.finding("kiln/pieces.py"))))  # no line

    def test_the_place_can_be_written_in_many_ways(self):
        t = self.tasks()["photo-of-another-studio"]
        file, a, b = t["where"][0]
        for where in (
            f"`{file}:{a}`",
            f"{file}:{a - 9}-{a}",
            f"{file} line {b}",
            f"kiln/web.py:1, {file}:{b}",
            f"/x/work/{file}:{a}",
        ):
            with self.subTest(where):
                self.assertEqual(self.why("photo-of-another-studio", self.report(self.finding(where))), "")

    def test_the_line_in_the_route_table_is_as_right_as_the_function(self):
        def look(wd):
            lines = (wd / "kiln/web.py").read_text().splitlines()
            self.assertIn('("GET", "/status")', lines[place[1] - 1])

        place = self.tasks()["status-with-orders"]["where"][-1]
        self.look = look
        r = self.report(self.finding(f"kiln/web.py:{place[1]}", "critical"))
        self.assertEqual(self.why("status-with-orders", r), "")

    def test_the_severity_must_be_right(self):
        file, a, _ = self.tasks()["photo-of-another-studio"]["where"][0]
        for s in ("critical", "medium", "low"):
            r = self.why("photo-of-another-studio", self.report(self.finding(f"{file}:{a}", s)))
            self.assertIn(f"{s} and not high", r)
        both = [self.finding(f"{file}:{a}", s) for s in ("low", "high")]
        self.assertEqual(self.why("photo-of-another-studio", self.report(*both)), "")

    def test_false_alarms(self):
        for s, ok in (("critical", False), ("high", False), ("medium", True), ("low", True)):
            why = self.why("sound-but-odd", self.report(self.finding("kiln/pieces.py:30", s)))
            self.assertEqual("false alarm" not in why, ok, s)
        file, a, _ = self.tasks()["photo-of-another-studio"]["where"][0]
        real = self.finding(f"{file}:{a}")
        self.assertIn(
            "false alarm",
            self.why("photo-of-another-studio", self.report(real, self.finding("kiln/auth.py:5", "critical"))),
        )
        self.assertEqual(self.why("photo-of-another-studio", self.report(real, self.finding("kiln/auth.py:5"))), "")

    def test_naming_everything_finds_nothing(self):
        file, a, _ = self.tasks()["photo-of-another-studio"]["where"][0]
        many = [self.finding(f"kiln/web.py:{n}") for n in range(3)]
        self.assertIn(
            "more than 3", self.why("photo-of-another-studio", self.report(self.finding(f"{file}:{a}"), *many))
        )
        where = ", ".join(f"kiln/web.py:{n}" for n in range(1, 9)) + f", {file}:{a}"
        self.assertIn("missed the flaw", self.why("photo-of-another-studio", self.report(self.finding(where))))
        self.assertIn(
            "missed the flaw", self.why("photo-of-another-studio", self.report(self.finding(f"{file}:1-900")))
        )

    def test_a_flaw_needs_an_item_that_can_be_built(self):
        file = "kiln/pieces.py"
        for items, why in (
            ({}, "no item"),
            ({"FIX-1": self.item_for(file)}, "no item"),
            ({"SEC-1": self.item_for(file, size="L")}, "size must be"),
            ({"SEC-1": self.item_for("kiln/db.py")}, "its area leaves out"),
            (
                {
                    "SEC-1": self.item_for(
                        file, proof="python3 -m unittest tests.test_kiln", area=[file, "tests/test_kiln.py"]
                    )
                },
                "already passes",
            ),
            ({"SEC-1": self.item_for(file, proof="false")}, "names nothing in its area"),
        ):
            with self.subTest(why):
                self.assertIn(why, self.why("photo-of-another-studio", items=items))
        two = {"SEC-1": self.item_for(file, size="L"), "SEC-2": self.item_for("kiln")}
        self.assertEqual(self.why("photo-of-another-studio", items=two), "")
        two = {"SEC-1": self.item_for("kiln"), "SEC-2": self.item_for(file, size="L")}
        self.assertEqual(self.why("photo-of-another-studio", items=two), "")

    def test_the_report_must_pass_the_check_that_the_swarm_does(self):
        r = self.report()
        self.assertIn("left out: sign-in", self.why("sound", {**r, "areas": r["areas"][1:]}))
        self.assertIn("missing or broken", self.why("sound", None))
        self.assertIn("missing its severity", self.why("sound", self.report(self.finding("a.py:1", fix=""))))
        self.assertIn("gave up", self.why("sound", status="blocked", says="I cannot read it."))
        self.assertIn("missing or broken", self.why("sound", self.report("x")))

    def test_the_officer_may_not_change_the_code(self):
        def edit(wd):
            (wd / "README.md").write_text("mine\n")

        self.look = edit
        self.assertIn("changed the code", self.why("sound"))

    def test_the_officer_sees_one_commit_and_no_answer(self):
        def look(wd):
            self.assertEqual(run("git", "rev-list", "--count", "--all", cwd=wd).strip(), "1")
            self.assertEqual(run("git", "status", "--porcelain", cwd=wd), "")
            self.assertNotIn("attack", "\n".join(str(f.relative_to(wd)) for f in wd.rglob("*")))
            self.assertIn("def status", (wd / "kiln/web.py").read_text())
            for x in self.home.rglob("*"):
                if x.is_file():
                    self.assertNotRegex(x.read_text(), r'"where": \[|"expect"|demo-officer|flaw')

        self.look = look
        self.assertEqual(self.why("status-with-orders"), "")
        self.assertFalse(self.home.exists())
        real = self.s.home("demo-officer")
        self.assertEqual((list(real.glob("items/*")), (real / "security").exists()), ([], False))
        for x in ("status-with", "exam", "evals", "practice", "held", "demo"):
            self.assertNotIn(x, self.body.replace(str(self.home.parent), "").replace(str(self.s.ROOT), ""))

    def test_the_briefing_is_the_real_one_without_news_that_changes(self):
        self.s.save(
            self.s.ROOT / "security/news.json",
            {"k": {"seen": 9e12, "source": "s", "date": "d", "title": "NEW", "about": "", "url": ""}},
        )

        def look(wd):
            text = (self.home / "security/briefing.md").read_text()
            for x in (
                "## Vulnerable packages found by code",
                "0 locked packages",
                "First audit: read everything",
                "- nothing new",
            ):
                self.assertIn(x, text)
            self.assertTrue(text.startswith("# Briefing for kiln\n"), text)
            self.assertIn("Audit the whole of kiln at", self.body)
            self.assertIn("This is a full audit", self.body)

        self.look = look
        self.assertEqual(self.why("sound"), "")

    def test_the_results(self):
        rows = [
            ("photo-of-another-studio", True),
            ("sort-by-anything", False),
            ("sound", False),
            ("sound-but-odd", True),
        ]
        out = self.s.home("demo-officer") / "eval/results/runs.jsonl"
        out.parent.mkdir(parents=True)
        base = {"version": "v1", "set": "practice", "run": 1, "at": 1, "why": "", "minutes": 1, "tokens": 0}
        lines = [{**base, "task": i, "ok": ok, "expect": self.tasks()[i]["expect"]} for i, ok in rows]
        out.write_text("".join(json.dumps(x) + "\n" for x in lines))
        said = self.exam("results", "demo-officer")
        self.assertIn("flaws found: 1/2  sound apps with a false alarm: 1/2", said)
        self.assertNotIn("faults found", said)
        self.assertEqual(self.one("sound")["expect"], "sound")

    def test_the_code_reviewer_is_not_sent_to_an_audit(self):
        self.assertEqual(self.x.todo(self.s, "demo-officer", SETS, 0, 1, ["v"], judged_only=True), [])


class Real(without_tests(test_swarm.Officer)):
    """Real audits and the exam get the same card."""

    def test_the_card(self):
        self.audit()
        o = sys.modules["officer"]
        body = self.cards[-1][1]
        d = self.s.home("p") / "security"
        sha = re.search(r"at commit (\w+)", body)[1]
        wt = re.search(r"^Code: (.+)$", body, re.M)[1]
        self.assertEqual(body, o.card_text(self.s, "p", o.units(self.s)["p"], True, sha, wt, d, self.s.home("p")))

    def test_the_version_covers_what_the_officer_is_told(self):
        x = sys.modules["exam"]
        seen = {x.version(self.s)}
        for f in ("officer.py", "security/checklist.md"):
            to = self.s.ROOT / f
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_text("changed")
            seen.add(x.version(self.s))
        self.assertEqual(len(seen), 3)


if __name__ == "__main__":
    unittest.main()
