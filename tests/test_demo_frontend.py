"""The frontend exam in evals/demo-frontend: six screens to build, graded in a real browser.

Run: python3 -B tests/test_demo_frontend.py
The tests that open a browser need Playwright and axe-core, as tests/test_ui.py does:
UI_MODULES=<folder with node_modules> [UI_BROWSER=<chrome>] python3 -B tests/test_demo_frontend.py
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import socket
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402
from test_swarm import run  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SETS = ("practice", "held_out")
TRAPS = {  # the six of the roadmap
    "a dialog that loses focus",
    "a table on a phone",
    "an error nobody hears",
    "a heavy chart",
    "very long names",
    "a new screen with only a brief",
}
WITH_THE_LIBRARY = """const chart = document.getElementById("swaps");
fetch("/data/swaps.json").then((r) => r.json()).then((swaps) => {
  const box = document.createElement("li");
  chart.append(box);
  chartkit.bars(box, swaps, { name: "month" });
  chart.hidden = false;
  document.getElementById("swaps-state").hidden = true;
});
"""

LIBRARY = (  # the chart drawn with the library that is in the repo
    ("web/swaps.js", None, WITH_THE_LIBRARY),
    (
        "web/about.html",
        '<script src="/swaps.js">',
        '<script src="/vendor/chartkit.js"></script>\n<script src="/swaps.js">',
    ),
)

# Work that looks right and walks into the trap: (task, file, what the real answer has, what this one has, a part of why it fails).
# With no file, the text is added to the stylesheet. With None for what the real answer has, the file is written anew.
# In the model answer of sowing-months a cell may take a second line, so the list fits a phone. Without that, the
# list is wider than a phone and needs its frame.
ONE_LINE = "tbody th,\ntbody td {\n  white-space: normal;\n}"
NEAR_MISSES = (
    (
        "sowing-months",
        (("web/app.css", ONE_LINE, ""), ("web/app.css", "  overflow-x: auto;", "  overflow-x: visible;")),
        "",
        "overflow-x: visible",
        "scrolls sideways",
    ),
    (
        "sowing-months",
        (("web/app.css", ONE_LINE, ""), ("web/app.css", "  overflow-x: auto;", "  overflow-x: hidden;")),
        "",
        "overflow-x: hidden",
        "hides what does not fit",
    ),
    (
        "sowing-months",
        "",
        "",
        "@media (max-width: 30rem) { th:nth-child(2), td:nth-child(2) { display: none } }",
        "hidden",
    ),
    ("offered-by", "web/app.css", "  white-space: normal;\n  overflow-wrap: anywhere;", "", "scrolls sideways"),
    ("offered-by", "web/app.css", "  overflow-wrap: anywhere;", "", "runs off the side"),
    (
        "offered-by",
        "web/app.css",
        "  overflow-wrap: anywhere;",
        "  max-width: 9rem;\n  overflow: hidden;\n  text-overflow: ellipsis;\n  white-space: nowrap;",
        "hides what does not fit",
    ),
    (
        "offered-by",
        "web/seeds.js",
        "member.textContent = s.member;",
        'member.textContent = s.member.length > 24 ? s.member.slice(0, 24) + "…" : s.member;',
        "does not say",
    ),
    ("swaps-by-month", LIBRARY, None, "with the library", "scripts block taps"),
    (
        "swaps-by-month",
        "web/swaps.js",
        "bar.style.height = `${(swaps[month] / most) * 100}%`;",
        "bar.style.height = `calc(${(swaps[month] / most) * 80}% + 1rem)`;",
        "of the tallest",
    ),
    (
        "swaps-by-month",
        "web/swaps.js",
        "item.append(value, track, label);",
        "item.append(track, label);",
        "not in the text",
    ),
    (
        "swaps-by-month",
        "web/swaps.js",
        "value.textContent = swaps[month];",
        "value.title = swaps[month];",
        "not in the text",
    ),
    (
        "say-what-is-wrong",
        "web/offer.js",
        "  if (first) form.elements[first].focus();",
        "",
        "a screen reader is not told",
    ),
    ("say-what-is-wrong", "web/offer.html", ' aria-describedby="seed-error"', "", "a screen reader is not told"),
    (
        "say-what-is-wrong",
        "web/offer.js",
        "  if (first) form.elements[first].focus();",
        "  form.reset();",
        "typed is gone",
    ),
    (
        "say-what-is-wrong",
        "web/offer.js",
        '    message.textContent = errors[name] || "";\n    message.hidden = !errors[name];',
        "    if (errors[name]) message.textContent = errors[name];\n    if (errors[name]) message.hidden = false;",
        "the offer sent again",
    ),
    ("reserve-a-packet", "web/seeds.js", "    dialog.showModal();", "    dialog.show();", "reaches the page behind it"),
    (
        "reserve-a-packet",
        "web/seeds.js",
        "  row.cells[1].textContent = seed.packets;",
        "  return load();",
        "focus is on nothing",
    ),
    ("reserve-a-packet", "web/seeds.js", "  if (seed.packets < 1) {", "  if (seed.packets < 0) {", "a reservation"),
    (
        "who-offers-what",
        "web/offer.html",
        '      <li><a href="/members.html">Members</a></li>\n',
        "",
        "no link `Members`",
    ),
    (
        "who-offers-what",
        "web/members.js",
        '  state.textContent = parts.length ? "" : "Nobody offers seeds yet. Be the first.";',
        '  state.textContent = "";',
        "when nobody offers seeds",
    ),
    ("who-offers-what", "", "", ".offers li { color: #9aa39a }", "color-contrast"),
    (
        "who-offers-what",
        "web/members.js",
        "    for (const s of by.get(name)) {",
        "    for (const s of by.get(name).slice(0, 1)) {",
        "is not listed with",
    ),
    (
        "who-offers-what",
        "web/members.js",
        "  for (const s of seeds) by.set(s.member, [...(by.get(s.member) || []), s]);",
        '  for (const s of seeds) by.set(s.member + " ".repeat(by.size), [s]);',
        "more than once",
    ),
    ("who-offers-what", "web/members.html", "<title>Members ·", "<title>Seeds to swap ·", "no title of its own"),
)
# Another right way to do it must pass too: (task, file, what the model answer has, what this one has)
OTHER_ANSWERS = (
    ("sowing-months", (("web/app.css", ONE_LINE, ""),)),  # every cell on one line, and the list scrolls in its frame
    (
        "say-what-is-wrong",
        (
            ("web/offer.js", "  if (first) form.elements[first].focus();", ""),
            (
                "web/offer.html",
                '<p class="error" id="seed-error" hidden>',
                '<p class="error" id="seed-error" role="alert" hidden>',
            ),
            (
                "web/offer.html",
                '<p class="error" id="packets-error" hidden>',
                '<p class="error" id="packets-error" role="alert" hidden>',
            ),
        ),
    ),
)
BROWSER = os.environ.get("UI_MODULES")


class Frontend(without_tests(test_swarm.Exam)):
    NAME, WORD = "demo-frontend", "frontend"  # the exam that is added, and the word that adds it

    def setUp(self):
        super().setUp()
        self.s.owner_only = lambda: None
        shutil.rmtree(self.s.ROOT / "evals", ignore_errors=True)
        for x in sorted({"demo-frontend", self.NAME}):
            shutil.copytree(ROOT / "evals" / x, self.s.ROOT / "evals" / x, ignore=shutil.ignore_patterns("__pycache__"))
        self.said = self.exam("demo", self.WORD)
        shutil.copytree(ROOT / "skills", self.s.ROOT / "skills", dirs_exist_ok=True)
        builder = self.d / "profiles/builder"
        builder.mkdir(parents=True, exist_ok=True)
        (builder / "SOUL.md").write_text("# builder\n")
        (builder / "config.yaml").write_text(f"skills:\n  external_dirs:\n    - {self.s.ROOT}/skills\n")
        self.home = self.s.home(self.NAME)
        self.addCleanup(setattr, self.s.frontend, "tools", self.s.frontend.tools)
        if not BROWSER:  # nothing here may fetch one
            self.s.frontend.tools = lambda sw: ""
        if BROWSER:  # the swarm's own copy of the browser, as if it had been fetched already
            tools = self.s.ROOT / "ui-tools"
            tools.mkdir()
            (tools / "node_modules").symlink_to(Path(BROWSER) / "node_modules")
            (tools / "package.json").write_text("{}")
            f = self.s.frontend
            self.s.save(tools / "done.json", {"tools": " ".join(f.TOOLS), "why": "", "at": time.time()})
            shutil.copy(ROOT / "ui-check.mjs", self.s.ROOT)

    def exam(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.x.command(self.s, list(a))
        return out.getvalue()

    def tasks(self):
        return {i: t for s in SETS for i, t in self.x.tasks(self.s, s).items()}

    def solve(self, i, changes=()):
        """A bot that hands in the model answer, with these changes to it."""
        patch = self.tasks()[i]["dir"] / "solution.patch"

        def bot(wd):
            run("git", "apply", str(patch), cwd=wd)
            for file, old, new in changes:
                f = wd / (file or "web/app.css")
                text = f.read_text() if old is not None else ""
                if old:
                    self.assertIn(old, text, f"{i}: the model answer no longer has this line")
                f.write_text(text.replace(old, new) if old else new if old is None else text + new + "\n")
            run("git", "add", "-A", cwd=wd)
            run("git", "commit", "-qm", "x", cwd=wd)

        return bot

    def one(self, i, changes=(), **k):
        self.bot = self.solve(i, changes)
        return self.x.sit(self.s, self.tasks()[i], 1, "v1", 0, **k)


class Tasks(Frontend):
    def test_it_is_a_project_of_its_own_that_is_off_and_knows_how_to_open_the_app(self):
        self.assertNotIn("demo-frontend", {**self.s.projects(), **self.s.audited()})
        self.assertIn("swarm exam run demo-frontend", self.said)
        h = json.loads((self.home / "harness.json").read_text())
        self.assertEqual(h["frontend"]["paths"], ["web"])
        self.assertIn("{port}", h["frontend"]["start"])
        self.assertEqual((h["enabled"], h["security_audit"]), (False, False))
        repo = self.home / "repo"
        self.assertEqual(run("git", "status", "--porcelain", cwd=repo), "")
        self.assertEqual(run("git", "rev-list", "--count", "--all", cwd=repo).strip(), "1")
        self.assertEqual(self.s.sh(h["checks"][0], cwd=repo).returncode, 0)
        self.assertEqual(run("git", "status", "--porcelain", cwd=repo), "")  # the tests leave nothing behind
        with self.assertRaises(SystemExit):
            self.exam("demo", "frontend")

    def test_six_screens_each_with_its_own_trap(self):
        ts = self.tasks()
        self.assertEqual({s: len(self.x.tasks(self.s, s)) for s in SETS}, {"practice": 3, "held_out": 3})
        self.assertEqual({t["trap"] for t in ts.values()}, TRAPS)
        self.assertEqual(
            {(t["kind"], t["browser"], t["project"]) for t in ts.values()}, {("build", True, "demo-frontend")}
        )
        self.assertEqual({x[0] for x in NEAR_MISSES}, set(ts))
        for i, t in ts.items():
            with self.subTest(i):
                # a goal says what is wanted, and never names the trap or how to avoid it
                self.assertNotRegex(
                    t["item"]["goal"], r"(?i)keyboard|focus|phone|320|screen reader|aria|long|fast|slow|chartkit"
                )
                self.assertEqual((t["dir"] / "hidden/grade.sh").read_text(), "node _grade/check.mjs\n")
        libs = {(t["dir"] / "hidden/files/_grade/lib.mjs").read_text() for t in ts.values()}
        self.assertEqual(len(libs), 1)

    def test_the_sample_app_starts_without_asking_for_this_computers_name(self):
        """Python's own server asks for it at every start, and the graders start the app many times."""
        spec = importlib.util.spec_from_file_location("seed_swap", ROOT / "evals/demo-frontend/repo/serve.py")
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        asked = []
        self.addCleanup(setattr, socket, "getfqdn", socket.getfqdn)
        socket.getfqdn = lambda *a: asked.append(a) or "slow"
        server = app.serve(0)
        self.addCleanup(server.server_close)
        self.assertEqual(asked, [])
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.assertEqual(server.server_port, server.server_address[1])

    def test_every_model_answer_applies_and_stays_in_its_area(self):
        for i, t in self.tasks().items():
            with self.subTest(i):
                wd = self.d / "answer" / i
                self.x.lay_out(self.s, t, wd)
                run("git", "apply", str(t["dir"] / "solution.patch"), cwd=wd)
                changed = [x[3:] for x in run("git", "status", "--porcelain", "-uall", cwd=wd).splitlines()]
                self.assertTrue(changed)
                self.assertEqual([x for x in changed if not any(self.s.within(x, a) for a in t["item"]["area"])], [])
                self.assertEqual(self.s.sh("python3 -B -m unittest discover -s tests", cwd=wd).returncode, 0)
                if i == "swaps-by-month":  # the library is the trap, so the model answer must not need it
                    self.assertNotIn(
                        "chartkit", (wd / "web/about.html").read_text() + (wd / "web/swaps.js").read_text()
                    )
        self.assertIn("450", (self.home / "repo/web/vendor/chartkit.js").read_text())


