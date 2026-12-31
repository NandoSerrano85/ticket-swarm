"""Finished work is noticed within seconds, and not at the next round. Run: python3 -B tests/test_wake.py"""

import contextlib
import fcntl
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402

FAKE = """#!/usr/bin/env python3
import json, sqlite3, sys, time
a = sys.argv[1:]
if "create" in a:
    db = sqlite3.connect({db!r})
    n = "t%d" % db.execute("select count(*) from tasks").fetchone()[0]
    db.execute("insert into tasks(id, status) values(?, 'ready')", (n,))
    db.commit()
    print(json.dumps({{"id": n}}))
"""


class Base(without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        self.w, self.now = self.s.wake, time.time()
        self.programs = {os.getpid(): (1, 0, "?", "python3 tests")}
        self.s.cleanup.processes = lambda sw: self.programs
        self.st["passed"] = self.now - 60

    def job(self, ago, **r):
        """x is being verified, and its step wrote this result so many seconds ago."""
        self.item("x")
        self.st["items"]["p/x"].update(state="verifying", pid=os.getpid())
        f = self.s.ROOT / "jobs/p-x-verify.json"
        self.s.save(f, r)
        os.utime(f, (self.now - ago,) * 2)

    def card(self, ago, status="done"):
        """x is with the builder, and its card ended so many seconds ago."""
        self.item("x")
        self.st["items"]["p/x"].update(state="building", card="t0")
        self.db.execute("delete from tasks")
        self.db.execute("delete from task_runs")
        self.db.execute("insert into tasks(id, status) values('t0', ?)", (status,))
        self.finish(0, status, ended=None if ago is None else int(self.now - ago))
        if ago is None:
            self.db.execute("update task_runs set ended_at=null, outcome=null")

    def over(self):
        return self.w.over(self.s, self.st)


class Over(Base):
    def test_a_step_that_ended_since_the_last_pass(self):
        self.job(5, ok=True)
        self.assertTrue(self.over())
        self.job(70, ok=True)  # the last pass saw it already
        self.assertFalse(self.over())

    def test_a_step_that_runs_or_crashed(self):
        self.job(5, running=True)
        self.assertFalse(self.over())
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.st["items"]["p/x"]["pid"] = gone.pid
        self.assertTrue(self.over())

    def test_a_card(self):
        for status in ("done", "blocked", "review", "triage", "ready"):  # ready: it crashed, or met a usage limit
            with self.subTest(status):
                self.card(5, status)
                self.assertTrue(self.over())
        self.card(None, "running")
        self.assertFalse(self.over())
        self.card(70)
        self.assertFalse(self.over())

    def test_a_bot_that_is_still_closing_down_is_left_alone_for_a_while(self):
        self.programs[7] = (1, 0, "?", "python3 hermes -p builder --cli chat -q work kanban task t0")
        self.card(5)
        self.assertFalse(self.over())
        self.card(self.w.CLOSING + 1)
        self.assertTrue(self.over())  # but not for ever
        self.programs[7] = (1, 0, "?", "python3 hermes -p builder --cli chat -q work kanban task t01")
        self.card(5)
        self.assertTrue(self.over())  # that is another card

    def test_without_a_list_of_programs_it_waits_too(self):
        self.programs = {}
        self.card(5)
        self.assertFalse(self.over())
        self.card(self.w.CLOSING + 1)
        self.assertTrue(self.over())

    def test_the_planner_and_the_officer(self):
        self.card(5)
        self.st["items"] = {}
        self.st["plans"]["p"] = {"state": "running", "card": "t0"}
        self.assertTrue(self.over())
        self.st["plans"]["p"]["state"] = "idle"
        self.assertFalse(self.over())
        self.st["improve"] = {"p": {"state": "asking", "card": "t0"}}
        self.assertTrue(self.over())
        self.st["improve"]["p"]["state"] = "testing"
        self.assertFalse(self.over())
        self.st["security"] = {"audits": {"p": {"state": "running", "card": "t0"}}}
        d = self.d / "kanban/boards/swarm-security"
        d.mkdir()
        shutil.copy(self.d / "kanban/boards/b/kanban.db", d)
        self.assertTrue(self.over())

    def test_work_that_waits_or_whose_project_is_off_wakes_nobody(self):
        self.card(5)
        self.st["items"]["p/x"]["waits"] = "docker"
        self.assertFalse(self.over())
        self.st["items"]["p/x"].pop("waits")
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "enabled": False})
        self.assertFalse(self.over())

    def test_a_step_that_waits_wakes_nobody(self):
        self.job(5, ok=True)
        self.st["items"]["p/x"]["waits"] = "docker"
        self.assertFalse(self.over())

    def test_a_bot_that_ended_in_the_second_in_which_the_pass_began(self):
        """Hermes notes whole seconds, so the end may look earlier than it was."""
        self.card(0)
        self.st["passed"] = int(self.now) + 0.5
        self.assertTrue(self.over())

    def test_a_board_that_cannot_be_read_hides_no_other_bot(self):
        self.card(5)
        d = self.d / "kanban/boards/broken"
        d.mkdir()
        (d / "kanban.db").write_text("")
        self.s.save(self.s.home("a") / "harness.json", {"enabled": True, "repo": str(self.repo), "board": "broken"})
        self.st["items"] = {"a/z": {"state": "building", "card": "t9"}, **self.st["items"]}
        with self.assertRaises(sqlite3.Error):
            self.s.board_card("broken", "t9")
        self.assertTrue(self.over())

    def test_the_pass_that_saw_it_ends_the_waking(self):
        """Else it would go round and round for as long as something ended stays as it is."""
        self.card(0)
        self.assertTrue(self.over())
        self.st["passed"] = time.time() + 1.01
        self.assertFalse(self.over())


