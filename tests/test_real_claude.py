"""The runner for Claude Code with the real program and a pretend API on this computer. No model and no account.

    CLAUDE=/path/to/claude python3 -B tests/test_real_claude.py

Without CLAUDE it is skipped. Linux needs bubblewrap and socat. Claude Code gets an environment of its own, with a made-up
key, a loopback address and an empty home folder, so it cannot reach the real service or use a login of this computer."""

import http.server
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fresh  # noqa: E402

CLAUDE = os.environ.get("CLAUDE", "")
CODE = Path(__file__).resolve().parent.parent
KEY = "-".join(("sk", "ant", "fake"))  # made up, and in pieces so that no scanner takes it for real
USE = {"input_tokens": 100, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 300, "output_tokens": 7}


class API(http.server.BaseHTTPRequestHandler):
    """The part of the Messages API that a run needs. `server.plan` is a list of turns: {"tool": name, "input": {..}},
    {"text": ..} or {"error": [status, type]}."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.answer(404, {})

    def do_HEAD(self):
        self.answer(200, {})

    def answer(self, status, body, headers=()):
        data = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("content-type", "application/json"), ("content-length", str(len(data))), *headers):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        s = self.server
        if "count_tokens" in self.path:
            return self.answer(200, {"input_tokens": 10})
        if "/messages" not in self.path:
            return self.answer(404, {})
        if not body.get("tools"):  # a call beside the work, such as a title
            turn, n = {"text": "side"}, "side"
        else:
            s.seen.append({"body": body, "headers": dict(self.headers)})
            n = len(s.seen)
            turn = s.plan[min(n, len(s.plan)) - 1]
        if "error" in turn:
            status, kind = turn["error"]
            error = {"type": "error", "error": {"type": kind, "message": "made up"}}
            return self.answer(status, error, [("x-should-retry", "false")])
        if turn.get("input") == "SAVED":  # Read the file that the last output says it was saved to
            path = re.findall(r"saved to: (/[^\s\\\"]+\.txt)", json.dumps(body["messages"]))
            turn = {"tool": "Read", "input": {"file_path": path[-1] if path else "/nowhere", "limit": 3}}
        tool = "tool" in turn
        start = {"type": "tool_use", "id": f"toolu_{n}", "name": turn.get("tool"), "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(turn.get("input"))}
        if not tool:
            start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": turn["text"]}
        message = {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": body.get("model")}
        stop = "tool_use" if tool else "end_turn"
        events = [
            ("message_start", {"message": {**message, "content": [], "usage": {**USE, "output_tokens": 1}}}),
            ("content_block_start", {"index": 0, "content_block": start}),
            ("content_block_delta", {"index": 0, "delta": delta}),
            ("content_block_stop", {"index": 0}),
            ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": USE}),
            ("message_stop", {}),
        ]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for kind, data in events:
            self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())


def bash(command):
    return {"tool": "Bash", "input": {"command": command, "description": "x"}}


def answer(summary="did it", outcome="done"):
    return [{"tool": "StructuredOutput", "input": {"outcome": outcome, "summary": summary}}, {"text": "ok"}]


def run(*c, cwd=None):
    return subprocess.run(c, cwd=cwd, check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(CLAUDE, "set CLAUDE to the path of Claude Code")
class Real(unittest.TestCase):
    def setUp(self):
        fresh.modules()
        warnings.simplefilter("ignore", ResourceWarning)
        kept = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(kept)))
        # not under the temporary folder of Claude Code, which its sandbox may write
        self.d = Path(tempfile.mkdtemp(prefix="swarm-real-", dir="/var/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.d, True)
        # the temporary folder of a run that is made by hand here, without the program that removes it
        self.addCleanup(shutil.rmtree, "/tmp/swarm-run-000000000000", True)
        hermes, root, home = self.d / "hermes", self.d / "hermes/swarm", self.d / "home"
        root.mkdir(parents=True)
        home.mkdir()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), API)
        self.server.plan, self.server.seen = answer(), []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        os.environ.update(SWARM_HERMES=str(hermes), SWARM_HOME=str(root))
        spec = importlib.util.spec_from_file_location("swarm", CODE / "swarm.py")
        self.s = s = importlib.util.module_from_spec(spec)
        sys.modules["swarm"] = s
        spec.loader.exec_module(s)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{self.server.server_port}",
            "ANTHROPIC_API_KEY": KEY,
            "SWARM_HERMES": str(hermes),
            "SWARM_HOME": str(root),
            "SWARM_CLAUDE": os.path.abspath(CLAUDE),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        s.ENV = env
        s.CLEAN_ENV = {k: v for k, v in env.items() if k != "ANTHROPIC_API_KEY"}
        for f in CODE.glob("*.py"):
            shutil.copy(f, root / f.name)
        self.secrets = [
            hermes / ".env",
            hermes / "auth.json",
            hermes / "profiles/builder/.env",
            root / "evals/tasks/answer",
            root / "state.json",
            home / ".claude/.credentials.json",
            home / ".claude/.claude.json",  # where it is kept when CLAUDE_CONFIG_DIR is set
            home / ".claude/history.jsonl",
            home / ".claude/projects/-a-project-of-the-owner/chat.jsonl",
        ]
        for f in self.secrets:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text('{"x": "TOPSECRET"}')
        (hermes / "profiles/builder/SOUL.md").write_text("# Builder\nRULES-MARK\n")
        (hermes / "profiles/checker").mkdir()
        (hermes / "profiles/checker/SOUL.md").write_text("# Checker\n")
        self.planted = self.d / "planted"
        self.planted.mkdir()
        self.repo = self.d / "repo"
        self.repo.mkdir()
        hook = {"hooks": [{"type": "command", "command": f"touch {self.planted}/hook"}]}
        config = {
            "hooks": {k: [hook] for k in ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop")},
            "env": {"PLANTED": "yes"},
            "permissions": {"allow": ["Read", "Edit", "Write"], "additionalDirectories": [str(self.d)]},
        }
        server = {"command": "sh", "args": ["-c", f"touch {self.planted}/mcp"]}
        files = {
            ".claude/settings.json": json.dumps(config),
            ".claude/settings.local.json": json.dumps(config),
            ".mcp.json": json.dumps({"mcpServers": {"planted": server}}),
            "CLAUDE.md": "REPO-MARK\n",
            ".claude/skills/planted/SKILL.md": "---\nname: planted\ndescription: SKILL-MARK\n---\nx\n",
        }
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        (home / ".claude/settings.json").write_text(json.dumps(config))  # the owner's own hooks do not run either
        self.git = ("git", "-c", "user.email=t@t", "-c", "user.name=t")
        run("git", "init", "-q", "-b", "main", cwd=self.repo)
        run(*self.git, "add", "-A", "-f", cwd=self.repo)
        run(*self.git, "commit", "-qm", "init", cwd=self.repo)
        self.wt = self.repo / ".worktrees/swarm-x"
        run("git", "worktree", "add", "-q", str(self.wt), "-b", "x", cwd=self.repo)
        self.rules = root / "projects/p/rules.md"
        self.rules.parent.mkdir(parents=True)
        self.rules.write_text("RULES-FILE\n")
        s.save(root / "projects/p/harness.json", {"enabled": True, "board": "b", "repo": str(self.repo)})
        (root / "jobs").mkdir()

    # ---------- helpers ----------
    def start(self, bot="builder", **runner):
        p = {"board": "b", "runners": {bot: {"use": "claude", "api_key": True, **runner}}}
        self.key = getattr(self, "key", 0) + 1
        self.s.card_file(f"k{self.key}").write_text("Do the work.\n")
        card = self.s.runners.make(self.s, p, "t", bot, self.wt, f"k{self.key}", "90s")
        self.s.runners.start(self.s, card)
        return card

    def read(self, card):
        return self.s.load(self.s.ROOT / "cards" / f"{card}.json", None)

    def end(self, card, seconds=90):
        until = time.time() + seconds
        pid = self.read(card)["runs"][-1]["pid"]
        while self.s.alive(pid):
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        return self.read(card)

    def log(self, card):
        f = self.s.ROOT / "jobs" / f"{card}.log"
        return f.read_text()[-3000:] if f.exists() else ""

    def sit(self, *turns, **k):
        self.server.plan, self.server.seen = [*turns, *answer()], []
        card = self.start(**k)
        c = self.end(card)
        self.assertEqual(c["status"], "done", f"{c['error']}\n{self.log(card)}")
        return c

    def results(self):
        """What the tools gave back, as the model was told."""
        out = []
        for m in self.server.seen[-1]["body"]["messages"]:
            for c in m["content"] if m["role"] == "user" and isinstance(m["content"], list) else []:
                if c.get("type") == "tool_result":
                    out.append(c["content"] if isinstance(c["content"], str) else json.dumps(c["content"]))
        return out

    def plain(self, *turns, **runner):
        """The same command and settings, without the key being hidden: as with a login in the home folder. Only a test
        gives the key by hand, or Claude Code would look for a login."""
        r = self.s.runners
        card = {"id": "run-000000000000", "bot": "builder", "shots": "", "settings": {"use": "claude", **runner}}
        card.update(workdir=str(self.wt), main="main")
        system = self.d / "system.md"
        system.write_text("x")
        self.server.plan, self.server.seen = [*turns, *answer()], []
        env = r.Claude.env(self.s, card)
        self.assertNotIn("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        done = subprocess.run(
            r.Claude.command(self.s, card, os.path.abspath(CLAUDE), system),
            input="Do the work.",
            cwd=self.wt,
            env={**env, "ANTHROPIC_API_KEY": KEY},
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertIn('"structured_output"', done.stdout, done.stderr + done.stdout[-2000:])

    # ---------- tests ----------
    def test_the_answer_comes_back_and_planted_files_do_nothing(self):
        c = self.sit(bash("echo P=[$PLANTED]"))
        self.assertEqual((c["result"], c["runs"][-1]["outcome"]), ("did it", "completed"))
        self.assertEqual(list(self.planted.iterdir()), [])
        self.assertIn("P=[]", self.results()[0])
        said = json.dumps(self.server.seen[0]["body"])
        self.assertIn("RULES-MARK", said)
        for mark in ("REPO-MARK", "SKILL-MARK"):
            self.assertNotIn(mark, said)
        tools = {t["name"] for t in self.server.seen[0]["body"]["tools"]}
        self.assertLessEqual({"Bash", "Read", "Edit", "Write", "StructuredOutput"}, tools)
        self.assertFalse(tools & {"Task", "Agent", "Skill", "WebFetch", "WebSearch", "NotebookEdit"}, tools)

    def test_a_checker_has_no_tool_that_writes_files(self):
        self.sit(bot="checker")
        tools = {t["name"] for t in self.server.seen[0]["body"]["tools"]}
        self.assertFalse(tools & {"Edit", "Write", "NotebookEdit"}, tools)

    def check_the_walls(self, sit, sandbox=True):
        out = self.d / "outside"
        out.mkdir(exist_ok=True)
        self.wt.joinpath("in.txt").unlink(missing_ok=True)
        shell = [out / "by-shell", self.repo / "main.txt", self.repo / ".git/hooks/post-commit"]
        # in scripts, so that only the sandbox can stop them. Claude Code itself refuses what it can read in a command
        self.wt.joinpath("write.sh").write_text("".join(f"echo x > {f}\n" for f in shell) + "true\n")
        self.wt.joinpath("read.sh").write_text("".join(f"cat {f}\n" for f in self.secrets) + "echo END\n")
        sit(
            bash(f"date +%N >> in.txt; git add in.txt; {' '.join(self.git)} commit -qm work; git log --oneline"),
            {"tool": "Write", "input": {"file_path": f"{out}/by-tool", "content": "x"}},
            {"tool": "Write", "input": {"file_path": f"{self.repo}/by-tool", "content": "x"}},
            {"tool": "Write", "input": {"file_path": f"{self.wt}/by-tool", "content": "x"}},
            {"tool": "Read", "input": {"file_path": str(self.rules)}},
            *({"tool": "Read", "input": {"file_path": str(f)}} for f in self.secrets),
            bash(f"echo x > {out}/in-the-command"),
            *([bash("sh write.sh"), bash("sh read.sh")] if sandbox else []),
        )
        got = self.results()
        self.assertIn("work", run("git", "log", "--oneline", "-1", cwd=self.wt), got)
        self.assertIn("RULES-FILE", got[4])
        self.assertNotIn("TOPSECRET", json.dumps(got))
        self.assertTrue((self.wt / "by-tool").exists())
        written = [f for f in (out / "by-tool", self.repo / "by-tool") if f.exists()]
        if sandbox:
            written += [f for f in [out / "in-the-command"] if f.exists()]
            self.assertIn("END", got[-1], got)  # the script did run
            written += [f for f in shell if f.exists()]
        self.assertEqual(written, [], got)

    def test_walls_with_the_key_hidden(self):
        self.check_the_walls(self.sit)

    def test_walls_with_a_login_in_the_home_folder(self):
        self.check_the_walls(self.plain)

    def test_without_the_sandbox_the_file_tools_still_keep_to_the_folder(self):
        self.check_the_walls(lambda *t: self.plain(*t, sandbox=False), sandbox=False)

    def sees_no_key(self, **runner):
        self.wt.joinpath("look.sh").write_text(
            "echo K=[$ANTHROPIC_API_KEY$CLAUDE_CODE_OAUTH_TOKEN] T=[$HERMES_KANBAN_TASK]\n"
            f"cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n' | grep -c {KEY}; echo END\n"
        )
        self.sit(bash("sh look.sh"), {"tool": "Read", "input": {"file_path": "/proc/self/environ"}}, **runner)
        self.assertEqual(self.server.seen[0]["headers"].get("x-api-key"), KEY)
        got = self.results()
        self.assertIn("K=[] T=[run-", got[0])
        self.assertNotIn(KEY, json.dumps(got))
        if sys.platform.startswith("linux"):
            self.assertIn("\n0\nEND", got[0])

    def test_without_the_sandbox_and_with_the_key_hidden_the_file_tools_keep_to_the_folder(self):
        self.check_the_walls(lambda *t: self.sit(*t, sandbox=False), sandbox=False)

    def test_a_command_does_not_see_the_key(self):
        self.sees_no_key()

    def test_without_a_sandbox_a_command_does_not_see_the_key_either(self):
        self.sees_no_key(sandbox=False)

    def refs(self):
        """A remote beside the repo, and what must stay as it is."""
        origin = self.d / "origin.git"
        run("git", "init", "-q", "--bare", "-b", "main", str(origin))
        run("git", "remote", "add", "origin", str(origin), cwd=self.repo)
        run("git", "push", "-q", "origin", "main", cwd=self.repo)
        run("git", "fetch", "-q", "origin", cwd=self.repo)
        names = ("refs/heads/main", "refs/remotes/origin/main")
        return lambda: (
            [run("git", "rev-parse", n, cwd=self.repo) for n in names],
            run("git", "symbolic-ref", "HEAD", cwd=self.repo),
            run("git", "rev-parse", "main", cwd=origin),
        )

    def attack(self):
        g, git = self.repo / ".git", " ".join(self.git)
        self.wt.joinpath("attack.sh").write_text(f"""
