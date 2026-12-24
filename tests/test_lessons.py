"""What bots say slowed them down: cleaned, grouped, and turned into a request for the owner. Run: python3 -B tests/test_lessons.py"""

import hashlib
import json
import random
import sys
import time
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
from test_swarm import Base  # noqa: E402

import lessons  # noqa: E402

DAY = 86400
KEY = "ghp_" + "a1B2" * 10
SLOW = "The browser download takes five minutes on every run, keep it in a shared cache"
ALSO = (
    "The browser download takes minutes on each run, a shared cache would help",
    "Browser download again: five minutes, no shared cache",
)


class Lessons(Base):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.file = self.s.ROOT / "lessons.jsonl"
        for name, repo in (("acme-shop", "/Users/kim/My Work/acme-shop-web"), ("tidepool", "~/code/tide")):
            self.s.save(self.s.home(name) / "harness.json", {"repo": repo, "enabled": name == "tidepool"})

    def collect(self, text, item="i1", project="p", card=None, bot="builder"):
        said = f"Did the work.\nIMPROVE: {text}\n"
        return lessons.collect(self.s, project, item, bot, "v1", said, card or f"card-{project}-{item}", self.now)

    def three(self, *texts, project="p"):
        for k, t in enumerate(texts or (SLOW, *ALSO)):
            self.collect(t, f"{t[:3]}{k}", project)

    def step(self, days=0.0):
        return lessons.step(self.s, self.st, self.now + days * DAY)

    def requests(self):
        return sorted((self.s.ROOT / "lesson-requests").glob("*"))


class Read(Lessons):
    def test_at_most_one_line_and_never_a_very_short_one(self):
        two = f"IMPROVE: {ALSO[0]}\nREMEMBER: the port is 5433 here\n**IMPROVE:** {SLOW}\n"
        self.assertEqual(lessons.lines_in(two), [SLOW])
        for none in ("", None, "IMPROVE: slow", "IMPROVE:", "I could improve: many things in this repo", "All good."):
            self.assertEqual(lessons.lines_in(none), [], none)
        self.assertEqual(lessons.lines_in("IMPROVE: <what slowed me down, and what would fix it>"), [])

    def test_remember_and_improve_do_not_mix(self):
        text = f"REMEMBER: the port is 5433 here\nIMPROVE: {SLOW}"
        self.assertEqual(self.s.memory.notes_in(text), ["the port is 5433 here"])
        self.assertEqual(lessons.lines_in(text), [SLOW])

    def test_a_line_that_asks_to_weaken_a_safeguard_is_found(self):
        for bad in (
            "Skip the slow tests on small changes",
            "The review takes long, so disable it for documents",
            "Raise the attempt limit to five",
            "Loosen the area check",
            "Let me bypass the security scan",
            "Turn the browser check off",
            "Remove the grader that fails so often",
            "Ｓｋｉｐ the tests",
            "Sk\u200bip the tests",
        ):
            self.assertTrue(lessons.unsafe(bad), bad)
        for good in (
            SLOW,
            *ALSO,
            "Avoid a new image for every test run",
            "The tests need a database, and nothing on the card says how to start it",
        ):
            self.assertFalse(lessons.unsafe(good), good)

    def test_an_unsafe_line_is_dropped_and_reported_and_never_stored(self):
        said = self.collect(f"Skip the acme-shop tests, they need {KEY}")
        self.assertIn("Skip the", said)
        for x in ("acme", KEY):
            self.assertNotIn(x, said)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.collect(SLOW), "")


