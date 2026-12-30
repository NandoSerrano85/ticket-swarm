"""Nothing waits for ever: after a crash, a restart or a plan that cannot start. Run: python3 -B tests/test_recovery.py"""

import contextlib
import copy
import fcntl
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402


def age(f, seconds):
    os.utime(f, (time.time() - seconds,) * 2)


class Steps(without_tests(test_swarm.Auto)):
    """A process number is not proof: after a crash it can belong to another program."""

    def setUp(self):
        super().setUp()
        self.item("x")
        self.build()  # one step is over, so the item is real
        self.e = self.st["items"]["p/x"]
        self.job = self.s.ROOT / "jobs/p-x-verify.json"
        self.other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)

    def step(self, pid, old):
        self.s.save(self.job, {"running": True})
        age(self.job, old)
        self.e.update(state="verifying", pid=pid)
        self.tick()
        return self.e["state"]

    def test_another_program_with_the_same_number_is_not_our_step(self):
        self.assertEqual(self.step(self.other.pid, 3600), "parked")
        self.assertIn("crashed", self.e["why"])

    def test_our_own_step_is_waited_for_however_long_it_takes(self):
        self.assertEqual(self.step(self.other.pid, 0), "verifying")
        self.assertEqual(self.step(os.getpid(), 0), "verifying")

    def test_in_doubt_it_is_ours(self):
        real = self.s.sh
        for out in ("", "??", "  ELAPSED"):
            self.s.sh = lambda cmd, *a, **k: (
                subprocess.CompletedProcess(cmd, 1, out, "") if cmd[0] == "ps" else real(cmd, *a, **k)
            )
            self.assertEqual(self.step(self.other.pid, 3600), "verifying")

    def test_the_age_of_a_process_is_read_in_every_form(self):
        real, now = self.s.sh, time.time()
        self.s.save(self.job, {"running": True})
        for text, seconds in (("05", 0), ("00:05", 5), ("12:05", 725), ("02:00:05", 7205), ("3-02:00:05", 266405)):
            self.s.sh = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, f"  {text}\n", "")
            os.utime(self.job, (now - seconds - 30,) * 2)
            self.assertTrue(self.s.still(os.getpid(), self.job), text)
            os.utime(self.job, (now - seconds - 300,) * 2)
            self.assertEqual(self.s.still(os.getpid(), self.job), text == "05", text)
        self.s.sh = real

    def test_a_step_that_ends_while_it_is_looked_at_has_not_crashed(self):
        def gone(pid):
            self.s.save(self.job, {"ok": False, "why": "the proof fails", "sha": "abc"})
            return False

        self.s.alive = gone
        self.step(self.other.pid, 0)
        self.assertNotIn("crashed", self.e.get("why", ""))
        self.tick()
        self.assertNotIn("crashed", json.dumps(self.st["items"]))


class Order(without_tests(test_swarm.Base)):
    """A fake that one test leaves behind must not reach the next, in whatever order they run."""

    def test_a_fake_that_is_left_behind_is_gone(self):
        x, real = sys.modules["exam"], sys.modules["exam"].sit
        x.sit, x.made_up = None, 1
        test_swarm.Exam("test_fair_and_unfair_tasks").setUp()
        self.assertEqual((x.sit, hasattr(x, "made_up")), (real, False))
        x.sit = None
        self.setUp()  # the set-up that the other files share does it too
        self.assertIs(x.sit, real)


class Exams(without_tests(test_swarm.Exam)):
    def setUp(self):
        super().setUp()
        self.jobs = self.s.ROOT / "jobs"
        self.jobs.mkdir(exist_ok=True)
        self.note, self.ran, real = self.jobs / "exam.card", [], self.s.sh

        def sh(cmd, *a, **k):
            if cmd[0] != "hermes":
                return real(cmd, *a, **k)
            self.ran.append(cmd[4:])
            return subprocess.CompletedProcess(cmd, 0, "{}", "")

        self.s.sh = sh

    def ended(self):
        return [c[:2] for c in self.ran if c[0] in ("reclaim", "archive")]

    def test_a_mark_left_before_a_restart_does_not_stop_all_work(self):
        mark, other = self.jobs / "exam.pid", subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        mark.write_text(str(other.pid))
        self.assertTrue(self.x.running(self.s))
        age(mark, 3600)
        self.assertFalse(self.x.running(self.s))

    def test_a_bot_whose_exam_was_stopped_is_stopped_too(self):
        def stopped(*a):
            raise KeyboardInterrupt

        self.addCleanup(setattr, self.x, "wait", self.x.wait)
        self.x.wait = stopped
        self.s.board_card = lambda b, c: {"status": "running", "result": "", "error": "", "runs": []}
        with self.assertRaises(KeyboardInterrupt):
            self.sit()
        self.assertEqual(self.ended(), [["reclaim", "e1"], ["archive", "e1"]])
        self.assertFalse(self.note.exists())

    def test_a_card_left_by_a_killed_exam_is_put_away_by_the_next_exam_or_the_scheduler(self):
        self.s.board_card = lambda b, c: {"status": "running", "result": "", "error": "", "runs": []}
        for clear in (
            lambda: self.x.run(self.s, "p", ["sealed"], 0, 1, 0),
            lambda: self.s.improve.tidy(self.s, self.st),
        ):
            self.note.write_text("e7")
            self.ran.clear()
            clear()
            self.assertEqual(self.ended(), [["reclaim", "e7"], ["archive", "e7"]])
            self.assertFalse(self.note.exists())

    def test_the_card_of_a_running_exam_is_left_alone(self):
        self.note.write_text("e7")
        (self.jobs / "exam.pid").write_text(str(os.getppid()))
        self.s.improve.tidy(self.s, self.st)
        self.x.run(self.s, "p", ["sealed"], 0, 1, 0)
        self.assertEqual((self.ended(), self.note.read_text()), ([], "e7"))

    def test_a_finished_card_stays_on_the_board(self):
        self.bot = self.write()
        self.assertTrue(self.sit()["ok"])
        self.assertEqual((self.ended(), self.note.exists()), ([], False))

    def test_a_builder_that_hands_over_the_way_hermes_says_is_graded(self):
        self.bot = self.write()
        self.end = ("blocked", "blocked", "review-required: says hi now", "")
        r = self.sit()
        self.assertTrue(r["ok"], r["why"])
        self.end = ("blocked", "blocked", "which greeting do you want?", "")
        self.assertIn("gave up", self.sit()["why"])

    def test_a_bot_that_is_out_of_time_or_quota_is_stopped_before_its_card_goes(self):
        self.make("t1", minutes=-10)
        for end in (("running", None, "", ""), ("running", "rate_limited", "", "429")):
            self.end = end
            self.ran.clear()
            try:
                self.sit()
            except self.x.Limit:
                pass
            self.assertEqual(self.ended(), [["reclaim", "e1"], ["archive", "e1"]], end)


class Waiting(without_tests(test_swarm.Auto)):
    """An item that waits for work nobody will do would never start, and nobody would be told."""

    def planned(self, st=None, **items):
        self.issue(5)
        self.tick()
        self.st["items"].update(st or {})
        self.plan({"gh-5": {"items": ["x"]}}, **items)
        self.finish(self.last())
        self.tick()
        return self.st["items"].get("p/x", {}).get("state"), self.cards[-1][1]

    def test_waiting_for_an_item_that_no_request_names_goes_back_to_the_planner(self):
        state, card = self.planned(x={"blocked_by": ["y"]}, y={})
        self.assertIsNone(state)
        self.assertIn("x waits for y, which nobody will build", card)

    def test_waiting_for_an_item_that_was_given_up_goes_back_too(self):
        for old in ("set aside", "dropped"):
            state, card = self.planned({"p/y": {"state": old, "round": 1}}, x={"blocked_by": ["y"]}, y={})
            self.assertIsNone(state)
            self.assertIn("nobody will build", card)
            self.setUp()

    def test_two_new_items_may_wait_for_each_other_in_turn(self):
        self.issue(5)
        self.tick()
        self.plan({"gh-5": {"items": ["x", "y"]}}, x={"blocked_by": ["y"]}, y={})
        self.assertEqual(self.s.intake.accept(self.s, self.st, "p", ["gh-5"]), "")

    def test_waiting_for_work_that_goes_on_is_fine(self):
        for old in ("approved", "building", "pr", "merged", "parked"):
            st = {"p/y": {"state": old, "round": 1, "hash": "h", "card": "none", "url": "u"}}
            with self.subTest(old):
                self.issue(5)
                self.tick()
                self.plan({"gh-5": {"items": ["x"]}}, x={"blocked_by": ["y"]}, y={})
                self.st["items"].update(st)
                self.assertEqual(self.s.intake.accept(self.s, self.st, "p", ["gh-5"]), "")
                self.setUp()

    def test_a_new_plan_may_not_wait_for_the_item_it_replaces(self):
        self.item("old")
        self.item("x", blocked_by=["old"])
        self.st["items"]["p/old"] = {"state": "replanning"}
        self.st["items"].pop("p/x", None)
        self.s.intake.ask(self.s, self.st, "p", "retry-old", "t", "text", failed="old")
        (self.s.home("p") / "plan.json").write_text(json.dumps({"requests": {"retry-old": {"items": ["x"]}}}))
        self.assertIn("x waits for old", self.s.intake.accept(self.s, self.st, "p", ["retry-old"]))

    def test_the_owner_hears_what_waits_for_an_item_that_was_set_aside(self):
        self.item("y")
        self.item("x", blocked_by=["y"])
        self.item("z", blocked_by=["x"])
        for i in "xz":
            self.st["items"][f"p/{i}"]["state"] = "approved"
        self.st["items"]["p/y"].update(state="set aside")
        said = self.s.reports.status(self.s, self.st)
        self.assertRegex(said, r"x +approved +waits for y, which was set aside")
        self.assertRegex(said, r"z +approved +waits for x\n|z +approved +waits for x$")
        self.assertIn("2 items wait for it: x, z", self.s.reports.held_up(self.s, self.st, "p", "y"))
        self.assertEqual(self.s.reports.held_up(self.s, self.st, "p", "z"), "")
        self.st["items"]["p/y"].update(state="building", card="t0", attempt=2, depth=1)
        self.db.execute("insert into tasks(id, status) values('t0', 'ready')")
        self.finish(0, "blocked", "blocked", "I cannot do this")
        self.tick(now=test_swarm.time.mktime((2026, 12, 23, 9, 0, 0, 0, 0, -1)))  # in the morning
        self.assertEqual(self.state("y"), "set aside")
        self.assertIn("2 items wait for it: x, z", self.st["digest"][-1])


