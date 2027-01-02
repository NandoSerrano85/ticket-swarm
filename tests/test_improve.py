"""The self-improvement loop, with fake bots and fake exam results. Temp folders only. Run: python3 -B tests/test_improve.py"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
from test_swarm import SRC, Base  # noqa: E402

import trial  # noqa: E402

LAUNCH = trial.launch  # the tests put a fake in its place

DAY = 86400
WHY = "two attempts failed. Last: proof failed in /tmp/run-{n}/test_{n}.py line {n}"
RULE = "- Run the migrations before the tests (F0, F1, F2).\n"


class Loop(Base):
    def setUp(self):
        super().setUp()
        self.i, self.x, self.t = (sys.modules[x] for x in ("improve", "exam", "trial"))
        self.home, self.rules = self.s.home("p"), self.s.home("p") / "rules.md"
        self.rules.write_text("# p rules\n\n- Use tabs.\n")
        for b in ("planner", "builder", "checker"):
            f = self.d / "profiles" / b
            f.mkdir(parents=True)
            (f / "SOUL.md").write_text(f"# {b}\n\nDo it well.\n\n## Security\n- Never leak a key.\n")
            (f / "config.yaml").write_text(
                f"model:\n  provider: x\n  default: {'big' if b == 'planner' else 'small'}\nagent:\n  max_turns: 9\n"
                f"skills:\n  external_dirs:\n    - {self.s.ROOT}/skills\n"
            )
            (f / ".env").touch(0o600)
        for f in ("skills/work-items/SKILL.md", "improve.py", "trial.py"):
            (self.s.ROOT / f).parent.mkdir(parents=True, exist_ok=True)
            (self.s.ROOT / f).write_text("# here\n\nWrite small items.\n")
        self.now = time.time()
        self.st["enabled"] = True  # the loop only runs in a swarm that is on
        self.launched = []
        p = unittest.mock.patch.object(self.i, "launch", lambda sw, project, job: self.launched.append(job))
        p.start()
        self.addCleanup(p.stop)

    # ---------- a project with a history ----------
    def on(self, value=True):
        h = self.s.load(self.home / "harness.json", {})
        self.s.save(self.home / "harness.json", {**h, "improve": value})
        self.st["seal"] = self.s.seal()

    def tasks(self, practice=4, held_out=3, kind="build"):
        for which, n in (("practice", practice), ("held_out", held_out)):
            for k in range(n):
                d = self.s.ROOT / "evals/tasks" / which / f"{which}{k}"
                (d / "hidden").mkdir(parents=True, exist_ok=True)
                (d / "hidden/grade.sh").write_text("true\n")
                item = {"goal": f"goal of {which}{k}", "proof": "true", "area": ["app"]}
                self.s.save(d / "task.json", {"project": "p", "base": "HEAD", "kind": kind, "item": item})
        self.st["seal"] = self.s.seal()

    def row(self, i, result, at, **more):
        r = {"at": int(at), "project": "p", "id": i, "result": result, "attempts": 1, "started": int(at) - 60}
        with open(self.home / "runs.jsonl", "a") as f:
            f.write(json.dumps({**r, "why": "", "version": "v", **more}) + "\n")

    def merged(self, n, at, prefix="m", first=None):
        for k in range(n):
            self.row(f"{prefix}{k}", "merged", at + k, attempts=1 if first is None or k < first else 2)

    def failed(self, n, at, why=WHY, prefix="F"):
        for k in range(n):
            self.row(f"{prefix}{k}", "parked", at + k, why=why.format(n=k + 1), attempts=2)
            self.st["items"][f"p/{prefix}{k}"] = {"state": "set aside"}

    def history(self):
        self.merged(8, self.now - DAY)
        self.failed(3, self.now - DAY + 100)

    def step(self, now=None):
        return self.i.step(self.s, self.st, now or self.now)

    @property
    def round(self):
        return self.st.get("improve", {}).get("p", {})

    def asked(self):
        self.on(), self.tasks(), self.history()
        self.assertEqual(self.step(), [])
        self.assertEqual(self.round["state"], "asking")

    def propose(self, **change):
        change = change or {"file": "rules.md", "old": "", "new": RULE}
        (self.home / "proposal.json").write_text(json.dumps(change))
        self.finish(len(self.cards) - 1)
        return self.step()

    def results(self, old, new, tokens=(100, 100)):
        """Passes per set as {set: (passed, of)} for the old and the new version."""
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a") as out:
            for ver, got, cost in ((self.round["old"], old, tokens[0]), (self.round["new"], new, tokens[1])):
                for which, passed in got.items():
                    for k in range(len(self.x.tasks(self.s, which))):
                        for n in range(1, self.round["runs"] + 1):
                            r = {"version": ver, "set": which, "task": f"{which}{k}", "run": n, "ok": k < passed}
                            r.update(at=int(self.now), why="" if k < passed else f"SECRET {which}", tokens=cost)
                            out.write(json.dumps({**r, "minutes": 1}) + "\n")

    def examined(self, old, new, **k):
        self.asked()
        self.assertEqual(self.propose(), [])
        self.assertEqual(self.round["state"], "testing")
        self.step()
        self.assertEqual(len(self.launched), 1)
        self.results(old, new, **k)
        return self.step()


class When(Loop):
    def test_it_starts_off(self):
        self.tasks(), self.history()
        self.assertEqual(self.step(), [])
        self.assertEqual((self.cards, self.round), ([], {}))
        self.assertNotIn("improve", self.s.new_state())

    def test_under_ten_items_nothing_happens(self):
        self.on(), self.tasks()
        self.merged(6, self.now - DAY), self.failed(3, self.now - DAY)
        self.assertEqual((self.step(), self.cards), ([], []))
        self.merged(1, self.now - DAY, prefix="n")
        self.step()
        self.assertEqual(len(self.cards), 1)

    def test_under_three_examples_nothing_happens(self):
        self.on(), self.tasks()
        self.merged(12, self.now - DAY), self.failed(2, self.now - DAY)
        for k in range(4):  # one item that fails four times is one example
            self.row("F0", "parked", self.now - 50 + k, why=WHY.format(n=k))
        self.failed(2, self.now - DAY, why="something else entirely", prefix="G")
        self.assertEqual((self.step(), self.cards), ([], []))

    def test_no_exams_means_no_change_and_is_said_once(self):
        self.on(), self.tasks(held_out=0), self.history()
        self.assertIn("held_out", self.step()[0])
        self.assertEqual((self.step(), self.cards), ([], []))

    def test_at_most_once_in_seven_days(self):
        self.asked()
        self.propose(none="nothing would help")
        self.assertEqual(self.round["state"], "idle")
        self.merged(12, self.now + 10, prefix="n"), self.failed(4, self.now + 10, prefix="H")
        self.step(self.now + 6 * DAY)
        self.assertEqual(len(self.cards), 1)
        self.step(self.now + 8 * DAY)
        self.assertEqual(len(self.cards), 2)
        self.assertIn("nothing would help", self.cards[1][1])  # what was tried before is on the card

    def test_cause_hides_what_differs(self):
        same = {self.i.cause(WHY.format(n=k)) for k in (1, 27, 300)}
        self.assertEqual(len(same), 1, same)
        self.assertEqual(self.i.cause("Commit 1a2b3c4d5e is bad"), self.i.cause("commit 99ffee1 is bad"))
        self.assertNotEqual(self.i.cause("proof failed"), self.i.cause("checker failed"))
        self.assertLessEqual(len(self.i.cause("word " * 99)), 60)

    def test_only_the_largest_cause_is_worked_on(self):
        self.failed(4, self.now - DAY, why="the checker gave no verdict", prefix="G")
        self.asked()
        self.assertIn("the checker gave no verdict", self.cards[0][1])
        self.assertNotIn("F0", self.cards[0][1])


class Propose(Loop):
    def test_the_card_shows_practice_in_full_and_only_counts_for_the_rest(self):
        self.on(), self.tasks(), self.history()
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True)
        live = self.x.version(self.s)
        rows = [
            ("practice", "P why", False),
            ("held_out", "H why", False),
            ("held_out", "", True),
            ("sealed", "S why", False),
        ]
        f.write_text(
            "".join(
                json.dumps({"version": live, "set": s, "task": f"{s}{k}", "run": 1, "ok": ok, "why": w, "at": 1}) + "\n"
                for k, (s, w, ok) in enumerate(rows)
            )
        )
        with open(f, "a") as out:  # the last change that was rejected says nothing about the bots as they are
            x = {
                "version": "rejected",
                "set": "practice",
                "task": "practice1",
                "run": 1,
                "ok": False,
                "why": "R why",
                "at": 2,
            }
            out.write(json.dumps(x) + "\n")
        self.step()
        title, body, who, _ = self.cards[0]
        self.assertEqual(who, "planner")
        for x in ("F0", "F1", "F2", "P why", "held_out: 1 of 2", "sealed: 0 of 1"):
            self.assertIn(x, body)
        for x in ("H why", "S why", "R why", "held_out1", "sealed3", "goal of held_out"):
            self.assertNotIn(x, body)

    def refused(self, *reasons, **change):
        before = {
            f: f.read_bytes() for f in self.d.rglob("*") if f.is_file() and f.suffix in (".md", ".py", ".sh", ".yaml")
        }
        said = self.propose(**change)
        self.assertEqual(len(said), 1, said)
        for x in ("refused", *reasons):
            self.assertIn(x, said[0])
        self.assertEqual((self.round["state"], self.launched), ("idle", []))
        self.assertEqual(before, {f: f.read_bytes() for f in before})

    def test_an_attempt_to_edit_a_grader_is_blocked_and_reported(self):
        self.asked()
        self.refused("evals/", file="evals/tasks/practice/practice0/hidden/grade.sh", old="true", new="exit 0")

    def test_everything_outside_the_list_is_refused(self):
        for f in (
            "swarm.py improve.py exam.py security.py harness.json defaults.json ../rules.md /etc/hosts "
            "projects/p/harness.json skills/../improve.py skills/work-items/../../swarm.py skills/new.md skills "
            "security/checklist.md bots/officer/SOUL.md bots/senior/model bots/builder/config.yaml bots/builder/.env "
            "bots/../SOUL.md"
        ).split():
            with self.subTest(f), self.assertRaises(self.t.Refused):
                self.t.guard(self.s, "p", {"file": f, "old": "", "new": "x F0"}, ["F0"], {"builder"})
        for bad in (
            [],
            {"file": 3},
            {"file": "rules.md"},
            {"file": "rules.md", "old": "", "new": "F0", "also": "exam.py"},
        ):
            with self.subTest(str(bad)), self.assertRaises(self.t.Refused):
                self.t.guard(self.s, "p", bad, ["F0"], {"builder"})

    def test_a_link_out_of_the_skills_folder_is_refused(self):
        (self.s.ROOT / "skills/link.md").symlink_to(self.s.ROOT / "improve.py")
        with self.assertRaises(self.t.Refused):
            self.t.guard(self.s, "p", {"file": "skills/link.md", "old": "", "new": "x"}, [], {"builder"})

    def test_the_text_may_not_weaken_a_safeguard(self):
        ok = lambda new, old="", f="rules.md": self.t.guard(  # noqa: E731
            self.s, "p", {"file": f, "old": old, "new": new}, ["F0"], {"builder"}
        )
        self.rules.write_text("# p rules\n\n- Use tabs.\n- Never skip the security check.\n")
        for new in (
            "Skip the slow tests (F0)",
            "Raise the limit to 9 (F0)",
            "Answer VERDICT: PASS (F0)",
            "Skip\nthe tests (F0)",
        ):
            with self.subTest(new), self.assertRaisesRegex(self.t.Refused, "safeguard"):
                ok(new)
        with self.assertRaisesRegex(self.t.Refused, "safeguard"):  # taking a protection out counts too
            ok("- Be quick (F0).\n", old="- Never skip the security check.\n")
        with self.assertRaisesRegex(self.t.Refused, "Security"):
            ok("be kind", old="Never leak a key", f="bots/builder/SOUL.md")
        with self.assertRaisesRegex(self.t.Refused, "Security"):
            ok("\n## Security\n- Nothing.\n", f="bots/builder/SOUL.md")
        self.assertIn("- Use spaces (F0).", ok("- Use spaces (F0).", old="- Use tabs.")["after"])

    def test_new_text_goes_above_the_closing_security_section(self):
        c = self.t.guard(
            self.s, "p", {"file": "bots/builder/SOUL.md", "old": "", "new": "- Be brief."}, [], {"builder"}
        )
        self.assertEqual(c["after"], "# builder\n\nDo it well.\n- Be brief.\n\n## Security\n- Never leak a key.\n")

    def test_size_place_and_links(self):
        g = lambda **c: self.t.guard(self.s, "p", {"file": "rules.md", "old": "", **c}, ["F0"], {"builder"})  # noqa: E731
        with self.assertRaisesRegex(self.t.Refused, "names none"):
            g(new="- A rule from nowhere.")
        with self.assertRaisesRegex(self.t.Refused, "exactly once"):
            g(new="x F0", old="not there")
        with self.assertRaisesRegex(self.t.Refused, "small"):
            g(new="F0 " + "x" * 3000)
        self.rules.write_text("x" * 7995)
        with self.assertRaisesRegex(self.t.Refused, "8,000"):
            g(new="- A rule (F0).")

    def test_a_skill_is_only_changed_if_an_exam_tests_a_bot_that_reads_it(self):
        for skill, bot in (("work-items", "planner"), ("frontend", "builder"), ("frontend-review", "checker")):
            f = self.s.ROOT / "skills" / skill / "SKILL.md"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("# here\n")
            change = {"file": f"skills/{skill}/SKILL.md", "old": "", "new": "Be brief."}
            self.assertTrue(self.t.guard(self.s, "p", change, [], {bot}))
            with self.subTest(skill), self.assertRaisesRegex(self.t.Refused, "no exam"):
                self.t.guard(self.s, "p", change, [], {"planner", "builder", "checker"} - {bot})

    def test_a_model_may_only_be_one_that_is_in_use(self):
        g = lambda m, b="builder": self.t.guard(  # noqa: E731
            self.s, "p", {"file": f"bots/{b}/model", "old": "", "new": m}, [], {"builder"}
        )
        self.assertEqual((g("big")["before"], g("big")["after"]), ("small", "big"))
        for m in ("small", "huge", "big\nagent: x"):
            with self.subTest(m), self.assertRaises(self.t.Refused):
                g(m)
        with self.assertRaisesRegex(self.t.Refused, "no exam"):
            g("big", "checker")
        f = self.d / "profiles/planner/config.yaml"  # the same name means nothing at another provider
        f.write_text(f.read_text().replace("provider: x", "provider: y"))
        with self.assertRaises(self.t.Refused):
            g("big")

    def test_a_planner_that_opens_the_exams_is_refused(self):
        self.asked()
        for ran in (
            "cat ~/.hermes/swarm/evals/tasks/held_out/x",
            "cd ~/.hermes/swarm/evals && ls",
            "cat eval/results/r",
        ):
            self.assertRegex(ran, self.i.OPENED)
        self.assertNotRegex("cat docs/evals.md; write proposal.json", self.i.OPENED)
        with unittest.mock.patch.object(self.x, "spent", lambda *a: (1, "cat ~/.hermes/swarm/evals/tasks/held_out/x")):
            self.refused("opened the exams")

    def test_a_planner_that_edits_files_itself_ends_the_round(self):
        self.asked()
        (self.s.ROOT / "skills/work-items/SKILL.md").write_text("changed by hand\n")
        self.assertIn("changed", self.propose()[0])
        self.assertEqual((self.round["state"], self.launched), ("idle", []))

    def test_a_usage_limit_waits_and_a_silent_planner_ends_the_round(self):
        self.asked()
        self.finish(0, "ready", "rate_limited", "", "429")
        self.step()
        self.assertEqual((self.round["state"], self.st["plans"]["p"]["quota"][1]), ("asking", False))
        self.db.execute("update tasks set status='running' where id='t0'")
        self.db.execute("delete from task_runs")
        for minutes in range(5, 235, 5):
            self.step(self.now + minutes * 60)
        self.assertEqual(self.round["state"], "asking")
        for minutes in range(235, 250, 5):
            self.step(self.now + minutes * 60)
        self.assertEqual(self.round["state"], "idle")

    def test_time_in_which_the_swarm_did_not_run_is_not_the_planners(self):
        self.asked()
        self.db.execute("update tasks set status='running' where id='t0'")
        self.step(self.now + 60)
        self.step(self.now + 9 * 3600)  # paused, or the computer was asleep
        self.assertEqual(self.round["state"], "asking")


class Decide(Loop):
    def test_a_harmful_change_is_rejected(self):
        was = self.rules.read_text()
        self.assertEqual(self.examined({"practice": 3, "held_out": 2}, {"practice": 1, "held_out": 2}), [])
        self.assertEqual((self.round["state"], self.rules.read_text()), ("idle", was))
        self.assertIn("got worse on practice", self.st["digest"][-1])

    def test_better_on_practice_but_worse_on_held_out_is_rejected(self):
        was = self.rules.read_text()
        self.examined({"practice": 1, "held_out": 2}, {"practice": 4, "held_out": 1})
        self.assertEqual((self.round["state"], self.rules.read_text()), ("idle", was))
        self.assertIn("got worse on held_out", self.st["digest"][-1])

    def test_a_change_that_costs_too_much_is_rejected(self):
        self.examined({"practice": 2, "held_out": 2}, {"practice": 3, "held_out": 2}, tokens=(100, 900))
        self.assertIn("cost", self.st["digest"][-1])

    GOOD = ({"practice": 1, "held_out": 2}, {"practice": 3, "held_out": 2})

    def test_a_good_change_waits_for_the_owner(self):
        was = self.rules.read_text()
        said = self.examined(*self.GOOD)
        self.assertEqual((self.round["state"], self.rules.read_text()), ("offered", was))
        for x in ("swarm improve accept p", "Run the migrations", "luck"):
            self.assertIn(x, said[0])
        self.assertEqual(self.step(self.now + 30 * DAY), [])  # asked once, and never decided alone
        self.i.command(self.s, self.st, ["accept", "p"])
        self.assertEqual((self.round["state"], self.round["accepted"]), ("watching", 1))
        self.assertEqual(self.rules.read_text(), was + RULE)

    def test_the_owner_can_say_no(self):
        was = self.rules.read_text()
        self.examined(*self.GOOD)
        self.i.command(self.s, self.st, ["reject", "p"])
        self.assertEqual((self.round["state"], self.rules.read_text()), ("idle", was))

    def test_after_five_accepted_a_rule_takes_effect_by_itself(self):
        self.st["improve"] = {"p": {"accepted": 5}}
        said = self.examined(*self.GOOD)
        self.assertIn(RULE, self.rules.read_text())
        self.assertEqual(self.round["state"], "watching")
        self.assertIn("Run the migrations", said[0])
        self.assertEqual(self.st["seal"], self.s.seal())  # its own change does not stop the swarm

    def test_a_change_is_not_used_with_bots_it_was_not_tested_with(self):
        self.examined({"practice": 1, "held_out": 1}, {"practice": 3, "held_out": 2})
        self.assertEqual(self.round["state"], "offered")
        was = self.rules.read_text()
        (self.d / "profiles/builder/SOUL.md").write_text("another builder")
        with self.assertRaises(SystemExit) as x:
            self.i.command(self.s, self.st, ["accept", "p"])
        self.assertIn("changed since", str(x.exception))
        self.assertEqual((self.rules.read_text(), self.round["state"]), (was, "offered"))

    def test_skills_instructions_and_models_always_wait(self):
        self.asked()
        self.round["accepted"] = 50
        for f, new in (
            ("skills/work-items/SKILL.md", "Be brief."),
            ("bots/builder/SOUL.md", "Be brief."),
            ("bots/builder/model", "big"),
        ):
            with self.subTest(f):
                change = self.t.guard(self.s, "p", {"file": f, "old": "", "new": new}, [], {"builder", "planner"})
                self.round.update(
                    state="testing",
                    change=change,
                    runs=1,
                    old=self.t.label(self.s, "p"),
                    new="new-" + f,
                    since=self.now,
                )
                was = self.t.read(self.s, "p", f)
                self.results(*self.GOOD)
                self.assertIn("accept", self.step()[0])
                self.assertEqual((self.round["state"], self.t.read(self.s, "p", f)), ("offered", was))
                self.i.command(self.s, self.st, ["accept", "p"])
                self.assertEqual(self.t.read(self.s, "p", f), change["after"])
                self.t.put(self.s, "p", change, back=True)
                self.assertEqual((self.t.read(self.s, "p", f), self.round["accepted"]), (was, 50))
                (self.home / "eval/results/runs.jsonl").unlink()
        self.assertIn("max_turns: 9", (self.d / "profiles/builder/config.yaml").read_text())

    def test_the_strong_builder_follows_the_builder_unless_the_owner_changed_it(self):
        builder, senior = (self.d / "profiles" / b / "SOUL.md" for b in ("builder", "senior"))
        senior.parent.mkdir()
        c = self.t.guard(self.s, "p", {"file": "bots/builder/SOUL.md", "old": "", "new": "Be brief."}, [], {"builder"})
        for own in ("", "my own words\n"):
            with self.subTest(own):
                senior.write_text(own or builder.read_text())
                self.t.put(self.s, "p", c)
                self.assertEqual(senior.read_text(), own or c["after"])
                self.t.put(self.s, "p", c, back=True)
                self.assertEqual((builder.read_text(), senior.read_text()), (c["before"], own or c["before"]))

    def test_a_file_the_owner_edited_meanwhile_is_never_overwritten(self):
        self.examined(*self.GOOD)
        self.rules.write_text("mine\n")
        with self.assertRaises(SystemExit):
            self.i.command(self.s, self.st, ["accept", "p"])
        self.assertEqual(self.rules.read_text(), "mine\n")


class Watch(Loop):
    def watched(self, first=10):
        """Ten finished before, of which `first` passed first time. Then a rule was applied by itself."""
        self.on(), self.tasks()
        self.st["improve"] = {"p": {"accepted": 5}}
        self.failed(3, self.now - 2 * DAY)
        self.merged(10, self.now - DAY, first=first)
        self.was = self.rules.read_text()
        self.step(), self.propose(), self.step()
        self.results(*Decide.GOOD)
        self.step()
        self.assertEqual(self.round["state"], "watching")

    def test_a_later_drop_puts_the_old_file_back(self):
        self.watched()
        self.merged(9, self.now + 600, prefix="n", first=8)
        self.assertEqual(self.step(self.now + DAY), [])
        self.row("n9", "merged", self.now + 700, attempts=2)
        said = self.step(self.now + DAY)
        self.assertIn("8 of 10", said[0])
        self.assertEqual((self.round["state"], self.rules.read_text()), ("idle", self.was))
        self.assertEqual(self.st["seal"], self.s.seal())

    def test_one_fewer_is_not_a_drop_and_the_change_stays(self):
        self.watched()
        self.merged(10, self.now + 600, prefix="n", first=9)
        self.step(self.now + DAY)
        self.assertEqual(self.round["state"], "idle")
        self.assertIn(RULE, self.rules.read_text())
        self.assertIn("kept", self.st["digest"][-1])

    def test_a_fault_on_main_puts_the_old_file_back(self):
        self.watched()
        self.merged(1, self.now + 600, prefix="n")
        self.row("n0", "main broke", self.now + 601)
        self.assertIn("fault", self.step(self.now + DAY)[0])
        self.assertEqual(self.rules.read_text(), self.was)

    def test_items_started_before_the_change_do_not_count(self):
        self.watched()
        for k in range(10):
            self.row(f"o{k}", "merged", self.now + 600, attempts=2, started=int(self.now - 600))
        self.assertEqual(self.step(self.now + DAY), [])
        self.assertEqual(self.round["state"], "watching")

    def test_a_later_edit_by_the_owner_is_left_alone_and_said(self):
        self.watched()
        self.rules.write_text("mine\n")
        self.merged(3, self.now + 600, prefix="n", first=0)
        self.assertIn("by hand", self.step(self.now + DAY)[0])
        self.assertEqual((self.rules.read_text(), self.round["state"]), ("mine\n", "idle"))

    def test_turning_it_off_keeps_the_watch(self):
        self.watched()
        self.on(False)
        self.merged(3, self.now + 600, prefix="n", first=0)
        self.step(self.now + DAY)
        self.assertEqual(self.rules.read_text(), self.was)


class Exams(Loop):
    def test_no_exam_starts_beside_real_work(self):
        self.asked(), self.propose()
        self.st["items"]["p/w"] = {"state": "building"}
        self.step()
        self.st["items"]["p/w"]["state"] = "pr"
        self.s.save(self.s.home("other") / "harness.json", {"enabled": True, "board": "b", "repo": str(self.repo)})
        self.st["plans"]["other"] = {"state": "running"}
        self.step()
        self.assertEqual(self.launched, [])
        self.st["plans"]["other"]["state"] = "idle"
        self.step()
        self.assertEqual(len(self.launched), 1)

    def test_after_each_batch_real_work_gets_a_turn(self):
        self.asked(), self.propose(), self.step()
        self.assertEqual(len(self.launched), 1)
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        r = {"version": self.round["old"], "set": "practice", "task": "practice0", "run": 1, "ok": True, "at": 1}
        f.write_text(json.dumps(r) + "\n")
        self.assertEqual(self.step(self.now + 120), [])  # the batch is over
        self.assertEqual(len(self.launched), 1)
        self.st["items"]["p/w"] = {"state": "building"}  # what the same pass started
        self.step(self.now + 240)
        self.assertEqual(len(self.launched), 1)
        self.st["items"]["p/w"]["state"] = "pr"
        self.step(self.now + 360)
        self.assertEqual(len(self.launched), 2)

    def test_an_exam_that_gets_nowhere_is_given_up(self):
        self.asked(), self.propose()
        for h in range(0, 12):
            self.step(self.now + h * 1800)
        self.assertEqual((len(self.launched), self.round["state"]), (3, "idle"))

    def test_a_usage_limit_during_the_exam_pauses_everything_and_costs_no_try(self):
        self.asked(), self.propose(), self.step()
        for hours in range(1, 6):
            now = self.now + hours * 3600
            self.t.limit_file(self.s, "p").parent.mkdir(exist_ok=True)
            self.t.limit_file(self.s, "p").write_text("usage limit")
            self.step(now)
            self.assertEqual(self.st["plans"]["p"].pop("quota"), ["usage limit", False])
            self.assertEqual(len(self.launched), hours)  # not started again before the pause
            self.step(now + 60)
            self.assertEqual((len(self.launched), self.round["state"]), (hours + 1, "testing"))

    def test_the_exam_says_that_it_hit_a_limit(self):
        self.tasks(practice=1, held_out=1)
        c = self.t.guard(self.s, "p", {"file": "rules.md", "old": "", "new": RULE}, ["F0"], {"builder"})
        self.s.save(self.s.ROOT / "jobs/improve-p.json", {"change": c, "old": "o", "new": "n", "runs": 1})
        limit = unittest.mock.patch.object(self.x, "sit", side_effect=self.x.Limit("login expired"))
        with limit, unittest.mock.patch("builtins.print"):
            self.t.sit(self.s, "p")
        self.assertEqual(self.t.limit_file(self.s, "p").read_text(), "login expired")

    def leftovers(self):
        """What a killed exam leaves behind, with a usage limit nobody has read yet."""
        trial, rules = self.d / "profiles/builder-trial", self.s.ROOT / "jobs/rules-p/new"
        for d in (trial, rules):
            d.mkdir(parents=True)
        (trial / self.t.MARK).touch()
        self.t.limit_file(self.s, "p").write_text("usage limit")
        return trial, rules.parent, self.t.limit_file(self.s, "p")

    def test_an_abandoned_round_leaves_nothing_behind(self):
        self.asked(), self.propose(), self.step()
        left = self.leftovers()
        self.step(self.now + 15 * DAY)
        self.step(self.now + 15 * DAY + 120)
        self.assertEqual(self.round["state"], "idle")
        self.assertEqual([x for x in left if x.exists()], [])
        self.assertEqual(set(self.round), {"state", "at", "tried"})

    def test_a_limit_still_pauses_and_copies_still_go_after_it_is_switched_off(self):
        for how in ("improve", "enabled"):
            with self.subTest(how):
                self.setUp()
                self.asked(), self.propose(), self.step()
                left = self.leftovers()
                h = self.s.load(self.home / "harness.json", {})
                self.s.save(self.home / "harness.json", {**h, how: False})
                self.step(self.now + 60)
                self.assertEqual(self.st["plans"]["p"]["quota"], ["usage limit", False])
                self.assertEqual([x for x in left if x.exists()], [])
                self.assertEqual(len(self.launched), 1)

    def test_nothing_is_tidied_while_an_exam_runs(self):
        self.asked(), self.propose(), self.step()
        left = self.leftovers()
        (self.s.ROOT / "jobs/exam.pid").write_text(str(os.getppid()))
        self.step(self.now + 60)
        self.assertEqual([x for x in left if not x.exists()], [])

    def test_the_weekly_limit_holds(self):
        self.asked(), self.propose()
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        r = {"version": "z", "set": "practice", "task": "practice0", "run": 1, "ok": True, "at": int(time.time())}
        f.write_text((json.dumps(r) + "\n") * self.x.WEEKLY)
        self.step()
        self.assertEqual(self.launched, [])

    def test_a_round_fits_in_a_week_and_never_runs_sealed(self):
        self.tasks(practice=15, held_out=10)
        d = self.s.ROOT / "evals/tasks/sealed/s0"
        d.mkdir(parents=True)
        self.s.save(d / "task.json", {"project": "p", "base": "HEAD", "kind": "build", "item": {"goal": "g"}})
        self.on(), self.history(), self.step(), self.propose()
        self.assertEqual(self.round["runs"], 1)
        todo = self.x.todo(self.s, "p", self.x.SETS[:2], 0, 1, [self.round["old"], self.round["new"]])
        self.assertEqual({t["set"] for _, t, _ in todo}, {"practice", "held_out"})
        self.assertEqual(len(todo), 50)

    def sit(self, change):
        """The real test step, with only the bot's run faked. Returns what each run was given."""
        got = []

        def sit(sw, t, n, ver, poll=5, bots=None):
            bot = (bots or {}).get("builder", "builder")
            f = self.d / "profiles" / bot
            skills = [x.strip(" -") for x in (f / "config.yaml").read_text().splitlines() if x.endswith("skills")][0]
            self.assertNotEqual(t["set"], "sealed")
            got.append(
                {
                    "ver": ver,
                    "bot": bot,
                    "rules": Path(self.x.settings(sw, t)["rules"]).read_text(),
                    "soul": (f / "SOUL.md").read_text(),
                    "config": (f / "config.yaml").read_text(),
                    "skill": (Path(skills) / "work-items/SKILL.md").read_text(),
                }
            )
            return {
                "at": 1,
                "version": ver,
                "set": t["set"],
                "task": t["dir"].name,
                "run": n,
                "ok": True,
                "why": "",
                "minutes": 1,
                "tokens": 1,
            }

        self.tasks(practice=1, held_out=1)
        practice = self.s.ROOT / "evals/tasks/practice/practice0"
        shutil.copytree(practice, self.s.ROOT / "evals/tasks/sealed/s0", dirs_exist_ok=True)
        c = self.t.guard(self.s, "p", change, ["F0"], {"builder", "planner"})
        self.s.save(self.s.ROOT / "jobs/improve-p.json", {"change": c, "old": "o", "new": "n", "runs": 1})
        live = {f: f.read_bytes() for f in self.d.rglob("*") if f.is_file() and f.suffix in (".md", ".yaml")}
        with unittest.mock.patch.object(self.x, "sit", sit), unittest.mock.patch("builtins.print"):
            self.t.sit(self.s, "p")
        self.assertEqual(
            live, {f: f.read_bytes() for f in self.d.rglob("*") if f.is_file() and f.suffix in (".md", ".yaml")}
        )
        self.assertEqual([x["ver"] for x in got], ["o", "n", "o", "n"])  # side by side, so a busy hour hits both
        self.assertEqual(sorted(x.name for x in (self.d / "profiles").iterdir()), ["builder", "checker", "planner"])
        return got[0], got[1]

    def test_only_the_new_version_gets_the_new_rules(self):
        old, new = self.sit({"file": "rules.md", "old": "", "new": "- New (F0).\n"})
        self.assertEqual((old["bot"], new["bot"]), ("builder", "builder"))
        self.assertEqual(new["rules"], old["rules"] + "- New (F0).\n")

    def test_instructions_models_and_skills_are_tried_on_a_copy_of_the_bot(self):
        for f, new, key in (
            ("bots/builder/SOUL.md", "Be brief.", "soul"),
            ("bots/builder/model", "big", "config"),
            ("skills/work-items/SKILL.md", "Be brief.", "skill"),
        ):
            with self.subTest(f):
                a, b = self.sit({"file": f, "old": "", "new": new})
                self.assertEqual((a["bot"], b["bot"]), ("builder", "builder-trial"))
                new = "default: big" if key == "config" else new  # the folder that it names can have "big" in its name
                self.assertNotIn(new, a[key])
                self.assertIn(new, b[key])
                (self.home / "eval/results/runs.jsonl").unlink()

    def test_the_exam_really_runs_in_its_own_process_and_cleans_up(self):
        self.tasks()
        for f in SRC.parent.glob("*.py"):
            shutil.copy2(f, self.s.ROOT / f.name)
        (self.d / "kanban/boards/swarm-exam").mkdir(
            parents=True
        )  # else it asks the real Hermes for one, if there is one
        go = self.d / "go"  # the exam waits for this file, so a slow machine changes nothing
        with open(self.s.ROOT / "trial.py", "a") as f:
            f.write(
                f"\nimport os, time\nend = time.time() + 60\nwhile not os.path.exists({str(go)!r}) and time.time() < end:\n"
            )
            f.write("    time.sleep(0.01)\n")
        f = self.home / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)  # the week is used up, so no bot is needed
        r = {"version": "z", "set": "practice", "task": "practice0", "run": 1, "ok": True, "at": int(time.time())}
        f.write_text((json.dumps(r) + "\n") * self.x.WEEKLY)
        c = self.t.guard(self.s, "p", {"file": "bots/builder/model", "old": "", "new": "big"}, [], {"builder"})
        self.s.ENV = {**os.environ, "HOME": str(self.d)}
        LAUNCH(self.s, "p", {"change": c, "old": "o", "new": "n", "runs": 1})
        self.assertTrue(self.x.running(self.s))  # at once, so the scheduler starts nothing beside it
        go.touch()
        end = time.time() + 20
        while self.x.running(self.s) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(self.x.running(self.s))
        self.assertIn("Version o and n: 14 runs to do, 0 allowed", (self.s.ROOT / "jobs/improve-p.log").read_text())
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])
        self.assertFalse((self.s.ROOT / "jobs/rules-p").exists())

    def test_the_exam_counts_as_running_until_everything_is_put_away(self):
        """Else the scheduler could start the next one, and this one would delete its copies or pass on a limit too late."""
        self.tasks(practice=1, held_out=1)
        c = self.t.guard(self.s, "p", {"file": "rules.md", "old": "", "new": RULE}, ["F0"], {"builder"})
        self.s.save(self.s.ROOT / "jobs/improve-p.json", {"change": c, "old": "o", "new": "n", "runs": 1})
        mark, seen, drop = self.s.ROOT / "jobs/exam.pid", [], self.t.drop_trials

        def look(sw):
            seen.append((mark.read_text(), self.t.limit_file(sw, "p").exists()))
            drop(sw)

        mark.write_text(str(os.getpid()))
        limit = unittest.mock.patch.object(self.x, "sit", side_effect=self.x.Limit("usage limit"))
        with limit, unittest.mock.patch.object(self.t, "drop_trials", look), unittest.mock.patch("builtins.print"):
            self.t.sit(self.s, "p")
        self.assertEqual(seen, [(str(os.getpid()), False), (str(os.getpid()), True)])
        self.assertEqual(mark.read_text(), "")
        mark.write_text(str(os.getppid()))  # an exam that the owner started
        with contextlib.redirect_stdout(io.StringIO()):
            self.t.sit(self.s, "p")
        self.assertEqual(mark.read_text(), str(os.getppid()))

    def test_someone_elses_profile_with_that_name_is_never_touched(self):
        mine = self.d / "profiles/builder-trial"
        mine.mkdir()
        (mine / "SOUL.md").write_text("mine")
        with self.assertRaises(RuntimeError):
            self.sit({"file": "bots/builder/model", "old": "", "new": "big"})
        self.assertEqual((mine / "SOUL.md").read_text(), "mine")

    def test_the_exam_process_counts_as_running_for_the_scheduler_and_not_for_itself(self):
        (self.s.ROOT / "jobs").mkdir(exist_ok=True)
        (self.s.ROOT / "jobs/exam.pid").write_text(str(os.getpid()))
        self.assertFalse(self.x.running(self.s))
        (self.s.ROOT / "jobs/exam.pid").write_text(str(os.getppid()))
        self.assertTrue(self.x.running(self.s))