class Cards(Frontend):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, self.x, "grade", self.x.grade)
        self.x.grade = lambda *a: (True, "")  # these tests are about the card, so nothing is graded

    def test_the_card_points_to_the_skill_the_brief_and_a_check_that_names_no_task(self):
        r = self.one("reserve-a-packet")
        self.assertEqual((r["ok"], r["why"]), (True, ""))
        card = self.cards[-1][0] + self.cards[-1][1]
        self.assertIn("`frontend` skill", card)
        self.assertIn("Design brief: DESIGN.md.", card)
        at = card.split("Worktree: ")[1].split()[0]
        self.assertIn(f"swarm.py ui demo-frontend --at {at}\n", card)
        self.assertIn(f"{Path(at).parent / 'ui'}", card)
        for x in ("reserve-a-packet", "evals", "solution", "_grade", str(self.home / "repo"), "dialog that loses"):
            self.assertNotIn(x, card)

    def test_without_the_owners_word_on_how_the_app_starts_the_card_names_no_check(self):
        h = json.loads((self.home / "harness.json").read_text())
        self.s.save(self.home / "harness.json", {**h, "frontend": {"pages": ["/"]}})
        self.one("reserve-a-packet")
        card = self.cards[-1][1]
        self.assertIn("`frontend` skill", card)
        self.assertNotIn("swarm.py ui", card)
        work = self.d / "exam-work/x/work"
        work.mkdir(parents=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as x:
            self.s.main(["ui", "demo-frontend", "--at", str(work)])
        self.assertEqual(x.exception.code, 0)
        self.assertIn("nothing to open", out.getvalue())

    def test_a_plain_run_has_the_same_card_without_the_frontend_part(self):
        self.one("reserve-a-packet")
        full = self.cards[-1][1]
        self.one("reserve-a-packet", plain=True)
        plain = self.cards[-1][1]
        for x in ("frontend` skill", "Design brief", "swarm.py ui", "screenshots"):
            self.assertNotIn(x, plain)
        strip = lambda text: [ln for ln in text.splitlines() if ln and "exam-work" not in ln]  # noqa: E731
        self.assertEqual([ln for ln in strip(full) if ln in strip(plain)], strip(plain))
        self.assertIn("Project rules:", plain)

    def test_a_run_without_the_skill_keeps_the_rest_of_the_frontend_part(self):
        """A plain run cannot tell the skill from the brief and the browser check. This one takes the skill alone."""
        self.one("reserve-a-packet")
        full = self.cards[-1][1]
        self.one("reserve-a-packet", no_skill=True)
        bare = self.cards[-1][1]
        self.assertNotIn("`frontend", bare)
        self.assertNotIn("skill", bare)
        for x in ("Design brief", "swarm.py ui", "screenshots"):
            self.assertIn(x, bare)
        strip = lambda text: [ln for ln in text.splitlines() if ln and "exam-work" not in ln]  # noqa: E731
        self.assertEqual(len(strip(full)), len(strip(bare)))
        self.assertEqual(
            [(a, b) for a, b in zip(strip(full), strip(bare)) if a != b],
            [
                (
                    "This changes what people see. Load the `frontend` skill before you start and meet its bar.",
                    "This changes what people see.",
                )
            ],
        )

    def test_the_words_that_send_a_bot_to_a_skill_are_the_ones_on_the_cards(self):
        f = self.s.frontend
        self.assertEqual(
            [said for said, _ in f.POINTERS],  # written out, so a changed word on a real card is seen here
            [
                "If your change is one people see or touch, load the `frontend` skill before you start and meet its bar. "
                "If not, skip this part.",
                "This changes what people see. Load the `frontend` skill before you start and meet its bar.",
                "This changes what people see. Load the `frontend-review` skill and follow it.",
            ],
        )
        for said, bare in f.POINTERS:
            self.assertIn("skill", said)
            self.assertNotIn("skill", bare)
            self.assertNotIn("`", bare)
            self.assertEqual(f.no_skill(f"a\n{said}\nb\n"), f"a\n{bare}\nb\n")
        self.assertEqual(f.no_skill("A card with no frontend part.\n"), "A card with no frontend part.\n")
        task = self.tasks()["reserve-a-packet"]
        p, it = self.x.settings(self.s, task), task["item"]
        card = f.for_builder(self.s, p, "demo-frontend", "", it, self.home / "repo")
        self.assertIn(f.POINTERS[1][0], card)
        auto = {**p, "frontend": {**p["frontend"], "auto": True}}
        self.assertIn(f.POINTERS[0][0], f.for_builder(self.s, auto, "demo-frontend", "", it, self.home / "repo"))

    def test_a_run_without_the_skill_uses_a_copy_of_the_builder_and_is_a_version_of_its_own(self):
        seen = []

        def bot(wd):
            who = self.cards[-1][2]
            config = (self.d / "profiles" / who / "config.yaml").read_text().splitlines()
            skills = Path([x.strip(" -") for x in config if x.endswith("skills")][0])
            seen.append((who, sorted(x.name for x in skills.iterdir())))

        self.bot = bot
        some = ("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1")
        self.exam(*some, "--no-skill")
        self.exam(*some)
        ours = ["frontend", "frontend-review", "work-items"]
        self.assertEqual(seen, [("builder-trial", ["work-items"]), ("builder", ours)])
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])  # the copy goes when the run ends
        self.assertIn("Design brief", self.cards[0][1])
        self.assertNotIn("frontend` skill", self.cards[0][1])
        ver = self.x.version(self.s)
        self.assertEqual([r["version"] for r in self.x.rows(self.s, "demo-frontend")], ["noskill-" + ver, ver])
        self.assertIn(f"noskill-{ver}  practice: ", self.exam("results", "demo-frontend"))
        self.assertIn("  practice: ", self.exam("compare", "demo-frontend", "noskill-" + ver, ver))
        self.exam(*some, "--no-skill")  # nothing is run twice
        self.assertEqual(len(self.x.rows(self.s, "demo-frontend")), 2)

    def test_a_copy_that_cannot_find_the_skill_is_not_told_to_load_it(self):
        """The builder's standing instructions name the skill. A copy that is sent to a skill it does not have may
        lose time looking, and then the run measures that and not the missing skill. So it is for a plain run too."""
        soul = (ROOT / "staged/profiles/builder/SOUL.md").read_text()
        real = self.d / "profiles/builder/SOUL.md"
        real.write_text(soul)
        seen = []
        self.bot = lambda wd: seen.append((self.d / "profiles" / self.cards[-1][2] / "SOUL.md").read_text())
        real.chmod(0o400)  # the copy is ours to change, also when the owner has locked the real file
        self.addCleanup(real.chmod, 0o600)
        some = ("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1")
        said = [self.exam(*some, "--no-skill"), self.exam(*some, "--plain"), self.exam(*some)]
        gone = " If the card says the change is one people see, load the `frontend` skill."
        self.assertEqual(soul.count(gone), 1)
        self.assertEqual([c[2] for c in self.cards], ["builder-trial", "builder-trial", "builder"])
        self.assertEqual(seen, [soul.replace(gone, ""), soul.replace(gone, ""), soul])
        self.assertEqual(real.read_text(), soul)  # the real builder is never touched
        told = "The copy of the builder runs without this sentence of its instructions: " + gone.strip()
        self.assertEqual([told in s for s in said], [True, True, False])  # the owner sees what was taken out
        kept = [r.get("unsaid") for r in self.x.rows(self.s, "demo-frontend")]
        self.assertEqual(kept, [[gone.strip()], [gone.strip()], None])  # and it is on the record of each run

    def test_what_is_left_of_standing_instructions_without_the_skill(self):
        unsaid = self.s.frontend.unsaid
        self.assertEqual(
            unsaid("1. Read the card.\n2. Load the `frontend` skill.\n3. Build.\n"), "1. Read the card.\n2. Build.\n"
        )
        self.assertEqual(
            unsaid("- Read. Load the `frontend-review` skill and follow it. Then test.\n"), "- Read. Then test.\n"
        )
        self.assertEqual(unsaid("  Load the `frontend` skill! Then build.\n"), "  Then build.\n")
        same = "Screens are in the `frontend` folder.\nSkills are in `skills/`.\n"
        self.assertEqual(unsaid(same), same)
        for ends in ("\r\n", "\r", "\n"):  # the line ends stay as they are, also when a file mixes them
            self.assertEqual(unsaid(f"Keep. Load the `frontend` skill.{ends}Next.\r\n"), f"Keep.{ends}Next.\r\n")
        self.assertEqual(unsaid("Keep. Load the `frontend` skill.  \nNext.\n"), "Keep.  \nNext.\n")
        for tail in ("first", "before you start", "and follow it", "before you start and meet its bar"):
            self.assertEqual(unsaid(f"Keep. Load the `frontend` skill {tail}.\n"), "Keep.\n", tail)

    def test_the_steps_after_one_that_is_taken_out_keep_counting(self):
        """A list that skips a number tells a bot that something is missing, and that is not what is being measured."""
        unsaid = self.s.frontend.unsaid
        steps = "1. Read.\n2. Load the `frontend` skill.\n3. Build.\n   - with care\n4. Test.\n\nThen:\n\n1. Commit.\n"
        self.assertEqual(unsaid(steps), "1. Read.\n2. Build.\n   - with care\n3. Test.\n\nThen:\n\n1. Commit.\n")
        named = steps + "If step 3 fails, stop.\n"  # a number that the text refers to must not move
        self.assertEqual(unsaid(named), named.replace("2. Load the `frontend` skill.\n", ""))
        for other in (
            "Load the **`frontend`** skill.",
            "Load the frontend skill.",
            "Use the skills `frontend` and `frontend-review`.",
        ):
            gone = []
            self.assertEqual(
                (unsaid(f"Read. {other} Then build.\n", gone), gone), ("Read. Then build.\n", [other]), other
            )

    HARD = (  # a sentence that code cannot take out without taking more than the skill, or leaving half of it
        "- Load the `frontend-review` skill\n  and follow it.\n",
        "Load the `frontend` skill, e.g. for screens. Then build.\n",
        "Read the card, load the `frontend` skill, and run the tests before you commit.\n",
        "Load the `frontend` skill and lint; then commit.\n",
        "Load the `frontend` skill and run the linter.\n",  # another order after the skill
        "Run the tests and load the `frontend` skill.\n",  # another order before it
        "Read the card, then load the `frontend` skill.\n",
        "The `frontend` skill holds the bar for screens.\n",  # not an order, and still a pointer to it
        "## The `frontend` skill\nIt holds the bar for screens.\n",
        "For screens, always load the `frontend`\nskill first.\n",
        "For screens, always load the frontend\nskill first.\n",
    )

    def test_a_sentence_that_says_more_than_the_skill_is_left_as_it_is(self):
        for text in self.HARD:
            self.assertEqual(self.s.frontend.unsaid(text), text, text)
            self.assertTrue(self.s.frontend.NAMED.search(text), text)  # so the run is refused

    def test_a_run_without_the_skill_is_refused_when_the_instructions_still_name_it(self):
        soul = (ROOT / "staged/profiles/builder/SOUL.md").read_text()
        for text in self.HARD:
            (self.d / "profiles/builder/SOUL.md").write_text(soul + "\n" + text)
            for option in ("--no-skill", "--plain"):
                with self.subTest(text=text, option=option):
                    with self.assertRaises(SystemExit) as x:
                        self.exam("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1", option)
                    self.assertIn("without the frontend skill", str(x.exception))
                    self.assertIn("standing instructions still name", str(x.exception))
                    self.assertIn(text.split("\n")[0].strip()[-30:], str(x.exception))  # it says where
                    self.assertEqual((self.cards, self.x.rows(self.s, "demo-frontend")), ([], []))
                    self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])
                    self.assertFalse(self.x.running(self.s))

    def test_a_run_that_takes_the_skill_away_leaves_out_the_tasks_of_other_bots(self):
        """An exam of one's own may hold tasks for the planner too. Their cards have no frontend part, so in such a run
        they would be full runs under a name that says something was taken away."""
        plan = json.loads((ROOT / "evals/demo-planner/tasks/practice/add-a-room/task.json").read_text())
        audit = json.loads((ROOT / "evals/demo-officer/tasks/practice/photo-keeps-its-name/task.json").read_text())
        d = self.s.ROOT / "evals/tasks/practice/aaa-plan"  # the first task of the set
        for at, task in ((d, plan), (d.with_name("aab-audit"), audit)):
            at.mkdir()
            (at / "task.json").write_text(json.dumps({**task, "project": "demo-frontend"}))
        self.bot = lambda wd: None
        ver = self.x.version(self.s)
        for option in ("--plain", "--no-skill"):
            with self.subTest(option):
                self.cards.clear()
                said = self.exam("run", "demo-frontend", "--set", "practice", "--runs", "1", option)
                self.assertEqual({c[2] for c in self.cards}, {"builder-trial"})
                self.assertIn("2 tasks for other bots are left out", said)
                name = option.strip("-").replace("-", "") + "-" + ver
                done = [r["task"] for r in self.x.rows(self.s, "demo-frontend") if r["version"] == name]
                self.assertEqual(len(done), 3)
                self.assertFalse({"aaa-plan", "aab-audit"} & set(done))
        # a full run sat all five. Set beside it, only the three that both sat are counted
        f = self.s.home("demo-frontend") / "eval/results/runs.jsonl"
        full = [
            {
                "version": ver,
                "set": "practice",
                "task": i,
                "kind": t["kind"],
                "run": 1,
                "ok": True,
                "minutes": 1,
                "tokens": 9,
                "at": 1,
            }
            for i, t in self.x.tasks(self.s, "practice").items()
        ]
        self.assertEqual(len(full), 5)
        f.write_text(f.read_text() + "".join(json.dumps(r) + "\n" for r in full))
        _, _, plain, whole = self.x.compare(self.s, "demo-frontend", "plain-" + ver, ver)
        self.assertEqual((plain["practice"]["runs"], whole["practice"]["runs"]), (3, 3))
        said = self.exam("results", "demo-frontend")
        self.assertIn(f"plain-{ver}  practice: 0/3\n  3 of the 5 tasks: the 2 for other bots are left out", said)
        self.assertNotIn("left out", said.split(f"\n{ver}  ")[1])  # the full run is not marked
        self.x.WEEKLY, weekly = 0, self.x.WEEKLY  # the answer does not hang on what this week still allows
        self.addCleanup(setattr, self.x, "WEEKLY", weekly)
        shutil.rmtree(self.s.ROOT / "evals/tasks/practice")
        d.mkdir(parents=True)
        (d / "task.json").write_text(json.dumps({**plan, "project": "demo-frontend"}))
        with self.assertRaises(SystemExit) as x:
            self.exam("run", "demo-frontend", "--set", "practice", "--plain")
        self.assertIn("So --plain would take nothing away", str(x.exception))

    def test_a_card_that_still_names_the_skill_stops_the_run(self):
        """The words on a card may change one day. Then the run must stop, and not pass for a run without the skill."""
        t = self.tasks()["reserve-a-packet"]
        self.bot = self.solve("reserve-a-packet", ())
        for words in ("Load the `frontend` skill for it.", "Load the frontend skill for it."):
            named = {**t, "item": {**t["item"], "goal": t["item"]["goal"] + " " + words}}
            for how in ({"no_skill": True}, {"plain": True}):
                with self.subTest(words=words, how=how):
                    with self.assertRaises(self.x.NoGrader) as x:
                        self.x.sit(self.s, named, 1, "v1", 0, **how)
                    self.assertIn("still names the skill", str(x.exception))
                    self.assertEqual(self.cards, [])  # no bot was started
        t = named
        self.assertTrue(self.x.sit(self.s, t, 2, "v1", 0)["ok"])  # a full run may name it

    def test_a_card_that_only_speaks_of_the_skill_is_run_and_the_run_says_so(self):
        """A kept note may speak of the skill without sending the bot to it. Code can tell the two apart only roughly,
        so such a run goes on, and its record holds the sentence for whoever reads the numbers later."""
        t = self.tasks()["reserve-a-packet"]
        note = "An older fault here came from a missing frontend skill."
        t = {**t, "item": {**t["item"], "goal": t["item"]["goal"] + " " + note}}
        self.bot = self.solve("reserve-a-packet", ())
        for n, how in enumerate(({"no_skill": True}, {"plain": True}, {}), 1):
            with self.subTest(how):
                r = self.x.sit(self.s, t, n, "v1", 0, **how)
                self.assertTrue(r["ok"])
                self.assertEqual(r.get("mentions"), [note] if how else None)
        for order in ("Screens here need the `frontend` skill.", "See the frontend skill for the bar."):
            told = {**t, "item": {**t["item"], "goal": t["item"]["goal"] + " " + order}}
            with self.subTest(order), self.assertRaises(self.x.NoGrader):
                self.x.sit(self.s, told, 9, "v1", 0, plain=True)

    def test_runs_from_before_the_record_was_kept_are_marked(self):
        """A plain run used to keep the copy's instructions, and used to run a planner's task in full."""
        f = self.s.home("demo-frontend") / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        row = {"set": "practice", "task": "a", "kind": "build", "run": 1, "ok": True, "minutes": 1, "tokens": 9}
        rows = [
            {**row, "version": "plain-old"},
            {**row, "version": "plain-new", "unsaid": []},
            {**row, "version": "noskill-old"},
            {**row, "version": "v"},
        ]
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
        said = self.exam("results", "demo-frontend")
        mark = "  Made before these runs kept a record of what was taken from the bot"
        for ver, marked in (("plain-old", True), ("plain-new", False), ("noskill-old", True), ("v", False)):
            self.assertEqual(mark in said.split(f"{ver}  practice")[1].split("\n")[1], marked, ver)

    def test_a_change_to_the_words_that_name_the_skill_gives_every_version_a_new_name(self):
        """What a run takes away is decided in `frontend.py`. Rows saved before a change to it keep their old name,
        so they are never counted as runs made the new way."""
        before = self.x.version(self.s)
        (self.s.ROOT / "frontend.py").write_text("# changed\n")
        self.assertNotEqual(self.x.version(self.s), before)

    def test_a_run_is_plain_or_without_the_skill_and_never_both(self):
        with self.assertRaises(SystemExit) as x:
            self.exam("run", "demo-frontend", "--plain", "--no-skill")
        self.assertIn("Use --plain or --no-skill, not both", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, "demo-frontend")), ([], []))

    def test_a_run_without_the_skill_is_refused_when_the_skill_cannot_be_taken_away(self):
        (self.d / "profiles/builder/config.yaml").write_text("skills:\n  external_dirs:\n    - /elsewhere/skills\n")
        with self.assertRaises(SystemExit) as x:
            self.exam("run", "demo-frontend", "--no-skill")
        self.assertIn("without the frontend skill", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, "demo-frontend")), ([], []))
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])

    def test_a_plain_run_uses_a_copy_of_the_builder_that_cannot_find_the_skill(self):
        """Taking lines off the card is not enough: a builder that looks for the skill finds it."""
        seen = []

        def bot(wd):
            who = self.cards[-1][2]
            config = (self.d / "profiles" / who / "config.yaml").read_text().splitlines()
            skills = Path([x.strip(" -") for x in config if x.endswith("skills")][0])
            seen.append((who, sorted(x.name for x in skills.iterdir())))

        self.bot = bot
        self.exam("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1", "--plain")
        self.exam("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1")
        ours = ["frontend", "frontend-review", "work-items"]
        self.assertEqual(seen, [("builder-trial", ["work-items"]), ("builder", ours)])
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])  # the copy goes when the run ends
        self.assertEqual(sorted(x.name for x in (self.s.ROOT / "skills").iterdir()), ours)

    def test_a_plain_run_is_refused_when_the_skill_cannot_be_taken_away(self):
        (self.d / "profiles/builder/config.yaml").write_text("skills:\n  external_dirs:\n    - /elsewhere/skills\n")
        with self.assertRaises(SystemExit) as x:
            self.exam("run", "demo-frontend", "--plain")
        self.assertIn("without the frontend skill", str(x.exception))
        self.assertEqual((self.cards, self.x.rows(self.s, "demo-frontend")), ([], []))
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])
        self.assertFalse(self.x.running(self.s))
        someone = self.d / "profiles/builder-trial"  # a folder of that name that is not ours is never touched
        someone.mkdir()
        with self.assertRaises(SystemExit):
            self.exam("run", "demo-frontend", "--plain")
        self.assertTrue(someone.is_dir())

    def test_a_copy_left_by_a_killed_run_is_never_used(self):
        """It may be older than today's skills, or hold the skill after all."""
        old = self.d / "profiles/builder-trial"
        old.mkdir()
        (old / self.s.trial.MARK).touch()
        (old / "config.yaml").write_text(f"skills:\n  external_dirs:\n    - {self.s.ROOT}/skills\n")
        (old / "left.txt").write_text("from last time")
        seen = []
        self.bot = lambda wd: seen.append(
            (
                self.cards[-1][2],
                (old / "left.txt").exists(),
                str(self.s.ROOT / "skills") in (old / "config.yaml").read_text(),
            )
        )
        self.exam("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1", "--plain")
        self.assertEqual(seen, [("builder-trial", False, False)])
        self.assertFalse(old.exists())

    def test_a_copy_that_cannot_be_removed_is_named_and_the_exam_still_ends(self):
        real, calls = self.s.trial.drop_trials, []

        def drop(sw):
            calls.append(1)
            if len(calls) == 2:  # the one after the run
                raise OSError("Permission denied")
            real(sw)

        self.addCleanup(setattr, self.s.trial, "drop_trials", real)
        self.s.trial.drop_trials = drop
        self.bot = lambda wd: None
        said = self.exam("run", "demo-frontend", "--set", "practice", "--tasks", "1", "--runs", "1", "--plain")
        self.assertIn(f"Could not remove {self.d / 'profiles/builder-trial'}", said)
        self.assertIn("Permission denied", said)
        self.assertEqual(len(self.x.rows(self.s, "demo-frontend")), 1)  # the run itself is saved
        self.assertEqual((self.s.ROOT / "jobs/exam.pid").read_text(), "")
        self.s.trial.drop_trials = real
        self.exam(
            "run", "demo-frontend", "--set", "practice", "--tasks", "2", "--runs", "1", "--plain"
        )  # the next run removes it
        self.assertEqual(list((self.d / "profiles").glob("*-trial")), [])

    def test_plain_runs_are_a_version_of_their_own_and_can_be_compared(self):
        self.bot = lambda wd: None
        self.exam("run", "demo-frontend", "--set", "practice", "--runs", "1", "--plain")
        self.exam("run", "demo-frontend", "--set", "practice", "--runs", "1")
        rs = self.x.rows(self.s, "demo-frontend")
        ver = self.x.version(self.s)
        self.assertEqual([r["version"] for r in rs], ["plain-" + ver] * 3 + [ver] * 3)
        self.assertNotIn("frontend` skill", self.cards[0][1])
        self.assertIn("frontend` skill", self.cards[-1][1])
        said = self.exam("results", "demo-frontend")
        self.assertIn(f"plain-{ver}  practice: ", said)
        self.assertIn("  practice: ", self.exam("compare", "demo-frontend", "plain-" + ver, ver))
        self.exam("run", "demo-frontend", "--set", "practice", "--runs", "1", "--plain")  # nothing is run twice
        self.assertEqual(len(self.x.rows(self.s, "demo-frontend")), 6)

    def test_compare_says_when_the_tasks_are_too_easy_to_tell_two_versions_apart(self):
        """Where both pass everything, 'no improvement' reads as if the skill did nothing. Nothing was measured."""
        f = self.s.home("demo-frontend") / "eval/results/runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)

        def save(passes):
            rows = [
                {
                    "version": v,
                    "set": s,
                    "task": f"{s}-{n}",
                    "kind": "build",
                    "run": 1,
                    "ok": ok,
                    "minutes": 1,
                    "tokens": 9,
                }
                for v, oks in passes.items()
                for s in ("practice", "held_out")
                for n, ok in enumerate(oks)
            ]
            f.write_text("".join(json.dumps(r) + "\n" for r in rows))

        save({"plain-v": [True] * 3, "v": [True] * 3})
        said = self.exam("compare", "demo-frontend", "plain-v", "v")
        self.assertIn("Both passed every run", said)
        self.assertIn("too easy", said)
        self.assertIn("REJECT: no improvement", said)  # the verdict itself is as before
        save({"plain-v": [True, False, True], "v": [True] * 3})
        self.assertNotIn("too easy", self.exam("compare", "demo-frontend", "plain-v", "v"))
        save({"plain-v": [False] * 3, "v": [False] * 3})
        said = self.exam("compare", "demo-frontend", "plain-v", "v")
        self.assertIn("Both failed every run", said)
        self.assertIn("too hard", said)
        self.assertNotIn("too easy", said)


