"""Lets a project's builder, senior, checker and code reviewer run on Claude Code or Codex CLI instead of Hermes. Off
unless `runners` in harness.json says so.

Hermes has a task board. The other programs have none, so this file keeps cards of its own in `ROOT/cards`, with the same
states and outcomes, and the scheduler reads them as it reads Hermes's. The scheduler only writes a card. `step` starts it,
as `swarm.py _bot <card>`, a program of its own that runs the bot, writes down what it uses, keeps the time limit and ends
everything that the bot started.

What differs between programs is in one class for each, `Claude` here and `Codex` in `codex.py`: the command, the
environment, what it needs of the repo and how its output is read. Nothing else here knows which program it is."""

import contextlib
import fcntl
import hashlib
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import codex
import container
import frontend
import inside
import review

BOTS = ("builder", "senior", "checker", review.BOT)  # the ones that can run elsewhere. The others stay on Hermes
WRITERS = ("builder", "senior")
OWN = re.compile(r"run-[0-9a-f]{12}")  # the id of a card of ours. Hermes's ids look different
TRIES = 2  # runs of one card that count, as Hermes is told with --max-retries
FREE = (None, "rate_limited", "shut_down")  # outcomes of a run that do not count
SHUTDOWNS = 5  # of one card. After these a run that a shutdown stopped counts, so that it cannot go on for ever
LONGEST = 200  # characters of a folder name that Claude Code makes of a path. A longer one is cut
LOOKS = 3  # times in a row that the card cannot be read, before the bot is stopped
LINGER = 5  # seconds that a bot has after its answer, to end by itself
KINDS = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODEL = re.compile(r"[A-Za-z0-9][\w.:/\[\]-]*")  # and so never an option
TURNS = {"builder": 200, "senior": 200}  # if the bot's Hermes profile does not say. Else 80
REMEDY = 'Keep the bots of this project on Hermes, or set "sandbox": false for them'
# the events of a git hook that no git command of the swarm, outside a sandbox, sets off with hooks left on
NOT_BY_CODE = frozenset(
    "pre-commit post-commit applypatch-msg pre-applypatch post-applypatch pre-rebase pre-receive update proc-receive "
    "post-receive post-update push-to-checkout sendemail-validate".split()
)
# made in the git folder, if not there, so that a sandbox can close them. git reads `./` there as it reads no file at all,
# and libgit2, which many editors use, finds no repo with `.`
MADE = {"commondir": "./\n", "info/attributes": "", "info/exclude": ""}
CHECKED = {}  # what `--version` said, by program file


class Waits(Exception):
    """A card cannot be made now. The scheduler keeps the item as it is and tries again on a later pass."""

    waits = "runner"


def words(text, patterns):
    return re.search(patterns, text.replace("\u2019", "'"), re.I)  # programs write both apostrophes


# ---------- Claude Code ----------
class Claude:
    name, title, binary, oldest = "claude", "Claude Code", "claude", (2, 1, 358)
    only = ()  # settings of a bot that the other programs do not know
    live = True  # it says what it uses while it works
    SCHEMA = {
        "type": "object",
        "properties": {"outcome": {"type": "string", "enum": ["done", "blocked"]}, "summary": {"type": "string"}},
        "required": ["outcome", "summary"],
        "additionalProperties": False,
    }
    # when it is not clear whether a run failed or the account is out of money or credit, it is a limit
    LIMIT = (
        r"you've (hit|reached) your|usage limit|rate.?limit|out of (extra )?usage|usage credits|credit balance|"
        r"spend(ing)? limit|billing"
    )
    LOGIN = (
        r"not logged in|login expired|login reached its time limit|please run /login|invalid api key|oauth token|"
        r"failed to authenticate|oauth (session|access token)"
    )
    AGAIN = "claude: no usable login. Run `claude auth login`, or `claude setup-token`."  # `swarm.LOGIN` matches this

    @classmethod
    def needs(cls, sw, settings):
        """Programs that must be there besides it. Its sandbox on Linux, and hiding a token or key, use these."""
        linux = sys.platform.startswith("linux")
        closed = settings.get("sandbox", True) or cls.given(sw, {"settings": settings})
        return ("bwrap", "socat") if linux and closed else ()

    @staticmethod
    def given(sw, card):
        """The token or key that goes along. ANTHROPIC_API_KEY costs money and wins over a subscription, so it goes
        only if the project asks."""
        names = ["CLAUDE_CODE_OAUTH_TOKEN", *(["ANTHROPIC_API_KEY"] if card["settings"].get("api_key") else [])]
        return {k: sw.ENV[k] for k in names if sw.ENV.get(k)}

    @staticmethod
    def lacking(sw, settings):
        """Why a run with these settings could not sign in, or nothing."""
        if settings.get("api_key") and not sw.ENV.get("ANTHROPIC_API_KEY"):
            return "`api_key` is true, and ANTHROPIC_API_KEY is not set"
        return ""

    @staticmethod
    def unsafe(sw, p):
        """Why a bot with a sandbox cannot work on this project's repo, or nothing."""
        return unlockable(sw, p)

    @staticmethod
    def lock(sw, workdir, main):
        """What must be there in the git folder, so that the sandbox can close it. Raises OSError."""
        pinned(sw, workdir, main)

    @staticmethod
    def reader(card):
        return Claude.Reader()

    @staticmethod
    def before(sw, card):
        if card["bot"] in WRITERS:
            codex.cleared(sw, card["workdir"])  # what a merge by code for a bot on Codex CLI left half done
        return ""  # nothing to add to the instructions

    @staticmethod
    def after(sw, card, end):
        """Nothing to do: the bot commits by itself."""

    @staticmethod
    def drop(sw, cid):
        """Nothing of its own to remove."""

    @classmethod
    def env(cls, sw, card):
        """The clean environment, plus what Claude Code needs. A token or a key is hidden from the bot's commands: in the
        sandbox by a setting, see `command`. Without one, by the scrub. The scrub is not used with the sandbox, because
        with it a command could write outside its folder (seen with 2.1.358 on Linux)."""
        env = {k: v for k, v in sw.CLEAN_ENV.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
        env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"  # the owner's connectors, such as mail. Also set in `command`
        env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] = "1"  # one that is left running keeps a finished run open
        env["CLAUDE_CODE_TMPDIR"] = temporary(card["id"])  # of this card alone
        given = cls.given(sw, card)
        env.update(given)
        if given and not card["settings"].get("sandbox", True):
            env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"
        return env

    @staticmethod
    def hidden(sw):
        """(files, folders) that a bot has no business reading: logins, keys, other bots, exams and the state."""
        files = [sw.HERMES / ".env", sw.HERMES / "auth.json", sw.ROOT / "state.json"]
        files.append(Path(sw.ENV.get("HOME") or Path.home()) / ".claude.json")
        folders = [sw.HERMES / "profiles", sw.ROOT / "evals"]
        # the login of Codex CLI, and the folders of its runs, where there are any
        login = codex.Codex.owner(sw) / "auth.json"
        files += [login] if login.exists() else []
        folders += [sw.ROOT / "codex"] if (sw.ROOT / "codex").is_dir() else []
        return both(files), both(folders)

    @staticmethod
    def config(sw):
        """The folder of Claude Code's own files: the login, its settings and the chats of the owner."""
        return both([sw.ENV.get("CLAUDE_CONFIG_DIR") or Path(sw.ENV.get("HOME") or Path.home()) / ".claude"])

    @classmethod
    def unreadable(cls, sw, workdir):
        """Read rules for all that is in that folder, also for what appears there while the bot works. One thing stays
        open: what Claude Code saves for a bot that works in `workdir`, because it puts a long output of a command there
        and tells the bot to read it. A rule cannot make an exception, so the rules shut out each other name."""
        own = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(workdir))
        # a longer name is cut after 200 characters, and a code of its own follows
        own, whole = (own, True) if len(own) <= LONGEST else (own[:LONGEST] + "-", False)
        closed = [f"{f}/{n}" for f in cls.config(sw) for n in others("projects", True)]
        closed += [f"{f}/projects/{n}" for f in cls.config(sw) for n in others(own, whole)]
        return [f"Read(/{f})" for f in closed]

    @classmethod
    def command(cls, sw, card, program, system):
        """The whole command. The card goes in on stdin, and `system` is the file with the bot's instructions."""
        bot, settings = card["bot"], card["settings"]
        tools = ["Bash", "Read", *(["Edit", "Write"] if bot in WRITERS else []), "Glob", "Grep"]
        config = profile(sw, bot, "config.yaml")
        if re.search(r"^platform_toolsets:\s*\n\s+cli: \[[^\]]*\bweb\b", config, re.M):
            tools += ["WebFetch", "WebSearch"]
        turns = re.search(r"^\s+max_turns:\s*(\d+)", config, re.M)
        files, folders = cls.hidden(sw)
        deny = [f"Read(/{f})" for f in files] + [f"Read(/{d}/**)" for d in folders]
        deny += cls.unreadable(sw, card["workdir"])
        deny.append("Read(//proc/**)")  # other programs' environments hold the owner's tokens
        sandbox = {"enabled": False}
        if settings.get("sandbox", True):
            # the git folder is open for commits, so what says where `main` is gets closed again
            closed = files + folders + cls.config(sw)
            filesystem = {"denyRead": closed, "denyWrite": pinned(sw, card["workdir"], card["main"])}
            if bot in WRITERS and card["shots"]:  # `swarm ui` writes its screenshots there
                sw.frontend.clear(card["shots"], keep=True)  # a link here would open what it points at
                filesystem["allowWrite"] = [card["shots"]]
            sandbox = {
                "enabled": True,
                "failIfUnavailable": True,
                "autoAllowBashIfSandboxed": True,
                "allowUnsandboxedCommands": False,
                "network": {"allowedDomains": ["*"], "allowLocalBinding": True},
                "filesystem": filesystem,
            }
            variables = [{"name": name, "mode": "deny"} for name in cls.given(sw, card)]
            if variables:
                sandbox["credentials"] = {"envVars": variables}
        given = {
            "disableAllHooks": True,
            "autoMemoryEnabled": False,
            "disableClaudeAiConnectors": True,
            "permissions": {"blockWritesOutsideWorkingDirectories": True, "deny": deny},
            "sandbox": sandbox,
        }
        cmd = [program, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        cmd += ["--permission-mode", "dontAsk", "--tools", ",".join(tools), "--allowedTools", ",".join(tools)]
        given = json.dumps(given)
        if len(given) > 60_000:  # Linux refuses a single argument over 128 KB
            file = system.with_name(system.name.replace(".system.md", ".settings"))
            file.write_text(given, encoding="utf-8")
            given = str(file)
        cmd += ["--setting-sources", "", "--settings", given, "--strict-mcp-config"]
        cmd += ["--no-session-persistence", "--append-system-prompt-file", str(system)]
        cmd += ["--json-schema", json.dumps(cls.SCHEMA), "--max-turns", turns[1] if turns else str(TURNS.get(bot, 80))]
        for key in ("model", "effort"):
            if settings.get(key):
                cmd += [f"--{key}", settings[key]]
        return cmd

    @staticmethod
    def instructions(sw, card, soul):
        return (
            "# How you run\n"
            "You run on Claude Code. There is no task board here and no `kanban_*` tool. Where your instructions or your "
            "card say to call `kanban_complete`, finish with the structured answer and outcome `done`. Where they say "
            "`kanban_block`, answer with outcome `blocked`. The `summary` of that answer is what you would have given "
            "the tool: start it as you are told to, for example with `VERDICT: PASS`, and put `REMEMBER:` lines in it. "
            "Where they say to load a skill, read "
            f"{sw.ROOT}/skills/<name>/SKILL.md. The repo's `AGENTS.md` or `CLAUDE.md` is not in your prompt, so read it "
            "if there is one. Your commands may run in a sandbox: they write only in your folder and in temporary "
            "folders."
            + (
                " Git may then show files such as `.bashrc`, `.gitconfig`, `.mcp.json` or `.claude/` as new. The "
                "sandbox puts them there while a command runs: leave them alone, and add your files by name, never "
                "with `git add -A`. Each command has a network of its own and ends with all that it started, so a "
                "server has to be started in the same command as what uses it. A server of this computer cannot be "
                "reached, and neither can a Unix socket, such as Docker's. A plain `mktemp` may be refused: write "
                '`mktemp "$TMPDIR/x.XXXXXX"`.'
                if card["settings"].get("sandbox", True)
                else ""
            )
            + "\n\n"
            + soul
        )

    class Reader:
        """Reads the JSON lines of one run: what it has used, on which model, and how it ended. One message can come in
        several lines, so each is counted once, by its id."""

        def __init__(self):
            self.model, self.result, self.said, self.seen, self.now = "", None, [], {}, ""

        def count(self, message, usage):
            if isinstance(message, str) and message and isinstance(usage, dict):
                had = self.seen.setdefault(message, {})
                for k, v in Claude.Reader.kinds(usage).items():
                    had[k] = max(v, had.get(k, 0))

        @staticmethod
        def kinds(u):
            names = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
            return {k: number(u.get(n)) for k, n in zip(KINDS, names)}

        def feed(self, line):
            try:
                x = json.loads(line)
                kind = x.get("type")
            except (ValueError, AttributeError):
                self.said = [*self.said, line.strip()[:500]][-20:]  # such as "Not logged in"
                return
            with contextlib.suppress(TypeError, AttributeError):  # a shape that is not expected is skipped
                self.take(kind, x)

        def take(self, kind, x):
            if kind == "system" and x.get("subtype") == "init":
                self.model = name(x.get("model")) or self.model
            elif kind == "assistant":
                m = x.get("message") or {}
                if name(m.get("model")) not in ("", "<synthetic>"):
                    self.model = m["model"]
                self.count(m.get("id"), m.get("usage"))
            elif kind == "stream_event":  # only these say how much a message has written, while the bot still works
                ev = x.get("event") or {}
                if ev.get("type") == "message_start":
                    self.now = (ev.get("message") or {}).get("id")
                    self.count(self.now, (ev.get("message") or {}).get("usage"))
                elif ev.get("type") == "message_delta":
                    self.count(self.now, ev.get("usage"))
            elif kind == "result":
                self.result = x

        def usage(self):
            """In the swarm's four kinds, or None while nothing is known. The end of a run also says what it all cost,
            which holds calls that no line showed, so the higher number counts."""
            totals = [{k: sum(m.get(k, 0) for m in self.seen.values()) for k in KINDS}] if self.seen else []
            if self.result:
                if isinstance(self.result.get("usage"), dict):
                    totals.append(self.kinds(self.result["usage"]))
                models = self.result.get("modelUsage")
                models = [m for m in models.values() if isinstance(m, dict)] if isinstance(models, dict) else []
                names = ("inputTokens", "cacheCreationInputTokens", "cacheReadInputTokens", "outputTokens")
                if models:
                    totals.append({k: sum(number(m.get(n)) for m in models) for k, n in zip(KINDS, names)})
            return {k: max(t[k] for t in totals) for k in KINDS} if totals else None

        def end(self, code, errors):
            """(outcome, status of the card, summary, error). The error never holds the bot's own words, because the
            scheduler looks in it for a failed login."""
            r = self.result
            if r is None or r.get("is_error"):
                text = str(r.get("result") or "") if r else "\n".join([*self.said, errors])
                status = r.get("api_error_status") if r else None
                if status == 429 or words(text, Claude.LIMIT):
                    return "rate_limited", "blocked", "", "claude: usage limit reached"
                if status == 401 or words(text, Claude.LOGIN):
                    # not a run that counts: the card starts again once the owner has signed in
                    return "rate_limited", "blocked", "", Claude.AGAIN
                why = (
                    "no access (status 403). A proxy may refuse it, or the account may not use this model"
                    if status == 403
                    else "it used all its turns"
                    if r and r.get("subtype") == "error_max_turns"
                    else f"it ended with an error (status {status or 'unknown'})"
                    if r
                    else f"it ended without a result (exit {code})"
                )
                return "crashed", "ready", "", f"claude: {why}"
            got = r.get("structured_output")
            if (
                isinstance(got, dict)
                and got.get("outcome") in ("done", "blocked")
                and isinstance(got.get("summary"), str)
            ):
                done = got["outcome"] == "done"
                return "completed" if done else "blocked", "done" if done else "blocked", got["summary"], ""
            return "crashed", "ready", "", "claude: it ended without its structured answer"


def number(x):
    return x if isinstance(x, int) else 0


def name(x):
    return x if isinstance(x, str) else ""


def others(name, whole):
    """Patterns, as in a `.gitignore`, for every file name but this one, which holds only ASCII letters, digits and `-`.
    With `whole` false, for every name that does not start with it. Claude Code does not know `[^a]` or `[!a]` (seen with
    2.1.358), so each class lists all the other characters. It matches letters of both cases alike."""
    out = [f"{name[:i]}[{all_but(c)}]*" for i, c in enumerate(name)]  # differs at this place
    out += [name[:i] for i in range(1, len(name))]  # ends before it
    return [*out, name + "?*"] if whole else out


def all_but(char):
    """The inside of a class for every character that a file name can hold, but this one."""
    gone = {ord("/"), ord(char.lower()), ord(char.upper())}
    runs = []
    for n in (n for n in range(0x20, 0x7F) if n not in gone):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])

    def said(n):
        return "\\" + chr(n) if chr(n) == "[" else chr(n)

    return "".join(said(a) if a == b else f"{said(a)}-{said(b)}" for a, b in runs) + "\x80-\uffff"