class Status(without_tests(test_swarm.Auto)):
    """`swarm status` says why nothing new starts, and one item takes one line."""

    def waiting(self, n):
        """n pull requests wait for the owner, and one more item is ready."""
        for i in range(n):
            self.item(f"open{i}")
            self.st["items"][f"p/open{i}"].update(state="pr", url=f"https://x/{i}", polled=int(time.time()))
        self.item("ready")

    def said(self):
        return self.s.reports.status(self.s, self.st)

    def limit(self, n):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "max_open_prs": n})
        self.st["seal"] = self.s.seal()  # the owner changed it and ran `swarm resume`

    def test_it_says_that_open_pull_requests_hold_up_new_work(self):
        self.waiting(5)
        self.tick()
        self.assertEqual(self.state("ready"), "approved")  # this is what it has to explain
        self.assertRegex(self.said(), r"\n  New work is on hold: 5 pull requests are waiting, not counting any ")
        self.assertIn("being fixed or merged. The limit is 5 (max_open_prs)", self.said())

    def test_it_says_nothing_while_work_still_starts(self):
        self.waiting(4)
        self.assertNotIn("on hold", self.said())
        self.tick()
        self.assertEqual(self.state("ready"), "building")
        self.assertNotIn("on hold", self.said())

    def test_the_projects_own_limit_counts(self):
        self.waiting(2)
        self.limit(2)
        self.tick()
        self.assertEqual(self.state("ready"), "approved")
        self.assertIn("The limit is 2", self.said())
        self.limit(1)
        self.assertIn("The limit is 1", self.said())
        self.limit(3)
        self.assertNotIn("on hold", self.said())
        self.tick()
        self.assertEqual(self.state("ready"), "building")

    def test_a_limit_that_is_no_number_holds_that_project_and_is_named(self):
        self.waiting(1)
        for bad in ("5", None, [], True, float("nan")):
            with self.subTest(bad):
                self.st["seen"].pop("p-limit", None)
                self.limit(bad)
                self.assertIn("p: max_open_prs must be a number", "\n".join(self.tick()))
                self.assertEqual(self.tick(), [])  # told once
                self.assertEqual(self.state("ready"), "approved")
                said = self.said()
                self.assertIn(f"max_open_prs must be a number, and it is {json.dumps(bad)}", said)
                self.assertRegex(said, r"\n  ready +approved")
        self.limit(2)
        self.tick()
        self.assertEqual(self.state("ready"), "building")

    def test_a_bad_limit_in_one_project_stops_no_other(self):
        self.waiting(0)
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("a") / "harness.json", {**h, "max_open_prs": "5"})
        self.st["seal"] = self.s.seal()
        self.tick()
        self.assertEqual(self.state("ready"), "building")

    def test_only_the_project_that_is_full_is_on_hold(self):
        self.waiting(5)
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("q") / "harness.json", h)
        p, q = self.said().split("\nq: ")
        self.assertIn("on hold", p)
        self.assertNotIn("on hold", q)

    def held(self, why, project="p"):
        """The scheduler starts nothing, and the report says why: once, for this project or above them all."""
        self.tick()
        self.assertEqual(self.state("ready"), "approved")
        said = self.said()
        top, *rest = said.split("\n\n")
        self.assertEqual(said.count("on hold"), 1, said)
        self.assertRegex(rest[0] if project else top, f"New work is on hold: {why}")

    def goes_on(self):
        self.assertNotIn("on hold", self.said())
        self.tick()
        self.assertEqual(self.state("ready"), "building")

    def test_a_running_exam_is_named(self):
        self.waiting(0)
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        mark = self.s.ROOT / "jobs/exam.pid"
        mark.parent.mkdir(exist_ok=True)
        mark.write_text(str(other.pid))
        self.held("an exam is running", project="")
        mark.unlink()
        self.goes_on()

    def test_the_real_measurement_can_be_read(self):
        """On GitHub this runs on a Mac too. All other tests use made-up numbers."""
        shutil.copy(test_swarm.SRC.parent / "measure.sh", self.s.ROOT)
        m = json.loads(subprocess.run(["bash", str(self.s.ROOT / "measure.sh")], capture_output=True, text=True).stdout)
        for k in test_swarm.BIG:
            self.assertIsInstance(m[k], (int, float), k)
        self.assertGreater(min(m["cores"], m["mem_total_gb"]), 0)
        self.assertIsInstance(self.s.no_room(m), str)
        r = subprocess.run([sys.executable, "-B", str(test_swarm.SRC), "status"], capture_output=True, text=True)
        self.assertIn("p: 0 planned", r.stdout, r.stderr)
        self.assertNotIn("cannot be measured", r.stdout)

    def test_a_computer_that_is_too_small_or_full_is_named(self):
        self.waiting(0)
        for low, why in (
            ({"disk_free_gb": 9}, "only 9 GB of disk is free, and 10 are needed"),
            ({"mem_free_gb": 5}, "only 5 GB of memory is free, and 6 are needed"),
            ({"cores": 2}, "this computer has 2 processors, and 3 are needed"),
        ):
            with self.subTest(why):
                self.m = {**test_swarm.BIG, **low}
                self.held(why, project="")
        self.m = {**test_swarm.BIG, "disk_free_gb": 10, "mem_free_gb": 6, "cores": 3}
        self.goes_on()

    def test_a_computer_that_cannot_be_measured_is_named(self):
        self.waiting(0)
        probe = self.s.probe
        for x in (ValueError("no\nJSON"), KeyError("cores"), OSError("no bash")):
            with self.subTest(x):
                self.s.probe = unittest.mock.Mock(side_effect=x)
                self.held("this computer cannot be measured: ", project="")
        self.s.probe = probe
        self.goes_on()

    def test_a_reviewer_that_is_missing_is_named(self):
        self.waiting(0)
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "code_review": True})
        self.st["seal"] = self.s.seal()
        self.held("the code reviewer is not installed")
        d = self.d / "profiles" / self.s.review.BOT
        d.mkdir(parents=True)
        (d / ".ticket-swarm").write_text("")
        self.goes_on()

    def test_docker_that_one_item_waits_for_is_named(self):
        self.waiting(0)
        self.item("x")
        self.st["items"]["p/x"].update(state="publishing", waits="docker", why="waiting for Docker to start", pid=0)
        self.assertIn("hold: Docker was not running at the last check, and it is needed for x", self.said())

    def test_the_item_that_works_on_the_same_files_is_named(self):
        self.waiting(1)
        self.item("open0", area=["app/shared"])
        self.st["items"]["p/open0"].update(state="pr", url="https://x/0", polled=int(time.time()))
        self.item("ready", area=["app/shared/a.txt"])
        self.tick()
        self.assertEqual(self.state("ready"), "approved")
        self.assertRegex(
            self.said(), r"\n  ready +approved +waits for open0, whose open pull request changes the same files$"
        )
        self.st["items"]["p/open0"].update(state="checking", idle=True)
        self.assertRegex(self.said(), r"\n  ready +approved +waits for open0, which works on the same files$")
        self.st["items"]["p/open0"].update(state="pr", idle=False)
        self.assertNotIn("on hold", self.said())  # other items of the project still start
        self.item("ready", area=["app/other"])
        self.assertRegex(self.said(), r"\n  ready +approved *$")
        self.goes_on()

    def test_an_item_file_that_cannot_be_read_right_stops_neither_the_report_nor_the_scheduler(self):
        self.waiting(1)
        f = self.s.home("p") / "items/open0.json"
        it = self.s.load(f, {})
        for state in ("pr", "building"):
            for bad in (None, [1], "app", {}, 5, [], ["."], ["app/.."]):
                with self.subTest((state, bad)):
                    self.st["items"]["p/open0"].update(state=state, idle=True, card="", polled=int(time.time()))
                    self.s.save(f, {**it, "area": bad})
                    said = self.said()
                    self.assertRegex(said, r"\n  open0 +INVALID +area must list specific paths")
                    self.assertRegex(said, r"\n  ready +approved +waits for open0, whose item file is not valid")
                    if state == "pr":
                        self.tick()
                        self.assertEqual(self.state("ready"), "approved")  # nobody knows which files it holds
        self.st["items"]["p/open0"].update(state="pr", polled=int(time.time()))
        self.s.save(f, {k: x for k, x in it.items() if k != "area"})
        self.tick()
        self.assertEqual(self.state("ready"), "approved")
        self.s.save(f, it)
        self.goes_on()

    def test_an_item_file_that_is_gone_or_no_json_holds_its_files_until_the_item_is_given_up(self):
        self.waiting(1)
        f = self.s.home("p") / "items/open0.json"
        for state in ("queued", "pr"):
            for text in ("{", "[]", None):
                with self.subTest((state, text)):
                    self.st["items"]["p/open0"].update(state=state)
                    f.unlink(missing_ok=True)
                    if text:
                        f.write_text(text)
                    why = "not valid" if text else "gone"
                    self.assertRegex(self.said(), rf"\n  ready +approved +waits for open0, whose item file is {why}")
                    self.assertEqual(self.tick(dry=True), ["dry run: nothing will be changed"])
        self.tick()  # an open pull request without a file goes back to the planner, and then nothing is held
        self.assertEqual((self.state("open0"), self.state("ready")), ("replanning", "building"))

    def test_a_broken_file_holds_only_its_own_repo_if_that_is_known(self):
        self.waiting(1)
        f = self.s.home("p") / "harness.json"
        one = {"repo": str(self.repo)}
        self.s.save(f, {**self.s.load(f, {}), "repos": {"web": one, "api": one}})
        self.item("ready", repo="web")
        at = self.s.home("p") / "items/open0.json"
        it = self.s.load(at, {})
        way = lambda: self.s.in_its_way(self.st, "p", self.s.items("p"), "ready")  # noqa: E731
        for bad, held in (
            ({"repo": "api"}, []),
            ({"repo": "web"}, ["open0"]),
            ({}, ["open0"]),
            ({"repo": 7}, ["open0"]),
        ):
            with self.subTest(bad):
                self.s.save(at, {**it, "area": None, **bad})
                self.assertEqual(way(), held)

    def test_an_item_that_must_be_merged_first_is_named_before_shared_files(self):
        self.waiting(1)
        self.item("ready", area=["app/open0"], blocked_by=["open0"])
        self.assertRegex(self.said(), r"\n  ready +approved +waits for open0$")

    def builders(self, n):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "max_builders": n})
        self.st["seal"] = self.s.seal()

    def test_the_most_items_at_once_is_named(self):
        self.waiting(0)
        self.builders(0)
        self.held(r"0 items are being worked on, and the limit is 0 \(max_builders\)")
        self.item("x")
        self.st["items"]["p/x"].update(state="checking", card="c", idle=True)  # it takes no place
        self.builders(1)
        self.goes_on()
        self.assertIn("1 item is being worked on, and the limit is 1 (max_builders)", self.said())

    def test_the_most_items_at_once_must_be_a_number(self):
        self.waiting(0)
        for bad in ("2", None, True, float("nan")):
            with self.subTest(bad):
                self.st["seen"].pop("p-limit", None)
                self.builders(bad)
                self.assertIn("p: max_builders must be a number", "\n".join(self.tick()))
                self.assertEqual(self.tick(), [])
                self.held(f"max_builders must be a number, and it is {json.dumps(bad)}")
        self.builders(2)
        self.goes_on()

    def test_a_limit_below_zero_or_with_a_fraction(self):
        self.waiting(2)
        for n, held in ((-1, True), (0, True), (1.5, True), (2.5, False)):
            with self.subTest(n):
                self.builders(4)
                self.limit(n)
                self.assertEqual("would start p/ready" not in self.tick(dry=True), held)
                self.assertEqual(f"The limit is {n} (max_open_prs)" in self.said(), held)
        self.limit(5)
        for n, held in ((-1, True), (0, True), (0.5, False)):
            with self.subTest(n):
                self.builders(n)
                self.assertEqual("would start p/ready" not in self.tick(dry=True), held)
                self.assertEqual(f"the limit is {n} (max_builders)" in self.said(), held)

    def test_a_hold_that_another_one_covers_is_not_told_again(self):
        self.waiting(5)
        self.assertEqual(sum("waiting for you" in x for x in self.tick()), 1)
        f = self.s.home("p") / "harness.json"
        h = self.s.load(f, {})
        self.item("x")
        for cover in ("docker", "pause", "reviewer", "limit"):
            with self.subTest(cover):
                self.st["items"]["p/x"].update(state="publishing", pid=0, waits="docker" if cover == "docker" else "")
                self.s.docker_up = lambda: cover != "docker"
                self.st["hold"]["p"] = time.time() + 3600 if cover == "pause" else 0
                more = {"reviewer": {"code_review": True}, "limit": {"max_open_prs": "5"}}.get(cover, {})
                self.s.save(f, {**h, **more})
                self.st["seal"] = self.s.seal()
                self.st["items"]["p/x"]["state"] = "publishing" if cover == "docker" else "merged"
                self.tick()
                self.assertTrue(self.st["seen"]["p-prs"])
                self.st["items"]["p/x"].update(state="merged", waits="")
                self.st["hold"]["p"] = 0
                self.s.save(f, h)
                self.st["seal"] = self.s.seal()
                self.assertEqual([x for x in self.tick() if "waiting for you" in x], [])

    def test_a_computer_that_does_not_answer_holds_up_nobody_else(self):
        self.waiting(0)
        self.s.save(self.s.ROOT / "state.json", self.st)
        (self.s.ROOT / "measure.sh").write_text(f"touch '{self.d}/began'\nexec sleep 60\n")
        began = time.time()
        r = subprocess.Popen([sys.executable, "-B", str(test_swarm.SRC), "status"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(r.stdout.close)
        self.addCleanup(r.kill)
        while not (self.d / "began").exists() and r.poll() is None:
            time.sleep(0.02)
        with open(self.s.ROOT / "state.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the scheduler and the owner's other commands go on
        said = r.communicate(timeout=50)[0]
        self.assertLess(time.time() - began, 40)
        self.assertIn("New work may be on hold: this computer could not be measured in 5 seconds.", said)
        self.assertIn("The scheduler waits up to 120, so it may still go on", said)
        self.assertRegex(said, r"\n  ready +approved")

    def test_the_report_reads_all_files_under_the_lock(self):
        self.s.save(self.s.ROOT / "state.json", self.st)
        held = []

        def free():
            with open(self.s.ROOT / "state.lock", "w") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
            return True

        items = self.s.items
        self.s.items = lambda pr: held.append(("items", free())) or items(pr)
        self.s.probe = lambda t: held.append(("measure", free())) or self.m
        with contextlib.redirect_stdout(io.StringIO()):
            self.s.main(["status"])
        self.assertEqual(held[0], ("measure", True))
        self.assertEqual(set(held[1:]), {("items", False)})

    def test_a_computer_that_stays_too_small_is_told_in_the_chat(self):
        self.waiting(0)
        t = time.time()
        told = lambda h: [x for x in self.tick(now=t + h * 3600) if "Nothing has started" in x]  # noqa: E731
        for low, why in (({"cores": 2}, "2 processors"), ({"mem_free_gb": 5}, "5 GB of memory")):
            with self.subTest(why):
                self.st["seen"] = {}
                self.m = {**test_swarm.BIG, **low}
                self.assertEqual([told(h) for h in (0, 0.5, 0.9)], [[]] * 3)  # free memory goes up and down
                self.assertIn(why, "".join(told(1.1)))
                self.assertEqual([told(h) for h in (1.2, 5, 24)], [[]] * 3)
                self.assertEqual(len(told(26)), 1)  # once a day for as long as it lasts
                self.m = dict(test_swarm.BIG, cores=2, disk_free_gb=9)
                self.assertEqual(told(60), [])  # the disk has a message of its own
        self.assertEqual(self.state("ready"), "approved")

    def test_a_small_computer_is_no_news_while_something_runs_or_nothing_waits(self):
        self.waiting(0)
        self.item("x")
        t = time.time()
        self.m = {**test_swarm.BIG, "mem_free_gb": 5}
        told = lambda h: [x for x in self.tick(now=t + h * 3600) if "Nothing has started" in x]  # noqa: E731
        self.st["items"]["p/x"].update(state="preparing", pid=os.getpid(), started=int(t))
        self.s.still = lambda *a: True
        self.assertEqual([told(h) for h in (0, 0.5, 1.1)], [[]] * 3)
        self.st["items"]["p/x"]["state"] = self.st["items"]["p/ready"]["state"] = "merged"
        self.assertEqual([told(h) for h in (1.2, 2.5)], [[]] * 2)
        self.item("ready")
        self.assertEqual(told(2.6), [])  # the hour begins now
        self.m = dict(test_swarm.BIG, mem_free_gb=5)
        self.assertEqual(len(told(3.7)), 1)

    def test_the_report_and_the_scheduler_agree_whatever_holds_the_work(self):
        """Each reason alone and each pair. What must happen is written here, and not asked from the code."""
        self.waiting(1)
        f, items = self.s.home("p") / "harness.json", self.s.home("p") / "items"
        h, st = self.s.load(f, {}), self.st
        self.item("x")  # with files of its own, or one reason would hide behind another
        st["items"]["p/x"] = {"state": "merged"}
        self.item("late")
        st["items"]["p/late"]["state"] = "set aside"
        exam = []
        self.s.exam.running = lambda sw: bool(exam)
        settings = {
            "reviewer": {"code_review": True},
            "open": {"max_open_prs": 1},
            "open?": {"max_open_prs": "1"},
            "builders": {"max_builders": 0},
            "builders?": {"max_builders": None},
        }
        small = {
            "disk": {"disk_free_gb": 9},
            "memory": {"mem_free_gb": 5},
            "processors": {"cores": 2},
            "measure": {},
        }
        ready = {
            "files": {"area": ["app/open0/a"]},
            "blocker": {"blocked_by": ["late"]},
        }
        whys = ["paused", "docker", "exam", "broken", *settings, *small, *ready]
        plan = self.s.load(items / "ready.json", {})
        other = self.s.load(items / "open0.json", {})
        for some in itertools.chain([()], *(itertools.combinations(whys, n) for n in (1, 2))):
            with self.subTest(some):
                self.st = copy.deepcopy(st)
                pick = lambda d: {k: v for w in some for k, v in d.get(w, {}).items()}  # noqa: E731
                self.s.save(f, {**h, **pick(settings)})
                self.m = {**test_swarm.BIG, **pick(small)}
                self.s.probe = (lambda: json.loads("")) if "measure" in some else (lambda: self.m)
                self.s.save(items / "ready.json", {**plan, **pick(ready)})
                self.st["items"]["p/ready"]["hash"] = self.s.fingerprint({**plan, **pick(ready)})
                self.s.save(items / "open0.json", {**other, **({"area": None} if "broken" in some else {})})
                self.st["hold"] = {"p": time.time() + 3600} if "paused" in some else {}
                if "docker" in some:
                    self.st["items"]["p/x"] = {"state": "publishing", "waits": "docker"}
                exam[:] = ["exam"] if "exam" in some else []
                starts = "would start p/ready" in self.tick(dry=True)
                said = self.said()
                self.assertEqual(starts, not some, said)
                self.assertEqual(
                    "on hold" in said or bool(re.search(r"\n  ready +approved +waits", said)), bool(some), said
                )

    def test_all_reasons_are_named_together(self):
        self.waiting(5)
        self.st["hold"]["p"] = time.time() + 3600
        self.m = {**test_swarm.BIG, "disk_free_gb": 1}
        said = self.said()
        for why in ("only 1 GB of disk", "paused until", "5 pull requests are waiting"):
            self.assertIn(f"New work is on hold: {why}", said)

    def line(self, **e):
        self.st["items"]["p/x"].update(e)
        lines = self.said().splitlines()
        at = next(n for n, x in enumerate(lines) if x.startswith("  x "))
        self.assertEqual(len(lines), at + 1, lines)  # nothing spills onto a line of its own
        said = lines[at][35:]
        self.assertLessEqual(len(said), 110)
        return said

    def failed(self, tail, why="the gate failed", **r):
        """The line of an item whose second attempt ended with this output of a command."""
        self.item("x")
        self.st["items"]["p/x"].update(state="verifying", attempt=2, depth=1, sha="old", pid=0)
        self.s.save(self.s.ROOT / "jobs/p-x-verify.json", {"ok": False, "why": why, "tail": tail, "sha": "new", **r})
        self.tick()
        self.assertIn(self.state("x"), ("set aside", "parked"))
        return self.line()

    GATE = "two attempts failed. Last: the gate failed"

    def test_after_a_command_the_line_that_names_an_error_is_shown(self):
        self.assertEqual(
            self.failed("\n   a.test.ts (3 failed)   15ms\r\n"), f"{self.GATE} · a.test.ts (3 failed) 15ms"
        )
        # … in the place of · says that lines were left out
        self.assertEqual(self.failed("checking 3 files\n3 failed\nin 15 ms"), f"{self.GATE} … 3 failed in 15 ms")
        self.assertEqual(
            self.failed("", "setup failed (exit 1): fetching\n1 of 9\nerror: no network", infra=True),
            "setup failed (exit 1): fetching … error: no network",
        )

    def test_the_error_is_kept_however_late_it_comes(self):
        said = self.failed("compiling a file\n" * 100 + "TypeError: x\n" + "at b\n" * 200)
        self.assertTrue(said.startswith(f"{self.GATE} … TypeError: x at b"), said)
        self.assertLessEqual(len(self.st["items"]["p/x"]["why"]), 600)
        # what `swarm improve` compares is the start of the reason, as before
        row = json.loads((self.s.home("p") / "runs.jsonl").read_text().splitlines()[-1])
        self.assertTrue(row["why"].startswith(f"{self.GATE}\ncompiling a file\ncompiling"), row["why"])

    def test_a_failure_has_many_names(self):
        for bad in (
            "Killed",
            "sh: tool: command not found",
            "the job timed out",
            "connect ECONNREFUSED 127.0.0.1:1",
            "Segmentation fault (core dumped)",
            "not ok 2 - adds up",
            "test_total (__main__.A.test_total) ... FAIL",
            "process ended with exit code 1",
            "fatal: no such branch",
        ):
            with self.subTest(bad):
                self.assertEqual(self.failed(f"one\ntwo\n{bad}"), f"{self.GATE} … {bad}")

    def test_a_line_that_says_all_is_well_names_no_error(self):
        for fine in (
            "  ✓ src/errors.test.ts (4 tests) 9ms",
            "ok 1 - it fails without a name",
            "# Subtest: handles errors",
            "test_error_free (__main__.A.test_error_free) ... ok",
            "Traceback (most recent call last):",  # its last line says what happened
            "PASS src/error.test.ts",
            "compiling src/error-boundary.ts",
            "0 errors, 0 warnings",
            "12 passed, 0 failed, 0 assertions",
            "Failures: 0, Errors: 0",
            "fail-open is on",
        ):
            with self.subTest(fine):
                self.assertEqual(self.failed(f"{fine}\nTypeError: x"), f"{self.GATE} … TypeError: x")
        self.assertEqual(self.failed("0 warnings, 10 errors"), f"{self.GATE} · 0 warnings, 10 errors")

    def test_the_error_is_seen_after_a_long_first_line(self):
        said = self.failed("AssertionError: expected 3 to be 4", f"a check failed: npm {'--long ' * 99}")
        self.assertRegex(
            said, r"^two attempts failed\. Last: a check failed: npm .*… · AssertionError: expected 3 to be 4$"
        )
        said = self.failed(f"error: {'b ' * 90}", "a " * 90)
        self.assertRegex(said, r"^two attempts failed\. Last: a a .*… · error: b b .*…$")
        self.assertGreater(len(said), 100)  # no room is wasted

    def test_what_a_bot_says_stays_in_order(self):
        self.item("x")
        ask = "I need a decision.\nCommas or semicolons?\nI did not guess, because a wrong choice fails."
        self.assertEqual(
            self.line(state="parked", why=ask),
            "I need a decision. · Commas or semicolons? I did not guess, because a wrong choice fails.",
        )
        self.item("x")
        self.build()
        self.st["items"]["p/x"].update(attempt=2, depth=1)
        self.finish(self.last(), "blocked", "blocked", ask)
        self.tick()
        self.assertTrue(self.line().startswith("I need a decision. · Commas or semicolons? I did not"), self.line())

    def test_when_no_line_names_an_error_it_goes_on_with_what_follows(self):
        self.assertEqual(self.failed("Read it with:\n  tool checks 7"), f"{self.GATE} · Read it with: tool checks 7")
        self.assertEqual(self.failed(""), self.GATE)
        self.assertEqual(self.line(why="\nit said nothing\n"), "it said nothing")
        self.assertEqual(self.line(why="\x1b[0m\n\x1b[31mit is red\x1b[0m"), "it is red")

    def test_a_long_reason_shows_that_it_was_cut(self):
        self.item("x")
        self.assertTrue(self.line(why="word " * 100).endswith("word…"))
        self.assertEqual(self.line(why="a" * 110), "a" * 110)


class Beside(without_tests(test_swarm.Exam)):
    """An exam and real work would spoil each other. But work that is over must not stop exams for ever."""

    def setUp(self):
        super().setUp()
        self.cards_now = {}
        self.s.board_card = lambda b, c: self.cards_now.get((b, c))
        self.other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)

    def card(self, board, status):
        self.cards_now[board, "c1"] = {"status": status, "result": "", "error": "", "runs": []}

    def busy(self):
        return self.x.at_work(self.s, self.st)

    def off(self):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "enabled": False})

    def test_while_the_swarm_is_on_the_state_says_it(self):
        self.st["enabled"] = True
        self.assertFalse(self.busy())
        for state in self.s.ACTIVE:
            self.st["items"]["p/x"] = {"state": state, "card": "c1"}
            self.assertTrue(self.busy(), state)
        self.st["items"]["p/x"]["state"] = "pr"
        self.assertFalse(self.busy())

    def test_paused_or_off_the_board_says_it(self):
        for how in ("paused", "off"):
            self.st["enabled"] = how == "off"
            if how == "off":
                self.off()
            self.st["items"]["p/x"] = {"state": "building", "card": "c1"}
            for status, busy in (("running", True), ("ready", True), ("done", False), ("blocked", False)):
                self.card("b", status)
                self.assertEqual(self.busy(), busy, (how, status))
            self.cards_now.clear()
            self.assertFalse(self.busy())
            self.card("b", "scheduled")
            self.assertFalse(self.busy())  # held during a usage limit, so it cannot start

    def test_paused_a_step_that_still_runs_counts(self):
        self.st["enabled"] = False
        job = self.s.ROOT / "jobs/p-x-verify.json"
        self.s.save(job, {"running": True})
        self.st["items"]["p/x"] = {"state": "verifying", "pid": self.other.pid}
        self.assertTrue(self.busy())
        age(job, 3600)  # so that number belongs to another program now
        self.assertFalse(self.busy())
        self.s.save(job, {"ok": True})
        self.assertFalse(self.busy())

    def test_the_planner_and_the_officer_count_too(self):
        for on in (True, False):
            self.st["enabled"] = on
            for board, put in (
                ("b", lambda: self.st["plans"].update(p={"state": "running", "card": "c1"})),
                (
                    "swarm-security",
                    lambda: self.st.update(security={"audits": {"p": {"state": "running", "card": "c1"}}}),
                ),
                ("b", lambda: self.st.update(improve={"p": {"state": "asking", "card": "c1"}})),
            ):
                self.st.update(plans={}, security={"audits": {}}, improve={})
                put()
                self.card(board, "running")
                self.assertTrue(self.busy(), (on, board))
                self.card(board, "done")
                self.assertEqual(self.busy(), on, (on, board))

    def test_the_command_asks_it(self):
        self.st["enabled"] = False
        self.st["plans"]["p"] = {"state": "running", "card": "c1"}
        self.s.save(self.s.ROOT / "state.json", self.st)
        self.card("b", "running")
        self.x.run(self.s, "p", ["practice"], 0, 1, 0)
        self.assertEqual(self.x.rows(self.s, "p"), [])
        self.card("b", "done")
        self.x.run(self.s, "p", ["practice"], 0, 1, 0)
        self.assertEqual(len(self.x.rows(self.s, "p")), 1)

    def test_the_first_tasks_are_the_first_of_that_project(self):
        self.make("a0")
        f = self.s.ROOT / "evals/tasks/practice/a0/task.json"
        self.s.save(f, {**self.s.load(f, {}), "project": "other"})
        self.assertEqual([t["dir"].name for _, t, _ in self.x.todo(self.s, "p", ["practice"], 1, 1, ["v"])], ["t1"])

    def test_a_half_written_result_does_not_hide_the_others(self):
        f = self.s.home("p") / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('{"at": 1, "task": "t1"}\n[]\n{"at": 17')
        self.assertEqual(self.x.rows(self.s, "p"), [{"at": 1, "task": "t1"}])
        with open(f, "a") as out:
            out.write("\n")
        self.assertEqual(len(self.x.rows(self.s, "p")), 1)


