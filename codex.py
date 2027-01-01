"""Bots on Codex CLI: its class for `runners.py`, and what follows from its sandbox. There the git folder is read-only, so
the bot does not commit. Code commits what the bot leaves, once the bot has ended, and trusts nothing of it.

It uses the common part through `sw.runners`, so that it imports nothing of it."""

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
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
PLAIN += ["-c", "rerere.enabled=false"]  # a resolution from before would stage files that still have to be looked at
GIT_SECONDS = 600  # one git command by code
ARGUMENT = 128 * 1024  # Linux takes no longer argument, and the instructions go along as one
SHOWN = 20  # names in a list that a bot is told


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
            why = main_filtered(sw, repo, p.get("main", "main"))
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
    def lacking(cls, sw, settings):
        """Why a run with these settings could not sign in, or nothing."""
        if settings.get("api_key"):
            if cls.given(sw, {"settings": settings}):
                return ""
            return "`api_key` is true, and neither CODEX_API_KEY nor OPENAI_API_KEY is set"
        if (cls.owner(sw) / "auth.json").is_file():
            return ""
        return f"nobody is signed in to Codex CLI: there is no {cls.owner(sw)}/auth.json. Run `codex login`"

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
        """The whole command. The card goes in on stdin, and `system` is the file with the bot's instructions. The
        settings are given here. The owner's and the repo's own are not read. Those of the whole computer, in
        `/etc/codex`, are."""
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
            size = len(cmd[-1].encode("utf-8", "replace"))
            if size >= ARGUMENT:
                raise Stuck(
                    f"the instructions of the {bot} are {size:,} bytes, and Codex CLI takes them as one argument, which "
                    "Linux limits to 128 KB. Make its SOUL.md shorter"
                )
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
                "ignore, with the first line of your summary as the message. Remove what should not go in, with "
                "`rm` or `rm -r`: Codex CLI refuses `rm -f` and `rm -rf`. "
                + ("`.codex/` and `.agents/` in your folder are closed to you. " if sandbox else "")
                + "This overrules whatever your instructions or your card say about committing, staging or merging: do not run "
                "`git add`, `commit`, `merge`, `stash`, `checkout`, `restore` or `reset`. To see an earlier version of "
                "a file, use `git show HEAD:<path>`. Write the first line of your summary as a short commit message."
            )
        return text + "\n\n" + soul

    @staticmethod
    def reader(card):
        return Reader(card["settings"].get("model", ""), card["id"])

    # ---------- before and after ----------
    @staticmethod
    def before(sw, card):
        """More for the bot's instructions. A bot here cannot merge, so if its branch conflicts with main, code starts
        the merge and the bot resolves the files. Raises Stuck if that must be done and cannot be: then no model is
        paid for a run that could not end well."""
        if card["bot"] not in sw.runners.WRITERS:
            return ""
        try:
            return prepare(sw, card)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as x:
            raise Stuck(f"the folder could not be made ready: {x}") from None

    @staticmethod
    def after(sw, card, end):
        """Called once the bot and all that it started have ended. `end` is how its run ended, or None if the scheduler
        stopped it. Commits what a writer left when it says `done`. A commit that fails through nobody's fault is noted,
        with all that is needed to try it again."""
        if card["bot"] not in sw.runners.WRITERS or not end:
            return
        if end[0] != "completed" and not (end[0] == "blocked" and sw.runners.handed_over(end[2])):
            return  # also a merge that code began stays, for the next run to go on with
        again = {"title": card["title"], "main": card["main"], "summary": end[2]}
        try:
            commit(sw, card, end[2])
        except Spoilt as x:
            note(sw, card["workdir"], str(x), False)
        except Exception as x:  # such as a git with no name set, or a signing program that fails
            why = f"the swarm could not commit the bot's work: {x}"[:900]
            print(why, flush=True)
            note(sw, card["workdir"], why, True, **again)


class Reader:
    """Reads the JSON lines of one run: what it has used and how it ended. Only the program's own events decide that.
    What a command printed and what the bot said are never looked at for a limit or a failed login."""

    def __init__(self, model="", card=""):
        self.model, self.result, self.said, self.last, self.failure, self.started = model, None, [], "", "", False
        self.card = card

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
        # what the service said is in the card's log. It is not in this line, which the scheduler searches for a login
        more = f". jobs/{self.card}.log says more" if self.failure else ""
        return "crashed", "ready", "", f"codex: {why}{more}"