def both(found):
    """Each path as it is written and as it is after links."""
    return list(dict.fromkeys(x for f in found for x in (os.path.abspath(f), os.path.realpath(f))))


def temporary(cid):
    """The temporary folder of a card. The path is short, because Claude Code makes sockets in it."""
    return f"/tmp/swarm-{cid}"


def make_temporary(cid):
    """A new one, also where the card has had one: a bot may have left something there, or put a link in its place."""
    folder = temporary(cid)
    with contextlib.suppress(FileNotFoundError):
        if os.lstat(folder).st_uid != os.getuid():
            raise OSError(f"{folder} was made by somebody else")
    frontend.clear(folder)
    os.mkdir(folder, 0o700)


def drop_temporary(cid):
    folder = temporary(cid)
    with contextlib.suppress(OSError):
        if os.lstat(folder).st_uid == os.getuid():
            frontend.clear(folder)


PROGRAMS = {Claude.name: Claude, codex.Codex.name: codex.Codex}


# ---------- settings ----------
def profile(sw, bot, name):
    """A file of the bot's Hermes profile, which stays the one place for its instructions. A senior without one of its
    own is the builder."""
    for b in (bot, "builder") if bot == "senior" else (bot,):
        f = sw.HERMES / "profiles" / b / name
        if f.is_file():
            return f.read_text(encoding="utf-8", errors="replace")
    return ""


def settings(p, bot):
    """The settings of a bot that runs elsewhere, or None for Hermes. Only for settings that `wrong` accepts."""
    x = (p.get("runners") or {}).get(bot)
    x = {"use": x} if isinstance(x, str) else x
    return x if x and x.get("use") in PROGRAMS else None


def sandboxed(p):
    """A bot of this project runs elsewhere, in a sandbox."""
    return not wrong(p) and any((settings(p, bot) or {"sandbox": False}).get("sandbox", True) for bot in BOTS)


def wrong(p):
    """What is wrong with `runners`, or nothing."""
    every = p.get("runners")
    if every is None:
        return ""
    if not isinstance(every, dict):
        return 'runners must be an object, such as {"builder": "claude"}'
    uses = ("hermes", *PROGRAMS)
    checks = {
        "use": lambda v: v in uses,
        "model": lambda v: isinstance(v, str) and MODEL.fullmatch(v),
        "effort": lambda v: v in EFFORTS,
        "api_key": lambda v: isinstance(v, bool),
        "sandbox": lambda v: isinstance(v, bool),
        "network": lambda v: isinstance(v, bool),
    }
    for bot, x in every.items():
        if bot not in BOTS:
            return f"runners names {str(bot)[:40]}, and only these can run elsewhere: {', '.join(BOTS)}"
        x = {"use": x} if isinstance(x, str) else x
        if not isinstance(x, dict) or "use" not in x:
            return f"runners.{bot} must be {' or '.join(uses)}, or an object with `use`"
        theirs = {k for name, q in PROGRAMS.items() if name != str(x["use"]) for k in q.only}
        for k, v in x.items():
            if k not in checks or not checks[k](v) or k in theirs:
                return f"runners.{bot} has a setting that is unknown or wrong: {str(k)[:40]}"
    if any(settings(p, bot) for bot in BOTS) and inside.on(p):
        return "runners cannot be used for a project whose bots work in a container (container.bots)"
    return ""


def find(sw, program):
    """The program, or nothing. SWARM_CLAUDE and the like name another file, which the tests use."""
    named = os.environ.get(f"SWARM_{program.name.upper()}")
    return (named if Path(named).is_file() else None) if named else shutil.which(program.binary, path=sw.ENV["PATH"])


def missing(sw, program, chosen):
    """Why a bot with these settings cannot start on this computer, or nothing."""
    file = find(sw, program)
    if not file:
        return f"{program.title} (`{program.binary}`) was not found"
    stat = os.stat(file)
    key = (file, stat.st_mtime_ns, stat.st_size)
    if key not in CHECKED:
        try:
            r = subprocess.run([file, "--version"], env=sw.CLEAN_ENV, capture_output=True, text=True, timeout=30)
            found = re.search(r"(\d+)\.(\d+)\.(\d+)", r.stdout)
        except (OSError, subprocess.TimeoutExpired):
            found = None
        # a failure too is kept, so that a program that hangs holds up a pass only once
        CHECKED[key] = tuple(map(int, found.groups())) if found else None
    if not CHECKED[key]:
        return f"{program.title} did not say which version it is"
    if CHECKED[key] < program.oldest:
        said, need = (".".join(map(str, v)) for v in (CHECKED[key], program.oldest))
        return f"{program.title} {said} is installed, and {need} or newer is needed"
    why = program.lacking(sw, chosen)
    if why:
        return why
    lacks = [x for x in program.needs(sw, chosen) if not shutil.which(x, path=sw.ENV["PATH"])]
    return f"{program.title} needs {' and '.join(lacks)} here, which was not found" if lacks else ""