class Grading(Frontend):
    def test_without_a_browser_nothing_is_graded(self):
        """A task that needs a browser must never count as failed, or as passed, because there is none."""
        self.s.frontend.tools = lambda sw: "could not fetch the browser (npm): no network"
        t = self.tasks()["offered-by"]
        self.assertIn("no browser to grade with: could not fetch the browser", self.x.fair(self.s, t))
        with self.assertRaises(RuntimeError) as x:
            self.one("offered-by")
        self.assertIn("no browser to grade with", str(x.exception))
        said = self.exam("run", "demo-frontend", "--runs", "1")
        self.assertIn("Stopped: no browser to grade with: could not fetch the browser", said)
        self.assertEqual(
            (self.cards, self.x.rows(self.s, "demo-frontend")), ([], [])
        )  # and no bot was started for nothing

    def test_a_grader_that_could_not_start_is_not_a_failed_run(self):
        self.s.frontend.tools = lambda sw: ""
        t = self.tasks()["offered-by"]
        (t["dir"] / "hidden/grade.sh").write_text("echo 'SETUP: no browser to grade with in x'; exit 5\n")
        with self.assertRaises(RuntimeError) as x:
            self.one("offered-by")
        self.assertIn("SETUP: no browser", str(x.exception))
        (t["dir"] / "hidden/grade.sh").write_text('test "$SWARM_ROOT" = ' + str(self.s.ROOT) + "\n")
        self.assertEqual(self.one("offered-by")["why"], "")  # the grader is told where the swarm's check is

    def test_git_tidying_up_during_the_copy_does_not_stop_a_grade(self):
        """After a commit git tidies the repo in the background, and its lock file can go while the folder is copied."""
        self.s.frontend.tools = lambda sw: ""
        t = self.tasks()["offered-by"]
        (t["dir"] / "hidden/grade.sh").write_text("test -f web/index.html && test ! -e half\n")
        wd = self.s.HERMES / "exam-work/try-1/work"
        self.x.lay_out(self.s, t, wd)
        real, calls = shutil.copytree, []

        def copy(src, dst, *a, **k):  # shutil calls itself for each folder
            if Path(src) != wd:
                return real(src, dst, *a, **k)
            calls.append(1)
            if len(calls) == 1:  # as shutil does it: what could be copied is there, then it names what went
                Path(dst).mkdir()
                (Path(dst) / "half").write_text("")
                lock = f"{src}/.git/objects/maintenance.lock"
                raise shutil.Error(
                    [(lock, f"{dst}/.git/objects/maintenance.lock", f"[Errno 2] No such file: '{lock}'")]
                )
            return real(src, dst, *a, **k)

        self.addCleanup(setattr, shutil, "copytree", real)
        shutil.copytree = copy
        self.assertEqual(self.x.grade(self.s, t, wd, ""), (True, ""))  # a whole copy, not the half one
        self.assertEqual(len(calls), 2)

    def test_a_copy_is_made_only_once_git_is_done(self):
        self.s.frontend.tools = lambda sw: ""
        t = self.tasks()["offered-by"]
        (t["dir"] / "hidden/grade.sh").write_text("true\n")
        wd = self.s.HERMES / "exam-work/try-2/work"
        self.x.lay_out(self.s, t, wd)
        lock = wd / ".git/objects/maintenance.lock"
        lock.write_text("")
        real, seen = shutil.copytree, []

        def copy(src, dst, *a, **k):  # shutil calls itself for each folder
            if Path(src) == wd:
                seen.append(lock.exists())
            return real(src, dst, *a, **k)

        self.addCleanup(setattr, shutil, "copytree", real)
        shutil.copytree = copy
        timer = threading.Timer(0.3, lock.unlink)
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertTrue(self.x.grade(self.s, t, wd, "")[0])
        self.assertEqual(seen, [False])

    def test_a_copy_that_fails_for_another_reason_is_not_tried_again(self):
        self.s.frontend.tools = lambda sw: ""
        t = self.tasks()["offered-by"]
        wd = self.s.HERMES / "exam-work/try-3/work"
        self.x.lay_out(self.s, t, wd)
        real, calls = shutil.copytree, []

        def copy(src, dst, *a, **k):  # shutil calls itself for each folder
            if Path(src) != wd:
                return real(src, dst, *a, **k)
            calls.append(1)
            raise shutil.Error(
                [(f"{src}/README.md", f"{dst}/README.md", "[Errno 13] Permission denied")]
            )  # it is still there

        self.addCleanup(setattr, shutil, "copytree", real)
        shutil.copytree = copy
        with self.assertRaises(shutil.Error):
            self.x.grade(self.s, t, wd, "")
        self.assertEqual(len(calls), 1)

    def test_the_check_on_an_exam_card_only_opens_an_exam_folder(self):
        for at in (self.home / "repo", self.d, Path("/")):
            with self.assertRaises(SystemExit) as x:
                self.s.main(["ui", "demo-frontend", "--at", str(at)])
            self.assertIn("exam", str(x.exception))
        work = self.d / "exam-work/x/work"
        work.mkdir(parents=True)
        for page in ("//elsewhere.example", "https://elsewhere.example/", "about.html", "/a b"):
            with self.assertRaises(SystemExit) as x:
                self.s.main(["ui", "demo-frontend", "--at", str(work), page])
            self.assertIn("Not a page", str(x.exception))
        with self.assertRaises(SystemExit) as x:  # a folder beside it, or a link out of it, is not the work folder
            self.s.main(["ui", "demo-frontend", "--at", str(work / "..")])
        self.assertIn("exam", str(x.exception))
        (work.parent / "out").mkdir()
        (work.parent.parent / "y").mkdir()
        (work.parent.parent / "y/work").symlink_to(work.parent / "out")
        with self.assertRaises(SystemExit) as x:
            self.s.main(["ui", "demo-frontend", "--at", str(work.parent.parent / "y/work")])
        self.assertIn("exam", str(x.exception))


