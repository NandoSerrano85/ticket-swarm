"""A run that costs many times the normal is stopped, if the project asks for it. Run: python3 -B tests/test_budget.py"""

import json
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402

import steps  # noqa: E402

LOOK = steps.look_at_pr


class Base(without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        self.b, self.calls, self.finishes = self.s.budget, [], False
        self.sessions = {}
        for bot in ("builder", "senior"):
            f = self.d / "profiles" / bot
            f.mkdir(parents=True)
            c = sqlite3.connect(f / "state.db", isolation_level=None)
            self.addCleanup(c.close)
            c.execute("create table sessions(id,cwd,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens)")
            self.sessions[bot] = c
        real = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if cmd[0] == "hermes" and cmd[4] in ("reclaim", "archive"):
                self.calls.append((cmd[4], cmd[5]))
                if cmd[4] == "archive":
                    self.db.execute("update tasks set status='archived' where id=?", (cmd[5],))
                elif self.finishes:  # the bot was done just before it could be stopped
                    self.finish(int(cmd[5][1:]))
                else:
                    self.db.execute("update tasks set status='ready' where id=?", (cmd[5],))
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return real(cmd, cwd, timeout)

        self.s.sh = sh

    def set(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**json.loads(f.read_text()), **k})
        self.st["seal"] = self.s.seal()

    def past(self, n=10, cost=1000, **k):
        """So many finished runs of a small item by the builder."""
        f = self.s.home("p") / "costs.jsonl"
        row = {"at": 1, "id": "old", "bot": "builder", "size": "S", "cost": cost, "fix": False, "stopped": False, **k}
        with open(f, "a") as out:
            out.writelines(json.dumps(row) + "\n" for _ in range(n))

    def rows(self):
        f = self.s.home("p") / "costs.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def spend(self, n, i="x", bot="builder"):
        """The bot's program writes this after each call to the model."""
        wt = str(self.repo / ".worktrees" / f"swarm-{i}")
        self.sessions[bot].execute("insert into sessions values('s',?,?,0,0,0)", (wt, n))

    def running(self, **k):
        """x is with the builder, and its bot works."""
        self.item("x", **k)
        self.tick()
        self.assertEqual(self.state("x"), "building")
        self.db.execute("update tasks set status='running'")
        return self.st["items"]["p/x"]