def not_ready(sw, p):
    """Why a bot of this project that runs elsewhere could not start now, or nothing."""
    if wrong(p):
        return ""  # said on its own, as a fault of the settings
    used = [x for x in (settings(p, bot) for bot in BOTS) if x]
    why = next(filter(None, (missing(sw, PROGRAMS[x["use"]], x) for x in used)), "")
    closed = dict.fromkeys(PROGRAMS[x["use"]] for x in used if x.get("sandbox", True))
    return why or next(filter(None, (program.unsafe(sw, p) for program in closed)), "")


# ---------- the git folder ----------
def git_folder(sw, workdir):
    """(the git folder that all checkouts of the repo share, as git says, and why its refs cannot be closed to commands).
    No folder is a reason too: it is never taken to mean that there is nothing to close."""
    why = "git cannot say where the git folder of the repo is, so `main` cannot be locked against a bot's commands"
    try:
        r = sw.sh(["git", "rev-parse", "--git-common-dir"], cwd=workdir)
    except OSError:  # the folder is not there
        return "", why
    if r.returncode or not r.stdout.strip():
        said = r.stderr.strip()[-200:]
        return "", f"{why} ({said})" if said else why
    git = os.path.realpath(os.path.join(workdir, r.stdout.strip()))
    kept = sw.sh(["git", "rev-parse", "--show-ref-format"], cwd=workdir).stdout.strip()
    if kept not in ("files", "reftable"):  # a git older than 2.45 says the option back
        kept = sw.sh(["git", "config", "--file", f"{git}/config", "extensions.refstorage"]).stdout.strip()
    if kept == "reftable":
        return git, "the repo keeps its refs as reftable, so `main` cannot be locked against a bot's commands"
    # git reads another folder for its settings if this file says so, and a bot's command could have written it
    other = Path(workdir, ".git", "commondir")
    if other.is_file() and other.read_text(errors="replace").strip() not in (".", "./"):
        return git, f"{other} points git at another folder. If you did not write it, delete it"
    return git, ""


def gitlinks(sw, cwd, *asked):
    """(mode, path) of what `git ls-files -s` or `git ls-tree` lists. Neither runs anything that a repo names."""
    try:
        r = sw.sh(["git", *asked], cwd=cwd, timeout=300)
    except UnicodeDecodeError:  # a name need not be UTF-8
        given = {"cwd": cwd, "env": sw.ENV, "capture_output": True, "text": True, "errors": "surrogateescape"}
        r = subprocess.run(["git", *asked], timeout=300, **given)
    if r.returncode:
        raise RuntimeError(f"git could not list the files in {cwd}: {r.stderr.strip()[-200:]}")
    return [(x.split(" ", 1)[0], x.split("\t", 1)[1]) for x in r.stdout.split("\0") if "\t" in x]


def submodules(sw, workdir, main):
    """Why a sandbox cannot be trusted with this repo, if it has submodules. Their settings are in the git folder, where a
    bot's commands may write, and git runs programs that they name."""
    for base in (f"origin/{main}", "HEAD"):
        try:
            commit = sw.sh(["git", "rev-parse", "--verify", "-q", f"{base}^{{commit}}"], cwd=workdir).stdout.strip()
            # a large tree takes a while, and what one commit holds never changes
            kept = sw.ROOT / "submodules" / commit
            if commit and kept.is_file():
                has = kept.read_text() == "yes"
            else:
                found = gitlinks(sw, workdir, "ls-tree", "-r", "-z", "--full-tree", commit or base)
                has = any(mode == "160000" or path == ".gitmodules" for mode, path in found)
                if commit:
                    create(kept, "yes" if has else "no")
        except (RuntimeError, OSError) as x:
            why = str(x)
            continue
        if has:
            return (
                "the repo has submodules. A bot's commands could change the settings of one, and git would run what "
                "they name outside the sandbox, so no bot with a sandbox works on this repo"
            )
        return ""
    return why


def pinned(sw, workdir, main):
    """The files in the git folder that a bot's commands may not write: the HEAD of the main checkout, `main`, and what
    the swarm last saw of `main` at the remote, which it measures a change against. A sandbox can only close a file that
    is there, so a branch that is only in `packed-refs` is written out first. `packed-refs` itself is left out, because it
    may be missing. Raises OSError if that cannot be done."""
    git, why = git_folder(sw, workdir)
    why = why or submodules(sw, workdir, main)
    if why:
        raise OSError(why)
    out = [os.path.join(git, "HEAD")]
    for name in (f"refs/heads/{main}", f"refs/remotes/origin/{main}"):
        f = Path(git, name)
        if not f.is_file():
            write_out(sw, workdir, name, f)
        if f.is_file():
            out.append(str(f))
    # What the remote holds: git writes a ref as a new file, and a sandbox that closed only the old file leaves the new
    # one open. A closed folder stays closed. Then of the main checkout: its index, in which a repo inside the item's
    # folder could be named, and what says where git finds its settings and what it does with files. A sandbox can only
    # close a file that is there.
    os.makedirs(os.path.join(git, "refs/remotes"), exist_ok=True)
    out.append(os.path.join(git, "refs/remotes"))
    if os.path.isfile(os.path.join(git, "index")):
        out.append(os.path.join(git, "index"))
    with pinning(sw):
        record = made(sw, git)
        for name_, text in MADE.items():
            f = Path(git, name_)
            if not f.exists():
                kept = sw.load(record, {"git": git, "made": []})
                sw.save(record, {"git": git, "made": sorted({*kept["made"], name_})})  # noted before it is made
                create(f, text)
            out.append(str(f))
    return out


