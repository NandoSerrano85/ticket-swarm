"""The live scoreboard: `swarm score`, run records with the bot version, and the Sunday summary. Temp folders only."""

import json
import sqlite3
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_swarm import SRC, Base  # noqa: E402

DAY = 86400
SUNDAY = time.mktime((2026, 12, 27, 19, 0, 0, 0, 0, -1))
MONDAY = time.mktime((2026, 12, 28, 19, 0, 0, 0, 0, -1))


class Score(Base):
    def rows(self):
        f = self.s.home("p") / "runs.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def add(self, now, n, ago, result="merged", version="v1", attempts=1, prefix="m", **more):
        with open(self.s.home("p") / "runs.jsonl", "a") as f:
            for k in range(n):
                row = {"at": int(now - ago * DAY), "project": "p", "id": f"{prefix}{ago}-{k}", "result": result}
                row |= {"attempts": attempts, "started": 1, "why": "", "senior": False, "used": {}, **more}
                f.write(json.dumps({**row, **({"version": version} if version else {})}) + "\n")

    def board(self, now):
        return "\n".join(self.s.reports.scoreboard(self.s, "p", self.st, now))

    def test_version_is_recorded_on_a_row(self):
        self.s.record("p", "x", {"attempt": 1, "started": 1}, "merged")
        self.assertEqual(self.rows()[0]["version"], self.s.exam.version(self.s))
        self.assertTrue(self.rows()[0]["version"])

    def test_the_version_covers_the_bots_that_are_optional(self):
        v, x = self.s.exam.team, self.s.exam
        plain = v(self.s)
        self.assertEqual(plain, x.version(self.s))
        for b in ("senior", self.s.review.BOT):
            d = self.d / "profiles" / b
            d.mkdir(parents=True)
            (d / "SOUL.md").write_text("one")
            before = v(self.s)
            self.assertNotEqual(before, plain)
            (d / "SOUL.md").write_text("two")
            self.assertNotEqual(v(self.s), before)
            plain = v(self.s)
        (self.s.ROOT / "review.py").write_text("# new\n")
        self.assertNotEqual(v(self.s), plain)
        self.s.record("p", "x", {"attempt": 1, "started": 1}, "merged")
        self.assertEqual(self.rows()[0]["version"], v(self.s))

    def test_the_score_of_rows_with_odd_fields(self):
        now = time.time()
        self.add(now, 2, 1, result="pr")
        for k, more in enumerate(({"started": None}, {"started": "x"}, {"used": [1]}, {"used": {"builder": 3}})):
            self.add(now, 1, 1, result="pr", prefix=f"odd{k}", **more)
        self.add(now, 1, 1, result="pr", prefix="ok", used={"builder": {"input_tokens": 5, "output_tokens": None}})
        out = self.s.score("p")
        self.assertIn("Pull requests opened: 7", out)
        self.assertIn("Median hours", out)

    def test_limit_rows_are_recorded_on_quota(self):
        self.item("x")
        self.tick()
        self.assertEqual(self.state("x"), "building")
        self.finish(0, "ready", "rate_limited", "")
        self.tick()
        self.assertEqual([r["result"] for r in self.rows()], ["limit"])
        self.assertEqual(self.rows()[0]["id"], "x")

    def test_login_row_is_recorded_on_login_expiry(self):
        self.item("x")
        self.tick()
        self.finish(0, "blocked", "crashed", "", "HTTP 401: no usable login")
        self.tick()
        self.assertEqual([r["result"] for r in self.rows()], ["login"])

    def test_two_bots_that_hit_a_limit_make_two_rows_and_a_running_one_none(self):
        for i in ("a", "b", "c"):
            self.item(i)
        self.st["ceiling"] = 3
        self.tick()
        self.assertEqual([self.state(i) for i in ("a", "b", "c")], ["building"] * 3)
        self.db.execute("update tasks set status='running' where id='t2'")
        self.finish(0, "ready", "rate_limited", "")
        self.finish(1, "ready", "rate_limited", "")
        self.tick()
        self.tick()  # the same end is not counted again
        self.assertEqual([(r["id"], r["result"]) for r in self.rows()], [("a", "limit"), ("b", "limit")])

    def test_windows_and_versions_are_apart(self):
        now = time.time()
        self.add(now, 12, 2)  # inside both windows
        self.add(now, 3, 20, attempts=2)  # only the 28 day window
        self.add(now, 2, 3, version="v2")
        self.add(now, 1, 5, version=None)  # old rows count as unknown
        out = self.board(now)
        self.assertIn("version v1, last 7 days: 12 merged", out)
        self.assertIn("version v1, last 28 days: 15 merged", out)
        self.assertIn("passed first time: 80% (12 of 15)", out)
        self.assertIn("version unknown, last 7 days: 1 merged", out)
        self.assertIn("version v2, last 28 days: 2 merged", out)
        self.assertIn("target at least 70%", out)
        self.assertIn("target under 4", out)
        self.assertIn("target under 5%", out)

    def test_under_ten_merged_is_too_few_to_tell(self):
        now = time.time()
        self.add(now, 9, 1)
        out = self.board(now)
        self.assertIn("too few to tell", out)
        self.assertNotIn("passed first time", out)
        self.add(now, 1, 1, prefix="n")
        self.assertNotIn("too few to tell", self.board(now))

    def last28(self, now, version="v1"):
        return self.s.reports.tally(self.s, "p", self.st, now)[version, 28]

    def request(self, key, first=None, **more):
        self.st["triggers"][f"p/{key}"] = {
            "state": "planned",
            "hash": "h",
            **more,
            **({"first": first} if first else {}),
        }

    def test_hours_limits_and_interruptions(self):
        now = time.time()
        self.add(now, 10, 1, cards=2)
        for k in range(10):
            self.st["items"][f"p/m1-{k}"] = {"state": "merged", "from": "t1"}
        self.request("t1", int(now - DAY - 2 * 3600), seen=int(now))
        self.add(now, 1, 1, "limit", prefix="l", cards=1)
        self.add(now, 1, 1, "parked", prefix="q", cards=1, told=True)
        self.add(now, 1, 1, "parked", prefix="s", cards=1)  # retried by itself, so nobody was asked
        out = self.board(now)
        self.assertIn("median hours ticket to merge: 2.0 (10 of 10 timed", out)
        self.assertIn("lost to limits: 4% (1 of 24)", out)  # 23 cards, and the lost run
        self.assertIn("owner interrupted 1", out)

    def test_a_card_is_one_run_however_many_rows_name_it(self):
        now = time.time()
        self.add(now, 1, 3, "limit", cards=1)
        self.add(now, 1, 3, "pr", cards=2)
        self.add(now, 1, 3, "merged", cards=2)
        self.assertEqual((self.last28(now)["runs"], self.last28(now)["lost"]), (3, 1))

    def test_versions_from_before_the_board_do_not_claim_zero_losses(self):
        now = time.time()
        self.add(now, 10, 1, version=None)
        self.assertIn("lost to limits: not recorded", self.board(now))

    # ---------- time from ticket to merge ----------
    def refresh(self, now, text="Please add a thing"):
        box = self.s.home("p") / "inbox"
        box.mkdir(exist_ok=True)
        (box / "a.md").write_text(text)
        self.s.intake.refresh(self.s, self.st, "p", self.s.projects()["p"], now)
        return self.st["triggers"]["p/doc-a"]

    def test_old_requests_get_no_first_and_no_time(self):
        now = time.time()
        self.request("t9", seen=int(now + 5 * DAY), own=True)  # `seen` moves on every refresh
        self.tick(now=now)
        self.assertNotIn("first", self.st["triggers"]["p/t9"])
        old = self.refresh(now)
        del old["first"]  # as an upgrade finds it
        self.assertNotIn("first", self.refresh(now + 60))
        self.assertNotIn("first", self.refresh(now + 120, "Rewritten since"))
        self.add(now, 10, 1)
        for k in range(10):
            self.st["items"][f"p/m1-{k}"] = {"state": "merged", "from": "t9"}
        self.assertIn("10 merged", self.board(now))
        self.assertIn("median hours ticket to merge: no ticket times (0 of 10 timed", self.board(now))

    def test_a_time_is_never_negative(self):
        now = time.time()
        self.add(now, 10, 5)
        for k in range(10):  # main-broken is asked again under the same name after the first fix was merged
            self.st["items"][f"p/m5-{k}"] = {"state": "merged", "from": "main-broken"}
        self.request("main-broken", int(now))
        self.assertEqual(self.last28(now)["hour_list"], [])

    def test_first_survives_a_refresh_and_a_rewrite(self):
        now = time.time()
        self.assertEqual(self.refresh(now)["first"], int(now))
        t = self.refresh(now + 3600)
        self.assertEqual((t["first"], t["seen"]), (int(now), int(now + 3600)))
        t = self.refresh(now + 7200, "Please add another thing")
        self.assertEqual((t["first"], t["state"]), (int(now), "new"))

    def test_work_the_system_asks_for_has_a_first(self):
        self.s.intake.ask(self.s, self.st, "p", "main-broken", "t", "text")
        self.assertAlmostEqual(self.st["triggers"]["p/main-broken"]["first"], time.time(), delta=5)

    def chain(self, now, first):
        """A came from a ticket and failed. B replaced it and was merged an hour ago."""
        self.add(now, 1, 1 / 24, prefix="B")
        self.b = self.rows()[-1]["id"]
        self.request("gh-1", first)
        self.request("retry-A", int(now - 2 * 3600), own=True)
        self.st["items"]["p/A"] = {"state": "replaced", "from": "gh-1", "by": [self.b]}
        self.st["items"][f"p/{self.b}"] = {"state": "merged", "from": "retry-A"}
        return self.last28(now)["hour_list"]

    def test_a_replacement_is_measured_from_the_original_ticket(self):
        now = time.time()
        (hours,) = self.chain(now, int(now - 30 * 3600))
        self.assertAlmostEqual(hours, 29, places=1)
        self.st["items"]["p/A"]["by"] = [self.b, "A"]  # a loop must not hang
        self.st["items"][f"p/{self.b}"]["by"] = ["A"]
        self.assertEqual(len(self.last28(now)["hour_list"]), 1)

    def test_a_replacement_of_work_from_before_the_upgrade_shows_no_time(self):
        self.assertEqual(self.chain(time.time(), None), [])

    # ---------- first time, replanned, interrupted ----------
    def test_an_item_sent_back_did_not_pass_first_time(self):
        now = time.time()
        self.add(now, 3, 3)
        with_rows = lambda i, result, n: self.add(now, 1, 3, result, attempts=n, prefix=i)  # noqa: E731
        with_rows("ci", "pr updated", 1), with_rows("ci", "merged", 1)  # CI failed, and a builder fixed it
        with_rows("cf", "pr updated", 0), with_rows("cf", "merged", 0)  # code merged main in, no builder
        with_rows("rt", "parked", 2), with_rows("rt", "merged", 1)  # failed twice, then `swarm retry`
        self.assertEqual((self.last28(now)["merged"], self.last28(now)["first"]), (6, 4))

    def test_a_retry_after_a_glitch_is_not_a_new_plan(self):
        now = time.time()
        self.add(now, 4, 2, "parked")
        for k, e in enumerate(({"state": "merged", "round": 3}, {"state": "replaced"}, {"state": "replanning"})):
            self.st["items"][f"p/m2-{k}"] = e
        self.st["items"]["p/m2-3"] = {"state": "set aside"}
        c = self.last28(now)
        self.assertEqual((c["replanned"], c["set aside"]), (2, 1))

    def test_only_asking_the_owner_is_an_interruption(self):
        self.item("x", proof="false")
        self.tick()
        self.finish(0, "blocked", "blocked", "what colour?")
        self.assertTrue(any("parked" in x for x in self.tick()))
        self.assertTrue(self.rows()[-1]["told"])
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, "auto": True})
        self.st["seal"] = self.s.seal()
        self.item("y")
        self.tick()
        self.finish(1, "archived", "crashed", "")
        self.tick()
        self.assertEqual((self.rows()[-1]["result"], self.rows()[-1]["told"]), ("parked", False))

    # ---------- the plan says what an item repairs ----------
    def test_fixes_is_checked_and_both_instruction_files_mention_it(self):
        it = {"goal": "g", "proof": "true", "area": ["app/x"], "blocked_by": [], "size": "S"}
        bad = lambda v: self.s.validate({"B": {**it, "fixes": v}})  # noqa: E731
        self.assertIn("fixes", bad("A")["B"])
        self.assertIn("fixes", bad([1])["B"])
        self.assertEqual(bad(["A"]), {})  # the id need not exist
        self.assertEqual(self.s.validate({"B": it}), {})
        for f in ("skills/work-items/SKILL.md", "staged/profiles/planner/SOUL.md"):
            self.assertRegex((SRC.parent / f).read_text(), r"\*\*fixes\*\*|`fixes`")

    def test_the_row_carries_what_the_item_fixes(self):
        self.item("x", fixes=["old"])
        self.s.record("p", "x", {"attempt": 1, "cards": ["a", "b"]}, "merged")
        self.assertEqual((self.rows()[0]["fixes"], self.rows()[0]["cards"]), (["old"], 2))

    def test_fix_within_14_days_is_a_fault_and_after_15_is_not(self):
        now = time.time()
        self.add(now, 1, 20, prefix="old")
        self.add(now, 1, 10, prefix="new")
        old, new = "old20-0", "new10-0"
        fault = lambda: self.board(now).split("last 28 days")[1].split("faults reaching main: ")[1][:1]  # noqa: E731
        self.add(now, 1, 3, prefix="fix", fixes=[old])  # merged 17 days before
        self.assertEqual(fault(), "0")
        self.add(now, 1, 3, prefix="fix2", fixes=[new, old])  # 7 days before counts
        self.assertEqual(fault(), "1")

    def test_main_broke_rows_count_as_faults(self):
        now = time.time()
        self.add(now, 1, 2, "main broke")
        self.assertIn("faults reaching main: 1 ", self.board(now).split("last 28 days")[1])

    def test_sunday_digest_has_five_lines_and_monday_none(self):
        self.add(SUNDAY, 10, 2)
        said = self.tick(now=SUNDAY)
        mine = [x for s in said for x in s.splitlines() if x.startswith("  p ")]
        self.assertEqual(len(mine), 5, said)
        self.assertIn("merged: 10, first time 100% (10 of 10)", mine[0])
        self.assertIn("faults reaching main: 0", mine[3])
        self.assertEqual([x for s in self.tick(now=MONDAY) for x in s.splitlines() if x.startswith("  p ")], [])

    def test_a_quiet_sunday_sends_nothing(self):
        self.assertEqual(self.tick(now=SUNDAY), [])
        self.st["digest"] = ["✅ later that evening"]
        self.assertTrue(any("later that evening" in x for x in self.tick(now=SUNDAY + 600)))

    def test_the_board_goes_out_once_on_a_sunday(self):
        self.add(SUNDAY, 1, 2)
        self.assertEqual(len(self.tick(now=SUNDAY)), 1)
        self.assertEqual(self.tick(now=SUNDAY + 600), [])

    def test_a_sunday_without_other_news_sends_only_the_board(self):
        self.add(SUNDAY, 1, 2)
        (said,) = self.tick(now=SUNDAY)
        self.assertTrue(said.startswith("📋 Scoreboard, last 28 days:"), said)
        self.assertIn("too few to tell (1 merged)", said)

    def test_the_board_needs_no_model_no_network_and_no_bot_records(self):
        now = time.time()
        self.add(now, 12, 2)

        def no(*a, **k):
            raise AssertionError("the board may only read run records and state")

        self.s.sh = self.s.make_card = self.s.board_card = no
        with unittest.mock.patch.object(subprocess, "Popen", no), unittest.mock.patch.object(sqlite3, "connect", no):
            self.assertIn("12 merged", self.board(now))

    def test_odd_records_do_not_break_the_board(self):
        now = time.time()
        self.add(now, 10, 1)
        good = {"at": int(now - DAY), "id": "z", "result": "merged"}
        odd = [
            {"at": 1},
            {"at": None, "id": "z", "result": "pr"},
            [1],
            {**good, "id": ["z"]},
            {**good, "attempts": None},
        ]
        odd += [{**good, "id": "y", "cards": None, "version": 7}, {**good, "id": "w", "fixes": [["m1-0"], None]}]
        with open(self.s.home("p") / "runs.jsonl", "a") as f:
            f.write("".join(json.dumps(x) + "\n" for x in odd) + '{"at": 17')  # cut off while it was written
        self.st["items"]["p/z"] = {"state": "merged", "from": "gone"}
        self.st["items"]["p/q"] = {"state": "replaced", "by": None}
        out = self.board(now)
        self.assertIn("version v1, last 7 days: 10 merged", out)
        self.assertIn("version unknown, last 7 days: 3 merged", out)
        self.assertIn("version v1, last 7 days", self.s.score("p"))

    def test_a_crash_in_the_board_is_reported_once_and_stops_nothing(self):
        self.item("x")
        with unittest.mock.patch.object(self.s.reports, "digest_lines", side_effect=ValueError("odd record")):
            said = self.tick(now=SUNDAY)
            later = self.tick(now=SUNDAY + 120)
        self.assertTrue(any("scoreboard" in x and "odd record" in x for x in said), said)
        self.assertEqual(self.state("x"), "building")
        self.assertFalse(any("odd record" in x for x in later))

    def test_score_command_prints_board_and_keeps_cost_lines(self):
        self.add(time.time(), 1, 1, "pr")
        got = self.s.score("p")
        self.assertIn("version v1, last 7 days", got)
        self.assertIn("Pull requests opened: 1", got)


if __name__ == "__main__":
    unittest.main()