class Stop(Base):
    def test_off_unless_asked_for(self):
        self.past()
        e = self.running()
        self.spend(1_000_000)
        self.tick()
        self.assertEqual((e["state"], e["attempt"], len(self.cards), self.calls), ("building", 1, 1, []))

    def test_a_runaway_run_is_stopped_and_counts_as_an_attempt(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(2900)
        self.tick()
        self.assertEqual(e["attempt"], 1)
        self.spend(200)
        self.tick()
        self.assertEqual(self.calls, [("reclaim", "t0"), ("archive", "t0")])
        self.assertEqual((e["state"], e["attempt"], e["card"]), ("building", 2, "t1"))
        for part in ("3.1 times", "git status", "not finished"):
            self.assertIn(part, self.cards[-1][1])
        self.assertIn("3.1 times", " ".join(self.st["digest"]))
        self.assertTrue(self.rows()[-1]["stopped"])

    def test_the_second_time_it_is_planned_again(self):
        self.set(stop_at=3, auto=True)
        self.past()
        e = self.running()
        for _ in range(2):
            self.db.execute("update tasks set status='running' where status='ready'")
            self.spend(3100)
            self.tick()
        self.assertEqual((e["state"], [c[2] for c in self.cards].count("builder")), ("replanning", 2))

    def test_the_second_attempt_starts_from_nothing(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        self.tick()
        self.db.execute("update tasks set status='running' where id='t1'")
        self.spend(2900)
        self.tick()
        self.assertEqual((e["state"], e["attempt"]), ("building", 2))

    def test_too_few_runs_to_know_what_is_normal(self):
        self.set(stop_at=3)
        self.past(9)
        self.past(20, bot="senior")
        self.past(20, size="M")
        self.past(20, fix=True)
        e = self.running()
        self.spend(1_000_000)
        self.tick()
        self.assertEqual((e["attempt"], self.calls), (1, []))

    def test_a_large_item_is_measured_against_large_items(self):
        self.set(stop_at=3)
        self.past()
        self.past(cost=10_000, size="M")
        e = self.running(size="M")
        self.spend(29_000)
        self.tick()
        self.assertEqual(e["attempt"], 1)
        self.spend(2000)
        self.tick()
        self.assertEqual(e["attempt"], 2)

    def test_the_strong_builder_is_measured_against_itself(self):
        self.set(stop_at=3)
        self.s.has_senior = lambda: True
        self.past()
        self.past(cost=5000, bot="senior")
        e = self.running()
        self.finish(0)  # it committed nothing, so the strong builder is next
        for _ in range(3):
            self.tick()
        self.assertEqual((e["state"], self.cards[-1][2]), ("building", "senior"))
        self.db.execute("update tasks set status='running' where id='t1'")
        self.spend(14_000, bot="senior")
        self.tick()
        self.assertEqual(self.calls, [])
        self.spend(2000, bot="senior")
        self.tick()
        self.assertEqual(self.calls[0], ("reclaim", "t1"))

    def test_a_round_of_fixes_after_the_strong_builder_is_the_builders_again(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        e.update(state="pr", senior=True, url="https://github.com/o/r/pull/7", head="h", heard="", polled=0)
        self.s.steps.look_at_pr = lambda sw, p, e: ("fix", "a check failed", "")
        self.addCleanup(setattr, self.s.steps, "look_at_pr", LOOK)
        self.tick()
        self.assertEqual((e["state"], self.cards[-1][2], e["senior"]), ("building", "builder", True))
        self.db.execute("update tasks set status='running' where id='t1'")
        self.spend(3100)
        self.tick()
        self.assertEqual(self.calls[0], ("reclaim", "t1"))

    def test_a_bot_that_was_just_done_is_not_stopped(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.commit("x")
        self.spend(3100)
        self.finishes = True
        self.tick()
        self.assertEqual((self.calls, e["attempt"], len(self.cards)), ([("reclaim", "t0")], 1, 1))
        self.tick()
        self.assertNotEqual(e["state"], "building")  # its work is taken as usual
        self.assertEqual(e["attempt"], 1)

    def test_one_that_cannot_be_stopped_goes_on(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        real = self.s.sh
        self.s.sh = lambda cmd, cwd=None, timeout=120: (
            subprocess.CompletedProcess(cmd, 1, "", "no") if "reclaim" in cmd else real(cmd, cwd, timeout)
        )
        self.tick()
        self.assertEqual((e["state"], e["attempt"], self.calls), ("building", 1, []))

    def test_a_record_that_cannot_be_read_stops_nothing(self):
        """Else what earlier runs in the same folder cost would look like the cost of this one."""
        self.set(stop_at=3)
        self.past()
        self.spend(50_000)  # an earlier plan of the same item
        db = self.d / "profiles/builder/state.db"
        real, whole = sqlite3.connect, db.read_bytes()
        db.write_bytes(b"not a database, " * 400)
        e = self.running()
        db.write_bytes(whole)
        self.assertIs(sqlite3.connect, real)
        self.tick()
        self.assertEqual((e["attempt"], self.calls), (1, []))
        self.finish(0)
        self.tick()
        self.assertEqual(len(self.rows()), 10)  # and nothing wrong is kept as normal

    def test_one_that_began_before_the_upgrade_goes_on(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        del e["spent"]
        self.spend(1_000_000)
        self.tick()
        self.finish(0)
        self.tick()
        self.assertEqual((self.calls, len(self.rows())), ([], 10))

    def test_a_checker_is_never_stopped(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.commit("x")
        self.finish(0)
        e.update(state="checking")
        self.db.execute("update tasks set status='running'")
        self.spend(1_000_000)
        self.tick()
        self.assertEqual(self.calls, [])

    def test_a_round_of_fixes_is_stopped_too(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        e.update(fixing=True, fixes=1, url="https://github.com/o/r/pull/7", attempt=2)
        self.spend(3100)
        said = self.tick()
        self.assertIn("still needs you", " ".join(said))
        self.assertEqual((e["state"], e["fixes"]), ("pr", self.s.MAX_FIXES + 1))


class Normal(Base):
    def test_every_finished_run_is_noted(self):
        """Also with the setting off, so that there is something to compare with on the day it is switched on."""
        self.running()
        self.spend(700)
        self.finish(0)
        self.tick()
        [r] = self.rows()
        want = {"id": "x", "bot": "builder", "size": "S", "cost": 700, "fix": False, "stopped": False}
        self.assertEqual({k: r[k] for k in want}, want)
        self.assertLess(time.time() - r["at"], 60)

    def test_a_round_of_fixes_is_noted_as_one(self):
        e = self.running()
        e["fixing"] = True
        self.spend(700)
        self.finish(0)
        self.tick()
        self.assertTrue(self.rows()[0]["fix"])

    def test_a_run_with_no_cost_is_not_noted(self):
        self.running()
        self.finish(0)
        self.tick()
        self.assertEqual(self.rows(), [])

    def test_only_the_last_thirty_count_and_stopped_ones_too(self):
        """Else a stronger model, whose runs all cost more, would be stopped for ever."""
        self.past(50, cost=100)
        self.past(30, cost=900, stopped=True)
        self.assertEqual(self.b.normal(self.s, "p", "builder", "S"), (900, 30))

    def test_broken_lines_are_left_out(self):
        self.past()
        with open(self.s.home("p") / "costs.jsonl", "a") as f:
            f.write('{"half\n[]\n7\n{"bot": "builder", "size": "S"}\n{"bot": "builder", "size": "S", "cost": "1"}\n')
        self.assertEqual(self.b.normal(self.s, "p", "builder", "S"), (1000, 10))

    def test_which_settings_mean_what(self):
        for v, want in (
            (None, 0),
            (False, 0),
            (0, 0),
            (-3, 0),
            ("yes", 0),
            ("3", 0),
            ([3], 0),
            (float("nan"), 0),
            (float("inf"), 0),
            (True, 3),
            (3, 3),
            (2.5, 2.5),
            (1, 2),
            (0.1, 2),
        ):
            self.assertEqual(self.b.limit({"stop_at": v}), want, v)
        self.assertEqual(self.b.limit({}), 0)

    def test_the_score_shows_what_is_normal(self):
        self.past(12)
        self.past(4, size="M", cost=9000)
        self.past(1, cost=9000, stopped=True)
        got = self.s.score("p")
        self.assertIn("builder, S: 1,000 (13 runs)", got)
        self.assertIn("builder, M: 9,000 (4 runs, too few to tell)", got)
        self.assertIn("nothing is stopped", got)
        self.assertIn("1 was stopped", got)
        self.set(stop_at=3)
        self.assertIn("one is stopped at 3 times that", self.s.score("p"))
        self.set(stop_at="3")
        self.assertIn("nothing is stopped", self.s.score("p"))

    def test_the_score_of_a_project_without_runs_is_as_before(self):
        self.assertNotIn("normal", self.s.score("p"))

    def test_it_is_sealed(self):
        before = self.s.seal()
        f = self.s.ROOT / "budget.py"
        f.parent.mkdir(exist_ok=True)
        f.write_text("changed")
        self.assertNotEqual(self.s.seal(), before)


if __name__ == "__main__":
    unittest.main()
