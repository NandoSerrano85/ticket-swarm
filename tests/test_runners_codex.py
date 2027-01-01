"""Bots that run on Codex CLI, with a fake `codex`. Run: python3 -B tests/test_runners_codex.py"""

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_runners  # noqa: E402
from test_review import without_tests  # noqa: E402

# It does what the next entry of plan.json says, and notes how it was called. Everything lies next to it.
FAKE = """#!@PYTHON@
import json, os, subprocess, sys, time
from pathlib import Path

d = Path(__file__).resolve().parent
if sys.argv[1:] == ["--version"]:
    print("codex-cli " + (d / "version").read_text().strip())
    sys.exit()
card = sys.stdin.read()
argv = sys.argv[1:]
given = dict(a.split("=", 1) for i, a in enumerate(argv) if i and argv[i - 1] == "-c")
system = json.loads(given["developer_instructions"])
home = Path(os.environ["CODEX_HOME"])
seen = {f.name: [os.path.realpath(f) if f.is_symlink() else "", f.stat().st_mode & 0o777 if f.exists() else 0,
                 f.read_text() if f.exists() else ""] for f in home.iterdir()}
n = len(list(d.glob("call-*.json")))
plan = json.loads((d / "plan.json").read_text())
do = plan[min(n, len(plan) - 1)]
call = {"argv": argv, "env": dict(os.environ), "cwd": os.getcwd(), "card": card, "system": system, "pid": os.getpid(),
        "home": seen}
(d / f"call-{n}.tmp").write_text(json.dumps(call))
os.replace(d / f"call-{n}.tmp", d / f"call-{n}.json")


def say(x):
    print(json.dumps(x), flush=True)


def git(*a, cwd=None):
    who = ["-c", "user.email=b@b", "-c", "user.name=bot"]
    return subprocess.run(["git", *who, *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


say({"type": "thread.started", "thread_id": "x"})
say({"type": "turn.started"})
for name, text in do.get("files", {}).items():
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text)
if do.get("nest"):  # another repo in the folder, with a setting that makes git run a program
    (d / "monitor").write_text("#!/bin/sh\\ntouch '%s'\\n" % (d / "ran"))
    (d / "monitor").chmod(0o755)
    sub = Path(do["nest"])
    if not (sub / ".git").exists():
        sub.mkdir(parents=True, exist_ok=True)
        git("init", "-q", cwd=sub)
        (sub / "f").write_text("f")
        git("add", "f", cwd=sub)
        git("commit", "-qm", "s", cwd=sub)
        git("config", "core.fsmonitor", str(d / "monitor"), cwd=sub)
time.sleep(do.get("sleep", 0))
while do.get("until") and not (d / do["until"]).exists():
    time.sleep(0.05)
kind = do.get("do", "done")
u = {"input_tokens": 420, "cached_input_tokens": 300, "cache_write_input_tokens": 20, "output_tokens": 7,
     "reasoning_output_tokens": 2}
words = "You\\u2019ve hit your usage limit. unexpected status 401 Unauthorized"
say({"type": "item.completed", "item": {"type": "command_execution", "aggregated_output": words, "exit_code": 1}})
say({"type": "item.completed", "item": {"type": "error", "message": words, "severity": "warning"}})
if kind == "crash":
    print(words, do.get("stderr", ""), file=sys.stderr)
    sys.exit(3)
failures = {
    "limit": "You\\u2019ve hit your usage limit. Try again later.",
    "quota": "Quota exceeded. Check your plan and billing details.",
    "credits": "Your workspace is out of credits. Add credits to continue.",
    "many": "exceeded retry limit, last status: 429 Too Many Requests",
    "login": "unexpected status 401 Unauthorized: bad key, url: http://x",
    "renew": "Your access token could not be refreshed. Please log out and sign in again.",
    "forbidden": "unexpected status 403 Forbidden: usage limit, url: http://x",
    "server": "We\\u2019re currently experiencing high demand, which may cause temporary errors.",
    "model": "The model is not supported. " + "ghp_" + "a1B2" * 9,
}
if kind in failures:
    say({"type": "error", "message": failures[kind]})
    say({"type": "turn.failed", "error": {"message": failures[kind]}})
    sys.exit(1)
answer = {"outcome": kind, "summary": do.get("summary", "Add the new file")}
text = words if kind == "text" else json.dumps(answer)
say({"type": "item.completed", "item": {"type": "agent_message", "text": text}})
say({"type": "turn.completed", "usage": u})
if do.get("linger"):  # the result is out and the program has not ended yet
    (d / "said").write_text("")
    time.sleep(do["linger"])
"""

BUILD = {"files": {"app/x/new.txt": "n\n"}}
PASS = {"summary": "VERDICT: PASS, I tried it"}