@contextlib.contextmanager
def pinning(sw):
    """One at a time: the scheduler and the programs of all cards make and remove the same files."""
    (sw.ROOT / "pinned").mkdir(exist_ok=True)
    with open(sw.ROOT / "pinned/lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def made(sw, git):
    """Where it is noted which of the files in this git folder are ours."""
    return sw.ROOT / "pinned" / f"{hashlib.sha256(git.encode()).hexdigest()[:32]}.json"


def unpin(sw, done=""):
    """Remove the files that `pinned` has made, in each repo where no bot with a sandbox works any more, if they still say
    what we wrote. `done` is a card whose program calls this when its own bot has ended."""

    def at_work(c):
        run = c["runs"][-1] if c["runs"] and c["id"] != done else None
        if not run or not c["settings"].get("sandbox", True) or c["settings"]["use"] != Claude.name:
            return False
        if run.get("pid") and sw.still(run["pid"], path(sw, c["id"], "pid")):
            return True
        return c["status"] == "running" and bool(leftovers(sw, c["id"], c["workdir"]))

    if not any((sw.ROOT / "pinned").glob("*.json")):
        return
    with pinning(sw):
        busy_in = {git_folder(sw, c["workdir"])[0] for c in every(sw) if at_work(c)}
        for record in (sw.ROOT / "pinned").glob("*.json"):
            kept = sw.load(record, {"git": "", "made": []})
            if kept["git"] in busy_in:
                continue
            for name_ in kept["made"]:
                f = Path(kept["git"], name_)
                if f.is_file() and not f.is_symlink() and f.read_bytes() == MADE[name_].encode():
                    f.unlink()
            record.unlink()


def create(f, text):
    """A new file, whole from the start, and never over one that is there."""
    f.parent.mkdir(parents=True, exist_ok=True)
    new = f.with_name(f"{f.name}.{os.getpid()}.swarm")
    new.write_text(text)
    try:
        with contextlib.suppress(FileExistsError):
            os.link(new, f)
    finally:
        new.unlink()


def write_out(sw, workdir, name, f):
    """The loose file of a ref that is only packed, written the way git writes one: under its lock, so that no change of
    git's is written over."""

    def commit():
        r = sw.sh(["git", "rev-parse", "--verify", "--quiet", name], cwd=workdir)
        return "" if r.returncode else r.stdout.strip()

    if not commit():
        return  # there is no such branch
    f.parent.mkdir(parents=True, exist_ok=True)
    lock = Path(f"{f}.lock")
    try:
        held_by_us = open(lock, "x")  # fails while git, or a run of git that was killed, holds it
    except FileExistsError:
        raise OSError(
            f"{lock} is there, which git makes while it changes a branch. If no git is running, delete that file"
        ) from None
    with held_by_us as out:
        try:
            sha = commit()
            if sha and not f.exists():
                out.write(sha + "\n")
                out.flush()
                os.replace(lock, f)
                return
        except BaseException:
            lock.unlink(missing_ok=True)
            raise
    lock.unlink(missing_ok=True)


def unlockable(sw, p):
    """Why `main` of this project's repo cannot be closed to commands, or nothing."""
    if not p.get("repo"):
        return ""
    repo = str(Path(p["repo"]).expanduser())
    why = git_folder(sw, repo)[1] or submodules(sw, repo, p.get("main", "main"))
    if why:
        return why
    why = unfit_hooks(sw, repo, p.get("main", "main"))
    return why and f"{why}, so no bot with a sandbox works on this repo. {REMEDY}"


# ---------- repos inside the folder of an item ----------
def seen_by_a_bot(sw, wt):
    """The note that a bot with a sandbox has worked in this folder."""
    path = os.path.abspath(wt)  # the folder itself, also when something has put a link in its place
    path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    return sw.ROOT / "sandboxed" / hashlib.sha256(path.encode()).hexdigest()[:32]


def as_git_made_it(sw, wt):
    """Whether the `.git` of the folder of an item is still the file that says where git keeps it."""
    dot = Path(wt, ".git")
    if dot.is_symlink() or not dot.is_file():
        return False
    said = dot.read_text(errors="replace")
    if not said.startswith("gitdir: "):
        return False
    kept = os.path.dirname(os.path.realpath(os.path.join(wt, said[len("gitdir: ") :].rstrip("\n"))))
    top = os.path.realpath(wt)
    for q in sw.projects().values():
        repo = os.path.realpath(Path(q.get("repo") or "/nonexistent").expanduser())
        if top == os.path.join(repo, ".worktrees", os.path.basename(top)):
            common = git_folder(sw, repo)[0]
            return not common or kept == os.path.join(common, "worktrees")
    return os.path.basename(kept) == "worktrees"


def nested(sw, wt):
    """Takes the `.git` out of each repo that was put inside a folder where a sandboxed bot has worked, and says which, or
    nothing. A repo in the folder has settings of its own, and git runs the programs that they name, in `status`, `diff`
    and `add`, outside the sandbox and with the owner's tokens. So every step that uses the folder after a bot starts
    with this, before any of those. It raises if that cannot be done."""
    if not seen_by_a_bot(sw, wt).exists():
        return ""
    if os.path.islink(wt):
        os.unlink(wt)
        raise RuntimeError(f"the bot put a link in place of its folder {wt}. I took the link away")
    if not Path(wt).is_dir():
        return ""
    if not as_git_made_it(sw, wt):  # git would take its settings from there, or from the checkout around the folder
        raise RuntimeError(f"Delete {wt} by hand: its .git is not what git made there")
    try:
        found = gitlinks(sw, wt, "ls-files", "-s", "-z") + gitlinks(
            sw, wt, "ls-tree", "-r", "-z", "--full-tree", "HEAD"
        )
    except RuntimeError as x:  # a bot can write into the index of its folder, and then only a person can go on
        raise RuntimeError(f"Delete {wt} by hand: {x}") from None
    links = {path for mode, path in found if mode == "160000"}
    top = os.path.realpath(wt)
    for q in sw.projects().values():
        repo = os.path.realpath(Path(q.get("repo") or "/nonexistent").expanduser())
        if top != os.path.join(repo, ".worktrees", os.path.basename(top)):
            continue
        with contextlib.suppress(RuntimeError):  # without a `main` to compare with, every one counts
            main = gitlinks(sw, wt, "ls-tree", "-r", "-z", "--full-tree", f"origin/{q.get('main', 'main')}")
            links -= {path for mode, path in main if mode == "160000"}  # no bot put these there
        # the owner's own git looks into one that the index of the main checkout names
        here = os.path.relpath(top, repo) + "/"
        named = gitlinks(sw, repo, "ls-files", "-s", "-z")
        links |= {path[len(here) :] for mode, path in named if mode == "160000" and path.startswith(here)}
    for path in links:
        folder = os.path.join(top, path)
        if os.path.realpath(folder) != folder or not os.path.isdir(folder):
            continue  # there is a link on the way, and git does not look behind one
        os.chmod(folder, os.stat(folder).st_mode | 0o700)
        inner = os.path.join(folder, ".git")
        if os.path.isdir(inner) and not os.path.islink(inner):
            shutil.rmtree(inner)
        elif os.path.lexists(inner):
            os.unlink(inner)
    if not links:
        return ""
    names = ", ".join(sorted(links))[:300]
    return (
        f"the bot put another git repository inside the folder ({names}). git runs the programs that the settings of "
        "such a repository name, so I removed its `.git`. Take it out with `git rm --cached` and commit plain files"
    )


def within(path, top):
    return path == top or path.startswith(top + os.sep)


def ask_git(sw, at, *a):
    """git's answer in `at`, with no hook of the settings switched off."""
    given = {"cwd": at, "env": sw.ENV, "capture_output": True, "text": True, "errors": "surrogateescape"}
    return subprocess.run(["git", *a], timeout=60, **given)


def common_folder(sw, at):
    """The real path of the git folder that git uses in `at`, or nothing."""
    r = ask_git(sw, at, "rev-parse", "--git-common-dir")
    return "" if r.returncode else os.path.realpath(os.path.join(at, r.stdout.rstrip("\n")))


def set_hooks_open(sw, at, folders, closed, ran):
    """Why a hook of the git settings, for one of the events that `ran` picks, could run what a bot writes, or nothing."""
    common = common_folder(sw, at)
    for name, (cmd, events) in hook_settings(sw, at).items():
        if ran(set(events)) and reaches(cmd, folders, closed, common):
            return (
                f"git runs `{cmd[:100]}` for the hook `{name[:40]}` of your git settings, which a bot's commands could "
                "change"
            )
    return ""


def hooks_folder(sw, at, mine):
    """(the folder that git takes hooks from when it works in `at`, the git folder, why git cannot say). A relative
    `core.hooksPath`, as husky sets it, is taken from `mine`. With none set, the folder is git's own."""
    named, common = ask_git(sw, at, "config", "--type=path", "--get", "core.hooksPath"), common_folder(sw, at)
    if named.returncode not in (0, 1) or not common:
        said = named.stderr.strip()[-200:]
        return "", common, f"git cannot say where the hooks of the repo are ({said})"
    if named.returncode:
        return os.path.join(common, "hooks"), common, ""
    if named.stdout.rstrip("\n") == "":  # git runs no hook then
        return os.devnull, common, ""
    return os.path.join(os.path.abspath(mine), named.stdout.rstrip("\n")), common, ""


def bot_writes(path, common, tops):
    """Whether a bot's commands could change what is at `path`: it lies in one of `tops`, where bots write, or in the git
    folder `common` and not among its hooks, which the sandbox closes. A link counts where it lies and where it leads."""
    if os.path.realpath(path) == os.path.join(common, "hooks"):
        return False
    for top in tops:
        top = os.path.abspath(top)
        if within(os.path.normpath(path), top) or within(os.path.realpath(path), os.path.realpath(top)):
            return True
    return within(os.path.realpath(path), common) and not within(os.path.realpath(path), os.path.join(common, "hooks"))


def open_hooks(sw, at, mine):
    """Why a bot's commands could change the hooks that git runs when it works in the folder `at`, or nothing. A bot
    writes in the git folder, for its commits, and in the folder of its item, `mine`."""
    why = set_hooks_open(sw, at, [at, mine], [mine], lambda events: events - NOT_BY_CODE)
    if why:
        return why
    hooks, common, why = hooks_folder(sw, at, mine)
    if why or not bot_writes(hooks, common, [mine]):
        return why
    return f"git runs the hooks of the repo from {os.path.normpath(hooks)}, which a bot's commands could change"


def hooks_value(sw, repo):
    """`core.hooksPath` as the owner has it, or None if it is not set."""
    r = ask_git(sw, repo, "config", "--type=path", "--get", "core.hooksPath")
    return None if r.returncode else r.stdout.rstrip("\n")


def top_of(folder):
    """All that belongs to a relative folder of hooks: itself, or for husky 9's `_` the folder that it lies in."""
    return os.path.dirname(folder) or "." if os.path.basename(folder) == "_" else folder


def prefixes(path):
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]


def owners_hooks(sw, repo, main="main"):
    """(the hooks folder as the owner's settings name it, why it cannot serve). The sandbox closes the owner's checkout
    to bots, so what git does not track is taken from there. A relative `core.hooksPath` is a folder of each checkout,
    and what is tracked in it is taken from `main`."""
    hooks, common, why = hooks_folder(sw, repo, repo)
    if why:
        return "", why
    hooks = os.path.normpath(hooks)
    if hooks == os.devnull:
        return hooks, ""
    # all of a folder in the git folder is refused, but for git's own
    own = os.path.realpath(hooks) == os.path.join(common, "hooks")
    if not own and (within(os.path.realpath(hooks), common) or bot_writes(hooks, common, [f"{repo}/.worktrees"])):
        return "", f"git runs the hooks of the repo from {hooks}, which a bot's commands could change"
    named = hooks_value(sw, repo)
    if own or not named or os.path.isabs(named):
        return hooks, ""
    if {"..", ".git"} & set(named.split("/")):
        return "", f"core.hooksPath is {named}, which goes through `..` or `.git`. Name the folder itself"
    folder = os.path.normpath(named)
    if top_of(folder) == ".":
        return (
            "",
            f"core.hooksPath is {named}, so the whole repo would be your hooks. Keep them in a folder of their own",
        )
    for path in prefixes(folder):
        r = ask_git(sw, repo, "ls-tree", "-z", f"origin/{main}", "--", path)
        if r.returncode:
            return "", f"git cannot say what origin/{main} has at {path} ({r.stderr.strip()[-200:]})"
        here = os.path.join(repo, path)
        above, name = os.path.split(here)
        if os.path.lexists(here) and name not in os.listdir(above):  # a disk that does not mind case
            return (
                "",
                f"core.hooksPath is {named}, and {path} is spelled otherwise on the disk. Spell it as it is there",
            )
        if r.stdout.startswith("120000") or os.path.islink(here):
            return "", f"core.hooksPath is {named}, and {path} on the way is a link. Name the folder that it leads to"
    top = top_of(folder)
    said = ask_git(sw, repo, "ls-tree", "-r", "-z", f"origin/{main}", "--", top)
    if said.returncode:
        return "", f"git cannot say what origin/{main} has in {top} ({said.stderr.strip()[-200:]})"
    link = next((x.split("\t", 1)[1] for x in said.stdout.split("\0") if x.startswith("120000")), "")
    here = os.path.join(repo, top)
    if not link and os.path.isdir(here):  # also what git does not track
        link = next((os.path.relpath(x, repo) for x in files_below(here) if os.path.islink(x)), "")
    if link:
        return "", (
            f"core.hooksPath is {named}, and {link} is a link. Your push gate may hold no link: in its place, put a "
            "small file that runs the other one"
        )
    # the loop ends with the folder itself
    if not r.stdout and not os.path.isdir(hooks):
        return "", (
            f"git is to take hooks from {named}, and your checkout {repo} has no such folder. Install the hooks there "
            "(husky: `npm install`)"
        )
    return hooks, ""


def unfit_hooks(sw, repo, main="main"):
    """Why no bot with a sandbox can work on this repo for its hooks, or nothing. Each item has its folder in
    `.worktrees`, and they are all alike to this question."""
    items = os.path.join(repo, ".worktrees")
    any_ = os.path.join(items, "swarm-any")
    why = set_hooks_open(sw, repo, [repo, any_, items], [any_, items], lambda events: events - NOT_BY_CODE)
    try:
        return why or owners_hooks(sw, repo, main)[1]
    except OSError as x:  # also a file that went away while the folder was read. The next pass looks again
        return f"the git hooks of the repo cannot be read ({x})"


def hook_settings(sw, at):
    """{name: (command, events)} of the hooks that git 2.54 and newer takes from its settings, as it says in `at`. One
    that is switched off is left out. An older git runs none of them."""
    if not os.path.isdir(at):
        return {}
    asked = ["git", "config", "-z", "--get-regexp", r"^hook\..*\.(command|event|enabled)$"]
    r = subprocess.run(asked, cwd=at, env=sw.ENV, capture_output=True, text=True, errors="surrogateescape", timeout=60)
    found = {}
    for key, _, value in (x.partition("\n") for x in r.stdout.split("\0") if x):
        name, _, what = key[len("hook.") :].rpartition(".")
        hook = found.setdefault(name, {"command": "", "events": [], "enabled": ""})
        if what == "event":
            hook["events"] = [*hook["events"], value] if value else []  # an empty one clears the list
        else:
            hook[what] = value
    return {
        name: (x["command"], x["events"])
        for name, x in found.items()
        if name and x["enabled"].lower() not in ("false", "no", "off", "0")
    }


def reaches(cmd, folders, closed, common):
    """Whether a hook's command could run a file that a bot writes: a relative path, a word that names a file in one of
    `folders`, or a whole path to where bots write, which is `closed` and the git folder `common` but for its hooks."""
    if re.search(r"\$\{?PWD\b|\bpwd\b|--show-toplevel", cmd):
        return True
    for word in re.split(r"""[\s;&|()<>"'`=]+""", cmd):
        if not word or word.startswith(("-", "$")) or "://" in word:
            continue
        path = os.path.expanduser(word)
        if os.path.isabs(path):
            if bot_writes(path, common, closed):
                return True
        elif "/" in word or any(os.path.isfile(os.path.join(top, word)) for top in folders):
            return True
    return False


