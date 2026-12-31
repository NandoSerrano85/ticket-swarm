"""A run that costs many times the normal is stopped, if the project asks for it. Run: python3 -B tests/test_budget.py"""

import json
import os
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
        self.b, self.calls, self.finishes, self.fails = self.s.budget, [], False, set()
        self.programs = {os.getpid(): (1, 0, "?", "python3 tests")}
        self.s.cleanup.processes = lambda sw: self.programs
        self.sessions = {}
        for bot in ("builder", "senior"):
            f = self.d / "profiles" / bot
            f.mkdir(parents=True)
            (f / "config.yaml").write_text("model:\n  default: small-one\n")
            c = sqlite3.connect(f / "state.db", isolation_level=None)
            self.addCleanup(c.close)
            c.execute("create table sessions(id,cwd,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens)")
            self.sessions[bot] = c
        real = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if cmd[0] == "hermes" and cmd[4] in ("reclaim", "archive"):
                if cmd[4] in self.fails:
                    return subprocess.CompletedProcess(cmd, 1, "", "database is locked")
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
        row = {"at": 1, "id": "old", "repo": "", "bot": "builder", "model": "small-one", "size": "S", "attempt": 1}
        row.update({"cost": cost, "fix": False, "part": False, "stopped": False, **k})
        with open(f, "a") as out:
            out.writelines(json.dumps(row) + "\n" for _ in range(n))

    def rows(self):
        f = self.s.home("p") / "costs.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def spend(self, n, i="x", bot="builder", out=0):
        """The bot's program writes this after each call to the model."""
        wt = str(self.repo / ".worktrees" / f"swarm-{i}")
        self.sessions[bot].execute("insert into sessions values('s',?,?,?,0,0)", (wt, n, out))

    def starts(self, n=0):
        """Hermes writes a line down when it starts a bot."""
        self.db.execute("insert into task_runs(task_id,started_at) values(?,1)", (f"t{n}",))
        self.db.execute("update tasks set status='running' where id=?", (f"t{n}",))

    def built(self, n=0, i="x", commit=True):
        """The builder is done, and its work was looked at."""
        if commit:
            self.commit(i, f"app/{i}/new.txt")
        self.finish(n)
        for _ in range(2):
            self.tick()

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
        self.assertNotIn("stop", e)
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
        self.assertNotIn("git status", e["why"] + self.cards[-1][1])  # that is for a builder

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
        self.assertNotEqual(e["state"], "building")  # its work is taken as usual, in the same pass
        self.assertEqual(e["attempt"], 1)

    def test_one_that_cannot_be_stopped_goes_on_and_the_owner_hears_it_once(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        self.fails = {"reclaim"}
        self.assertEqual(self.tick(), [])
        self.assertEqual((e["state"], e["attempt"], len(self.cards)), ("building", 1, 1))
        said = self.tick(now=time.time() + 700)
        self.assertIn("could not stop", " ".join(said))
        self.assertIn("t0", " ".join(said))
        self.assertEqual(self.tick(now=time.time() + 1400), [])
        self.fails = set()
        self.tick()
        self.assertEqual((e["attempt"], e["card"]), (2, "t1"))

    def test_no_second_bot_while_the_first_card_can_start_again(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        self.fails = {"archive"}
        self.tick()
        self.assertEqual((self.s.board_card("b", "t0")["status"], len(self.cards)), ("ready", 1))
        self.db.execute("update tasks set status='running'")  # Hermes was quicker and started it again
        self.tick()
        self.assertEqual(len(self.cards), 1)
        self.fails = set()
        self.tick()
        self.assertEqual((self.s.board_card("b", "t0")["status"], e["card"], e["attempt"]), ("archived", "t1", 2))

    def test_no_second_bot_while_the_first_program_still_runs(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        self.programs[4242] = (1, 0, "?", "hermes work kanban task t0")
        self.tick()
        self.assertEqual((len(self.cards), self.st["closing"]), (1, ["t0"]))
        said = self.tick(now=time.time() + 700)
        self.assertEqual(len(self.cards), 1)
        self.assertIn("could not stop", " ".join(said))
        del self.programs[4242]
        self.tick()
        self.assertEqual((e["card"], e["attempt"]), ("t1", 2))

    def test_a_board_that_cannot_be_read_for_a_moment_parks_nothing(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.spend(3100)
        real, seen = self.s.board_card, []

        def board_card(board, card):
            seen.append(card)
            if len(seen) == 3:
                raise sqlite3.OperationalError("database is locked")
            return real(board, card)

        self.s.board_card = board_card
        self.tick()
        self.assertEqual((e["state"], e["attempt"], len(self.cards)), ("building", 1, 1))
        self.tick()
        self.assertEqual((e["state"], e["attempt"], len(self.cards)), ("building", 2, 2))

    def test_what_the_stopped_run_left_running_is_ended(self):
        self.set(stop_at=3)
        self.past()
        self.running()
        self.spend(3100)
        ended = []
        self.s.cleanup.stop_processes = lambda sw, wt: ended.append(Path(wt).name)
        self.tick()
        self.assertEqual(ended, ["swarm-x"])

    def test_a_start_after_a_usage_limit_is_measured_by_itself(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        self.starts()
        self.tick()
        self.spend(2000)
        self.db.execute("update task_runs set outcome='rate_limited', ended_at=?", (int(time.time()),))
        self.db.execute("update tasks set status='ready'")
        self.tick()
        later = time.time() + 20_000
        self.starts()
        self.tick(now=later)
        self.spend(1100)
        self.tick(now=later)
        self.assertEqual((e["attempt"], self.calls), (1, []))
        self.spend(2000)
        self.tick(now=later)
        self.assertEqual((e["attempt"], self.calls[0]), (2, ("reclaim", "t0")))

    def test_each_repo_has_its_own_limit_and_its_own_normal(self):
        f = self.s.home("p") / "harness.json"
        one = {"repo": str(self.repo)}
        self.s.save(f, {"enabled": True, "board": "b", "repos": {"a": {**one, "stop_at": 3}, "b": one}})
        self.st["seal"] = self.s.seal()
        self.past(repo="a")
        self.past(repo="b", cost=9000)
        e = self.running(repo="a")
        self.spend(3100)
        self.tick()
        self.assertEqual(e["attempt"], 2)
        got = self.s.score("p")
        self.assertIn("builder, S in a: 1,000 (11 runs), stopped above 3,000", got)
        self.assertIn("builder, S in b: 9,000 (10 runs)\n", got)
        self.assertNotIn("nothing is stopped", got)

    def test_a_dearer_model_starts_with_no_normal(self):
        self.set(stop_at=3)
        self.past(30)
        (self.d / "profiles/builder/config.yaml").write_text("model:\n  default: 'large-one'\n")
        e = self.running()
        self.spend(4000)
        self.tick()
        self.assertEqual((e["attempt"], self.calls), (1, []))
        self.built()
        self.assertEqual(self.rows()[-1]["model"], "large-one")

    def test_a_record_that_is_not_text_stops_and_parks_nothing(self):
        self.set(stop_at=3)
        self.past(9)
        with open(self.s.home("p") / "costs.jsonl", "ab") as f:
            f.write(b"\xff\xfe\n")
        e = self.running()
        self.spend(3100)
        self.tick()
        self.assertEqual((e["state"], e["attempt"]), ("building", 1))
        self.past(1)
        self.tick()
        self.assertEqual(e["attempt"], 2)

    def test_a_record_that_cannot_be_read_stops_nothing(self):
        """Else what earlier runs in the same folder cost would look like the cost of this one."""
        self.set(stop_at=3)
        self.past()
        self.spend(50_000)  # an earlier plan of the same item
        db = self.d / "profiles/builder/state.db"
        whole = db.read_bytes()
        db.write_bytes(b"not a database, " * 400)
        e = self.running()
        db.write_bytes(whole)
        self.tick()
        self.assertEqual((e["attempt"], self.calls), (1, []))
        self.built()
        self.assertEqual(len(self.rows()), 10)  # and nothing wrong is kept as normal

    def test_one_that_began_before_the_upgrade_goes_on(self):
        self.set(stop_at=3)
        self.past()
        e = self.running()
        del e["run"]
        self.spend(1_000_000)
        self.tick()
        self.built()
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
        self.spend(200, out=100)  # output counts five times
        self.built()
        [r] = self.rows()
        want = {"id": "x", "repo": "", "bot": "builder", "model": "small-one", "size": "S", "cost": 700, "attempt": 1}
        want.update(fix=False, part=False, stopped=False)
        self.assertEqual({k: r[k] for k in want}, want)
        self.assertLess(time.time() - r["at"], 60)

    def test_a_round_of_fixes_is_noted_as_one(self):
        e = self.running()
        e["fixing"] = True
        self.spend(700)
        self.built()
        self.assertTrue(self.rows()[0]["fix"])

    def test_tokens_that_come_just_after_the_card_ended_are_counted(self):
        self.running()
        self.spend(200)
        self.commit("x")
        self.finish(0)
        self.tick()  # its work is looked at now
        self.spend(500)
        self.tick()
        self.assertEqual(self.rows()[0]["cost"], 700)

    def test_sessions_that_hermes_has_deleted_meanwhile_give_no_cost_below_nothing(self):
        self.spend(5000)
        self.running()
        self.sessions["builder"].execute("delete from sessions")
        self.built()
        self.assertFalse((self.s.home("p") / "costs.jsonl").exists())

    def test_a_run_that_committed_nothing_is_not_noted(self):
        self.running()
        self.spend(200)
        self.built(commit=False)
        self.assertEqual(self.rows(), [])

    def test_a_record_that_cannot_be_written_holds_nothing_up(self):
        e = self.running()
        self.spend(200)
        (self.s.home("p") / "costs.jsonl").mkdir()
        self.built()
        self.assertNotIn(e["state"], ("building", "parked"))
        self.assertIn("p:", self.s.score("p"))

    def test_second_attempts_and_broken_runs_are_not_the_normal(self):
        """They are often smaller, and would make an ordinary first attempt look like a runaway."""
        self.past(14)
        self.past(16, cost=300, attempt=2)
        self.past(16, cost=300, part=True)
        self.past(14, cost=5000, bot="senior", attempt=2)
        self.assertEqual(self.usual(), (1000, 14))
        self.assertEqual(self.usual(bot="senior"), (5000, 14))

    def test_a_run_with_no_cost_is_not_noted(self):
        self.running()
        self.built()
        self.assertEqual(self.rows(), [])

    def test_only_the_last_thirty_count_and_stopped_ones_too(self):
        """Else a stronger model, whose runs all cost more, would be stopped for ever."""
        self.past(50, cost=100)
        self.past(30, cost=900, stopped=True)
        self.assertEqual(self.usual(), (900, 30))

    def usual(self, **k):
        run = {"repo": "", "bot": "builder", "model": "small-one", "size": "S", **k}
        return self.b.normal(self.b.rows(self.s, "p"), run)

    def test_only_the_end_of_a_long_record_is_read(self):
        self.past(5000, cost=100)
        self.past(30, cost=900)
        self.assertLess(len(self.b.rows(self.s, "p")), 2000)
        self.assertEqual(self.usual(), (900, 30))

    def test_broken_lines_are_left_out(self):
        self.past()
        with open(self.s.home("p") / "costs.jsonl", "a") as f:
            f.write('{"half\n[]\n7\n{"bot": "builder", "size": "S"}\n')
        for odd in (
            {"cost": "1"},
            {"cost": float("nan")},
            {"cost": True},
            {"bot": ["builder"]},
            {"size": 1},
            {"model": {}},
        ):
            self.past(3, **odd)
        self.assertEqual(self.usual(), (1000, 10))
        self.assertIn("(10 runs)", self.s.score("p"))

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
            (10**400, 0),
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
        self.assertIn("builder, S: 1,000 (13 runs)\n", got)
        self.assertIn("builder, M: 9,000 (4 runs, too few to tell)\n", got)
        self.assertIn("nothing is stopped", got)
        self.assertIn("1 of the last 17 runs was stopped", got)
        self.set(stop_at=3)
        got = self.s.score("p")
        self.assertIn("builder, S: 1,000 (13 runs), stopped above 3,000", got)
        self.assertNotIn("nothing is stopped", got)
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