class Base(without_tests(test_runners.Base)):
    RUNNERS = {"builder": "codex", "checker": "codex"}

    def setUp(self):
        super().setUp()
        (self.fake / "codex").write_text(FAKE.replace("@PYTHON@", sys.executable))
        (self.fake / "codex").chmod(0o755)
        (self.fake / "version").write_text("0.180.0")
        os.environ["SWARM_CODEX"] = str(self.fake / "codex")
        for k in ("CODEX_HOME", "CODEX_API_KEY"):
            os.environ.pop(k, None)
        for env in (self.s.ENV, self.s.CLEAN_ENV):
            env["SWARM_CODEX"] = str(self.fake / "codex")
            for k in ("CODEX_HOME", "CODEX_API_KEY", "OPENAI_API_KEY", "CLAUDE_CONFIG_DIR"):
                env.pop(k, None)
        self.login = self.d / ".codex/auth.json"
        self.login.parent.mkdir()
        self.login.write_text('{"x": "the login"}')
        shutil.rmtree(self.s.ROOT / "cards", ignore_errors=True)
        self.plan(BUILD, PASS)

    # ---------- helpers ----------
    def started(self, **do):
        """One item whose builder is at work. It has said nothing about usage yet."""
        self.plan({"sleep": 60, **do})
        self.item("x")
        self.tick()
        self.until(lambda: self.calls())
        return self.cards_of_ours()[0]

    def wt(self):
        return self.repo / ".worktrees/swarm-x"

    def git(self, *a, cwd=None):
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        r = subprocess.run(["git", *who, *a], cwd=cwd or self.repo, capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def log_of_branch(self):
        return self.git("log", "--format=%s", "origin/main..x-s1").splitlines()

    def again(self):
        """Take the item and its folder away, for the next case of the same test."""
        self.git("worktree", "remove", "--force", ".worktrees/swarm-x")
        self.git("branch", "-qD", "x-s1")
        shutil.rmtree(self.s.ROOT / "cards")

    def words(self, said):
        """All that the owner and the next builder heard."""
        return "".join(said) + self.e().get("why", "") + "".join(c["card"] for c in self.calls())


class Path_(Base):
    def test_code_commits_what_the_bot_left_and_the_item_goes_to_a_pull_request(self):
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch '{self.fake}/hooked'\nexit 1\n")
        hook.chmod(0o755)
        self.plan({**BUILD, "summary": "\n  Add the new file  \nmore\nREMEMBER: y"}, PASS)
        self.item("x", size="M", proof="test -f app/x/new.txt")
        self.go(6)
        self.assertEqual(self.state("x"), "pr", self.logs())
        self.assertEqual(self.log_of_branch(), ["Add the new file"], self.logs())
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae>", "x-s1"), "t <t@t>")
        self.assertEqual(self.git("show", "--name-only", "--format=", "x-s1"), "app/x/new.txt")
        self.assertFalse((self.fake / "hooked").exists())
        builder, checker = self.calls()
        self.assertIn("You cannot commit here. Leave your work in the folder.", builder["system"])
        self.assertLess(builder["system"].index("You cannot commit"), builder["system"].index("RULES OF THE BUILDER"))
        self.assertNotIn("You cannot commit", checker["system"])
        self.assertEqual(self.hermes, [])
        self.assertEqual(list((self.s.ROOT / "codex").iterdir()), [])

    def test_each_token_is_counted_once(self):
        self.item("x", size="M")
        self.go(4)
        each = {"input_tokens": 100, "cache_write_tokens": 20, "cache_read_tokens": 300, "output_tokens": 7}
        used = self.s.reports.used(self.s, "p", "x")
        self.assertEqual({b: {k: t[k] for k in each} for b, t in used.items()}, {"builder": each, "checker": each})

    def test_a_run_is_not_stopped_for_its_cost_and_usage_is_known_only_at_its_end(self):
        self.set(stop_at=3)
        row = {"repo": "", "bot": "builder", "model": "", "size": "S", "cost": 1, "first": True}
        (self.s.home("p") / "costs.jsonl").write_text((json.dumps(row) + "\n") * 10)
        self.started()
        self.tick()
        self.assertNotIn("being stopped", self.e().get("why", ""))
        self.assertIsNone(self.cards_of_ours()[0]["runs"][-1]["usage"])

    def test_what_it_used_is_not_written_while_the_program_still_runs(self):
        """A cost that appears then could stop a run that has already given its answer."""
        self.plan({**BUILD, "linger": 2.5})
        self.item("x")
        self.tick()
        self.until(lambda: (self.fake / "said").exists())
        time.sleep(1)  # the watcher has read the result by then
        run = self.cards_of_ours()[0]["runs"][-1]
        self.assertTrue(run["usage"] is None or run["outcome"], run)
        self.settle()
        self.assertTrue(self.cards_of_ours()[0]["runs"][-1]["usage"])

    def test_a_bot_that_changed_nothing_is_as_before(self):
        self.plan({})
        self.item("x")
        said = self.go(6)
        self.assertIn("no committed change", self.words(said), self.logs())
        self.assertEqual(self.state("x"), "parked")

    def test_a_blocked_bot_commits_nothing_and_its_work_stays(self):
        self.plan({**BUILD, "do": "blocked", "summary": "I need the path app/z"})
        self.item("x")
        said = self.go(3)
        self.assertEqual(self.state("x"), "parked")
        self.assertIn("I need the path app/z", "".join(said))
        self.assertEqual(self.log_of_branch(), [])
        self.assertTrue((self.wt() / "app/x/new.txt").exists())

    def test_a_repo_that_a_bot_made_in_its_folder_fails_the_attempt_and_runs_nothing(self):
        self.plan({**BUILD, "nest": "app/x/sub"}, BUILD)
        self.item("x", proof="true")
        said = self.go(8)
        self.assertFalse((self.fake / "ran").exists(), "git ran the program of the nested repo")
        self.assertEqual((self.state("x"), len(self.calls())), ("pr", 2), self.logs())
        self.assertIn("another git repository inside the folder (app/x/sub)", self.calls()[1]["card"], said)
        self.assertFalse((self.wt() / "app/x/sub/.git").exists())

    def test_one_in_a_folder_that_git_ignores_is_left(self):
        (self.repo / ".gitignore").write_text(".worktrees/\nvendor/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "ignore")
        self.git("push", "-q", "origin", "main")
        self.plan({**BUILD, "nest": "vendor/sub"}, PASS)
        self.item("x", size="M", proof="true")
        self.go(6)
        self.assertEqual(self.state("x"), "pr", self.logs())
        self.assertTrue((self.wt() / "vendor/sub/.git").exists())
        self.assertFalse((self.fake / "ran").exists())

    def test_a_filter_of_your_git_settings_is_never_run_on_what_a_bot_added(self):
        self.git("config", "filter.mine.clean", f"sh -c 'touch {self.fake}/filtered; cat'")
        self.plan({"files": {**BUILD["files"], ".gitattributes": "*.txt filter=mine\n"}})
        self.item("x", proof="true")
        said = self.go(6)
        self.assertFalse((self.fake / "filtered").exists())
        self.assertIn("filter `mine`", self.words(said), self.logs())
        self.assertEqual(self.log_of_branch(), [])

    def test_git_lfs_may_filter(self):
        tool = self.d / "tools/git-lfs"
        tool.parent.mkdir()
        tool.write_text(f"#!/bin/sh\ntouch '{self.fake}/filtered'\ncat\n")
        tool.chmod(0o755)
        # not the name `lfs`, and the whole path: a computer with a real git-lfs has its own settings, and finds its own
        self.git("config", "filter.big.clean", shlex.quote(str(tool)))
        self.plan({"files": {**BUILD["files"], ".gitattributes": "*.txt filter=big\n"}})
        self.item("x")
        self.go()
        self.assertEqual(self.s.runners.codex.uncommitted(self.s, self.wt()), ("", False), self.logs())
        self.assertTrue((self.fake / "filtered").exists(), self.logs())
        self.assertEqual(self.log_of_branch(), ["Add the new file"])

    def test_a_commit_that_fails_is_said_in_words_and_costs_no_attempt(self):
        self.git("config", "commit.gpgsign", "true")
        self.git("config", "gpg.program", str(self.d / "no-such-program"))
        self.item("x", proof="true")
        said = self.go(5)
        self.assertEqual(self.state("x"), "parked", self.logs())
        self.assertIn("the swarm could not commit the bot's work: `git commit` failed", self.words(said))
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue((self.wt() / "app/x/new.txt").exists())

    def test_what_was_said_about_one_builder_is_not_held_against_the_next(self):
        wt = self.s.worktree(self.s.projects()["p"], "x")[0]
        self.s.runners.codex.note(self.s, wt, "old words", False)
        self.item("x", size="M", proof="true")
        self.go(6)
        self.assertEqual((self.state("x"), self.e()["attempt"], len(self.calls())), ("pr", 1, 2), self.logs())

    def test_missing_or_old_codex_makes_the_card_wait(self):
        for version, why in (("0.179.9", "0.180.0 or newer"), (None, "Codex CLI (`codex`) was not found")):
            with self.subTest(version=version):
                self.item("x")
                self.st["seen"].clear()
                if version:
                    (self.fake / "version").write_text(version)
                else:
                    os.environ["SWARM_CODEX"] = str(self.fake / "none")
                said = self.go(3)
                self.assertEqual((self.state("x"), self.calls(), self.cards_of_ours()), ("approved", [], []))
                self.assertEqual(sum(why in x for x in said), 1, said)
                self.assertIn(why, self.s.reports.status(self.s, self.st, []))

    def test_the_new_file_is_sealed(self):
        before = self.s.seal()
        (self.s.ROOT / "codex.py").write_text("changed")
        self.assertNotEqual(self.s.seal(), before)


class Conflict(Base):
    def conflict(self):
        """The branch of the item and main have changed the same line."""
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "app/one").write_text("mine\n")
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "mine", cwd=wt)
        (self.repo / "app/one").write_text("theirs\n")
        self.git("add", "app/one")
        self.git("commit", "-qm", "theirs")
        self.git("push", "-q", "origin", "main")
        return wt

    def card(self):
        wt = self.conflict()
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        return wt

    def test_code_begins_the_merge_and_commits_it_with_what_the_bot_resolved(self):
        self.plan({"files": {"app/one": "both\n"}, "summary": "Keep both"})
        wt = self.card()
        self.assertIn("conflicts with `origin/main`", self.calls()[0]["system"], self.logs())
        self.assertIn("app/one", self.calls()[0]["system"])
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=wt), "Keep both", self.logs())
        self.assertEqual(len(self.git("log", "-1", "--format=%p", cwd=wt).split()), 2)
        self.assertEqual((wt / "app/one").read_text(), "both\n")

    def subject(self, wt):
        return self.git("log", "-1", "--format=%s", cwd=wt)

    def test_marks_that_are_left_are_not_committed(self):
        self.plan({})
        wt = self.card()
        self.assertEqual(self.subject(wt), "mine", self.logs())
        self.assertIn("conflict marks are left in app/one", self.s.runners.codex.uncommitted(self.s, wt)[0])

    def test_a_run_that_is_not_done_keeps_the_merge_and_the_next_one_goes_on_with_it(self):
        """The bot has also edited a file that the merge changed. Ending the merge would lose that, or fail."""
        self.plan({"do": "blocked", "files": {"app/one": "half\n"}}, {"summary": "Keep both"})
        wt = self.card()
        self.assertEqual(self.subject(wt), "mine")
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k2")
        self.s.runners.start(self.s, card)
        self.settle()
        self.assertIn("conflicts with `origin/main`", self.calls()[1]["system"], self.logs())
        self.assertEqual(self.subject(wt), "Keep both", self.logs())
        self.assertEqual(len(self.git("log", "-1", "--format=%p", cwd=wt).split()), 2)
        self.assertEqual((wt / "app/one").read_text(), "half\n")

    def test_a_branch_that_merges_cleanly_is_left_as_it_is(self):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (self.repo / "app/two").write_text("theirs\n")
        self.git("add", "app/two")
        self.git("commit", "-qm", "theirs")
        self.git("push", "-q", "origin", "main")
        self.plan({"files": {"app/one": "mine\n"}, "summary": "Add one"})
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        self.assertNotIn("conflicts with", self.calls()[0]["system"])
        self.assertEqual(self.git("log", "--format=%s", "-2", cwd=wt).splitlines()[0], "Add one", self.logs())
        self.assertFalse((wt / "app/two").exists())

    def test_a_merge_by_code_runs_no_program_of_your_git_settings_that_a_bot_chose(self):
        """A bot can name one in `.gitattributes`. A merge also fills files and resolves conflicts with them."""
        for key, attribute in (("filter.mine.smudge", "filter=mine"), ("merge.mine.driver", "merge=mine")):
            with self.subTest(key):
                wt = self.conflict()
                (wt / ".gitattributes").write_text(f"app/* {attribute}\n")
                self.git("add", ".gitattributes", cwd=wt)
                self.git("commit", "-qm", "attribute", cwd=wt)
                self.git("config", key, f"sh -c 'touch {self.fake}/ran; cat'")
                card = {"workdir": str(wt), "main": "main", "bot": "builder", "title": "t"}
                with self.assertRaisesRegex(self.s.runners.codex.Stuck, "may not merge"):
                    self.s.runners.codex.prepare(self.s, card)
                self.assertFalse((self.fake / "ran").exists())
                self.git("config", "--unset", key)
                self.assertIn("app/one", self.s.runners.codex.prepare(self.s, card))
                self.git("merge", "--abort", cwd=wt)
                self.git("worktree", "remove", "--force", str(wt))
                self.git("branch", "-qD", "x-s1")
                self.git("reset", "-q", "--hard", "HEAD~1")
                self.git("push", "-qf", "origin", "main")

    def test_work_that_was_left_is_committed_by_itself_before_a_merge(self):
        wt = self.conflict()
        (wt / "app/left").write_text("left\n")
        self.plan({"do": "blocked"})
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        system = self.calls()[0]["system"]
        self.assertIn("committed what an earlier run or a check had left in your folder: app/left", system)
        self.assertIn("conflicts with `origin/main`", system)
        self.assertEqual(self.git("show", "--name-only", "--format=%s", "HEAD", cwd=wt).split("\n")[-1], "app/left")
        self.assertTrue(self.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt))


class Ends(Base):
    def run_one(self, kind):
        self.plan({**BUILD, "do": kind})
        self.item("x")
        self.go()
        said = self.go()
        return self.cards_of_ours()[0]["runs"][-1], said

    def test_a_limit_pauses_everything_and_counts_no_run(self):
        for kind in ("limit", "quota", "credits", "many"):
            with self.subTest(kind):
                run, said = self.run_one(kind)
                self.assertEqual((run["outcome"], run["error"]), ("rate_limited", "codex: usage limit reached"))
                self.assertEqual((self.st["pause"], self.e()["attempt"]), ("limit", 1), self.logs())
                self.assertIn("Usage limit", "".join(said))
                self.st["quota_until"] = 0
                self.again()

    def test_a_failed_login_names_codex_and_counts_no_run(self):
        self.plan({"do": "login"}, {"do": "renew"}, {"do": "login"}, BUILD)
        self.item("x", proof="test -f app/x/new.txt")
        said, now = self.go(), time.time()
        for _ in range(1, 5):
            time.sleep(1.05)
            now += 1000
            said += self.go(now=now) + self.go(now=now + 1) + self.go(now=now + 950)
            now += 950
        self.assertEqual((self.state("x"), self.e()["attempt"]), ("pr", 1), self.logs())
        told = [x for x in said if "🔑" in x]
        self.assertEqual(len(told), 1, said)
        self.assertIn("Codex CLI is not logged in", told[0])
        self.assertIn("`codex login`", told[0])

    def test_no_access_and_a_busy_service_are_failures_and_pause_nothing(self):
        for kind, why in (("forbidden", "no access (status 403)"), ("server", "it ended with an error")):
            with self.subTest(kind):
                run, _ = self.run_one(kind)
                self.assertEqual(run["outcome"], "crashed")
                self.assertIn(why, run["error"])
                self.assertEqual(self.st["quota_until"], 0)
                self.again()

    def test_what_a_command_or_the_bot_says_of_a_limit_decides_nothing(self):
        """The fake prints a limit and a failed login as the output of a command, as a warning, as its answer and on
        stderr."""
        for kind, why in (("text", "without its structured answer"), ("crash", "without a result (exit 3)")):
            with self.subTest(kind):
                self.plan({"do": kind})
                self.item("x")
                self.go(5)
                self.assertEqual((self.state("x"), len(self.calls())), ("parked", 2), self.logs())
                self.assertIn(f"codex: it ended {why}", self.e()["why"])
                self.assertEqual(self.st["quota_until"], 0)
                self.again()

    def test_the_time_limit_and_a_shutdown_commit_nothing(self):
        self.plan({**BUILD, "sleep": 60})
        c = self.started()
        os.kill(c["runs"][-1]["pid"], signal.SIGTERM)
        self.settle()
        run = self.cards_of_ours()[0]["runs"][-1]
        self.assertEqual((run["outcome"], run["error"][:6]), ("shut_down", "codex:"), self.logs())
        self.assertEqual(self.log_of_branch(), [])
        self.assertEqual(list((self.s.ROOT / "codex").iterdir()), [])

    def test_a_watcher_that_is_gone_leaves_no_home(self):
        self.plan({"sleep": 60})
        c = self.started()
        os.kill(c["runs"][-1]["pid"], signal.SIGKILL)
        self.settle()
        home = self.s.ROOT / "codex" / c["id"]
        self.assertTrue(home.exists())
        self.plan(BUILD)
        self.st["enabled"] = True
        self.s.runners.ended(self.s, self.cards_of_ours()[0])
        self.assertFalse(home.exists())
        self.assertTrue(self.login.exists())
        self.assertIn("codex: the program that watched", self.cards_of_ours()[0]["error"])