def switched_off(names, env, more=()):
    """This environment for git, with these hooks of the settings switched off, and `more` settings."""
    pairs = [*more, *((f"hook.{name}.enabled", "false") for name in names)]
    if not pairs:
        return env
    n = int(env.get("GIT_CONFIG_COUNT") or 0)
    given = {f"GIT_CONFIG_KEY_{n + k}": key for k, (key, _) in enumerate(pairs)}
    given.update({f"GIT_CONFIG_VALUE_{n + k}": value for k, (_, value) in enumerate(pairs)})
    return {**env, **given, "GIT_CONFIG_COUNT": str(n + len(pairs))}


def handed_over(summary):
    """Whether a builder that says `blocked` has handed over finished work. Hermes tells every worker to end coding work
    by blocking for review."""
    return bool(re.match(r"\W*review.required", summary or "", re.I))


def without_hooks(sw, cmd, cwd):
    """(command, environment) for git or gh. Where a sandboxed bot has worked, a hooks folder that it could have written
    is not used: git would run those files outside the sandbox and with the owner's tokens. With husky that is every git
    command of the swarm in such a folder. A push of one runs no hook at all: `push` has run the owner's gate by then."""
    if not isinstance(cmd, list) or cmd[:1] not in (["git"], ["gh"]):
        return cmd, sw.ENV
    at = folder = os.path.join(cwd or ".", cmd[2]) if cmd[1:2] == ["-C"] else cwd or "."
    if cmd[1:3] == ["worktree", "add"]:  # its hooks are those of the folder that it makes
        folder = next((x for x in cmd[3:] if not x.startswith("-")), at)
    mine = os.path.join(at, folder)
    off = f"core.hooksPath={os.devnull}"
    asked = any(x.startswith("core.hooksPath=") for x in cmd)  # the caller says itself which hooks run
    if not asked and (not seen_by_a_bot(sw, mine).exists() or not open_hooks(sw, at, mine)):
        return cmd, sw.ENV
    names = hook_settings(sw, at)
    if cmd[0] == "git":
        return cmd if asked else ["git", "-c", off, *cmd[1:]], switched_off(names, sw.ENV)
    return cmd, switched_off(names, sw.ENV, [("core.hooksPath", os.devnull)])  # gh runs git itself


# ---------- the push gate ----------
# It stands in the place of the gate in a dry run, and writes down what git gives a pre-push hook.
NOTE = """#!/bin/sh
{ printf '%s\\0' "$1" "$2" "$GIT_DIR" "$GIT_EXEC_PATH" "$PATH" && cat && printf '\\0'; } >> "$0.got"
"""


class Unfit(Exception):
    """Why the owner has to act before anything is pushed."""


def push(sw, p, wt, args, timeout, again=False):
    """`git push` with `args`, which name the remote and what goes there, from the folder of an item. Gives (why the
    owner has to act first and nothing is pushed, what came of it, whether it was the gate that failed). With `again`, a
    gate that fails is run once more without the change, to see whose fault it is.

    Where a bot with a sandbox has worked, the folder holds what the bot wrote, and a hook that runs `make` or `npm`
    runs that. So the owner's pre-push gate runs by itself first, without tokens, and then the push runs no hook. With
    `"gate": true` in `container` it runs so too, wherever the bot worked, and in a container. That can raise `Stopped`."""
    if not seen_by_a_bot(sw, wt).exists() and not container.gated(p):
        return "", sw.sh(["git", "push", *args], cwd=wt, timeout=timeout), False
    try:
        return gated_push(sw, p, wt, args, timeout, again)
    except (Unfit, OSError, RuntimeError, subprocess.SubprocessError) as x:
        return f"{x}. So nothing is pushed", None, False


def gated_push(sw, p, wt, args, timeout, again):
    end = time.monotonic() + timeout  # for all parts together
    left = lambda: max(1, end - time.monotonic())  # noqa: E731
    gate, file, folder = owners_gate(sw, p, wt)
    boxed = container.gated(p)
    told, dry = would_push(sw, wt, args, left())  # this first, so that a `main` that moved is seen as that
    if dry.returncode:
        return "", hidden(dry, told), False
    if not told:
        raise Unfit("git did not say what it would push, so your push gate cannot be run")
    refs = {}  # what goes where, in git's own words
    for call in told:
        for line in os.fsdecode(call[5]).splitlines():
            local, oid, ref, _ = line.split(" ")
            refs[ref] = (local, "" if local == "(delete)" else oid)

    def heads():
        names = ["HEAD", *sorted({local for local, oid in refs.values() if oid})]
        said = [ask_git(sw, wt, "rev-parse", "--symbolic-full-name", "HEAD").stdout]
        return said + [ask_git(sw, wt, "rev-parse", "--verify", "-q", x).stdout for x in names]

    def once(calls, left):
        """The first of the gate's runs that failed, or None."""
        sw.cleanup.stop_processes(sw, wt)  # nothing may change the files from here to the end of the gate
        before, failed = heads(), None
        with in_place(sw, p, wt, folder):
            runs = file and os.path.isfile(os.path.join(wt, file)) and os.access(os.path.join(wt, file), os.X_OK)
            cmds = [*gate, *([shlex.quote(file)] if runs else [])]  # git ignores one that it cannot run
            mounts = []
            if boxed and cmds:
                mounts = hook_mounts(sw, wt, file) if runs else []
                container.begin(sw, p, wt)  # before the first run: is Docker there, and is nothing left running
            for call in calls if cmds else []:
                if boxed:
                    r = container.run(sw, p, boxed_gate(cmds, call), wt, left, mounts=mounts)
                else:
                    r = run_gate(sw, wt, cmds, call, left())
                if r.returncode:
                    failed = r
                    break
        sw.cleanup.stop_processes(sw, wt)
        if heads() != before:
            raise Unfit("your pre-push gate moved HEAD or the branch that it was to check")
        return failed

    head = ask_git(sw, wt, "rev-parse", "HEAD").stdout.strip()
    status = sw.git(wt, "status", "--porcelain", "--untracked-files=normal")  # whatever a setting says
    clean = not status.returncode and not status.stdout.strip()

    def swept():  # what a gate that failed left, in a folder that held nothing outside its commit before
        if clean:
            sw.git(wt, "reset", "-q", "--hard", head)
            sw.git(wt, "clean", "-q", "-f", "-d")

    failed = once(told, left)
    if failed:
        how = "in the container" if boxed else "without the tokens of your environment"
        failed.stderr += f"\n(The swarm ran this pre-push gate by itself, {how}.)"
        swept()
        late = failed.returncode == 124
        if again and clean and not late and not sw.docker_off(failed.stdout + failed.stderr):
            if fails_without(sw, p, wt, head, told, once, timeout):
                where = (
                    "It ran in the container, with only what the image has"
                    if boxed
                    else "It runs without the tokens of your environment"
                )
                why = f"your pre-push gate fails also without this change, so no bot is to blame. {where}. So nothing is pushed"
                swept()
                return why, hidden(failed, told), True
            swept()
        return "", hidden(failed, told), True
    if not refs:
        return "", hidden(dry, told), False
    remote = next(x for x in args if not x.startswith("-"))
    options = [x for x in args if x.startswith("-") and x not in ("-u", "--set-upstream")]
    # the commits that the gate saw, and not what their names may lead to by now
    specs = [f"{oid}:{ref}" for ref, (_, oid) in refs.items()]
    cmd = ["git", "-c", f"core.hooksPath={os.devnull}", "push", "--no-follow-tags", *options, remote, *specs]
    r = sw.sh(cmd, cwd=wt, timeout=left())
    if not r.returncode and {"-u", "--set-upstream"} & set(args):
        head = "refs/heads/"
        for ref, (local, _) in refs.items():
            if local.startswith(head) and ref.startswith(head):  # if this cannot be set, nothing is lost
                sw.sh(["git", "branch", "-q", f"--set-upstream-to={remote}/{ref[len(head) :]}", local[len(head) :]], wt)
    return "", hidden(r, told), False


def fails_without(sw, p, wt, head, told, once, timeout):
    """Whether the gate fails also when the branch is where it began, and the lines that it is given say so, as for a new
    branch. False too if that cannot be seen: then the bot has the failure, as it has without a second run."""
    end = time.monotonic() + timeout  # the same limit again
    try:
        fork = ask_git(sw, wt, "merge-base", f"origin/{p.get('main', 'main')}", head).stdout.strip()
        if not fork:
            return False
        calls = []
        for call in told:
            lines = (x.split(b" ") for x in call[5].splitlines())
            lines = (b"%s %s %s %s\n" % (x[0], fork.encode(), x[2], b"0" * len(fork)) for x in lines)
            calls.append((*call[:5], b"".join(lines)))
        with sw.steps.at_fork(sw, wt, fork):
            again = once(calls, lambda: max(1, end - time.monotonic()))
        return bool(again) and again.returncode != 124
    except (Unfit, OSError, RuntimeError, subprocess.SubprocessError):
        if ask_git(sw, wt, "rev-parse", "HEAD").stdout.strip() != head:
            raise  # the branch is not where it was
        return False


def would_push(sw, wt, args, timeout):
    """(what git would give the pre-push hook of this push, once for each URL that it pushes to, the dry run)."""
    with tempfile.TemporaryDirectory(dir=sw.ROOT, prefix="gate-") as d:
        note = Path(d, "pre-push")
        note.write_text(NOTE)
        note.chmod(0o700)
        r = sw.sh(["git", "-c", f"core.hooksPath={d}", "push", "--dry-run", *args], cwd=wt, timeout=timeout)
        got = Path(f"{note}.got")
        said = got.read_bytes().split(b"\0")[:-1] if got.exists() else []
    return [tuple(said[k : k + 6]) for k in range(0, len(said), 6)], r


def run_gate(sw, wt, gate, call, timeout):
    """The owner's gate for one URL, in the folder of the item and in the environment of the project's checks, with the
    arguments, the input and the variables of git. All of it runs, also after one hook has failed, as git does."""
    name, url, git_dir, exec_path, path, lines = (os.fsdecode(x) for x in call)
    with tempfile.TemporaryDirectory(dir=sw.ROOT, prefix="gate-") as d:
        given = Path(d, "refs")
        given.write_bytes(os.fsencode(lines))
        words = f"{shlex.quote(name)} {shlex.quote(url)} < {shlex.quote(str(given))}"
        script = "".join(f"{cmd} {words} || rc=$?\n" for cmd in gate)
        env = {"GIT_PREFIX": "", "GIT_EXEC_PATH": exec_path, "PATH": path}
        env.update({"GIT_DIR": git_dir} if git_dir else {})
        return sw.sh_alone(f"rc=0\n{script}exit $rc", wt, timeout, env)


