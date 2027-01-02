"""Bots that run on Claude Code, with a fake `claude`. Run: python3 -B tests/test_runners.py"""

import contextlib
import io
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest
import unittest.mock
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402

CODE = Path(__file__).resolve().parent.parent

# It does what the next entry of plan.json says, and notes how it was called. Everything lies next to it.
FAKE = """#!@PYTHON@
import json, os, subprocess, sys, time
from pathlib import Path

d = Path(__file__).resolve().parent
if sys.argv[1:] == ["--version"]:
    print((d / "version").read_text().strip() + " (Claude Code)")
    sys.exit()
card = sys.stdin.read()
system = Path(sys.argv[sys.argv.index("--append-system-prompt-file") + 1]).read_text()
n = len(list(d.glob("call-*.json")))
plan = json.loads((d / "plan.json").read_text())
do = plan[min(n, len(plan) - 1)]
call = {"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(), "card": card, "system": system, "pid": os.getpid()}
(d / f"call-{n}.tmp").write_text(json.dumps(call))
os.replace(d / f"call-{n}.tmp", d / f"call-{n}.json")


def say(x):
    print(json.dumps(x), flush=True)


def child(name, **k):
    p = subprocess.Popen(["sleep", "60"], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **k)
    (d / (name + ".tmp")).write_text(str(p.pid))
    os.replace(d / (name + ".tmp"), d / name)


u = do.get("usage", {"input_tokens": 100, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 300, "output_tokens": 7})
say({"type": "system", "subtype": "init", "model": "claude-fake-1"})
msg = {"id": f"msg_{n}", "model": "claude-fake-1", "usage": {**u, "output_tokens": 1}}
say({"type": "stream_event", "event": {"type": "message_start", "message": msg}})
for block in ("text", "tool_use"):  # one message in two lines, as Claude Code writes it
    say({"type": "assistant", "message": {**msg, "content": [{"type": block}]}})
say({"type": "stream_event", "event": {"type": "message_delta", "usage": u}})
if do.get("setsid"):
    child("setsid.pid", cwd="/")  # a session and a folder of its own, but still marked as the card's
    child("unmarked.pid", env={"PATH": os.environ["PATH"]})  # no mark, but in the item's folder
if do.get("commit"):
    f = Path(do["commit"])
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(do.get("text", "n"))
    for c in (["add", str(f)], ["commit", "--allow-empty", "-qm", "work"]):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *c], check=True, capture_output=True)
if do.get("nest"):  # another repo in the folder, with a setting that makes git run a program
    ran = d / "ran"
    (d / "monitor").write_text("#!/bin/sh\\ntouch '%s'\\n" % ran)
    (d / "monitor").chmod(0o755)

    def git(*a, cwd=None):
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", *who, *a], cwd=cwd, check=True, capture_output=True)

    sub = do["nest"]
    if not Path(sub, ".git").exists():
        Path(sub).mkdir(parents=True, exist_ok=True)
        git("init", "-q", cwd=sub)
        Path(sub, "f").write_text("f")
        git("add", "f", cwd=sub)
        git("commit", "-qm", "s", cwd=sub)
        git("add", sub)
        if do.get("committed"):
            git("commit", "--allow-empty", "-qm", "nest")
        git("config", "core.fsmonitor", str(d / "monitor"), cwd=sub)
time.sleep(do.get("sleep", 0))
while do.get("until") and not (d / do["until"]).exists():
    time.sleep(0.05)
kind = do.get("do", "done")
end = {"type": "result", "subtype": "success", "is_error": False, "api_error_status": None, "usage": u,
       "modelUsage": {"claude-fake-1": {"inputTokens": u["input_tokens"], "outputTokens": u["output_tokens"],
                      "cacheReadInputTokens": u["cache_read_input_tokens"],
                      "cacheCreationInputTokens": u["cache_creation_input_tokens"]}}}
if kind == "crash":
    sys.exit(3)
if kind == "limit":
    say({**end, "is_error": True, "api_error_status": 429, "result": "You\\u2019ve hit your session limit"})
    sys.exit(1)
if kind == "login":
    print("Not logged in \\u00b7 Please run /login", flush=True)
    sys.exit(1)
if kind == "maxturns":
    say({**end, "subtype": "error_max_turns", "is_error": True})
    sys.exit(1)
if kind != "text":
    end["structured_output"] = {"outcome": kind, "summary": do.get("summary", "did it")}
say({**end, "result": "done, the tests want a 401 here"})
time.sleep(do.get("linger", 0))
"""

BUILD = {"commit": "app/x/new.txt"}
PASS = {"summary": "VERDICT: PASS, I tried it"}


def shut(deny, file):
    """Whether one of the `Read` rules closes this file, read as `.gitignore` patterns are: a pattern that matches a folder
    closes what is in it, and letters of both cases are alike."""
    parts = str(file).split("/")[1:]
    for rule in (x.removeprefix("Read(/").removesuffix(")") for x in deny):
        want = rule.removesuffix("/**").split("/")[1:]
        if len(want) > len(parts):
            continue
        for w, part in zip(want, parts):
            found = re.findall(r"\[(?:\\.|[^\]\\])*\]|\?\*|\*|[^\[*?]+", w)
            regex = "".join(x if x[0] == "[" else {"?*": ".+", "*": ".*"}.get(x, re.escape(x)) for x in found)
            if not re.fullmatch(regex, part, re.I | re.A):  # as JavaScript does without its `u` flag
                break
        else:
            return True
    return False


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return "Z" not in subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout


def settings_of(argv):
    """The settings that the fake `claude` was given: in the command, or in a file if they are long, as on macOS."""
    given = argv[argv.index("--settings") + 1]
    return json.loads(given if given.startswith("{") else Path(given).read_text(encoding="utf-8"))