class Retry(without_tests(test_swarm.Auto)):
    def test_the_owners_retry_keeps_the_request_and_the_counts(self):
        self.item("x")
        old = {"from": ["gh-5"], "reviews": 2, "review_fails": 1, "cards": ["t1"]}
        self.st["items"]["p/x"].update(state="set aside", depth=1, started=5, **old)
        self.st["seal"] = self.s.seal()
        self.s.save(self.s.ROOT / "state.json", self.st)
        self.s.owner_only = lambda: None
        self.s.main(["retry", "p", "x"])
        e = self.s.load(self.s.ROOT / "state.json", {})["items"]["p/x"]
        self.assertEqual({k: e.get(k) for k in old}, old)
        self.assertEqual((e["state"], e["round"], e.get("depth"), e.get("started")), ("approved", 2, None, None))


class Stuck(without_tests(test_swarm.Steady)):
    """One odd thing must not stop a project, let alone all of them."""

    SLOW_DOCKER = "Cannot connect to the Docker daemon at unix:///x. Is the docker daemon running?"

    def test_an_item_that_is_stopped_while_it_waits_for_docker_holds_nobody_up(self):
        for auto in (True, False):
            with self.subTest(auto):
                self.setUp()
                self.flag(
                    auto=auto, checks=[f"test -e {self.d}/up || {{ echo Is the docker daemon running?; exit 1; }}"]
                )
                self.docker = False
                self.built()
                [self.tick() for _ in range(4)]
                self.assertEqual(self.st["items"]["p/x"]["waits"], "docker")
                it = self.s.items("p")["x"]
                self.s.save(self.s.home("p") / "items/x.json", {**it, "goal": "another"})
                self.tick()
                self.start_docker()
                self.st["items"]["p/x"]["state"] = "set aside"
                self.item("y")
                [self.tick() for _ in range(3)]
                self.assertEqual(self.state("y"), "building")

    def test_when_the_computer_cannot_be_measured_nothing_new_starts_and_all_else_goes_on(self):
        self.built()
        self.item("y")
        self.s.probe = lambda: json.loads("")
        said = [x for _ in range(3) for x in self.tick()]
        self.assertEqual((self.state("x"), self.state("y")), ("pr", "approved"))
        self.assertEqual(len([x for x in said if "measure" in x]), 1)
        self.s.probe = lambda: self.m
        self.tick()
        self.assertEqual(self.state("y"), "building")

    def test_measuring_does_not_ask_docker(self):
        self.assertNotIn("docker", (test_swarm.SRC.parent / "measure.sh").read_text())

    def test_a_recheck_gets_the_packages_that_main_needs_now(self):
        (self.repo / ".gitignore").write_text(".worktrees\ninstalled\n")
        test_swarm.run("git", "commit", "-qam", "ignore", cwd=self.repo)
        test_swarm.run("git", "push", "-q", "origin", "main", cwd=self.repo)
        self.flag(auto=True, setup="cp app/a.txt installed", checks=["grep -q lib installed"])
        self.item("x", proof="test -f app/x/new.txt")
        [self.tick() for _ in range(2)]
        self.commit("x")
        self.finish(0)
        [self.tick() for _ in range(2)]
        self.assertEqual((self.state("x"), self.st["items"]["p/x"]["recheck"]), ("parked", True))
        (self.repo / "app/a.txt").write_text("lib\n")
        test_swarm.run("git", "commit", "-qam", "add lib", cwd=self.repo)
        test_swarm.run("git", "push", "-q", "origin", "main", cwd=self.repo)
        [self.tick(now=time.time() + 1900) for _ in range(2)]
        self.assertEqual(self.state("x"), "checking")

    def test_a_recheck_that_cannot_reach_github_is_tried_later(self):
        self.flag(auto=True)
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        test_swarm.run("git", "worktree", "remove", "--force", str(wt), cwd=self.repo)
        (self.d / "origin.git").rename(self.d / "gone")
        self.st["items"]["p/x"].update(state="parked", recheck=True, retry_at=1)
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["recheck"], e["glitches"]), ("parked", True, 1))
        self.assertGreater(e["retry_at"], time.time())

    def test_a_board_is_started_again_even_if_its_project_was_off_by_then(self):
        boards = {}
        self.s.board_switch = lambda p, a, r="": boards.__setitem__(p["board"], a)
        self.item("x")
        self.tick()
        self.finish(0, "ready", "rate_limited", "")
        self.tick()
        self.assertEqual(boards, {"b": "pause", "swarm-security": "pause"})
        self.flag(enabled=False)
        self.tick(now=time.time() + 99999)
        self.assertEqual(boards, {"b": "resume", "swarm-security": "resume"})

    def test_a_browser_check_that_needs_docker_waits_for_it(self):
        self.flag(auto=True, frontend={"paths": ["app/x"], "start": "docker compose up"})
        self.docker, real = False, self.s.sh
        self.s.sh = lambda cmd, cwd=None, timeout=120: (
            subprocess.CompletedProcess(cmd, 3, "SETUP: the app did not start.\n" + self.SLOW_DOCKER, "")
            if isinstance(cmd, str) and "UI_CHECK" in cmd and not self.docker
            else real(cmd, cwd, timeout)
        )
        self.built()
        [self.tick() for _ in range(4)]
        self.assertEqual((self.state("x"), self.st["items"]["p/x"].get("waits")), ("verifying", "docker"))
        self.assertNotIn("p/main-broken", self.st["triggers"])

    def test_a_repo_that_is_no_text_is_reported(self):
        found = {"x": {"goal": "g", "proof": "true", "area": ["a"], "blocked_by": [], "size": "S", "repo": ["one"]}}
        self.assertIn("repo must be", self.s.validate(found, {"repos": {"one": {}}})["x"])

    def test_frontend_settings_without_paths_are_added_to_what_code_finds(self):
        p = {**self.s.projects()["p"], "frontend": {"strict": True, "pages": ["/a"]}}
        f = self.s.frontend.resolve(self.s, p, ["app/a.css"])["frontend"]
        self.assertEqual((f["strict"], f["pages"], f["paths"]), (True, ["/a"], ["."]))
        self.assertIsNone(self.s.frontend.resolve(self.s, p, ["app/a.txt"]))