def boxed_gate(gate, call):
    """`run_gate` as one command for a container: git's folder and the arguments, and the lines on a pipe, so that no
    file has to be mounted for them. The image has its own `PATH` and git. A URL loses what it holds to sign in with."""
    name, url, git_dir, _, _, lines = (os.fsdecode(x) for x in call)
    words = " ".join(shlex.quote(re.sub(r"://[^/?#]*@", "://", x)) for x in (name, url))
    env = "export GIT_PREFIX=" + (f" GIT_DIR={shlex.quote(git_dir)}" if git_dir else "")
    script = "".join(f"printf %s {shlex.quote(lines)} | {cmd} {words} || rc=$?\n" for cmd in gate)
    return f"{env}\nrc=0\n{script}exit $rc"


def hook_mounts(sw, wt, file):
    """What a container needs besides, to run the hook `file`. One with a relative path is in the copy of the folder, and
    one in git's own folder of hooks is there too. Any other file is mounted alone, read-only, at the same path."""
    if not os.path.isabs(file):
        return []
    kept, real = os.path.join(common_folder(sw, wt), "hooks"), os.path.realpath(file)
    there = within(file, kept)
    if there and within(real, kept):
        return []
    at = real if there else file  # a link in git's folder leads to where it leads
    if re.search(r'[,"\n]', real + at):
        raise Unfit(f"your pre-push hook {file} has a comma or a quote in its path, and cannot be given to a container")
    return [(real, at, ",readonly")]


def owners_gate(sw, p, wt):
    """(the commands of the owner's pre-push hooks of the settings, in git's order, the file of the gate as git starts it
    or "", the relative folder whose files must be put in place first or ""). All from the owner's settings."""
    repo = str(Path(p["repo"]).expanduser())
    items = os.path.join(repo, ".worktrees")
    asked = ("config", "-z", "--get-regexp", r"^(core\.hookspath|hook\..*)$")
    common = common_folder(sw, repo)
    if ask_git(sw, wt, *asked).stdout != ask_git(sw, repo, *asked).stdout or common_folder(sw, wt) != common:
        raise Unfit(
            f"git has other settings for hooks in {wt} than in your checkout {repo}, so your push gate cannot be run. "
            f"Compare `git config --show-origin --list` in both"
        )
    why = set_hooks_open(sw, repo, [repo, wt, items], [wt, items], lambda events: "pre-push" in events)
    if why:
        raise Unfit(f"{why}. Give its command a whole path outside the repo")
    main = p.get("main", "main")
    hooks, why = owners_hooks(sw, repo, main)
    if why:
        raise Unfit(why)
    gate = []
    named = {name: cmd for name, (cmd, events) in hook_settings(sw, repo).items() if "pre-push" in events}
    if named:  # git 2.54 and newer says which of them it runs, and in which order. An older git runs none
        r = ask_git(sw, wt, "hook", "list", "pre-push")
        if r.returncode not in (0, 1, 129):
            raise Unfit(f"git cannot say which pre-push hooks it runs ({r.stderr.strip()[-200:]})")
        for cmd in (named[x] for x in r.stdout.splitlines() if x in named):
            script = cmd + ' "$@"'  # as git runs it
            gate.append(f"/bin/sh -c {shlex.quote(script)} {shlex.quote(cmd)}")
    if hooks == os.devnull:
        return gate, "", ""
    value = hooks_value(sw, repo)
    own = os.path.realpath(hooks) == os.path.join(common, "hooks")
    if value is not None and not os.path.isabs(value) and not own:
        folder = os.path.normpath(value)
        if os.path.basename(folder) == "_" and not os.path.isfile(os.path.join(repo, folder, "pre-push")):
            above = f"{top_of(folder)}/pre-push"  # husky 9: what lies in `_` runs the file of that name one folder up
            tracked = ask_git(sw, repo, "ls-tree", "-z", f"origin/{main}", "--", above).stdout
            if tracked or os.path.exists(os.path.join(repo, above)):
                raise Unfit(f"husky's {folder}/pre-push is not there. Run `npm install` in your checkout {repo}")
        # the words of git, from which the hook learns where it is
        return gate, re.sub(r"^\./+", "", value) + "/pre-push", folder
    # git runs the same file in every checkout, by the same whole path
    file = f"{os.path.join(common, 'hooks') if value is None or not os.path.isabs(value) else value}/pre-push"
    if bot_writes(file, common, [items]):
        raise Unfit(f"your pre-push hook {file} leads to a file that a bot's commands could change. Move the file")
    return gate, file, ""


# ---------- the files of a gate in a relative folder ----------
# What is tracked is only compared. What is not tracked is changed for as long as the gate runs, and then put back.
def kept_by_git(sw, at, kind, oid):
    """What git keeps under this name, if it is what the name says. A bot can write in the git folder."""
    r = subprocess.run(["git", "cat-file", kind, oid], cwd=at, env=sw.ENV, capture_output=True, timeout=60)
    new = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
    if r.returncode or new(b"%s %d\0" % (kind.encode(), len(r.stdout)) + r.stdout).hexdigest() != oid:
        raise Unfit(f"git's {kind} {oid} of your push gate cannot be read, or is not what its name says")
    return r.stdout


def entries(sw, at, oid):
    """{name: (mode, object)} of one tree."""
    data, i, out, size = kept_by_git(sw, at, "tree", oid), 0, {}, len(oid) // 2
    while i < len(data):
        space = data.index(b" ", i)
        end = data.index(b"\0", space)
        mode = data[i:space].decode().zfill(6)
        out[os.fsdecode(data[space + 1 : end])] = (mode, data[end + 1 : end + 1 + size].hex())
        i = end + 1 + size
    return out


def tree(sw, at, commit, path):
    """{name: (mode, object)} of the files and links that `commit` has at `path` and below it. A file or link on the
    way there is given instead. Each object is checked, so that what is said of a commit is so."""
    mode, oid = "040000", kept_by_git(sw, at, "commit", commit).split(b"\n", 1)[0].split()[1].decode()
    parts = path.split("/")
    for n, part in enumerate(parts):
        mode, oid = entries(sw, at, oid).get(part, ("", ""))
        if mode != "040000":
            return {"/".join(parts[: n + 1]): (mode, oid)} if mode else {}
    out, todo = {}, [(path, oid)]
    while todo:
        folder, oid = todo.pop()
        for name, (mode, oid) in entries(sw, at, oid).items():
            if mode == "040000":
                todo.append((f"{folder}/{name}", oid))
            else:
                out[f"{folder}/{name}"] = (mode, oid)
    return out


def as_tracked(path, mode, data):
    """Whether the disk has what git keeps. Lines that end as on Windows are the same content."""
    if os.path.realpath(path) != path or not os.path.isfile(path):
        return False  # or there is a link in it or on the way
    if bool(os.stat(path).st_mode & stat.S_IXUSR) != (mode == "100755"):
        return False
    disk = Path(path).read_bytes()
    return disk == data or disk.replace(b"\r\n", b"\n") == data


def proven(sw, wt, head, main, top):
    """The names of the tracked files of the gate. At `top`, `head` has what `main` has, and the disk of `wt` has it."""
    want, have = tree(sw, wt, main, top), tree(sw, wt, head, top)
    if want != have:
        name = min(x for x in {*want, *have} if want.get(x) != have.get(x))
        base = ask_git(sw, wt, "merge-base", main, head).stdout.strip()
        if base and tree(sw, wt, base, top) == have:  # not the item's doing
            raise Unfit(
                f"main has changed {name} just now, and it is part of your push gate. Try the item again, which merges main"
            )
        raise Unfit(
            f"this item changes {name}, which is part of your push gate, so the gate of `main` cannot check it. Push "
            "the branch or take the change over by hand"
        )
    for name, (mode, oid) in want.items():
        if not as_tracked(os.path.join(wt, name), mode, kept_by_git(sw, wt, "blob", oid)):
            raise Unfit(
                f"{name} in {wt} is not as main has it. A file that goes through a git filter, such as one of "
                "git-lfs or git-crypt, cannot be part of a gate"
            )
    return set(want)


def untracked(root, at, tracked):
    """What is at `at` and holds nothing of `tracked`: files, links and folders, each as high up as can be."""
    full = os.path.join(root, at)
    if not os.path.lexists(full):
        return []
    folder, inside = os.path.isdir(full) and not os.path.islink(full), any(x.startswith(at + "/") for x in tracked)
    if folder and at in tracked or inside and not folder:
        raise Unfit(f"{full} is not a {'folder' if inside else 'file or link'}, as main has it")
    if not inside:
        return [] if at in tracked else [at]
    return [y for name in sorted(os.listdir(full)) for y in untracked(root, f"{at}/{name}", tracked)]


def moves(sw, wt):
    """Where it is noted what `in_place` changes in a folder."""
    return sw.ROOT / "moved" / seen_by_a_bot(sw, wt).name


@contextlib.contextmanager
def in_place(sw, p, wt, folder):
    """For as long as this is open, the gate's place in an item's folder has the untracked files of the owner's checkout,
    such as what husky generates, in place of the item's own. The tracked files are proven first, and stay. It raises if
    somebody else has put the folder back meanwhile, because the gate may then not have run as it should."""
    done, note = {}, moves(sw, wt)
    try:
        if folder:
            swap_in(sw, p, os.path.realpath(wt), top_of(folder), note, done)
        yield
        if folder and sw.load(note, None) != done:
            raise Unfit(f"something else put {wt} back while your push gate ran there, such as `swarm ui`")
    finally:
        put_back(sw, wt, done)


def swap_in(sw, p, wt, top, note, done):
    repo = os.path.realpath(Path(p["repo"]).expanduser())
    main = p.get("main", "main")
    head = ask_git(sw, wt, "rev-parse", "HEAD").stdout.strip()
    main = ask_git(sw, wt, "rev-parse", f"origin/{main}^{{commit}}").stdout.strip()  # closed to a bot's sandbox
    here = os.path.join(wt, top)
    if os.path.realpath(os.path.dirname(here)) != os.path.dirname(here):
        raise Unfit(f"there is a link on the way to {here}")
    tracked = proven(sw, wt, head, main, top)
    theirs = untracked(repo, top, tracked)
    # what your checkout tracks and `main` does not have is gone from `main`, or so a bot made it look
    still = set()
    for asked in (("ls-files", "-z"), ("ls-tree", "-r", "-z", "--name-only", "HEAD")):
        r = ask_git(sw, repo, *asked, "--", top)
        if r.returncode:
            raise Unfit(f"git cannot say what your checkout tracks ({r.stderr.strip()[-200:]})")
        still |= set(r.stdout.split("\0"))
    for full in (f for x in theirs for f in files_below(os.path.join(repo, x))):
        name = os.path.relpath(full, repo)
        if name in still:
            raise Unfit(f"your checkout {repo} still tracks {name}, which main does not. Run `git pull` there")
    mine = untracked(wt, top, tracked)
    missing = dict.fromkeys(x for name in theirs for x in prefixes(name)[:-1] if not os.path.isdir(os.path.join(wt, x)))
    aside = wt + ".aside"  # beside the folder, so that a move is one step
    moved = [[os.path.join(wt, x), os.path.join(aside, str(n))] for n, x in enumerate(mine)]
    added = [os.path.join(wt, x) for x in [*missing, *theirs]]
    done.update(aside=aside, moved=moved, added=added)
    sw.save(note, done)  # before the first change
    os.makedirs(aside, exist_ok=True)
    for path, to in moved:
        os.rename(path, to)
    for name in missing:
        os.mkdir(os.path.join(wt, name))
    for name in theirs:
        here, there = os.path.join(repo, name), os.path.join(wt, name)
        if os.path.isdir(here) and not os.path.islink(here):
            shutil.copytree(here, there, symlinks=True)
        else:
            shutil.copy2(here, there, follow_symlinks=False)


