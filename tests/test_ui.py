"""Runs ui-check.mjs in a real browser on one good page and one bad page.

Needs Playwright and axe-core: UI_MODULES=<folder with node_modules> [UI_BROWSER=<chrome>] python3 -B tests/test_ui.py
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


@unittest.skipUnless(os.environ.get("UI_MODULES"), "set UI_MODULES to run the browser tests")
class Browser(unittest.TestCase):
    def check(self, *pages, **k):
        cfg = {"start": f"node '{HERE}/ui/server.mjs' {{port}}", "modules": os.environ["UI_MODULES"], "pages": pages}
        cfg.update({"out": tempfile.mkdtemp(), **k})
        if os.environ.get("UI_BROWSER"):
            cfg["browser"] = os.environ["UI_BROWSER"]
        env = {**os.environ, "UI_CHECK": json.dumps(cfg)}
        r = subprocess.run(["node", str(HERE.parent / "ui-check.mjs")], env=env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr, Path(cfg["out"])

    def test_good_page_and_its_open_dialog_pass(self):
        code, text, out = self.check("/good", {"path": "/good", "name": "dialog", "steps": [{"click": "#open"}]})
        self.assertEqual(code, 0, text)
        self.assertEqual(len(list(out.glob("*.png"))), 6)

    def test_every_planted_fault_is_found(self):
        code, text, _ = self.check("/bad", "/missing")
        self.assertEqual(code, 1, text)
        for fault in (
            "color-contrast",
            "image-alt",
            "button-name",
            "html-has-lang",
            "target-size",
            "scrolls sideways at 360px",
            "focus cannot be seen",
            "script error",
            "layout jumps",
            "answered 404",
        ):
            self.assertIn(fault, text)

    def test_faults_that_look_like_a_good_page(self):
        code, text, out = self.check("/account", "/broken", {"path": "/broken", "name": "broken!"})
        self.assertEqual(code, 1, text)
        self.assertIn("/account (phone, tablet, desktop): was sent to /login", text)
        self.assertIn("stylesheet /nope.css answered 404", text)
        self.assertEqual(len(list(out.glob("*.png"))), 6)  # two views never share a file name
        self.assertEqual(text.count("on a slow phone, main content"), 2)  # one speed test for each address

    def test_likely_faults_are_pointed_out_but_not_rejected(self):
        out = Path(tempfile.mkdtemp())
        (out / "old.png").write_text("from an earlier run")
        code, text, _ = self.check("/hints", out=str(out))
        self.assertEqual(code, 0, text)
        for hint in (
            "cannot be reached by keyboard",
            "cut off at the side",
            "too faint in the dark theme",
            "lorem ipsum",
            "keeps moving",
            "browser console shows an error",
        ):
            self.assertIn(hint, text)
        self.assertFalse((out / "old.png").exists())

    def test_content_that_arrives_late_counts_as_slow(self):
        code, text, _ = self.check("/late")
        self.assertEqual(code, 1, text)
        self.assertIn("main content appears after", text)

    def test_budgets_can_be_tightened(self):
        code, text, _ = self.check("/good", budget={"lcp_ms": 1})
        self.assertEqual(code, 1)
        self.assertIn("main content appears after", text)

    def test_an_app_that_does_not_start_is_a_setup_error(self):
        self.assertEqual(self.check("/", start="exit 1")[0], 3)

    def test_a_page_over_a_time_limit_is_measured_a_second_time(self):
        """A busy machine makes a slowed-down tab stall, and that only ever adds time. So one measure is not enough."""
        twice = r"Measured twice, because the first time was over a time limit: main content \d+ ms, blocked [3-9]\d\d\d? ms\n"
        code, text, _ = self.check("/stalls")  # the tab hangs in the first measure only
        self.assertEqual(code, 0, text)
        fine = r"/stalls: on a slow phone, main content \d+ ms, layout shift 0, blocked \d{1,3} ms, script \d+ KB\. "
        self.assertRegex(text, fine + twice)
        code, text, out = self.check("/stalls?always")
        self.assertEqual(code, 1, text)
        said = re.search(
            r"/stalls\?always \(slow phone\): scripts block taps for ([3-9]\d\d\d?) ms \(limit 200\)", text
        )
        self.assertTrue(said, text)
        self.assertRegex(text, twice)
        found = json.loads((out / "report.json").read_text())["problems"]
        self.assertEqual(
            [p["count"] for p in found if p["kind"] == "block"], [int(said[1])]
        )  # what main is compared with
        code, text, _ = self.check("/good")
        self.assertNotIn("Measured twice", text)

    def test_each_time_limit_counts_at_the_lower_of_its_two_figures(self):
        """Late in the first measure and hanging in the second: over a limit both times, but never the same one."""
        code, text, _ = self.check("/stalls?swap")
        self.assertEqual(code, 0, text)
        self.assertRegex(
            text,
            r"/stalls\?swap: on a slow phone, main content \d{1,3} ms, layout shift 0, blocked \d{1,3} ms, script \d+ KB\. "
            r"Measured twice, because the first time was over a time limit: main content [4-9]\d\d\d ms, blocked \d+ ms\n",
        )

    def test_a_second_measure_that_cannot_be_made_leaves_the_first(self):
        code, text, _ = self.check("/stalls?gone")  # it answers the first measure and then no more
        self.assertEqual(code, 1, text)
        self.assertIn("scripts block taps for", text)
        self.assertIn(
            "Measured twice, because the first time was over a time limit, but the second time the page did not load",
            text,
        )
        # a second measure takes as long as the first, so there is none in the second half of the check's time
        code, text, _ = self.check("/stalls?wait&always", minutes=0.9)
        self.assertEqual(code, 1, text)
        self.assertIn("scripts block taps for", text)
        self.assertIn(
            "Not measured a second time, although it was over a time limit: half of the check's time was used", text
        )


@unittest.skipUnless(os.environ.get("UI_MODULES"), "set UI_MODULES to run the browser tests")
class WholeProject(unittest.TestCase):
    """A real app in a real repo, with no frontend settings. Only the bots are missing."""

    def git(self, *a, cwd=None):
        return subprocess.run(["git", *a], cwd=cwd or self.repo, check=True, capture_output=True, text=True).stdout

    def commit(self, cwd):
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-qm", "x", cwd=cwd)

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        os.environ["SWARM_HERMES"], os.environ["SWARM_HOME"] = str(d), str(d / "swarm")
        spec = importlib.util.spec_from_file_location("swarm", HERE.parent / "swarm.py")
        self.s = sys.modules["swarm"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)
        self.s.ROOT.mkdir(exist_ok=True)
        shutil.copy(HERE.parent / "ui-check.mjs", self.s.ROOT)
        self.repo = d / "repo"
        self.git("init", "-q", "--bare", "-b", "main", str(d / "o.git"), cwd=d)
        self.git("clone", "-q", str(d / "o.git"), str(self.repo), cwd=d)
        for k in ("user.name", "user.email"):
            self.git("config", k, "t")
        self.git("checkout", "-q", "-B", "main")
        web = self.repo / "web"
        web.mkdir()
        (self.repo / ".gitignore").write_text("node_modules\n.worktrees\ndist\n")
        (web / "package.json").write_text(
            json.dumps(
                {
                    "devDependencies": {"vite": "6"},
                }
            )
        )
        (web / "build.sh").write_text("mkdir -p dist && cp index.html dist/page.html && date > stamp\n")
        (web / "stamp").write_text("a tracked file that every build rewrites")
        (web / "server.mjs").write_text(
            "import { createServer } from 'node:http'; import { readFileSync } from 'node:fs';\n"
            "createServer((q, r) => r.writeHead(200, { 'content-type': 'text/html' })"
            ".end(readFileSync(new URL('./dist/page.html', import.meta.url)))).listen(process.env.PORT, '127.0.0.1');\n"
        )
        self.page = (HERE / "ui/good.html").read_text().replace("<h1>", '<p style="color:#bbb">An old fault</p><h1>')
        (web / "index.html").write_text(self.page)
        self.commit(self.repo)
        self.git("push", "-q", "origin", "main")
        setup = f"ln -s {os.environ['UI_MODULES'].rstrip('/')}/node_modules web/node_modules"
        self.h = {"enabled": True, "board": "b", "repo": str(self.repo), "setup": setup}
        self.s.save(self.s.home("p") / "harness.json", self.h)

    def test_with_nothing_set_only_new_faults_are_rejected(self):
        f = self.s.frontend
        f.SERVE = {"vite": ("sh build.sh", "node server.mjs")}  # a small server in place of a real framework
        if os.environ.get("UI_BROWSER"):
            real = f.resolve
            f.resolve = lambda *a, **k: (
                (q := real(*a, **k)) and {**q, "frontend": {**q["frontend"], "browser": os.environ["UI_BROWSER"]}}
            )
        for i, (new, ok) in {
            "fine": ("<p>A good new line</p>", True),
            "worse": ('<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">', False),
        }.items():
            item = {"goal": "g", "proof": "true", "area": ["web"], "blocked_by": [], "size": "S", "refactor": True}
            self.s.save(self.s.home("p") / "items" / f"{i}.json", item)
            wt, _ = self.s.worktree(self.s.projects()["p"], i)
            subprocess.run(self.h["setup"], shell=True, cwd=wt, check=True)
            (wt / "web/index.html").write_text(self.page.replace("</main>", new + "</main>"))
            self.commit(wt)
            self.s.do_verify("p", i)
            r = self.s.load(self.s.ROOT / "jobs" / f"p-{i}-verify.json", {})
            self.assertEqual(r["ok"], ok, r)
            self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")  # the build's own edits were put back
            if ok:
                self.assertIn("did not send the work back", r["ui"])
                self.assertIn(new, (wt / "web/dist/page.html").read_text())  # the checker opens the new build
        self.assertIn("image-alt", r["tail"])
        self.assertNotIn("color-contrast", r["tail"])


if __name__ == "__main__":
    unittest.main()