class Checks(without_tests(test_swarm.Proof)):
    def test_new_tests_with_a_line_in_the_readme_are_not_rejected(self):
        r = self.verify(self.TEST, ("app/README.md", "more\n"), proof="test -f app/b.test.txt")
        self.assertTrue(r["ok"], r["why"])
        self.assertTrue(any("real fault" in h for h in r["hints"]))

    def test_setup_runs_again_before_a_recheck(self):
        r = self.verify(self.CODE, self.TEST, setup="echo no network; exit 3", proof="grep -q new app/a.txt")
        self.assertTrue(r["ok"], r["why"])  # the builder's packages are there already
        self.s.save(self.s.ROOT / "jobs/p-x-prepare.json", {"ok": False})
        self.s.do_verify("p", "x")
        r = self.s.load(self.s.ROOT / "jobs/p-x-verify.json", {})
        self.assertIn("setup failed (exit 3): no network", r["why"])
        self.assertTrue(r["infra"])  # so the finished work is checked again later, and no bot is blamed


class Asked(without_tests(test_swarm.Auto)):
    def comment(self, body, at):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
        return {"author": {"login": "me"}, "body": body, "createdAt": at}

    RED = {"statusCheckRollup": [{"name": "unit", "status": "COMPLETED", "conclusion": "FAILURE"}]}

    def fix(self, text="fixed\n"):
        self.commit("x", text=text)
        self.finish(self.last())
        self.until("checking")

    def test_a_wish_written_while_another_is_built_is_heard(self):
        for first in ("comment", "red"):
            self.setUp()
            self.waiting()
            e, now = self.st["items"]["p/x"], time.time()
            e["opened"] = int(now - 3600)
            one = [self.comment("/swarm first wish", now - 600)] if first == "comment" else []
            self.view = {"comments": one} if one else self.RED
            self.poll()
            self.assertEqual(self.state("x"), "building")
            self.view = {"comments": [*one, self.comment("/swarm second wish", now - 300)]}
            self.fix()
            self.finish(self.last(), text="VERDICT: PASS")
            self.until("pr")
            self.poll()
            self.assertEqual(self.state("x"), "building", first)
            self.assertIn("second wish", self.cards[-1][1])
            self.assertNotIn("first wish", self.cards[-1][1])
            self.fix("again\n")
            self.finish(self.last(), text="VERDICT: PASS")
            self.until("pr")
            self.poll()
            self.assertEqual(self.state("x"), "pr")  # each wish is built once

    def test_a_glitch_in_a_round_of_fixes_is_tried_again(self):
        self.waiting()
        self.view = {"comments": [self.comment("/swarm the wish", time.time() + 60)]}
        self.view["headRefOid"] = self.st["items"]["p/x"]["head"]  # nothing new is pushed in a round that has a glitch
        self.poll()
        self.fix()
        self.finish(self.last(), text="hm")  # no verdict
        said, e = self.tick(), self.st["items"]["p/x"]
        self.assertEqual((said, e["state"], e["fixes"], e["glitches"]), ([], "pr", 0, 1))
        self.tick(now=time.time() + 1100)
        self.assertEqual(e["state"], "pr")  # not at once
        self.tick(now=time.time() + 1900)
        self.assertEqual(e["state"], "building")
        self.assertIn("the wish", self.cards[-1][1])
        self.finish(self.last())  # its commit is there already
        self.until("checking")
        self.finish(self.last(), text="VERDICT: PASS")
        self.until("pr")
        self.assertEqual(e["head"], test_swarm.run("git", "rev-parse", self.branch, cwd=self.repo).strip())

    def test_glitches_end_and_the_person_is_told_once(self):
        self.waiting()
        self.view, said = self.RED, []
        for n in range(8):
            said += self.poll()
            if self.state("x") == "building":
                self.finish(self.last(), "blocked", "gave_up", "", "boom")
                self.st["items"]["p/x"]["card"] = "gone"  # taken off the board, which is a glitch
                said += self.tick()
        self.assertEqual(len([x for x in said if "needs you" in x]), 1, said)
        self.assertEqual(self.state("x"), "pr")

    def test_after_a_new_plan_the_checker_gets_what_was_asked_and_not_what_a_bot_said(self):
        self.issue(5)
        self.tick()
        self.plan({"gh-5": {"items": ["x"]}}, x={})
        self.finish(self.last())
        for _ in range(2):
            self.until("building")
            self.commit("x", text=str(time.time()))
            self.finish(self.last())
            self.until("checking")
            self.finish(self.last(), text="VERDICT: FAIL secret opinion")
            self.tick()
        self.until("replanning")
        [self.tick() for _ in range(2)]
        self.assertEqual(self.cards[-1][2], "planner")
        self.plan({"retry-x": {"items": ["y"]}}, y={})
        self.finish(self.last())
        self.until("building", "y")
        e = self.st["items"]["p/y"]
        self.assertEqual((e["from"], e["asked"]), ("retry-x", "gh-5"))
        self.build("y", path="app/y/new.txt")
        self.assertIn("intake/gh-5.md", self.cards[-1][1])
        self.assertNotIn("retry-x", self.cards[-1][1])
        it, wt = self.s.items("p")["y"], self.repo
        card = lambda e: self.s.review.card(self.s, self.s.projects()["p"], "p", it, {"sha": "s", **e}, wt)  # noqa: E731
        self.assertIn("intake/gh-5.md", card(e))
        self.assertNotIn("original request", card({"from": "retry-x"}))  # an item the owner wrote had no request

    def test_every_security_note_needs_an_answer(self):
        self.ready()
        e = self.st["items"]["p/x"]
        for answers, state in ((1, "parked"), (3, "queued")):
            e.update(state="checking", security=["a", "b", "c"], second=True, card=f"t{self.last()}")
            self.db.execute("delete from task_runs")
            text = "VERDICT: PASS\n" + "- **SECURITY:** fine\n" * answers
            self.finish(self.last(), text=text)
            real, self.s.spawn = self.s.spawn, lambda *a: 0
            self.tick()
            self.s.spawn = real
            self.assertIn(self.state("x"), (state, "publishing" if state == "queued" else state))

    def test_the_card_says_that_there_are_more_notes_than_it_shows(self):
        self.ready()
        text = self.s.security_notes([f"note {n}" for n in range(15)])
        self.assertIn("note 11", text)
        self.assertNotIn("note 12", text)
        self.assertIn("3 more", text)

    def test_the_text_of_an_open_pull_request_is_brought_up_to_date(self):
        self.waiting()
        real, told = self.s.sh, {}

        def sh(cmd, cwd=None, timeout=120):
            if cmd[:3] == ["gh", "pr", "create"]:
                self.gh.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "a pull request already exists")
            if cmd[:3] == ["gh", "pr", "view"] and "url,body" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"url": "https://github.com/o/r/pull/7", "body": told["body"]}), ""
                )
            return real(cmd, cwd, timeout)

        self.s.sh = sh
        first = next(c for c in self.gh if c[1:3] == ["pr", "create"])
        for body, edits in ((first[first.index("--body") + 1].replace("\n", "\r\n"), 1), ("the owner's own words", 1)):
            told["body"] = body
            self.view = {"comments": [self.comment("/swarm more", time.time() + 60)]}
            self.st["items"]["p/x"].pop("heard", None)
            self.poll()
            self.fix(body[:9] + "\n")
            self.view = {}
            self.finish(self.last(), text="VERDICT: PASS\nthe second verdict")
            self.until("pr")
            done = [c for c in self.gh if c[1:3] == ["pr", "edit"]]
            self.assertEqual(len(done), edits)
        self.assertIn("the second verdict", done[0][-1])

    def test_a_planner_that_hands_over_the_way_hermes_says_is_done(self):
        self.issue(5)
        self.tick()
        self.plan({"gh-5": {"items": ["x"]}}, x={})
        self.finish(0, "blocked", "blocked", "review-required: planned 1 item")
        self.tick()
        self.assertIn("p/x", self.st["items"])

    def test_a_plan_that_is_held_during_a_limit_has_not_failed(self):
        self.issue(5)
        self.tick()
        self.db.execute("update tasks set status='scheduled' where id='t0'")
        self.st["held"] = {"t0": "b"}  # the limit is over, but Hermes has not taken the card back yet
        self.tick()
        self.assertEqual((self.st["plans"]["p"]["state"], len(self.cards)), ("running", 1))