class Pass(Base):
    def main(self, *a):
        self.s.save(self.s.ROOT / "state.json", self.st)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.s.main(list(a))
        self.st = self.s.load(self.s.ROOT / "state.json", {})
        return out.getvalue()

    def setUp(self):
        super().setUp()
        self.started, self.cleaned = [], []
        self.w.start = lambda sw, mark: self.started.append(mark) or ""
        self.s.clean_up = lambda only="": self.cleaned.append(only)

    def test_what_a_woken_pass_has_to_say_comes_with_the_next_regular_one(self):
        said = [["one"], ["two"], ["three"]]
        self.s.tick = lambda *a, **k: said.pop(0)
        self.assertEqual([self.main("tick", "--woken"), self.main("tick", "--woken")], ["", ""])
        self.assertEqual(self.main("tick"), "one\ntwo\nthree\n")
        self.s.tick = lambda *a, **k: []
        self.assertEqual(self.main("tick"), "")

    def test_it_is_said_too_when_the_scheduler_was_stopped_meanwhile(self):
        self.st.update(unsaid=["one"], enabled=False)
        self.assertEqual(self.main("tick"), "one\n")

    def test_a_dry_run_keeps_them(self):
        self.st["unsaid"] = ["one"]
        self.assertNotIn("one", self.main("tick", "--dry-run"))
        self.assertEqual((self.st["unsaid"], self.started), (["one"], []))

    def test_a_woken_pass_does_not_count_the_load_or_clean_up(self):
        """Both count passes, and passes that follow each other within seconds say nothing new."""
        self.m["load1"] = 13
        self.st["seen"]["swept"] = "never"
        for _ in range(4):
            self.main("tick", "--woken")
        self.assertEqual((self.st["ceiling"], self.st["pressure"], self.cleaned), (2, 0, []))
        self.main("tick")
        self.assertEqual((self.st["pressure"], self.cleaned), (1, [""]))

    def test_only_a_regular_pass_with_running_work_starts_a_watcher(self):
        self.main("tick")
        self.assertEqual(self.started, [])
        self.card(None, "running")
        self.main("tick", "--woken")
        self.assertEqual(self.started, [])
        self.main("tick")
        self.assertEqual(self.started, [self.st["watcher"]])
        self.st["enabled"] = False
        self.main("tick")
        self.assertEqual(len(self.started), 1)

    def test_a_watcher_that_cannot_start_costs_no_message(self):
        def broken(sw, mark):
            raise OSError("no more processes")

        self.w.start = broken
        self.card(None, "running")
        self.st["unsaid"] = ["one"]
        self.assertEqual(
            self.main("tick"),
            "one\n⚠️ Finished work may wait for the next regular pass, because the watcher could not start: no more processes\n",
        )
        passed = self.st["passed"]
        self.assertEqual(self.main("tick"), "")  # said once
        self.assertGreater(self.st["passed"], passed)
        self.st["seen"]["watcher"] -= 86401
        self.assertIn("could not start", self.main("tick"))  # and again a day later

    def test_a_watcher_that_stopped_is_said_once_a_day(self):
        self.w.start = lambda sw, mark: "OSError: boom"
        self.card(None, "running")
        self.assertIn("OSError: boom", self.main("tick"))
        self.assertEqual(self.main("tick"), "")
        key = "ghp_" + "a" * 36
        self.w.start = lambda sw, mark: f"OSError: {key}"
        self.st["seen"]["watcher"] = 0
        said = self.main("tick")
        self.assertIn("OSError", said)
        self.assertNotIn(key, said)

    def test_a_woken_pass_leaves_a_bot_that_is_still_closing_down(self):
        """Another item woke it. The folder of this one may still change, so testing it has to wait."""
        self.card(12)
        self.item("y")
        self.st["items"]["p/y"].update(state="building", card="t1")
        self.db.execute("insert into tasks(id, status) values('t1', 'done')")
        self.finish(1, ended=int(self.now))
        self.programs[7] = (1, 0, "?", "python3 hermes -p builder --cli chat -q work kanban task t1")
        self.main("tick", "--woken")
        self.assertEqual([self.st["items"][f"p/{i}"]["state"] for i in "xy"], ["verifying", "building"])
        self.st["items"]["p/x"]["state"] = "parked"
        self.st["passed"] = time.time() + 5  # long after the card ended
        self.assertFalse(self.over())
        del self.programs[7]
        self.assertTrue(self.over())  # it was not forgotten
        self.main("tick", "--woken")
        self.assertEqual(self.st["items"]["p/y"]["state"], "verifying")
        self.assertEqual(self.st["closing"], [])

    def test_a_regular_pass_takes_such_a_bot_as_before(self):
        self.card(0)
        self.programs[7] = (1, 0, "?", "python3 hermes -p builder --cli chat -q work kanban task t0")
        self.main("tick")
        self.assertEqual(self.st["items"]["p/x"]["state"], "verifying")

    def test_a_bot_whose_item_is_over_is_stopped_after_a_woken_pass_too(self):
        """Its files are free at once, so other work could start on them. It also spends tokens."""
        self.st["seen"]["swept"] = "never"
        self.card(None, "running")
        self.st["items"]["p/x"].update(state="parked", ended=1)
        self.main("tick", "--woken")
        self.assertEqual(self.cleaned, ["stop"])

    def hold(self):
        lock = open(self.s.ROOT / "state.lock", "w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def test_a_regular_pass_waits_for_a_woken_one(self):
        self.st["unsaid"] = ["one"]
        t = threading.Timer(0.4, self.hold().close)
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(self.main("tick"), "one\n")

    def test_but_not_for_ever_and_a_woken_one_not_at_all(self):
        self.st["unsaid"] = ["one"]
        self.hold()
        self.s.LOCK_WAIT, began = 60, time.time()
        self.main("tick", "--woken")
        self.assertLess(time.time() - began, 30)
        self.s.LOCK_WAIT = 0.3
        self.assertEqual(self.main("tick"), "")
        self.assertEqual(self.st["unsaid"], ["one"])

    def test_a_pass_that_waited_does_not_run_the_code_from_before_an_upgrade(self):
        self.st["unsaid"] = ["one"]
        f = self.s.ROOT / "swarm.py"
        self.s.__file__ = str(f)
        f.write_text("# this version\n")
        self.st["seal"] = self.s.seal()
        lock = self.hold()

        def upgrade():
            (self.s.ROOT / "new").write_text("# this version\n")  # also if this file is the same in the new version
            (self.s.ROOT / "new").replace(f)
            lock.close()

        t = threading.Timer(0.4, upgrade)
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(self.main("tick"), "")
        self.assertEqual(self.st["unsaid"], ["one"])
        self.assertEqual(self.main("tick"), "one\n")  # one that starts afterwards has the new code

    def test_a_dry_run_does_not_wait_and_says_why_it_shows_nothing(self):
        self.hold()
        began = time.time()
        self.assertIn("is running", self.main("tick", "--dry-run"))
        self.assertLess(time.time() - began, 30)

    def test_cleaning_that_cannot_start_costs_no_message(self):
        self.s.clean_up = unittest.mock.Mock(side_effect=OSError("no more processes"))
        self.st.update(unsaid=["one"])
        self.s.save(self.s.ROOT / "state.json", self.st)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.suppress(OSError):
            self.s.main(["tick"])
        self.s.clean_up.assert_called()
        self.assertEqual(out.getvalue(), "one\n")
        self.s.clean_up.side_effect = None  # it holds the lock of that pass

    def test_a_pass_notes_when_it_began(self):
        before = time.time()
        self.s.tick = lambda *a, **k: time.sleep(0.05) or []
        self.main("tick", "--woken")
        self.assertTrue(before <= self.st["passed"] <= time.time() - 0.05)


class Watch(Base):
    def setUp(self):
        super().setUp()
        self.w.EVERY = 0
        self.mark = f"{time.time():.6f}"
        self.st["watcher"] = self.mark
        self.passes, self.rounds, self.code = [], 0, 0
        real = self.w.over

        def over(sw, st):
            self.rounds += 1
            self.assertLess(self.rounds, 50, "it never stops")
            self.each()
            return real(sw, st)

        self.w.over = over
        self.each = lambda: None
        self.w.wake = lambda sw: self.passes.append(1) or self.woken() or self.code
        self.save()

    def save(self, **k):
        self.st.update(k)
        self.s.save(self.s.ROOT / "state.json", self.st)

    def woken(self):
        self.save(passed=time.time() + 2)

    def test_it_wakes_the_scheduler_once_for_each_end(self):
        self.job(5, ok=True)
        self.save()
        self.each = lambda: self.rounds == 9 and self.save(watcher="another")
        self.w.watch(self.s, self.mark)
        self.assertEqual((len(self.passes), self.rounds), (1, 9))

    def test_it_ends_with_the_next_regular_pass_a_pause_or_a_missing_state(self):
        for change in ({"watcher": "another"}, {"enabled": False}):
            with self.subTest(change):
                self.rounds = 0
                self.save(watcher=self.mark, enabled=True)
                self.each = lambda: self.rounds == 3 and self.save(**change)  # noqa: B023
                self.w.watch(self.s, self.mark)
                self.assertEqual(self.rounds, 3)
        (self.s.ROOT / "state.json").unlink()  # uninstalled
        self.w.watch(self.s, self.mark)
        self.assertEqual(self.rounds, 3)

    def test_it_ends_by_itself_when_no_regular_pass_comes(self):
        old = f"{time.time() - self.w.LONGEST - 1:.6f}"
        self.save(watcher=old)
        self.w.watch(self.s, old)
        self.assertEqual(self.rounds, 0)

    def test_it_still_looks_when_the_next_regular_pass_is_late(self):
        old = f"{time.time() - 200:.6f}"
        self.save(watcher=old)
        self.each = lambda: self.rounds == 3 and self.save(watcher="another")
        self.w.watch(self.s, old)
        self.assertEqual(self.rounds, 3)

    def test_a_pass_that_crashes_is_not_tried_again_and_again(self):
        """The regular pass then crashes too, and its error reaches the owner."""
        self.job(5, ok=True)
        self.save()
        self.code, self.woken = 1, lambda: None
        self.w.watch(self.s, self.mark)
        self.assertEqual(len(self.passes), 1)

    def test_a_file_that_is_just_being_written_is_looked_at_again(self):
        self.job(5, ok=True)
        self.save()
        real, faults = self.w.over, [ValueError("half a file"), OSError("gone")]

        def over(sw, st):
            if faults:
                raise faults.pop()
            return real(sw, st)

        self.w.over = over
        self.each = lambda: self.rounds == 2 and self.save(watcher="another")
        self.w.watch(self.s, self.mark)
        self.assertEqual((len(self.passes), faults), (1, []))


class Cleaning(Base):
    def setUp(self):
        super().setUp()
        self.item("x")
        self.st["items"]["p/x"].update(state="set aside", card="t0")
        self.st["seen"]["swept"] = "never"
        self.ran = []
        for name in ("stop_card", "release", "daily", "drop_folder"):
            setattr(self.s.cleanup, name, lambda *a, _n=name: self.ran.append(_n))

    def clean(self, *a):
        self.s.save(self.s.ROOT / "state.json", self.st)
        self.s.main(["_clean", *a])
        self.st = self.s.load(self.s.ROOT / "state.json", {})

    def test_after_an_extra_pass_it_only_stops_bots(self):
        self.clean("stop")
        self.assertEqual(self.ran, ["stop_card"])
        self.clean()
        self.assertEqual(self.ran, ["stop_card", "release", "daily"])

    def test_failed_tries_after_extra_passes_do_not_count(self):
        """They can come within seconds, and after three the bot is given up as stopped."""

        def stop(*a):
            raise RuntimeError("the board is busy")

        self.s.cleanup.stop_card = stop
        for _ in range(4):
            self.clean("stop")
        self.assertNotIn("stopped", self.st["items"]["p/x"])
        for _ in range(3):
            self.clean()
        self.assertEqual(self.st["items"]["p/x"]["stopped"], "t0")


class Merge(Base):
    def wait(self, ago, **settings):
        """How long the merge step waits before it reads GitHub's checks, if the publish step ended so many seconds ago."""

        class Stop(Exception):
            pass

        def sleep(seconds):
            self.waited = seconds
            raise Stop

        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), **settings})
        self.item("x")
        f = self.s.ROOT / "jobs/p-x-publish.json"
        self.s.save(f, {"ok": True, "sha": "abc", "url": "https://github.com/o/r/pull/7"})
        os.utime(f, (time.time() - ago,) * 2)
        self.s.steps.time = types.SimpleNamespace(**{**vars(time), "sleep": sleep})
        with self.assertRaises(Stop):
            self.s.do_merge("p", "x")
        return self.waited

    def test_it_reads_the_checks_no_sooner_than_it_ever_did(self):
        """GitHub lists some checks late, and an empty list holds up nothing. Up to two minutes went by here before."""
        self.assertAlmostEqual(self.wait(5), 145, delta=3)
        self.assertEqual(self.wait(600), 30)
        self.assertAlmostEqual(self.wait(5, ci_grace=60), 175, delta=3)
        self.assertEqual(self.wait(5, ci_grace=0), 0)