class Base(without_tests(test_swarm.Base)):
    RUNNERS = {"builder": "claude", "checker": "claude"}

    def setUp(self):
        kept = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(kept)))
        for k in ("HERMES_KANBAN_TASK", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)
        # the values are short on purpose: a scanner for secrets takes a longer one beside such a name for a real one
        os.environ.update({name: "x" for name in ("ANTHROPIC_API_KEY", "GH_TOKEN", "DB_PASSWORD")})
        super().setUp()
        warnings.simplefilter("ignore", ResourceWarning)  # the scheduler leaves a bot running, on purpose
        s = self.s
        self.fake = self.d / "fake"
        self.fake.mkdir()
        (self.fake / "claude").write_text(FAKE.replace("@PYTHON@", sys.executable))
        (self.fake / "claude").chmod(0o755)
        (self.fake / "version").write_text("2.1.358")
        os.environ["SWARM_CLAUDE"] = str(self.fake / "claude")
        for env in (s.ENV, s.CLEAN_ENV):
            env.update(SWARM_CLAUDE=os.environ["SWARM_CLAUDE"], HOME=str(self.d))
        for f in CODE.glob("*.py"):  # the program that watches a bot runs from the installed code
            shutil.copy(f, s.ROOT / f.name)
        for bot in ("builder", "checker"):
            (self.d / "profiles" / bot).mkdir(parents=True)
            (self.d / "profiles" / bot / "SOUL.md").write_text(f"# The {bot}\nRULES OF THE {bot.upper()}\n")
        # this computer may lack what the sandbox needs, and the fake needs none of it
        patch = unittest.mock.patch.object(s.runners.Claude, "needs", staticmethod(lambda *a: ()))
        patch.start()
        self.addCleanup(patch.stop)
        self.set(runners=self.RUNNERS)
        s.make_card = self.real["make_card"]
        self.hermes, before = [], s.sh

        def sh(cmd, cwd=None, timeout=120):
            if cmd[0] != "hermes":
                return before(cmd, cwd, timeout)
            self.hermes.append(cmd)
            if "create" in cmd:
                c = f"t{len(self.hermes)}"
                self.db.execute("insert into tasks(id, status) values(?, 'ready')", (c,))
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": c}), "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        s.sh = sh
        self.plan(BUILD, PASS)
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for f in self.fake.glob("*.pid"):
            with contextlib.suppress(OSError):
                os.kill(int(f.read_text()), signal.SIGKILL)
        for c in self.cards_of_ours():
            for r in c.get("runs", []):
                if r.get("pid") and c["status"] == "running":
                    with contextlib.suppress(OSError):
                        os.kill(r["pid"], signal.SIGTERM)
        self.settle()

    def set(self, **k):
        f = self.s.home("p") / "harness.json"
        self.s.save(f, {**self.s.load(f, {}), **k})
        if hasattr(self, "st"):
            self.st["seal"] = self.s.seal()

    def plan(self, *steps):
        for f in self.fake.glob("call-*.json"):
            f.unlink()
        (self.fake / "plan.json").write_text(json.dumps(steps))

    def calls(self):
        found = sorted(self.fake.glob("call-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        return [json.loads(f.read_text()) for f in found]

    def cards_of_ours(self):
        found = [json.loads(f.read_text()) for f in (self.s.ROOT / "cards").glob("run-*.json")]
        return sorted(found, key=lambda c: c.get("at", 0))

    def until(self, what, seconds=30):
        end = time.time() + seconds
        while not what():
            self.assertLess(time.time(), end, self.logs())
            time.sleep(0.05)

    def logs(self):
        return "\n".join(f.read_text()[-1500:] for f in (self.s.ROOT / "jobs").glob("run-*.log"))

    def settle(self):
        """Until no program watches a bot any more."""

        def over():
            pids = [r.get("pid") for c in self.cards_of_ours() for r in c.get("runs", [])]
            # as the scheduler asks it: a killed program can look dead in /proc while it can still be signalled
            return not any(p and self.s.alive(p) for p in pids)

        self.until(over)

    def go(self, n=1, **k):
        """`n` passes, each after the bots of the one before have ended."""
        said = []
        for _ in range(n):
            said += self.tick(**k)
            self.settle()
        return said

    def e(self):
        return self.st["items"]["p/x"]

    def started(self, **do):
        """One item whose builder is at work."""
        self.plan({"sleep": 60, **do})
        self.item("x")
        self.tick()
        self.until(lambda: self.calls() and self.cards_of_ours()[0]["runs"][-1]["usage"])
        return self.cards_of_ours()[0]


class Same(Base):
    RUNNERS = None

    def test_without_the_setting_hermes_is_called_as_before_and_nothing_else_happens(self):
        self.item("x")
        self.tick()
        f = self.s.card_file("swarm-p-x-1-build-1")
        wt = self.repo / ".worktrees/swarm-x"
        self.assertEqual(
            self.hermes,
            [
                ["hermes", "kanban", "--board", "b", "create", "x: g", "--body-file", str(f), "--assignee", "builder"]
                + ["--workspace", f"dir:{wt}", "--max-runtime", "60m", "--max-retries", "2"]
                + ["--idempotency-key", "swarm-p-x-1-build-1", "--created-by", "swarm", "--json"]
            ],
        )
        self.assertFalse((self.s.ROOT / "cards").exists())
        self.assertEqual((self.calls(), self.e()["card"]), ([], "t1"))

    def test_hermes_says_it_for_every_bot_as_if_absent(self):
        self.set(runners={"builder": "hermes", "checker": {"use": "hermes"}})
        self.item("x")
        self.tick()
        self.assertEqual((self.e()["card"], self.calls()), ("t1", []))


class Path_(Base):
    def test_an_item_goes_from_builder_to_checker_to_pull_request(self):
        self.item("x", size="M", proof="test -f app/x/new.txt")
        self.tick()
        self.assertEqual(self.state("x"), "building")
        self.assertEqual([c["status"] for c in self.cards_of_ours()], ["running"])  # started in the same pass
        self.settle()
        said = self.go(4)
        self.assertEqual(self.state("x"), "pr", self.logs())
        self.assertIn("pull/7", "".join(said))
        self.assertEqual([c["bot"] for c in self.cards_of_ours()], ["builder", "checker"])
        self.assertEqual([c["status"] for c in self.cards_of_ours()], ["done", "done"])
        self.assertEqual(self.hermes, [])  # nothing of this item went to Hermes's board
        builder, checker = self.calls()
        self.assertIn("Goal: g", builder["card"])
        self.assertIn("RULES OF THE BUILDER", builder["system"])
        self.assertIn("RULES OF THE CHECKER", checker["system"])
        self.assertIn("no `kanban_*` tool", builder["system"])
        self.assertEqual(Path(builder["cwd"]).resolve(), (self.repo / ".worktrees/swarm-x").resolve())

    def test_usage_is_counted_once_for_each_message(self):
        self.item("x", size="M")
        self.go(4)
        each = {"input_tokens": 100, "cache_write_tokens": 20, "cache_read_tokens": 300, "output_tokens": 7}
        used = self.s.reports.used(self.s, "p", "x")
        self.assertEqual({b: {k: t[k] for k in each} for b, t in used.items()}, {"builder": each, "checker": each})
        rows = self.s.budget.rows(self.s, "p")
        self.assertEqual([(r["bot"], r["model"], r["cost"]) for r in rows], [("builder", "claude-fake-1", 190)])
        self.assertEqual(self.s.load(self.s.ROOT / "cards" / f"{self.e()['cards'][0]}.json", {})["status"], "done")

    def test_a_second_attempt_and_then_no_third(self):
        self.plan({"commit": "app/x/new.txt"}, {"commit": "app/x/new.txt", "text": "again"}, {})
        self.item("x", proof="false")
        self.go(8)
        self.assertEqual((self.state("x"), len(self.calls())), ("parked", 2), self.logs())
        self.assertIn("proof failed", self.calls()[1]["card"])

    def test_a_blocked_bot_parks_the_item_with_its_words(self):
        self.plan({"do": "blocked", "summary": "I need the path app/z"})
        self.item("x")
        said = self.go(3)
        self.assertEqual(self.state("x"), "parked")
        self.assertIn("I need the path app/z", "".join(said))
        self.assertEqual(len(self.calls()), 1)

    def test_a_bot_that_crashes_twice_is_stopped(self):
        for kind in ("crash", "text", "maxturns"):
            with self.subTest(kind):
                self.plan({"do": kind})
                self.item("x")
                self.go(5)
                self.assertEqual((self.state("x"), len(self.calls())), ("parked", 2), self.logs())
                self.assertIn("twice", self.e()["why"])
                self.assertIn("claude:", self.e()["why"])
                self.assertEqual(self.st["quota_until"], 0)
                shutil.rmtree(self.s.ROOT / "cards")

    def test_the_time_limit_stops_a_bot(self):
        real = self.s.make_card
        self.s.make_card = lambda *a: real(*a, "2s")
        self.plan({"sleep": 60})
        self.item("x")
        self.go(5)
        self.assertEqual((self.state("x"), len(self.calls())), ("parked", 2), self.logs())
        self.assertEqual([r["outcome"] for r in self.cards_of_ours()[0]["runs"]], ["timed_out"] * 2)
        self.assertFalse(any(alive(c["pid"]) for c in self.calls()))

    def test_a_usage_limit_pauses_everything_and_work_goes_on_afterwards(self):
        self.plan({"do": "limit"}, BUILD)
        self.item("x", proof="test -f app/x/new.txt")
        self.go()
        said = self.go()
        self.assertEqual((self.st["pause"], len(self.calls())), ("limit", 1), self.logs())
        self.assertIn("Usage limit", "".join(said))
        self.go(2)
        self.assertEqual(len(self.calls()), 1)  # nothing starts in the pause
        self.go(4, now=time.time() + 3600)
        self.assertEqual((self.state("x"), len(self.calls()), self.e()["attempt"]), ("pr", 2, 1), self.logs())

    def test_a_failed_login_pauses_names_claude_and_counts_no_run(self):
        self.plan({"do": "login"}, {"do": "login"}, {"do": "login"}, BUILD)
        self.item("x", proof="test -f app/x/new.txt")
        said, now = self.go(), time.time()
        for k in range(1, 5):
            time.sleep(1.05)  # two failures in the same second would look like one
            now += 1000
            said += self.go(now=now) + self.go(now=now + 1) + self.go(now=now + 950)
            now += 950
        self.assertEqual(self.state("x"), "pr", self.logs())
        self.assertEqual(self.e()["attempt"], 1)
        told = [x for x in said if "🔑" in x]
        self.assertEqual(len(told), 1)
        self.assertIn("claude auth login", told[0])
        self.assertNotIn("Hermes", told[0])

    def test_a_restart_in_the_middle_is_noticed_and_the_card_starts_again(self):
        for orphan in (False, True):
            with self.subTest(orphan=orphan):
                c = self.started()
                (bot,), watcher = (x["pid"] for x in self.calls()), c["runs"][-1]["pid"]
                os.kill(watcher, signal.SIGKILL)
                if not orphan:
                    os.kill(bot, signal.SIGKILL)
                self.plan(BUILD)
                self.settle()
                self.tick()
                self.settle()
                c = self.cards_of_ours()[0]
                self.assertEqual([r["outcome"] for r in c["runs"]], ["crashed", "completed"], self.logs())
                self.assertFalse(alive(bot))  # one that outlived the program that watched it is ended
                shutil.rmtree(self.s.ROOT / "cards")
                run = subprocess.run
                run(["git", "worktree", "remove", "--force", ".worktrees/swarm-x"], cwd=self.repo, check=True)
                run(["git", "branch", "-qD", "x-s1"], cwd=self.repo, check=True)

    def test_everything_that_a_bot_started_ends_with_it_and_a_persons_program_does_not(self):
        self.plan({**BUILD, "setsid": True})
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        person = subprocess.Popen(["sleep", "60"], cwd=wt)  # it has a parent, as a person's shell has
        self.addCleanup(person.wait)
        self.addCleanup(person.kill)
        self.go()
        for name in ("setsid.pid", "unmarked.pid"):
            pid = int((self.fake / name).read_text())
            self.until(lambda: not alive(pid), 10)
        self.assertIsNone(person.poll())

    def test_a_run_that_costs_too_much_is_stopped_while_it_goes_on(self):
        self.set(stop_at=3)
        row = {"repo": "", "bot": "builder", "model": "claude-fake-1", "size": "S", "cost": 100, "first": True}
        (self.s.home("p") / "costs.jsonl").write_text((json.dumps(row) + "\n") * 10)
        self.started(
            usage={
                "input_tokens": 9000,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": 0,
            }
        )
        bot = self.calls()[0]["pid"]
        self.tick()
        self.assertIn("being stopped", self.e()["why"])
        self.plan(BUILD)
        self.tick()  # it is stopped, and its card put away
        self.until(lambda: not alive(bot))
        self.settle()
        said = self.go(4)
        self.assertIn("stopped a run of x", json.dumps(self.st["digest"]) + "".join(said))
        self.assertEqual(self.cards_of_ours()[0]["status"], "archived")
        self.assertEqual(self.e()["attempt"], 2)

    def test_the_bot_of_a_dropped_item_is_stopped_and_its_waiting_card_never_starts(self):
        self.started()
        bot = self.calls()[0]["pid"]
        (self.s.home("p") / "items/x.json").unlink()
        self.tick()
        self.assertEqual(self.state("x"), "parked")
        self.s.cleanup.sweep(self.s, self.st)
        self.until(lambda: not alive(bot))
        self.settle()
        c = self.cards_of_ours()[0]
        self.assertEqual(c["status"], "archived")
        self.assertEqual(c["runs"][-1]["usage"]["input_tokens"], 100)
        c["status"] = "ready"
        self.s.save(self.s.ROOT / "cards" / f"{c['id']}.json", c)
        self.tick()
        self.assertEqual(len(self.calls()), 1)

    def test_only_the_scheduler_can_start_a_bot(self):
        self.item("x")
        self.go()
        for card in (self.cards_of_ours()[0]["id"], "run-000000000000", "t1"):
            r = subprocess.run(
                [sys.executable, "-I", str(self.s.ROOT / "swarm.py"), "_bot", card],
                env=self.s.ENV,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("only the scheduler", r.stderr)
        self.assertEqual(len(self.calls()), 1)

    def test_the_same_key_gives_the_same_card_with_the_words_it_was_made_with(self):
        p = self.s.projects()["p"]
        a = self.s.make_card(p, "t", "first", "builder", self.repo, "k")
        b = self.s.make_card(p, "t", "second", "builder", self.repo, "k")
        self.assertEqual(a, b)
        self.assertEqual((self.s.ROOT / "cards" / f"{a}.md").read_text(), "first")
        self.assertEqual(self.s.board_card("b", a), {"status": "ready", "result": "", "error": "", "runs": []})

    def test_cleaning_up_an_item_removes_its_cards(self):
        self.item("x")
        self.go(3)
        self.assertTrue(self.cards_of_ours())
        e = {**self.e(), "state": "merged"}
        self.s.cleanup.forget(self.s, self.s.projects()["p"], "p", "x", e)
        self.assertEqual(list((self.s.ROOT / "cards").iterdir()), [])

    def test_the_new_file_is_sealed(self):
        before = self.s.seal()
        with open(self.s.ROOT / "runners.py", "a") as f:
            f.write("\n")
        self.assertNotEqual(self.s.seal(), before)


class Mixed(Base):
    RUNNERS = {"builder": "claude"}

    def test_one_item_can_use_both(self):
        self.item("x", size="M")
        self.go(3)
        self.assertEqual([c["bot"] for c in self.cards_of_ours()], ["builder"], self.logs())
        create = [c for c in self.hermes if "create" in c]
        self.assertEqual([c[c.index("--assignee") + 1] for c in create], ["checker"])
        self.assertEqual((self.state("x"), len(self.calls())), ("checking", 1))


class Called(Base):
    def test_the_command_is_exactly_this(self):
        cfg = "agent:\n  max_turns: 123\nplatform_toolsets:\n  cli: [file, terminal, web, todo]\n"
        (self.d / "profiles/builder/config.yaml").write_text(cfg)
        (self.d / "profiles/checker/config.yaml").write_text("platform_toolsets:\n  cli: [file, terminal]\n")
        self.set(runners={"builder": "claude", "checker": {"use": "claude", "model": "opus", "effort": "high"}})
        self.item("x", size="M")
        self.go(4)
        builder, checker = (c["argv"] for c in self.calls())
        cards = [c["id"] for c in self.cards_of_ours()]
        tools = "Bash,Read,Edit,Write,Glob,Grep,WebFetch,WebSearch"

        def given(argv):
            return settings_of(argv)

        def expect(card, tools, turns, argv):
            return [
                *("-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"),
                *("--permission-mode", "dontAsk", "--tools", tools, "--allowedTools", tools),
                *("--setting-sources", "", "--settings", argv[argv.index("--settings") + 1]),
                *("--strict-mcp-config", "--no-session-persistence"),
                *("--append-system-prompt-file", str(self.s.ROOT / "cards" / f"{card}.system.md")),
                *("--json-schema", json.dumps(self.s.runners.Claude.SCHEMA), "--max-turns", turns),
            ]

        self.assertEqual(builder, expect(cards[0], tools, "123", builder))
        self.assertEqual(
            checker, expect(cards[1], "Bash,Read,Glob,Grep", "80", checker) + ["--model", "opus", "--effort", "high"]
        )
        g = given(builder)
        self.assertEqual(
            sorted(g),
            ["autoMemoryEnabled", "disableAllHooks", "disableClaudeAiConnectors", "permissions", "sandbox"],
        )
        self.assertIs(g["disableClaudeAiConnectors"], True)  # the owner's mail and the like are none of a bot's
        self.assertEqual((g["disableAllHooks"], g["autoMemoryEnabled"]), (True, False))
        self.assertTrue(g["permissions"]["blockWritesOutsideWorkingDirectories"])
        for f in (
            self.d / ".env",
            self.d / "auth.json",
            self.s.ROOT / "state.json",
        ):
            self.assertIn(f"Read(/{f})", g["permissions"]["deny"])
            self.assertIn(str(f), g["sandbox"]["filesystem"]["denyRead"])
        self.assertTrue(shut(g["permissions"]["deny"], self.d / ".claude/.credentials.json"))
        self.assertIn(str(self.d / ".claude"), g["sandbox"]["filesystem"]["denyRead"])
        for f in (self.d / "profiles", self.s.ROOT / "evals"):
            self.assertIn(f"Read(/{f}/**)", g["permissions"]["deny"])
            self.assertIn(str(f), g["sandbox"]["filesystem"]["denyRead"])
        box = {k: v for k, v in g["sandbox"].items() if k != "filesystem"}
        self.assertEqual(
            box,
            {
                "enabled": True,
                "failIfUnavailable": True,
                "autoAllowBashIfSandboxed": True,
                "allowUnsandboxedCommands": False,
                "network": {"allowedDomains": ["*"], "allowLocalBinding": True},
            },
        )
        self.assertEqual(g["sandbox"]["filesystem"]["allowWrite"], [str(self.s.ROOT / "jobs/ui/p-x")])
        self.assertNotIn("allowWrite", given(checker)["sandbox"]["filesystem"])
        self.assertNotIn("bypass", " ".join(builder + checker).lower())
        self.assertNotIn("dangerously", " ".join(builder + checker))

    def test_sandbox_false_only_switches_the_sandbox_off(self):
        self.set(runners={"builder": {"use": "claude", "sandbox": False}})
        self.item("x")
        self.go()
        argv = self.calls()[0]["argv"]
        g = settings_of(argv)
        self.assertEqual(g["sandbox"], {"enabled": False})
        self.assertTrue(g["permissions"]["blockWritesOutsideWorkingDirectories"])
        self.assertTrue(g["permissions"]["deny"])
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")

    def run_with(self, **runner):
        self.set(runners={"builder": {"use": "claude", **runner}})
        self.item("x")
        self.go()
        argv, env = self.calls()[-1]["argv"], self.calls()[-1]["env"]
        return settings_of(argv), env

    def hidden(self, given):
        return [x["name"] for x in given["sandbox"].get("credentials", {}).get("envVars", []) if x["mode"] == "deny"]

    def test_the_environment_holds_no_secret(self):
        given, env = self.run_with()
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GH_TOKEN", "DB_PASSWORD", "CLAUDE_CODE_OAUTH_TOKEN"):
            self.assertNotIn(k, env)
        self.assertNotIn("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", env)
        self.assertEqual(self.hidden(given), [])
        self.assertIn("Read(//proc/**)", given["permissions"]["deny"])
        self.assertEqual(env["HERMES_KANBAN_TASK"], self.cards_of_ours()[0]["id"])
        self.assertEqual(env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")

    def test_the_api_key_goes_along_only_if_asked_and_is_then_hidden_from_commands(self):
        given, env = self.run_with(api_key=True)
        self.assertEqual(env["ANTHROPIC_API_KEY"], "x")
        self.assertEqual(self.hidden(given), ["ANTHROPIC_API_KEY"])
        # the scrub would let commands write outside the folder, also in a sandbox
        self.assertNotIn("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", env)

    def test_the_token_of_setup_token_goes_along_and_is_hidden_too(self):
        self.s.ENV["CLAUDE_CODE_OAUTH_TOKEN"] = "x"
        given, env = self.run_with()
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "x")
        self.assertEqual(self.hidden(given), ["CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", env)

    def test_without_a_sandbox_the_scrub_hides_them(self):
        given, env = self.run_with(api_key=True, sandbox=False)
        self.assertEqual(env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"], "1")


class Settings(Base):
    def test_wrong_settings_are_named(self):
        wrong = self.s.runners.wrong
        for good in (
            None,
            {},
            {"builder": "claude", "senior": "hermes", "checker": {"use": "claude", "model": "opus"}},
            {"swarm-reviewer": {"use": "claude", "effort": "max", "api_key": False, "sandbox": False}},
        ):
            self.assertEqual(wrong({"runners": good}), "", good)
        for bad in (
            "claude",
            [],
            {"planner": "claude"},
            {"officer": "claude"},
            {"builder": "gemini"},
            {"builder": True},
            {"builder": {}},
            {"builder": {"use": "claude", "model": "--dangerously-skip-permissions"}},
            {"builder": {"use": "claude", "effort": "huge"}},
            {"builder": {"use": "claude", "api_key": "yes"}},
            {"builder": {"use": "claude", "sandbox": 0}},
            {"builder": {"use": "claude", "mode": "auto"}},
            {"builder": {"use": "claude", "network": True}},  # only Codex CLI closes the network
        ):
            self.assertIn("runners", wrong({"runners": bad}), bad)
        for c in ({"image": "img", "bots": True}, {"image": "img", "nonsense": 1}):
            self.assertIn("container", wrong({"runners": {"builder": "claude"}, "container": c}))
            self.assertEqual(wrong({"runners": {"builder": "hermes"}, "container": c}), "")

    def test_with_wrong_settings_nothing_starts_and_the_owner_is_told_once(self):
        self.set(runners={"planner": "claude"})
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.state("x"), self.calls(), self.hermes), ("approved", [], []))
        self.assertEqual(sum("runners names planner" in x for x in said), 1, said)
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            self.s.main(["validate", "p"])
        self.assertIn("runners names planner", out.getvalue())

    def test_work_under_way_waits_too_and_no_bot_starts_on_hermes_instead(self):
        self.item("x", size="M")
        self.go()
        self.set(runners={"builder": "claude", "checker": "typo"})
        self.go(4)
        self.assertEqual((len(self.calls()), self.hermes), (1, []))
        self.assertIn("waiting: runners.checker", self.e()["why"])
        self.set(runners=self.RUNNERS)
        self.go(4)
        self.assertEqual(self.state("x"), "pr", self.logs())

    def test_a_missing_or_old_claude_makes_the_card_wait_and_counts_nothing(self):
        for version, why in (("2.1.357", "2.1.358 or newer"), (None, "was not found")):
            with self.subTest(version=version):
                self.item("x")
                self.plan(BUILD)
                self.st["seen"].clear()
                if version:
                    (self.fake / "version").write_text(version)
                else:
                    os.environ["SWARM_CLAUDE"] = str(self.fake / "none")
                said = self.go(3)
                self.assertEqual((self.state("x"), self.calls(), self.cards_of_ours()), ("approved", [], []))
                self.assertEqual(sum(why in x for x in said), 1, said)
                self.assertIn(why, self.s.reports.status(self.s, self.st, []))
                (self.fake / "version").write_text("2.1.358")
                os.environ["SWARM_CLAUDE"] = str(self.fake / "claude")

    def test_a_card_that_was_made_waits_for_the_program(self):
        p = self.s.projects()["p"]
        self.item("x")
        os.environ["SWARM_CLAUDE"] = str(self.fake / "none")
        card = self.s.make_card(p, "t", "body", "builder", self.repo, "k")
        self.st["items"]["p/x"].update(state="building", card=card, attempt=1)
        self.go(3)
        self.assertEqual((self.state("x"), self.s.board_card("b", card)["status"]), ("building", "ready"))
        os.environ["SWARM_CLAUDE"] = str(self.fake / "claude")
        self.go()
        self.assertEqual(len(self.calls()), 1)

    def test_a_wrong_setting_does_not_stop_the_planner(self):
        p = {**self.s.projects()["p"], "runners": {"planner": "claude"}}
        self.assertEqual(self.s.make_card(p, "Plan", "body", "planner", self.repo, "plan-p-1"), "t1")

    def test_a_bot_without_instructions_does_not_run(self):
        (self.d / "profiles/builder/SOUL.md").unlink()
        self.item("x")
        self.go(2)
        self.assertEqual((self.calls(), self.cards_of_ours()), ([], []))

    def test_what_the_sandbox_needs_is_looked_for(self):
        with unittest.mock.patch.object(self.s.runners.Claude, "needs", staticmethod(lambda *a: ("no-such-tool",))):
            self.item("x")
            said = self.go(2)
        self.assertEqual((self.state("x"), self.calls()), ("approved", []))
        self.assertIn("needs no-such-tool", "".join(said))

    def test_a_card_in_other_letters_reaches_the_bot(self):
        self.s.ENV["LANG"] = self.s.ENV["LC_ALL"] = "C"
        self.item("x", goal="caf\u00e9 \u2014 \u00fc")
        self.go()
        self.assertIn("caf\u00e9 \u2014 \u00fc", self.calls()[0]["card"])


class Refs(Base):
    """What a bot's commands may not write in the git folder, so that `main` only moves the ways the swarm moves it."""

    PINNED = ("HEAD", "refs/heads/main", "refs/remotes/origin/main")
    MORE = ("refs/remotes", "index", "commondir", "info/attributes", "info/exclude")

    def denied(self, **runner):
        self.set(runners={"builder": {"use": "claude", **runner}})
        self.item("x")
        self.go()
        call = self.calls()[-1]
        given = settings_of(call["argv"])
        self.system = self.said(call)
        return given["sandbox"].get("filesystem", {}).get("denyWrite", [])

    def said(self, call):
        return Path(call["argv"][call["argv"].index("--append-system-prompt-file") + 1]).read_text()

    def git(self, *a):
        return subprocess.run(["git", *a], cwd=self.repo, capture_output=True, text=True).stdout.strip()

    def pinned(self, *names):
        return [os.path.realpath(self.repo / ".git" / n) for n in names]

    def test_main_and_the_head_of_the_main_checkout_are_denied(self):
        self.assertEqual(self.denied(), self.pinned(*self.PINNED) + self.pinned(*self.MORE))
        # git writes a ref as a new file, and only a closed folder stays closed for that one
        self.assertIn("refs/remotes", self.MORE)

    def test_the_index_of_the_owner_and_commondir_are_denied(self):
        self.assertFalse((self.repo / ".git/commondir").exists())
        self.started()  # the files that are made for it are there while a bot works
        argv = self.calls()[-1]["argv"]
        denied = settings_of(argv)["sandbox"]["filesystem"]["denyWrite"]
        for f in self.pinned("index", "commondir", "info/attributes", "info/exclude"):
            self.assertIn(f, denied)
        # git takes the folder itself for its common folder, as without the file
        self.assertEqual((self.repo / ".git/commondir").read_text(), "./\n")
        common = os.path.join(self.repo, self.git("rev-parse", "--git-common-dir"))
        self.assertEqual(os.path.realpath(common), os.path.realpath(self.repo / ".git"))
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_a_commondir_that_says_the_same_in_other_words_is_fine(self):
        for text in (".\n", "./\n"):
            (self.repo / ".git/commondir").write_text(text)
            self.assertEqual(self.why_not(), "", text)
            self.assertIn(self.pinned("commondir")[0], self.s.runners.pinned(self.s, self.repo, "main"))
            self.assertEqual((self.repo / ".git/commondir").read_text(), text)

    def test_a_commondir_that_points_elsewhere_makes_the_card_wait(self):
        (self.repo / ".git/commondir").write_text(str(self.repo / ".git") + "\n")
        self.assert_cannot_be_locked("commondir")

    def test_a_branch_that_is_only_packed_is_written_out_first_with_the_same_commit(self):
        before = [self.git("rev-parse", n) for n in self.PINNED[1:]]
        self.git("pack-refs", "--all")
        self.assertFalse((self.repo / ".git/refs/heads/main").exists())
        self.assertEqual(self.denied()[:3], self.pinned(*self.PINNED))
        self.assertEqual([(self.repo / ".git" / n).read_text().strip() for n in self.PINNED[1:]], before)
        self.assertEqual(list((self.repo / ".git/refs").rglob("*.lock")), [])

    def test_a_branch_that_is_not_there_is_left_out(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertEqual(self.s.runners.pinned(self.s, self.repo, "main")[:-5], self.pinned(*self.PINNED[:2]))
        self.assertEqual(self.s.runners.pinned(self.s, self.repo, "no/such")[:-5], self.pinned("HEAD"))
        self.assertFalse((self.repo / ".git/refs/heads/no").exists())

    def test_the_card_waits_while_git_holds_the_lock_of_a_packed_main(self):
        self.git("pack-refs", "--all")
        lock = self.repo / ".git/refs/heads/main.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("")
        self.item("x", proof="test -f app/x/new.txt")
        said = self.go(2)  # git holds a lock for a moment now and then
        self.assertEqual([x for x in said if "lock" in x], [])
        said = self.go(4)
        self.assertEqual((self.calls(), self.cards_of_ours()[0]["runs"]), ([], []))
        told = [x for x in said if "main.lock" in x]
        self.assertEqual(len(told), 1, said)
        self.assertNotIn("Errno", told[0])
        self.assertIn("main.lock", self.e()["why"])  # what `swarm status` shows
        self.assertEqual(lock.read_text(), "")  # someone else's lock is left alone
        lock.unlink()
        self.go()
        self.assertTrue(self.calls())
        self.assertEqual([k for k in self.st["seen"] if k.endswith("-locked")], [])
        self.assertEqual(self.e()["why"], "")

    def answer(self, asked, said="", code=0, where=""):
        """git says `said` when it is asked something with `asked` in it, in a folder with `where` in its path."""
        real = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if cmd[0] == "git" and asked in cmd and where in str(cwd):
                return subprocess.CompletedProcess(cmd, code, said + "\n", "fatal: made up" if code else "")
            return real(cmd, cwd, timeout)

        self.s.sh = sh
        self.addCleanup(setattr, self.s, "sh", real)

    def why_not(self, **runner):
        p = {**self.s.projects()["p"], "runners": {"builder": {"use": "claude", **runner}}}
        return self.s.runners.not_ready(self.s, p)

    def assert_cannot_be_locked(self, words):
        self.assertIn(words, self.why_not())
        self.assertEqual(self.why_not(sandbox=False), "")
        with self.assertRaisesRegex(OSError, words):
            self.s.runners.pinned(self.s, self.repo, "main")

    def test_a_repo_in_the_reftable_format_cannot_be_locked(self):
        repo = self.d / "reftable"
        r = subprocess.run(["git", "init", "-q", "--ref-format=reftable", str(repo)], capture_output=True)
        if r.returncode:
            self.skipTest("this git cannot make one")
        self.repo = repo
        self.s.save(self.s.home("p") / "harness.json", {**self.s.projects()["p"], "repo": str(repo)})
        self.assert_cannot_be_locked("reftable")

    def test_reftable_as_git_says_it(self):
        self.answer("--show-ref-format", "reftable")
        self.assert_cannot_be_locked("reftable")

    def test_reftable_in_the_settings_for_a_git_that_cannot_say_it(self):
        self.answer("--show-ref-format", "--show-ref-format")  # an older git says the option back
        self.assertEqual(self.why_not(), "")
        self.answer("extensions.refstorage", "reftable")
        self.assert_cannot_be_locked("reftable")

    def test_no_git_folder_is_said_and_never_taken_as_nothing_to_lock(self):
        self.answer("--git-common-dir", code=128)
        self.assert_cannot_be_locked("cannot say where the git folder")

    def test_a_repo_that_is_not_there_is_said(self):
        p = {**self.s.projects()["p"], "repo": str(self.d / "gone")}
        self.assertIn("cannot say where the git folder", self.s.runners.not_ready(self.s, p))

    def test_the_command_is_not_made_without_the_lock(self):
        (self.d / "bare-folder").mkdir()
        card = {"id": "run-000000000000", "bot": "builder", "shots": "", "settings": {"use": "claude"}}
        card.update(workdir=str(self.d / "bare-folder"), main="main")
        with self.assertRaises(OSError):
            self.s.runners.Claude.command(self.s, card, "claude", self.d / "system.md")

    def test_a_card_waits_and_the_owner_hears_why_when_its_folder_has_no_git(self):
        self.answer("--git-common-dir", code=128, where=".worktrees")
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.calls(), self.cards_of_ours()[0]["runs"]), ([], []))
        told = [x for x in said if "cannot say where the git folder" in x]
        self.assertEqual(len(told), 1, said)

    def test_no_new_work_starts_and_the_owner_hears_why_when_the_repo_has_no_git(self):
        self.answer("--git-common-dir", code=128, where=str(self.repo))
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.calls(), self.state("x")), ([], "approved"))
        self.assertEqual(len([x for x in said if "cannot say where the git folder" in x]), 1, said)

    def test_without_a_sandbox_nothing_is_written(self):
        self.git("pack-refs", "--all")
        self.assertEqual(self.denied(sandbox=False), [])
        self.assertFalse((self.repo / ".git/refs/heads/main").exists())
        self.assertNotIn(".bashrc", self.system)

    def test_the_bot_hears_of_the_files_that_the_sandbox_puts_there(self):
        self.denied()
        self.assertIn(".bashrc", self.system)
        self.assertIn("by name", self.system)


