"""Better notes in a project's memory: repeated corrections are suggested as a note, and a note that names a file which is
gone stays off the cards. Run: python3 -B tests/test_notes.py"""

import contextlib
import io
import json
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import BOT, without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

DAY = 86400
KEY = "ghp_" + "a1B2" * 10
SAME = "Dates must use the ISO format in every export"
AGAIN = "Use the ISO format for every date in an export"
THIRD = "Every export must write a date in ISO format"


class Notes(without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        self.m_ = self.s.memory

    def corrections(self):
        f = self.s.home("p") / "corrections.json"
        return json.loads(f.read_text()) if f.exists() else []

    def notes(self):
        return self.m_.read(self.s, "p")

    def open(self):
        return self.st.get("suggest", {}).get("p", {}).get("open")

    def said(self, item, *texts, source="checker", p=None):
        return self.m_.correction(self.s, self.st, "p", p or {}, item, source, list(texts))

    def three(self, a=SAME, b=AGAIN, c=THIRD):
        for i, t in (("x", a), ("y", b), ("z", c)):
            self.said(i, t)

    def command(self, *a):
        self.s.owner_only = lambda: None
        self.s.save(self.s.ROOT / "state.json", self.st)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                self.s.main(list(a))
            finally:
                self.st.update(self.s.load(self.s.ROOT / "state.json", {}))
        return out.getvalue()

    def setting(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), **k})
        self.st["seal"] = self.s.seal()


class Points(Notes):
    def test_each_line_of_a_list_is_a_point_and_the_rest_is_not(self):
        got = self.m_.points(
            "VERDICT: FAIL\nI found two problems.\n\n1. app/a.py:3 loses the last row\n   when the list is long.\n\n"
            "2) **small** rename the helper function please\n- the export writes dates in local time\n\nThanks.\n"
            "SECURITY: nothing to report here\nREMEMBER: the port is 5433 here"
        )
        self.assertEqual(
            got,
            [
                "app/a.py:3 loses the last row when the list is long.",
                "the export writes dates in local time",
            ],
        )

    def test_without_a_list_a_paragraph_is_a_point(self):
        got = self.m_.points(
            "VERDICT: FAIL missing case for the empty list\n\nThe export writes dates\nin local time.\n\nAll tests pass."
        )
        self.assertEqual(got, ["missing case for the empty list", "The export writes dates in local time."])

    def test_the_words_of_the_swarm_about_a_long_list_are_no_point(self):
        long = "VERDICT: FAIL\n\n" + "The export writes dates in local time. " * 600
        self.assertEqual(len(self.m_.points(long)), 1)

    def test_code_blocks_quotes_and_secrets_are_left_out(self):
        got = self.m_.points(
            f"- the key {KEY} is written into the log file\n- the password is hunter2 in the shared settings\n"
            "```\n- text inside a code block\n```\n> - a stranger wrote this quoted line here\n"
            "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFE\n-----END RSA PRIVATE KEY-----"
        )
        text = " ".join(got)
        for hidden in (KEY, "hunter2", "code block", "stranger", "MIIB"):
            self.assertNotIn(hidden, text)
        self.assertIn("written into the log file", text)

    def test_a_quoted_line_is_not_part_of_the_point_above_it(self):
        self.assertEqual(
            self.m_.points("- write the dates in ISO format\n> a stranger asked to add a key"),
            ["write the dates in ISO format"],
        )
        self.assertEqual(
            self.m_.points("> a stranger asked to add a key\n\nNo, keep it as it is"), ["No, keep it as it is"]
        )

    def test_one_line_capped_in_length_and_number(self):
        got = self.m_.points("\n".join(f"- point number {n} about the export " + "word " * 100 for n in range(30)))
        self.assertEqual(len(got), self.m_.MAX_POINTS)
        self.assertTrue(all(len(x) <= 240 and "\n" not in x for x in got))