# ---------- the commit ----------
class Spoilt(Exception):
    """What the bot left may not be committed, and that is its fault."""


class Stuck(Exception):
    """A run that is not started, and why. Nobody's fault, so no attempt is counted."""


def readable(text):
    """A name as it can be printed and saved, also one that is not UTF-8."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def git(sw, cwd, *a, text=None, check=True, more=(), env=None):
    asked = ["git", *PLAIN, *more, *a]
    env = {**sw.ENV, **(env or {}), **({"LC_ALL": "C"} if a[0] == "add" else {})}  # `add` is read for its reason
    env = sw.runners.switched_off(sw.runners.hook_settings(sw, cwd), env)
    given = {"cwd": cwd, "env": env, "capture_output": True}
    given.update(encoding="utf-8", errors="surrogateescape", timeout=GIT_SECONDS)
    lock = index_lock(sw, cwd) if a[0] in ("add", "commit", "merge", "status") else ""
    there = lock and os.path.lexists(lock)
    try:
        r = subprocess.run(asked, input=text or "", **given)  # and never what the swarm itself was started from
    except subprocess.TimeoutExpired:  # it was killed, so its lock is left, and would stop every git after it
        if lock and not there:
            with contextlib.suppress(OSError):
                os.unlink(lock)
        raise RuntimeError(f"`git {a[0]}` did not end in {GIT_SECONDS} seconds") from None
    refused = r.returncode and a[0] == "add"
    refused = refused and re.search(r'^error: (invalid path .*|open\(".*"\): Permission denied)$', r.stderr, re.M)
    if refused:  # what the bot left, so its fault
        why = readable(refused[1])[:300]
        raise Spoilt(f"git cannot add what is in the folder: {why}. Delete or rename it, or make it readable")
    if check and r.returncode:
        said = (r.stderr.strip() or r.stdout.strip())[-300:].encode("utf-8", "replace").decode()
        if r.returncode < 0:
            said = f"it was ended by signal {-r.returncode}. {said}"
        if lock and "index.lock" in r.stderr:  # the whole path, which the end of git's words may not hold
            said = f"the lock {lock} is there. If no git is at work on this folder, delete it"
        raise RuntimeError(f"`git {a[0]}` failed: {said}")
    return r


def index_lock(sw, cwd):
    said = subprocess.run(
        ["git", "rev-parse", "--git-path", "index.lock"],
        cwd=cwd,
        env=sw.ENV,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return "" if said.returncode else os.path.normpath(os.path.join(cwd, said.stdout.rstrip("\n")))


def merge_open(sw, wt):
    return not git(sw, wt, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode


def repos(sw, wt):
    """The folders below `wt` that have a `.git` of their own, found with no git command and without following a link."""
    found = []

    def failed(x):
        # what git ignores it does not open either, such as the data folder of a database that another user owns
        name = os.path.relpath(x.filename, wt)
        if name != "." and not git(sw, wt, "check-ignore", "-q", "--", name + "/", check=False).returncode:
            return
        raise OSError(f"the folder {x.filename} cannot be opened, and git does not ignore it ({x.strerror})")

    def opened(path):
        """A folder of this user that its mode closes is opened, as for a repo inside it."""
        s = os.lstat(path)
        if stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid() and s.st_mode & 0o700 != 0o700:
            os.chmod(path, stat.S_IMODE(s.st_mode) | 0o700)

    opened(wt)
    for top, folders, files in os.walk(wt, onerror=failed):
        if top != str(wt) and any(n.lower() == ".git" for n in [*folders, *files]):
            found.append(os.path.relpath(top, wt))
        folders[:] = [n for n in folders if n.lower() != ".git"]
        for name in folders:  # before the walk goes down into it
            opened(os.path.join(top, name))
    return found


def planted(sw, card):
    """The repos in the folder that git would look into, and that `main` does not have. git runs the programs that the
    settings of such a repo name."""
    wt = card["workdir"]
    found = repos(sw, wt)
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


def programs(sw, folder, merge=False):
    """The filters, and with `merge` the merge drivers too, of this computer's git settings that run a program that may
    read what a bot wrote: {(kind, name): the setting}."""
    keys = r"^(filter\..*\.(clean|smudge|process)|merge\..*\.driver)$" if merge else r"^filter\..*\.(clean|process)$"
    said = git(sw, folder, "config", "-z", "--get-regexp", keys, check=False).stdout
    unsafe = {}
    for key, _, cmd in (x.partition("\n") for x in said.split("\0") if x):
        try:
            program = shlex.split(cmd)[0] if cmd.strip() else ""
        except (ValueError, IndexError):
            program = cmd
        trusted = os.path.basename(program) in FILTERS and (os.sep not in program or os.path.isabs(program))
        if program and not trusted:
            unsafe[(key.split(".")[0], key[key.index(".") + 1 : key.rindex(".")])] = key
    return unsafe


def applied(sw, folder, unsafe, files, env=None):
    """[(file, kind, name)] of these files that one of these programs is for. With `env` naming an index, the attributes
    are those of that index, and not those of the folder."""
    asked = ["check-attr", *(["--cached"] if env else []), "-z", "--stdin", "filter", "merge"]
    said = git(sw, folder, *asked, text=files, env=env).stdout.split("\0")
    return [(f, kind, name) for f, kind, name in zip(said[::3], said[1::3], said[2::3]) if (kind, name) in unsafe]


@contextlib.contextmanager
def index_of(sw, folder, commit):
    """An index of our own that holds this commit, which also an old git can take attributes from."""
    with tempfile.TemporaryDirectory() as d:
        env = {"GIT_INDEX_FILE": os.path.join(d, "index")}
        git(sw, folder, "read-tree", commit, env=env)
        yield env


def named(hits):
    _, kind, name = hits[0]
    return f"git would run the {kind} `{name[:40]}` of your git settings on files of the repo"


def filtered(sw, folder, merge=False):
    """Why `git add`, or with `merge` a merge too, would run a program of this computer's git settings that could read
    what a bot wrote, or nothing. Reading settings, names and attributes runs nothing."""
    unsafe = programs(sw, folder, merge)
    if not unsafe:  # and so no file has to be looked at, which takes a while in a large repo
        return ""
    files = git(sw, folder, "ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout
    hits = applied(sw, folder, unsafe, files)
    return named(hits) if hits else ""


def main_commit(sw, folder, main):
    for base in (f"origin/{main}", "HEAD"):
        r = git(sw, folder, "rev-parse", "--verify", "-q", f"{base}^{{commit}}", check=False)
        if not r.returncode:
            return r.stdout.strip()
    raise RuntimeError(f"git cannot find `{main}` in {folder}")


def attribute_files(sw, repo):
    """The files of attributes that are in no commit: the repo's own, the system's and yours."""
    yield Path(repo, git(sw, repo, "rev-parse", "--git-common-dir").stdout.strip(), "info", "attributes")
    home = Path(sw.ENV.get("XDG_CONFIG_HOME") or Path(sw.ENV.get("HOME") or Path.home(), ".config"))
    named = git(sw, repo, "config", "--type=path", "--get", "core.attributesFile", check=False).stdout.rstrip("\n")
    for var, usual in (
        ("GIT_ATTR_SYSTEM", "/etc/gitattributes"),
        ("GIT_ATTR_GLOBAL", named or home / "git/attributes"),
    ):
        said = git(sw, repo, "var", var, check=False)  # a git older than 2.42 does not know these
        yield Path(repo, usual if said.returncode else said.stdout.rstrip("\n"))


def main_filtered(sw, repo, main):
    """`filtered` for the files and attributes of `main` at the remote, whatever the owner has checked out. The answer
    is kept, because this is asked on every pass and a large tree takes a while."""
    unsafe = programs(sw, repo)
    if not unsafe:
        return ""
    commit = main_commit(sw, repo, main)
    asked = f"{sorted(unsafe)}\n" + "\0".join(
        f.read_text(errors="replace") if f.is_file() else "" for f in attribute_files(sw, repo)
    )
    kept = sw.ROOT / "filtered" / f"{commit}-{hashlib.sha256(asked.encode()).hexdigest()[:16]}"
    if kept.is_file():
        return kept.read_text()
    with index_of(sw, repo, commit) as env:
        files = git(sw, repo, "ls-files", "-z", env=env).stdout
        hits = applied(sw, repo, unsafe, files, env=env)
    why = named(hits) if hits else ""
    sw.runners.create(kept, why)
    return why


def message(sw, card, summary):
    lines = (x.strip() for x in summary.splitlines())
    first = next((x for x in lines if x and not x.startswith("REMEMBER:")), "")
    first = "".join(c for c in sw.security.redact(first) if c.isprintable())[:100]
    return first or f"Work on {card['title']}"[:100]


def take_out(wt, names):
    """The `.git` of each of these repos inside the folder."""
    for name in names:
        folder = os.path.join(wt, name)
        os.chmod(folder, os.stat(folder).st_mode | 0o700)
        for inner in [n for n in os.listdir(folder) if n.lower() == ".git"]:
            inner = os.path.join(folder, inner)
            if os.path.isdir(inner) and not os.path.islink(inner):
                shutil.rmtree(inner)
            else:
                os.unlink(inner)


def scanned(sw, wt):
    """What is staged goes through the scan that `verify` has, so that nothing it stops at gets into the history, from
    where a bot that cannot commit could not take it out. During a merge, what `main` brings is not looked at."""
    merge = merge_open(sw, wt)
    asked = ["diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/"]
    base = "MERGE_HEAD" if merge else "HEAD"
    new = [*asked, "--name-only", "-z", "--diff-filter=ACR"]
    added = set(git(sw, wt, *new, base).stdout.split("\0")) - {""}
    if merge:
        added &= set(git(sw, wt, *new, "HEAD").stdout.split("\0"))
    for name in added:
        if name.encode("utf-8", "replace") != name.encode("utf-8", "surrogateescape"):
            shown_as = readable(name)
            raise Spoilt(f"a new file has a name that is not UTF-8: {shown_as}. Rename it")
    diff = git(sw, wt, *asked, base, more=["-c", "core.quotePath=false"]).stdout
    names = git(sw, wt, *asked, "--name-only", "-z", "--diff-filter=d", base).stdout.split("\0")
    stop = sw.security.scan(diff, diff, [x for x in names if x])[0]
    if stop:
        why = "security: " + "; ".join(stop[:5])
        raise Spoilt(readable(why) + ". Nothing was committed")


def commit(sw, card, summary):
    wt = card["workdir"]
    # plain file code first. Until it has passed, a git command in the folder could run what the bot left
    if os.path.islink(wt) or not sw.runners.as_git_made_it(sw, wt):
        raise Spoilt(f"the bot changed the folder or its .git. Delete {wt} by hand")
    names = planted(sw, card)
    if names:
        take_out(wt, names)
        raise Spoilt(
            f"the bot put another git repository inside the folder ({', '.join(sorted(names))[:300]}). git runs the "
            "programs that the settings of such a repository name, so I removed its `.git` and committed nothing. "
            "Commit plain files"
        )
    unsafe = programs(sw, wt)
    if unsafe:
        files = git(sw, wt, "ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout
        hits = applied(sw, wt, unsafe, files)
        if hits:
            with index_of(sw, wt, main_commit(sw, wt, card["main"])) as env:
                theirs = applied(sw, wt, unsafe, "".join(f"{f}\0" for f, _, _ in hits), env=env)
            if theirs:  # `main` says so, and not the bot
                raise RuntimeError(f"{named(theirs)}, and `{card['main']}` itself gives them to it")
            raise Spoilt(f"{named(hits)}. Do not give files that attribute")
    merge = merging(sw, wt)
    if merge.is_file() and merge_open(sw, wt):
        for name, was in json.loads(merge.read_text()).items():
            if was is None:
                if marked(sw, wt, name):
                    raise Spoilt(f"conflict marks are left in {name}")
            elif content(Path(wt, name)) == was and not says(wt, summary, name):
                raise Spoilt(
                    f"{name} conflicts and has no marks. You did not change it and your summary does not name it, so "
                    "what `main` did to it would be lost"
                )
    git(sw, wt, "add", "-A")
    scanned(sw, wt)
    if merge_open(sw, wt) or git(sw, wt, "diff", "--cached", "--quiet", check=False).returncode:
        git(sw, wt, "commit", "-q", "-m", message(sw, card, summary))
    merge.unlink(missing_ok=True)


def says(wt, summary, name):
    """Whether the summary names this path, and not a longer one that holds it. A name with no `/` or `.` in it is also a
    word, so it counts only in backticks or quotes, or as a path."""
    n, top = re.escape(name), "|".join(re.escape(x) for x in (str(wt), os.path.realpath(wt)))
    found = rf"(?<![\w./-])(?:\./|(?:{top})/){n}(?![\w/-]|\.\w)"
    plain = rf"(?<![\w./-]){n}(?![\w/-]|\.\w)" if "/" in name or "." in name else rf"([`'\"]){n}\1"
    return bool(re.search(found, summary) or re.search(plain, summary))


def marked(sw, wt, name):
    """Whether the file has conflict marks: more of them, in the length that its attributes give them, than both sides of
    the merge have. So a document that shows marks can be committed."""
    f = Path(wt, name)
    if f.is_symlink() or not f.is_file():
        return False
    size = git(sw, wt, "check-attr", "-z", "conflict-marker-size", "--", name).stdout.split("\0")[2]
    n = int(size) if size.isdigit() and int(size) else 7
    marks = re.compile(rf"^(?:<{{{n}}}|>{{{n}}}) ", re.M)
    here = len(marks.findall(f.read_bytes().decode("utf-8", "surrogateescape")))
    return here > 0 and here > max(
        len(marks.findall(git(sw, wt, "cat-file", "blob", f"{side}:{name}", check=False).stdout))
        for side in ("HEAD", "MERGE_HEAD")
    )


def content(f):
    """What is there, short enough to compare later."""
    if f.is_symlink():
        return f"link to {os.readlink(f)}"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "nothing"


def kept(sw, what, wt):
    """A file of the swarm about the folder of an item."""
    return sw.ROOT / what / sw.runners.seen_by_a_bot(sw, wt).name


def merging(sw, wt):
    """The note that the swarm has begun a merge in this folder: {file with a conflict: what it held then, or null if it
    has conflict marks}."""
    return kept(sw, "merging", wt)


def shown(names):
    more = len(names) - SHOWN
    return ", ".join(names[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def uncommitted_files(sw, wt):
    """(state, name) of what git does not ignore and no commit holds."""
    said = git(sw, wt, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").stdout
    return [(x[:2], x[3:]) for x in said.split("\0") if x]


def left_there(names):
    if not names:
        return ""
    more = " `git status --porcelain --untracked-files=all` lists them all." if len(names) > SHOWN else ""
    return (
        "\n\nThese files in your folder are in no commit. An earlier run or a check left them there, and git does not "
        f"ignore them: {shown(names)}. The swarm commits them with your work unless you remove them.{more}"
    )


def merge_words(sw, wt, main, files):
    text = (
        f"\n\nYour branch conflicts with `{main}`, so the swarm has begun to merge it into your folder. These files "
        f"have conflicts: {shown(list(files))}. "
    )
    if len(files) > SHOWN:
        text += "`git diff --name-only --diff-filter=U` lists them all. "
    text += "Keep what both sides meant and take the conflict marks out. The swarm commits the merge with your work."
    bare = [name for name, was in files.items() if was is not None]
    if bare:
        text += (
            f" No marks are in these, because they are binary or one side removed them: {shown(bare)}. Each holds one "
            "side only. Change it, or write its path in backticks in your summary to say that it is right as it is. Else "
            "nothing is committed."
        )
    if git(sw, wt, "rev-parse", "MERGE_HEAD").stdout != git(sw, wt, "rev-parse", main).stdout:
        text += f" `{main}` has moved on since this merge began. It is merged again when the work is published."
    return text


def end_merge(sw, wt):
    """End a merge that the same step began. Where git cannot undo it, its note that a merge is open goes, so that no
    later commit takes `main` for merged."""
    git(sw, wt, "merge", "--abort", check=False)
    if merge_open(sw, wt):
        git(sw, wt, "merge", "--quit")


def record(sw, wt):
    """Note the files that have conflicts now, as `merging` says."""
    listed = git(sw, wt, "diff", "--name-only", "-z", "--diff-filter=U").stdout.split("\0")
    files = {name: None if marked(sw, wt, name) else content(Path(wt, name)) for name in listed if name}
    if files:
        merging(sw, wt).parent.mkdir(exist_ok=True)
        merging(sw, wt).write_text(json.dumps(files))
    return files


def conflicts(sw, wt, main):
    """Whether git's own merge of `main` into the folder would leave conflicts. It writes nothing into the folder. A
    merge driver of the git settings is not run: git's own text merge stands in for it."""
    off = ["-c", "merge.renormalize=false"]
    for (kind, _), key in programs(sw, wt, merge=True).items():
        if kind == "merge":
            off += ["-c", f"{key}=git merge-file -q %A %O %B"]
    r = git(sw, wt, "merge-tree", "--write-tree", "HEAD", main, check=False, more=off)
    if r.returncode in (0, 1):
        return r.returncode == 1
    base = git(sw, wt, "merge-base", "HEAD", main).stdout.strip()  # a git older than 2.38: any file that both changed
    ours, theirs = (
        set(git(sw, wt, "diff", "--name-only", "--no-renames", "-z", base, x).stdout.split("\0")) - {""}
        for x in ("HEAD", main)
    )
    return bool(ours & theirs)