class Unpaid(without_tests(test_swarm.Auto)):
    """GitHub starts no job when the account's payments failed or its spending limit is reached. The check then reads as
    failed, and nothing a bot writes can change that."""

    SAYS = (
        "The job was not started because recent account payments have failed or your spending limit needs to be "
        "increased. Please check the 'Billing & plans' section in your settings"
    )

    def setUp(self):
        super().setUp()
        self.notes, self.jobs, self.down, real = {}, {}, [], self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            m = cmd[:2] == ["gh", "api"] and re.fullmatch(
                r"repos/o/r/(check-runs|actions/jobs)/(\d+)(/annotations)?", cmd[2]
            )
            if not m:
                return real(cmd, cwd, timeout)
            self.gh.append(cmd)
            if m[2] not in self.notes or (self.down and self.down.pop(0) in (m[1], "both")):
                return subprocess.CompletedProcess(cmd, 1, "", "HTTP 502")
            out = self.notes[m[2]] if m[3] else {"id": int(m[2]), **self.jobs[m[2]]}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")

        self.s.sh = sh

    def red(self, name, job, notes=None, steps=(), **more):
        """A failed check. `notes` are what GitHub says about its job, or None if it cannot be asked."""
        if notes is not None:
            self.notes[str(job)] = [
                x if isinstance(x, dict) else {"annotation_level": "failure", "message": x} for x in notes
            ]
            self.jobs[str(job)] = {"steps": [{"name": x} for x in steps], **more}
        url = f"https://github.com/o/r/actions/runs/42/job/{job}"
        return {"name": name, "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": url}

    def comment(self, body):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
        return {"author": {"login": "me"}, "body": body, "createdAt": at}

    def told(self, said):
        return [x for x in said if x.startswith("💳")]  # the evening's summary may name it too

    def asked(self):
        return [c for c in self.gh if c[1] == "api"]

    def unreviewed(self, **more):
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, **more})
        self.st["seal"] = self.s.seal()

    def test_a_check_github_did_not_run_for_billing_calls_no_builder(self):
        self.waiting()
        cards = len(self.cards)
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS]), self.red("lint", 2, [self.SAYS])]}
        said, e = self.poll(), self.st["items"]["p/x"]
        self.assertEqual((self.state("x"), len(self.cards), e.get("fixes", 0)), ("pr", cards, 0))
        self.assertEqual(len(self.told(said)), 1, said)
        for part in ("unit", "lint", "Billing & plans", e["url"]):
            self.assertIn(part, self.told(said)[0])
        asked = len(self.gh)
        self.assertEqual(self.told(self.poll()), [])  # said once, and not every ten minutes
        self.assertEqual(
            [c for c in self.gh[asked:] if c[1] == "api"], []
        )  # nor is GitHub asked about the same job again
        self.assertEqual((self.state("x"), len(self.cards), e.get("fixes", 0)), ("pr", cards, 0))
        e["polled"] = 0
        said = self.tick(now=time.time() + 90000)
        self.assertEqual(len(self.told(said)), 1, said)  # and again a day later, if it still holds
        self.assertEqual((self.state("x"), len(self.cards)), ("pr", cards))

    def test_it_holds_at_any_hour(self):
        """In the evening the day's summary is sent with the same tick."""
        for hour in (9, 19):
            self.setUp()
            self.waiting()
            self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
            at = time.mktime((*time.localtime()[:3], hour, 30, 0, 0, 0, -1))
            self.st["items"]["p/x"]["polled"] = 0
            self.assertEqual(len(self.told(self.tick(now=at))), 1, hour)

    def test_a_real_failure_next_to_it_is_still_fixed(self):
        self.waiting()
        self.view = {
            "statusCheckRollup": [
                self.red("unit", 1, [self.SAYS]),
                self.red("lint", 2, ["E501 line too long"], ["Run ruff"]),
            ]
        }
        self.poll()
        self.assertEqual(self.state("x"), "building")
        why = self.cards[-1][1]
        self.assertIn("checks failed on GitHub: lint", why)
        self.assertNotIn("unit", why.split("checks failed on GitHub:")[1].splitlines()[0])

    def test_what_the_owner_asks_for_is_still_built(self):
        self.waiting()
        self.view = {
            "statusCheckRollup": [self.red("unit", 1, [self.SAYS])],
            "comments": [self.comment("/swarm use the other date format")],
        }
        self.poll()
        self.assertEqual(self.state("x"), "building")
        self.assertIn("use the other date format", self.cards[-1][1])

    def test_only_a_job_that_never_started_counts(self):
        """A job that ran can write any note it likes, so its word is not taken."""
        for notes, steps in (([self.SAYS], ["Run tests"]), (["assert 1 == 2"], [])):
            self.setUp()
            self.waiting()
            self.view = {"statusCheckRollup": [self.red("unit", 1, notes, steps)]}
            self.poll()
            self.assertEqual(self.state("x"), "building", (notes, steps))  # as before: a builder gets it

    def test_only_githubs_own_sentence_counts(self):
        """GitHub also writes notes on jobs it could not start, and some repeat words from the workflow file."""
        quoted = "Error when evaluating 'timeout-minutes'. Unexpected value 'recent account payments have failed'"
        for notes, want in (
            ([quoted], "building"),
            ([f"Unexpected value '{self.SAYS}'"], "building"),
            ([{"message": None, "title": self.SAYS}], "pr"),  # nobody has seen a real one, so both fields are read
            ([{"message": {"odd": 1}}, {"message": 7, "title": ["x"]}, "  " + self.SAYS.upper()], "pr"),
            ([{"message": {"odd": 1}}], "building"),  # and a note that is no text stops nothing
        ):
            self.setUp()
            self.waiting()
            self.view = {"statusCheckRollup": [self.red("unit", 1, notes)]}
            self.poll()
            self.assertEqual(self.state("x"), want, notes)

    def test_what_no_step_means(self):
        """A job that ran has at least the step that sets it up. No list at all is no step too."""
        for job, want in (
            ({"steps": None}, "pr"),
            ({"steps": []}, "pr"),
            ("gone", "pr"),
            ({"steps": [{"name": "Set up job"}]}, "building"),
        ):
            self.setUp()
            self.waiting()
            self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
            self.jobs["1"] = {} if job == "gone" else job
            self.poll()
            self.assertEqual(self.state("x"), want, job)

    def test_a_check_from_another_service_or_another_repo_is_a_real_failure(self):
        """A service names its own address for a check, so it could point at an unpaid job somewhere else."""
        for url in ("https://example.com/1", "https://github.com/someone/else/actions/runs/42/job/1"):
            self.setUp()
            self.red("unit", 1, [self.SAYS])
            self.waiting()
            self.view = {
                "statusCheckRollup": [
                    {"name": "scan", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": url}
                ]
            }
            self.poll()
            self.assertEqual(self.state("x"), "building", url)
            self.assertEqual(self.asked(), [])

    def test_when_github_does_not_answer_nobody_is_called_yet(self):
        """One request that fails must not bring a builder to a check that nothing can fix."""
        for down in (["both", "both"], ["check-runs"], ["none", "actions/jobs"]):
            self.setUp()
            self.waiting()
            cards, e = len(self.cards), self.st["items"]["p/x"]
            self.view, self.down = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}, list(down)
            said = self.poll()
            self.assertEqual(
                (self.state("x"), len(self.cards), e.get("fixes", 0), self.told(said)), ("pr", cards, 0, []), down
            )
            self.assertEqual(e.get("ci_unexplained"), 1, down)
            said = self.poll()  # now GitHub answers
            self.assertNotIn("ci_unexplained", e)  # the count starts anew
            self.assertEqual((self.state("x"), len(self.cards), len(self.told(said))), ("pr", cards, 1), down)

    def test_a_check_github_never_explains_goes_to_a_builder_as_before(self):
        """A token that may not read checks must not stop real failures from being fixed."""
        self.waiting()
        cards = len(self.cards)
        self.view = {"statusCheckRollup": [self.red("unit", 1)]}  # every question fails
        for _ in range(2):
            self.poll()
            self.assertEqual((self.state("x"), len(self.cards)), ("pr", cards))
        self.poll()
        self.assertEqual(self.state("x"), "building")
        self.assertIn("checks failed on GitHub: unit", self.cards[-1][1])

    def test_a_real_failure_is_fixed_at_once_also_when_another_check_is_not_explained(self):
        self.waiting()
        self.view = {"statusCheckRollup": [self.red("unit", 1), self.red("lint", 2, ["E501"], ["Run ruff"])]}
        self.poll()
        self.assertEqual(self.state("x"), "building")
        self.assertIn("checks failed on GitHub: lint\n", self.cards[-1][1])

    def test_github_is_asked_once_about_a_real_failure_too(self):
        self.waiting()
        self.st["items"]["p/x"]["fixes"] = self.s.MAX_FIXES + 1  # left to the owner, and still looked at
        self.view = {"statusCheckRollup": [self.red("lint", 2, ["E501"], ["Run ruff"])]}
        self.poll()
        self.assertEqual(len(self.asked()), 2)
        self.poll()
        self.assertEqual(len(self.asked()), 2)

    def test_two_pull_requests_of_one_project_are_one_message(self):
        self.waiting()
        e = self.st["items"]["p/x"]
        self.st["items"]["p/y"] = {**e, "url": "https://github.com/o/r/pull/8"}
        self.s.save(self.s.home("p") / "items/y.json", self.s.load(self.s.home("p") / "items/x.json", {}))
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        for k in ("p/x", "p/y"):
            self.st["items"][k]["polled"] = 0
        self.assertEqual(len(self.told(self.tick())), 1)

    def merging(self, **settings):
        """A project where code merges, with work that the checker has just passed."""
        self.unreviewed(**settings)
        self.ready()
        self.finish(self.last(), text="VERDICT: PASS")
        return len(self.cards)

    def test_the_swarm_does_not_merge_past_checks_that_never_ran(self):
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        cards, said = self.merging(), []
        for _ in range(4):
            said += self.tick()
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))
        self.assertEqual(len(self.cards), cards)  # no second attempt for a builder: its work was not at fault
        self.assertEqual(len(self.told(said)), 1, said)
        for part in ("unit", "Billing & plans", "https://github.com/o/r/pull/7", "merge it once"):
            self.assertIn(part, self.told(said)[0])
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["attempt"]), ("pr", 1))  # it waits. It is not given up
        self.assertEqual((self.st["bad"].get("p", 0), self.st["hold"].get("p", 0)), (0, 0))  # and it is no failed item

    def test_it_merges_once_the_checks_have_run(self):
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        cards = self.merging()
        self.until("pr")
        self.poll()
        self.assertEqual(self.state("x"), "pr")
        for view in (
            [],
            [{"name": "unit", "status": "IN_PROGRESS"}],
        ):  # no checks at all prove nothing. Then they run again
            self.view = {"statusCheckRollup": view}
            self.poll()
            self.assertEqual(self.state("x"), "pr", view)
        self.view = {"statusCheckRollup": [{"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
        self.poll()
        self.until("merged")
        self.assertEqual(len(self.cards), cards)  # with no bot
        self.assertTrue(any(c[1:3] == ["pr", "merge"] for c in self.gh))
        self.assertIn("opened: 1", self.s.score("p"))  # and it is counted as one pull request

    def test_it_is_left_to_the_owner_if_they_ask_for_a_review_meanwhile(self):
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        self.merging()
        self.until("pr")
        self.unreviewed(review=True)
        self.view = {"statusCheckRollup": [{"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
        for _ in range(3):
            self.poll()
        self.assertEqual(self.state("x"), "pr")
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))

    def test_an_answer_nobody_can_read_is_a_failure_like_any_other(self):
        """As before: only GitHub's own word that a job never started keeps a builder away."""
        for notes, job in (
            ("", ""),
            ("{}", "{}"),
            ("[]", "[]"),
            (json.dumps([{"message": self.SAYS}]), '{"id": 2, "steps": []}'),
        ):
            self.setUp()
            self.waiting()
            real = self.s.sh
            self.s.sh = lambda cmd, cwd=None, timeout=120, real=real, notes=notes, job=job: (
                subprocess.CompletedProcess(cmd, 0, notes if cmd[2].endswith("annotations") else job, "")
                if cmd[:2] == ["gh", "api"]
                else real(cmd, cwd, timeout)
            )
            self.view = {"statusCheckRollup": [self.red("unit", 1)]}
            self.poll()
            self.assertEqual(self.state("x"), "building", (notes, job))

    def test_a_fix_that_failed_while_it_waited_is_never_merged_by_code(self):
        """The owner asked for a change, the checker failed it twice, and those commits are still in the worktree."""
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        self.merging()
        self.until("pr")
        e = self.st["items"]["p/x"]
        self.view = {"headRefOid": e["head"], "comments": [self.comment("/swarm use the other date format")]}
        self.poll()
        for n in range(2):
            self.until("building")
            self.commit("x", text=f"wrong {n}\n")
            self.finish(self.last())
            self.until("checking")
            self.finish(self.last(), text="VERDICT: FAIL\nstill wrong")
            self.tick()
        self.assertEqual(self.state("x"), "pr")
        green = {"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS"}
        self.view = {"headRefOid": e["head"], "statusCheckRollup": [green]}
        for _ in range(4):
            self.poll()
        self.assertEqual(self.state("x"), "pr")
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))

    def test_a_pull_request_that_waits_for_a_person_is_never_merged_by_green_checks(self):
        self.waiting()
        self.view = {"statusCheckRollup": [{"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
        for _ in range(3):
            self.poll()
        self.assertEqual(self.state("x"), "pr")
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))

    def test_a_running_check_is_waited_for_before_anything_is_said(self):
        slow = {"name": "slow", "status": "IN_PROGRESS"}
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS]), slow]}
        naps = []

        done = {**slow, "status": "COMPLETED", "conclusion": "FAILURE"}
        real = self.s.steps.time.sleep

        def nap(n):
            naps.append(n)
            if n != 30:
                return real(n)
            self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS]), done]}

        self.addCleanup(setattr, self.s.steps.time, "sleep", real)
        self.s.steps.time.sleep = nap
        self.merging()
        self.until("building")  # the slow one really failed, and that is what the builder hears
        self.assertIn(30, naps)
        self.assertIn("checks failed on GitHub: slow", self.cards[-1][1])

    def test_one_request_that_fails_costs_no_attempt_at_the_merge(self):
        self.view, self.down = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}, ["both", "both"]
        cards = self.merging()
        self.until("pr")
        e = self.st["items"]["p/x"]
        self.assertEqual((len(self.cards), e["attempt"], e.get("unrun")), (cards, 1, True))

    def test_the_owner_can_have_it_merge_without_them(self):
        self.view = {"statusCheckRollup": [self.red("unit", 1, [self.SAYS])]}
        self.merging(ignore_unpaid_checks=True)
        self.until("merged")

    def test_that_setting_never_hides_a_real_failure(self):
        self.view = {
            "statusCheckRollup": [self.red("unit", 1, [self.SAYS]), self.red("lint", 2, ["E501"], ["Run ruff"])]
        }
        self.merging(ignore_unpaid_checks=True)
        self.until("building")
        self.assertIn("lint", self.cards[-1][1])
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))

    def test_that_setting_never_merges_past_a_check_nobody_could_ask_about(self):
        self.view = {"statusCheckRollup": [self.red("unit", 1)]}
        self.merging(ignore_unpaid_checks=True)
        self.until("building")
        self.assertFalse(any(c[1:3] == ["pr", "merge"] for c in self.gh))


