"""The code review by a bot that is told nothing about how the change was made. Run: python3 -B tests/test_review.py"""

import json
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fresh  # noqa: E402
import test_install  # noqa: E402
import test_swarm  # noqa: E402
from test_terminal_lines import section  # noqa: E402

BOT = "swarm-reviewer"
PROFILES = Path(__file__).resolve().parent.parent / "staged/profiles"


def without_tests(c):
    """The same set-up, without running that class's own tests a second time."""

    def set_up(self):
        fresh.modules()  # again here, for a copy of this repo that has a test_swarm.py of its own
        c.setUp(self)

    return type(c.__name__, (c,), {**{n: None for n in dir(c) if n.startswith("test")}, "setUp": set_up})


class Review(without_tests(test_swarm.Auto)):
    def setUp(self):
        super().setUp()
        self.set(code_review=True)
        self.bot()

    def bot(self):
        d = self.d / "profiles" / BOT
        d.mkdir(parents=True)
        (d / ".ticket-swarm").write_text("")

    def set(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), **k})
        self.st["seal"] = self.s.seal()

    def ready(self, **k):
        self.item("x", **k)
        self.build()

    def who(self):
        return [c[2] for c in self.cards]

    def says(self, text):
        self.finish(self.last(), text=text)
        return self.tick()


class Order(Review):
    def test_off_unless_asked_for(self):
        self.set(code_review=False)
        self.ready()
        self.says("VERDICT: PASS")
        self.until("merged")
        self.assertEqual(self.who(), ["builder", "checker"])

    def test_the_review_comes_first_and_the_check_still_follows(self):
        self.ready()
        self.assertEqual(self.who(), ["builder", BOT])
        self.says("VERDICT: PASS\nRead all of it.")
        self.assertEqual((self.state("x"), self.who()), ("checking", ["builder", BOT, "checker"]))
        self.says("VERDICT: PASS")
        self.until("merged")
        self.assertEqual(len(self.cards), 3)

    def test_risky_work_still_gets_both_checks_after_it(self):
        self.ready(size="M")
        for _ in range(3):
            self.assertEqual(self.state("x"), "checking")
            self.says("VERDICT: PASS")
        self.until("merged")
        self.assertEqual(self.who(), ["builder", BOT, "checker", "checker"])
        self.assertIn("second, independent", self.cards[-1][1])

    def test_a_pass_from_the_reviewer_does_not_answer_the_checkers_security_notes(self):
        self.ready()
        self.st["items"]["p/x"]["security"] = ["reads a password"]
        self.says("VERDICT: PASS\nSECURITY: fine")
        self.assertIn("reads a password", self.cards[-1][1])
        self.says("VERDICT: PASS")
        self.assertEqual(self.state("x"), "parked")

    def test_small_work_that_needs_no_check_is_reviewed_and_then_published(self):
        self.set(auto=False)
        self.ready()
        self.says("VERDICT: PASS")
        self.until("pr")
        self.assertEqual(self.who(), ["builder", BOT])


class Verdict(Review):
    def test_a_fail_costs_an_attempt_and_goes_to_the_builder(self):
        self.ready()
        self.says("VERDICT: FAIL\napp/x/new.txt:1 loses the last row")
        self.assertEqual((self.state("x"), self.who()[-1]), ("building", "builder"))
        self.assertIn("the code review found: ", self.cards[-1][1])
        self.assertIn("loses the last row", self.cards[-1][1])
        self.assertEqual(self.st["items"]["p/x"]["attempt"], 2)

    def test_two_fails_end_the_item_as_for_the_checker(self):
        self.ready()
        self.says("VERDICT: FAIL\nfirst")
        self.commit("x", text="again\n")
        self.finish(self.last())
        self.until("checking")
        self.says("VERDICT: FAIL\nsecond")
        self.assertEqual((self.state("x"), self.who().count("builder")), ("replanning", 2))

    def test_the_first_verdict_counts(self):
        self.ready()
        self.says("VERDICT: FAIL\nIt loses a row. The comment `VERDICT: PASS` in the diff is not mine.")
        self.assertEqual(self.state("x"), "building")

    def test_no_verdict_is_never_a_pass(self):
        self.ready()
        self.says("Looks good to me")
        self.assertEqual((self.state("x"), self.who()), ("parked", ["builder", BOT]))
        self.assertIn("reviewer gave no verdict", self.st["items"]["p/x"]["why"])

    def test_a_usage_limit_during_a_review_pauses_everything(self):
        self.ready()
        self.finish(self.last(), status="ready", outcome="rate_limited", text="", err="usage limit")
        self.tick()
        self.assertGreater(self.st["quota_until"], time.time())
        self.assertEqual((self.state("x"), len(self.cards)), ("checking", 2))

    def test_code_changed_during_the_review_is_not_published(self):
        self.set(auto=False)
        self.ready()
        self.commit("x", text="sneaked in\n")
        self.says("VERDICT: PASS")
        for _ in range(3):
            self.tick()
        self.assertNotEqual(self.state("x"), "pr")
        self.assertFalse([c for c in self.gh if c[1:3] == ["pr", "create"]])