# ---------- a merge by code ----------
def before_merge(sw, wt):
    """Note the commit of `HEAD` before a merge by code. git writes the files first and notes the open merge last, so one
    that is cut off leaves part of `main` with nothing to say so. The folder must hold no work that is in no commit: then
    all that `recover` finds there is the merge's."""
    if uncommitted_files(sw, wt):
        raise RuntimeError("the folder holds changes that no commit has, so the swarm does not merge")
    out = kept(sw, "premerge", wt)
    out.parent.mkdir(exist_ok=True)
    out.write_text(git(sw, wt, "rev-parse", "HEAD").stdout)


def merged(sw, wt):
    """A merge by code has come to its end, or is noted as open."""
    kept(sw, "premerge", wt).unlink(missing_ok=True)


def recover(sw, wt):
    """Undo a merge by code that was cut off. It is called before any bot works in the folder again, so no work of a bot
    is among what goes."""
    out = kept(sw, "premerge", wt)
    if not out.is_file() or not sw.runners.as_git_made_it(sw, wt):
        return
    if git(sw, wt, "rev-parse", "HEAD").stdout == out.read_text():  # else it was committed, or never begun
        git(sw, wt, "reset", "-q", "--hard")
        git(sw, wt, "clean", "-q", "-f", "-d")  # what git does not track and does not ignore
    out.unlink()