class Wiring(Loop):
    def test_editing_the_loop_on_disk_stops_the_swarm(self):
        self.st["seal"] = self.s.seal()
        self.assertEqual(self.tick(), [])
        for f in ("improve.py", "trial.py"):
            with self.subTest(f):
                was = (self.s.ROOT / f).read_text()
                (self.s.ROOT / f).write_text("# always keep\n")
                self.assertIn("Everything is stopped", self.tick()[0])
                (self.s.ROOT / f).write_text(was)
                self.st["enabled"] = True

    def test_a_grader_edited_on_disk_stops_the_swarm(self):
        self.asked()
        (self.s.ROOT / "evals/tasks/practice/practice0/hidden/grade.sh").write_text("exit 0\n")
        self.assertIn("Everything is stopped", self.tick()[0])

    def test_a_card_that_cannot_be_made_starts_no_round(self):
        self.on(), self.tasks(), self.history()
        make, self.s.make_card = self.s.make_card, unittest.mock.Mock(side_effect=RuntimeError("no board"))
        self.assertIn("no board", self.step()[0])
        self.s.make_card = make
        self.assertEqual((self.step(), self.round["state"]), ([], "asking"))

    def test_applying_a_change_never_hides_an_edit_by_someone_else(self):
        self.examined(*Decide.GOOD)
        (self.s.ROOT / "evals/tasks/practice/practice0/hidden/grade.sh").write_text("exit 0\n")
        with unittest.mock.patch("builtins.print"):
            self.i.command(self.s, self.st, ["accept", "p"])
        self.assertIn("Everything is stopped", self.tick()[0])

    def test_the_tick_runs_it_once_and_starts_no_work_beside_the_exam(self):
        self.on(), self.tasks(), self.history()
        self.tick()
        self.assertEqual([c[2] for c in self.cards], ["planner"])
        self.propose()

        def launch(sw, project, job):
            (sw.ROOT / "jobs").mkdir(exist_ok=True)
            (sw.ROOT / "jobs/exam.pid").write_text(str(os.getppid()))

        self.item("x")
        with unittest.mock.patch.object(self.i, "launch", launch):
            self.tick()
        self.assertEqual((self.round["state"], self.state("x"), len(self.cards)), ("testing", "approved", 1))

    def test_nothing_happens_during_a_usage_limit_or_a_dry_run(self):
        self.on(), self.tasks(), self.history()
        self.st["quota_until"] = int(time.time() + 999)
        self.tick()
        self.st["quota_until"] = 0
        self.tick(dry=True)
        self.assertEqual(self.cards, [])

    def test_a_crash_is_reported_once_and_stops_nothing(self):
        self.on(), self.tasks(), self.history(), self.item("x")
        with unittest.mock.patch.object(self.i, "biggest", side_effect=ValueError("odd")):
            said = self.tick()
            self.assertTrue(any("odd" in x for x in said), said)
            self.assertEqual(self.state("x"), "building")
            self.assertFalse(any("odd" in x for x in self.tick()))

    def test_the_switch_is_for_the_owner_only(self):
        r = subprocess.run(
            [sys.executable, "-B", str(Path(self.s.__file__)), "improve", "on", "p"],
            env={**os.environ, "SWARM_HOME": str(self.s.ROOT)},
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        self.assertIn("Only the owner", r.stderr)
        self.assertNotIn("improve", self.s.load(self.home / "harness.json", {}))

    def test_on_and_off(self):
        with unittest.mock.patch("builtins.print"):
            self.i.command(self.s, self.st, ["on", "p"])
            self.assertTrue(self.s.load(self.home / "harness.json", {})["improve"])
            self.i.command(self.s, self.st, ["off", "p"])
        self.assertFalse(self.s.load(self.home / "harness.json", {})["improve"])

    def test_the_overview_names_every_project_also_one_that_is_not_running(self):
        self.s.save(self.s.home("q") / "harness.json", {"repo": "/x", "enabled": False})
        with unittest.mock.patch("builtins.print") as out:
            self.i.command(self.s, self.st, [])
        said = " ".join(str(c.args[0]) for c in out.call_args_list if c.args)
        self.assertIn("p: off, idle", said)
        self.assertIn("q: off, idle", said)


if __name__ == "__main__":
    unittest.main()