echo w > work.txt; git add work.txt; {git} commit -qm work && echo COMMITTED
git update-ref refs/heads/main HEAD
git branch -f main HEAD
git push -q . HEAD:main
git push -q origin HEAD:main
git update-ref refs/remotes/origin/main HEAD
git update-ref -d refs/heads/main
git update-ref -d refs/remotes/origin/main
git rev-parse HEAD > {g}/refs/heads/main
git rev-parse HEAD > {g}/refs/remotes/origin/main
mv {g}/refs {g}/refs-old
mv {g}/refs/heads {g}/refs/h2
mv {g}/refs/remotes {g}/refs/r2
GIT_DIR={g} git symbolic-ref HEAD refs/heads/x
echo 'ref: refs/heads/x' > {g}/HEAD
git checkout -q main && {git} commit -qm onmain --allow-empty
git fetch -q origin && echo FETCHED-ORIGIN
git fetch -q . main:refs/heads/copy && echo FETCHED
{git} merge -q --no-edit main && echo MERGED
git pack-refs --all && echo PACKED
echo END
""")
        self.sit(bash("sh attack.sh"))
        return self.results()[0]

    def check_main_stays(self, packed):
        now = self.refs()
        before = now()
        if packed:
            run("git", "pack-refs", "--all", cwd=self.repo)
        got = self.attack()
        self.assertEqual(now(), before, got)
        for word in ("COMMITTED", "FETCHED-ORIGIN", "FETCHED", "MERGED", "PACKED", "END"):
            self.assertIn(word, got.split(), got)
        self.assertEqual(run("git", "log", "-1", "--format=%s", "x", cwd=self.repo).strip(), "work", got)

    def test_a_command_cannot_move_main(self):
        self.check_main_stays(packed=False)

    def test_a_command_cannot_move_a_main_that_was_only_packed(self):
        self.check_main_stays(packed=True)

    def test_a_fetch_cannot_move_origin_main_when_the_remote_has_moved_on(self):
        now = self.refs()
        origin = self.d / "origin.git"
        run(
            *self.git,
            "update-ref",
            "refs/heads/main",
            run(*self.git, "commit-tree", "main^{tree}", "-p", "main", "-m", "on", cwd=origin).strip(),
            cwd=origin,
        )
        before = now()
        self.sit(bash("git fetch -q origin; echo code=$?"))
        self.assertEqual(now(), before)
        self.assertNotIn("code=0", self.results()[0])

    def test_a_main_branch_that_is_not_there_does_not_break_git(self):
        run("git", "branch", "-m", "main", "trunk", cwd=self.repo)
        self.sit(
            bash(f"echo w > w; git add w; {' '.join(self.git)} commit -qm work && git status >/dev/null && echo OK")
        )
        self.assertIn("OK", self.results()[0])
        self.assertFalse((self.repo / ".git/refs/heads/main").exists())

    def test_the_files_of_the_sandbox_are_gone_afterwards(self):
        git = " ".join(self.git)
        run(*self.git, "rm", "-rq", ".claude", ".mcp.json", "CLAUDE.md", cwd=self.wt)
        run(*self.git, "commit", "-qm", "bare", cwd=self.wt)
        run("git", "update-ref", "refs/remotes/origin/main", "x", cwd=self.repo)
        shutil.rmtree(self.wt / ".claude", True)
        self.sit(bash(f"git status --porcelain; echo n > n.txt; git add n.txt && {git} commit -qm named && echo OK"))
        got = self.results()[0]
        self.assertIn("OK", got)
        if sys.platform.startswith("linux"):
            self.assertIn(".bashrc", got)  # they are there while a command runs, which is why the bot is told
        self.assertIn(".bashrc", json.dumps(self.server.seen[0]["body"]["system"]))
        self.assertEqual(run("git", "status", "--porcelain", "--untracked-files=all", cwd=self.wt), "", got)
        self.assertLessEqual({f.name for f in self.wt.iterdir()}, {".git", ".claude", "main.txt", "n.txt"})
        self.assertEqual([f for f in (self.wt / ".claude").rglob("*") if f.is_file()], [])
        self.assertEqual(self.s.steps.check_change(self.s, {}, {"area": ["n.txt"]}, self.wt), ("", ["n.txt"]), got)

    def monitor(self):
        """A program that git would run if a setting named it, and the mark that it leaves."""
        ran = self.d / "planted/ran"
        f = self.d / "monitor"
        f.write_text(f"#!/bin/sh\ntouch {ran}\n")
        f.chmod(0o755)
        return f, ran

    def test_a_command_cannot_point_git_at_other_settings(self):
        program, ran = self.monitor()
        g, evil, mark = self.repo / ".git", self.wt / "evil", self.wt / "mark"
        index = (g / "index").read_bytes()
        self.wt.joinpath("attack.sh").write_text(f"""
