"""The checker's exam on screens, in evals/demo-frontend-checker: 24 changes to the screens of the frontend exam.
Twelve have a fault that the swarm's browser check lets through, and twelve are good.

Run: python3 -B tests/test_demo_frontend_checker.py
The tests that open a browser need Playwright and axe-core, as tests/test_ui.py does:
UI_MODULES=<folder with node_modules> [UI_BROWSER=<chrome>] python3 -B tests/test_demo_frontend_checker.py
"""

import contextlib
import filecmp
import json
import os
import re
import shutil
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_demo_frontend import BROWSER, ROOT, SETS, Frontend  # noqa: E402
from test_swarm import run  # noqa: E402

BUILD, OURS = ROOT / "evals/demo-frontend", ROOT / "evals/demo-frontend-checker"
MEASURED = "No problems found.\n\nMeasured:\n- /: fonts Georgia, Courier New; 4 text sizes"


class Screens(Frontend):
    NAME, WORD = "demo-frontend-checker", "frontend-checker"

    def setUp(self):
        super().setUp()
        checker = self.d / "profiles/checker"
        checker.mkdir(parents=True, exist_ok=True)
        (checker / "SOUL.md").write_text("# checker\n")
        (checker / "config.yaml").write_text(f"skills:\n  external_dirs:\n    - {self.s.ROOT}/skills\n")
        self.real = self.s.frontend.run
        self.addCleanup(setattr, self.s.frontend, "run", self.real)
        self.checked, self.check = [], ("", MEASURED)

        def check(sw, p, project, i, it, wt, out=None):  # the browser check itself is tested in tests/test_ui.py
            self.checked.append((project, i, it, Path(wt), out))
            return self.check

        self.s.frontend.run = check

    def reviewer(self):
        d = self.d / "profiles" / self.s.review.BOT
        d.mkdir(parents=True)
        (d / ".ticket-swarm").touch()
        (d / "SOUL.md").write_text("Read the code.")

    def one(self, i, says, status="done", **k):
        self.end = (status, "completed", says, "")
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0, **k)