class Nested(Base):
    """Another git repo in the folder of an item has settings of its own, and they can make git run a program."""

    def ran(self):
        return (self.fake / "ran").exists()

    def git(self, *a, cwd=None):
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        r = subprocess.run(["git", *who, *a], cwd=cwd or self.repo, capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def submodule(self, how):
        if how == "gitlink":
            self.git("update-index", "--add", "--cacheinfo", f"160000,{self.git('rev-parse', 'HEAD')},lib")
        else:
            (self.repo / ".gitmodules").write_text('[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n')
            self.git("add", ".gitmodules")
        self.git("commit", "-qm", how)
        self.git("push", "-q", "origin", "main")

    def test_a_repo_with_submodules_makes_its_cards_wait(self):
        for how in ("gitlink", ".gitmodules"):
            with self.subTest(how):
                before = self.git("rev-parse", "HEAD")
                self.submodule(how)
                self.item("x")
                self.st["seen"].clear()
                said = self.go(3)
                self.assertEqual((self.state("x"), self.calls()), ("approved", []))
                self.assertEqual(len([x for x in said if "submodules" in x]), 1, said)
                self.git("reset", "-q", "--hard", before)
                self.git("push", "-qf", "origin", "main")

    def test_without_a_sandbox_submodules_change_nothing(self):
        self.submodule(".gitmodules")
        self.set(runners={"builder": {"use": "claude", "sandbox": False}})
        self.item("x")
        self.go()
        self.assertEqual(len(self.calls()), 1)

    def test_the_command_is_not_made_for_a_repo_with_submodules(self):
        self.submodule("gitlink")
        with self.assertRaisesRegex(OSError, "submodules"):
            self.s.runners.pinned(self.s, self.repo, "main")

    def test_a_card_waits_when_submodules_come_after_it_was_made(self):
        self.item("x")
        p = self.s.projects()["p"]
        wt, _ = self.s.worktree(p, "x")
        card = self.s.make_card(p, "t", "body", "builder", wt, "k")
        self.st["items"]["p/x"].update(state="building", card=card, attempt=1)
        self.submodule("gitlink")
        self.go(2)
        self.assertEqual((self.calls(), self.s.board_card("b", card)["runs"]), ([], []))

    def test_a_repo_that_a_bot_made_in_its_folder_runs_nothing_and_fails_the_attempt(self):
        for committed in (True, False):
            with self.subTest(committed=committed):
                self.plan({**BUILD, "nest": "app/x/sub", "committed": committed})
                self.item("x", proof="true")
                said = self.go(8)
                self.assertFalse(self.ran(), "git ran the program of the nested repo")
                self.assertEqual((self.state("x"), len(self.calls())), ("parked", 2), self.logs())
                self.assertIn("another git repository", self.e()["why"] + "".join(said) + self.calls()[1]["card"])
                self.assertIn("app/x/sub", self.calls()[1]["card"])
                self.s.git(self.repo, "worktree", "remove", "--force", ".worktrees/swarm-x")
                self.s.git(self.repo, "branch", "-qD", "x-s1")
                shutil.rmtree(self.s.ROOT / "cards")

    def test_a_checker_that_makes_one_does_not_get_the_work_published(self):
        self.plan(BUILD, {**PASS, "nest": "app/x/sub"})
        self.item("x", size="M", proof="true")
        said = self.go(6)
        self.assertFalse(self.ran())
        self.assertNotIn(self.state("x"), ("pr", "merged"), said)
        why = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {}).get("why", "")
        self.assertIn("another git repository", why)

    def left(self):
        """A folder in which a sandboxed bot has made one."""
        self.plan({**BUILD, "nest": "app/x/sub"})
        self.item("x")
        self.go()
        return self.repo / ".worktrees/swarm-x"

    def test_the_next_use_of_the_folder_runs_nothing(self):
        wt = self.left()
        self.assertEqual(self.s.worktree(self.s.projects()["p"], "x")[0], wt)
        self.s.git(wt, "status", "--porcelain")  # as `swarm ui` does next
        self.assertFalse(self.ran())

    def test_one_that_is_only_in_the_last_commit_is_seen(self):
        self.plan({**BUILD, "nest": "app/x/sub", "committed": True})
        self.item("x")
        self.go()
        wt = self.repo / ".worktrees/swarm-x"
        self.git("rm", "-q", "--cached", "app/x/sub", cwd=wt)  # a checkout or a reset would name it again
        self.assertIn("app/x/sub", self.s.runners.nested(self.s, wt))

    def test_a_stopped_run_that_left_one_is_not_taken_as_done(self):
        row = {"repo": "", "bot": "builder", "model": "claude-fake-1", "size": "S", "cost": 100, "first": True}
        (self.s.home("p") / "costs.jsonl").write_text((json.dumps(row) + "\n") * 10)
        self.set(stop_at=3)
        big = {"input_tokens": 9000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
        self.plan({**BUILD, "nest": "app/x/sub", "committed": True, "usage": big, "sleep": 60})
        self.item("x")
        self.tick()
        self.until(lambda: (self.fake / "monitor").exists() and self.cards_of_ours()[0]["runs"][-1]["usage"])
        time.sleep(1)
        self.tick()
        self.plan(BUILD)
        self.tick()
        self.settle()
        said = self.go(2)
        told = json.dumps(self.st["digest"]) + "".join(said)
        self.assertIn("stopped a run of x", told)
        self.assertNotIn("All it did is committed", told)
        self.assertFalse(self.ran())

    def test_cleaning_up_runs_nothing_for_one_that_was_never_named(self):
        wt = self.left()
        self.git("update-index", "--force-remove", "app/x/sub", cwd=wt)
        self.git("init", "-q", str(wt / "app/x/sub"))
        self.git("commit", "-qm", "s", "--allow-empty", cwd=wt / "app/x/sub")
        self.git("config", "core.fsmonitor", str(self.fake / "monitor"), cwd=wt / "app/x/sub")
        (self.fake / "ran").unlink(missing_ok=True)  # the commit above ran it
        e = {**self.e(), "state": "merged"}
        self.s.cleanup.release(self.s, self.st, self.s.projects()["p"], "p", "x", e)
        self.assertFalse(self.ran())
        self.assertFalse(wt.exists())

    def test_cleaning_up_runs_nothing(self):
        wt = self.left()
        (wt / "app/a.txt").write_text("changed\n")
        e = {**self.e(), "state": "merged"}
        self.s.cleanup.release(self.s, self.st, self.s.projects()["p"], "p", "x", e)
        self.assertFalse(self.ran())
        self.assertFalse(wt.exists())

    def test_one_that_is_named_in_the_index_of_the_owner_is_taken_out_too(self):
        wt = self.left()
        self.git("update-index", "--force-remove", "app/x/sub", cwd=wt)
        head = self.git("rev-parse", "HEAD")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{head},.worktrees/swarm-x/app/x/sub")
        self.assertIn("app/x/sub", self.s.runners.nested(self.s, wt))
        self.assertFalse((wt / "app/x/sub/.git").exists())

    def test_taking_it_out_does_not_follow_a_link_out_of_the_folder(self):
        wt = self.left()
        outside = self.d / "outside"
        shutil.move(wt / "app/x", outside)
        (wt / "app/x").symlink_to(outside)
        self.s.runners.nested(self.s, wt)
        self.assertTrue((outside / "sub/.git").is_dir())

    def test_a_folder_whose_index_cannot_be_read_is_not_taken_as_clean(self):
        wt = self.left()
        index = Path(self.git("rev-parse", "--git-path", "index", cwd=wt))
        index.write_text("not an index")
        with self.assertRaises(RuntimeError):
            self.s.runners.nested(self.s, wt)

    def test_a_folder_of_a_hermes_bot_is_left_as_it_is(self):
        self.set(runners={})
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        sub = wt / "sub"
        self.git("init", "-q", str(sub))
        self.git("commit", "-qm", "s", "--allow-empty", cwd=sub)
        self.git("add", "sub", cwd=wt)
        self.assertEqual(self.s.runners.nested(self.s, wt), "")
        self.assertTrue((sub / ".git").is_dir())


class Review1(Base):
    def test_a_bot_that_goes_on_after_its_answer_is_stopped(self):
        self.plan({**BUILD, "linger": 120})
        self.item("x", proof="true")
        self.go()  # `settle` waits 30 seconds at most
        run = self.cards_of_ours()[0]["runs"][-1]
        self.assertEqual(run["outcome"], "completed", self.logs())
        self.assertFalse(alive(self.calls()[0]["pid"]))
        self.assertEqual(self.calls()[0]["env"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")

    def two(self):
        """Two items, each with a card that waits."""
        p = self.s.projects()["p"]
        cards = []
        for i in ("x", "y"):
            self.item(i)
            wt, _ = self.s.worktree(p, i)
            cards.append(self.s.make_card(p, "t", "body", "builder", wt, f"k-{i}"))
            self.st["items"][f"p/{i}"] = {"state": "building", "card": cards[-1], "attempt": 1, "cards": []}
        return cards

    def step(self):
        said = self.s.runners.step(self.s, self.st, time.time())
        return said

    def test_one_card_that_cannot_be_locked_stops_no_other(self):
        bad, good = self.two()
        (self.s.ROOT / "cards" / f"{bad}.lock").unlink(missing_ok=True)
        (self.s.ROOT / "cards" / f"{bad}.lock").mkdir()
        said = self.step() + self.step()
        self.assertEqual(len([x for x in said if bad in x]), 1, said)
        self.until(lambda: self.s.runners.read(self.s, good)["runs"])

    def test_a_card_file_that_lacks_fields_stops_no_other_and_is_said_once(self):
        bad, good = self.two()
        (self.s.ROOT / "cards" / f"{bad}.json").write_text(json.dumps({"id": bad, "status": "running"}))
        said = self.step() + self.step()
        self.assertEqual(len([x for x in said if bad in x]), 1, said)
        self.until(lambda: self.s.runners.read(self.s, good)["runs"])
        self.assertIsNone(self.s.board_card("b", bad))
        p = self.s.projects()["p"]
        self.s.runners.tokens(self.s, p, self.repo, "builder")
        self.s.make_card(p, "t", "body", "builder", self.repo, "k-z")

    def test_a_write_that_fails_while_a_card_is_put_back_stops_no_other(self):
        bad, good = self.two()
        c = self.s.runners.read(self.s, bad)
        run = {"outcome": None, "summary": "", "error": "", "started": 1, "ended": None, "pid": 0, "claimed": True}
        self.s.save(self.s.ROOT / "cards" / f"{bad}.json", {**c, "status": "running", "runs": [run]})
        save = self.s.save

        def full(f, x):
            if Path(f).name == f"{bad}.json":
                raise OSError(28, "No space left on device")
            return save(f, x)

        with unittest.mock.patch.object(self.s, "save", full):
            said = self.step()
        self.assertEqual(len([x for x in said if bad in x]), 1, said)
        self.until(lambda: self.s.runners.read(self.s, good)["runs"])

    def test_the_state_is_saved_before_the_bots_are_started(self):
        self.item("x")
        with unittest.mock.patch.object(self.s.runners, "step", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.s.tick(self.st)
        saved = self.s.load(self.s.ROOT / "state.json", {})
        self.assertEqual(saved["items"]["p/x"]["state"], "building")

    def test_the_config_folder_is_closed_but_for_what_the_bot_itself_saved(self):
        config = self.d / "cfg"
        self.s.ENV["CLAUDE_CONFIG_DIR"] = self.s.CLEAN_ENV["CLAUDE_CONFIG_DIR"] = str(config)
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        own = "".join(c if c.isascii() and c.isalnum() else "-" for c in os.path.realpath(wt))
        for f in (".claude.json", "history.jsonl", "projects/other/chat.jsonl", f"projects/{own}/t.txt", "todos/a"):
            (config / f).parent.mkdir(parents=True, exist_ok=True)
            (config / f).write_text("x")
        self.go()
        argv = self.calls()[0]["argv"]
        g = settings_of(argv)
        self.assertIn(str(config), g["sandbox"]["filesystem"]["denyRead"])  # all of it for commands
        deny = g["permissions"]["deny"]
        # also what is not there yet: a copy of the settings, and the chats of a folder that the owner opens later
        late = ("backups/.claude.json.backup.1", "projects/-a-new-one/chat.jsonl", f"projects/{own}x/t", "new", ".x/y")
        late += (f"projects/{own[:-1]}/t", f"projects/{own[:5]}/t", f"projects/x{own[1:]}/t", "projects.bak", "[p]/y")
        for f in (".claude.json", "history.jsonl", ".credentials.json", "projects/other/chat.jsonl", "todos/a", *late):
            self.assertTrue(shut(deny, config / f), f)
        # Claude Code puts a long output of a command here and tells the bot to read it
        for f in (f"projects/{own}/a-session/tool-results/t.txt", f"projects/{own}/x"):
            self.assertFalse(shut(deny, config / f), f)

    def test_the_patterns_shut_out_every_other_name(self):
        others = self.s.runners.others
        for own in ("a", "abc", "-a-B9-z", "Z0", "-var-tmp-repo--worktrees-swarm-x"):
            with self.subTest(own):
                deny = [f"Read(//c/{x})" for x in others(own, True)]
                self.assertFalse(shut(deny, f"/c/{own}"))
                self.assertFalse(shut(deny, f"/c/{own}/t.txt"))
                near = [own + "x", own + "-", own[:-1] + "!", "x" + own, ".x", "~", "[", "]", "^", "é", "a b", "{"]
                near += [
                    own[:i] + c + own[i + 1 :]
                    for i, x in enumerate(own)
                    for c in "-09aAzZ.!^_["
                    if c.lower() != x.lower()
                ]
                near += [own[:i] for i in range(1, len(own))]
                for name in near:
                    self.assertTrue(shut(deny, f"/c/{name}/chat"), name)

    def test_a_path_that_is_too_long_for_a_folder_name_is_cut_as_claude_code_cuts_it(self):
        wt = "/x/" + "a" * 300
        deny = self.s.runners.Claude.unreadable(self.s, wt)
        config = self.s.runners.Claude.config(self.s)[0]
        own = "-x-" + "a" * 197
        self.assertFalse(shut(deny, f"{config}/projects/{own}-1a2b3c/t.txt"))
        for other in (own, own + "a", own[:-1] + "-1a2b3c"):
            self.assertTrue(shut(deny, f"{config}/projects/{other}/t.txt"), other)

    def test_the_bot_hears_that_a_server_lives_as_long_as_its_command(self):
        self.item("x")
        self.go()
        self.assertIn("in the same command", self.calls()[0]["system"])
        self.assertIn('mktemp "$TMPDIR/x.XXXXXX"', self.calls()[0]["system"])  # a plain one fails on macOS

    def test_a_bot_stops_when_its_card_is_put_away_and_the_list_of_programs_is_empty(self):
        for how in ("reclaim", "archive"):
            with self.subTest(how):
                c = self.started()
                bot = self.calls()[0]["pid"]
                with unittest.mock.patch.object(self.s.cleanup, "processes", return_value={}):
                    self.s.card_command("b", how, c["id"])
                self.until(lambda: not alive(bot), 15)
                self.settle()
                shutil.rmtree(self.s.ROOT / "cards")
                self.st["items"].clear()

    def test_a_bot_that_a_shutdown_stops_has_not_failed(self):
        c = self.started()
        for n in range(1, 7):
            self.until(lambda: len(self.calls()) == 1 and self.cards_of_ours()[0]["runs"][-1]["usage"])
            watcher = self.cards_of_ours()[0]["runs"][-1]["pid"]
            self.plan({"sleep": 60})
            os.kill(watcher, signal.SIGTERM)
            self.settle()
            outcomes = [r["outcome"] for r in self.cards_of_ours()[0]["runs"]]
            self.assertEqual(outcomes, ["shut_down"] * min(n, 5) + ["crashed"] * (n - 5), self.logs())
            self.tick()
            self.assertEqual(self.state("x"), "building", self.e())  # five stops and one run that counts
        self.assertEqual(c["id"], self.e()["card"])

    def test_an_upgrade_does_not_go_back_while_a_bot_works(self):
        self.started()
        with self.assertRaises(SystemExit) as out:
            self.s.upgrade.upgrade(self.s, self.st, back=True)
        self.assertIn("bot", str(out.exception))

    def test_a_program_that_does_not_say_its_version_is_asked_once(self):
        (self.fake / "version").write_text("none")
        self.s.runners.CHECKED.clear()
        real, asked = subprocess.run, []

        def run(cmd, *a, **k):
            asked.extend([cmd] if "--version" in cmd else [])
            return real(cmd, *a, **k)

        with unittest.mock.patch.object(self.s.runners.subprocess, "run", run):
            for _ in range(3):
                why = self.s.runners.missing(self.s, self.s.runners.Claude, {})
        self.assertIn("did not say", why)
        self.assertEqual(len(asked), 1)

    def test_a_paused_project_still_says_why_its_waiting_work_does_not_go_on(self):
        (self.d / "profiles/checker/SOUL.md").unlink()  # so work that has begun waits, before its checker
        self.item("x", size="M")
        self.go(3)
        self.assertTrue(self.e().get("idle"), self.e())
        self.st["hold"]["p"] = time.time() + 3600
        os.environ["SWARM_CLAUDE"] = str(self.fake / "none")
        said = self.go(3)
        self.assertEqual(len([x for x in said if "was not found" in x]), 1, said)

    def test_long_settings_go_to_a_file(self):
        # Linux refuses a single argument over 128 KB. Long enough wherever the temporary folder of the tests is
        config = self.d / ("c" * 200) / ("d" * 200) / ("e" * 200)
        self.s.ENV["CLAUDE_CONFIG_DIR"] = self.s.CLEAN_ENV["CLAUDE_CONFIG_DIR"] = str(config)
        self.item("x")
        self.go()
        self.assertTrue(self.calls(), self.logs())
        argv = self.calls()[0]["argv"]
        file = argv[argv.index("--settings") + 1]
        self.assertLess(len(file), 1000, "the settings are in the command itself")
        g = json.loads(Path(file).read_text())
        self.assertTrue(shut(g["permissions"]["deny"], config / "history.jsonl"))

    def test_each_card_has_a_temporary_folder_of_its_own_that_goes_with_it(self):
        self.item("x", size="M")
        self.go(4)
        folders = [c["env"]["CLAUDE_CODE_TMPDIR"] for c in self.calls()]
        self.assertEqual(len(set(folders)), 2)
        for c, folder in zip(self.cards_of_ours(), folders):
            self.assertIn(c["id"], folder)
            self.assertLess(len(folder), 50)  # Claude Code makes sockets in it, and their names are short
            self.assertFalse(os.path.exists(folder))
            self.assertNotEqual(folder, self.s.ENV.get("TMPDIR"))

    def test_a_temporary_folder_that_somebody_else_made_is_not_used(self):
        card = f"run-{secrets.token_hex(6)}"  # the folder is in `/tmp`, which all runs of these tests share
        there = Path(self.s.runners.temporary(card))
        there.symlink_to(self.d)
        self.addCleanup(there.unlink, True)
        with unittest.mock.patch("os.getuid", return_value=os.getuid() + 1), self.assertRaises(OSError):
            self.s.runners.make_temporary(card)
        self.assertTrue(there.is_symlink())

    def test_what_is_in_place_of_a_temporary_folder_of_ours_is_made_new(self):
        victim = self.d / "victim"
        victim.mkdir()
        (victim / "kept").write_text("mine")
        card = f"run-{secrets.token_hex(6)}"  # the folder is in `/tmp`, which all runs of these tests share
        there = Path(self.s.runners.temporary(card))
        self.addCleanup(shutil.rmtree, there, True)
        for how in ("a link", "a folder with links in it"):
            with self.subTest(how):
                if how == "a link":
                    there.symlink_to(victim)
                else:
                    shutil.rmtree(there)
                    (there / "deep").mkdir(parents=True)
                    (there / "deep/way").symlink_to(victim)
                    (there / "deep").chmod(0)
                self.s.runners.make_temporary(card)
                self.assertFalse(there.is_symlink())
                self.assertEqual(list(there.iterdir()), [])
                self.assertEqual([f.read_text() for f in victim.iterdir()], ["mine"])
        self.s.runners.drop_temporary(card)
        self.assertFalse(os.path.lexists(there))
        there.symlink_to(victim)
        self.s.runners.drop_temporary(card)
        self.assertFalse(os.path.lexists(there))
        self.assertEqual([f.read_text() for f in victim.iterdir()], ["mine"])


class Locked(Base):
    """While a bot's command runs, Claude Code keeps `.git/config.lock` in the repo, so that git cannot write there."""

    def test_work_starts_while_the_settings_of_the_repo_are_locked(self):
        p = self.s.projects()["p"]
        (self.repo / ".git/config.lock").write_text("")
        wt, branch = self.s.worktree(p, "x")
        self.assertTrue(wt.is_dir())
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=self.repo, check=True)
        wt, _ = self.s.worktree(p, "x")  # it is still known as a branch of ours, and is taken up again
        self.assertTrue(wt.is_dir())
        self.assertTrue(self.s.cleanup.ours(self.s, self.repo, branch))
        self.assertFalse(self.s.cleanup.ours(self.s, self.repo, "a-branch-of-a-person"))
        self.s.cleanup.drop_folder(self.s, p, wt)
        self.s.cleanup.drop_branch(self.s, p, branch, self.s.cleanup.tip_of(self.s, p, branch))
        self.assertFalse(self.s.cleanup.ours(self.s, self.repo, branch))

    def marked(self, branch):
        return subprocess.run(
            ["git", "config", f"branch.{branch}.ticketswarm"], cwd=self.repo, capture_output=True, text=True
        ).stdout.strip()

    def dropped_while_locked(self):
        p = self.s.projects()["p"]
        wt, branch = self.s.worktree(p, "x")
        self.s.cleanup.drop_folder(self.s, p, wt)
        self.assertEqual(self.marked(branch), "true")
        (self.repo / ".git/config.lock").write_text("")
        tip = self.s.cleanup.tip_of(self.s, p, branch)
        self.s.cleanup.drop_branch(self.s, p, branch, tip)
        self.assertEqual((self.s.cleanup.tip_of(self.s, p, branch), self.marked(branch)), ("", "true"))
        return p, branch

    def test_the_mark_of_a_branch_that_went_while_locked_goes_later(self):
        p, branch = self.dropped_while_locked()
        self.assertFalse(self.s.cleanup.ours(self.s, self.repo, branch))  # a person's next one is theirs
        self.assertTrue(self.s.cleanup.due(self.s, self.st, time.time()))
        self.s.cleanup.sweep(self.s, self.st)  # still locked
        (self.repo / ".git/config.lock").unlink()
        self.assertTrue(self.s.cleanup.due(self.s, self.st, time.time()))
        self.s.cleanup.sweep(self.s, self.st)
        self.assertEqual(self.marked(branch), "")
        self.assertFalse(self.s.cleanup.due(self.s, self.st, time.time()))

    def test_a_new_branch_of_ours_with_that_name_keeps_its_mark(self):
        p, branch = self.dropped_while_locked()
        (self.repo / ".git/config.lock").unlink()
        self.assertEqual(self.s.worktree(p, "x")[1], branch)
        self.s.cleanup.sweep(self.s, self.st)
        self.assertEqual(self.marked(branch), "true")
        self.assertTrue(self.s.cleanup.ours(self.s, self.repo, branch))


class Seen(Base):
    """The note that a bot with a sandbox has worked in a folder lasts as long as the branch that holds its work."""

    def built(self):
        self.item("x", size="M", proof="true")
        self.go(5)
        self.assertEqual(self.state("x"), "pr", self.logs())
        wt = self.repo / ".worktrees/swarm-x"
        note = self.s.runners.seen_by_a_bot(self.s, wt)
        self.assertTrue(note.exists())
        return wt, note

    def release(self, state, head=""):
        e = {**self.e(), "state": state, "head": head}
        p = self.s.projects()["p"]
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        return p, e

    def test_it_stays_with_a_branch_that_stays(self):
        _, note = self.built()
        self.release("set aside")
        self.assertTrue(note.exists())

    def test_it_goes_with_the_branch_of_merged_work(self):
        wt, note = self.built()
        head = self.s.git(wt, "rev-parse", "HEAD").stdout.strip()
        self.release("merged", head)
        self.assertFalse(note.exists())

    def test_it_goes_when_the_branch_is_forgotten(self):
        _, note = self.built()
        p, e = self.release("set aside")
        self.s.cleanup.forget(self.s, p, "p", "x", e)
        self.assertFalse(note.exists())

    def test_it_stays_when_a_person_has_added_to_the_branch(self):
        wt, note = self.built()
        p, e = self.release("set aside")
        tip = self.s.git(
            self.repo,
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit-tree",
            "-p",
            "x-s1",
            "-m",
            "mine",
            "x-s1^{tree}",
        ).stdout.strip()
        self.s.git(self.repo, "update-ref", "refs/heads/x-s1", tip)
        self.s.cleanup.forget(self.s, p, "p", "x", e)
        self.assertTrue(note.exists())


HOOKS = ("pre-push", "post-checkout", "post-merge", "reference-transaction")


class Hooks(Base):
    """The repo names a hooks folder of its own files, as husky does. A bot can change those in its folder."""

    def setUp(self):
        super().setUp()
        (self.repo / ".husky").mkdir()
        for name in HOOKS:
            f = self.repo / ".husky" / name
            f.write_text(f"#!/bin/sh\npwd -P >> '{self.d}/ran-{name}'\n")
            f.chmod(0o755)
        for c in (["add", ".husky"], ["commit", "-qm", "hooks"], ["push", "-q", "origin", "main"]):
            subprocess.run(["git", *c], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "core.hooksPath", ".husky"], cwd=self.repo, check=True)

    def ran(self, where=""):
        """The hooks that ran, or only those that ran in one folder."""
        top = str(Path(where).resolve()) if where else ""
        return sorted(f.name[4:] for f in self.d.glob("ran-*") if not top or top in f.read_text().splitlines())

    def forget(self):
        for f in self.d.glob("ran-*"):
            f.unlink()

    def use(self, wt):
        """What the swarm does in the folder of an item: each of these would run a hook."""
        for c in (
            ["checkout", "-q", "--detach"],
            ["checkout", "-q", "-"],
            ["commit", "-q", "--allow-empty", "-m", "on"],
            ["merge", "-q", "--no-ff", "--no-edit", "side"],
            ["push", "-q", "origin", "HEAD:refs/heads/copy"],
        ):
            r = self.s.git(wt, *c)
            self.assertEqual(r.returncode, 0, (c, r.stderr))

    def setting(self, where):
        c = ["core.hooksPath", where] if where else ["--unset", "core.hooksPath"]
        subprocess.run(["git", "config", *c], cwd=self.repo, check=True)

    def folder(self, sandboxed):
        """The folder of an item in which a bot has worked. The setting is made while it works, as `npm ci` makes it in a
        repo with husky."""
        self.setting(None)
        self.set(runners=self.RUNNERS if sandboxed else {})
        self.item("x")
        wt, branch = self.s.worktree(self.s.projects()["p"], "x")
        self.s.git(wt, "branch", "side", "origin/main")
        self.s.git(wt, "checkout", "-q", "side")
        self.s.git(wt, "commit", "-q", "--allow-empty", "-m", "s")
        self.s.git(wt, "checkout", "-q", branch)
        if sandboxed:
            self.go()
            self.assertTrue(self.calls())
        self.setting(".husky")
        self.forget()
        return wt

    def why_not(self):
        return self.s.runners.not_ready(self.s, self.s.projects()["p"])

    def test_a_repo_with_hooks_that_a_bot_could_write_gets_no_bot(self):
        (self.repo / ".git/objects/hooks").mkdir()
        inside = self.repo / ".worktrees/swarm-other/hooks"  # the folder of another item
        # "nowhere" is a relative folder that the owner's checkout does not have. tests/test_gate.py has one that it has
        for where in ("nowhere", str(self.repo / ".git/objects/hooks"), str(inside), ".git/objects/hooks"):
            with self.subTest(where):
                self.setting(where)
                why = self.why_not()
                for said in ("hooks", "Hermes", '"sandbox": false'):
                    self.assertIn(said, why)
        self.setting("nowhere")
        self.item("x", size="M")
        said = self.go(3)
        self.assertEqual((self.calls(), self.state("x")), ([], "approved"), self.logs())  # nothing new starts
        self.assertIn("hooks", "".join(said))

    def test_a_card_that_waits_is_not_started(self):
        self.setting(None)
        self.item("x")
        with unittest.mock.patch.object(self.s.runners, "start"):  # handed out, and not yet started
            self.tick()
        self.setting("nowhere")
        self.go(3)
        self.assertEqual((self.calls(), self.state("x"), self.cards_of_ours()[0]["runs"]), ([], "building", []))

    def test_hooks_out_of_reach_of_a_bot_stop_nothing(self):
        (self.repo / ".git/hooks").mkdir(exist_ok=True)
        for where in (None, str(self.repo / ".git/hooks"), str(self.repo / ".husky"), os.devnull, str(self.d / "own")):
            with self.subTest(where):
                if where or self.s.git(self.repo, "config", "core.hooksPath").stdout:
                    self.setting(where)
                self.assertEqual(self.why_not(), "")

    def test_without_the_sandbox_such_a_repo_has_its_bot(self):
        self.set(runners={"builder": {"use": "claude", "sandbox": False}})
        self.assertEqual(self.why_not(), "")
        self.item("x")
        self.go()
        self.assertEqual(len(self.calls()), 1, self.logs())

    def publishes(self, **project):
        """One item, whose repo gets such a setting while its builder works."""
        self.setting(None)
        self.set(runners={"builder": "claude"}, **project)
        self.item("x", proof="true")
        self.tick()
        self.settle()
        self.setting("nowhere")
        self.forget()
        return self.go(6)

    def pushed(self):
        return subprocess.run(["git", "ls-remote", "origin"], cwd=self.repo, capture_output=True, text=True).stdout

    def test_work_is_never_pushed_past_the_gate(self):
        before = self.pushed()
        said = self.publishes()
        job = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertEqual((job.get("ok"), self.pushed()), (False, before), self.logs())
        self.assertIn("hooks", job["why"])
        self.assertIn("hooks", "".join(said))
        self.assertNotIn("could not test", "".join(said))
        self.assertNotIn("pre-push", self.ran())
        self.assertEqual(len(self.calls()), 1)  # no bot is sent back for it
        self.assertNotEqual(self.state("x"), "pr")

    def test_work_of_a_local_project_is_not_merged_past_the_gate(self):
        self.publishes()  # writes the jobs that `do_merge` reads
        before = self.pushed()
        sha = self.s.git(self.repo / ".worktrees/swarm-x", "rev-parse", "HEAD").stdout.strip()
        self.set(local=True)
        self.s.save(self.s.ROOT / "jobs/p-x-publish.json", {"ok": True, "sha": sha, "url": "branch x"})
        self.s.do_merge("p", "x")
        job = self.s.load(self.s.ROOT / "jobs/p-x-merge.json", {})
        self.assertEqual((job.get("ok"), self.pushed()), (False, before), job)
        self.assertIn("hooks", job["why"])

    def test_a_hook_that_a_bot_could_change_is_not_run(self):
        self.use(self.folder(sandboxed=True))
        self.assertEqual(self.ran(), [])

    def test_the_folder_of_a_hermes_bot_keeps_its_hooks(self):
        self.use(self.folder(sandboxed=False))
        self.assertEqual(self.ran(), sorted(HOOKS))

    def test_hooks_that_a_bot_cannot_write_still_run(self):
        shutil.copytree(self.repo / ".husky", self.repo / ".git/hooks", dirs_exist_ok=True)
        wt = self.folder(sandboxed=True)
        own = str(self.repo / ".git/hooks")  # git's own folder, which the sandbox closes: named, and without a setting
        for n, where in enumerate((str(self.repo / ".husky"), own, None)):
            with self.subTest(where):
                self.setting(where)
                self.forget()
                self.s.git(wt, "push", "-q", "origin", f"HEAD:refs/heads/t{n}")
                self.assertIn("pre-push", self.ran())

    def test_a_link_and_the_git_folder_are_no_way_round(self):
        wt = self.folder(sandboxed=True)
        there = self.repo / ".git/objects/hooks"  # a bot's commands can write in the git folder
        shutil.copytree(self.repo / ".husky", there)
        link = self.d / "link"
        link.symlink_to(wt / ".husky")
        (wt / "away").symlink_to(there)
        for where in ("away", str(link), str(there)):
            with self.subTest(where):
                subprocess.run(["git", "config", "core.hooksPath", where], cwd=self.repo, check=True)
                self.forget()
                self.s.git(wt, "push", "-q", "origin", f"HEAD:refs/heads/t{len(where)}")
                self.assertEqual(self.ran(), [])

    def test_a_setting_that_git_cannot_read_skips_the_hooks(self):
        wt = self.folder(sandboxed=True)
        subprocess.run(["git", "config", "core.hooksPath", "~nobody-here/x"], cwd=self.repo, check=True)
        cmd, _ = self.s.runners.without_hooks(self.s, ["git", "push"], wt)
        self.assertIn(f"core.hooksPath={os.devnull}", cmd)

    def test_a_link_in_the_folder_to_a_place_of_nobody_is_skipped_too(self):
        wt = self.folder(sandboxed=True)
        outside = self.d / "outside-hooks"  # neither the folder nor the git folder
        shutil.copytree(self.repo / ".husky", outside)
        (wt / "out").symlink_to(outside)  # a bot can point it anywhere, at any time
        subprocess.run(["git", "config", "core.hooksPath", "out"], cwd=self.repo, check=True)
        self.s.git(wt, "push", "-q", "origin", "HEAD:refs/heads/t")
        self.assertEqual(self.ran(), [])

    def test_a_folder_that_is_made_again_from_the_work_of_a_bot_runs_none(self):
        wt = self.folder(sandboxed=True)
        p = self.s.projects()["p"]
        self.s.cleanup.drop_folder(self.s, p, wt)
        self.forget()
        self.assertEqual(self.s.worktree(p, "x")[0], wt)
        # not those in the main checkout: git 2.56 runs one there when it fetches, and it is the owner's own
        self.assertEqual(self.ran(wt), [])

    def test_gh_in_such_a_folder_is_told_the_same(self):
        wt = self.folder(sandboxed=True)
        cmd, env = self.s.runners.without_hooks(self.s, ["gh", "pr", "create"], wt)
        self.assertEqual(cmd, ["gh", "pr", "create"])
        r = subprocess.run(["git", "config", "core.hooksPath"], cwd=wt, env=env, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), os.devnull)
        cmd, env = self.s.runners.without_hooks(self.s, ["gh", "pr", "create"], self.repo)
        self.assertEqual((cmd, env), (["gh", "pr", "create"], self.s.ENV))
        cmd, _ = self.s.runners.without_hooks(self.s, ["git", "-C", str(wt), "push"], None)
        self.assertIn("core.hooksPath=/dev/null", cmd)


class Missed(Base):
    """A fault in each of these once passed all tests."""

    def dead(self, *outcomes):
        """A card that waits after these runs."""
        p = self.s.projects()["p"]
        self.item("x")
        wt, _ = self.s.worktree(p, "x")
        card = self.s.make_card(p, "t", "body", "builder", wt, "k")
        run = {"summary": "", "error": "", "started": 1, "ended": 2, "pid": 0, "claimed": True}
        c = self.s.runners.read(self.s, card)
        c["runs"] = [{**run, "outcome": o} for o in outcomes]
        self.s.save(self.s.ROOT / "cards" / f"{card}.json", c)
        self.st["items"]["p/x"].update(state="building", card=card, attempt=1)
        return card

    def started_by_step(self, card, now=None):
        before = len(self.s.runners.read(self.s, card)["runs"])
        self.s.runners.step(self.s, self.st, now or time.time())
        self.settle()
        return len(self.s.runners.read(self.s, card)["runs"]) - before

    def test_no_third_run_of_a_card(self):
        self.assertEqual(self.started_by_step(self.dead("crashed", "timed_out")), 0)

    def test_runs_that_do_not_count_do_not_stop_a_card(self):
        self.assertEqual(self.started_by_step(self.dead("rate_limited", "rate_limited", "crashed")), 1)

    def test_nothing_starts_in_a_pause(self):
        card = self.dead()
        self.st["quota_until"] = time.time() + 100
        self.assertEqual(self.started_by_step(card), 0)

    def test_nothing_starts_while_the_program_of_the_last_run_is_there(self):
        card = self.dead("crashed")
        with unittest.mock.patch.object(self.s.wake, "gone", return_value=False):
            self.assertEqual(self.started_by_step(card), 0)

    def test_a_second_watcher_of_a_run_does_not_start(self):
        c = self.started()
        r = subprocess.run(
            [sys.executable, "-I", str(self.s.ROOT / "swarm.py"), "_bot", c["id"]],
            env=self.s.ENV,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertIn("only the scheduler", r.stderr)
        self.assertEqual(len(self.calls()), 1)

    def finished(self, status, outcome):
        card = self.dead(outcome)
        c = self.s.runners.read(self.s, card)
        self.s.save(self.s.ROOT / "cards" / f"{card}.json", {**c, "status": status})
        reader = self.s.runners.Claude.Reader()
        reader.feed(json.dumps({"type": "result", "structured_output": {"outcome": "done", "summary": "s"}}))
        self.s.runners.finish(self.s, card, reader, 0, False, "")
        c = self.s.runners.read(self.s, card)
        return c["status"], c["runs"][-1]["outcome"]

    def test_the_end_of_a_run_keeps_what_the_scheduler_wrote(self):
        self.assertEqual(self.finished("ready", "reclaimed"), ("ready", "reclaimed"))

    def test_the_end_of_a_run_leaves_a_card_that_was_put_away(self):
        self.assertEqual(self.finished("archived", None), ("archived", "completed"))

    def test_a_program_at_a_terminal_or_of_another_user_is_left_alone(self):
        card = "run-0123456789ab"
        own = str(self.s.runners.path(self.s, card, "system.md"))
        me, args = os.getuid(), f"claude --append-system-prompt-file {own}"
        table = {
            10: (1, me, "?", args),
            11: (1, me, "pts/3", f"vim {own}"),  # a person reads the bot's instructions
            12: (10, me + 1, "?", "sleep 60"),
            13: (10, me, "?", "sleep 60"),
        }
        with unittest.mock.patch.object(self.s.cleanup, "processes", return_value=table):
            with unittest.mock.patch.object(self.s.cleanup, "left_behind", return_value=[]):
                self.assertEqual(sorted(self.s.runners.leftovers(self.s, card, self.repo)), [10, 13])


class Shots(Base):
    """A bot may write in the folder of its screenshots. Code that uses the folder later makes it new first, so that
    nothing that a bot left in it can lead anywhere."""

    def setUp(self):
        super().setUp()
        self.victim = self.d / "victim"
        (self.victim / "sub").mkdir(parents=True)
        for f in ("report.json", "kept", "sub/kept"):
            (self.victim / f).write_text("mine")
        self.out = self.s.frontend.shots(self.s, "p", "x")
        self.before = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if not isinstance(cmd, str) or not cmd.startswith("UI_CHECK="):
                return self.before(cmd, cwd, timeout)
            cfg = json.loads(shlex.split(cmd)[0].split("=", 1)[1])
            out = Path(cfg["out"])  # as the browser check does: it makes the folder and writes into it
            out.mkdir(parents=True, exist_ok=True)
            for f in ("report.json", "home-phone.png"):
                (out / f).write_text("new")
            return subprocess.CompletedProcess(cmd, 0, "fine", "")

        self.s.sh = sh

    def plant(self):
        """What a bot can leave: links for the names that the check writes, and for the folder of `before`."""
        self.out.mkdir(parents=True)
        (self.out / "report.json").symlink_to(self.victim / "kept")
        (self.out / "home-phone.png").symlink_to(self.victim / "sub/kept")
        (self.out / "before").symlink_to(self.victim)
        (self.out / "deep").mkdir()
        (self.out / "deep/way").symlink_to(self.victim)
        (self.out / "deep").chmod(0o000)  # and a folder that it has shut

    def whole(self):
        found = {str(f.relative_to(self.victim)): f.read_text() for f in self.victim.rglob("*") if f.is_file()}
        self.assertEqual(found, {"report.json": "mine", "kept": "mine", "sub/kept": "mine"})
        self.assertEqual(sorted(x.name for x in self.victim.iterdir()), ["kept", "report.json", "sub"])

    def check(self, **frontend):
        p = {"frontend": {"url": "http://127.0.0.1:9/", **frontend}, "repo_name": "app"}
        it = {"pages": [], "area": ["app/x/"]}
        return self.s.frontend.verify(self.s, p, "p", "x", it, self.repo, None, [])

    def no_links(self):
        self.assertFalse(self.out.is_symlink())
        self.assertEqual([f for f in self.out.rglob("*") if f.is_symlink()], [])

    def test_links_in_the_folder_lead_nowhere(self):
        self.plant()
        self.assertEqual(self.check()[0], "")
        self.whole()
        self.no_links()
        self.assertEqual((self.out / "home-phone.png").read_text(), "new")

    def test_the_check_by_hand_does_the_same(self):
        self.plant()
        p = {"frontend": {"url": "http://127.0.0.1:9/"}}
        self.s.frontend.run(self.s, p, "p", "x", {}, self.repo, self.out / "before")
        self.whole()
        self.assertFalse((self.out / "before").is_symlink())

    def test_a_folder_that_is_a_link_is_not_followed(self):
        for how in ("verify", "switched off", "run"):
            with self.subTest(how):
                self.out.parent.mkdir(parents=True, exist_ok=True)
                self.out.symlink_to(self.victim)
                if how == "switched off":
                    off = self.s.ROOT / "jobs/ui/p-app-off.json"
                    self.s.save(off, {"until": time.time() + 99, "why": "w"})
                    self.check(auto=True)
                elif how == "verify":
                    self.check()
                else:
                    self.s.frontend.run(self.s, {"frontend": {"url": "http://x"}}, "p", "x", {}, self.repo)
                self.whole()
                self.assertFalse(self.out.is_symlink())
                shutil.rmtree(self.out, ignore_errors=True)

    def test_a_bot_gets_a_folder_that_is_new(self):
        self.out.parent.mkdir(parents=True)
        self.out.symlink_to(self.victim)
        self.plan({})
        self.item("x")
        self.go()
        self.whole()
        self.assertTrue(self.out.is_dir())
        self.assertFalse(self.out.is_symlink())

    def test_the_checks_of_an_item_without_screens_take_the_folder_away(self):
        self.item("x", size="M", proof="test -f app/x/new.txt")
        self.tick()
        self.settle()
        shutil.rmtree(self.out, ignore_errors=True)
        self.plant()
        self.go(4)
        self.assertEqual(self.state("x"), "pr", self.logs())
        self.whole()
        self.assertFalse(os.path.lexists(self.out))

    def test_cleaning_up_takes_a_link_away(self):
        self.out.parent.mkdir(parents=True)
        self.out.symlink_to(self.victim)
        self.s.cleanup.forget(self.s, self.s.projects()["p"], "p", "x", {"cards": []})
        self.whole()
        self.assertFalse(os.path.lexists(self.out))


class Unreadable(Base):
    """The file of a card cannot be read while its bot works."""

    def heard(self):
        """Until the last of what the bot has said so far is in the card. Later it would be written over what a test did."""
        self.until(lambda: ((self.cards_of_ours()[0]["runs"][-1]["usage"] or {}).get("output_tokens")) == 7)

    def spoil(self, card):
        self.heard()
        f = self.s.ROOT / "cards" / f"{card['id']}.json"
        f.write_text("{not a card")
        self.addCleanup(f.unlink, True)

    def bot(self):
        return self.calls()[0]["pid"]

    def test_the_program_that_watches_stops_its_bot(self):
        card = self.started()
        watcher = card["runs"][-1]["pid"]
        self.spoil(card)  # and no pass of the scheduler comes
        self.until(lambda: not alive(self.bot()) and not self.s.alive(watcher), 30)

    def test_one_bad_read_does_not_stop_it(self):
        card = self.started(sleep=12)
        f = self.s.ROOT / "cards" / f"{card['id']}.json"
        self.heard()
        whole = f.read_text()
        f.write_text("{not a card")
        self.addCleanup(f.unlink, True)
        time.sleep(2.5)  # it looks every two seconds
        f.write_text(whole)
        time.sleep(3)
        self.assertTrue(alive(self.bot()), self.logs())

    def test_a_pass_ends_everything_of_such_a_card_and_one_bot_works_at_a_time(self):
        card = self.started(setsid=True)
        self.until((self.fake / "setsid.pid").exists)
        child = int((self.fake / "setsid.pid").read_text())
        self.heard()
        os.kill(card["runs"][-1]["pid"], signal.SIGKILL)  # so only the scheduler can do it
        self.spoil(card)
        self.tick()
        self.until(lambda: not alive(self.bot()) and not alive(child), 10)


class History(Base):
    """A bot's commands write in the git folder. Nothing that they put there may change what the swarm reads of a commit."""

    def setUp(self):
        super().setUp()
        self.item("x")
        self.wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        self.commit("deploy.sh")  # outside the item's area
        self.bad = self.head()
        self.commit("app/x/new.txt")

    def git(self, *a, cwd=None):
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        r = subprocess.run(["git", *who, *a], cwd=cwd or self.wt, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, (a, r.stderr))
        return r.stdout.strip()

    def commit(self, name):
        f = self.wt / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        self.git("add", name)
        self.git("commit", "-qm", name)

    def head(self):
        return self.git("rev-parse", "HEAD")

    def check(self):
        p = self.s.projects()["p"]
        return self.s.steps.check_change(self.s, p, self.s.items("p")["x"], self.wt)

    def assert_seen(self):
        why, files = self.check()
        self.assertIn("outside the item's area: deploy.sh", why)
        self.assertEqual(sorted(files), ["app/x/new.txt", "deploy.sh"])
        log = self.s.git(self.wt, "log", "--format=", "--name-only", "origin/main..HEAD").stdout.split()
        self.assertEqual(sorted(log), ["app/x/new.txt", "deploy.sh"])
        # and so for a proof and a check of the project, which are commands of their own
        said = self.s.sh("git log --format= --name-only origin/main..HEAD", cwd=self.wt)
        self.assertEqual((sorted(said.stdout.split()), said.stderr), (["app/x/new.txt", "deploy.sh"], ""))

    def test_as_it_is(self):
        self.assert_seen()

    def test_a_replacement_hides_nothing(self):
        real = self.head()
        self.git("rm", "-q", "deploy.sh")  # so that `status` is clean for one who reads the replacement
        tree = self.git("write-tree")
        self.git("replace", real, self.git("commit-tree", tree, "-p", "origin/main", "-m", "clean"))
        why, _ = self.check()  # the work tree is as the replacement says, so not as the real commit says
        self.assertEqual(why, "uncommitted files were left in the worktree")
        self.git("--no-replace-objects", "reset", "-q", "--hard")
        self.assert_seen()

    def test_a_graft_hides_nothing(self):
        # the remote's `main` is said to come from the bad commit, so a change would be measured from there
        grafts = self.repo / ".git/info/grafts"
        grafts.write_text(f"{self.git('rev-parse', 'origin/main')} {self.bad}\n")
        self.assert_seen()

    def test_a_line_in_shallow_fails_the_attempt(self):
        for commit in (self.bad, self.head()):
            with self.subTest(commit):
                (self.repo / ".git/shallow").write_text(commit + "\n")
                why, files = self.check()
                self.assertEqual(files, [])
                for said in ("shallow", commit[:10]):
                    self.assertIn(said, why)

    def test_a_clone_that_is_shallow_is_checked_as_any_other(self):
        origin = self.git("config", "remote.origin.url", cwd=self.repo)
        for n in range(3):
            self.git("commit", "-q", "--allow-empty", "-m", str(n), cwd=self.repo)
        self.git("push", "-q", "origin", "main", cwd=self.repo)
        clone = self.d / "clone"
        self.git("clone", "-q", "--depth", "1", Path(os.path.join(self.repo, origin)).resolve().as_uri(), str(clone))
        self.assertTrue((clone / ".git/shallow").read_text().strip())
        self.wt = clone
        self.git("checkout", "-q", "-b", "work")
        self.commit("app/x/new.txt")
        self.assertEqual(self.check(), ("", ["app/x/new.txt"]))


class Made(Base):
    """What is made in the git folder so that a sandbox can close it goes again once no bot with a sandbox works there."""

    NAMES = ("commondir", "info/attributes", "info/exclude")

    def setUp(self):
        super().setUp()
        for name in self.NAMES:
            (self.repo / ".git" / name).unlink(missing_ok=True)

    def there(self):
        return [n for n in self.NAMES if (self.repo / ".git" / n).exists()]

    def test_they_go_when_the_bot_has_ended(self):
        self.started(sleep=3)
        self.assertEqual(self.there(), list(self.NAMES))
        self.settle()
        self.assertEqual(self.there(), [], self.logs())
        said = [
            subprocess.run(["git", "rev-parse", a], cwd=self.repo, capture_output=True, text=True).stdout
            for a in ("--git-dir", "--git-common-dir")
        ]
        self.assertEqual(said[0], said[1])

    def test_they_stay_while_another_bot_works_in_the_repo(self):
        self.started()
        self.s.runners.unpin(self.s, "run-000000000000")  # as the program of another card does when it ends
        self.assertEqual(self.there(), list(self.NAMES))

    def test_what_was_there_or_has_been_written_to_stays(self):
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/exclude").write_text("")  # the owner's own, empty or not
        self.started(sleep=3)
        (self.repo / ".git/info/attributes").write_text("*.a text\n")
        self.settle()
        self.assertEqual(self.there(), ["info/attributes", "info/exclude"])

    def test_after_a_crash_the_next_pass_takes_them_away(self):
        card = self.started()
        for enabled in (False, True):  # also while the swarm is paused
            with self.subTest(enabled=enabled):
                pid = card["runs"][-1]["pid"]
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
                    os.kill(self.calls()[0]["pid"], signal.SIGKILL)
                self.until(lambda: not self.s.alive(pid) and not alive(self.calls()[0]["pid"]))
                self.st["enabled"] = enabled
                self.st["quota_until"] = time.time() + 99  # and nothing new starts
                self.tick()
                self.assertEqual(self.there(), [])

    def test_a_card_that_never_started_leaves_none(self):
        self.item("x")
        with unittest.mock.patch.object(self.s.runners, "start"):
            self.tick()
        self.assertEqual(self.there(), list(self.NAMES))
        self.st["quota_until"] = time.time() + 99
        self.s.runners.step(self.s, self.st, time.time())
        self.assertEqual(self.there(), [])


class Stuck(Base):
    """A card that waits and cannot start is never a silent wait."""

    def handed_out(self):
        self.item("x")
        with unittest.mock.patch.object(self.s.runners, "start"):
            self.tick()
        return self.e()["card"]

    def test_the_item_says_why_and_a_later_fault_is_told_again(self):
        card = self.handed_out()
        for fault in ("No space left on device", "Too many open files"):
            with self.subTest(fault):
                with unittest.mock.patch.object(self.s.runners, "start", side_effect=OSError(fault)):
                    said = "".join(self.go(3))
                    self.assertEqual(said.count(fault), 1, said)
                    self.assertIn(fault, self.e()["why"])
                self.s.runners.step(self.s, self.st, time.time())  # it starts now
                self.settle()
                self.assertEqual(self.e()["why"], "")
                self.assertNotIn(f"{card}-broken", self.st["seen"])
                c = self.s.load(self.s.ROOT / "cards" / f"{card}.json", {})
                c.update(status="ready", runs=[])
                self.s.save(self.s.ROOT / "cards" / f"{card}.json", c)

    def test_a_card_whose_folder_is_gone_parks_the_item_and_the_retry_makes_it_new(self):
        self.set(auto=True)
        self.handed_out()
        wt = self.repo / ".worktrees/swarm-x"
        shutil.rmtree(wt)
        self.tick()
        self.assertEqual((self.state("x"), self.calls()), ("parked", []), self.logs())
        self.assertIn("folder", self.e()["why"])
        for _ in range(6):
            self.go(now=time.time() + 7200)
            if self.calls():
                break
        self.assertTrue(self.calls(), (self.e(), self.logs()))
        self.assertTrue(wt.is_dir())


class Review2(Base):
    def handed_out(self):
        self.item("x")
        with unittest.mock.patch.object(self.s.runners, "start"):
            self.tick()
        return self.e()["card"]

    def test_the_bot_of_a_watcher_that_died_is_stopped(self):
        card = self.started()
        watcher, bot = card["runs"][-1]["pid"], self.calls()[0]["pid"]
        os.kill(watcher, signal.SIGKILL)
        self.until(lambda: not self.s.alive(watcher))
        self.assertTrue(alive(bot))
        self.st["quota_until"] = time.time() + 99  # so that no other starts
        self.tick()
        self.until(lambda: not alive(bot), 10)

    def test_what_a_pass_has_to_say_is_saved_before_any_bot_starts(self):
        self.plan({"do": "blocked", "summary": "I NEED A PATH"})
        self.item("x")
        self.go()
        kept = []

        def step(sw, st, now):
            kept.extend(json.loads((sw.ROOT / "state.json").read_text()).get("unsaid", []))
            return []

        with unittest.mock.patch.object(self.s.runners, "step", step):
            said = self.go()
        self.assertIn("I NEED A PATH", "".join(said))
        self.assertIn("I NEED A PATH", "".join(kept))

    def test_no_card_starts_while_the_settings_of_the_project_are_wrong(self):
        self.handed_out()
        self.set(container={"image": "x", "bots": True})
        self.assertTrue(self.s.runners.wrong(self.s.projects()["p"]))
        self.s.runners.step(self.s, self.st, time.time())
        self.settle()
        self.assertEqual((self.calls(), self.cards_of_ours()[0]["runs"]), ([], []))

    def test_an_answer_counts_when_the_time_ends_after_it(self):
        self.plan({"commit": "app/x/new.txt", "linger": 30})
        card = self.handed_out()
        f = self.s.ROOT / "cards" / f"{card}.json"
        self.s.save(f, {**self.s.load(f, {}), "runtime": 3})  # shorter than it may stay on after its answer
        self.s.runners.start(self.s, card)
        self.settle()
        c = self.s.load(f, {})
        self.assertEqual((c["status"], c["runs"][-1]["outcome"]), ("done", "completed"), self.logs())

    def test_a_bot_cannot_start_a_bot(self):
        card = self.handed_out()
        f = self.s.ROOT / "cards" / f"{card}.json"
        run = {"outcome": None, "summary": "", "error": "", "started": 1, "ended": None, "claimed": False, "pid": 0}
        self.s.save(f, {**self.s.load(f, {}), "status": "running", "runs": [run]})
        os.environ["HERMES_KANBAN_TASK"] = "run-000000000000"
        with self.assertRaises(SystemExit):
            self.s.runners.supervise(self.s, card)
        self.assertEqual((self.s.load(f, {})["runs"][-1]["claimed"], self.calls()), (False, []))

    def test_a_ref_that_has_appeared_meanwhile_is_not_written_over(self):
        main = self.repo / ".git/refs/heads/main"
        self.s.git(self.repo, "branch", "other", "main")
        main.write_text("ref: refs/heads/other\n")
        self.s.runners.write_out(self.s, self.repo, "refs/heads/main", main)
        self.assertEqual(main.read_text(), "ref: refs/heads/other\n")
        self.assertFalse(Path(f"{main}.lock").exists())

    def test_a_branch_that_cannot_be_marked_for_another_reason_says_so(self):
        failed = subprocess.CompletedProcess(["git", "config", "x"], 3, "", "error: invalid key")
        with unittest.mock.patch.object(self.s, "sh", return_value=failed):
            self.assertIs(self.s.cleanup.mark(self.s, self.repo, "b"), failed)
        self.assertFalse(self.s.cleanup.note(self.s, self.repo, "b").exists())


class Small(Base):
    def listings(self):
        """How often the whole tree of a commit is listed while the block runs."""
        real, seen = self.s.sh, []

        def sh(cmd, cwd=None, timeout=120):
            seen.extend([cmd] if "ls-tree" in cmd else [])
            return real(cmd, cwd, timeout)

        with unittest.mock.patch.object(self.s, "sh", sh):
            yield seen

    def test_the_tree_of_one_commit_of_main_is_listed_once(self):
        p = self.s.projects()["p"]
        with contextlib.contextmanager(self.listings)() as seen:
            for _ in range(3):
                self.assertEqual(self.s.runners.not_ready(self.s, p), "")
            self.assertEqual(len(seen), 1)
            link = f"160000,{'1' * 40},app/sub"
            who = ["-c", "user.email=t@t", "-c", "user.name=t"]
            for c in (["update-index", "--add", "--cacheinfo", link], ["commit", "-qm", "sub"], ["push", "-q"]):
                subprocess.run(["git", *who, *c], cwd=self.repo, check=True, capture_output=True)
            for _ in range(2):
                self.assertIn("submodules", self.s.runners.not_ready(self.s, p))
            self.assertEqual(len(seen), 2)

    def test_a_folder_whose_index_git_cannot_read_says_what_to_do(self):
        self.item("x")
        self.go()
        wt = self.repo / ".worktrees/swarm-x"
        index = Path(self.s.git(wt, "rev-parse", "--path-format=absolute", "--git-path", "index").stdout.strip())
        index.write_text("rubbish")
        with self.assertRaises(RuntimeError) as x:
            self.s.runners.nested(self.s, wt)
        self.assertIn(f"Delete {wt} by hand", str(x.exception)[:160])


class Folder(Base):
    """The folder of an item is used by code after its bot. It has to be what git made there."""

    def setUp(self):
        super().setUp()
        self.item("x")
        self.go()
        self.wt = self.repo / ".worktrees/swarm-x"
        self.p = self.s.projects()["p"]
        self.victim = self.d / "victim"
        subprocess.run(["git", "init", "-q", str(self.victim)], check=True, capture_output=True)
        (self.victim / "kept").write_text("mine")
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        for c in (["add", "kept"], ["commit", "-qm", "k"], ["worktree", "add", "-q", str(self.d / "theirs")]):
            subprocess.run(["git", *who, *c], cwd=self.victim, check=True, capture_output=True)

    def refused(self):
        with self.assertRaises(RuntimeError) as x:
            self.s.runners.nested(self.s, self.wt)
        return str(x.exception)

    def made_new(self):
        self.assertEqual(self.s.worktree(self.p, "x")[0], self.wt)
        self.assertTrue((self.wt / ".git").is_file())
        self.assertEqual((self.victim / "kept").read_text(), "mine")

    def test_a_link_in_its_place_is_taken_away_and_not_followed(self):
        for target in (self.victim, self.d / "nowhere"):
            with self.subTest(target.name):
                shutil.rmtree(self.wt)
                self.wt.symlink_to(target)
                with self.assertRaises(RuntimeError) as x:
                    self.s.worktree(self.p, "x")
                self.assertIn("link", str(x.exception))
                self.assertFalse(os.path.lexists(self.wt))
                self.made_new()

    def test_a_dot_git_that_git_did_not_make_there_is_not_used(self):
        dot = self.wt / ".git"
        real = dot.read_text()
        ran = self.d / "ran"
        monitor = self.d / "monitor"
        monitor.write_text(f"#!/bin/sh\ntouch '{ran}'\n")
        monitor.chmod(0o755)
        for how in ("a repo of its own", "nothing", "a link", "another git folder"):
            with self.subTest(how):
                if dot.is_dir() and not dot.is_symlink():
                    shutil.rmtree(dot)
                else:
                    dot.unlink(missing_ok=True)
                if how == "a repo of its own":
                    subprocess.run(["git", "init", "-q", str(self.wt)], check=True, capture_output=True)
                    subprocess.run(["git", "config", "core.fsmonitor", str(monitor)], cwd=self.wt, check=True)
                elif how == "a link":
                    (self.d / "dot").write_text(real)
                    dot.symlink_to(self.d / "dot")
                elif how == "another git folder":
                    dot.write_text((self.d / "theirs/.git").read_text())  # a work tree of another repo
                self.assertIn(f"Delete {self.wt} by hand", self.refused())
                with self.assertRaises(RuntimeError):
                    self.s.cleanup.release(self.s, self.st, self.p, "p", "x", {"state": "set aside"})
                self.assertTrue(self.wt.is_dir())
                self.assertFalse(ran.exists())
        dot.unlink()
        dot.write_text(real)
        self.assertEqual(self.s.runners.nested(self.s, self.wt), "")

    def test_the_folder_of_a_hermes_bot_is_not_asked(self):
        self.s.runners.seen_by_a_bot(self.s, self.wt).unlink()
        (self.wt / ".git").unlink()
        self.assertEqual(self.s.runners.nested(self.s, self.wt), "")


class Needs(unittest.TestCase):
    def test_what_hides_a_token_needs_the_same_programs_as_the_sandbox(self):
        import types

        import runners

        with unittest.mock.patch.object(sys, "platform", "linux"):
            for env, settings, needed in (
                ({}, {"sandbox": False}, ()),
                ({}, {}, ("bwrap", "socat")),
                ({"CLAUDE_CODE_OAUTH_TOKEN": "x"}, {"sandbox": False}, ("bwrap", "socat")),
                ({"ANTHROPIC_API_KEY": "x"}, {"sandbox": False}, ()),  # it does not go along unless asked
                ({"ANTHROPIC_API_KEY": "x"}, {"sandbox": False, "api_key": True}, ("bwrap", "socat")),
            ):
                self.assertEqual(
                    runners.Claude.needs(types.SimpleNamespace(ENV=env), settings), needed, (env, settings)
                )


class Output(unittest.TestCase):
    """What the reader makes of Claude Code's lines."""

    def reader(self, *lines):
        import runners

        r = runners.Claude.Reader()
        for x in lines:
            r.feed(x if isinstance(x, str) else json.dumps(x))
        return r

    def test_nothing_is_known_until_something_is_said(self):
        self.assertIsNone(self.reader({"type": "system", "subtype": "init", "model": "m"}).usage())

    def test_the_totals_of_the_end_count_if_they_are_higher(self):
        m = {"id": "a", "model": "m", "usage": {"input_tokens": 5, "output_tokens": 1}}
        models = {"x": {"inputTokens": 5, "outputTokens": 9}, "y": {"inputTokens": 2, "outputTokens": 1}}
        r = self.reader({"type": "assistant", "message": m}, {"type": "result", "modelUsage": models})
        self.assertEqual((r.usage()["input_tokens"], r.usage()["output_tokens"]), (7, 10))

    def test_how_a_run_ends(self):
        err = {"type": "result", "subtype": "success", "is_error": True}
        for line, outcome in (
            ({**err, "api_error_status": 429, "result": "x"}, "rate_limited"),
            ({**err, "result": "You've hit your weekly limit"}, "rate_limited"),
            ({**err, "result": "You\u2019ve hit your usage limit"}, "rate_limited"),
            ({**err, "api_error_status": 500, "result": "overloaded"}, "crashed"),
            ("Your account has run into something", "crashed"),
        ):
            got = self.reader(line).end(1, "")
            self.assertEqual(got[0], outcome, line)
        for line in (
            {**err, "api_error_status": 401, "result": "x"},
            {**err, "result": "Login expired \u00b7 Please run /login"},
            {**err, "result": "Login reached its time limit"},
            "Not logged in \u00b7 Please run /login",
        ):
            outcome, status, _, error = self.reader(line).end(1, "")
            self.assertEqual((outcome, status), ("rate_limited", "blocked"), line)
            self.assertRegex(error, "no usable login")

    def test_money_and_credit_are_a_limit(self):
        err = {"type": "result", "subtype": "success", "is_error": True}
        for text in (
            "Credit balance is too low",
            "You're out of extra usage \u00b7 resets 3pm",
            "You're out of usage credits",
            "Your organization is out of usage credits",
            "You've hit your monthly spend limit",
        ):
            for status in (400, 403, None):
                got = self.reader({**err, "api_error_status": status, "result": text}).end(1, "")
                self.assertEqual(got[3], "claude: usage limit reached", (status, text))

    def test_more_words_of_a_failed_login(self):
        err = {"type": "result", "subtype": "success", "is_error": True}
        for text in (
            "Failed to authenticate.",
            "Failed to authenticate: OAuth session expired and could not be refreshed",
            "OAuth access token could not be refreshed: the disk is full",
        ):
            got = self.reader({**err, "result": text}).end(1, "")
            self.assertEqual((got[0], got[1]), ("rate_limited", "blocked"), text)
            self.assertIn("no usable login", got[3])

    def test_a_403_that_says_nothing_of_a_login_is_no_access_and_pauses_nothing(self):
        import swarm

        err = {"type": "result", "subtype": "success", "is_error": True, "api_error_status": 403}
        outcome, _, _, error = self.reader({**err, "result": "API Error: 403 Forbidden"}).end(1, "")
        self.assertEqual(outcome, "crashed")
        self.assertIn("no access", error)
        self.assertIsNone(swarm.LOGIN.search(error))

    def test_lines_of_a_shape_that_is_not_expected_are_skipped(self):
        good = {"type": "assistant", "message": {"id": "a", "model": "m", "usage": {"input_tokens": 5}}}
        r = self.reader(
            good,
            {"type": "assistant", "message": [1]},
            {"type": "assistant", "message": {"id": ["b"], "usage": {"input_tokens": 1}}},
            {"type": "assistant", "message": {"id": "c", "usage": {"input_tokens": "many"}}},
            {"type": "stream_event", "event": [1]},
            {"type": "stream_event", "event": {"type": "message_start", "message": "m"}},
            {"type": "system", "subtype": "init", "model": ["m"]},
        )
        self.assertEqual((r.usage()["input_tokens"], r.model), (5, "m"))
        for end in ({"modelUsage": [1]}, {"modelUsage": {"m": [1]}}, {"modelUsage": {"m": {"inputTokens": "9"}}}):
            r = self.reader(good, {"type": "result", **end})
            self.assertEqual(r.usage()["input_tokens"], 5, end)
        r = self.reader({"type": "result", "is_error": True, "result": ["x"], "api_error_status": [1]})
        self.assertEqual(r.end(1, "")[0], "crashed")

    def test_a_bot_that_writes_of_401_and_limits_pauses_nothing(self):
        import swarm

        done = {"type": "result", "subtype": "success", "is_error": False, "result": "401 rate limit auth login"}
        outcome, _, _, error = self.reader(done).end(0, "401 auth login")
        self.assertEqual(outcome, "crashed")
        self.assertIsNone(swarm.LOGIN.search(error))


if __name__ == "__main__":
    unittest.main()