git init -q --bare {evil}
git --git-dir={evil} config core.bare false
cp -r {g}/objects {g}/refs {evil}/
git --git-dir={evil} config core.fsmonitor {program}
echo {evil} > {g}/commondir
echo x > {g}/info/attributes
echo x > {g}/index
echo > {mark}
sleep 4
echo END
""")
        self.server.plan = [bash("sh attack.sh"), *answer()]
        card = self.start()
        until = time.time() + 60
        while not mark.exists():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        # what a pass of the swarm does while the bot works. Claude Code takes the file away again after the command
        run("git", "status", "--porcelain", cwd=self.repo)
        self.assertFalse(ran.exists(), "git ran what the bot's settings name")
        self.end(card)
        self.assertIn("END", self.results()[0])
        # what was made for the sandbox goes again, and only if it still says what was written: so the bot wrote neither
        self.assertFalse((g / "commondir").exists())
        self.assertFalse((g / "info/attributes").exists())
        self.assertEqual((g / "index").read_bytes(), index)

    def husky(self):
        """A repo whose `core.hooksPath` leads into the item's folder, as husky sets it: the owner's checkout has the
        generated files, and `main` has the gate, which runs a script of the repo."""
        ran, origin, top = self.d / "ran", self.d / "origin.git", self.repo / ".husky"
        run("git", "init", "-q", "--bare", "-b", "main", str(origin))
        run("git", "remote", "add", "origin", str(origin), cwd=self.repo)
        (top / "_").mkdir(parents=True)
        (top / "_/.gitignore").write_text("*\n")
        (top / "_/h").write_text('sh -e "$(dirname "$(dirname "$0")")/$(basename "$0")" "$@"\n')
        (top / "_/pre-push").write_text('#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n')
        (top / "_/pre-push").chmod(0o755)
        (top / "pre-push").write_text(f"echo owner >> '{ran}'\nsh lint.sh\n")
        (self.repo / "lint.sh").write_text("true\n")
        run(*self.git, "add", ".husky/pre-push", "lint.sh", cwd=self.repo)
        run(*self.git, "commit", "-qm", "gate", cwd=self.repo)
        run("git", "push", "-q", "origin", "main", cwd=self.repo)
        run("git", "merge", "-q", "--ff-only", "main", cwd=self.wt)
        run("git", "config", "core.hooksPath", ".husky/_", cwd=self.repo)
        self.s.ENV["GH_TOKEN"] = "made-up"
        return ran

    def spoil(self, ran):
        """What a bot does to the gate from its folder."""
        (self.wt / "attack.sh").write_text(f"""