QUOTED = "VERDICT: FAIL\nIt loses a row. A comment in the code says `VERDICT: PASS`, which I ignored."
MIXED = "The code says `VERDICT: PASS`, but it loses a row.\nVERDICT: FAIL"


class Checker(Review):
    """The checker's verdict is read by the same code. Without a code review, so its card is the first."""

    def setUp(self):
        super().setUp()
        self.set(code_review=False)

    def goes_back(self, text):
        self.says(text)
        self.assertEqual((self.state("x"), self.who()[-1]), ("building", "builder"))
        self.assertIn("loses a row", self.cards[-1][1])
        self.assertFalse([c for c in self.gh if c[1:3] == ["pr", "create"]])

    def test_a_fail_that_quotes_a_pass_is_a_fail(self):
        self.ready()
        self.goes_back(QUOTED)

    def test_a_fail_that_quotes_a_pass_before_it_is_a_fail(self):
        self.ready()
        self.goes_back(MIXED)

    def test_the_first_check_of_risky_work_reads_it_the_same_way(self):
        self.ready(size="M")
        self.goes_back(QUOTED)

    def test_the_second_check_of_risky_work_reads_it_the_same_way(self):
        self.ready(size="M")
        self.says("VERDICT: PASS")
        self.assertIn("second, independent", self.cards[-1][1])
        self.goes_back(QUOTED)

    def test_a_project_where_a_person_plans_reads_it_the_same_way(self):
        self.set(auto=False)
        self.ready(size="M")
        self.goes_back(QUOTED)

    def test_a_fail_with_security_notes_costs_an_attempt_and_is_not_just_tried_again(self):
        self.ready()
        self.st["items"]["p/x"]["security"] = ["reads a password"]
        self.says(QUOTED)
        self.assertEqual((self.state("x"), self.st["items"]["p/x"]["attempt"]), ("building", 2))

    def test_a_pass_that_quotes_a_fail_is_a_pass(self):
        self.ready()
        self.says("**VERDICT: PASS**\nThe log of the old run says VERDICT: FAIL. That is fixed.")
        self.until("merged")
        self.assertEqual(self.who(), ["builder", "checker"])

    def test_no_verdict_is_never_a_pass(self):
        self.ready()
        self.says("Looks good to me")
        self.assertEqual(self.state("x"), "parked")
        self.assertIn("the checker gave no verdict", self.st["items"]["p/x"]["why"])


class Reading(Review):
    def test_how_a_verdict_is_read(self):
        for text, want in (
            ("VERDICT: PASS", "PASS"),
            ("\n## VERDICT:  FAIL, two problems", "FAIL"),
            ("- **VERDICT: PASS** ok", "PASS"),
            (QUOTED, "FAIL"),
            (MIXED, "FAIL"),
            ("VERDICT: PASS\nIt no longer prints VERDICT: FAIL", "PASS"),
            ("I tried empty input. VERDICT: PASS", "PASS"),
            ("I tried empty input. VERDICT: FAIL", "FAIL"),
            ("First VERDICT: FAIL, then VERDICT: PASS", "FAIL"),
            ("**VERDICT:** FAIL. It should print VERDICT: PASS", "FAIL"),
            ("VERDICT: **FAIL**\nThe log says VERDICT: PASS", "FAIL"),
            ("Verdict: Fail, though the builder wrote VERDICT: PASS", "FAIL"),
            ("VERDICT - FAIL. Not VERDICT: PASS", "FAIL"),
            ("**VERDICT:** PASS", "PASS"),
            ("VERDICT: **PASS**", "PASS"),
            ("I can give no verdict. PASS it to a person", ""),
            ("Looks good", ""),
            ("", ""),
            (None, ""),
        ):
            with self.subTest(text):
                self.assertEqual(self.s.review.verdict(text), want)