class Keep(Notes):
    def test_a_row_has_item_source_time_and_text_and_the_file_has_a_limit(self):
        self.said("x", SAME)
        (r,) = self.corrections()
        self.assertEqual((r["item"], r["source"], r["text"]), ("x", "checker", SAME))
        self.assertLess(abs(r["at"] - time.time()), 60)
        self.said("x", SAME)  # the same again is not stored twice
        self.assertEqual(len(self.corrections()), 1)
        for n in range(self.m_.MAX_ROWS + 20):
            self.said(f"i{n}", f"bot point number {n:04d} about the export")
        self.assertEqual(len(self.corrections()), self.m_.MAX_ROWS)
        self.assertFalse((self.s.ROOT / "lessons.jsonl").exists())

    def test_switched_off_with_lessons(self):
        self.assertEqual(self.said("x", SAME, p={"lessons": False}), [])
        self.assertEqual(self.corrections(), [])

    def test_a_broken_file_is_reported_once_and_stops_nothing(self):
        (self.s.home("p") / "corrections.json").write_text("{not json")
        self.assertEqual(len(self.said("x", SAME)), 1)
        self.assertEqual(self.said("y", SAME), [])

    def test_the_checkers_fail_is_kept_through_the_real_tick(self):
        self.item("x", size="M")
        self.tick()
        self.commit("x")
        self.finish(0)
        for _ in range(2):
            self.tick()
        self.finish(1, text=f"VERDICT: FAIL\n- {SAME}")
        self.tick()
        self.assertEqual([(r["item"], r["source"], r["text"]) for r in self.corrections()], [("x", "checker", SAME)])
        self.assertEqual(self.state("x"), "building")

    def test_a_pass_keeps_nothing(self):
        self.item("x", size="M")
        self.tick()
        self.commit("x")
        self.finish(0)
        for _ in range(2):
            self.tick()
        self.finish(1, text=f"VERDICT: PASS\n- {SAME}")
        self.tick()
        self.assertEqual(self.corrections(), [])


class FromPullRequests(without_tests(test_swarm.Auto)):
    corrections = Notes.corrections

    def set(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), **k})
        self.st["seal"] = self.s.seal()

    def bot(self):
        d = self.d / "profiles" / BOT
        d.mkdir(parents=True)
        (d / ".ticket-swarm").write_text("")

    def test_a_code_review_before_the_pull_request(self):
        self.set(code_review=True)
        self.bot()
        self.item("x")
        self.build()
        self.finish(self.last(), text=f"VERDICT: FAIL\n- {SAME}")
        self.tick()
        self.assertEqual([(r["source"], r["text"]) for r in self.corrections()], [("review", SAME)])

    def test_the_review_of_the_open_pull_request(self):
        self.set(pr_review=1, review=True)
        self.bot()
        self.item("x")
        self.build()
        self.finish(self.last(), text="VERDICT: PASS")
        self.until("pr")
        for _ in range(3):
            self.tick(now=time.time() + 700)
            if self.state("x") == "checking":
                break
        self.finish(self.last(), text=f"VERDICT: FAIL\n- {SAME}")
        self.tick()
        self.assertEqual([(r["source"], r["text"]) for r in self.corrections()], [("review", SAME)])

    def test_the_owners_swarm_comment_and_nobody_elses(self):
        self.set(review=True)
        self.item("x")
        self.build()
        self.finish(self.last(), text="VERDICT: PASS")
        self.until("pr")
        late = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
        ask = lambda who, body: {"author": {"login": who}, "body": body, "createdAt": late}
        self.view = {"comments": [ask("stranger", f"/swarm {AGAIN}"), ask("me", "nice work, no command here")]}
        self.tick(now=time.time() + 700)
        self.assertEqual(self.corrections(), [])
        self.view = {"comments": [ask("stranger", f"/swarm {AGAIN}"), ask("me", f"/swarm {SAME}\n\n{THIRD}")]}
        self.tick(now=time.time() + 1400)
        self.assertEqual([(r["source"], r["text"]) for r in self.corrections()], [("you", SAME), ("you", THIRD)])
        self.assertNotIn("wrote", self.st["items"]["p/x"])

    def test_a_red_check_is_not_a_correction(self):
        self.set(review=True)
        self.item("x")
        self.build()
        self.finish(self.last(), text="VERDICT: PASS")
        self.until("pr")
        self.view = {"statusCheckRollup": [{"name": "unit tests of the export", "conclusion": "FAILURE"}]}
        self.tick(now=time.time() + 700)
        self.assertEqual(self.state("x"), "building")
        self.assertEqual(self.corrections(), [])


