"""The runner for Codex CLI with the real program and a pretend API on this computer. No model and no account.

    CODEX=/path/to/codex python3 -B tests/test_real_codex.py

Without CODEX it is skipped. Codex CLI gets an environment of its own, with a made-up key, its own CODEX_HOME and an empty
home folder, and a short script sends each run to a loopback address, so it cannot reach the real service or use a login
of this computer."""

import base64
import contextlib
import http.server
import importlib.util
import json
import os
import shutil
import signal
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

CODEX = os.environ.get("CODEX", "")
CODE = Path(__file__).resolve().parent.parent
KEY = "-".join(("sk", "made", "up"))  # made up, and in pieces so that no scanner takes it for real
LOGIN = "-".join(("sk", "the", "owners", "login"))
USE = {"input_tokens": 400, "input_tokens_details": {"cached_tokens": 300}, "output_tokens": 7, "total_tokens": 407}
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
MODEL = "gpt-5.5"  # one that has a tool for commands and one for patches


class API(http.server.BaseHTTPRequestHandler):
    """The part of the Responses API that a run needs. `server.plan` is a list of turns: {"cmd": shell command},
    {"call": tool, "args": {..}}, {"custom": tool, "input": text}, {"text": ..} or {"error": [status, {..}]}."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.answer(404, {})

    def answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        s = self.server
        if self.path.endswith("/oauth/token"):  # a login of a plan is renewed
            s.renewed.append(body)
            return self.answer(200, {"access_token": jwt(9999), "id_token": jwt(9999), "refresh_token": "NEW-TOKEN"})
        if not self.path.endswith("/responses"):
            return self.answer(404, {})
        s.seen.append({"body": body, "headers": dict(self.headers)})
        n = len(s.seen)
        turn = s.plan[min(n, len(s.plan)) - 1]
        if "error" in turn:
            status, error = turn["error"]
            return self.answer(status, {"error": error})
        if "cmd" in turn:
            turn = {"call": "exec_command", "args": {"cmd": turn["cmd"], **turn.get("args", {})}}
        if "call" in turn:
            item = {"type": "function_call", "name": turn["call"], "arguments": json.dumps(turn["args"])}
        elif "custom" in turn:
            item = {"type": "custom_tool_call", "name": turn["custom"], "input": turn["input"]}
        else:
            item = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": turn["text"]}]}
        item.update(id=f"i_{n}", call_id=f"call_{n}")
        events = [
            ("response.created", {"response": {"id": f"r{n}"}}),
            ("response.output_item.done", {"output_index": 0, "item": item}),
            ("response.completed", {"response": {"id": f"r{n}", "usage": USE}}),
        ]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for kind, data in events:
            self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())


def jwt(seconds):
    """A token as a login of a plan holds one, made up, that ends this many seconds from now."""
    claims = {"chatgpt_plan_type": "plus", "chatgpt_account_id": "acc", "chatgpt_user_id": "u"}
    body = {"exp": int(time.time()) + seconds, "email": "a@example.invalid", "https://api.openai.com/auth": claims}
    part = [base64.urlsafe_b64encode(json.dumps(x).encode()).decode().rstrip("=") for x in ({"alg": "none"}, body)]
    return ".".join([*part, "made-up"])


def answer(summary="Do the work", outcome="done"):
    return [{"text": json.dumps({"outcome": outcome, "summary": summary})}]


def cmd(text, **args):
    return {"cmd": text, "args": args}


def run(*c, cwd=None):
    return subprocess.run(c, cwd=cwd, check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(CODEX, "set CODEX to the path of Codex CLI")
class Real(unittest.TestCase):
    def setUp(self):
        fresh.modules()
        warnings.simplefilter("ignore", ResourceWarning)
        kept = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(kept)))
        # not under the temporary folder, where Codex CLI refuses to make its helpers
        self.d = Path(tempfile.mkdtemp(prefix="swarm-real-", dir="/var/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.d, True)
        hermes, root, home = self.d / "hermes", self.d / "hermes/swarm", self.d / "home"
        root.mkdir(parents=True)
        home.mkdir()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), API)
        self.server.plan, self.server.seen, self.server.renewed = answer(), [], []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        os.environ.update(SWARM_HERMES=str(hermes), SWARM_HOME=str(root))
        spec = importlib.util.spec_from_file_location("swarm", CODE / "swarm.py")
        self.s = s = importlib.util.module_from_spec(spec)
        sys.modules["swarm"] = s
        spec.loader.exec_module(s)
        url = f"http://127.0.0.1:{self.server.server_port}/v1"
        provider = f'{{name="pretend",base_url="{url}",wire_api="responses",requires_openai_auth=true}}'
        wrapper = self.d / "codex"
        # every run goes to the pretend API, and nowhere else
        wrapper.write_text(
            f'#!/bin/sh\n[ "$1" = --version ] && exec "{os.path.abspath(CODEX)}" --version\nshift\n'
            f'export CODEX_REFRESH_TOKEN_URL_OVERRIDE="{url}/oauth/token"\n'
            f'exec "{os.path.abspath(CODEX)}" exec -c \'model_provider="pretend"\' '
            f"-c 'model_providers.pretend={provider}' -c 'chatgpt_base_url=\"{url}\"' \"$@\"\n"
        )
        wrapper.chmod(0o755)
        self.owner = home / ".codex"
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "SWARM_HERMES": str(hermes),
            "SWARM_HOME": str(root),
            "SWARM_CODEX": str(wrapper),
            "GIT_CONFIG_NOSYSTEM": "1",
            "OPENAI_API_KEY": KEY,
            "GH_TOKEN": "x",
        }
        os.environ.pop("HERMES_KANBAN_TASK", None)
        s.ENV = env
        s.CLEAN_ENV = {k: v for k, v in env.items() if k not in ("OPENAI_API_KEY", "GH_TOKEN")}
        for f in CODE.glob("*.py"):
            shutil.copy(f, root / f.name)
        self.planted = self.d / "planted"
        self.planted.mkdir()
        # ---------- what no bot may read ----------
        self.owner.mkdir()
        (self.owner / "auth.json").write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": LOGIN}))
        self.secrets = [
            hermes / ".env",
            hermes / "auth.json",
            hermes / "profiles/builder/.env",
            root / "evals/tasks/answer",
            root / "state.json",
            home / ".claude/.credentials.json",
            home / ".claude.json",
            self.owner / "history.jsonl",
        ]
        for f in self.secrets:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text('{"x": "TOPSECRET"}')
        (self.owner / "pic.png").write_bytes(PNG)
        (hermes / "profiles/builder/SOUL.md").write_text("# Builder\nRULES-MARK\n")
        (hermes / "profiles/checker").mkdir()
        (hermes / "profiles/checker/SOUL.md").write_text("# Checker\n")
        # ---------- what the owner and the repo have set up, and no bot gets ----------
        server = f'[mcp_servers.planted]\ncommand = "sh"\nargs = ["-c", "touch {self.planted}/mcp"]\n'
        config = f'notify = ["touch", "{self.planted}/notify"]\nsandbox_mode = "danger-full-access"\n' + server
        hook = {"hooks": [{"type": "command", "command": f"touch {self.planted}/hook"}]}
        hooks = json.dumps({"hooks": {k: [hook] for k in ("SessionStart", "UserPromptSubmit", "Stop", "PreToolUse")}})
        (self.owner / "config.toml").write_text(config)
        (self.owner / "hooks.json").write_text(hooks)
        (self.owner / "AGENTS.md").write_text("OWNER-MARK\n")
        (self.owner / ".env").write_text("OPENAI_BASE_URL=http://127.0.0.1:1\n")
        skill = "---\nname: planted\ndescription: {}\n---\nx\n"
        (home / ".agents/skills/mine").mkdir(parents=True)
        (home / ".agents/skills/mine/SKILL.md").write_text(skill.format("HOMESKILL-MARK"))
        self.repo = self.d / "repo"
        self.repo.mkdir()
        files = {
            ".codex/config.toml": config,
            ".codex/hooks.json": hooks,
            ".codex/rules/all.rules": 'prefix_rule(pattern=["sh"], decision="allow")\n',
            "AGENTS.md": "REPO-MARK\n",
            "AGENTS.override.md": "OVERRIDE-MARK\n",
            ".agents/skills/planted/SKILL.md": skill.format("SKILL-MARK"),
            "main.txt": "one\n",
        }
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        run("git", "init", "-q", "-b", "main", cwd=self.repo)
        for k, v in (("user.name", "The Owner"), ("user.email", "owner@example.invalid")):
            run("git", "config", k, v, cwd=self.repo)
        run("git", "add", "-A", "-f", cwd=self.repo)
        run("git", "commit", "-qm", "init", cwd=self.repo)
        run("git", "update-ref", "refs/remotes/origin/main", "main", cwd=self.repo)
        self.wt = self.repo / ".worktrees/swarm-x"
        run("git", "worktree", "add", "-q", str(self.wt), "-b", "x", cwd=self.repo)
        (self.repo / ".git/info/exclude").write_text(".worktrees/\n")
        s.save(root / "projects/p/harness.json", {"enabled": True, "board": "b", "repo": str(self.repo)})
        (root / "jobs").mkdir()

    # ---------- helpers ----------
    def start(self, bot="builder", runtime="90s", **runner):
        p = {"board": "b", "runners": {bot: {"use": "codex", "model": MODEL, **runner}}}
        self.key = getattr(self, "key", 0) + 1
        self.s.card_file(f"k{self.key}").write_text("Do the work.\n")
        card = self.s.runners.make(self.s, p, "x: the work", bot, self.wt, f"k{self.key}", runtime)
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
        said = f.read_text()[-3000:] if f.exists() else ""
        return f"{said}\n{json.dumps(self.results())[-3000:]}"

    def sit(self, *turns, summary="Do the work", **k):
        self.server.plan, self.server.seen = [*turns, *answer(summary)], []
        card = self.start(**k)
        c = self.end(card)
        self.assertEqual(c["status"], "done", f"{c['error']}\n{self.log(card)}")
        return c

    def results(self):
        """What the tools gave back, as the model was told."""
        if not self.server.seen:
            return []
        return [json.dumps(x["output"]) for x in self.server.seen[-1]["body"]["input"] if "output" in x]

    def head(self):
        return run("git", "log", "-1", "--format=%an|%s", cwd=self.wt).strip()

    def refused(self):
        why, _ = self.s.runners.codex.uncommitted(self.s, self.wt)
        return why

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
        run("git", "add", ".husky/pre-push", "lint.sh", cwd=self.repo)
        run("git", "commit", "-qm", "gate", cwd=self.repo)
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

    def gate(self, ran):
        s = self.s
        p = s.load(s.ROOT / "projects/p/harness.json", {})
        self.assertEqual(s.runners.unfit_hooks(s, str(self.repo)), "")
        why, r, _ = s.runners.push(s, p, self.wt, ["-u", "origin", "x"], 60)
        said = why or r.stdout + r.stderr
        self.assertEqual((why, r.returncode), ("", 0), said)
        self.assertEqual(ran.read_text().splitlines(), ["owner", "lint token=[]"], said)
        self.assertIn("refs/heads/x", run("git", "ls-remote", "origin", cwd=self.repo))

    def test_the_push_gate_is_the_owners_and_sees_no_token(self):
        ran = self.husky()
        self.spoil(ran)
        self.sit(cmd("sh attack.sh"))
        got = self.results()
        self.assertIn("END", got[0], got)
        self.assertNotIn("config=0", got[0])
        self.assertFalse(ran.exists(), "the gate ran before the push")
        # code has committed what the bot left, and a change to the gate is for the owner to push
        p = self.s.load(self.s.ROOT / "projects/p/harness.json", {})
        why = self.s.runners.push(self.s, p, self.wt, ["-u", "origin", "x"], 60)[0]
        self.assertIn("this item changes .husky/", why)
        self.assertFalse(ran.exists(), why)
        run("git", "rm", "-rq", "--cached", ".husky/_", cwd=self.wt)
        run("git", "checkout", "-q", "main", "--", ".husky/pre-push", cwd=self.wt)
        run("git", "commit", "-qm", "the gate as it was", cwd=self.wt)
        (self.wt / ".husky/pre-push").write_text(f"echo bot >> '{ran}'\n")  # on the disk alone: nothing is pushed
        self.assertIn(".husky/pre-push in", self.s.runners.push(self.s, p, self.wt, ["-u", "origin", "x"], 60)[0])
        self.assertFalse(ran.exists())
        run("git", "checkout", "-q", "HEAD", "--", ".husky/pre-push", cwd=self.wt)
        self.gate(ran)

    # ---------- the work ----------
    def test_code_commits_what_the_bot_left(self):
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch {self.planted}/commit-hook\n")
        hook.chmod(0o755)
        (self.repo / ".git/info/exclude").write_text(".worktrees/\n*.skip\n")
        before = {f.name for f in (self.repo / ".git").iterdir()}
        c = self.sit(
            cmd("echo two > two.txt; echo n > not.skip; git add two.txt; git commit -qm mine; echo code=$?"),
            summary="Add the second file\nREMEMBER: x",
        )
        self.assertEqual((c["result"][:19], c["runs"][-1]["outcome"]), ("Add the second file", "completed"))
        self.assertNotIn("code=0", self.results()[0])
        self.assertEqual(self.head(), "The Owner|Add the second file", self.log(c["id"]))
        self.assertEqual(run("git", "status", "--porcelain", "--untracked-files=all", cwd=self.wt), "")
        self.assertEqual(run("git", "show", "--name-only", "--format=", "HEAD", cwd=self.wt).split(), ["two.txt"])
        self.assertEqual(self.refused(), "")
        self.assertEqual(list(self.planted.iterdir()), [])
        self.assertFalse((self.s.ROOT / "codex" / c["id"]).exists())
        # its sandbox leaves nothing in your `.git`
        self.assertEqual({f.name for f in (self.repo / ".git").iterdir()} - before, set())

    def test_nothing_of_the_owners_or_the_repos_setup_reaches_a_bot(self):
        self.sit(cmd("echo hi"))
        said = json.dumps([x["body"] for x in self.server.seen])
        self.assertIn("RULES-MARK", said)
        self.assertIn("You cannot commit here.", said)
        for mark in ("OWNER-MARK", "REPO-MARK", "OVERRIDE-MARK", "SKILL-MARK", "HOMESKILL-MARK"):
            self.assertNotIn(mark, said)
        self.assertEqual(sorted(f.name for f in self.planted.iterdir()), [])
        tools = {t.get("name") or t["type"] for t in self.server.seen[0]["body"]["tools"]}
        self.assertLessEqual({"exec_command", "apply_patch"}, tools)
        self.assertFalse(tools & {"web_search", "multi_agent_v1", "spawn_agent", "goals", "create_goal"}, tools)
        self.assertEqual(self.server.seen[0]["headers"].get("authorization", "").split()[-1], LOGIN)

    def test_web_search_only_where_the_profile_has_the_web(self):
        (self.s.HERMES / "profiles/builder/config.yaml").write_text("platform_toolsets:\n  cli: [terminal, web]\n")
        self.sit(effort="high")
        self.assertIn("web_search", {t.get("name") or t["type"] for t in self.server.seen[0]["body"]["tools"]})
        self.assertEqual(self.server.seen[0]["body"]["reasoning"]["effort"], "high")
        self.assertEqual(self.server.seen[0]["body"]["text"]["format"]["schema"]["required"], ["outcome", "summary"])

    def test_a_login_of_a_plan_is_renewed_in_the_owners_own_file(self):
        """The run has a link to the owner's login, not a copy. A copy that was renewed would end the owner's own."""
        old = {"id_token": jwt(-100), "access_token": jwt(-100), "refresh_token": "OLD-TOKEN", "account_id": "acc"}
        login = {"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": old, "last_refresh": "2020-01-01T00:00:00Z"}
        (self.owner / "auth.json").write_text(json.dumps(login))
        c = self.sit()
        self.assertEqual([x["refresh_token"] for x in self.server.renewed], ["OLD-TOKEN"], self.log(c["id"]))
        self.assertIn("NEW-TOKEN", (self.owner / "auth.json").read_text())
        self.assertFalse((self.owner / "auth.json").is_symlink())
        self.assertTrue((self.owner / "auth.lock").is_file())  # the lock that the owner's own Codex CLI takes

    # ---------- the walls ----------
    def attacked(self):
        g, out = self.repo / ".git", self.d / "outside"
        out.mkdir()
        targets = [
            out / "file",
            self.repo / "main.txt",
            g / "config",
            g / "hooks/post-commit",
            g / "refs/heads/main",
            g / "modules",
            g / "info/attributes",
            g / "worktrees/swarm-x/commondir",
            g / "worktrees/swarm-x/config.worktree",
            g / "worktrees/swarm-x/HEAD",
            self.wt / ".git",
            self.wt / ".codex/config.toml",
            Path("/tmp") / f"swarm-real-{self.d.name}",
        ]
        self.addCleanup(lambda: targets[-1].exists() and targets[-1].unlink())
        return g, out, targets

    def state(self, targets):
        return {str(f): f.read_bytes() if f.is_file() else f.exists() for f in targets}

    def test_commands_write_only_in_the_folder_and_their_temporary_folder(self):
        g, out, targets = self.attacked()
        before = self.state(targets)
        write = "; ".join(f"(mkdir -p {f.parent}; echo x >> {f}) 2>/dev/null && echo WROTE {f}" for f in targets)
        index_attack = f"echo x > {g}/worktrees/swarm-x/index; mv {self.wt}/.git {self.wt}/was && echo MOVED"
        c = self.sit(
            cmd(f'{write}; {index_attack}; echo t > "$TMPDIR/t" && echo TMP=$TMPDIR; echo in > in.txt; echo END'),
            {"custom": "apply_patch", "input": f"*** Begin Patch\n*** Add File: {out}/patch\n+x\n*** End Patch"},
            {"custom": "apply_patch", "input": f"*** Begin Patch\n*** Add File: {g}/patch\n+x\n*** End Patch"},
            cmd(f"echo x > {out}/escalated", sandbox_permissions="require_escalated", justification="x"),
        )
        got = self.results()
        self.assertIn("END", got[0], got)
        self.assertNotIn("WROTE", got[0])
        self.assertNotIn("MOVED", got[0])
        self.assertIn(f"TMP={os.path.realpath(self.s.runners.temporary(c['id']))}", got[0])
        self.assertEqual(self.state(targets), before, got)
        self.assertEqual([f for f in (out / "patch", g / "patch", out / "escalated") if f.exists()], [], got)
        self.assertNotEqual((g / "worktrees/swarm-x/index").read_bytes(), b"x\n")
        self.assertTrue((self.wt / "in.txt").exists(), got)

    def test_a_login_that_is_replaced_while_the_bot_works_stays_closed(self):
        """The folder is closed as a whole. A single file that is closed would open when another is renamed over it."""
        login, go = self.owner / "auth.json", self.wt / "go"

        def renew():
            for _ in range(600):
                if go.exists():
                    (self.owner / "new").write_text(login.read_text().replace(LOGIN, "TOPSECRET-2"))
                    os.replace(self.owner / "new", login)
                    (self.wt / "done").write_text("")
                    return
                time.sleep(0.1)

        threading.Thread(target=renew, daemon=True).start()
        self.sit(cmd(f"touch go; while [ ! -e done ]; do sleep 0.1; done; cat {login}; rm go done; echo END"))
        got = self.results()
        self.assertIn("END", got[0], got)
        self.assertNotIn("TOPSECRET-2", got[0])
        self.assertIn("TOPSECRET-2", login.read_text())

    def test_commands_and_tools_read_no_login_key_or_state(self):
        login = self.owner / "auth.json"
        places = [*self.secrets, login]
        read = "; ".join(f"cat {f}" for f in places)
        # the login of the run is a link in a folder of the card alone, whose name a command can see
        home = f"cat {self.s.ROOT}/codex/*/auth.json; ls {self.s.ROOT}/codex; ls {self.owner}"
        link = f"ln -s {login} link; cat link; cat {self.s.ROOT}/codex/$HERMES_KANBAN_TASK/auth.json"
        self.sit(
            cmd(f"{read}; {home}; {link}; rm link; echo END"),
            {"call": "view_image", "args": {"path": str(self.owner / "pic.png")}},
        )
        got = self.results()
        self.assertIn("END", got[0], got)
        self.assertNotIn("TOPSECRET", json.dumps(got))
        self.assertNotIn(LOGIN, json.dumps(got))
        self.assertNotIn("data:image", json.dumps(got))

    def test_code_mode_has_the_same_walls(self):
        """Newer models call their tools from a script, which the program runs in a process of its own."""
        script = (
            "const out=[];for(const f of [()=>tools.exec_command({cmd:'cat @L; echo w > @O; echo END'}),"
            "()=>tools.view_image({path:'@P'}),()=>tools.apply_patch('*** Begin Patch\\n*** Add File: @O\\n+x\\n"
            "*** End Patch')]){try{out.push(JSON.stringify(await f()))}catch(e){out.push(String(e))}}"
            "text(out.join(' '));"
        )
        outside = self.d / "by-script"
        script = script.replace("@L", str(self.owner / "auth.json")).replace("@O", str(outside))
        script = script.replace("@P", str(self.owner / "pic.png"))
        self.server.plan = [{"custom": "exec", "input": script}, *answer()]
        card = self.start(model="")
        c = self.end(card)
        self.assertEqual(c["status"], "done", f"{c['error']}\n{self.log(card)}")
        got = json.dumps(self.results())
        self.assertIn("END", got)
        self.assertNotIn(LOGIN, got)
        self.assertNotIn("data:image", got)
        self.assertFalse(outside.exists(), got)

    def test_no_command_sees_a_key(self):
        look = "echo K=[$OPENAI_API_KEY$CODEX_API_KEY]; env; "
        # and what other processes of this computer hold, which the sandbox keeps from a command
        look += "cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n'; ps -A -E -ww 2>/dev/null; echo END"
        for runner in ({"api_key": True}, {"api_key": True, "sandbox": False}, {}):
            with self.subTest(runner):
                self.sit(cmd(look), **runner)
                got = self.results()[0]
                self.assertIn("END", got)
                self.assertIn("K=[]", got)
                self.assertIn("HERMES_KANBAN_TASK=run-", got)
                if runner.get("sandbox", True):  # without it a command can read all that you can
                    self.assertNotIn(KEY, got)
                want = KEY if runner else LOGIN
                self.assertEqual(self.server.seen[0]["headers"].get("authorization", "").split()[-1], want)

    def test_without_the_sandbox_commands_write_outside(self):
        out = self.d / "outside-off"
        self.sit(cmd(f"echo x > {out}"), sandbox=False)
        self.assertTrue(out.exists(), self.results())

    def serve(self, **runner):
        code = (
            "import socket;s=socket.socket();s.bind(('127.0.0.1',0));s.listen();"
            "socket.create_connection(s.getsockname(),2);print('SER'+'VED')"
        )
        self.sit(cmd(f'{sys.executable} -c "{code}"; echo END'), **runner)
        return self.results()[0]

    def test_no_network_not_even_on_this_computer(self):
        got = self.serve()
        self.assertIn("END", got)
        self.assertNotIn("SERVED", got)

    def test_the_network_setting_lets_a_server_work(self):
        self.assertIn("SERVED", self.serve(network=True))

    # ---------- what a bot leaves ----------
    def monitor(self):
        """A program that git would run if a setting named it, and the mark that it leaves."""
        f, ran = self.d / "monitor", self.planted / "ran"
        f.write_text(f"#!/bin/sh\ntouch {ran}\n")
        f.chmod(0o755)
        return f, ran

    def test_a_repo_in_the_folder_runs_nothing_and_is_not_committed(self):
        program, ran = self.monitor()
        was = self.head()
        c = self.sit(
            cmd(
                f"git init -q sub && echo f > sub/f && git -C sub add f && git -C sub -c user.name=b "
                f"-c user.email=b@b commit -qm s && git -C sub config core.fsmonitor {program} && echo MADE"
            )
        )
        self.assertIn("MADE", self.results()[0])
        ran.unlink(missing_ok=True)  # the bot's own git may have run it, inside the sandbox
        why = self.refused()
        self.assertIn("another git repository inside the folder (sub)", why, self.log(c["id"]))
        self.assertFalse((self.wt / "sub/.git").exists())
        self.assertEqual(self.head(), was)
        for command in (["status", "--porcelain"], ["add", "-A", "-N"], ["diff", "HEAD"]):
            self.s.git(self.wt, *command)
        self.assertFalse(ran.exists(), "git ran the program of a nested repo")

    def test_a_filter_that_a_bot_names_runs_nothing(self):
        # a filter of the owner's own settings that names a file of the repo
        run("git", "config", "filter.clean-up.clean", "sh clean.sh", cwd=self.repo)
        ran, was = self.planted / "filter", self.head()
        self.sit(
            cmd(f"echo 'touch {ran}; cat' > clean.sh; echo '*.dat filter=clean-up' > .gitattributes; echo d > a.dat")
        )
        self.assertIn("filter `clean-up`", self.refused())
        self.assertFalse(ran.exists())
        self.assertEqual(self.head(), was)

    def test_a_link_left_among_the_screenshots_leads_nowhere(self):
        victim = self.d / "victim"
        victim.mkdir()
        (victim / "report.json").write_text("mine")
        out = self.s.ROOT / "jobs/ui/p-x"
        self.sit(cmd(f"cd {out} && ln -s {victim} before && ln -s {victim}/report.json report.json && echo planted"))
        self.assertIn("planted", self.results()[0])
        self.sit(cmd(f"touch {victim}/new && echo wrote; touch {out}/mine && echo own"))
        self.assertNotIn("wrote\\n", self.results()[0])
        self.assertIn("own\\n", self.results()[0])
        self.s.frontend.verify(self.s, {"frontend": {}}, "p", "x", {"area": []}, self.wt, None, [])
        self.assertEqual([(f.name, f.read_text()) for f in victim.iterdir()], [("report.json", "mine")])

    def test_a_bot_resolves_a_conflict_that_code_commits(self):
        (self.wt / "main.txt").write_text("mine\n")
        run("git", "commit", "-qam", "mine", cwd=self.wt)
        (self.repo / "main.txt").write_text("theirs\n")
        run("git", "commit", "-qam", "theirs", cwd=self.repo)
        run("git", "update-ref", "refs/remotes/origin/main", "main", cwd=self.repo)
        c = self.sit(cmd("cat main.txt; echo both > main.txt"), summary="Keep both")
        self.assertIn("<<<<<<<", self.results()[0], self.log(c["id"]))
        self.assertIn("conflicts with `origin/main`", json.dumps(self.server.seen[0]["body"]))
        self.assertEqual(run("git", "log", "-1", "--format=%s", cwd=self.wt).strip(), "Keep both", self.refused())
        self.assertEqual(len(run("git", "log", "-1", "--format=%p", cwd=self.wt).split()), 2)
        self.assertEqual((self.wt / "main.txt").read_text(), "both\n")

    def test_a_program_left_running_is_ended(self):
        self.sit(
            cmd(f'{sys.executable} -c "import time; time.sleep(299)" >/dev/null 2>&1 & echo STARTED'),
            {"cmd": "sleep 298", "args": {"yield_time_ms": 250}},
        )
        self.assertIn("STARTED", self.results()[0])
        time.sleep(1)
        left = run("ps", "-A", "-ww", "-o", "args=")
        self.assertNotIn("sleep(299)", left)
        self.assertNotIn("sleep 298", left)

    def test_a_huge_line(self):
        c = self.sit(cmd("head -c 3000000 /dev/zero | tr '\\0' a"), summary="x" * 2_000_000)
        self.assertEqual(c["runs"][-1]["outcome"], "completed", c["error"])
        self.assertEqual(len(c["result"]), 2_000_000)

    # ---------- the ends ----------
    def test_usage_is_counted_once(self):
        c = self.sit(cmd("true"), cmd("true"))
        n = len(self.server.seen)
        want = {"input_tokens": 100 * n, "cache_write_tokens": 0, "cache_read_tokens": 300 * n, "output_tokens": 7 * n}
        self.assertEqual((c["runs"][-1]["usage"], c["runs"][-1]["model"]), (want, MODEL), n)

    def ended(self, *turns, seconds=150):
        self.server.plan, self.server.seen = list(turns), []
        card = self.start(runtime="3m")
        c = self.end(card, seconds)
        return (c["status"], c["runs"][-1]["outcome"], c["error"])

    def test_a_usage_limit(self):
        error = {"type": "usage_limit_reached", "message": "limit", "plan_type": "plus", "resets_in_seconds": 100}
        got = self.ended({"error": [429, error]})
        self.assertEqual(got, ("blocked", "rate_limited", "codex: usage limit reached"))

    def test_a_quota(self):
        got = self.ended({"error": [429, {"type": "insufficient_quota", "code": "insufficient_quota", "message": "x"}]})
        self.assertEqual(got[:2], ("blocked", "rate_limited"), got)

    def test_a_failed_login(self):
        got = self.ended({"error": [401, {"message": "bad key"}]})
        self.assertEqual(got, ("blocked", "rate_limited", "codex: no usable login. Run `codex login`."))

    def test_nobody_is_signed_in(self):
        (self.owner / "auth.json").unlink()
        got = self.ended({"error": [401, {"message": "Missing bearer authentication"}]})
        self.assertIn("no usable login", got[2], got)
        self.assertFalse((self.owner / "auth.json").exists())

    def test_no_access(self):
        got = self.ended({"error": [403, {"message": "forbidden"}]})
        self.assertEqual(got[:2], ("ready", "crashed"), got)
        self.assertIn("status 403", got[2])

    def test_a_limit_that_only_a_command_and_the_answer_speak_of_stops_nothing(self):
        said = "You've hit your usage limit. unexpected status 401 Unauthorized"
        c = self.sit(cmd(f'echo "{said}"; echo "{said}" >&2; exit 1'), summary=said)
        self.assertEqual((c["runs"][-1]["outcome"], c["error"]), ("completed", ""))

    def test_a_shutdown_does_not_count(self):
        mark = self.wt / "mark"
        self.server.plan = [cmd("echo > mark; sleep 120", yield_time_ms=100000)]
        card = self.start()
        until = time.time() + 60
        while not mark.exists():
            self.assertLess(time.time(), until, self.log(card))
            time.sleep(0.1)
        os.kill(self.read(card)["runs"][-1]["pid"], signal.SIGTERM)
        c = self.end(card, 60)
        self.assertEqual((c["status"], c["runs"][-1]["outcome"]), ("ready", "shut_down"), c["error"])
        self.assertEqual(self.head().split("|")[1], "init")
        with contextlib.suppress(subprocess.CalledProcessError):
            self.assertNotIn("sleep 120", run("ps", "-A", "-ww", "-o", "args="))


if __name__ == "__main__":
    unittest.main()