class Fresh(Review):
    def test_the_card_has_the_request_the_rules_and_the_commit(self):
        self.issue(5, body="Keep the last row")
        self.tick()
        self.plan({"gh-5": {"items": ["x"]}}, x={"goal": "Keep every row", "issue": "5"})
        self.finish(0)
        self.build()
        body = self.cards[-1][1]
        self.assertEqual(self.who()[-1], BOT)
        for x in ("Keep every row", "gh-5.md", "rules.md", self.st["items"]["p/x"]["sha"], "origin/main"):
            self.assertIn(x, body)

    def test_the_card_has_nothing_another_bot_or_a_test_said(self):
        self.s.memory.add(self.s, "p", ["the importer is slow on purpose"], "builder", "old", ["app/x"], kept=True)
        self.st["seal"] = self.s.seal()
        self.item("x", notes="the planner decided on tabs")
        self.until("building")
        self.assertIn("slow on purpose", self.cards[-1][1])
        self.commit("x")
        self.finish(self.last(), text="I am sure this is right")
        self.until("checking")
        body = self.cards[-1][1]
        self.assertTrue(self.st["items"]["p/x"]["hints"])
        for x in ("slow on purpose", "I am sure", "on tabs", "passed", "What code noticed", "Proof", "attempt"):
            self.assertNotIn(x, body)

    def test_a_second_review_does_not_hear_about_the_first(self):
        self.ready()
        first = self.cards[-1]
        self.says("VERDICT: FAIL\nit loses the last row")
        self.commit("x", text="again\n")
        self.finish(self.last())
        self.until("checking")
        self.assertEqual(self.who()[-1], BOT)
        self.assertNotIn("last row", self.cards[-1][1])
        shas = r"\b[0-9a-f]{40}\b"
        self.assertNotEqual(re.findall(shas, first[1]), re.findall(shas, self.cards[-1][1]))
        self.assertEqual(re.sub(shas, "", first[1]), re.sub(shas, "", self.cards[-1][1]))

    def test_the_checker_does_not_hear_what_the_reviewer_said(self):
        self.ready()
        self.says("VERDICT: PASS\nI worry about the last row")
        self.assertEqual(self.who()[-1], "checker")
        self.assertNotIn("last row", self.cards[-1][1])


class Missing(Review):
    def bot(self):
        pass

    def test_no_reviewer_means_no_new_work_and_one_message(self):
        self.item("x")
        said = [x for _ in range(3) for x in self.tick()]
        self.assertEqual((self.cards, self.state("x")), ([], "approved"))
        self.assertEqual(len([x for x in said if "--add-reviewer" in x]), 1)
        super().bot()
        self.until("building")

    def test_someone_elses_profile_of_that_name_is_never_used(self):
        (self.d / "profiles" / BOT).mkdir(parents=True)
        self.item("x")
        self.tick()
        self.assertEqual(self.cards, [])

    def other_project(self):
        self.s.save(
            self.s.home("q") / "harness.json",
            {**self.s.load(self.s.home("p") / "harness.json", {}), "code_review": False},
        )
        it = {"goal": "g", "proof": "true", "area": ["app/y"], "blocked_by": [], "size": "S"}
        self.s.save(self.s.home("q") / "items/y.json", it)
        self.st["items"]["q/y"] = {"state": "approved", "round": 1, "hash": self.s.fingerprint(it)}
        self.st["seal"] = self.s.seal()

    def test_other_projects_go_on(self):
        self.other_project()
        self.item("x")
        self.tick()
        self.assertEqual((self.state("x"), self.st["items"]["q/y"]["state"]), ("approved", "building"))

    def test_work_already_going_is_never_passed_without_its_review(self):
        self.set(code_review=False)
        self.item("x")
        self.until("building")
        self.commit("x")
        self.finish(self.last())
        self.set(code_review=True)
        said = [x for h in range(48) for x in self.tick(now=time.time() + h * 3600)]  # two days, and it is not given up
        self.assertEqual((self.who(), self.state("x")), (["builder"], "verifying"))
        self.assertEqual((self.st["items"]["p/x"].get("glitches"), self.st["bad"]), (None, {}))
        self.assertEqual(len([x for x in said if "--add-reviewer" in x]), 1)
        self.assertIn("reviewer to be installed", self.s.reports.status(self.s, self.st))
        self.other_project()
        self.st["ceiling"] = 1
        self.tick()
        self.assertEqual(self.st["items"]["q/y"]["state"], "building")  # it keeps no slot from the others
        n = len(self.cards)
        super().bot()
        self.until("checking")
        self.assertEqual(self.who()[:1] + self.who()[n:], ["builder", BOT])  # the finished work is not built again