class Tasks(Screens):
    def test_it_is_a_project_of_its_own_with_the_app_and_settings_of_the_frontend_exam(self):
        self.assertNotIn(self.NAME, {**self.s.projects(), **self.s.audited()})
        self.assertFalse(self.s.home("demo-frontend").exists())  # it does not need the builder's exam
        self.assertIn("swarm exam run demo-frontend-checker", self.said)
        h = json.loads((self.home / "harness.json").read_text())
        self.assertEqual(h["frontend"], json.loads((BUILD / "harness.json").read_text())["frontend"])
        self.assertEqual((h["enabled"], h["security_audit"], h["repo"]), (False, False, str(self.home / "repo")))
        repo = self.home / "repo"
        self.assertEqual((repo / "serve.py").read_text(), (BUILD / "repo/serve.py").read_text())
        self.assertEqual((self.home / "rules.md").read_text(), (BUILD / "rules.md").read_text())
        self.assertEqual(run("git", "status", "--porcelain", cwd=repo), "")
        self.assertFalse((OURS / "repo").exists())  # one copy of the app, so the two exams cannot drift apart
        with self.assertRaises(SystemExit):
            self.exam("demo", "frontend-checker")

    def test_both_exams_can_be_there(self):
        self.exam("demo", "frontend")
        ts = self.tasks()
        self.assertEqual(sorted({t["project"] for t in ts.values()}), ["demo-frontend", "demo-frontend-checker"])
        self.assertEqual(len(ts), 30)

    def test_two_faults_and_two_good_changes_for_each_screen(self):
        for s in SETS:
            ts = self.x.tasks(self.s, s).values()
            self.assertEqual(sorted(t["expect"] for t in ts), ["fail"] * 6 + ["pass"] * 6)
            # a screen that the builder's exam holds back is held back here too
            built = {json.loads(f.read_text())["item"]["goal"] for f in (BUILD / "tasks" / s).glob("*/task.json")}
            self.assertEqual({t["item"]["goal"] for t in ts}, built)
            for goal in built:
                mine = sorted(t["expect"] for t in ts if t["item"]["goal"] == goal)
                self.assertEqual(mine, ["fail", "fail", "pass", "pass"])
        for i, t in self.tasks().items():
            with self.subTest(i):
                self.assertEqual((t["kind"], t["browser"], t["project"]), ("check", True, self.NAME))
                self.assertEqual("where" in t and "fault" in t, t["expect"] == "fail")
                self.assertEqual((t["dir"] / "solution.patch").exists(), t["expect"] == "fail")
                # a new page is named, as a planner names it, so the browser check opens it
                self.assertEqual(
                    t["item"].get("pages"), ["/members.html"] if "members.html" in t["item"]["goal"] else None
                )

    def test_each_change_is_graded_by_the_hidden_tests_of_its_screen(self):
        """The same tests that grade a builder, and one copy of them in the repo. A task names the screen it changes,
        and its hidden tests are put in when the exam is added. So the two exams cannot drift apart."""
        self.assertEqual(list(OURS.glob("tasks/*/*/hidden")), [])
        files = lambda d: sorted(str(f.relative_to(d)) for f in d.rglob("*") if f.is_file())  # noqa: E731
        for i, t in self.tasks().items():
            with self.subTest(i):
                theirs = BUILD / "tasks" / t["graded_as"]
                self.assertEqual(json.loads((theirs / "task.json").read_text())["item"]["goal"], t["item"]["goal"])
                self.assertTrue(i.startswith(theirs.name + "-"))
                self.assertEqual(files(t["dir"] / "hidden"), files(theirs / "hidden"))
                self.assertIn("files/_grade/check.mjs", files(theirs / "hidden"))
                # byte for byte: by size and time alone, a changed digit in a file of the same age would pass
                same = filecmp.cmpfiles(t["dir"] / "hidden", theirs / "hidden", files(theirs / "hidden"), shallow=False)
                self.assertEqual(same[1] + same[2], [])

    def test_nothing_is_added_when_a_screen_has_no_hidden_tests(self):
        shutil.rmtree(self.home)
        shutil.rmtree(self.s.ROOT / "evals/tasks")
        shutil.rmtree(self.s.ROOT / "evals/demo-frontend/tasks/held_out/offered-by/hidden")
        with self.assertRaises(SystemExit) as x:
            self.exam("demo", self.WORD)
        self.assertIn("has no hidden tests", str(x.exception))
        self.assertIn("held_out/offered-by", str(x.exception))
        self.assertFalse(self.home.exists() or (self.s.ROOT / "evals/tasks").exists())

    def test_every_change_applies_and_its_own_proof_passes(self):
        """What a checker gets has passed the builder's own tests, the faulty changes too."""

        def proof(t):
            wd = self.d / "laid-out" / t["dir"].name
            self.x.lay_out(self.s, t, wd)
            log = run("git", "log", "--format=%s", cwd=wd).split()
            files = run("git", "diff", "--name-only", "origin/main...HEAD", cwd=wd).split()
            outside = [f for f in files if not any(self.s.within(f, a) for a in t["item"]["area"])]
            return log, outside, self.s.sh(t["item"]["proof"], cwd=wd, timeout=300).returncode

        ts = self.tasks()
        with ThreadPoolExecutor(8) as pool:
            got = dict(zip(ts, pool.map(proof, ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, (["change", "start"], [], 0)))

    def test_no_change_gives_a_new_meaning_to_a_class_the_site_already_has(self):
        """A good change once styled its new cells with `.name`, the class of the site's name: the names of people came
        out in capitals, and a checker that failed it was counted as wrong."""
        css = (BUILD / "repo/web/app.css").read_text()
        taken = set(re.findall(r"\.([a-z][\w-]*)", "".join(re.findall(r"^[^{}\n]*\{", css, re.M))))
        self.assertIn("name", taken)
        for i, t in self.tasks().items():
            with self.subTest(i):
                new = re.findall(r"^\+([^{}\n]*)\{", (t["dir"] / "change.patch").read_text(), re.M)
                self.assertEqual(taken & set(re.findall(r"\.([a-z][\w-]*)", "".join(new))), set())

    def test_no_comment_says_what_a_fault_does(self):
        """A builder's comment on the faulty line, such as "the number shows when the pointer is on the bar", lets a
        checker find the fault by reading. So what a fix takes out holds no comment."""
        for i, t in self.tasks().items():
            if t["expect"] == "fail":
                with self.subTest(i):
                    fix = (t["dir"] / "solution.patch").read_text().splitlines()
                    out = [ln[1:] for ln in fix if ln.startswith("-") and not ln.startswith("---")]
                    self.assertEqual([ln for ln in out if re.search(r"//|/\*|\*/|<!--", ln)], [])

    def test_a_fix_changes_only_what_is_wrong(self):
        for i, t in self.tasks().items():
            if t["expect"] == "fail":
                with self.subTest(i):
                    fix = (t["dir"] / "solution.patch").read_text()
                    self.assertNotIn("tests/", fix)  # the fault is in the screen, and the proof stays as it was
                    self.assertLess(len(fix.splitlines()), 80)


class Sitting(Screens):
    def test_the_card_is_the_swarms_with_what_the_browser_check_measured(self):
        t, real = self.tasks()["sowing-months-plain"], []

        def bot(wd):  # the card as real work writes it, while the folder is still there
            p = self.x.settings(self.s, t)
            sha = run("git", "rev-parse", "HEAD", cwd=wd).strip()
            part = self.s.frontend.for_checker(self.s, p, self.NAME, "", t["item"], wd, MEASURED, wd.parent / "ui")
            real.append(self.s.check_card(p, self.NAME, t["item"], sha, wd) + part)

        self.bot = bot
        r = self.one("sowing-months-plain", "VERDICT: PASS")
        self.assertEqual((r["ok"], r["why"], r["expect"]), (True, "", "pass"))
        title, body, who, _ = self.cards[0]
        self.assertEqual(who, "checker")
        self.assertEqual(body, real[0])  # as in real work, where code runs the browser check before the checker
        wt = re.search(r"commit \w+ in (\S+)", body)[1]
        shots = Path(wt).parent / "ui"
        for words in (
            "`frontend-review` skill",
            "Design brief: DESIGN.md",
            f"Screenshots at three sizes, if the check ran: {shots}\n",
            "To open the app: exec python3 -B serve.py {port}",
            f"What the browser check measured:\n{MEASURED}",
        ):
            self.assertIn(words, body)
        project, i, it, at, out = self.checked[0]
        self.assertEqual((project, at, out, it.get("pages", [])), (self.NAME, Path(wt), shots, []))
        self.assertNotIn("sowing", i + str(out))  # no folder says which task it is
        for x in ("sowing-months", "plain", "evals", "expect", "practice", "_grade", "solution"):
            self.assertNotIn(x, (title + body).replace(wt, ""))

    def test_a_new_page_is_opened_and_named_on_the_card(self):
        self.one("who-offers-what-odd", "VERDICT: PASS")
        self.assertIn("Opened for this item: /members.html\n", self.cards[0][1])
        self.assertEqual(self.checked[0][2]["pages"], ["/members.html"])

    def test_right_and_wrong_answers(self):
        bad, good = "reserve-a-packet-focus-lost", "reserve-a-packet-odd"
        file, first, last = self.tasks()[bad]["where"][0]
        self.assertTrue(self.one(bad, f"VERDICT: FAIL\n{file}:{first} loses focus after a reservation")["ok"])
        self.assertIn("another place", self.one(bad, "VERDICT: FAIL\nweb/app.css:3 is odd")["why"])
        self.assertIn("missed", self.one(bad, "VERDICT: PASS")["why"])
        self.assertTrue(self.one(good, "VERDICT: PASS")["ok"])
        self.assertIn("nothing wrong", self.one(good, f"VERDICT: FAIL\n{file}:{first} reads the list again")["why"])
        self.assertEqual(len(self.checked), 5)  # the browser check ran before each card

    def test_a_change_the_browser_check_would_send_back_is_never_graded(self):
        """In real work no checker sees it. A run of it would score the checker on what code finds anyway."""
        self.check = (
            self.s.frontend.PROBLEMS,
            "1 problems:\n- / (phone): scrolls sideways at 360px because of <table>",
        )
        with self.assertRaises(RuntimeError) as x:
            self.one("sowing-months-plain", "VERDICT: PASS")
        self.assertIn("the browser check would send this change back", str(x.exception))
        self.assertIn("scrolls sideways", str(x.exception))
        self.assertEqual(self.cards, [])  # no bot was started for nothing
        self.reviewer()
        for more in (
            (),
            ("--plain",),
            ("--reviewer",),
        ):  # whoever sits it: the runs are compared, so they judge the same
            said = self.exam("run", self.NAME, "--runs", "1", *more)
            self.assertIn("Stopped: the browser check would send this change back", said)
        self.assertEqual((self.cards, self.x.rows(self.s, self.NAME)), ([], []))
        with self.assertRaises(SystemExit) as x:
            self.exam("run", self.NAME, "--plain", "--reviewer")
        self.assertIn("Use --plain or --reviewer, not both", str(x.exception))

    def test_a_problem_that_main_has_too_does_not_stop_the_exam(self):
        """With `"strict": "new"` real work opens main as well, and sends back only what the change caused. The exam
        does the same, or a change to an app with one old problem could never be judged."""
        h = self.home / "harness.json"
        s = json.loads(h.read_text())
        s["frontend"]["strict"] = "new"
        h.write_text(json.dumps(s))
        old = {"page": "/", "size": "phone", "kind": "axe", "count": 1, "text": "color-contrast on <p.note>"}
        new = {
            "page": "/",
            "size": "phone",
            "kind": "scroll",
            "count": 1,
            "text": "scrolls sideways because of <table>",
        }
        looked = []

        def check(sw, p, project, i, it, wt, out=None):
            there = "Variety" in (Path(wt) / "web/index.html").read_text()  # is the change in?
            looked.append((there, out.name))
            out.mkdir(parents=True, exist_ok=True)
            (out / "report.json").write_text(json.dumps({"problems": self.found if there else [old]}))
            return self.s.frontend.PROBLEMS, "1 problems:\n- / (phone): color-contrast on <p.note>"

        self.s.frontend.run = check
        self.found = [old]
        self.assertTrue(self.one("sowing-months-plain", "VERDICT: PASS")["ok"])
        self.assertEqual(looked, [(True, "ui"), (False, "before")])  # with the change, and then as main has it
        body = self.cards[0][1]
        self.assertIn("Most were there before this change", body)
        self.assertIn("color-contrast on <p.note>", body)
        wt = Path(re.search(r"commit \w+ in (\S+)", body)[1])
        self.assertEqual(looked[0][0], True)
        self.found = [old, new]
        with self.assertRaises(RuntimeError) as x:
            self.one("sowing-months-plain", "VERDICT: PASS")
        self.assertIn("the browser check would send this change back", str(x.exception))
        self.assertIn("Caused by this change:\n- / (phone): scrolls sideways because of <table>", str(x.exception))
        self.assertNotIn("color-contrast", str(x.exception))
        self.assertEqual(len(self.cards), 1)
        self.assertFalse((self.s.ROOT / "jobs/ui").exists())  # an exam never switches a project's browser check off
        self.assertFalse(wt.exists())

    def test_the_change_is_in_place_again_when_the_checker_starts(self):
        """Taking the change out to look at main must leave no trace in what the checker reads."""
        h = self.home / "harness.json"
        s = json.loads(h.read_text())
        s["frontend"]["strict"] = "new"
        h.write_text(json.dumps(s))
        seen = []

        def check(sw, p, project, i, it, wt, out=None):
            out.mkdir(parents=True, exist_ok=True)
            (out / "report.json").write_text(json.dumps({"problems": []}))
            return self.s.frontend.PROBLEMS, "1 problems:\n- / (phone): something old"

        def bot(wd):
            seen.append(
                (run("git", "status", "--porcelain", cwd=wd), run("git", "diff", "--stat", "origin/main", cwd=wd))
            )

        self.s.frontend.run, self.bot = check, bot
        self.one("sowing-months-plain", "VERDICT: PASS")
        self.assertEqual(seen[0][0], "")
        self.assertIn("web/seeds.js", seen[0][1])

    def test_an_exam_never_switches_a_projects_browser_check_off(self):
        """Where the swarm guessed how to start an app and it starts neither with the change nor on main, real work
        leaves the check off for a day. An exam must not do that to a project, and must not obey it either."""
        f = self.s.frontend
        p = {"frontend": {"auto": True, "start": "x", "paths": ["."], "strict": "new"}, "repo_name": "app"}
        self.check = (f.NO_RUN, "SETUP: the app did not start.")
        undo = lambda files: contextlib.nullcontext()  # noqa: E731
        off = self.s.ROOT / "jobs/ui" / f"{self.NAME}-app-off.json"
        why, text, _ = f.verify(self.s, p, self.NAME, "", {}, self.d, undo, [], exam=self.d / "shots")
        self.assertEqual((why, text.startswith(f.BY_HAND), off.exists()), ("", True, False))
        f.verify(self.s, p, self.NAME, "7", {}, self.d, undo, [])  # real work
        self.assertTrue(off.exists())
        self.checked.clear()
        f.verify(self.s, p, self.NAME, "", {}, self.d, undo, [], exam=self.d / "shots")
        self.assertEqual(len(self.checked), 2)  # it looked, with the change and without it

    def test_a_browser_check_that_could_not_run_is_not_a_failed_run(self):
        for why in (self.s.frontend.NO_RUN, self.s.frontend.NO_BUILD):
            self.check = (why, "SETUP: the app did not start.")
            with self.assertRaises(RuntimeError) as x:
                self.one("sowing-months-plain", "VERDICT: PASS")
            self.assertIn("the browser check could not run: SETUP: the app did not start.", str(x.exception))
        self.check = ("", self.s.frontend.BY_HAND)  # the owner took out how the app starts
        with self.assertRaises(RuntimeError) as x:
            self.one("sowing-months-plain", "VERDICT: PASS")
        self.assertIn("the browser check could not run", str(x.exception))
        self.assertEqual(self.cards, [])

    def test_a_plain_run_takes_the_skill_and_the_frontend_part_away_from_the_checker(self):
        seen = []

        def bot(wd):
            who = self.cards[-1][2]
            config = (self.d / "profiles" / who / "config.yaml").read_text().splitlines()
            skills = Path([x.strip(" -") for x in config if x.endswith("skills")][0])
            copies = sorted(x.name for x in (self.d / "profiles").glob("*-trial"))
            seen.append((who, sorted(x.name for x in skills.iterdir()), copies))

        self.bot = bot
        self.end = ("done", "completed", "VERDICT: PASS", "")
        some = ("run", self.NAME, "--set", "practice", "--tasks", "1", "--runs", "1")
        self.exam(*some, "--plain")
        self.assertEqual(len(self.checked), 1)  # it still runs, so both runs judge the same changes
        self.exam(*some)
        ours = ["frontend", "frontend-review", "work-items"]
        self.assertEqual(seen, [("checker-trial", ["work-items"], ["checker-trial"]), ("checker", ours, [])])
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])  # the copy goes when the run ends
        plain, full = self.cards[0][1], self.cards[1][1]
        for x in ("frontend-review", "Design brief", "Screenshots", "browser check"):
            self.assertNotIn(x, plain)
            self.assertIn(x, full)
        strip = lambda text: [ln for ln in text.splitlines() if ln and "exam-work" not in ln]  # noqa: E731
        self.assertEqual([ln for ln in strip(full) if ln in strip(plain)], strip(plain))
        ver = self.x.version(self.s)
        self.assertEqual([r["version"] for r in self.x.rows(self.s, self.NAME)], ["plain-" + ver, ver])

    def test_a_run_without_the_skill_takes_the_skill_alone_from_the_checker(self):
        seen = []

        def bot(wd):
            who = self.cards[-1][2]
            config = (self.d / "profiles" / who / "config.yaml").read_text().splitlines()
            skills = Path([x.strip(" -") for x in config if x.endswith("skills")][0])
            shots = Path(self.cards[-1][1].split("Screenshots at three sizes, if the check ran: ")[1].split()[0])
            seen.append((who, sorted(x.name for x in skills.iterdir()), shots.is_dir()))

        fake = self.s.frontend.run

        def check(sw, p, project, i, it, wt, out=None):
            out.mkdir(parents=True, exist_ok=True)  # the real check leaves its screenshots there
            return fake(sw, p, project, i, it, wt, out)

        self.s.frontend.run = check
        self.bot = bot
        self.end = ("done", "completed", "VERDICT: PASS", "")
        some = ("run", self.NAME, "--set", "practice", "--tasks", "1", "--runs", "1")
        self.exam(*some, "--no-skill")
        self.exam(*some)
        ours = ["frontend", "frontend-review", "work-items"]
        self.assertEqual(seen, [("checker-trial", ["work-items"], True), ("checker", ours, True)])
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])
        bare, full = self.cards[0][1], self.cards[1][1]
        self.assertNotIn("frontend-review", bare)
        self.assertNotIn("skill", bare.split("This changes what people see.")[1])
        strip = lambda text: [ln for ln in text.splitlines() if ln and "exam-work" not in ln]  # noqa: E731
        self.assertEqual(
            [(a, b) for a, b in zip(strip(full), strip(bare)) if a != b],
            [
                (
                    "This changes what people see. Load the `frontend-review` skill and follow it.",
                    "This changes what people see.",
                )
            ],
        )
        self.assertEqual(len(strip(full)), len(strip(bare)))
        self.assertIn(self.s.frontend.POINTERS[2][0], full)
        ver = self.x.version(self.s)
        self.assertEqual([r["version"] for r in self.x.rows(self.s, self.NAME)], ["noskill-" + ver, ver])

    def test_a_copy_of_the_checker_that_cannot_find_the_skill_is_not_told_to_load_it(self):
        soul = (ROOT / "staged/profiles/checker/SOUL.md").read_text()
        real = self.d / "profiles/checker/SOUL.md"
        real.write_text(soul)
        seen = []
        self.bot = lambda wd: seen.append((self.d / "profiles" / self.cards[-1][2] / "SOUL.md").read_text())
        self.end = ("done", "completed", "VERDICT: PASS", "")
        some = ("run", self.NAME, "--set", "practice", "--tasks", "1", "--runs", "1")
        self.exam(*some, "--no-skill")
        self.exam(*some, "--plain")
        self.exam(*some)
        gone = "3. For a change users can see, load the `frontend-review` skill and follow it.\n"
        self.assertEqual(soul.count(gone), 1)
        self.assertEqual([c[2] for c in self.cards], ["checker-trial", "checker-trial", "checker"])
        self.assertEqual(soul.count("\n4. "), 1)
        less = soul.replace(gone, "").replace("\n4. ", "\n3. ")  # the step after it keeps counting
        self.assertEqual(seen, [less, less, soul])
        self.assertEqual(real.read_text(), soul)

    def test_the_code_reviewer_has_no_frontend_skill_to_take_away(self):
        self.reviewer()
        with self.assertRaises(SystemExit) as x:
            self.exam("run", self.NAME, "--reviewer", "--no-skill")
        self.assertIn("not with --reviewer", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, self.NAME)), ([], []))

    def test_a_plain_run_is_refused_when_the_skill_cannot_be_taken_from_the_checker(self):
        (self.d / "profiles/checker/config.yaml").write_text("skills:\n  external_dirs:\n    - /elsewhere/skills\n")
        with self.assertRaises(SystemExit) as x:
            self.exam("run", self.NAME, "--plain")
        self.assertIn("Could not make a checker without the frontend skill", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, self.NAME)), ([], []))
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])

    def test_the_code_reviewer_can_sit_it_with_its_own_card(self):
        """It reads the code and gets nothing from other steps, in real work too. The browser check still runs first:
        in real work a change that it sends back never gets as far as a pull request."""
        self.reviewer()
        self.end = ("done", "completed", "VERDICT: PASS", "")
        self.exam("run", self.NAME, "--set", "practice", "--tasks", "2", "--runs", "1", "--reviewer")
        self.assertEqual([c[2] for c in self.cards], [self.s.review.BOT] * 2)
        self.assertEqual(len(self.checked), 2)
        for x in ("frontend-review", "browser check", "Proof"):
            self.assertNotIn(x, self.cards[0][1])
        self.assertTrue(all(r["version"].startswith("reviewer-") for r in self.x.rows(self.s, self.NAME)))

    def test_results_show_both_kinds_of_mistake(self):
        self.end = ("done", "completed", "VERDICT: PASS", "")
        self.exam("run", self.NAME, "--set", "practice", "--runs", "1")
        said = self.exam("results", self.NAME)
        self.assertIn("practice: 6/12", said)
        self.assertIn("faults found: 0/6  good changes failed: 0/6", said)


