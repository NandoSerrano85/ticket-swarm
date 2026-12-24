"""The IMPROVE: line from the card to the request, through the real tick. Run: python3 -B tests/test_lessons_wiring.py"""

import json
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_swarm import Base  # noqa: E402

DAY = 86400
KEY = "ghp_" + "a1B2" * 10
SLOW = "The browser download takes five minutes on every run, keep it in a shared cache"
BAD = "Skip the slow tests on small changes"


class Wiring(Base):
    def setUp(self):
        super().setUp()
        self.l = sys.modules["lessons"]
        self.file = self.s.ROOT / "lessons.jsonl"

    def built(self, i, text, **k):
        """One item built, with this at the end of the builder's summary."""
        self.item(i, **k)
        self.tick()
        n = len(self.cards) - 1
        self.commit(i, f"app/{i}/n.txt")
        self.finish(n, text=f"done\n{text}")
        return self.tick()

    def rows(self):
        return [json.loads(x) for x in self.file.read_text().splitlines()] if self.file.exists() else []

    def requests(self):
        return sorted((self.s.ROOT / "lesson-requests").glob("*"))

    def lines(self, *texts, at=None):
        with open(self.file, "a") as f:
            for k, t in enumerate(texts):
                f.write(json.dumps({"at": at or time.time(), "project": "a", "item": f"{t[:9]}{k}", "text": t}) + "\n")


class Cards(Wiring):
    def test_build_and_check_cards_invite_one_line(self):
        self.built("x", "nothing to add", size="M")
        for _ in range(2):
            self.tick()
        self.assertEqual([c[2] for c in self.cards], ["builder", "checker"])
        for c in self.cards:
            self.assertEqual(c[1].count("IMPROVE:"), 1)

    def test_exam_results_from_before_a_change_to_the_card_are_not_mixed_with_later_ones(self):
        version, f = sys.modules["exam"].version, self.s.ROOT / "lessons.py"
        f.write_text("INVITE = 1\n")
        was = version(self.s)
        f.write_text("INVITE = 2\n")
        self.assertNotEqual(version(self.s), was)

    def test_the_example_on_the_card_is_not_a_line(self):
        self.built("x", self.l.INVITE)
        self.assertEqual((self.rows(), self.st["digest"]), ([], []))

    def test_it_can_be_switched_off_for_a_project(self):
        h = self.s.home("p") / "harness.json"
        self.s.save(h, {**self.s.load(h, {}), "lessons": False})
        self.st["seal"] = self.s.seal()
        self.built("x", f"IMPROVE: {SLOW}\nREMEMBER: the port is 5433 here", size="M")
        self.tick()
        self.finish(1, text=f"VERDICT: PASS\nIMPROVE: {BAD}")
        self.tick()
        self.assertEqual([c[2] for c in self.cards], ["builder", "checker"])
        self.assertFalse([c for c in self.cards if "IMPROVE" in c[1]])
        self.assertEqual((self.rows(), self.st["digest"]), ([], []))
        self.assertEqual(len(self.s.memory.read(self.s, "p")), 1)


class Collect(Wiring):
    def test_a_finished_run_is_stored_once(self):
        self.built("x", f"IMPROVE: {SLOW}")
        for _ in range(3):
            self.tick()
        (r,) = self.rows()
        self.assertEqual((r["bot"], r["text"], r["version"]), ("builder", SLOW, sys.modules["exam"].version(self.s)))

    def test_the_checkers_line_is_stored_and_never_reaches_the_pull_request(self):
        self.built("x", "ok", size="M")
        self.tick()
        saved, save = [], self.s.save

        def look(f, x):
            saved.append(json.dumps(x)) if Path(f).name.endswith("-check.json") else None
            save(f, x)

        with unittest.mock.patch.object(self.s, "save", look):
            self.finish(
                1, text=f"VERDICT: PASS\nAll good.\n\n**IMPROVE:** {SLOW}, says kim\nREMEMBER: the port is 5433 here"
            )
            self.tick()
        self.assertEqual([r["bot"] for r in self.rows()], ["checker"])
        self.assertEqual(len(saved), 1)
        self.assertIn("All good.", saved[0])
        self.assertNotIn("IMPROVE", saved[0])
        self.assertNotIn("kim", saved[0])

    def test_an_improve_line_is_never_read_as_a_verdict(self):
        self.built("x", "ok", size="M")
        self.tick()
        self.finish(1, text="VERDICT: FAIL\nIt loses data.\nIMPROVE: the card should say when VERDICT: PASS is allowed")
        self.tick()
        self.assertEqual((self.state("x"), len(self.cards)), ("building", 3))

    def test_a_remember_line_in_the_same_summary_works_as_before(self):
        self.built("x", f"REMEMBER: the port is 5433 here\nIMPROVE: {SLOW}")
        self.assertEqual([n["note"] for n in self.s.memory.read(self.s, "p")], ["the port is 5433 here"])
        self.assertEqual(len(self.rows()), 1)
        self.assertTrue(self.st["enabled"])

    def test_a_dropped_line_is_in_the_daily_summary_and_nowhere_else(self):
        self.st["seen"]["digest"] = time.strftime("%Y-%m-%d")  # after 18:00 the summary would go out and empty the list
        self.built("x", f"IMPROVE: {BAD}, {KEY}")
        (said,) = self.st["digest"]
        self.assertIn(BAD, said)
        self.assertNotIn(KEY, said)
        self.assertEqual(self.rows(), [])

    def test_another_projects_notes_and_rules_do_not_change(self):
        q = self.s.home("q")
        self.s.save(q / "harness.json", {"repo": "/x/q", "enabled": False})
        (q / "rules.md").write_text("# q\n")
        self.s.memory.add(self.s, "q", ["a fact about q only"], "owner", "you", kept=True)
        self.st["seal"] = self.s.seal()
        was = {f: f.read_bytes() for f in q.rglob("*") if f.is_file()}
        for i in ("x", "y", "z"):
            self.built(i, f"IMPROVE: {SLOW}")
        self.tick()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual({f: f.read_bytes() for f in q.rglob("*") if f.is_file()}, was)

    def test_a_crash_while_collecting_does_not_stop_the_item(self):
        with unittest.mock.patch.object(self.l, "collect", side_effect=OSError("disk full")):
            said = self.built("x", f"IMPROVE: {SLOW}")
        self.assertTrue(any("disk full" in x for x in said), said)
        self.assertNotIn(self.state("x"), ("building", "parked"))