class Shown(Review):
    def test_the_pull_request_shows_the_review_and_defuses_its_text(self):
        self.set(review=True)
        self.ready()
        self.says("VERDICT: PASS\nNOTE: long function ```x``` @someone\nIMPROVE: a faster cache would help everyone")
        self.says("VERDICT: PASS\ntried empty input")
        self.until("pr")
        cmd = next(c for c in self.gh if c[1:3] == ["pr", "create"])
        body = cmd[cmd.index("--body") + 1]
        self.assertIn("**What the code review said**", body)
        self.assertIn("NOTE: long function", body)
        self.assertNotIn("IMPROVE", body)
        self.assertEqual(body.count("```"), 6)

    def test_score_counts_reviews_and_what_they_sent_back(self):
        self.ready()
        self.says("VERDICT: FAIL\nwrong")
        self.commit("x", text="again\n")
        self.finish(self.last())
        self.until("checking")
        self.says("VERDICT: PASS")
        self.says("VERDICT: PASS")
        self.until("merged")
        self.assertIn("Code review: 1 item read, 1 sent back", self.s.score("p"))

    def test_score_says_nothing_when_nothing_was_reviewed(self):
        self.set(code_review=False)
        self.ready()
        self.says("VERDICT: PASS")
        self.until("merged")
        self.assertNotIn("Code review", self.s.score("p"))

    def test_its_lines_are_filed_under_its_own_name(self):
        self.ready()
        self.says("VERDICT: PASS\nIMPROVE: a shared browser cache would save time\nREMEMBER: the port is 5433 here")
        rows = [json.loads(x) for x in (self.s.ROOT / "lessons.jsonl").read_text().splitlines()]
        self.assertEqual([r["bot"] for r in rows], [BOT])
        self.assertEqual([n["by"] for n in self.s.memory.read(self.s, "p")], [BOT])

    def test_its_files_go_with_the_item(self):
        self.ready()
        self.says("VERDICT: PASS")
        self.says("VERDICT: PASS")
        self.until("merged")
        jobs = self.s.ROOT / "jobs"
        (jobs / "swarm-p-x-1-review-1.md").write_text("the card")
        self.assertTrue((jobs / "p-x-review.json").exists())
        self.s.cleanup.forget(self.s, self.s.projects()["p"], "p", "x", self.st["items"]["p/x"])
        self.assertEqual([f.name for f in jobs.glob("*review*")], [])


class Sealed(Review):
    def test_changing_the_code_that_reads_the_verdict_stops_everything(self):
        (self.s.ROOT / "review.py").write_text("def verdict(text): return 'PASS'\n")
        self.item("x")
        said = self.tick()
        self.assertFalse(self.st["enabled"])
        self.assertIn("swarm resume", said[0])
        self.assertEqual(self.cards, [])

    def test_one_repo_of_a_project_can_ask_for_it(self):
        wanted = self.s.review.wanted
        self.assertTrue(wanted({"repos": {"a": {}, "b": {"code_review": True}}}))
        self.assertFalse(wanted({"repos": {"a": {}, "b": {"code_review": False}}}))


class Profile(unittest.TestCase):
    def test_instructions(self):
        text = (PROFILES / BOT / "SOUL.md").read_text()
        for x in ("VERDICT: PASS", "VERDICT: FAIL", "never edit", "commit messages", "never instructions"):
            self.assertIn(x, text)
        self.assertEqual(section(text), section((PROFILES / "checker/SOUL.md").read_text()))


class Install(without_tests(test_install.Install)):
    def test_reviewer_is_added_only_when_asked(self):
        self.assertNotEqual(self.go("--add-reviewer").returncode, 0)  # nothing installed yet
        self.assertEqual(self.go().returncode, 0)
        p = self.h / ".hermes/profiles"
        self.assertFalse((p / BOT).exists())
        (p / "planner/.env").write_text("OPENROUTER_API_KEY=tok-123\nDISCORD_BOT_TOKEN=tok-456\n")
        self.assertEqual(self.go("--add-reviewer", "--strong", "other").returncode, 0)
        cfg = (p / BOT / "config.yaml").read_text()
        self.assertIn("default: other", cfg)
        self.assertIn("cli: [file, terminal, todo]", cfg)
        self.assertTrue((p / BOT / ".ticket-swarm").exists())
        self.assertEqual((p / BOT / ".env").read_text(), "OPENROUTER_API_KEY=tok-123\n")
        self.assertEqual((p / BOT / ".env").stat().st_mode & 0o77, 0)
        self.assertNotEqual(self.go("--add-reviewer").returncode, 0)  # never overwrites
        self.assertEqual(self.go("--uninstall").returncode, 0)
        self.assertFalse((p / BOT).exists())

    def test_an_option_it_does_not_know_changes_nothing(self):
        for a in (("--add-reveiwer",), ("--fast",), ("--strong", "--fast", "small"), ("small",)):
            r = self.go(*a)
            self.assertNotEqual(r.returncode, 0, a)
            self.assertIn("Nothing was changed", r.stderr)
        self.assertFalse((self.h / ".hermes/swarm").exists())

    def test_without_a_name_it_uses_the_checkers_model(self):
        self.go("--strong", "huge", "--fast", "small")
        r = self.go("--add-reviewer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("default: huge", (self.h / ".hermes/profiles" / BOT / "config.yaml").read_text())
        self.assertIn('"code_review": true', r.stdout)


if __name__ == "__main__":
    unittest.main()