def put_back(sw, wt, done=None):
    """Undoes what `in_place` did to a folder, also after a crash at any step of it or of this. `done` is what it did, if
    it still knows: then this also works when somebody else was here first."""
    note = moves(sw, wt)
    done = sw.load(note, None) or done
    if not done:
        return

    def remove(path):
        if os.path.realpath(os.path.dirname(path)) != os.path.dirname(path):
            raise RuntimeError(f"there is a link on the way to {path}. Put the folder right by hand, and delete {note}")
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.unlink(path)

    sw.save(note, {**done, "undone": True})  # before the first change, so that who uses the folder sees it
    # a path that was to be moved, and is not aside, still holds what the item had there
    sources = {path for path, _ in done["moved"]}
    for path in reversed(done["added"]):
        if path not in sources:
            remove(path)
    for path, to in done["moved"]:
        if os.path.lexists(to):
            remove(path)
            os.rename(to, path)
    shutil.rmtree(done["aside"], ignore_errors=True)
    note.unlink(missing_ok=True)


def files_below(top):
    """The files and links below the folder `top`. No link is followed."""

    def fail(x):
        raise x

    out = []
    for folder, folders, files in os.walk(top, onerror=fail):
        out += [os.path.join(folder, x) for x in files]
        out += [os.path.join(folder, x) for x in folders if os.path.islink(os.path.join(folder, x))]
    return out


def hidden(r, told):
    """What git and the gate said, without what a URL of the remote holds to sign in with."""
    words = {}
    for call in told:
        m = re.match(r"(\w[\w+.-]*)://([^/?#]*)@", os.fsdecode(call[1]))
        if not m:
            continue
        user, _, password = m[2].partition(":")
        words[m[2] + "@"] = "[hidden]@"
        # a short plain name, such as `git`, would take out that word everywhere
        for part, least in ((password, 4), (user if m[1].lower().startswith("http") else "", 8)):
            words.update({x: "[hidden]" for x in (part, urllib.parse.unquote(part)) if len(x) >= least})
    out, err = r.stdout, r.stderr
    for word in sorted(words, key=len, reverse=True):
        out, err = out.replace(word, words[word]), err.replace(word, words[word])
    return subprocess.CompletedProcess(r.args, r.returncode, out, err)


# ---------- cards ----------
def ours(card):
    return isinstance(card, str) and bool(OWN.fullmatch(card))


def path(sw, card, end="json"):
    return sw.ROOT / "cards" / f"{card}.{end}"