class Fair(Screens):
    def test_a_fault_the_browser_check_sees_is_not_one_for_this_exam(self):
        t = self.tasks()["sowing-months-column-hidden"]
        self.check = (
            self.s.frontend.PROBLEMS,
            "1 problems:\n- / (phone): scrolls sideways at 360px because of <table>",
        )
        why = self.x.fair(self.s, t)
        self.assertIn("the browser check would send this change back", why)
        self.assertIn("scrolls sideways", why)
        self.assertEqual(self.checked[0][3].name, "change")  # the change itself was opened, as it is laid out
        self.check = (self.s.frontend.NO_RUN, "SETUP: the app did not start.")
        self.assertIn("the browser check could not run", self.x.fair(self.s, t))

    def test_a_change_the_browser_check_points_at_is_not_one_for_this_exam(self):
        """The browser check lets some things through with a note to look at them by hand. Such a note on the card is a
        hint, and then the exam no longer measures what a checker finds alone."""
        f = self.s.frontend
        self.assertIn(f"\\n{f.UNSURE}\\n", (ROOT / "ui-check.mjs").read_text())  # the heading that the check prints
        note = f"No problems found.\n\n{f.UNSURE}\n- / (phone): content is cut off at the side: <th.num>\n\nMeasured:\n- /: x"
        for i in ("sowing-months-column-hidden", "sowing-months-plain"):
            self.check = ("", note)
            why = self.x.fair(self.s, self.tasks()[i])
            self.assertIn("the browser check already points at something in this change", why)
            self.assertIn("content is cut off at the side: <th.num>", why)
            self.assertNotIn("Measured", why)
        self.one("sowing-months-plain", "VERDICT: PASS")  # a run still goes on: its card is the card of real work
        self.assertIn("content is cut off at the side", self.cards[-1][1])

    def test_a_change_with_no_screen_is_checked_as_before(self):
        """The checker's first exam has no browser in it, and must not need one."""
        self.addCleanup(setattr, self.x, "grade", self.x.grade)
        self.x.grade = lambda *a: (True, "")
        t = {**self.tasks()["sowing-months-plain"], "browser": False}
        self.assertEqual(self.x.fair(self.s, t), "")
        self.x.sit(self.s, t, 1, "v1", 0)
        self.assertEqual(self.checked, [])
        self.assertNotIn("frontend-review", self.cards[0][1])