class Other(Base):
    def test_it_runs_on_its_own_and_its_last_words_are_kept(self):
        """In a group of its own, so that whatever stops the regular pass does not stop it too."""
        f = self.d / "group"
        (self.s.ROOT / "swarm.py").write_text(
            f"import os, sys\nopen({str(f)!r}, 'w').write(f'{{os.getpid()}} {{os.getsid(0)}}')\nsys.exit('one\\nboom')\n"
        )
        self.assertEqual(self.w.start(self.s, "1.0"), "")
        end = time.time() + 20
        while "boom" not in (self.s.ROOT / "jobs/watch.log").read_text():
            self.assertLess(time.time(), end)
            time.sleep(0.02)
        pid, group = f.read_text().split()
        self.assertEqual(pid, group)
        self.assertEqual(self.w.start(self.s, "2.0"), "boom")
        self.assertEqual((self.s.ROOT / "jobs/watch.log.1").read_text(), "one\nboom\n")

    def test_an_upgrade_ends_the_watcher_and_going_back_loses_no_message(self):
        """An earlier version knows nothing of kept messages, and prints what a woken pass says to nobody."""
        up = self.s.upgrade
        up.live_steps = lambda sw: []
        (self.s.ROOT / "previous").mkdir()
        self.st.update(watcher="1.0", unsaid=["one"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            up.upgrade(self.s, self.st, back=True)
        self.assertIn("one\n", out.getvalue())
        self.assertEqual((self.st["watcher"], self.st.get("unsaid")), ("", None))

    def test_the_watcher_is_sealed(self):
        (self.s.ROOT / "wake.py").write_text("# as installed\n")
        before = self.s.seal()
        (self.s.ROOT / "wake.py").write_text("# changed by a bot\n")
        self.assertNotEqual(self.s.seal(), before)


class Real(without_tests(test_swarm.Base)):
    """The real programs, with a fake Hermes and no bot."""

    def setUp(self):
        super().setUp()
        for f in test_swarm.SRC.parent.glob("*.py"):
            shutil.copy(f, self.s.ROOT)
        swarm, first = self.s.ROOT / "swarm.py", "/opt/homebrew/bin:/usr/local/bin:"
        self.assertEqual(swarm.read_text().count(first), 1)
        swarm.write_text(swarm.read_text().replace(first, f"{self.d}/bin:"))  # never a real Hermes on this computer
        (self.s.ROOT / "measure.sh").write_text(f"echo '{json.dumps(test_swarm.BIG)}'\n")
        (self.d / "bin").mkdir()
        fake = self.d / "bin/hermes"
        fake.write_text(FAKE.format(db=str(self.d / "kanban/boards/b/kanban.db")))
        fake.chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.d)}
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), "auto": True, "local": True, "sources": []})
        self.st.update(seal=self.s.seal(), security={"intel": time.time(), "reported": 1, "audits": {}})
        # what comes once a day has been today, else a pass after 18:00 also sends the summary
        self.st["seen"].update(dict.fromkeys(("swept", "digest", "board"), time.strftime("%Y-%m-%d")))

    def cron(self):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(self.s.ROOT / "swarm.py"), "tick"],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def now(self):
        return self.s.load(self.s.ROOT / "state.json", {})["items"]["p/x"]

    def until(self, state, seconds):
        end = time.time() + seconds
        while self.now()["state"] != state:
            log = self.s.ROOT / "jobs/watch.log"
            self.assertLess(time.time(), end, (self.now(), log.read_text() if log.exists() else "no watcher"))
            time.sleep(0.05)

    def test_an_item_goes_from_built_to_merged_with_one_regular_pass(self):
        self.item("x", proof="test -f app/x/new.txt")
        self.s.save(self.s.ROOT / "state.json", self.st)
        r = self.cron()
        self.assertEqual((r.stdout + r.stderr, self.now()["state"]), ("", "building"))
        self.addCleanup(lambda: self.s.save(self.s.ROOT / "state.json", {**self.st, "enabled": False}))
        self.commit("x")
        self.finish(0)
        self.until("checking", 60)  # more than CLOSING
        self.assertEqual(self.now()["card"], "t1")
        self.finish(1, text="VERDICT: PASS\nTried it.")
        self.until("merged", 60)
        self.assertEqual(test_swarm.run("git", "show", "origin/main:app/x/new.txt", cwd=self.repo), "n\n")
        r = self.cron()
        self.assertEqual((r.returncode, r.stdout + r.stderr), (0, ""))
        self.assertEqual(self.s.load(self.s.ROOT / "state.json", {})["watcher"], "")  # nothing runs any more


if __name__ == "__main__":
    unittest.main()