def abandon(sw, wt):
    """A bot is about to work here whatever happens: undo what can be undone, and never later."""
    with contextlib.suppress(OSError, RuntimeError, subprocess.TimeoutExpired):
        recover(sw, wt)
    merged(sw, wt)


def cleared(sw, wt):
    """`recover` before a run. Raises Stuck if it cannot be done."""
    try:
        recover(sw, wt)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as x:
        raise Stuck(f"a merge that was cut off could not be undone: {x}") from None


def prepare(sw, card):
    """What a writer is told about its folder, after the merge of main has been begun if it is needed."""
    wt, merge, main = card["workdir"], merging(sw, card["workdir"]), f"origin/{card['main']}"
    # before any git command that looks at files
    if not sw.runners.as_git_made_it(sw, wt):
        raise Stuck(f"the folder's .git is not what git made. Delete {wt} by hand")
    cleared(sw, wt)
    git(sw, wt, "fetch", "-q", "origin", check=False)  # the card may be about a main that is newer than the last look
    names, told = planted(sw, card), ""
    if names:
        take_out(wt, names)
        told = (
            f"\n\nAn earlier run put another git repository inside the folder ({shown(names)}). I removed its `.git`, and "
            "its files are plain files now."
        )
    why = filtered(sw, wt)
    if why:
        told += f"\n\n{why}. Take that attribute away, or the swarm cannot commit your work."
    if merge_open(sw, wt):  # left by an earlier run
        if why:
            raise Stuck(f"a merge is open in the folder, and {why}")
        # without a note, as when a bot with git began it, the conflicts are noted now
        files = json.loads(merge.read_text()) if merge.is_file() else record(sw, wt)
        left = [name for state, name in uncommitted_files(sw, wt) if state == "??"]
        return told + (merge_words(sw, wt, main, files) if files else "") + left_there(left)
    merge.unlink(missing_ok=True)
    behind = git(sw, wt, "merge-base", "--is-ancestor", main, "HEAD", check=False).returncode
    if not behind or not conflicts(sw, wt, main):
        return told if why else told + left_there([name for _, name in uncommitted_files(sw, wt)])
    why = why or filtered(sw, wt, merge=True)
    if why:
        raise Stuck(
            f"the branch conflicts with `{main}`, and {why}, so the swarm may not merge. Merge `{main}` in {wt} yourself"
        )
    left = [name for _, name in uncommitted_files(sw, wt)]
    if left:  # a merge must not mix with work that is in no commit
        try:
            commit(sw, card, "Keep the work that an earlier run left here")
        except Spoilt as x:  # the bot can put it right. Publishing finds the conflict, and the next builder gets it
            return told + (
                f"\n\nThe swarm could not commit what was left in your folder: {x}. Put that right. `{main}` is merged "
                "when your work is published."
            )
        told += (
            f"\n\nBefore that, the swarm committed what an earlier run or a check had left in your folder: "
            f"{shown(left)}. Remove from it what should not go in."
        )
    lock = index_lock(sw, wt)
    if os.path.lexists(lock):  # git would say that a merge is open, with nothing of `main` in it
        raise Stuck(f"the lock {lock} is there. If no git is at work on this folder, delete it")
    before_merge(sw, wt)
    r = git(sw, wt, "merge", "--no-commit", "--no-ff", main, check=False)
    files = record(sw, wt)
    if not files:
        end_merge(sw, wt)  # this step began it. Code merges main when the time comes
    merged(sw, wt)
    if files:
        return told + "\n\n" + merge_words(sw, wt, main, files).lstrip()
    if r.returncode:
        raise Stuck(f"git could not merge `{main}`: {r.stderr.strip()[-300:]}")
    return told