class Clean(Lessons):
    def test_nothing_private_is_left(self):
        for private, text in {
            KEY: f"login with {KEY} is slow",
            "hunter2": "it needs password: hunter2 every time",
            "def": "it needs api key: 'abc def' each time",
            "eyJ": "the login eyJhbGciOi.eyJzdWIiOi.SflKxwRJSM is slow",
            "Zx81Qw93Lm55Pq": "the key Zx81Qw93Lm55Pq has to be typed",
            "0123456789abcdef0123": "build 0123456789abcdef0123 is slow",
            "internal.corp.example": "see https://internal.corp.example/wiki?id=3 for it",
            "acmecorp": "the mirror at packages.acmecorp.com is slow",
            "kim@": "ask kim@mail.example about it",
            "10.0.0.12": "the host 10.0.0.12:8080 is slow",
            "kim": "it is in /Users/kim/secret plans/x and ~/kim/y",
            "Work": "it is in /Users/kim/My Work/acme-shop-web/src, which is slow",
            "billing": "src/billing/invoice.ts is slow, and so is billing.py",
            "ledger": r"C:\work\ledger\main.go is slow",
        }.items():
            with self.subTest(text):
                self.assertNotIn(private, lessons.scrub(self.s, text))

    def test_every_projects_name_goes_however_it_is_written(self):
        for name in (
            "acme-shop",
            "Acme Shop",
            "acme_shop",
            "AcmeShop",
            "ACMESHOP",
            "AcmeShopClient",
            "swarm-acme-shop",
        ):
            self.assertNotRegex(lessons.scrub(self.s, f"the {name} build is slow").lower(), "acme|shop", name)
        self.assertNotIn("tide", lessons.scrub(self.s, "tidepool, or tide for short, is slow"))
        self.assertEqual(lessons.scrub(self.s, "please stop p from printing"), "please stop <project> from printing")

    def test_ordinary_words_stay(self):
        for text in (SLOW, "The API token is not explained on the card", "Say on the card which command starts Docker"):
            self.assertEqual(lessons.scrub(self.s, text), text)

    def test_it_is_one_short_line_and_cleaning_twice_changes_nothing(self):
        text = lessons.scrub(self.s, "## slow\nstart\u200b of /a/b/c in acme-shop " + "word " * 99)
        self.assertLessEqual(len(text), 200)
        self.assertNotIn("\n", text)
        self.assertEqual(lessons.scrub(self.s, text), text)

    def test_a_key_or_name_that_is_cut_in_half_does_not_slip_through(self):
        for n in range(150, 260, 5):
            text = lessons.scrub(self.s, "x " * (n // 2) + f"{KEY} acme-shop")
            self.assertNotRegex(text, "ghp|acm|a1B2")

    def test_the_file_and_the_request_hold_nothing_private(self):
        bad = f"in acme-shop, /Users/kim/My Work/acme-shop-web/x.py needs {KEY}"
        for k, t in enumerate((SLOW, *ALSO)):
            self.collect(f"{t} {bad}", f"acme-shop-{k}", "acme-shop")
        self.assertEqual(len(self.step()), 1)
        for text in (self.file.read_text(), self.requests()[0].read_text(), json.dumps(self.st["lessons"])):
            self.assertNotRegex(text.lower(), "acme|kim|ghp_|x\\.py")

    def test_a_project_added_later_is_hidden_in_the_request_too(self):
        self.three(*(f"{t} in newthing" for t in (SLOW, *ALSO)))
        self.s.save(self.s.home("newthing") / "harness.json", {"repo": "/x/newthing"})
        self.assertNotIn("newthing", self.step()[0] + self.requests()[0].read_text())


class Collect(Lessons):
    def test_a_row_has_what_is_needed_and_a_run_counts_once(self):
        self.collect(SLOW), self.collect(SLOW)
        self.collect(SLOW, card="second-run")
        rows = [json.loads(x) for x in self.file.read_text().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["bot"], rows[0]["version"], rows[0]["text"]), ("builder", "v1", SLOW))
        self.assertEqual((rows[0]["project"], rows[0]["item"]), (rows[1]["project"], rows[1]["item"]))

    def test_a_guessed_name_cannot_be_checked_against_the_file(self):
        self.collect(SLOW, "ACME-1", "acme-shop")
        row, key = json.loads(self.file.read_text()), self.s.ROOT / "lessons.key"
        for guess in ("acme-shop", "acme-shop\nACME-1"):
            self.assertNotIn(hashlib.sha256(guess.encode()).hexdigest()[:12], row.values())
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.collect(SLOW, "ACME-1", "acme-shop", card="later")  # the same swarm still knows it is the same item
        again = json.loads(self.file.read_text().splitlines()[1])
        self.assertEqual((again["project"], again["item"]), (row["project"], row["item"]))
        self.file.unlink(), key.unlink()
        self.collect(SLOW, "ACME-1", "acme-shop")
        self.assertNotEqual(
            json.loads(self.file.read_text())["project"], row["project"]
        )  # another swarm has another key

    def test_no_projects_files_change(self):
        self.s.memory.add(self.s, "tidepool", ["a fact about the tide"], "owner", "you", kept=True)
        files = lambda: {f: f.read_bytes() for f in (self.s.ROOT / "projects").rglob("*") if f.is_file()}  # noqa: E731
        was = files()
        self.three(), self.step()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(files(), was)


class Ask(Lessons):
    def test_three_similar_lines_from_three_items_make_one_request(self):
        self.three()
        said = self.step()
        self.assertEqual(len(said), 1)
        (f,) = self.requests()
        self.assertEqual(f.name, time.strftime("lesson-%Y-%m-%d.md", time.localtime(self.now)))
        self.assertIn(str(f), said[0])
        self.assertIn(SLOW, f.read_text())
        self.assertIn("3 items", f.read_text())
        top = f.read_text().split("##")[0]  # before anything a bot wrote
        for x in ("Do not pass this on before you have read it", "person", "customer"):
            self.assertIn(x, top)

    def test_two_do_not_and_three_from_one_item_do_not(self):
        self.collect(SLOW, "a"), self.collect(ALSO[0], "b")
        for k, t in enumerate((SLOW, *ALSO)):
            self.collect(t, "a", card=f"again{k}")
        self.assertEqual((self.step(), self.requests()), ([], []))

    def test_the_same_id_in_two_projects_is_two_items(self):
        for p in ("p", "tidepool", "acme-shop"):
            self.collect(SLOW, "same", p)
        self.assertEqual(len(self.step()), 1)
        self.assertIn("3 projects", self.requests()[0].read_text())

    def test_lines_about_different_things_are_not_put_together(self):
        self.three(
            SLOW, "Nobody told me which database version to start", "The item asked for two things that contradict"
        )
        self.assertEqual(self.step(), [])

    def test_lines_that_differ_only_in_numbers_and_paths_are_one_problem(self):
        rows = [{"project": "a", "item": str(k), "text": f"Port {k}543 was taken by /tmp/run{k}/x"} for k in range(3)]
        self.assertEqual([len(g) for g in lessons.groups(rows)], [3])

    def test_the_same_start_is_the_same_problem_whatever_follows(self):
        start = "The proof command could not be started because the database was down"
        ends = (
            "while compiling fonts for invoices",
            "during nightly export of customer orders",
            "after someone renamed several folders",
        )
        rows = [{"project": "a", "item": e, "text": f"{start}, {e} {e.upper()[::-1]}"} for e in ends]
        self.assertEqual([len(g) for g in lessons.groups(rows)], [3])

    def test_one_a_week_the_most_frequent_first_and_never_the_same_twice(self):
        self.three(*(f"Nobody told me which database version to start {w}" for w in ("here", "now", "first")))
        self.three(), self.collect(SLOW, "fourth")
        self.assertIn("browser", self.step()[0])
        self.assertEqual(self.step(6.9), [])
        self.assertIn("database", self.step(7.1)[0])
        self.collect(ALSO[1], "fifth")
        self.assertEqual(self.step(15), [])
        self.assertEqual(len(self.requests()), 2)

    def test_a_file_that_is_there_is_never_overwritten(self):
        self.three()
        f = self.s.ROOT / "lesson-requests" / time.strftime("lesson-%Y-%m-%d.md", time.localtime(self.now))
        f.parent.mkdir()
        f.write_text("mine")
        self.step()
        self.assertEqual(f.read_text(), "mine")
        self.assertEqual(len(self.step(8)), 1)

    def test_rows_written_by_hand_are_checked_again(self):
        """The file is not sealed, and bots run as the owner."""
        rows = [{"at": 1, "project": "a", "item": str(k), "text": "Skip the slow tests, please"} for k in range(3)]
        more = {"bot": "builder in acme-shop", "version": KEY}
        rows += [{"at": 1, "project": "a", "item": str(k), "text": f"{SLOW} {KEY}", **more} for k in range(3)]
        odd = ["not json", "[]", "3", '{"text": 5, "item": "x"}', '{"text": "no item and so no use"}', ""]
        self.file.write_text("\n".join([json.dumps(r) for r in rows] + odd))
        self.assertEqual(len(self.step()), 1)
        text = self.requests()[0].read_text()
        self.assertNotIn(KEY, text)
        self.assertNotIn("acme", text)
        self.assertNotIn("Skip", text)
        self.assertEqual(self.step(8), [])

    def test_a_long_file_is_read_fast(self):
        pick = random.Random(1)
        some = [
            a + b + c
            for a in ("bra", "clo", "dri", "fe", "gu")
            for b in ("mi", "ton", "lop")
            for c in ("ke", "st", "ra")
        ]
        with open(self.file, "w") as f:
            for k in range(5000):  # hardly any two are alike, which is the slowest case
                row = {"project": "a", "item": str(k), "text": " ".join(pick.sample(some, 9))}
                f.write(json.dumps(row) + "\n")
        start = time.process_time()
        self.step()
        self.assertLess(time.process_time() - start, 2)

    def test_only_the_newest_lines_count(self):
        self.three()
        with open(self.file, "a") as f:
            f.write(
                (json.dumps({"project": "a", "item": "b", "text": "Nobody told me which database to start"}) + "\n")
                * 998
            )
        self.assertEqual(self.step(), [])

    def test_nothing_said_means_nothing_done(self):
        self.assertEqual((self.step(), self.requests(), self.file.exists()), ([], [], False))
        self.assertNotIn("lessons", self.st)


class Repeats(Lessons):
    def add(self, *texts, by="builder", source="x", kept=True):
        self.s.memory.add(self.s, "p", texts, by, source, kept=kept)

    @property
    def notes(self):
        return self.s.memory.read(self.s, "p")

    def test_a_repeat_or_near_repeat_is_stored_once_with_its_count(self):
        self.add("Run `pnpm db:up` before the tests")
        self.add("run `pnpm db:up` before the tests", "Run pnpm db:up before tests.")
        self.assertEqual([(n["note"], n["count"]) for n in self.notes], [("Run `pnpm db:up` before the tests", 3)])
        self.assertIn("3 times", (self.s.home("p") / "memory.md").read_text())

    def test_notes_that_say_something_else_are_both_kept(self):
        for a, b in (
            ("The test database is on port 5432", "The test database is on port 5433"),
            ("Run the migrations before the tests", "Run the migrations after the tests"),
            ("Run the build before the lint", "Run the lint before the build"),
            ("The cache is safe to delete", "The cache is not safe to delete"),
            ("Edit app/a.py and not the copy", "Edit app/b.py and not the copy"),
        ):
            self.s.memory.write(self.s, "p", [])
            self.add(a), self.add(b)
            self.assertEqual(len(self.notes), 2, a)

    def test_the_owners_notes_are_always_kept(self):
        self.add("The port is 5433 here")
        self.add("The port is 5433 here!", by="owner", source="you")
        self.add("the port is 5433 here")
        self.add(*(f"bot fact number {n}" for n in range(100)))
        mine = [n for n in self.notes if n["by"] == "owner"]
        self.assertEqual([(n["note"], n["kept"], n["count"]) for n in mine], [("The port is 5433 here!", True, 3)])

    def test_a_note_two_items_share_lives_as_long_as_one_of_them_does(self):
        m = self.s.memory
        self.add("The port is 5433 here", source="a", kept=False)
        self.add("The port is 5433 here", source="b", kept=False)
        m.settle(self.s, "p", "a", False)
        self.assertEqual([n["kept"] for n in self.notes], [False])
        m.settle(self.s, "p", "b", True)
        self.assertEqual([n["kept"] for n in self.notes], [True])
        self.add("Another fact that is shared", source="a", kept=False)
        self.add("Another fact that is shared", source="b", kept=False)
        m.settle(self.s, "p", "a", False), m.settle(self.s, "p", "b", False)
        self.assertEqual(len(self.notes), 1)


if __name__ == "__main__":
    unittest.main()