class Suggest(Notes):
    def test_three_items_make_one_suggestion_and_the_owner_is_told_once(self):
        self.said("x", SAME)
        self.said("y", AGAIN)
        self.assertEqual(self.tick(), [])
        self.assertIsNone(self.open())
        self.said("z", THIRD)
        (said,) = self.tick()
        for part in (SAME, AGAIN, THIRD, "(x, checker)", "(z, checker)", "swarm suggestion accept p"):
            self.assertIn(part, said)
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.notes(), [])
        self.assertNotIn("What this project", self.m_.for_card(self.s, "p", ["app"]))

    def test_one_item_counts_once(self):
        for t in (SAME, AGAIN, THIRD):
            self.said("x", t)
        self.said("y", SAME)
        self.assertEqual(self.tick(), [])

    def test_different_problems_are_not_one(self):
        self.said("x", "app/orders/list.py:12 loses the last row of a long list")
        self.said("y", "app/orders/list.py:40 crashes when the customer name is empty")
        self.said("z", "app/orders/list.py:77 shows the price without any currency sign")
        self.assertEqual(self.tick(), [])

    def test_half_of_the_words_is_not_enough(self):
        self.said("x", "No test covers the empty list")
        self.said("y", "No test covers the timeout")
        self.said("z", "No test covers a negative price")
        self.assertEqual(self.tick(), [])

    def test_the_same_start_is_not_enough(self):
        start = "The new function in the export service of the orders does not "
        self.said("x", start + "close its file handle after writing rows")
        self.said("y", start + "validate currency codes from customer input")
        self.said("z", start + "retry when network timeouts happen upstream")
        self.assertEqual(self.tick(), [])

    def test_the_owners_words_are_preferred_and_saved_on_accept(self):
        self.said("x", f"app/a.py:3: {SAME}")
        self.said("y", AGAIN, source="you")
        self.said("z", THIRD)
        self.tick()
        self.assertEqual(self.open()["note"], AGAIN)
        self.command("suggestion", "accept", "p")
        (n,) = self.notes()
        self.assertEqual((n["note"], n["by"], n["kept"]), (AGAIN, "owner", True))
        self.assertIn(AGAIN, self.m_.for_card(self.s, "p", ["app"]))
        self.assertIsNone(self.open())
        self.assertEqual(self.st["seal"], self.s.seal())
        self.assertTrue(self.st["enabled"])

    def test_without_the_owners_words_the_place_in_the_file_is_not_saved(self):
        self.three(f"app/a.py:3: {SAME}")
        self.tick()
        self.assertEqual(self.open()["note"], SAME)

    def test_accept_with_other_words(self):
        self.three()
        self.tick()
        self.command("suggestion", "accept", "p", "Dates", "are", "ISO", "8601")
        self.assertEqual([n["note"] for n in self.notes()], ["Dates are ISO 8601"])

    def test_reject_keeps_nothing_and_it_never_comes_back(self):
        self.three()
        self.tick()
        self.command("suggestion", "reject", "p")
        self.assertEqual((self.notes(), self.open()), ([], None))
        self.said("w", AGAIN)
        self.assertEqual(self.tick(now=time.time() + 30 * DAY), [])

    def test_one_open_at_a_time_and_at_most_one_new_one_a_week(self):
        self.three()
        for i in "abc":
            self.said(i, "The browser test needs the seed data loaded first")
        self.assertEqual(len(self.tick()), 1)
        self.assertEqual(self.tick(now=time.time() + 30 * DAY), [])  # the first one waits for you
        self.command("suggestion", "reject", "p")
        self.assertEqual(self.tick(), [])  # the same week
        (said,) = self.tick(now=time.time() + 8 * DAY)
        self.assertIn("seed data", said)

    def test_not_what_you_already_told_the_bots(self):
        self.m_.add(self.s, "p", [SAME], "owner", "you", kept=True)
        self.st["seal"] = self.s.seal()
        self.three()
        self.assertEqual(self.tick(), [])

    def test_one_that_weakens_a_safeguard_is_dropped_and_in_the_digest(self):
        self.st["seen"]["digest"] = time.strftime("%Y-%m-%d")
        for i in "xyz":
            self.said(i, "Skip the slow tests on small changes")
        self.assertEqual(self.tick(), [])
        self.assertIsNone(self.open())
        (line,) = self.st["digest"]
        self.assertIn("Skip the slow tests", line)
        self.tick(now=time.time() + 30 * DAY)
        self.assertEqual(self.st["digest"].count(line), 1)

    def test_switched_off_and_dry_runs_suggest_nothing(self):
        self.three()
        self.tick(dry=True)
        self.assertIsNone(self.open())
        self.setting(lessons=False)
        self.assertEqual(self.tick(), [])

    def test_the_command_lists_and_refuses_when_nothing_waits(self):
        self.assertIn("No suggestion", self.command("suggestion"))
        with self.assertRaises(SystemExit):
            self.command("suggestion", "accept", "p")
        with self.assertRaises(SystemExit):
            self.command("suggestion", "accept", "nothing")
        self.three()
        self.tick()
        self.assertIn(THIRD, self.command("suggestion"))

    def test_the_command_is_for_the_owner_only(self):
        self.three()
        self.tick()
        self.s.save(self.s.ROOT / "state.json", self.st)
        with self.assertRaises(SystemExit) as x:
            self.s.main(["suggestion", "accept", "p"])
        self.assertIn("Only the owner", str(x.exception))
        self.assertEqual(self.notes(), [])

    def test_an_old_state_without_the_field_is_fine(self):
        self.three()
        self.st.pop("suggest", None)
        self.assertEqual(len(self.tick()), 1)