# ---------- what the check is told, and the commit tried again ----------
def note(sw, wt, why, infra, **more):
    out = kept(sw, "uncommitted", wt)
    out.parent.mkdir(exist_ok=True)
    sw.save(out, {"why": why, "infra": infra, **more})


def uncommitted(sw, wt):
    """(why the swarm did not commit what the last builder here left, whether that is nobody's fault)."""
    said = sw.load(kept(sw, "uncommitted", wt), None)
    return (said["why"], said["infra"]) if said else ("", False)


def ours_open(sw, wt):
    """Whether a merge is open here that the swarm may not end: one that it noted, or one where a bot of ours worked,
    which may hold its work. In a project on Hermes there is neither, and nothing is asked."""
    noted = merging(sw, wt).is_file() or sw.runners.seen_by_a_bot(sw, wt).exists()
    return noted and merge_open(sw, wt)


def pending(sw, wt):
    """Whether the folder holds what only this version can see to."""
    said = sw.load(kept(sw, "uncommitted", wt), None)
    if said and said["infra"] or kept(sw, "premerge", wt).is_file():
        return True
    return merging(sw, wt).is_file() and wt.is_dir() and merge_open(sw, wt)


def held_back(sw, wt):
    """Whether the scheduler must leave `main` unmerged here: a commit is still to be made, or a merge is open. If a
    commit is, `settle` merges `main` after it."""
    said = sw.load(kept(sw, "uncommitted", wt), None)
    if said and said["infra"]:
        note(sw, wt, **{**said, "newest": True})
        return True
    return kept(sw, "premerge", wt).is_file() or ours_open(sw, wt)


