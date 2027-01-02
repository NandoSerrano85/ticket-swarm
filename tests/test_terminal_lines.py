"""The bots' instructions say what the terminal blocks, in two lines and no more. Run: python3 -B tests/test_terminal_lines.py"""

import re
import unittest
from pathlib import Path

import fresh  # noqa: F401  the git settings of the tests

PROFILES = Path(__file__).resolve().parent.parent / "staged/profiles"
BEFORE = {"builder": 2894, "checker": 2556}  # bytes, before the section was added
MOST = 400
BLOCKED = ("`rm -r`", "`python3 -c`", "`perl -e`", "`bash -c`", "heredoc", "`&`")
INSTEAD = ("`python3 -I f.py`", "`bash f.sh`", "`mktemp -d`")


def section(text):
    m = re.search(r"^## Terminal\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return [x for x in m.group(1).splitlines() if x.strip()] if m else []


def problems(text, before):
    """What is wrong with one bot's instructions. Every instruction is sent with every run, so the size counts too."""
    bad, lines = [], section(text)
    heads = re.findall(r"^## .*$", text, re.M)
    if heads.count("## Terminal") != 1:
        return ["needs one ## Terminal heading"]
    if heads[heads.index("## Terminal") + 1 :][:1] != ["## Project memory"]:
        bad.append("must be directly above ## Project memory")
    if len(lines) != 2:
        bad.append(f"has {len(lines)} lines, not 2")
    bad += [f"first line does not name {x}" for x in BLOCKED if x not in "".join(lines[:1])]
    bad += [f"second line does not name {x}" for x in INSTEAD if x not in "".join(lines[1:2])]
    grew = len(text.encode()) - before
    if grew > MOST:
        bad.append(f"grew by {grew} bytes, over {MOST}")
    return bad


class TerminalLines(unittest.TestCase):
    def read(self, bot):
        return (PROFILES / bot / "SOUL.md").read_text(encoding="utf-8")

    def test_both_bots_have_the_section(self):
        for bot, before in BEFORE.items():
            with self.subTest(bot):
                self.assertEqual(problems(self.read(bot), before), [])

    def test_both_bots_have_the_same_lines(self):
        self.assertTrue(section(self.read("builder")))
        self.assertEqual(section(self.read("builder")), section(self.read("checker")))

    def test_the_reviewer_has_them_too(self):
        text = self.read("swarm-reviewer")  # it runs commands as well, and gets no project memory
        self.assertEqual(text.count("## Terminal"), 1)
        self.assertEqual(section(text), section(self.read("checker")))

    def test_a_third_line_is_reported(self):
        for bot, before in BEFORE.items():
            text = self.read(bot).replace("\n\n## Project memory", "\n- more\n\n## Project memory")
            self.assertEqual(problems(text, before), ["has 3 lines, not 2"])

    def test_a_file_over_the_limit_is_reported(self):
        for bot, before in BEFORE.items():
            text = self.read(bot)
            fill = "x" * (before + MOST - len(text.encode()))
            self.assertEqual(problems(text + fill, before), [])
            self.assertEqual(problems(text + fill + "x", before), ["grew by 401 bytes, over 400"])

    def test_a_missing_command_or_a_moved_section_is_reported(self):
        text = self.read("builder")
        self.assertEqual(
            problems(text.replace("`perl -e`, ", ""), BEFORE["builder"]), ["first line does not name `perl -e`"]
        )
        moved = text.replace("## Terminal", "## Other").replace("## Security", "## Terminal")
        self.assertIn("must be directly above ## Project memory", problems(moved, BEFORE["builder"]))


if __name__ == "__main__":
    unittest.main()