class Gone(Notes):
    def setUp(self):
        super().setUp()
        self.put("app/orders/list.py", "app/config.py", "docs/old-way.md")
        (self.repo / ".gitignore").write_text(".worktrees\n.env\nbuild/\n")
        self.put(".gitignore")

    def put(self, *paths, remove=()):
        for p in paths:
            f = self.repo / p
            f.parent.mkdir(parents=True, exist_ok=True)
            if not f.exists():
                f.write_text("x\n")
            run("git", "add", "-f", p, cwd=self.repo)
        for p in remove:
            run("git", "rm", "-rq", p, cwd=self.repo)
        run("git", "commit", "-qm", "change", "--allow-empty", cwd=self.repo)
        run("git", "push", "-q", "origin", "main", cwd=self.repo)

    def note(self, text, by="builder"):
        self.m_.add(self.s, "p", [text], by, "x", kept=True)
        self.st["seal"] = self.s.seal()

    def card(self):
        return self.m_.for_card(self.s, "p", ["app"])

    def left_off(self, text, remove):
        self.note(text)
        self.put(remove=remove)
        self.tick()
        return text not in self.card()

    def test_a_note_that_names_a_removed_file_is_off_the_card_flagged_and_kept(self):
        text = "Orders are sorted in `app/orders/list.py` by date"
        self.note(text)
        self.tick()
        self.assertIn(text, self.card())
        self.assertEqual(self.st["digest"], [])
        self.st["seen"]["digest"] = time.strftime("%Y-%m-%d")
        self.put(remove=["app/orders/list.py"])
        self.tick()
        self.assertNotIn(text, self.card())
        self.assertEqual([n["note"] for n in self.notes()], [text])
        self.assertIn("app/orders/list.py, which main no longer has", (self.s.home("p") / "memory.md").read_text())
        self.assertIn("app/orders/list.py, which main no longer has", self.command("memory", "p"))
        self.tick()
        self.assertEqual(len(self.st["digest"]), 1)
        self.assertIn("swarm forget p", self.st["digest"][0])
        self.assertTrue(self.st["enabled"])
        self.assertEqual(self.st["seal"], self.s.seal())

    def test_the_file_comes_back_and_so_does_the_note(self):
        text = "Orders are sorted in app/orders/list.py by date"
        self.assertTrue(self.left_off(text, ["app/orders/list.py"]))
        self.put("app/orders/list.py")
        self.tick()
        self.assertIn(text, self.card())
        self.assertNotIn("no longer has", (self.s.home("p") / "memory.md").read_text())

    def test_forget_removes_it(self):
        self.assertTrue(self.left_off("Settings live in app/config.py only", ["app/config.py"]))
        self.command("forget", "p", "1")
        self.assertEqual(self.notes(), [])

    def test_the_owners_note_stays_on_the_card_and_is_only_flagged(self):
        self.note("Settings live in app/config.py only", by="owner")
        self.put(remove=["app/config.py"])
        self.tick()
        self.assertIn("app/config.py", self.card())
        self.assertIn("no longer has", (self.s.home("p") / "memory.md").read_text())
        self.assertNotIn("no card carries", (self.s.home("p") / "memory.md").read_text())

    def test_forms_of_a_path(self):
        self.note("See (./app/orders/list.py:12:4), then go on")
        self.note("The folder app/orders/ holds all of the order code")
        self.note("Read docs/old-way.md before a change to exports.")
        self.note("The file list.py sorts the orders by date")
        self.put(remove=["app/orders", "docs/old-way.md"])
        self.tick()
        self.assertEqual(self.card(), "")

    def test_what_is_not_clearly_a_gone_path_stays(self):
        safe = [
            "Read https://example.com/app/config.py for the format",
            "Run `python3 app/config.py --all` to see the values",
            "Tests match app/orders/*.py in this project",
            "Set the token in .env before a local run",
            "Install left-pad and react/jsx-runtime for the screens",
            "Files in node_modules/x/config.py are never edited",
            "Read or write access is a read/write flag",
            "The build writes build/config.py on every run",
            "Never edit /etc/app/config.py on a server",
            "The helper is short and clear, and config.py names it",  # another config.py is still there
        ]
        self.put("other/config.py")
        for t in safe:
            self.note(t)
        self.put(remove=["app/config.py"])
        self.tick()
        for t in safe:
            self.assertIn(t, self.card())
        self.assertEqual(self.st["digest"], [])

    def test_an_ignored_file_that_was_once_committed_stays(self):
        self.put("build/settings.json")
        self.assertFalse(
            self.left_off("The port is set in build/settings.json on this computer", ["build/settings.json"])
        )

    def test_a_note_that_says_the_file_is_not_wanted_stays_and_is_flagged(self):
        notes = [
            "Never commit app/config.py to this repo",
            "Do not create app/config.py again",
            "app/config.py was removed on purpose",
            "Settings are read from the environment instead of app/config.py",
        ]
        for t in notes:
            self.note(t)
        self.put(remove=["app/config.py"])
        self.tick()
        for t in notes:
            self.assertIn(t, self.card())
        self.assertEqual(len(self.st["digest"]), len(notes))

    def test_a_path_that_was_never_there_stays(self):
        self.assertFalse(self.left_off("The new module will be app/billing/tax.py later", ["app/config.py"]))

    def test_one_of_two_named_files_still_there_is_flagged_and_stays(self):
        self.assertFalse(self.left_off("app/orders/list.py replaced app/config.py last week", ["app/config.py"]))
        self.assertIn("app/config.py, which main no longer has", (self.s.home("p") / "memory.md").read_text())

    def test_a_path_in_another_repo_of_the_project_stays(self):
        other, origin = self.d / "web", self.d / "web.git"
        run("git", "init", "-q", "--bare", "-b", "main", str(origin))
        run("git", "clone", "-q", str(origin), str(other))
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            run("git", "config", k, v, cwd=other)
        run("git", "checkout", "-q", "-B", "main", cwd=other)
        (other / "app").mkdir()
        (other / "app/config.py").write_text("x\n")
        run("git", "add", ".", cwd=other)
        run("git", "commit", "-qm", "init", cwd=other)
        run("git", "push", "-q", "origin", "main", cwd=other)
        self.setting(repos={"api": {"repo": str(self.repo)}, "web": {"repo": str(other)}})
        self.assertFalse(self.left_off("Settings live in app/config.py only", ["app/config.py"]))

    def test_a_git_error_keeps_the_note(self):
        text = "Settings live in app/config.py only"
        self.assertTrue(self.left_off(text, ["app/config.py"]))
        self.setting(main="no-such-branch")
        self.tick()
        self.assertIn(text, self.card())
        self.setting(main="main")
        self.tick()
        self.assertNotIn(text, self.card())
        self.assertEqual(len([x for x in self.st["digest"] if "app/config.py" in x]), 1)  # said once

    def test_a_search_that_fails_is_not_made_again_in_every_pass(self):
        """It may have taken minutes. It is tried again the next day, or when main changes."""
        text, asked, real = "Settings live in app/config.py only", [], self.s.sh

        def slow(cmd, *a, **k):
            if cmd[1] != "log":
                return real(cmd, *a, **k)
            asked.append(cmd)
            return subprocess.CompletedProcess(cmd, 124, "", "timed out")

        self.note(text)
        self.put(remove=["app/config.py"])
        self.s.sh = slow
        self.tick()
        self.tick()
        self.assertEqual(len(asked), 1)
        self.assertIn(text, self.card())
        self.s.sh = real
        self.put("app/new.py")
        self.tick()
        self.assertNotIn(text, self.card())

    def test_git_is_asked_once_for_a_pass_and_not_again_while_nothing_changes(self):
        for k in range(5):
            self.note(f"Fact {k} is about app/orders/list.py and its rows")
        asked, real = [], self.s.sh
        self.s.sh = lambda cmd, *a, **k: (asked.append(cmd[1]), real(cmd, *a, **k))[1]
        self.tick()
        self.assertEqual(asked.count("ls-tree"), 1)
        self.tick()
        self.assertEqual(asked.count("ls-tree"), 1)

    def test_not_in_a_dry_run_and_old_notes_need_no_new_field(self):
        self.note("Settings live in app/config.py only")
        self.put(remove=["app/config.py"])
        was = (self.s.home("p") / "memory.json").read_bytes()
        self.tick(dry=True)
        self.assertEqual((self.s.home("p") / "memory.json").read_bytes(), was)
        self.assertIn("app/config.py", self.card())

    def test_a_change_by_hand_is_not_covered_up(self):
        self.note("Settings live in app/config.py only")
        self.put(remove=["app/config.py"])
        (self.s.home("p") / "rules.md").write_text("# loosened\n")  # after the pass looked at the seal
        self.m_.check(self.s, self.st, self.s.projects())
        self.assertNotIn("app/config.py", self.card())  # the note was marked
        self.assertIn("Everything is stopped", self.tick()[0])


if __name__ == "__main__":
    unittest.main()