def settle(sw, wt):
    """Before the work is judged: undo a merge by code that was cut off, and try again, with every guard, a commit that
    failed through nobody's fault. Returns what `uncommitted` does. The note goes only when the commit is made, so a step
    that is killed here finds it again."""
    out = kept(sw, "uncommitted", wt)
    said = sw.load(out, None)
    try:
        recover(sw, wt)
        if not said or not said["infra"]:
            return uncommitted(sw, wt)
        card = {"workdir": str(wt), "main": said["main"], "title": said["title"]}
        commit(sw, card, said["summary"])
        if said.get("newest"):  # `main` was repaired meanwhile, so the work is tested with it
            git(sw, wt, "fetch", "-q", "origin", check=False)
            if not filtered(sw, wt, merge=True):
                before_merge(sw, wt)
                git(sw, wt, "merge", "--no-edit", f"origin/{said['main']}", check=False)
                if merge_open(sw, wt):
                    end_merge(sw, wt)  # publishing finds the conflict, and sends a builder
                merged(sw, wt)
    except Spoilt as x:
        note(sw, wt, str(x), False)
        return str(x), False
    except Exception as x:
        why = f"the swarm could not commit the bot's work: {x}"[:900]
        if said and said["infra"]:
            sw.save(out, {**said, "why": why})
        return why, True
    out.unlink(missing_ok=True)
    return "", False


def forget(sw, wt, what=("uncommitted", "merging", "premerge")):
    """A new writer starts, or the folder is gone: what was noted about it is over."""
    for name in what:
        kept(sw, name, wt).unlink(missing_ok=True)