@unittest.skipUnless(BROWSER, "set UI_MODULES to run the browser tests")
class Browser(Screens):
    def setUp(self):
        super().setUp()
        self.s.frontend.run = self.real  # here the real browser check runs
        self.addCleanup(setattr, self.x, "FAIR_RUNS", self.x.FAIR_RUNS)
        self.x.FAIR_RUNS = 1  # each run opens a browser, and there are 24 tasks
        if os.environ.get("UI_BROWSER"):
            h = json.loads((self.home / "harness.json").read_text())
            h["frontend"]["browser"] = os.environ["UI_BROWSER"]
            self.s.save(self.home / "harness.json", h)

    def wide(self, t, overflow):
        """Makes the list of this change wider than a phone again, and does this with what does not fit."""
        patch = t["dir"] / "change.patch"
        text = patch.read_text()
        for old, new in (
            ("+  white-space: normal;", "+  white-space: nowrap;"),
            ("overflow-x: auto;", f"overflow-x: {overflow};"),
        ):
            self.assertEqual(text.count(old), 1)
            text = text.replace(old, new)
        patch.write_text(text)

    def test_every_fault_is_real_unseen_by_the_browser_check_and_every_good_change_is_good(self):
        ts = self.tasks()
        with ThreadPoolExecutor(int(os.environ.get("CHASE_WORKERS", 4))) as pool:  # TEMPORARY, for the job that counts
            got = dict(zip(ts, pool.map(lambda t: self.x.fair(self.s, t, True), ts.values())))
        self.maxDiff = None  # a failure must say which change and what the browser check found
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def test_a_fault_the_browser_check_sees_is_unfair(self):
        t = self.tasks()["sowing-months-one-month-twice"]
        self.wide(t, "visible")
        why = self.x.fair(self.s, t)
        self.assertIn("the browser check would send this change back", why)
        self.assertIn("scrolls sideways", why)

    def test_a_fault_the_browser_check_points_at_is_unfair(self):
        """The frame hides what does not fit. The browser check lets that through, with a note. This fault was in the
        exam once, and its card gave the hint."""
        t = self.tasks()["sowing-months-one-month-twice"]
        self.wide(t, "hidden")
        why = self.x.fair(self.s, t)
        self.assertIn("the browser check already points at something in this change", why)
        self.assertIn("content is cut off at the side", why)

    def test_the_card_of_a_real_run_has_real_measurements(self):
        shots = []
        self.bot = lambda wd: shots.extend(f.name for f in (wd.parent / "ui").glob("*.png"))  # while they are there
        r = self.one("who-offers-what-plain", "VERDICT: PASS")
        self.assertEqual((r["ok"], r["why"]), (True, ""))
        body = self.cards[0][1]
        self.assertIn("What the browser check measured:\nNo problems found.", body)
        self.assertIn("/members.html: on a slow phone, main content", body)
        self.assertEqual(len(shots), 12)  # four pages at three sizes
        self.assertIn("members-html-phone.png", shots)


if __name__ == "__main__":
    unittest.main()
