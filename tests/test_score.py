"""The scoreboard: `swarm score`, run records with the bot version, and the Sunday summary. Temp folders only."""

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_swarm import Base  # noqa: E402

DAY = 86400
SUNDAY = time.mktime((2026, 12, 27, 19, 0, 0, 0, 0, -1))
MONDAY = time.mktime((2026, 12, 28, 19, 0, 0, 0, 0, -1))


class Score(Base):
    def rows(self):
        f = self.s.home("p") / "runs.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def add(self, now, n, ago, result="merged", version="v1", attempts=1, prefix="m"):
        with open(self.s.home("p") / "runs.jsonl", "a") as f:
            for k in range(n):
                row = {"at": int(now - ago * DAY), "project": "p", "id": f"{prefix}{ago}-{k}", "result": result}
                row |= {"attempts": attempts, "started": 1, "why": "", "senior": False, "used": {}}
                f.write(json.dumps({**row, **({"version": version} if version else {})}) + "\n")

    def board(self, now):
        return "\n".join(self.s.reports.scoreboard(self.s, "p", self.st, now))

    def test_version_is_recorded_on_a_row(self):
        self.s.record("p", "x", {"attempt": 1, "started": 1}, "merged")
        self.assertEqual(self.rows()[0]["version"], self.s.exam.version(self.s))
        self.assertTrue(self.rows()[0]["version"])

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

    def test_hours_limits_and_interruptions(self):
        now = time.time()
        self.add(now, 10, 1)
        for k in range(10):
            self.st["items"][f"p/m1-{k}"] = {"state": "merged", "from": "t1"}
        self.st["triggers"]["p/t1"] = {"seen": int(now), "first": int(now - DAY - 2 * 3600)}
        self.add(now, 1, 1, "limit", prefix="l")
        self.add(now, 1, 1, "parked", prefix="q")
        out = self.board(now)
        self.assertIn("median hours ticket to merge: 2.0", out)
        self.assertIn("lost to limits: 8% (1 of 12)", out)
        self.assertIn("owner interruptions 1", out)

    def test_first_seen_is_stamped_once_and_survives_refreshes(self):
        now = time.time()
        self.st["triggers"]["p/t9"] = {"state": "closed", "seen": int(now)}
        self.tick(now=now)
        self.assertEqual(self.st["triggers"]["p/t9"]["first"], int(now))
        self.st["triggers"]["p/t9"]["seen"] = int(now + 29 * 3600)  # what intake.refresh does
        self.tick(now=now + 29 * 3600)
        self.assertEqual(self.st["triggers"]["p/t9"]["first"], int(now))
        self.add(now + 29.5 * 3600, 10, 0)
        for k in range(10):
            self.st["items"][f"p/m0-{k}"] = {"state": "merged", "from": "t9"}
        self.assertIn("median hours ticket to merge: 29.5", self.board(now + 29.5 * 3600))

    def test_fix_within_14_days_is_a_fault_and_after_15_is_not(self):
        now = time.time()
        self.add(now, 1, 20, prefix="old")
        self.add(now, 1, 10, prefix="new")
        self.add(now, 1, 3, prefix="fix")
        old, new, fix = "old20-0", "new10-0", "fix3-0"
        fault = lambda: self.board(now).split("last 28 days")[1].split("faults reaching main: ")[1][:1]  # noqa: E731
        self.s.save(self.s.home("p") / "items" / f"{fix}.json", {"fixes": [old]})  # merged 17 days before
        self.assertEqual(fault(), "0")
        self.s.save(self.s.home("p") / "items" / f"{fix}.json", {"fixes": [new, old]})  # 7 days before counts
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
        self.st["seen"].pop("digest")
        self.assertEqual([x for s in self.tick(now=MONDAY) for x in s.splitlines() if x.startswith("  p ")], [])

    def test_score_command_prints_board_and_keeps_cost_lines(self):
        self.add(time.time(), 1, 1, "pr")
        got = self.s.score("p")
        self.assertIn("version v1, last 7 days", got)
        self.assertIn("Pull requests opened: 1", got)


if __name__ == "__main__":
    unittest.main()