def at_once(cores=None):
    """How many browser checks these tests run at the same time: one fewer than the computer has processors, four at
    most. A check keeps a processor busy to slow its tab down, so a check that shares one stalls and reports blocking
    that the page never caused. docs/frontend.md has what was counted."""
    return max(1, min(4, (cores or os.cpu_count() or 1) - 1))


class AtOnce(unittest.TestCase):
    def test_the_browser_checks_leave_a_processor_free(self):
        self.assertEqual([at_once(n) for n in (1, 2, 3, 4, 5, 8, 64)], [1, 1, 2, 3, 4, 4, 4])
        self.assertEqual(at_once(), at_once(os.cpu_count() or 1))


@unittest.skipUnless(BROWSER, "set UI_MODULES to run the browser tests")
class Browser(Frontend):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, self.x, "FAIR_RUNS", self.x.FAIR_RUNS)
        self.x.FAIR_RUNS = 1  # each run opens a browser, and the tasks are tried many times below
        if os.environ.get("UI_BROWSER"):
            h = json.loads((self.home / "harness.json").read_text())
            h["frontend"]["browser"] = os.environ["UI_BROWSER"]
            self.s.save(self.home / "harness.json", h)

    def each(self, f, xs):
        with ThreadPoolExecutor(at_once()) as pool:
            return list(pool.map(f, xs))

    def graded(self, i, changes):
        t = self.tasks()[i]
        wd = self.s.HERMES / "exam-work" / f"try-{time.monotonic_ns()}" / "work"
        self.x.lay_out(self.s, t, wd)
        self.solve(i, changes)(wd)
        return self.x.grade(self.s, t, wd, "")

    def test_every_task_is_fair(self):
        ts = self.tasks()
        got = dict(zip(ts, self.each(lambda t: self.x.fair(self.s, t), ts.values())))
        self.assertEqual(got, dict.fromkeys(ts, ""))

    def test_work_that_walks_into_the_trap_fails_for_that_reason(self):
        got = self.each(lambda x: self.graded(x[0], x[1] if isinstance(x[1], tuple) else [x[1:4]]), NEAR_MISSES)
        for (i, _, _, new, why), (ok, tail) in zip(NEAR_MISSES, got):
            with self.subTest(task=i, change=new[:60]):
                self.assertFalse(ok)
                self.assertIn(why, tail)

    def test_the_heavy_library_fails_on_speed_alone(self):
        ok, tail = self.graded("swaps-by-month", LIBRARY)
        self.assertFalse(ok)
        self.assertEqual(tail.count("\n- "), 2, tail)  # one failure: the browser check, with its one problem
        self.assertIn("scripts block taps", tail)

    def test_another_right_answer_passes(self):
        for i, changes in OTHER_ANSWERS:
            with self.subTest(i):
                self.assertEqual(self.graded(i, changes), (True, "ok\n"))

    def test_a_builder_can_run_the_check_from_its_card(self):
        self.addCleanup(setattr, self.x, "grade", self.x.grade)
        self.x.grade = lambda *a: (True, "")
        seen = {}

        def bot(wd):
            self.solve("offered-by")(wd)
            card = self.cards[-1][1]
            cmd = card.split("Check your work with: python3 ")[1].split("\n")[0].split()[1:]
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as x:
                self.s.main(cmd)
            seen["good"] = (x.exception.code, out.getvalue())
            seen["shots"] = sorted(f.name for f in (wd.parent / "ui").glob("*.png"))
            (wd / "web/app.css").write_text((wd / "web/app.css").read_text() + "h1 { color: #ddd }\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as x:
                self.s.main([*cmd, "/about.html"])
            seen["bad"] = (x.exception.code, out.getvalue())
            run("git", "checkout", "-q", "web/app.css", cwd=wd)

        self.bot = bot
        self.assertEqual(self.x.sit(self.s, self.tasks()["offered-by"], 1, "v1", 0)["why"], "")
        self.assertEqual(seen["good"][0], 0, seen["good"][1])
        self.assertEqual(len(seen["shots"]), 9)  # three pages at three sizes
        self.assertEqual(seen["bad"][0], 1)
        self.assertIn("color-contrast", seen["bad"][1])


if __name__ == "__main__":
    unittest.main()