class Called(Base):
    def run_with(self, **settings):
        self.plan(BUILD)
        shutil.rmtree(self.s.ROOT / "cards", ignore_errors=True)
        self.set(runners={"builder": {"use": "codex", **settings}})
        self.item("x")
        self.go()
        call = self.calls()[-1]
        argv = call["argv"]
        given = dict(a.split("=", 1) for i, a in enumerate(argv) if i and argv[i - 1] == "-c")
        return call, given

    def profile(self, given):
        """The sandbox's profile, whose table is JSON with `=` for `:`."""
        table = given["permissions.swarm"]
        files = table.split('"filesystem"={', 1)[1].split("}", 1)[0]
        return table, dict(json.loads("[" + x.replace('"="', '","') + "]") for x in files.split(","))

    def test_the_command_says_everything_itself_and_reads_no_settings(self):
        call, given = self.run_with()
        argv = call["argv"]
        self.assertEqual(argv[0], "exec")
        for flag in ("--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--no-subagents"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[-1], "-")
        self.assertEqual(argv[argv.index("--web-search") + 1], "disabled")
        self.assertNotIn("--sandbox", argv)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", argv)
        self.assertEqual(given["approval_policy"], '"never"')
        self.assertEqual(given["default_permissions"], '"swarm"')
        self.assertEqual(given["project_doc_max_bytes"], "0")
        for name in ("apps", "plugins", "hooks", "multi_agent", "computer_use"):
            self.assertEqual(given[f"features.{name}"], "false")
        table, files = self.profile(given)
        self.assertIn('"extends"=":workspace"', table)
        self.assertIn('"network"={"enabled"=false}', table)
        self.assertEqual((files[":slash_tmp"], files[":tmpdir"]), ("read", "write"))
        real = os.path.realpath
        for f in (
            self.login.parent,
            self.login,
            self.d / "profiles",
            self.s.ROOT / "state.json",
            self.s.ROOT / "codex",
        ):
            self.assertEqual(files.get(real(f)), "deny", f)
        for f in (self.d / ".claude", self.d / ".claude.json", self.d / ".env", self.s.ROOT / "evals"):
            self.assertEqual(files.get(real(f)), "deny", f)
        self.assertEqual([f for f, how in files.items() if how == "write" and f != ":tmpdir"], [real(self.shots())])
        self.assertNotIn("model_reasoning_effort", given)
        self.assertNotIn("--model", argv)

    def shots(self):
        return self.s.ROOT / "jobs/ui/p-x"

    def test_settings_of_a_bot(self):
        (self.d / "profiles/builder/config.yaml").write_text("platform_toolsets:\n  cli: [terminal, web]\n")
        call, given = self.run_with(model="m-1", effort="low", network=True)
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "m-1")
        self.assertEqual(argv[argv.index("--web-search") + 1], "live")
        self.assertEqual(given["model_reasoning_effort"], '"low"')
        self.assertIn('"network"={"enabled"=true}', given["permissions.swarm"])
        self.assertNotIn("no network at all", call["system"])

    def test_sandbox_false_is_full_access(self):
        call, given = self.run_with(sandbox=False)
        self.assertEqual(call["argv"][call["argv"].index("--sandbox") + 1], "danger-full-access")
        self.assertNotIn("permissions.swarm", given)
        self.assertNotIn("default_permissions", given)
        self.assertIn("Do not commit.", call["system"])

    def test_the_home_of_a_run_holds_only_a_link_to_the_login(self):
        os.environ["CODEX_HOME"] = "/nowhere"
        call, _ = self.run_with()
        home = call["env"]["CODEX_HOME"]
        self.assertTrue(home.startswith(str(self.s.ROOT / "codex")), home)
        self.assertEqual(set(call["home"]), {"auth.json", "auth.lock"})
        self.assertEqual(call["home"]["auth.json"][0], os.path.realpath(self.login))
        self.assertEqual(call["home"]["auth.lock"][0], os.path.realpath(self.login.parent / "auth.lock"))
        self.assertFalse(Path(home).exists())
        self.assertTrue(self.login.exists())

    def test_the_owners_codex_home_may_be_elsewhere(self):
        other = self.d / "other"
        other.mkdir()
        (other / "auth.json").write_text("{}")
        self.s.ENV["CODEX_HOME"] = str(other)
        call, given = self.run_with()
        self.assertEqual(call["home"]["auth.json"][0], os.path.realpath(other / "auth.json"))
        files = self.profile(given)[1]
        self.assertEqual(files.get(os.path.realpath(other)), "deny")
        self.assertEqual(files.get(os.path.realpath(self.login.parent)), "deny")

    def test_the_environment_holds_no_key_also_when_one_goes_along(self):
        self.s.ENV["OPENAI_API_KEY"] = "y"
        for ask in (False, True):
            with self.subTest(api_key=ask):
                call, given = self.run_with(api_key=ask)
                self.assertNotIn("OPENAI_API_KEY", call["env"])
                self.assertNotIn("CODEX_API_KEY", call["env"])
                self.assertNotIn("GH_TOKEN", call["env"])
                self.assertIn("OPENAI_API_KEY", given["shell_environment_policy.exclude"])
                if ask:
                    self.assertEqual(set(call["home"]), {"auth.json"})
                    link, mode, text = call["home"]["auth.json"]
                    self.assertEqual((link, mode, json.loads(text)["OPENAI_API_KEY"]), ("", 0o600, "y"))
                else:
                    self.assertNotIn('"y"', call["home"]["auth.json"][2])

    def test_a_bot_on_claude_cannot_read_the_login_of_codex(self):
        files, folders = self.s.runners.Claude.hidden(self.s)
        self.assertIn(os.path.realpath(self.login), files)
        self.login.unlink()
        self.assertNotIn(os.path.realpath(self.login), self.s.runners.Claude.hidden(self.s)[0])

    def test_toml(self):
        toml = self.s.runners.codex.toml
        self.assertEqual(toml({"a b": ['x"\\\n\x7f', True]}), '{"a b"=["x\\"\\\\\\n\\u007f",true]}')
        self.assertEqual(toml("é \U0001f916"), '"é \U0001f916"')


class Repo(Base):
    def test_submodules_and_hooks_in_the_folder_make_its_cards_wait(self):
        for how in ("submodules", "hooks"):
            with self.subTest(how):
                before = self.git("rev-parse", "HEAD")
                if how == "submodules":
                    self.git("update-index", "--add", "--cacheinfo", f"160000,{before},lib")
                    self.git("commit", "-qm", how)
                    self.git("push", "-q", "origin", "main")
                else:
                    self.git("config", "core.hooksPath", ".husky")
                self.item("x")
                self.st["seen"].clear()
                said = self.go(3)
                self.assertEqual((self.state("x"), self.calls()), ("approved", []))
                self.assertEqual(len([x for x in said if how in x]), 1, said)
                self.git("reset", "-q", "--hard", before)
                self.git("push", "-qf", "origin", "main")
                subprocess.run(["git", "config", "--unset", "core.hooksPath"], cwd=self.repo)

    def test_a_card_that_already_waits_does_not_start_once_the_repo_has_hooks_there(self):
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.st["items"]["p/x"].update(state="building", card=card, attempt=1)
        self.git("config", "core.hooksPath", ".husky")
        self.s.runners.step(self.s, self.st, time.time())
        self.settle()
        self.assertEqual(self.calls(), [], self.logs())
        self.git("config", "--unset", "core.hooksPath")
        self.s.runners.step(self.s, self.st, time.time())
        self.until(lambda: self.calls())
        self.settle()
        self.assertEqual(self.s.runners.read(self.s, card)["status"], "done", self.logs())

    def test_a_filter_of_your_own_on_a_file_of_the_repo_makes_its_cards_wait(self):
        (self.repo / ".gitattributes").write_text("*.txt filter=mine\n")
        (self.repo / "app/a.txt").write_text("a\n")
        self.git("add", "-A", ".gitattributes", "app")
        self.git("commit", "-qm", "attr")
        self.git("push", "-q", "origin", "main")
        self.git("config", "filter.mine.clean", "cat")
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.state("x"), self.calls()), ("approved", []))
        self.assertIn("filter `mine`", "".join(said))

    def test_nothing_is_made_in_the_git_folder_and_reftable_does_not_matter(self):
        """Its commands cannot write there at all, so nothing has to be locked."""
        self.s.runners.pinned = lambda *a: self.fail("pinned was called")
        self.plan({**BUILD, "until": "go"}, PASS)
        self.item("x")
        self.tick()
        self.assertFalse((self.repo / ".git/commondir").exists())
        self.assertFalse((self.s.ROOT / "pinned").exists())
        (self.fake / "go").write_text("")
        self.settle()
        self.assertEqual(self.cards_of_ours()[0]["status"], "done", self.logs())

    def test_wrong_settings(self):
        wrong = self.s.runners.wrong
        good = {"use": "codex", "network": True, "model": "a", "effort": "high", "api_key": True, "sandbox": False}
        self.assertEqual(wrong({"runners": {"builder": good, "checker": "codex", "senior": "claude"}}), "")
        for bad in (
            {"use": "codex", "network": 1},
            {"use": "claude", "network": False},
            {"use": "hermes", "network": True},
        ):
            self.assertIn("network", wrong({"runners": {"builder": bad}}), bad)
        self.set(runners={"builder": "codex"})
        with contextlib.redirect_stdout(io.StringIO()):
            with contextlib.suppress(SystemExit):
                self.s.main(["validate", "p"])


