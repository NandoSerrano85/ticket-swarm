"""Bots that run on Codex CLI, with a fake `codex`. Run: python3 -B tests/test_runners_codex.py"""

import contextlib
import io
import json
import os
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
    print(words, file=sys.stderr)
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
        self.s.ENV["PATH"] = f"{tool.parent}{os.pathsep}{self.s.ENV['PATH']}"
        self.git("config", "filter.lfs.clean", "git-lfs")
        self.s.ENV["GIT_CONFIG_NOSYSTEM"] = "1"  # a computer with git-lfs names its own for all repos
        self.plan({"files": {**BUILD["files"], ".gitattributes": "*.txt filter=lfs\n"}})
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
                card = {"workdir": str(wt), "main": "main"}
                self.assertEqual(self.s.runners.codex.start_merge(self.s, card), [])
                self.assertFalse((self.fake / "ran").exists())
                self.git("config", "--unset", key)
                self.assertEqual(self.s.runners.codex.start_merge(self.s, card), ["app/one"])
                self.git("merge", "--abort", cwd=wt)
                self.git("worktree", "remove", "--force", str(wt))
                self.git("branch", "-qD", "x-s1")
                self.git("reset", "-q", "--hard", "HEAD~1")
                self.git("push", "-qf", "origin", "main")

    def test_uncommitted_work_is_not_mixed_into_a_merge(self):
        wt = self.conflict()
        (wt / "app/left").write_text("left\n")
        self.plan({"do": "blocked"})
        card = self.s.make_card(self.s.projects()["p"], "x: g", "body", "builder", wt, "k")
        self.s.runners.start(self.s, card)
        self.settle()
        self.assertNotIn("conflicts with", self.calls()[0]["system"])
        self.assertNotEqual(
            subprocess.run(
                ["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=wt, capture_output=True
            ).returncode,
            0,
        )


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


if __name__ == "__main__":
    unittest.main()