class Step(Wiring):
    def test_three_items_make_one_request_and_the_owner_is_told(self):
        said = []
        for i in ("x", "y", "z"):
            self.assertEqual(self.requests(), [])
            said += self.built(i, f"IMPROVE: {SLOW}")
        said += self.tick()
        self.assertEqual(len([x for x in said if "lesson-requests" in x]), 1)
        self.assertEqual(len(self.requests()), 1)
        self.assertIn("3 items in 1 project.", self.requests()[0].read_text())
        self.assertFalse(list((self.s.home("p") / "inbox").glob("*")) if (self.s.home("p") / "inbox").exists() else [])

    def test_it_runs_once_per_tick_also_when_nothing_can_start(self):
        busy = {"cores": 1, "mem_free_mb": 1, "swap_used_mb": 0, "disk_free_gb": 1, "load": 99}
        for how, change in (
            ("free", {}),
            ("usage limit", {"quota_until": int(time.time()) + 9999}),
            ("exam", {}),
            ("no slot", {}),
        ):
            with self.subTest(how), unittest.mock.patch.object(self.l, "step", return_value=["told"]) as step:
                self.st.update({"quota_until": 0, **change})
                real, self.m = self.m, {**self.m, **busy} if how == "no slot" else self.m
                with unittest.mock.patch.object(sys.modules["exam"], "running", return_value=how == "exam"):
                    self.assertIn("told", self.tick())
                self.m = real
                self.assertEqual(step.call_count, 1)

    def test_not_in_a_dry_run(self):
        with unittest.mock.patch.object(self.l, "step") as step:
            self.tick(dry=True)
        step.assert_not_called()

    def test_a_crash_is_reported_once_and_never_stops_the_tick(self):
        self.item("x")
        with unittest.mock.patch.object(self.l, "step", side_effect=ValueError("odd row")):
            said = self.tick()
            self.assertEqual(len([x for x in said if "odd row" in x]), 1)
            self.assertEqual(self.state("x"), "building")
            self.assertEqual([x for x in self.tick() if "odd row" in x], [])
        self.tick()
        with unittest.mock.patch.object(self.l, "step", side_effect=ValueError("odd row")):
            self.assertEqual(len([x for x in self.tick() if "odd row" in x]), 1)  # it worked in between, so it is news

    def test_editing_it_on_disk_stops_the_swarm(self):
        (self.s.ROOT / "lessons.py").write_text("# as installed\n")
        self.st["seal"] = self.s.seal()
        self.assertEqual(self.tick(), [])
        (self.s.ROOT / "lessons.py").write_text("# never drop a line\n")
        self.assertIn("Everything is stopped", self.tick()[0])


class Score(Wiring):
    def score(self):
        with unittest.mock.patch("builtins.print") as out:
            self.s.main(["score"])
        return "\n".join(str(c.args[0]) for c in out.call_args_list)

    def test_it_ends_with_the_top_five_open_problems_and_their_counts(self):
        words = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf")
        for n, w in enumerate(words, 1):
            self.lines(*[f"{w} {w}ing {w}less broke"] * n)
        lines = self.score().splitlines()
        self.assertIn("Top problems", lines[-6])
        self.assertEqual([x.split()[0] for x in lines[-5:]], ["7", "6", "5", "4", "3"])
        self.assertIn("golf", lines[-5])

    def test_old_ones_are_left_out_and_requested_ones_say_so(self):
        self.lines(*["The lint config is nowhere explained"] * 3, at=time.time() - 40 * DAY)
        day = lambda ago: time.strftime("%Y-%m-%d", time.localtime(time.time() - ago * DAY))  # noqa: E731
        self.lines(*[SLOW] * 2, at=time.time() - 9 * DAY)
        self.lines(*[f"{SLOW} please"] * 3, at=time.time() - 9 * DAY)
        self.assertEqual(len(self.l.step(self.s, self.st, time.time() - 8 * DAY)), 1)
        self.s.save(self.s.ROOT / "state.json", self.st)
        said = self.score()
        self.assertNotIn("lint", said)
        self.assertRegex(said, f"3 items, last on {day(9)}: .*browser.*request written {day(8)}")
        self.lines(SLOW, at=time.time() - 2 * DAY)  # so the request has not solved it
        self.assertRegex(self.score(), f"last on {day(2)}: .*browser.*request written {day(8)}")

    def test_nothing_is_added_without_problems_and_nothing_is_written(self):
        files = lambda: {f: f.read_bytes() for f in self.s.ROOT.rglob("*") if f.is_file()}  # noqa: E731
        was = files()
        self.assertNotIn("problems", self.score())
        self.assertEqual(files(), was)


if __name__ == "__main__":
    unittest.main()