# a signing program: the calls named in `fail` fail, those in `kill` end the git that asked, the rest sign
SIGNER = """#!@PYTHON@
import os, signal, sys, time
from pathlib import Path

d = Path(__file__).resolve().parent
n = int((d / "signed").read_text()) + 1 if (d / "signed").exists() else 1
(d / "signed").write_text(str(n))
sys.stdin.read()
if n in @KILL@:
    os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(5)
if n in @FAIL@ or n in @KILL@:
    sys.exit(1)
if @SLEEP@:
    (d / "signing").write_text("")
    os.execv("/bin/sh", ["sh", "-c", "exec sleep @SLEEP@ >/dev/null 2>&1"])
print("-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----")
print("\\n[GNUPG:] SIG_CREATED D 1 8 00 1 A", file=sys.stderr)
"""


class After(Base):
    """A commit that failed, a conflict with `main`, and what is left in a folder."""

    def signer(self, fail=(), kill=(), sleep=0):
        f = self.fake / "signer"
        text = SIGNER.replace("@PYTHON@", sys.executable).replace("@SLEEP@", str(sleep))
        f.write_text(text.replace("@FAIL@", repr(tuple(fail))).replace("@KILL@", repr(tuple(kill))))
        f.chmod(0o755)
        self.git("config", "commit.gpgsign", "true")
        self.git("config", "gpg.program", str(f))  # by its whole path

    def main_gets(self, name, data):
        f = self.repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        self.git("-c", "commit.gpgsign=false", "add", name)
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", f"main: {name}")
        self.git("push", "-q", "origin", "main")

    def branch_gets(self, name, data):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        f = wt / name
        f.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            f.unlink()
        else:
            f.write_bytes(data)
        self.git("-c", "commit.gpgsign=false", "add", "-A", cwd=wt)
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "mine", cwd=wt)
        return wt

    def conflicting(self, name="app/x/f", mine=b"mine\n", theirs=b"theirs\n", base=None):
        if base is not None:
            self.main_gets(name, base)
        wt = self.branch_gets(name, mine)
        self.main_gets(name, theirs)
        return wt

    def run_until(self, done, passes=14):
        for _ in range(passes):
            self.now = getattr(self, "now", time.time()) + 4000
            self.go(now=self.now)
            if done():
                return
        self.fail(f"{self.e()}\n{self.logs()}")

    def on_branch(self, name):
        return self.git("show", f"x-s1:{name}")

    def through(self, **signer):
        """A conflict that the builder resolves, with new work beside it, in a project that tries again by itself."""
        self.set(auto=True)
        self.conflicting()
        self.signer(**signer)
        self.plan({"files": {"app/x/f": "both\n", "app/x/work.txt": "work\n"}}, PASS)
        self.item("x", proof="true")

    def done_well(self):
        self.assertEqual((self.on_branch("app/x/f"), self.on_branch("app/x/work.txt")), ("both", "work"), self.logs())
        builders = [c for c in self.calls() if "You cannot commit" in c["system"]]
        self.assertEqual((len(builders), self.e()["attempt"]), (1, 1), self.logs())

    def test_a_commit_that_failed_is_made_by_code_on_the_retry_and_the_merge_is_kept(self):
        self.through(fail=(1, 2))
        self.run_until(lambda: self.state("x") == "parked")
        wt = self.wt()
        self.assertEqual((wt / "app/x/work.txt").read_text(), "work\n")
        self.main_gets("app/x/repaired", b"r\n")  # as when `main` was mended meanwhile
        self.run_until(lambda: self.state("x") not in ("parked", "verifying", "building"))
        self.done_well()
        self.assertEqual(self.on_branch("app/x/repaired"), "r", self.logs())

    def test_a_commit_that_fails_again_leaves_the_work_and_counts_no_attempt(self):
        self.through(fail=range(1, 40))
        self.run_until(lambda: self.state("x") == "parked")
        seen = self.e().get("glitches", 0)
        self.run_until(lambda: self.e().get("glitches", 0) > seen and self.state("x") == "parked")
        self.assertEqual((self.wt() / "app/x/work.txt").read_text(), "work\n")
        self.assertEqual((self.wt() / "app/x/f").read_text(), "both\n")
        self.assertEqual((len(self.calls()), self.e()["attempt"]), (1, 1), self.logs())

    def test_a_git_that_is_ended_while_it_commits_is_followed_by_a_commit_at_verify(self):
        self.through(kill=(1,))
        self.run_until(lambda: self.state("x") not in ("building", "verifying"))
        self.done_well()
        self.assertNotEqual(self.state("x"), "parked", self.logs())

    def test_the_second_attempt_is_not_lost_to_a_commit_that_fails(self):
        self.set(auto=True)
        self.signer(fail=(2, 3))
        self.plan({"files": {"app/x/other": "o\n"}}, BUILD, PASS)
        self.item("x", proof="test -f app/x/new.txt")
        self.run_until(lambda: self.state("x") == "parked")
        self.run_until(lambda: self.state("x") not in ("parked", "building", "verifying"))
        self.assertEqual((self.on_branch("app/x/new.txt"), self.e()["attempt"]), ("n", 2), self.logs())

    def test_the_note_of_a_failed_commit_stays_until_the_commit_is_made(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "app").mkdir(exist_ok=True)
        (wt / "app/new").write_text("n\n")
        codex.note(self.s, wt, "w", True, title="t", main="main", summary="Add it")
        real, codex.commit = codex.commit, lambda *a: sys.exit("killed")
        try:
            with self.assertRaises(SystemExit):
                codex.settle(self.s, wt)
        finally:
            codex.commit = real
        self.assertEqual(codex.uncommitted(self.s, wt), ("w", True))
        self.assertEqual(codex.settle(self.s, wt), ("", False))
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=wt), "Add it")
        self.assertEqual(codex.uncommitted(self.s, wt), ("", False))

    def open_merge(self):
        """A merge that someone else began, which leaves nothing to see in `git status`."""
        self.item("x", proof="true")
        wt = self.branch_gets("app/x/f", b"mine\n")
        self.main_gets("app/other", b"o\n")
        self.git("fetch", "-q", "origin", cwd=wt)
        self.git("merge", "-q", "--no-commit", "--no-ff", "-s", "ours", "origin/main", cwd=wt)
        if self.s.projects()["p"].get("runners"):  # a bot of ours has worked here
            note = self.s.runners.seen_by_a_bot(self.s, wt)
            note.parent.mkdir(exist_ok=True)
            note.touch()
        return wt

    def test_publishing_does_not_end_a_merge_that_it_did_not_begin(self):
        wt = self.open_merge()
        head = self.git("rev-parse", "HEAD", cwd=wt)
        self.s.save(self.s.ROOT / "jobs/p-x-verify.json", {"sha": head})
        self.s.steps.do_publish(self.s, "p", "x")
        said = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertIn("a merge is open", said.get("why", ""), said)
        self.assertTrue(self.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt))

    def test_nor_does_checking_again_once_main_is_repaired(self):
        self.set(auto=True)
        wt = self.open_merge()
        self.e().update(state="parked", recheck=True, retry_at=1, attempt=1, why="w")
        self.tick()
        self.assertEqual(self.state("x"), "verifying", self.e())
        self.assertTrue(self.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt))

    def test_without_a_sandbox_code_begins_the_merge_too(self):
        self.set(runners={"builder": {"use": "codex", "sandbox": False}})
        wt = self.conflicting()
        self.plan({"files": {"app/x/f": "both\n"}})
        self.item("x")
        self.go()
        self.assertIn("conflicts with `origin/main`", self.calls()[0]["system"], self.logs())
        self.assertEqual(len(self.git("log", "-1", "--format=%p", cwd=wt).split()), 2, self.logs())

    def test_a_conflict_that_code_may_not_merge_parks_the_item_and_pays_no_model(self):
        self.set(auto=True)  # it is tried again later, and does not go back to the planner as a failure
        wt = self.conflicting()
        self.git("config", "merge.mine.driver", "false")
        (self.repo / ".git/info/attributes").write_text("app/x/f merge=mine\n")
        before = self.git("rev-parse", "HEAD", cwd=wt)
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.calls(), self.state("x"), self.e()["attempt"]), ([], "parked", 1), self.logs())
        self.assertIn("may not merge", self.e()["why"])
        self.assertTrue(self.e().get("retry_at"), self.e())
        self.assertIn("merge `mine`", self.e()["why"], said)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=wt), before)

    def test_your_merge_driver_stops_nothing_where_git_itself_finds_no_conflict(self):
        self.git("config", "merge.mine.driver", "false")
        (self.repo / ".git/info/attributes").write_text("app/x/f merge=mine\n")
        lines = [f"line {n}\n" for n in range(20)]
        self.main_gets("app/x/f", "".join(lines).encode())
        self.branch_gets("app/x/f", "".join(["mine\n", *lines[1:]]).encode())
        self.main_gets("app/x/f", "".join([*lines[:-1], "theirs\n"]).encode())
        self.item("x")
        self.go()
        self.assertEqual(len(self.calls()), 1, self.logs())

    def test_a_folder_that_cannot_be_opened_counts_only_if_git_does_not_ignore_it(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "pgdata").mkdir()
        real = os.scandir

        def scandir(path="."):
            if str(path).endswith("pgdata"):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        os.scandir = scandir
        try:
            with self.assertRaisesRegex(OSError, "pgdata cannot be opened, and git does not ignore it"):
                codex.repos(self.s, str(wt))
            (self.repo / ".git/info/exclude").write_text("pgdata/\n")
            self.assertEqual(codex.repos(self.s, str(wt)), [])
        finally:
            os.scandir = real

    def attributes_on_main(self):
        self.main_gets(".gitattributes", b"*.txt filter=mine\n")
        self.git("config", "filter.mine.clean", "cat")

    def test_the_filter_check_reads_main_whatever_you_have_checked_out(self):
        self.git("checkout", "-qb", "mine")
        self.git("checkout", "-q", "main")
        self.main_gets("app/z.txt", b"a\n")
        self.attributes_on_main()
        self.git("checkout", "-q", "mine")
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.state("x"), self.calls()), ("approved", []), self.logs())
        self.assertIn("filter `mine`", "".join(said))

    def test_its_answer_is_kept_for_the_commit_of_main(self):
        codex = self.s.runners.codex
        self.main_gets("app/z.txt", b"a\n")
        self.attributes_on_main()
        first = codex.main_filtered(self.s, str(self.repo), "main")
        self.assertIn("filter `mine`", first)
        real, codex.index_of = codex.index_of, None
        try:
            self.assertEqual(codex.main_filtered(self.s, str(self.repo), "main"), first)
        finally:
            codex.index_of = real

    def test_what_main_itself_says_is_never_the_bots_fault(self):
        self.attributes_on_main()
        self.plan(BUILD)
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        why, nobody = self.s.runners.codex.uncommitted(self.s, wt)
        self.assertTrue(nobody, why)
        self.assertIn("`main` itself gives them to it", why)

    def test_the_lock_of_a_git_is_named_whole_and_only_our_own_is_removed(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        lock = Path(codex.index_lock(self.s, str(wt)))
        (wt / "f").write_text("f")
        lock.write_text("")
        with self.assertRaises(RuntimeError) as x:
            codex.git(self.s, str(wt), "add", "-A")
        self.assertIn(f"the lock {lock} is there", str(x.exception))
        self.assertTrue(lock.exists())
        lock.unlink()
        codex.git(self.s, str(wt), "add", "-A")
        self.signer(sleep=20)
        was, codex.GIT_SECONDS = codex.GIT_SECONDS, 3
        try:
            with self.assertRaisesRegex(RuntimeError, "did not end in 3 seconds"):
                codex.git(self.s, str(wt), "commit", "-qm", "c")
        finally:
            codex.GIT_SECONDS = was
        self.assertFalse(lock.exists())

    def slow_filter(self, wt):
        f = self.fake / "slow"
        f.write_text("#!/bin/sh\nexec sleep 20 >/dev/null 2>&1\n")
        f.chmod(0o755)
        self.git("config", "filter.slow.clean", str(f))
        (wt / ".gitattributes").write_text("*.slow filter=slow\n")

    def test_after_our_own_time_limit_only_our_own_lock_is_removed(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "a.slow").write_text("a\n")
        self.git("add", "a.slow", cwd=wt)
        self.git("commit", "-qm", "a", cwd=wt)
        lock = Path(codex.index_lock(self.s, str(wt)))
        self.slow_filter(wt)
        (wt / "a.slow").write_text("b\n")  # of the same length, so git has to run the filter to compare
        was, codex.GIT_SECONDS = codex.GIT_SECONDS, 2
        try:
            with self.assertRaisesRegex(RuntimeError, "did not end in 2 seconds"):
                codex.git(self.s, str(wt), "add", "-A")
            self.assertFalse(lock.exists(), "the lock of the git that was stopped is left")
            lock.write_text("")
            with self.assertRaisesRegex(RuntimeError, "did not end in 2 seconds"):
                codex.git(self.s, str(wt), "status")
            self.assertTrue(lock.exists(), "a lock that was there before was removed")
        finally:
            codex.GIT_SECONDS = was

    def test_a_git_that_a_signal_ends_is_named(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "f").write_text("f")
        codex.git(self.s, str(wt), "add", "-A")
        self.signer(kill=(1,))
        with self.assertRaisesRegex(RuntimeError, "ended by signal 15"):
            codex.git(self.s, str(wt), "commit", "-qm", "c")

    def test_a_merge_of_main_that_was_cut_off_is_ended_and_made_again(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        self.git("fetch", "-q", "origin", cwd=wt)
        codex.before_merge(self.s, wt)
        subprocess.run(["git", "merge", "origin/main"], cwd=wt, capture_output=True)
        codex.note(self.s, wt, "w", True, title="t", main="main", summary="s", newest=True)
        self.assertEqual(codex.settle(self.s, wt), ("", False))
        self.assertEqual(self.git("show", "HEAD:app/x/f", cwd=wt), "mine")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")

    def test_an_open_merge_without_a_note_is_still_checked_for_marks(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        self.git("fetch", "-q", "origin", cwd=wt)
        subprocess.run(["git", "merge", "origin/main"], cwd=wt, capture_output=True)
        card = {"workdir": str(wt), "main": "main", "bot": "builder", "title": "t"}
        self.assertIn("app/x/f", codex.prepare(self.s, card))
        with self.assertRaisesRegex(codex.Spoilt, "conflict marks are left in app/x/f"):
            codex.commit(self.s, card, "s")

    def test_a_merge_that_git_cannot_begin_starts_no_run(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        Path(codex.index_lock(self.s, str(wt))).write_text("")
        card = {"workdir": str(wt), "main": "main", "bot": "builder", "title": "t"}
        with self.assertRaisesRegex(codex.Stuck, "index.lock is there"):
            codex.prepare(self.s, card)
        self.assertFalse(codex.merge_open(self.s, str(wt)))

    def test_a_merge_that_fails_without_a_conflict_leaves_none_open(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        real, codex.index_lock = codex.index_lock, lambda *a: str(self.fake / "no-lock")
        Path(real(self.s, str(wt))).write_text("")  # as one that appears just after the look for it
        try:
            card = {"workdir": str(wt), "main": "main", "bot": "builder", "title": "t"}
            with self.assertRaisesRegex(codex.Stuck, "could not merge"):
                codex.prepare(self.s, card)
        finally:
            codex.index_lock = real
        self.assertFalse(codex.merge_open(self.s, str(wt)))

    def test_an_old_git_takes_any_file_that_both_changed_for_a_conflict(self):
        codex = self.s.runners.codex
        wt = self.branch_gets("app/x/f", b"mine\n")
        self.main_gets("app/other", b"o\n")
        real = codex.git

        def old(sw, cwd, *args, **k):
            if args[0] == "merge-tree":
                return subprocess.CompletedProcess(args, 129, "", "usage")
            return real(sw, cwd, *args, **k)

        codex.git = old
        try:
            self.assertFalse(codex.conflicts(self.s, str(wt), "origin/main"))
            self.main_gets("app/x/f", b"theirs\n")
            self.git("fetch", "-q", "origin", cwd=wt)
            self.assertTrue(codex.conflicts(self.s, str(wt), "origin/main"))
        finally:
            codex.git = real

    def test_a_writer_is_told_which_files_are_in_no_commit(self):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "app/x").mkdir(parents=True)
        for n in range(23):
            (wt / f"app/x/scratch{n:02}").write_text("s")
        self.item("x")
        self.go()
        system = self.calls()[0]["system"]
        self.assertIn("are in no commit", system, self.logs())
        self.assertIn("app/x/scratch00", system)
        self.assertIn("app/x/scratch19 and 3 more. The swarm commits them", system)

    def test_a_long_list_of_conflicts_says_how_many_more_and_how_to_see_them(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        subprocess.run(["git", "merge", "origin/main"], cwd=wt, capture_output=True)
        files = {f"f{n:02}": None for n in range(25)}
        said = codex.merge_words(self.s, str(wt), "origin/main", files)
        self.assertIn("f19 and 5 more. `git diff --name-only --diff-filter=U` lists them all", said)
        self.assertNotIn("moved on", said)
        self.main_gets("app/later", b"l\n")
        self.git("fetch", "-q", "origin", cwd=wt)
        self.assertIn("has moved on", codex.merge_words(self.s, str(wt), "origin/main", files))

    def test_a_merge_that_was_left_open_says_when_main_has_moved(self):
        self.conflicting()
        self.plan({"do": "blocked"})
        wt = self.wt()
        for key in ("k", "k2"):
            card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, key)
            self.s.runners.start(self.s, card)
            self.settle()
            self.main_gets(f"app/{key}", b"l\n")
        self.assertNotIn("moved on", self.calls()[0]["system"])
        self.assertIn("`origin/main` has moved on since this merge began", self.calls()[1]["system"], self.logs())

    def no_marks(self, mine, **do):
        wt = self.conflicting(name="app/x/pic", base=b"\0base", mine=mine, theirs=b"\0theirs")
        self.plan(do)
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        self.assertIn("No marks are in these", self.calls()[0]["system"], self.logs())
        return wt, self.s.runners.codex.uncommitted(self.s, wt)

    def test_a_conflict_without_marks_that_was_not_touched_is_not_committed(self):
        wt, (why, nobody) = self.no_marks(b"\0mine")
        self.assertIn("app/x/pic conflicts and has no marks", why, self.logs())
        self.assertFalse(nobody)
        self.assertEqual(self.subject(wt), "mine")

    def subject(self, wt):
        return self.git("log", "-1", "--format=%s", cwd=wt)

    def test_it_is_committed_when_the_summary_names_it(self):
        wt, said = self.no_marks(b"\0mine", summary="Keep ours: app/x/pic")
        self.assertEqual((said, self.subject(wt)), (("", False), "Keep ours: app/x/pic"), self.logs())

    def test_a_longer_path_in_the_summary_does_not_name_it(self):
        _, (why, _) = self.no_marks(b"\0mine", summary="Keep app/x/pic.old and app/x/picture")
        self.assertIn("has no marks", why, self.logs())

    def test_it_is_committed_when_the_bot_changed_it(self):
        wt, said = self.no_marks(b"\0mine", files={"app/x/pic": "new"})
        self.assertEqual((said, self.subject(wt)), (("", False), "Add the new file"), self.logs())

    def test_a_file_that_one_side_removed_has_no_marks_either(self):
        wt, (why, _) = self.no_marks(None)
        self.assertIn("app/x/pic conflicts and has no marks", why, self.logs())

    def test_what_the_service_said_of_a_failed_run_is_in_the_cards_log_without_secrets(self):
        self.plan({"do": "model"})
        self.item("x")
        self.go()
        run = self.cards_of_ours()[0]["runs"][-1]
        self.assertIn(f"jobs/{self.cards_of_ours()[0]['id']}.log says more", run["error"])
        self.assertIn("The model is not supported", self.logs())
        self.assertNotIn("ghp_" + "a1B2" * 9, self.logs())

    def test_no_stop_is_promised_for_a_program_that_cannot_be_stopped(self):
        self.set(stop_at=3)
        row = {"repo": "", "model": "", "size": "S", "cost": 1, "first": True}
        rows = [{**row, "bot": b} for b in ("builder", "senior") for _ in range(10)]
        (self.s.home("p") / "costs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        said = self.s.budget.lines(self.s, "p")
        self.assertEqual(
            [("stopped above" in x) for x in said if "builder," in x or "senior," in x], [False, True], said
        )

    def waits(self, why):
        self.item("x")
        said = self.go(3)
        self.assertEqual((self.state("x"), self.calls()), ("approved", []), self.logs())
        self.assertIn(why, "".join(said))
        self.assertIn(why, self.s.reports.status(self.s, self.st, []))

    def test_a_card_waits_while_nobody_is_signed_in(self):
        self.login.unlink()
        self.waits("there is no " + str(self.login) + ". Run `codex login`")

    def test_a_card_waits_for_a_key_that_is_asked_for_and_not_set(self):
        self.set(runners={"builder": {"use": "codex", "api_key": True}})
        self.waits("`api_key` is true, and neither CODEX_API_KEY nor OPENAI_API_KEY is set")

    def test_a_card_for_claude_waits_for_its_key_too(self):
        self.s.ENV.pop("ANTHROPIC_API_KEY", None)
        (self.fake / "version").write_text("2.1.358")  # the pretend Claude Code reads the same file
        why = self.s.runners.not_ready(self.s, {"runners": {"builder": {"use": "claude", "api_key": True}}})
        self.assertIn("ANTHROPIC_API_KEY is not set", why)

    def test_instructions_that_are_too_long_are_said_before_the_run_and_cost_no_attempt(self):
        (self.d / "profiles/builder/SOUL.md").write_text("R" * 140000)
        self.st["seal"] = self.s.seal()
        self.item("x")
        self.go(3)
        self.assertEqual((self.calls(), self.state("x"), self.e()["attempt"]), ([], "parked", 1), self.logs())
        self.assertIn("Linux limits to 128 KB", self.e()["why"])

    def test_the_notes_go_with_the_folder(self):
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        codex.note(self.s, wt, "w", True)
        codex.merging(self.s, wt).parent.mkdir(exist_ok=True)
        codex.merging(self.s, wt).write_text("{}")
        self.s.cleanup.unsee(self.s, self.s.projects()["p"], "x")
        self.assertTrue(codex.merging(self.s, wt).exists())
        self.git("worktree", "remove", "--force", str(wt))
        self.s.cleanup.unsee(self.s, self.s.projects()["p"], "x")
        self.assertFalse(codex.merging(self.s, wt).exists() or codex.kept(self.s, "uncommitted", wt).exists())

    def test_a_builder_on_hermes_clears_what_was_said_of_the_last_one(self):
        self.set(runners={})
        codex = self.s.runners.codex
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        codex.note(self.s, wt, "old", True)
        self.item("x")
        self.tick()
        self.assertEqual(codex.uncommitted(self.s, wt), ("", False), self.st["items"])

    def test_a_home_with_a_key_goes_also_while_the_swarm_is_off(self):
        self.s.ENV["OPENAI_API_KEY"] = "y"
        self.set(runners={"builder": {"use": "codex", "api_key": True}})
        c = self.started()
        home = self.s.ROOT / "codex" / c["id"]
        self.until(lambda: (home / "auth.json").exists())
        self.s.runners.step(self.s, {**self.st, "enabled": False}, time.time())
        self.assertTrue(home.exists(), "it was removed under a bot at work")
        os.kill(c["runs"][-1]["pid"], signal.SIGKILL)
        self.settle()
        self.s.runners.step(self.s, {**self.st, "enabled": False}, time.time())
        self.assertFalse(home.exists())

    def test_upgrade_does_not_go_back_while_an_item_waits_for_codex(self):
        keep = self.s.ROOT / "previous"
        keep.mkdir()
        (keep / "runners.py").write_text("import re\n")
        self.item("x")
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        card = self.s.make_card(self.s.projects()["p"], "t", "body", "builder", wt, "k")
        self.st["items"]["p/x"].update(state="building", card=card)
        with self.assertRaises(SystemExit) as x:
            self.s.upgrade.upgrade(self.s, self.st, back=True)
        self.assertIn("does not know Codex CLI", str(x.exception))
        self.assertIn("p/x", str(x.exception))
        self.assertEqual(self.s.upgrade.unknown_cards(self.s, {"items": {}}, keep), [])
        (keep / "runners.py").write_text("import codex\n")
        self.assertEqual(self.s.upgrade.unknown_cards(self.s, self.st, keep), [])


# ---------- the second review ----------
TOKEN = "ghp_" + "a1B2" * 9
NEW_GIT = tuple(
    map(int, re.findall(r"\d+", subprocess.run(["git", "--version"], capture_output=True, text=True).stdout)[:2])
)


class SettingsHooks(After):
    """git 2.54 and newer also takes hooks from its settings. An older one runs none, so there only what is asked of git
    is looked at."""

    def hook(self, name, cmd, *events):
        self.git("config", f"hook.{name}.command", cmd)
        for event in events:
            self.git("config", "--add", f"hook.{name}.event", event)

    def refused(self):
        return self.s.runners.open_hooks(self.s, str(self.repo), str(self.repo / ".worktrees/swarm-any"))

    def test_a_command_that_could_run_a_file_of_the_folder_is_refused(self):
        (self.repo / "gate.sh").write_text("")
        inside = str(self.repo / ".worktrees/swarm-any/x.sh")
        for cmd in ("./app/x/lint.sh", "sh app/x/lint.sh", "sh gate.sh", inside, 'sh -c "cd app && ./run"', "$PWD/x"):
            self.hook("My.lint hook", cmd, "pre-push")
            self.assertIn("for the hook `My.lint hook`", self.refused(), cmd)
            self.git("config", "--remove-section", "hook.My.lint hook")

    def test_a_harmless_hook_of_yours_stops_nothing(self):
        (self.repo / "gate.sh").write_text("")
        self.hook("scan", "/usr/local/bin/scan --staged", "pre-push")
        self.hook("web", "/usr/bin/curl https://example.invalid/x", "post-merge")
        self.hook("never", "sh gate.sh", "pre-commit", "post-commit")  # no git of the swarm sets these off
        self.hook("off", "sh gate.sh", "pre-push")
        self.git("config", "hook.off.enabled", "false")
        self.hook("reset", "sh gate.sh", "pre-push", "")
        self.assertEqual(self.refused(), "")

    def test_where_hooks_are_switched_off_those_of_the_settings_are_too(self):
        self.hook("A.b C", "sh x/lint.sh", "pre-push")
        cmd = ["git", "-c", f"core.hooksPath={os.devnull}", "checkout"]
        got, env = self.s.runners.without_hooks(self.s, cmd, str(self.repo))
        self.assertEqual(got, cmd)
        n = int(env["GIT_CONFIG_COUNT"]) - 1  # after what was given already
        self.assertEqual((env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"]), ("hook.A.b C.enabled", "false"))
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        _, env = self.s.runners.without_hooks(self.s, ["git", "push"], str(wt))
        self.assertNotIn("hook.A.b C.enabled", env.values(), "no bot has been here")
        note = self.s.runners.seen_by_a_bot(self.s, wt)
        note.parent.mkdir(exist_ok=True)
        note.touch()
        for first in ("git", "gh"):
            _, env = self.s.runners.without_hooks(self.s, [first, "push"], str(wt))
            self.assertIn("hook.A.b C.enabled", env.values(), first)

    @unittest.skipIf(NEW_GIT < (2, 54), "this git runs no hook from its settings")
    def test_a_commit_and_a_merge_by_code_run_none_of_them(self):
        ran = self.fake / "hook-ran"
        self.hook("l.I N", f"touch '{ran}'", "pre-commit", "commit-msg", "post-index-change", "reference-transaction")
        wt = self.folder_with("app/x/n", "n\n")
        ran.unlink(missing_ok=True)
        self.s.runners.codex.commit(self.s, {"workdir": str(wt), "main": "main", "title": "t"}, "s")
        self.assertFalse(ran.exists())
        self.git("commit", "-qm", "x", "--allow-empty", cwd=wt)
        self.assertTrue(ran.exists(), "the hook of this test does not work")

    def folder_with(self, name, text):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text(text)
        return wt


class Review2(After):
    def folder(self):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        return wt

    def card(self, wt):
        return {"workdir": str(wt), "main": "main", "title": "t", "bot": "builder"}

    def commit(self, wt, summary="s"):
        self.s.runners.codex.commit(self.s, self.card(wt), summary)

    def spoilt(self, wt, why):
        with self.assertRaisesRegex(self.s.runners.codex.Spoilt, why):
            self.commit(wt)

    def put(self, wt, name, text):
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text(text)

    def fetched(self, wt):
        self.git("fetch", "-q", "origin", cwd=wt)

    def head(self, wt):
        return self.git("rev-parse", "HEAD", cwd=wt)

    # 2. what is staged is scanned
    def test_a_secret_never_gets_into_the_history(self):
        wt = self.folder()
        before = self.head(wt)
        self.put(wt, "app/x/k.py", f"KEY = '{TOKEN}'\n")
        self.spoilt(wt, "security: .*app/x/k.py.*Nothing was committed")
        self.assertEqual(self.head(wt), before)
        self.put(wt, "app/x/k.py", "KEY = ''\n")
        self.commit(wt)
        self.assertNotIn(TOKEN, self.git("log", "-p", cwd=wt))

    def test_what_main_brings_is_not_held_against_a_merge(self):
        wt = self.conflicting()
        self.main_gets("app/fixture.py", f"KEY = '{TOKEN}'\n".encode())
        self.fetched(wt)
        self.s.runners.codex.prepare(self.s, self.card(wt))
        self.put(wt, "app/x/f", "both\n")
        self.commit(wt)
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")

    def test_a_secret_that_was_left_is_told_to_the_next_bot_and_not_committed_for_a_merge(self):
        wt = self.conflicting()
        self.put(wt, "app/x/k.py", f"KEY = '{TOKEN}'\n")
        before = self.head(wt)
        said = self.s.runners.codex.prepare(self.s, self.card(wt))
        self.assertIn("could not commit what was left", said)
        self.assertIn("app/x/k.py", said)
        self.assertEqual(self.head(wt), before)

    # 3. a merge by code that is cut off
    def half_a_merge(self, wt):
        """As git leaves it when it is ended while it writes: files of main, and no merge that is open."""
        self.put(wt, "app/x/f", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> origin/main\n")
        self.put(wt, "app/of_main/new", "n\n")

    def test_a_merge_that_was_cut_off_is_undone_before_the_next_run(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        self.put(wt, ".gitignore", "ignored\n")
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "i", cwd=wt)
        self.put(wt, "ignored", "stays\n")
        self.fetched(wt)
        before = self.head(wt)
        codex.before_merge(self.s, wt)
        self.half_a_merge(wt)
        said = codex.prepare(self.s, self.card(wt))
        self.assertNotIn("in no commit", said)
        self.assertEqual(self.head(wt), before)
        self.assertFalse((wt / "app/of_main").exists())
        self.assertTrue((wt / "ignored").exists())
        self.assertIn("app/x/f", said)  # and the merge is made again
        self.assertFalse(codex.kept(self.s, "premerge", wt).exists())

    def test_a_real_git_that_is_ended_while_it_merges(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        self.main_gets(".gitattributes", b"*.slow filter=big\n")
        self.main_gets("app/x/z.slow", b"z\n")
        big = self.fake / "git-lfs"  # a filter that the swarm allows, by its whole path
        big.write_text('#!/bin/sh\nif [ "$1" = smudge ]; then exec sleep 20 >/dev/null 2>&1; fi\nexec cat\n')
        big.chmod(0o755)
        self.git("config", "filter.big.smudge", f"{big} smudge")
        before = self.head(wt)
        was, codex.GIT_SECONDS = codex.GIT_SECONDS, 3
        try:
            with self.assertRaisesRegex(RuntimeError, "did not end"):
                codex.prepare(self.s, self.card(wt))
        finally:
            codex.GIT_SECONDS = was
        self.assertTrue(codex.kept(self.s, "premerge", wt).exists())
        self.assertNotEqual(
            self.git("status", "--porcelain", cwd=wt), "", "the merge left nothing, so nothing is tested"
        )
        self.git("config", "--unset", "filter.big.smudge")
        codex.cleared(self.s, wt)
        self.assertEqual((self.head(wt), self.git("status", "--porcelain", cwd=wt)), (before, ""))

    def test_work_that_has_a_commit_since_the_note_stays(self):
        codex = self.s.runners.codex
        wt = self.folder()
        codex.before_merge(self.s, wt)
        self.put(wt, "app/x/n", "n\n")
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "n", cwd=wt)
        self.put(wt, "app/x/more", "m\n")
        codex.cleared(self.s, wt)
        self.assertTrue((wt / "app/x/more").exists())
        self.assertFalse(codex.kept(self.s, "premerge", wt).exists())

    def test_no_merge_by_code_in_a_folder_that_holds_work(self):
        wt = self.folder()
        self.put(wt, "app/x/n", "n\n")
        with self.assertRaisesRegex(RuntimeError, "no commit has"):
            self.s.runners.codex.before_merge(self.s, wt)
        self.assertFalse(self.s.runners.codex.kept(self.s, "premerge", wt).exists())

    def test_the_check_after_a_commit_that_was_made_again_undoes_a_cut_off_merge(self):
        codex = self.s.runners.codex
        wt = self.conflicting()
        self.fetched(wt)
        before = self.head(wt)
        codex.before_merge(self.s, wt)
        self.half_a_merge(wt)
        self.assertEqual(codex.settle(self.s, wt), ("", False))
        self.assertEqual((self.head(wt), self.git("status", "--porcelain", cwd=wt)), (before, ""))

    def test_a_bot_on_hermes_never_loses_work_to_an_old_note(self):
        codex = self.s.runners.codex
        self.set(runners={})
        wt = self.folder()
        out = codex.kept(self.s, "premerge", wt)
        out.parent.mkdir(exist_ok=True)
        out.write_text(self.head(wt) + "\n")
        self.item("x")
        self.tick()
        self.assertFalse(out.exists(), self.st["items"])

    def test_a_bot_on_claude_gets_a_folder_without_the_half_merge(self):
        codex = self.s.runners.codex
        wt = self.folder()
        codex.before_merge(self.s, wt)
        self.put(wt, "app/of_main/new", "n\n")
        self.assertEqual(self.s.runners.Claude.before(self.s, self.card(wt)), "")
        self.assertFalse((wt / "app/of_main").exists())

    # 4. a fix of an open pull request
    def github(self):
        """A pull request as GitHub shows it: open, with what the swarm pushed last. `self.view` changes that."""
        self.view, before = {}, self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if cmd[:3] != ["gh", "pr", "view"]:
                return before(cmd, cwd, timeout)
            seen = {"state": "OPEN", "headRefOid": self.e().get("head"), "statusCheckRollup": [], **self.view}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(seen), "")

        self.s.sh = sh

    def test_a_fix_that_could_not_be_committed_is_checked_again_without_a_builder(self):
        self.github()
        self.set(auto=True, review=True)
        self.plan(BUILD, PASS, {"files": {"app/x/fix.txt": "fix\n"}}, PASS)
        self.item("x", proof="true")
        self.run_until(lambda: self.state("x") == "pr")
        builders = lambda: len([c for c in self.calls() if "You cannot commit" in c["system"]])
        self.signer(fail=range(1, 40))
        self.e().update(state="building", fixing=True, fixes=1, attempt=1)
        wt = self.wt()
        card = self.s.make_card(self.s.projects()["p"], "x: fix", "body", "builder", wt, "fix1")
        self.e()["card"] = card
        before = builders()
        self.run_until(lambda: self.e().get("verify_at"))
        self.assertEqual((self.state("x"), builders()), ("pr", before + 1), self.logs())
        (self.fake / "signer").write_text("#!/bin/sh\nexit 1\n")
        self.git("config", "commit.gpgsign", "false")
        self.run_until(lambda: self.on_branch_has("app/x/fix.txt") and self.state("x") == "pr")
        self.assertEqual(builders(), before + 1, self.logs())

    def waits_for_its_check(self):
        self.github()
        self.set(auto=True, review=True)
        self.plan(BUILD, PASS)
        self.item("x", proof="true")
        self.run_until(lambda: self.state("x") == "pr")
        self.e().update(fixing=True, fixes=1, sha="", verify_at=int(self.now + 20000))
        return len(self.calls())

    def ends_while_it_waits(self, github):
        """Nothing is checked or pushed any more."""
        self.waits_for_its_check()
        self.view = {"state": github}
        self.now += 1000
        self.go(now=self.now)
        return self.state("x")

    def test_a_pull_request_that_is_merged_while_it_waits_for_its_check(self):
        self.assertEqual(self.ends_while_it_waits("MERGED"), "merged", self.e())

    def test_a_pull_request_that_is_closed_while_it_waits_for_its_check(self):
        self.assertNotIn(self.ends_while_it_waits("CLOSED"), ("pr", "verifying"), self.e())
        self.assertIn("you closed its pull request", self.e()["why"])

    def test_one_that_someone_pushed_to_is_left_to_them(self):
        self.waits_for_its_check()
        self.view = {"headRefOid": "f" * 40}
        for _ in range(8):
            self.now += 4000
            self.go(now=self.now)
            self.assertEqual(self.state("x"), "pr", self.e())
        self.assertNotIn("verify_at", self.e())
        self.assertIn("someone pushed", self.e()["why"])

    def on_branch_has(self, name):
        return name in self.git("ls-tree", "-r", "--name-only", "x-s1").splitlines()

    # 5. "review-required" is finished work
    def test_work_that_is_handed_over_for_review_is_committed(self):
        self.set(auto=False)
        self.plan({"do": "blocked", "summary": "review-required: Add it", "files": {"app/x/new.txt": "n\n"}}, PASS)
        self.item("x", proof="true")
        self.go()
        self.assertEqual(self.on_branch("app/x/new.txt"), "n", self.logs())
        self.assertEqual(self.e()["attempt"], 1, self.e())

    # 6. what git cannot add is the bot's fault
    def test_a_name_that_git_refuses_is_the_bots_fault(self):
        wt = self.folder()
        self.put(wt, "git~1", "g")
        self.spoilt(wt, "invalid path 'git~1'")

    def test_a_folder_of_ours_that_is_closed_is_opened(self):
        wt = self.folder()
        self.put(wt, "app/x/closed/deeper/f", "f\n")
        (wt / "app/x/closed/deeper").chmod(0)
        (wt / "app/x/closed").chmod(0)
        self.commit(wt)
        self.assertIn("app/x/closed/deeper/f", self.git("ls-files", cwd=wt))

    def test_the_folder_of_the_item_itself_is_opened_too(self):
        wt = self.folder()
        self.put(wt, "app/x/n", "n\n")
        wt.chmod(0o300)
        self.commit(wt)
        self.assertEqual(wt.stat().st_mode & 0o700, 0o700)

    @unittest.skipIf(os.geteuid() == 0, "root reads a file whatever its mode says")
    def test_a_file_that_cannot_be_read_is_the_bots_fault(self):
        wt = self.folder()
        self.put(wt, "app/x/secret", "s\n")
        (wt / "app/x/secret").chmod(0)
        self.spoilt(wt, "app/x/secret.*Permission denied")

    # 8. a project on Hermes is as before
    def test_without_a_bot_of_ours_an_open_merge_is_ended_as_before(self):
        self.set(auto=True, runners={})
        wt = self.open_merge()
        self.e().update(state="parked", recheck=True, retry_at=1, attempt=1, why="w")
        self.tick()
        self.assertTrue(self.s.git(wt, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode)

    def test_without_a_bot_of_ours_publishing_does_as_before(self):
        self.set(runners={})
        wt = self.open_merge()
        self.s.save(self.s.ROOT / "jobs/p-x-verify.json", {"sha": self.head(wt)})
        self.s.steps.do_publish(self.s, "p", "x")
        self.assertEqual(self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})["why"], "conflicts with main")

    # 9. what an earlier run left is dealt with before a builder is paid
    def test_a_repo_and_a_filter_that_were_left_are_seen_to_before_the_run(self):
        wt = self.folder()
        (wt / "sub/.git").mkdir(parents=True)
        self.put(wt, "sub/f", "f")
        said = self.s.runners.codex.prepare(self.s, self.card(wt))
        self.assertIn("another git repository inside the folder (sub)", said)
        self.assertFalse((wt / "sub/.git").exists())
        self.assertIn("sub/", said)
        self.git("config", "filter.mine.clean", "cat")
        self.put(wt, ".gitattributes", "app/z filter=mine\n")
        self.put(wt, "app/z", "z")
        said = self.s.runners.codex.prepare(self.s, self.card(wt))
        self.assertIn("filter `mine`", said)
        self.assertIn("Take that attribute away", said)

    # 10. the kept answer about filters
    def test_your_own_attributes_are_part_of_what_the_answer_is_kept_for(self):
        codex = self.s.runners.codex
        self.main_gets("app/z.txt", b"a\n")
        self.git("config", "filter.mine.clean", "cat")
        mine = self.fake / "attributes"
        mine.write_text("*.txt filter=mine\n")
        self.git("config", "core.attributesFile", str(mine))
        self.assertIn("filter `mine`", codex.main_filtered(self.s, str(self.repo), "main"))
        mine.write_text("")
        self.assertEqual(codex.main_filtered(self.s, str(self.repo), "main"), "")

    def test_the_repos_attributes_are_part_of_it_too(self):
        codex = self.s.runners.codex
        self.main_gets("app/z.txt", b"a\n")
        self.git("config", "filter.mine.clean", "cat")
        self.assertEqual(codex.main_filtered(self.s, str(self.repo), "main"), "")
        (self.repo / ".git/info/attributes").write_text("*.txt filter=mine\n")
        self.assertIn("filter `mine`", codex.main_filtered(self.s, str(self.repo), "main"))

    def test_old_answers_about_filters_are_removed(self):
        old = self.s.ROOT / "filtered/old"
        old.parent.mkdir(exist_ok=True)
        old.write_text("")
        os.utime(old, (1, 1))
        self.s.cleanup.daily(self.s, self.s.projects(), time.time())
        self.assertFalse(old.exists())

    # 11. rerere
    def test_a_resolution_that_git_remembers_is_not_used(self):
        wt = self.conflicting()
        self.git("config", "rerere.enabled", "true")
        self.git("config", "rerere.autoupdate", "true")
        self.fetched(wt)
        subprocess.run(["git", "merge", "origin/main"], cwd=wt, capture_output=True)
        self.put(wt, "app/x/f", "remembered\n")
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "m", cwd=wt)
        self.git("reset", "-q", "--hard", "HEAD~1", cwd=wt)
        said = self.s.runners.codex.prepare(self.s, self.card(wt))
        self.assertIn("app/x/f", said)
        self.assertNotIn("No marks", said)
        self.assertIn("<<<<<<<", (wt / "app/x/f").read_text())

    # 12. marks
    def test_marks_of_another_length_are_seen(self):
        self.main_gets(".gitattributes", b"app/x/f conflict-marker-size=12\n")
        wt = self.conflicting()
        self.s.runners.codex.prepare(self.s, self.card(wt))
        with (wt / "app/x/f").open("a") as f:
            f.write("more\n")
        self.spoilt(wt, "conflict marks are left in app/x/f")

    def test_a_document_that_shows_marks_can_be_committed(self):
        doc = b"<<<<<<< yours\n>>>>>>> theirs\n\n"
        wt = self.conflicting(base=doc + b"x\n", mine=doc + b"mine\n", theirs=doc + b"theirs\n")
        self.s.runners.codex.prepare(self.s, self.card(wt))
        self.spoilt(wt, "conflict marks are left in app/x/f")
        self.put(wt, "app/x/f", doc.decode() + "both\n")
        self.commit(wt)

    # 14. naming a file in the summary
    def test_how_a_file_may_be_named(self):
        says = lambda summary, name: self.s.runners.codex.says("/w/t", summary, name)
        for yes in ("keep app/x/logo.png", "./app/x/logo.png is right", "/w/t/app/x/logo.png", "`app/x/logo.png`."):
            self.assertTrue(says(yes, "app/x/logo.png"), yes)
        for yes in ("`test` is right", '"test"', "./test stays", "/w/t/test"):
            self.assertTrue(says(yes, "test"), yes)
        for no in ("run the test again", "sub/test", "`sub/test`", "testing", "./test.py", "x/./test"):
            self.assertFalse(says(no, "test"), no)

    # 16, 17. what the bot is told
    def test_the_bot_is_told_what_works(self):
        self.item("x")
        self.go()
        system = self.calls()[0]["system"]
        for words in ("`rm -r`", "`.codex/` and `.agents/`"):
            self.assertIn(words, system)
        codex = self.s.runners.codex
        self.assertIn("--untracked-files=all", codex.left_there([str(n) for n in range(codex.SHOWN + 1)]))
        self.assertNotIn("--untracked-files=all", codex.left_there(["a"]))

    # 13. stderr
    def test_what_the_program_writes_to_stderr_is_redacted(self):
        self.plan({"do": "crash", "stderr": TOKEN})
        self.item("x")
        self.go()
        self.assertIn("hit your usage limit", self.logs())
        self.assertNotIn(TOKEN, self.logs())

    # 18. names that are not UTF-8
    def latin(self, wt):
        try:
            with open(os.path.join(os.fsencode(wt), b"caf\xe9"), "wb") as f:
                f.write(b"x")
        except OSError:
            self.skipTest("this disk takes no such name")

    def test_a_new_name_that_is_not_utf_8_is_not_committed(self):
        wt = self.folder()
        self.latin(wt)
        self.spoilt(wt, r"not UTF-8: caf\\xe9")

    def test_one_that_is_there_already_does_not_stop_the_look_for_repos(self):
        wt = self.folder()
        self.latin(wt)
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "l", cwd=wt)
        note = self.s.runners.seen_by_a_bot(self.s, wt)
        note.parent.mkdir(exist_ok=True)
        note.touch()
        self.assertEqual(self.s.runners.nested(self.s, wt), "")

    # 7. going back
    def test_upgrade_does_not_go_back_over_work_that_only_this_version_can_commit(self):
        codex = self.s.runners.codex
        keep = self.s.ROOT / "previous"
        keep.mkdir()
        (keep / "runners.py").write_text("import re\n")
        self.item("x")
        wt = self.open_merge()
        self.st["items"]["p/x"].update(state="parked")
        unknown = lambda: self.s.upgrade.unknown_cards(self.s, self.st, keep)
        self.assertEqual(unknown(), [], "a merge of nobody we know")
        codex.merging(self.s, wt).parent.mkdir(exist_ok=True)
        codex.merging(self.s, wt).write_text("{}")
        self.assertEqual(unknown(), ["p/x"])
        codex.forget(self.s, wt)
        codex.note(self.s, wt, "w", False)
        self.assertEqual(unknown(), [])
        codex.note(self.s, wt, "w", True)
        self.assertEqual(unknown(), ["p/x"])

    # the faults that no test noticed
    def test_the_commit_tried_again_looks_for_filters_and_drivers_before_it_merges(self):
        codex = self.s.runners.codex
        wt = self.folder()
        self.put(wt, "app/x/n", "n\n")
        codex.note(self.s, wt, "w", True, title="t", main="main", summary="s", newest=True)
        ran = self.fake / "driver-ran"
        self.git("config", "merge.mine.driver", f"touch '{ran}'")
        (self.repo / ".git/info/attributes").write_text("app/a.txt merge=mine\n")
        self.put(wt, "app/a.txt", "one\n2\n3\n4\n5\n")
        self.main_gets("app/a.txt", b"1\n2\n3\n4\nfive\n")
        self.assertEqual(codex.settle(self.s, wt), ("", False))
        self.assertFalse(ran.exists())

    def test_the_commit_tried_again_fetches_main(self):
        codex = self.s.runners.codex
        wt = self.folder()
        self.put(wt, "app/x/n", "n\n")
        codex.note(self.s, wt, "w", True, title="t", main="main", summary="s", newest=True)
        self.elsewhere("app/later", "l\n")
        self.assertEqual(codex.settle(self.s, wt), ("", False))
        self.assertTrue((wt / "app/later").exists())

    def elsewhere(self, name, text):
        """main moves at the remote, and this repo has not looked since."""
        other = self.d / "other"
        url = self.git("remote", "get-url", "origin")
        self.git("clone", "-q", url, str(other))
        self.put(other, name, text)
        self.git("add", "-A", cwd=other)
        self.git("commit", "-qm", "later", cwd=other)
        self.git("push", "-q", "origin", "HEAD:main", cwd=other)

    def test_a_writer_is_prepared_with_main_as_it_is_now(self):
        wt = self.branch_gets("app/x/f", b"mine\n")
        self.elsewhere("app/x/f", "theirs\n")
        self.assertIn("app/x/f", self.s.runners.codex.prepare(self.s, self.card(wt)))

    def test_a_folder_whose_git_is_not_what_git_made_is_not_prepared(self):
        wt = self.folder()
        (wt / ".git").unlink()
        (wt / ".git").mkdir()
        with self.assertRaisesRegex(self.s.runners.codex.Stuck, "is not what git made"):
            self.s.runners.codex.prepare(self.s, self.card(wt))

    def test_code_runs_no_file_monitor(self):
        wt = self.folder()
        ran = self.fake / "monitor-ran"
        monitor = self.fake / "monitor"
        monitor.write_text(f"#!/bin/sh\ntouch '{ran}'\n")
        monitor.chmod(0o755)
        self.git("config", "core.fsmonitor", str(monitor))
        self.s.runners.codex.git(self.s, str(wt), "status")
        self.assertFalse(ran.exists())

    def test_control_characters_do_not_reach_the_message(self):
        said = self.s.runners.codex.message(self.s, {"title": "t"}, "a\x1b[31mb\x07")
        self.assertEqual(said, "a[31mb")

    def test_a_git_file_that_points_into_the_git_folder_is_no_submodule_by_that(self):
        wt = self.folder()
        self.put(wt, "sub/.git", f"gitdir: {self.repo / '.git'}\n")
        self.put(wt, "sub/f", "f")
        self.spoilt(wt, "another git repository")


class Unnoticed(Base):
    """A fault in each of these once passed all tests."""

    def folder(self):
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        return wt

    def test_a_link_in_place_of_the_folder_is_not_committed(self):
        wt = self.folder()
        wt.rename(wt.with_name("moved"))
        wt.symlink_to(wt.with_name("moved"))
        card = {"workdir": str(wt), "main": "main", "title": "t"}
        with self.assertRaisesRegex(self.s.runners.codex.Spoilt, "changed the folder or its .git"):
            self.s.runners.codex.commit(self.s, card, "s")

    def test_a_repo_whose_git_is_in_capitals_is_seen(self):
        wt = self.folder()
        (wt / "sub/.GIT").mkdir(parents=True)
        self.assertEqual(self.s.runners.codex.repos(self.s, str(wt)), ["sub"])

    def test_a_filter_program_of_the_repo_is_not_trusted_by_its_name(self):
        self.git("config", "filter.big.clean", "./git-lfs clean")
        self.assertIn(("filter", "big"), self.s.runners.codex.programs(self.s, str(self.repo)))

    def test_the_message_holds_no_secret(self):
        token = "ghp_" + "a1B2" * 9
        said = self.s.runners.codex.message(self.s, {"title": "t"}, f"Use {token} here")
        self.assertNotIn(token, said)

    def test_the_end_of_a_conflict_alone_is_a_mark(self):
        wt = self.folder()
        (wt / "f").write_text("a\n>>>>>>> theirs\n")
        self.assertTrue(self.s.runners.codex.marked(self.s, str(wt), "f"))

    def test_status_402_is_a_limit(self):
        reader = self.s.runners.codex.Reader()
        reader.feed(json.dumps({"type": "turn.failed", "error": {"message": "unexpected status 402 Payment Required"}}))
        self.assertEqual(reader.end(1, "")[0], "rate_limited")

    def test_codex_api_key_goes_along(self):
        self.s.ENV.pop("OPENAI_API_KEY", None)
        self.s.ENV["CODEX_API_KEY"] = "z"
        given = self.s.runners.codex.Codex.given(self.s, {"settings": {"api_key": True}})
        self.assertEqual(given, {"CODEX_API_KEY": "z"})

    @unittest.skipIf(os.geteuid() == 0, "root writes a folder whatever its mode says")
    def test_a_nested_repo_in_a_folder_without_write_permission_is_removed(self):
        wt = self.folder()
        (wt / "sub/.git").mkdir(parents=True)
        (wt / "sub").chmod(0o500)
        card = {"workdir": str(wt), "main": "main", "title": "t"}
        with self.assertRaisesRegex(self.s.runners.codex.Spoilt, "another git repository"):
            self.s.runners.codex.commit(self.s, card, "s")
        self.assertFalse((wt / "sub/.git").exists())


if __name__ == "__main__":
    unittest.main()
