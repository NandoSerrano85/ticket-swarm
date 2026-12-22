"""Runs ui-check.mjs in a real browser on one good page and one bad page.

Needs Playwright and axe-core: UI_MODULES=<folder with node_modules> [UI_BROWSER=<chrome>] python3 -B tests/test_ui.py
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


@unittest.skipUnless(os.environ.get("UI_MODULES"), "set UI_MODULES to run the browser tests")
class Browser(unittest.TestCase):
    def check(self, *pages, **k):
        cfg = {"start": f"node '{HERE}/ui/server.mjs' {{port}}", "modules": os.environ["UI_MODULES"], "pages": pages}
        cfg.update(out=tempfile.mkdtemp(), **k)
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

    def test_budgets_can_be_tightened(self):
        code, text, _ = self.check("/good", budget={"lcp_ms": 1})
        self.assertEqual(code, 1)
        self.assertIn("main content appears after", text)

    def test_an_app_that_does_not_start_is_a_setup_error(self):
        self.assertEqual(self.check("/", start="exit 1")[0], 3)


if __name__ == "__main__":
    unittest.main()