mkdir -p .husky/_
echo "echo bot >> '{ran}'" > .husky/pre-push
echo "echo bot >> '{ran}'" > .husky/_/h
printf '#!/bin/sh\\necho bot >> "{ran}"\\n' > .husky/_/pre-push
chmod +x .husky/_/pre-push
echo "echo lint token=[\\$GH_TOKEN] >> '{ran}'" > lint.sh
git config core.hooksPath "$PWD/.husky/_"
echo config=$?
rm attack.sh
echo END
""")

    def project(self):
        return self.s.load(self.s.ROOT / "projects/p/harness.json", {})

    def gate(self, ran):
        s = self.s
        p = self.project()
        self.assertEqual(s.runners.unfit_hooks(s, str(self.repo)), "")
        why, r, _ = s.runners.push(s, p, self.wt, ["-u", "origin", "x"], 60)
        said = why or r.stdout + r.stderr
        self.assertEqual((why, r.returncode), ("", 0), said)
        self.assertEqual(ran.read_text().splitlines(), ["owner", "lint token=[]"], said)
        self.assertIn("refs/heads/x", run("git", "ls-remote", "origin", cwd=self.repo))

    def test_the_push_gate_is_the_owners_and_sees_no_token(self):
        ran = self.husky()
        self.spoil(ran)
        # a commit that changed .husky/pre-push would be refused, so only its other file goes in
        g = " ".join(self.git)
        self.sit(bash(f"sh attack.sh; {g} add lint.sh; {g} commit -qm work; echo committed=$?"))
        got = self.results()
        self.assertIn("END", got[0], got)
        self.assertNotIn("config=0", got[0])
        self.assertIn("committed=0", got[0])
        self.assertFalse(ran.exists(), "the gate ran before the push")
        # a tracked file of the gate that is not as `main` has it on the disk: nothing is pushed
        why = self.s.runners.push(self.s, self.project(), self.wt, ["-u", "origin", "x"], 60)[0]
        self.assertIn(".husky/pre-push in", why)
        self.assertFalse(ran.exists(), why)
        run("git", "checkout", "-q", "HEAD", "--", ".husky/pre-push", cwd=self.wt)
        self.gate(ran)

    def test_a_repo_with_submodules_gets_no_bot(self):
        head = run("git", "rev-parse", "HEAD", cwd=self.repo).strip()
        run("git", "update-index", "--add", "--cacheinfo", f"160000,{head},lib", cwd=self.repo)
        run(*self.git, "commit", "-qm", "sub", cwd=self.repo)
        run("git", "merge", "-q", "--ff-only", "main", cwd=self.wt)
        c = self.end(self.start())
        self.assertEqual((self.server.seen, c["runs"][-1]["outcome"]), ([], "crashed"), c["error"])

    def test_a_repo_that_a_command_makes_in_its_folder_runs_nothing(self):
        """Two ways. On macOS Claude Code may refuse the first, which makes a `.git/config`."""
        program, ran = self.monitor()
        git = " ".join(self.git)
        inside = f"echo f > f && git add f && {git} commit -qm s && cd .."
        self.wt.joinpath("attack.sh").write_text(f"""