@contextlib.contextmanager
def held(sw, card):
    """The card, for one reader and writer at a time: the scheduler, an extra pass and the bot's own program all write
    it. What is changed inside is saved. None if there is no such card."""
    with open(path(sw, card, "lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        c = sw.load(path(sw, card), None)
        yield c
        if c is not None:
            sw.save(path(sw, card), c)


FIELDS = (
    "id",
    "at",
    "board",
    "bot",
    "settings",
    "workdir",
    "main",
    "key",
    "runtime",
    "status",
    "result",
    "error",
    "runs",
)


def read(sw, card):
    """The card, or None if there is none or its file cannot be used."""
    try:
        c = sw.load(path(sw, card), None)
    except (OSError, ValueError):
        return None
    whole = isinstance(c, dict) and all(k in c for k in FIELDS) and isinstance(c["runs"], list)
    return c if whole and all(isinstance(r, dict) and "outcome" in r for r in c["runs"]) else None


def every(sw):
    found = (read(sw, f.stem) for f in (sw.ROOT / "cards").glob("run-*.json"))
    return sorted(filter(None, found), key=lambda c: c["at"])


def card(sw, card):
    """A card as `board_card` gives one of Hermes."""
    c = read(sw, card)
    if not c:
        return None
    keys = ("outcome", "summary", "error", "started", "ended")
    return {
        "status": c["status"],
        "result": c["result"],
        "error": c["error"],
        **({"infra": True} if c.get("infra") else {}),  # blocked, and nobody's fault
        "runs": [{k: r.get(k) for k in keys} for r in c["runs"]],
    }


def make(sw, p, title, assignee, workdir, key, runtime):
    """A new card that waits to be started, or the one that has this key already."""
    if not profile(sw, assignee, "SOUL.md").strip():
        raise Waits(f"{assignee} has no SOUL.md in Hermes, so it would run without its rules. Install it first.")
    for c in every(sw):
        if c["key"] == key and c["status"] != "archived":
            return c["id"]
    new = f"run-{secrets.token_hex(6)}"
    path(sw, new).parent.mkdir(parents=True, exist_ok=True)
    path(sw, new, "md").write_bytes(sw.card_file(key).read_bytes())  # a later card with this key cannot change it
    name = next((n for n, q in sw.projects().items() if q["board"] == p["board"]), "")
    item = Path(workdir).name.removeprefix("swarm-")
    found = re.fullmatch(r"(\d+)([smh]?)", runtime)
    seconds = int(found[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[found[2]] if found else 3600
    sw.save(
        path(sw, new),
        {
            "id": new,
            "at": time.time(),
            "board": p["board"],
            "title": title,
            "bot": assignee,
            "settings": settings(p, assignee),
            "workdir": str(workdir),
            "main": p.get("main", "main"),
            "shots": str(sw.ROOT / "jobs/ui" / f"{name}-{item}") if name else "",
            "key": key,
            "runtime": seconds,
            "status": "ready",
            "result": "",
            "error": "",
            "runs": [],
        },
    )
    return new


def command(sw, card, verb, args):
    """What `hermes kanban <verb>` does to a card of Hermes, done to one of ours."""
    if verb == "reclaim":
        reclaim(sw, card)
    else:
        with held(sw, card) as c:
            if c and verb == "complete":
                c.update(status="done", result=args[args.index("--summary") + 1])
            elif c and verb in ("block", "schedule", "unblock", "archive"):
                c["status"] = {"block": "blocked", "schedule": "scheduled", "unblock": "ready", "archive": "archived"}[
                    verb
                ]
    return subprocess.CompletedProcess([verb, card], 0, "", "")


def reclaim(sw, card):
    """Stop the bot that works on a card, and wait a moment for it."""
    with held(sw, card) as c:
        if not c or c["status"] != "running":
            return
        run, wt = c["runs"][-1], c["workdir"]
        run.update(outcome="reclaimed", ended=int(time.time()))
        c["status"] = "ready"
    pid = run.get("pid")
    line = sw.cleanup.processes(sw).get(pid, ("", "", "", ""))[3] if pid else ""
    if card in line.split():
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
        until = time.time() + 15
        while sw.alive(pid) and time.time() < until:
            time.sleep(0.1)
        if sw.alive(pid):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
    end_all(sw, card, wt)


def remove(sw, cards):
    for c in filter(ours, cards):
        for end in ("json", "md", "system.md", "schema", "settings", "lock", "pid", "err"):
            path(sw, c, end).unlink(missing_ok=True)
        (sw.ROOT / "jobs" / f"{c}.log").unlink(missing_ok=True)
        drop_temporary(c)
        drop_homes(sw, c)


def drop_homes(sw, cid):
    for program in PROGRAMS.values():
        program.drop(sw, cid)


def busy(sw):
    """The cards whose bot, or the program that watches it, is still there."""
    return [
        c["id"]
        for c in every(sw)
        if c["status"] == "running"
        and c["runs"]
        and (sw.still(c["runs"][-1].get("pid") or 0, path(sw, c["id"], "pid")) or leftovers(sw, c["id"], c["workdir"]))
    ]


# ---------- what it cost ----------
def tokens(sw, p, wt, bot):
    """What this bot has used on cards of ours in this folder, as `reports.read_tokens` counts it."""
    if not (sw.ROOT / "cards").is_dir():
        return {}
    wt = os.path.realpath(wt)
    got = [
        r["usage"]
        for c in every(sw)
        if c["bot"] == bot and c["board"] == p["board"] and os.path.realpath(c["workdir"]) == wt
        for r in c["runs"]
        if r.get("usage")
    ]
    return {"sessions": len(got), **{k: sum(u.get(k, 0) for u in got) for k in KINDS}} if got else {}


def model_of(sw, card):
    """The model of the last run of one of our cards, once it has said it."""
    c = read(sw, card) if ours(card) else None
    return next((r["model"] for r in reversed(c["runs"]) if r.get("model")), "") if c else ""


# ---------- processes ----------
def marked(sw, card, table):
    """Programs that carry the card's id in their environment. A bot's commands get it from the bot, also one that has
    put itself in the background in a session of its own."""
    mark = f"HERMES_KANBAN_TASK={card}"
    if Path("/proc/self/environ").exists():
        out = set()
        for pid in table:
            with contextlib.suppress(OSError):
                if mark.encode() in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                    out.add(pid)
        return out
    r = sw.sh(["ps", "-A", "-wwE", "-o", "pid=,command="])  # macOS
    return {int(x.split()[0]) for x in r.stdout.splitlines() if mark in x.split()}


def leftovers(sw, card, wt):
    """Everything that the bot of a card has started and that still runs, and no program of a person."""
    table = sw.cleanup.processes(sw)
    own = [str(path(sw, card, end)) for end in ("system.md", "schema")]  # the bot's own program was started with one
    found = marked(sw, card, table)
    found |= {n for n, x in table.items() if x[2] in sw.cleanup.NO_TERMINAL and any(o in x[3] for o in own)}
    todo = list(found)
    while todo:
        parent = todo.pop()
        kids = [n for n, x in table.items() if x[0] == parent and n not in found]
        found.update(kids)
        todo += kids
    if wt:
        found.update(sw.cleanup.left_behind(sw, wt))  # one that dropped the mark, found by its folder
    return [n for n in found if n in table and n not in (1, os.getpid()) and table[n][1] == os.getuid()]


def end_all(sw, card, wt):
    for how, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 1)):
        pids = leftovers(sw, card, wt)
        for pid in pids:
            with contextlib.suppress(OSError):
                os.kill(pid, how)
        until = time.time() + wait
        while pids and time.time() < until:
            pids = [n for n in pids if sw.alive(n)]
            time.sleep(0.05)


# ---------- the scheduler's part ----------
def waiting(sw, st):
    """(item, project's settings for it, card) of each card of ours that the scheduler waits for."""
    projs = sw.projects()
    stopping = sw.wake.stopping(st)
    for key, e in st["items"].items():
        pr, i = key.split("/", 1)
        if pr not in projs or e["state"] not in ("building", "checking") or e.get("waits"):
            continue
        it = sw.items(pr).get(i)
        if ours(e.get("card")) and it and "_error" not in it and e["card"] not in stopping:
            yield key, sw.at(projs[pr], it), e["card"]


def step(sw, st, now):
    """Called at the end of every scheduler pass, under its lock. Puts back cards whose program is gone, and starts the
    cards that wait, unless a pause is on. A card that no item waits for is never started. A card that something is wrong
    with never stops the others."""
    if not st["enabled"] or not (sw.ROOT / "cards").is_dir():
        unpin(sw)
        sweep(sw)
        return []
    said = []

    def broken(cid, who, why):
        if not st["seen"].get(f"{cid}-broken"):
            st["seen"][f"{cid}-broken"] = True
            said.append(f"🤖 {who}: card {cid} cannot be used: {why}. The other cards go on.")

    for f in sorted((sw.ROOT / "cards").glob("run-*.json")):
        c = read(sw, f.stem)
        if not c:
            end_all(sw, f.stem, "")  # its bot would work on, and a second one could start beside it
            broken(f.stem, "swarm", f"{f} cannot be read, or lacks fields")
        elif c["status"] == "running":
            try:
                ended(sw, c)
            except Exception as x:
                broken(c["id"], "swarm", x)
    unpin(sw)
    if st["quota_until"] > now:
        return said
    for key, p, cid in list(waiting(sw, st)):
        try:
            one(sw, st, key, p, cid, said)
        except Exception as x:
            broken(cid, key, x)
            st["items"][key]["why"] = f"waiting: its card cannot be used: {x}"[:600]
    return said


def one(sw, st, key, p, cid, said):
    """Start the card that this item waits for, if it can start now."""
    c = read(sw, cid)
    if not c or c["status"] != "ready" or wrong(p):
        return
    if sum(r["outcome"] not in FREE for r in c["runs"]) >= TRIES:
        return  # the scheduler parks the item
    if missing(sw, PROGRAMS[c["settings"]["use"]], c["settings"]) or not sw.wake.gone(sw, cid):
        return
    locked = f"{cid}-locked"
    if c["settings"].get("sandbox", True):
        program = PROGRAMS[c["settings"]["use"]]
        if program.unsafe(sw, p):
            return  # said for the whole project, by what asks `not_ready`
        try:  # `command` does it again. Here a card that cannot be run safely waits, and no run is counted
            program.lock(sw, c["workdir"], c["main"])
        except OSError as x:
            n = st["seen"][locked] = st["seen"].get(locked, 0) + 1
            st["items"][key]["why"] = f"waiting: {x}"[:600]
            if n == 3:  # git holds a lock for a moment now and then
                said.append(f"🤖 {key}: {x}. Its card waits. I go on by myself when it is in order.")
            return
    start(sw, cid)
    # it started, so what held it up is over, and another fault is news again
    held_up = [st["seen"].pop(k, None) for k in (locked, f"{cid}-broken")]
    if any(held_up) or st["items"][key].get("why", "").startswith("waiting"):
        st["items"][key]["why"] = ""


def sweep(sw):
    """While the swarm is off, no card is put back. The folder of a run whose watcher is gone, which may hold a key,
    is removed all the same."""
    for c in every(sw):
        pid = c["runs"][-1].get("pid") if c["status"] == "running" and c["runs"] else 0
        if not pid or not sw.still(pid, path(sw, c["id"], "pid")):
            drop_homes(sw, c["id"])


def lost_folder(sw, card):
    """The folder of a card that waits to be started is gone, so it never can be."""
    c = read(sw, card) if ours(card) else None
    return bool(c) and c["status"] == "ready" and not Path(c["workdir"]).is_dir()


def ended(sw, c):
    """A card that says running, while the program that watched the bot is gone: a crash or a restart."""
    mark, pid = path(sw, c["id"], "pid"), c["runs"][-1].get("pid")
    if pid and sw.still(pid, mark):
        return
    with held(sw, c["id"]) as now:  # it may have ended just now
        if not now or now["status"] != "running" or now["runs"][-1].get("pid") != pid:
            return
        now["error"] = f"{now['settings']['use']}: the program that watched the bot ended, by a crash or a restart"
        now["runs"][-1].update(outcome="crashed", error=now["error"], ended=int(time.time()))
        now["status"] = "ready"
    end_all(sw, c["id"], c["workdir"])
    drop_temporary(c["id"])
    drop_homes(sw, c["id"])


def start(sw, cid):
    log = open(sw.ROOT / "jobs" / f"{cid}.log", "a")
    with log, held(sw, cid) as c:
        if c["bot"] in WRITERS:  # what was said about the last builder here is over
            codex.forget(sw, c["workdir"], ("uncommitted",))
        if c["settings"].get("sandbox", True):
            note = seen_by_a_bot(sw, c["workdir"])
            note.parent.mkdir(exist_ok=True)
            note.touch()
        run = {"outcome": None, "summary": "", "error": "", "started": int(time.time()), "ended": None}
        c["runs"].append({**run, "claimed": False, "usage": None, "model": ""})
        c.update(status="running", error="", result="", infra=False)
        path(sw, cid, "pid").write_text("")
        watcher = subprocess.Popen(
            [sys.executable, "-I", str(sw.ROOT / "swarm.py"), "_bot", cid],
            cwd=sw.ROOT,
            env=sw.ENV,
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        c["runs"][-1]["pid"] = watcher.pid


# ---------- one run, in a program of its own ----------
def supervise(sw, cid):
    """`swarm.py _bot <card>`: runs the bot of a card that the scheduler has just handed out."""
    if os.environ.get("HERMES_KANBAN_TASK") or not ours(cid) or not path(sw, cid).exists():
        sys.exit("only the scheduler starts a bot")
    with held(sw, cid) as c:
        if c["status"] != "running" or not c["runs"] or c["runs"][-1]["claimed"]:
            sys.exit("only the scheduler starts a bot")
        c["runs"][-1].update(claimed=True, pid=os.getpid())
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *a: stop.set())
    program = PROGRAMS[c["settings"]["use"]]
    reader, code, late, errors = program.reader(c), None, False, path(sw, cid, "err")
    try:
        code, late = follow(sw, c, program, reader, stop, errors)
    finally:
        end_all(sw, cid, c["workdir"])
        drop_temporary(cid)
        said = errors.read_text(errors="replace")[-2000:] if errors.exists() else ""
        if said:
            print(sw.security.redact(said), flush=True)  # into the card's log
        errors.unlink(missing_ok=True)
        program.drop(sw, cid)
        finish(sw, cid, reader, code, late, said, stop.is_set())
        unpin(sw, cid)


def follow(sw, c, program, reader, stop, errors):
    """Start the bot and read what it says until it ends, its time is up or we are told to stop."""
    system = path(sw, c["id"], "system.md")
    said = program.instructions(sw, c, profile(sw, c["bot"], "SOUL.md"))
    try:
        system.write_text(said + program.before(sw, c), encoding="utf-8", errors="replace")
        make_temporary(c["id"])
        cmd = program.command(sw, c, find(sw, program), system)
    except codex.Stuck as x:
        reader.stuck = str(x)
        return None, False
    end = time.time() + c["runtime"]
    with open(path(sw, c["id"], "md"), "rb") as card, open(errors, "w") as err:
        bot = subprocess.Popen(
            cmd,
            cwd=c["workdir"],
            env={**program.env(sw, c), "HERMES_KANBAN_TASK": c["id"]},  # so owner-only commands refuse the bot
            stdin=card,
            stdout=subprocess.PIPE,
            stderr=err,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    lines = queue.Queue()

    def take():
        with contextlib.suppress(OSError, ValueError):
            for line in bot.stdout:
                lines.put(line)
        lines.put(None)

    threading.Thread(target=take, daemon=True).start()
    saved, gone, late, looked, answered, lost = None, 0, False, time.time(), 0, 0
    try:
        while not stop.is_set():
            late = time.time() >= end
            if late:
                break
            if reader.result is not None:
                answered = answered or time.time()
                if time.time() - answered > LINGER:
                    break  # it has its answer, and something it started keeps it from ending
            if time.time() - looked > 2:
                looked = time.time()
                lost = 0 if read(sw, c["id"]) else lost + 1
                if lost >= LOOKS or over(sw, c["id"]):
                    break  # the scheduler has stopped it, also if its signal did not get here
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                # something that it started may hold its output open long after it has ended
                if bot.poll() is not None:
                    gone = gone or time.time()
                    if time.time() - gone > 2:
                        break
                continue
            if line is None:
                break
            reader.feed(line)
            now = (reader.usage(), reader.model)
            # at once, so that a run that costs too much can be stopped. One that says it only at its end is done then
            if program.live and now != saved and read(sw, c["id"]):
                saved = now
                with held(sw, c["id"]) as card:
                    card["runs"][-1].update(usage=now[0], model=now[1])
    finally:
        for how in (signal.SIGTERM, signal.SIGKILL):
            with contextlib.suppress(OSError):
                if bot.poll() is None:
                    os.killpg(bot.pid, how)
            with contextlib.suppress(subprocess.TimeoutExpired):
                bot.wait(5)
    return bot.returncode, late


def over(sw, cid):
    """The card is put away, gone or no longer at work on this run."""
    if not path(sw, cid).exists():
        return True
    c = read(sw, cid)
    return bool(c) and (c["status"] != "running" or c["runs"][-1]["outcome"] is not None)


def finish(sw, cid, reader, code, late, errors, stopped=False):
    c = read(sw, cid)
    if not c or not c["runs"]:
        return  # nothing can be written down. The scheduler has said so
    program, who = PROGRAMS[c["settings"]["use"]], c["settings"]["use"]
    end = None
    if not c["runs"][-1]["outcome"]:  # else the scheduler stopped it, and has written that down
        stuck = getattr(reader, "stuck", "")
        if stuck:
            end = "blocked", "blocked", f"{who}: nothing was started, because {stuck}", ""
        elif late and not reader.result:
            end = "timed_out", "ready", "", f"{who}: it ran out of time"
        elif stopped and not reader.result and sum(r["outcome"] == "shut_down" for r in c["runs"]) < SHUTDOWNS:
            end = "shut_down", "ready", "", f"{who}: a shutdown stopped it while it worked"
        else:
            end = reader.end(code, errors)
    if end and end[0] in ("crashed", "rate_limited") and getattr(reader, "failure", ""):
        print(f"{who} said: {sw.security.redact(reader.failure)[:2000]}", flush=True)  # into the card's log
    program.after(sw, c, end)  # before the card says `done`, and not while it is held, because git can take a while
    with held(sw, cid) as c:
        if not c or not c["runs"]:
            return
        run = c["runs"][-1]
        run.update(usage=reader.usage(), model=reader.model)
        if run["outcome"] or not end:
            return
        outcome, status, summary, error = end
        run.update(outcome=outcome, summary=summary, error=error, ended=int(time.time()))
        if c["status"] == "running":
            c.update(status=status, result=summary, error=error, infra=bool(getattr(reader, "stuck", "")))
