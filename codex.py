"""Bots on Codex CLI: its class for `runners.py`, and what follows from its sandbox. There the git folder is read-only, so
the bot does not commit. Code commits what the bot leaves, once the bot has ended, and trusts nothing of it.

It uses the common part through `sw.runners`, so that it imports nothing of it."""

import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

KINDS = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")  # as in `runners`
# what a run of ours never needs, and what the account or this computer could otherwise give it
OFF = (
    "apps",  # the connectors of the owner's account, such as mail
    "plugins",
    "remote_plugin",
    "plugin_sharing",
    "hooks",
    "memories",
    "multi_agent",
    "goals",
    "image_generation",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "browser_annotation_api",
    "computer_use",
    "in_app_browser",
    "in_app_chat",
    "shell_snapshot",
    "workspace_dependencies",
    "daemon_auto_start",
    "daemon_updates",
    "tool_suggest",
    "skill_mcp_dependency_install",
    "external_agent_memory_import",
)
FILTERS = ("git-lfs", "git-crypt")  # programs that git may run on a file, which read nothing that a bot could fill
# a commit or a merge by code runs no hook and no file monitor, and starts nothing that stays
PLAIN = ["-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false"]
PLAIN += ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]


def toml(x):
    """A string, a boolean, a list or a table as TOML writes it on one line."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, dict):
        return "{" + ",".join(f"{toml(k)}={toml(v)}" for k, v in x.items()) + "}"
    if isinstance(x, list):
        return "[" + ",".join(map(toml, x)) + "]"
    # as JSON, but TOML has no pairs of \u escapes and refuses the character DEL
    return json.dumps(x, ensure_ascii=False).replace("\x7f", "\\u007f")


def number(x):
    return x if isinstance(x, int) else 0


class Codex:
    name, title, binary, oldest = "codex", "Codex CLI", "codex", (0, 180, 0)
    only = ("network",)  # settings of a bot that the other programs do not know
    live = False  # it says what it used only at the end, so a run cannot be stopped for its cost half way
    SCHEMA = {
        "type": "object",
        "properties": {"outcome": {"type": "string", "enum": ["done", "blocked"]}, "summary": {"type": "string"}},
        "required": ["outcome", "summary"],
        "additionalProperties": False,
    }
    # when it is not clear whether a run failed or the account is out of money or credit, it is a limit
    LIMIT = (
        r"you've (hit|reached)|you hit your|usage limit|rate.?limit|out of credits|quota|spend(ing)? (cap|limit)|"
        r"credit limit|credit balance|billing|upgrade to plus"
    )
    LOGIN = (
        r"not logged in|codex login|sign in again|log out and sign in|could not be refreshed|failed to refresh token"
    )
    AGAIN = "codex: no usable login. Run `codex login`."  # `swarm.LOGIN` matches this

    # ---------- what the computer must have ----------
    @staticmethod
    def needs(sw, settings):
        """Nothing besides it: its sandbox comes with it."""
        return ()

    @staticmethod
    def unsafe(sw, p):
        """Why a bot with a sandbox cannot work on this project's repo, or nothing. Its commands cannot write the git
        folder, so `main` needs no lock. They can write the folder of the item: also the file in a submodule that says
        where git finds the submodule's settings, and hooks that lie there."""
        if not p.get("repo"):
            return ""
        run = sw.runners
        repo = str(Path(p["repo"]).expanduser())
        why = run.submodules(sw, repo, p.get("main", "main"))
        if why:
            return why
        items = os.path.join(repo, ".worktrees")
        why = run.open_hooks(sw, repo, os.path.join(items, "swarm-any"), [items])
        if why:
            return f"{why}, so no bot with a sandbox works on this repo. {run.REMEDY}"
        try:
            why = filtered(sw, repo, new=False)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as x:
            why = str(x)
        return (
            why
            and f"{why}, so no bot on Codex CLI works on this repo. Keep the bots of this project on another program"
        )

    @staticmethod
    def lock(sw, workdir, main):
        """Nothing to lock: the sandbox keeps the whole git folder read-only."""

    # ---------- one run ----------
    @staticmethod
    def home(sw, cid):
        """The CODEX_HOME of one card, so that nothing of the owner's own is read: no settings, rules, hooks, skills,
        instructions or `.env` file."""
        return sw.ROOT / "codex" / cid

    @staticmethod
    def owner(sw):
        """The folder of the owner's own Codex files."""
        return Path(sw.ENV.get("CODEX_HOME") or Path(sw.ENV.get("HOME") or Path.home()) / ".codex")

    @staticmethod
    def given(sw, card):
        """The key that goes along. It costs money, so it goes only if the project asks."""
        if not card["settings"].get("api_key"):
            return {}
        return next(({k: sw.ENV[k]} for k in ("CODEX_API_KEY", "OPENAI_API_KEY") if sw.ENV.get(k)), {})

    @classmethod
    def sign_in(cls, sw, card):
        """A new home for the run, with the login and nothing else. A key is written there, and never put in the
        environment, which commands can read. The owner's login is linked and not copied: the program follows the link
        when it renews it, and takes the same lock as the owner's own Codex, so that the two never renew it at once."""
        home = cls.home(sw, card["id"])
        cls.drop(sw, card["id"])
        home.mkdir(parents=True, mode=0o700)
        key = next(iter(cls.given(sw, card).values()), "")
        if key:
            with open(os.open(home / "auth.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump({"auth_mode": "apikey", "OPENAI_API_KEY": key}, f)
            return
        owner = cls.owner(sw).absolute()
        if (owner / "auth.json").is_file():
            for name in ("auth.json", "auth.lock"):
                os.symlink(owner / name, home / name)

    @classmethod
    def drop(cls, sw, cid):
        shutil.rmtree(cls.home(sw, cid), ignore_errors=True)  # a link is removed, not what it points at

    @classmethod
    def env(cls, sw, card):
        """The clean environment, which holds no key, plus where its own files and the temporary folder are."""
        gone = ("CODEX_SQLITE_HOME", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED", "CODEX_THREAD_ID")
        env = {k: v for k, v in sw.CLEAN_ENV.items() if k not in gone}
        env["CODEX_HOME"] = str(cls.home(sw, card["id"]))
        env["TMPDIR"] = os.path.realpath(sw.runners.temporary(card["id"]))  # of this card alone
        return env

    @classmethod
    def hidden(cls, sw):
        """What a bot's commands may not read: logins, keys, other bots, exams, the state and the owner's own files of
        this and of Claude Code."""
        home = Path(sw.ENV.get("HOME") or Path.home())
        owner = cls.owner(sw)
        found = [sw.HERMES / ".env", sw.HERMES / "auth.json", sw.HERMES / "profiles", sw.ROOT / "state.json"]
        found += [sw.ROOT / "evals", sw.ROOT / "codex", home / ".claude.json", home / ".claude", home / ".codex"]
        found += [owner, owner / "auth.json"]  # the login may be a link to a file elsewhere
        if sw.ENV.get("CLAUDE_CONFIG_DIR"):
            found.append(sw.ENV["CLAUDE_CONFIG_DIR"])
        return list(dict.fromkeys(os.path.realpath(f) for f in found))

    @classmethod
    def command(cls, sw, card, program, system):
        """The whole command. The card goes in on stdin, and `system` is the file with the bot's instructions. Every
        setting is given here: the owner's and the repo's own are not read."""
        bot, settings = card["bot"], card["settings"]
        cls.sign_in(sw, card)
        config = sw.runners.profile(sw, bot, "config.yaml")
        web = re.search(r"^platform_toolsets:\s*\n\s+cli: \[[^\]]*\bweb\b", config, re.M)
        # not `.json`: every `run-*.json` there is a card
        schema = system.with_name(system.name.replace(".system.md", ".schema"))
        schema.write_text(json.dumps(cls.SCHEMA), encoding="utf-8")
        cmd = [program, "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules"]
        cmd += ["--no-subagents", "--no-read-memories", "--web-search", "live" if web else "disabled"]
        cmd += ["--output-schema", str(schema)]
        given = {
            "approval_policy": "never",
            "project_doc_max_bytes": 0,  # what a bot wrote in `AGENTS.md` does not become the next bot's instructions
            "analytics.enabled": False,
            "feedback.enabled": False,
            "check_for_update_on_startup": False,
            "allow_login_shell": False,
            "skills.bundled.enabled": False,
            "skills.include_instructions": False,
            "include_apps_instructions": False,
            "shell_environment_policy.exclude": ["CODEX_API_KEY", "OPENAI_API_KEY"],
            "developer_instructions": system.read_text(encoding="utf-8"),
        }
        given.update({f"features.{name}": False for name in OFF})
        if settings.get("effort"):
            given["model_reasoning_effort"] = settings["effort"]
        if settings.get("sandbox", True):
            files = {":slash_tmp": "read", ":tmpdir": "write"}
            files.update(dict.fromkeys(cls.hidden(sw), "deny"))
            if bot in sw.runners.WRITERS and card["shots"]:  # `swarm ui` writes its screenshots there
                sw.frontend.clear(card["shots"], keep=True)  # a link here would open what it points at
                files[os.path.realpath(card["shots"])] = "write"
            network = {"enabled": settings.get("network", False)}
            given["default_permissions"] = "swarm"
            given["permissions.swarm"] = {"extends": ":workspace", "filesystem": files, "network": network}
        else:
            cmd += ["--sandbox", "danger-full-access"]
        for k, v in given.items():
            cmd += ["-c", f"{k}={toml(v)}"]
        if settings.get("model"):
            cmd += ["--model", settings["model"]]
        return [*cmd, "-"]

    @staticmethod
    def instructions(sw, card, soul):
        sandbox = card["settings"].get("sandbox", True)
        writer = card["bot"] in sw.runners.WRITERS
        text = (
            "# How you run\n"
            "You run on Codex CLI. There is no task board here and no `kanban_*` tool. Where your instructions or your "
            "card say to call `kanban_complete`, finish with outcome `done`. Where they say `kanban_block`, answer with "
            'outcome `blocked`. Your last message is only a JSON object, {"outcome": "done", "summary": "..."}. The '
            "`summary` is what you would have given the tool: start it as you are told to, for example with "
            "`VERDICT: PASS`, and put `REMEMBER:` lines in it. Where they say to load a skill, read "
            f"{sw.ROOT}/skills/<name>/SKILL.md. The repo's `AGENTS.md` or `CLAUDE.md` is not in your prompt, so read it "
            "if there is one."
        )
        if sandbox:
            text += (
                " Your commands run in a sandbox: they write only in your folder and in `$TMPDIR`. A plain `mktemp` may "
                'be refused: write `mktemp "$TMPDIR/x.XXXXXX"`.'
            )
            if not card["settings"].get("network"):
                text += (
                    " They have no network at all: nothing can be downloaded, and no server can be started or reached, "
                    "also not on this computer."
                )
        if writer:
            text += (
                "\n\n"
                + ("You cannot commit here." if sandbox else "Do not commit.")
                + " Leave your work in the folder. When you are done the swarm commits all changes that git does not "
                "ignore, with the first line of your summary as the message. Remove what should not go in. This "
                "overrules whatever your instructions or your card say about committing, staging or merging: do not run "
                "`git add`, `commit`, `merge`, `stash`, `checkout`, `restore` or `reset`. To see an earlier version of "
                "a file, use `git show HEAD:<path>`. Write the first line of your summary as a short commit message."
            )
        return text + "\n\n" + soul

    @staticmethod
    def reader(card):
        return Reader(card["settings"].get("model", ""))

    # ---------- before and after ----------
    @staticmethod
    def before(sw, card):
        """More for the bot's instructions. A bot here cannot merge, so if its branch conflicts with main, code starts
        the merge and the bot resolves the files."""
        if card["bot"] not in sw.runners.WRITERS or not card["settings"].get("sandbox", True):
            return ""
        try:
            files = start_merge(sw, card)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as x:
            print(f"main could not be merged into the folder: {x}", flush=True)
            return ""
        if not files:
            return ""
        return (
            f"\n\nYour branch conflicts with `origin/{card['main']}`, so the swarm has begun to merge it into your "
            f"folder. These files have conflicts, marked in them: {', '.join(files)[:1000]}. Keep what both sides "
            "meant and take the marks out. The swarm commits the merge with your work."
        )

    @staticmethod
    def after(sw, card, end):
        """Called once the bot and all that it started have ended. `end` is how its run ended, or None if the scheduler
        stopped it. Commits what a writer left when it says `done`."""
        if card["bot"] not in sw.runners.WRITERS or not end or end[0] != "completed":
            return  # also a merge that code began stays, for the next run to go on with
        try:
            commit(sw, card, end[2])
        except Spoilt as x:
            note(sw, card["workdir"], str(x), False)
        except Exception as x:  # such as a git with no name set, or a signing program that fails
            print(f"the swarm could not commit: {x}", flush=True)
            note(sw, card["workdir"], f"the swarm could not commit the bot's work: {x}"[:600], True)


class Reader:
    """Reads the JSON lines of one run: what it has used and how it ended. Only the program's own events decide that.
    What a command printed and what the bot said are never looked at for a limit or a failed login."""

    def __init__(self, model=""):
        self.model, self.result, self.said, self.last, self.failure, self.started = model, None, [], "", "", False

    def feed(self, line):
        try:
            x = json.loads(line)
            kind = x.get("type")
        except (ValueError, AttributeError, RecursionError):
            self.said = [*self.said, line.strip()[:500]][-20:]
            return
        with contextlib.suppress(TypeError, AttributeError):  # a shape that is not expected is skipped
            if kind in ("thread.started", "turn.started"):
                self.started = True
            elif kind == "item.completed":
                item = x.get("item")
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    self.last = item["text"]
            elif kind == "error":
                self.failure = str(x.get("message") or "")
            elif kind == "turn.failed":
                self.failure = str((x.get("error") or {}).get("message") or self.failure)
                self.result = x
            elif kind == "turn.completed":
                self.result = x

    def usage(self):
        """In the swarm's four kinds, or None. Codex counts the cached tokens among the input, so they are taken out:
        each token counts once."""
        u = (self.result or {}).get("usage")
        if not isinstance(u, dict):
            return None
        total, read = number(u.get("input_tokens")), number(u.get("cached_input_tokens"))
        write = number(u.get("cache_write_input_tokens"))
        return dict(zip(KINDS, (max(total - read - write, 0), write, read, number(u.get("output_tokens")))))

    def end(self, code, errors):
        """(outcome, status of the card, summary, error). The error never holds the bot's own words, because the
        scheduler looks in it for a failed login."""
        if self.result and self.result["type"] == "turn.completed":
            try:
                got = json.loads(self.last)
            except (ValueError, RecursionError):
                got = None
            if (
                isinstance(got, dict)
                and got.get("outcome") in ("done", "blocked")
                and isinstance(got.get("summary"), str)
            ):
                done = got["outcome"] == "done"
                return "completed" if done else "blocked", "done" if done else "blocked", got["summary"], ""
            return "crashed", "ready", "", "codex: it ended without its structured answer"
        # stderr counts only if no run began: later it can repeat what a bot asked a tool to do
        text = self.failure or ("" if self.started else "\n".join([*self.said, errors]))
        found = re.search(r"(?:unexpected status|last status:) (\d{3})", text)
        status = int(found[1]) if found else None
        words = text.replace("\u2019", "'")  # it writes both apostrophes
        if status in (402, 429) or (not status and re.search(Codex.LIMIT, words, re.I)):
            return "rate_limited", "blocked", "", "codex: usage limit reached"
        if status == 401 or (not status and re.search(Codex.LOGIN, words, re.I)):
            # not a run that counts: the card starts again once the owner has signed in
            return "rate_limited", "blocked", "", Codex.AGAIN
        why = (
            "no access (status 403). A proxy may refuse it, or the account may not use this model"
            if status == 403
            else f"it ended with an error (status {status or 'unknown'})"
            if self.result
            else f"it ended without a result (exit {code})"
        )
        return "crashed", "ready", "", f"codex: {why}"


# ---------- the commit ----------
class Spoilt(Exception):
    """What the bot left may not be committed, and that is its fault."""


def git(sw, cwd, *a, text=None, check=True):
    r = subprocess.run(
        ["git", *PLAIN, *a],
        cwd=cwd,
        env=sw.ENV,
        input=text or "",  # and never what the swarm itself was started from
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",
        timeout=600,
    )
    if check and r.returncode:
        said = (r.stderr.strip() or r.stdout.strip())[-300:].encode("utf-8", "replace").decode()
        raise RuntimeError(f"`git {a[0]}` failed: {said}")
    return r


def repos(wt):
    """The folders below `wt` that have a `.git` of their own, found with no git command and without following a link."""
    found = []

    def failed(x):
        raise x

    for top, folders, files in os.walk(wt, onerror=failed):
        if top != str(wt) and any(n.lower() == ".git" for n in [*folders, *files]):
            found.append(os.path.relpath(top, wt))
        folders[:] = [n for n in folders if n.lower() != ".git"]
    return found


def planted(sw, card):
    """The repos in the folder that git would look into, and that `main` does not have. git runs the programs that the
    settings of such a repo name."""
    wt = card["workdir"]
    found = repos(wt)
    if not found:
        return []
    tree = git(sw, wt, "ls-tree", "-r", "-z", "--full-tree", f"origin/{card['main']}", check=False).stdout
    links = {x.split("\t", 1)[1] for x in tree.split("\0") if x.startswith("160000 ") and "\t" in x}
    common = os.path.realpath(os.path.join(wt, git(sw, wt, "rev-parse", "--git-common-dir").stdout.strip()))
    out = []
    for name in found:
        dot = Path(wt, name, ".git")
        if name.replace(os.sep, "/") in links and dot.is_file() and not dot.is_symlink():
            said = dot.read_text(errors="replace")
            kept = os.path.realpath(os.path.join(wt, name, said.removeprefix("gitdir: ").strip()))
            if said.startswith("gitdir: ") and sw.runners.within(kept, common):  # a real submodule
                continue
        # what git ignores and does not track, such as a package that the set-up fetched, it never looks into
        if git(sw, wt, "check-ignore", "-q", "--", name + "/", check=False).returncode:
            out.append(name)
    return out


def filtered(sw, folder, new=True, merge=False):
    """Why `git add`, or with `merge` a merge too, would run a program of this computer's git settings that could read
    what a bot wrote, or nothing. With `new` false only files that git tracks count. Reading settings, names and
    attributes runs nothing."""
    keys = r"^(filter\..*\.(clean|smudge|process)|merge\..*\.driver)$" if merge else r"^filter\..*\.(clean|process)$"
    said = git(sw, folder, "config", "-z", "--get-regexp", keys, check=False).stdout
    unsafe = set()
    for key, _, cmd in (x.partition("\n") for x in said.split("\0") if x):
        try:
            program = shlex.split(cmd)[0] if cmd.strip() else ""
        except (ValueError, IndexError):
            program = cmd
        trusted = os.path.basename(program) in FILTERS and (os.sep not in program or os.path.isabs(program))
        if program and not trusted:
            unsafe.add((key.split(".")[0], key[key.index(".") + 1 : key.rindex(".")]))
    if not unsafe:  # and so no file has to be looked at, which takes a while in a large repo
        return ""
    names = ["ls-files", "-z", "--cached", *(["--others", "--exclude-standard"] if new else [])]
    files = git(sw, folder, *names).stdout
    said = git(sw, folder, "check-attr", "-z", "--stdin", "filter", "merge", text=files).stdout.split("\0")
    found = sorted(unsafe & set(zip(said[1::3], said[2::3])))
    if not found:
        return ""
    kind, name = found[0]
    return f"git would run the {kind} `{name[:40]}` of your git settings on files of the repo"


def message(sw, card, summary):
    lines = (x.strip() for x in summary.splitlines())
    first = next((x for x in lines if x and not x.startswith("REMEMBER:")), "")
    first = "".join(c for c in sw.security.redact(first) if c.isprintable())[:100]
    return first or f"Work on {card['title']}"[:100]


def commit(sw, card, summary):
    wt = card["workdir"]
    # plain file code first. Until it has passed, a git command in the folder could run what the bot left
    if os.path.islink(wt) or not sw.runners.as_git_made_it(sw, wt):
        raise Spoilt(f"the bot changed the folder or its .git. Delete {wt} by hand")
    names = planted(sw, card)
    if names:
        for name in names:
            folder = os.path.join(wt, name)
            os.chmod(folder, os.stat(folder).st_mode | 0o700)
            for inner in [n for n in os.listdir(folder) if n.lower() == ".git"]:
                inner = os.path.join(folder, inner)
                if os.path.isdir(inner) and not os.path.islink(inner):
                    shutil.rmtree(inner)
                else:
                    os.unlink(inner)
        raise Spoilt(
            f"the bot put another git repository inside the folder ({', '.join(sorted(names))[:300]}). git runs the "
            "programs that the settings of such a repository name, so I removed its `.git` and committed nothing. "
            "Commit plain files"
        )
    why = filtered(sw, wt)
    if why:
        raise Spoilt(f"{why}. Do not give files that attribute")
    merge = merging(sw, wt)
    if merge.is_file():
        for name in json.loads(merge.read_text()):
            f = Path(wt, name)
            if not f.is_symlink() and f.is_file() and re.search(rb"^(<{7}|>{7}) ", f.read_bytes(), re.M):
                raise Spoilt(f"conflict marks are left in {name}")
    git(sw, wt, "add", "-A")
    unfinished = not git(sw, wt, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode
    if unfinished or git(sw, wt, "diff", "--cached", "--quiet", check=False).returncode:
        git(sw, wt, "commit", "-q", "-m", message(sw, card, summary))
    merge.unlink(missing_ok=True)


def kept(sw, what, wt):
    """A file of the swarm about the folder of an item."""
    return sw.ROOT / what / sw.runners.seen_by_a_bot(sw, wt).name


def merging(sw, wt):
    """The note that the swarm has begun a merge in this folder, with the files that had conflicts."""
    return kept(sw, "merging", wt)


def start_merge(sw, card):
    """The files with conflicts of a merge of main that the bot has to resolve, or none."""
    wt, merge, main = card["workdir"], merging(sw, card["workdir"]), f"origin/{card['main']}"
    # before any git command that looks at files
    if not sw.runners.as_git_made_it(sw, wt) or planted(sw, card) or filtered(sw, wt, merge=True):
        return []
    if not git(sw, wt, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode:
        return json.loads(merge.read_text()) if merge.is_file() else []  # left by an earlier run
    merge.unlink(missing_ok=True)
    git(sw, wt, "fetch", "-q", "origin", check=False)  # the card may be about a main that is newer than the last look
    if git(sw, wt, "status", "--porcelain").stdout.strip():
        return []  # work that was never committed must not be mixed into a merge
    if not git(sw, wt, "merge-base", "--is-ancestor", main, "HEAD", check=False).returncode:
        return []
    git(sw, wt, "merge", "--no-commit", "--no-ff", main, check=False)
    files = [x for x in git(sw, wt, "diff", "--name-only", "-z", "--diff-filter=U").stdout.split("\0") if x]
    if not files:
        git(sw, wt, "merge", "--abort", check=False)  # nothing to resolve: code merges it when the time comes
        return []
    merge.parent.mkdir(exist_ok=True)
    merge.write_text(json.dumps(files))
    return files


# ---------- what the check is told ----------
def note(sw, wt, why, infra):
    out = kept(sw, "uncommitted", wt)
    out.parent.mkdir(exist_ok=True)
    sw.save(out, {"why": why, "infra": infra})


def uncommitted(sw, wt):
    """(why the swarm did not commit what the last builder here left, whether that is nobody's fault), once."""
    out = kept(sw, "uncommitted", wt)
    said = sw.load(out, None)
    out.unlink(missing_ok=True)
    return (said["why"], said["infra"]) if said else ("", False)