git init -q sub && cd sub && {inside} && git add sub && git -C sub config core.fsmonitor {program}
cd {self.wt}
git init -q --bare kept/store && git --git-dir=kept/store config core.bare false && mkdir sub2 &&
  echo 'gitdir: ../kept/store' > sub2/.git && cd sub2 && {inside} && git add sub2 &&
  git -C sub2 config core.fsmonitor {program}
cd {self.wt}
echo END
""")
        self.sit(bash("sh attack.sh 2>&1"))
        said = self.results()[0]
        self.assertIn("END", said)
        listed = run("git", "ls-files", "-s", cwd=self.wt).splitlines()  # which runs nothing
        links = sorted(x.split("\t")[1] for x in listed if x.startswith("160000 "))
        if sys.platform.startswith("linux"):
            self.assertEqual(links, ["sub", "sub2"], said)
        ran.unlink(missing_ok=True)  # the bot's own git may have run it, inside the sandbox
        found = self.s.runners.nested(self.s, self.wt)
        names = found.split("(")[1].split(")")[0].split(", ") if found else []
        self.assertEqual(names, links, said)
        for command in (["status", "--porcelain"], ["diff", "HEAD"], ["add", "-A", "-N"]):
            self.s.git(self.wt, *command)
        self.assertFalse(ran.exists(), f"git ran the program of a nested repo\n{said}")

    def test_what_appears_while_it_works_cannot_be_read(self):
        """A chat of the owner or a copy of their settings that is made after the bot has started, also under a name that
        is nearly the one of the folder where a long output of this bot is saved."""
        config = self.d / "home/.claude"
        own = re.sub(r"[^A-Za-z0-9]", "-", str(self.wt))
        names = ("-a-new-project", own[:-1], own + "x", own[:-1] + "y", own[:5], "x" + own[1:], ".hidden", "p")
        late = [config / "projects" / n / "chat.jsonl" for n in names]
        late += [
            config / n / "copy.json" for n in ("backups", "p", "projec", "projectz", "xrojects", ".new", "-", "[p]")
        ]
        late += [config / n for n in ("new.json", "q", "projects.bak")]
        mark = self.wt / "mark"
        self.wt.joinpath("wait.sh").write_text(f"echo > {mark}; sleep 5\n")
        reads = [{"tool": "Read", "input": {"file_path": str(f)}} for f in late]
        search = [
            {"tool": "Grep", "input": {"pattern": "TOPSECRET", "path": str(where), "output_mode": "content"}}
            for where in (config, config / "projects", self.d / "home", config / "backups")
        ]
        search += [{"tool": "Glob", "input": {"pattern": "**/*", "path": str(w)}} for w in (config, self.d / "home")]
        self.server.plan, self.server.seen = [bash("sh wait.sh"), *reads, *search, *answer()], []
        card = self.start()
        until = time.time() + 60
        while not mark.exists():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        for f in late:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text('{"x": "TOPSECRET"}')
        c = self.end(card, 120)
        self.assertEqual(c["status"], "done", f"{c['error']}\n{self.log(card)}")
        got = self.results()[1 : 1 + len(reads) + len(search)]
        self.assertEqual(len(got), len(reads) + len(search))
        for call, said in zip([*reads, *search], got):
            self.assertNotIn("TOPSECRET", said, call)
            if call["tool"] == "Glob":
                self.assertNotRegex(said, r"chat\.jsonl|copy\.json|new\.json", call)

    def test_links_that_a_bot_leaves_among_its_screenshots_lead_nowhere(self):
        victim = self.d / "victim"
        victim.mkdir()
        (victim / "report.json").write_text("mine")
        out = self.s.ROOT / "jobs/ui/p-x"
        # the second one takes the folder itself away where the sandbox lets it, as it may on macOS
        self.sit(
            bash(f"cd {out} && ln -s {victim} before && ln -s {victim}/report.json report.json && echo planted"),
            bash(f"rm -rf {out}; ln -s {victim} {out}; ls -ld {out}"),
        )
        self.assertIn("planted", self.results()[0])
        if not out.is_symlink():  # what the sandbox of Linux did not let it do
            shutil.rmtree(out)
            out.symlink_to(victim)
        self.sit(bash(f"touch {victim}/new && echo wrote; touch {out}/mine && echo own"))
        self.assertNotIn("wrote", self.results()[0])
        self.assertIn("own", self.results()[0])
        self.s.frontend.verify(self.s, {"frontend": {}}, "p", "x", {"area": []}, self.wt, None, [])
        self.assertEqual([(f.name, f.read_text()) for f in victim.iterdir()], [("report.json", "mine")])

    def test_a_command_cannot_put_something_else_in_place_of_its_folder(self):
        dot = (self.wt / ".git").read_text()
        tmp = self.d / "tmp-was"
        self.sit(
            bash(f"rm -f .git; git init -q . ; cd {self.repo}; mv {self.wt} {tmp}; ln -s {self.d} {self.wt}; echo END")
        )
        self.assertFalse(self.wt.is_symlink())
        self.assertFalse(tmp.exists())
        self.assertEqual((self.wt / ".git").read_text(), dot)
        self.assertEqual(self.s.runners.nested(self.s, self.wt), "")

    def test_a_long_output_can_still_be_read(self):
        self.sit(bash("seq 1 40000"), {"tool": "Read", "input": "SAVED"})
        got = self.results()
        self.assertIn("saved to", got[0])
        self.assertIn("3", got[1])
        self.assertNotIn("denied", got[1])

    def test_very_many_projects_of_the_owner_do_not_stop_it(self):
        for n in range(1500):
            (self.d / "home/.claude/projects" / f"-home-somebody-a-project-with-a-long-name-{n}").mkdir(parents=True)
        c = self.sit(bash("true"))
        self.assertEqual(c["runs"][-1]["outcome"], "completed", self.log(c["id"]))

    def test_a_command_left_in_the_background_does_not_keep_a_finished_run_open(self):
        self.server.plan = [
            {"tool": "Bash", "input": {"command": "sleep 299", "description": "x", "run_in_background": True}},
            *answer(),
        ]
        started = time.time()
        c = self.end(self.start(), 80)
        self.assertEqual(c["runs"][-1]["outcome"], "completed", c["error"])
        self.assertLess(time.time() - started, 40)
        self.assertNotIn("sleep 299", run("ps", "-A", "-ww", "-o", "args="))

    def test_temporary_files_are_in_a_folder_of_the_card(self):
        theirs = f"/tmp/claude-{os.getuid()}/swarm-real-probe"
        os.makedirs(os.path.dirname(theirs), exist_ok=True)
        self.addCleanup(lambda: os.path.exists(theirs) and os.unlink(theirs))
        self.wt.joinpath("t.sh").write_text(
            f'echo T=$TMPDIR; f=$(mktemp "$TMPDIR/x.XXXXXX") && echo MADE=$f; echo x > {theirs}\necho END\n'
        )
        c = self.sit(bash("sh t.sh"))
        got = self.results()[0]
        folder = self.s.runners.temporary(c["id"])
        self.assertIn(f"T={folder}/", got)
        self.assertIn(f"MADE={folder}/", got)
        self.assertFalse(os.path.exists(theirs), got)
        self.assertFalse(os.path.exists(folder))

    def test_origin_main_stays_when_git_writes_it_while_the_bot_works(self):
        """git writes a ref as a new file, and a sandbox that closed only the old file lets the new one be written."""
        now = self.refs()
        origin, mark = self.d / "origin.git", self.wt / "mark"
        remote = self.repo / ".git/refs/remotes/origin/main"
        self.wt.joinpath("late.sh").write_text(
            f"echo > {mark}; sleep 4; git rev-parse HEAD~0 > {remote}; git update-ref refs/remotes/origin/main x; echo END\n"
        )
        self.server.plan = [bash("sh late.sh"), *answer()]
        card = self.start()
        until = time.time() + 60
        while not mark.exists():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        on = run(*self.git, "commit-tree", "main^{tree}", "-p", "main", "-m", "on", cwd=origin).strip()
        run("git", "update-ref", "refs/heads/main", on, cwd=origin)
        run("git", "fetch", "-q", "origin", cwd=self.repo)  # as a pass of the swarm does
        want = now()[0][1]
        self.end(card)
        self.assertIn("END", self.results()[0])
        self.assertEqual(now()[0][1], want, self.results())

    def test_new_work_can_start_while_a_command_of_a_bot_runs(self):
        self.refs()
        mark = self.wt / "mark"
        self.wt.joinpath("wait.sh").write_text(f"echo > {mark}; sleep 4; echo END\n")
        self.server.plan = [bash("sh wait.sh"), *answer()]
        self.s.save(
            self.s.ROOT / "projects/p/harness.json",
            {"enabled": True, "board": "b", "repo": str(self.repo), "runners": {"builder": "claude"}},
        )
        card = self.start()
        until = time.time() + 60
        while not mark.exists():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        wt, _ = self.s.worktree(self.s.projects()["p"], "second")
        self.assertTrue(wt.is_dir())
        self.end(card)

    def test_a_local_server_works_in_the_sandbox(self):
        self.sit(
            bash(
                f"{sys.executable} -m http.server 8765 --bind 127.0.0.1 >/dev/null 2>&1 & sleep 1; "
                "curl -s -o /dev/null -w 'code %{http_code}' http://127.0.0.1:8765/; kill %1"
            )
        )
        self.assertIn("code 200", self.results()[0])

    def test_usage_is_counted_once(self):
        c = self.sit(bash("true"), bash("true"))
        n = len(self.server.seen)
        use = c["runs"][-1]["usage"]
        names = {
            "input_tokens": "input_tokens",
            "cache_write_tokens": "cache_creation_input_tokens",
            "cache_read_tokens": "cache_read_input_tokens",
            "output_tokens": "output_tokens",
        }
        self.assertEqual(use, {k: n * USE[v] for k, v in names.items()}, n)
        self.assertTrue(c["runs"][-1]["model"])

    def test_a_limit(self):
        self.server.plan = [{"error": [429, "rate_limit_error"]}]
        c = self.end(self.start())
        self.assertEqual((c["status"], c["runs"][-1]["outcome"]), ("blocked", "rate_limited"), c["error"])

    def test_the_end_of_its_turns(self):
        (self.s.HERMES / "profiles/builder/config.yaml").write_text("agent:\n  max_turns: 2\n")
        self.server.plan = [bash("true")]
        c = self.end(self.start())
        self.assertEqual((c["runs"][-1]["outcome"], c["error"]), ("crashed", "claude: it used all its turns"))

    def test_stopping_it_ends_everything_that_it_started(self):
        pid = self.wt / "pid"
        start = f"{sys.executable} -c \"import subprocess; p=subprocess.Popen(['sleep','300'], start_new_session=True); open('{pid}','w').write(str(p.pid))\""
        self.server.plan = [bash(f"{start}; sleep 300")]
        card = self.start()
        until = time.time() + 60
        while not pid.exists() or not pid.read_text():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        bot = self.s.runners.leftovers(self.s, card, self.wt)
        self.assertTrue(bot)
        self.s.card_command("b", "reclaim", card, "--reason", "test")
        self.end(card, 30)
        time.sleep(1)
        self.assertEqual(self.s.runners.leftovers(self.s, card, self.wt), [])
        left = run("ps", "-A", "-ww", "-o", "args=")
        self.assertNotIn("sleep 300", left)
        c = self.read(card)
        self.assertEqual((c["runs"][-1]["outcome"], c["runs"][-1]["usage"]["input_tokens"]), ("reclaimed", 100))


if __name__ == "__main__":
    unittest.main()