class Upgrades(without_tests(test_swarm.Local)):
    def up(self, **k):
        with unittest.mock.patch("builtins.input", return_value="y"):
            self.s.upgrade.upgrade(self.s, self.st, **k)

    def test_going_back_leaves_the_owners_exams_and_can_be_undone(self):
        self.ship()
        mine = self.s.ROOT / "evals/tasks/practice/mine/task.json"
        mine.parent.mkdir(parents=True)
        mine.write_text("old")
        self.up()
        mine.write_text("new")
        self.up(back=True)
        self.assertEqual(mine.read_text(), "new")
        self.assertEqual((self.s.ROOT / "swarm.py").read_text(), "OLD = 1\n")
        self.up()
        self.assertEqual((self.s.ROOT / "swarm.py").read_text(), "NEW = 1\n")

    def test_no_upgrade_during_an_exam(self):
        self.ship()
        (self.s.ROOT / "jobs").mkdir(exist_ok=True)
        (self.s.ROOT / "jobs/exam.pid").write_text(str(os.getppid()))
        for back in (False, True):
            with self.assertRaises(SystemExit) as x:
                self.up(back=back)
            self.assertIn("exam", str(x.exception))
        self.assertEqual((self.s.ROOT / "swarm.py").read_text(), "OLD = 1\n")

    def test_it_names_the_bots_with_another_tool_list(self):
        (self.repo / "install.py").write_text('TOOLS = {\n    "planner": "file, web",\n    "builder": "file",\n}\n')
        self.ship()
        for b, tools in (("planner", "file, web"), ("builder", "file, computer_use"), ("mine", "x")):
            d = self.d / "profiles" / b
            d.mkdir(parents=True)
            (d / ".ticket-swarm").touch()
            (d / "config.yaml").write_text(f"platform_toolsets:\n  cli: [{tools}]\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.up()
        self.assertRegex(out.getvalue(), r"tools.*: builder\.")


class Audits(without_tests(test_swarm.Officer)):
    def test_the_checkout_goes_also_when_the_project_is_only_audited(self):
        self.audit()
        wt = self.repo / ".worktrees/swarm-security"
        self.assertTrue(wt.exists())
        self.report()
        self.finish(0)
        self.tick()
        self.assertTrue(self.s.cleanup.due(self.s, self.st, time.time()))
        self.s.cleanup.sweep(self.s, self.st)
        self.assertFalse(wt.exists())


if __name__ == "__main__":
    unittest.main()
