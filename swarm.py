#!/usr/bin/env python3
"""Ticket swarm: tickets in, tested and merged code out. Plain code decides what starts, what counts as done and when to stop.

  swarm.py status                    what is running, waiting and parked
  swarm.py validate <project>        check planned items (missing fields, unknown or circular blockers)
  swarm.py approve <project> [id..]  owner only: allow planned items to start
  swarm.py retry <project> <id>      owner only: give a parked item two fresh attempts
  swarm.py resume | pause            owner only: turn the scheduler on or off (it starts off)
  swarm.py parallel <n>              owner only: how many items may run at once, 1 to 12
  swarm.py security [project]        scan the code on main and the bot settings for exposed secrets
  swarm.py audit <project>           owner only: start a full security audit now instead of waiting for the weekly one
  swarm.py checks <project>          new security checks the officer suggests
  swarm.py accept-check <project> <n>  owner only: add suggestion n to the project's checklist
  swarm.py memory <project>          what the project knows, with pending notes marked
  swarm.py remember <project> "..."  owner only: add something every bot should know about this project
  swarm.py forget <project> <n>      owner only: remove note n
  swarm.py suggestion [accept|reject <project>]  owner only: a correction that keeps coming up, offered as a note
  swarm.py new <name> [repo path]    owner only: add a project, from the planner's proposal if there is one
  swarm.py on | off <project>        owner only: turn building on or off for one project
  swarm.py inbox <project> "..."     hand over product information or a request as plain text
  swarm.py upgrade                   owner only: test and install the newest version of this system; --back undoes it
  swarm.py exam check|run|results|compare   test the bots on real past work; see exam.py
  swarm.py exam harbor <set> --to <folder>   owner only: write exam tasks for Harbor, to run other agents on them
  swarm.py improve on|off <project>  owner only: let it test one small change a week; also accept|reject
  swarm.py ui <project> <id>         check one item's screens for accessibility, size, speed and focus
  swarm.py tickets <project>         which ticket files can start now, and what holds up the rest
  swarm.py score [project]           results so far, per project
  swarm.py tick [--dry-run]          one scheduler pass (run by cron every 2 minutes, and by wake.py). By hand,
                                     what it says comes here and not in your chat, also what was kept for it

Each project has its own harness in projects/<project>/: harness.json, rules.md, items, eval and runs.
The scheduler is shared because every project uses the same machine and the same model quota. All state lives in state.json, which only this
program writes. Bots never push or merge; this program does, and only after its checks and the checker pass.

A project with "auto": true needs nobody: tickets are planned, built, checked, merged and closed on their own. See intake.py.
With "review": true as well, everything is automatic except the merge, which waits for a person.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import budget  # noqa: E402
import cleanup  # noqa: E402
import container  # noqa: E402
import corrections  # noqa: E402
import exam  # noqa: E402
import faults  # noqa: E402
import frontend  # noqa: E402
import gone  # noqa: E402
import improve  # noqa: E402
import inside  # noqa: E402
import intake  # noqa: E402
import lessons  # noqa: E402
import memory  # noqa: E402
import officer  # noqa: E402
import reports  # noqa: E402
import review  # noqa: E402
import runners  # noqa: E402
import security  # noqa: E402
import steps  # noqa: E402
import trial  # noqa: E402
import upgrade  # noqa: E402
import wake  # noqa: E402

HERMES = Path(os.environ.get("SWARM_HERMES", str(Path.home() / ".hermes")))
ROOT = Path(os.environ.get("SWARM_HOME", str(HERMES / "swarm")))
FIELDS = ("goal", "proof", "area", "blocked_by", "size")
# slow steps, which run on their own, and the name of the command and job file of each
STEPS = {"preparing": "prepare", "verifying": "verify", "publishing": "publish", "merging": "merge"}
ACTIVE = ("preparing", "building", "verifying", "checking", "publishing", "merging")
HOLDING = ACTIVE + ("queued", "pr")  # these keep their paths locked
MAX_ATTEMPTS = 2
NOTES = 12  # security notes on a checker's card
MAX_FIXES = 3  # rounds of fixes on an open pull request before it is left to a person
BILLING = "Look under Billing & plans in GitHub's settings, then run the checks again."
PROOF_TIMEOUT = 20 * 60
PUBLISH_TIMEOUT = 45 * 60
LOCK_WAIT = (
    60  # seconds that a regular pass waits for another one or a command. Hermes 0.19.0 lets a script run for an hour
)
QUOTA = re.compile(r"rate.?limit|quota|usage limit|\b429\b", re.I)
# Only a hint. It counts when Docker also does not answer, so a change that prints this cannot dodge its failure.
DOCKER = re.compile(
    r"docker (daemon|desktop|provider|api)|command not found: docker|docker\b[^\n]{0,40}\b(not (running|found)|isn.t running|is off)",
    re.I,
)
MARKED = None  # the marks on notes, during a pass that has looked for them. See gone.py
LOGIN = re.compile(r"no usable login|LoggedOut|\b401\b|auth login", re.I)
ENV = {**os.environ, "PATH": f"/opt/homebrew/bin:/usr/local/bin:{Path.home()}/.local/bin:" + os.environ.get("PATH", "")}
# A bot can write in the git folder. There, a replacement ref or a line in `info/grafts` would change what the swarm reads of
# a commit: its files and its parents. git reads neither with these. The second names a file that cannot be there.
ENV.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="/dev/null/none")

# Code written by a bot runs without any tokens or passwords from this machine's environment.
CLEAN_ENV = {k: v for k, v in ENV.items() if not re.search(r"TOKEN|SECRET|PASSW|API_?KEY|PRIVATE|CREDENTIAL", k, re.I)}


# ---------- helpers ----------
def load(path, default):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(path)


def sh(cmd, cwd=None, timeout=120):
    if isinstance(cmd, str):  # a proof or a project check
        return sh_alone(cmd, cwd, timeout)
    try:
        cmd, env = runners.without_hooks(sys.modules[__name__], cmd, cwd)
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout}s")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


def sh_alone(cmd, cwd, timeout, more=None):
    """Run a project's own command without secrets, and end everything it started when it is done or out of time.
    `more` are variables that it gets besides."""
    # files and not pipes: a server left running would hold a pipe open, and we would wait for it until the time limit
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            r = subprocess.Popen(
                cmd,
                shell=True,
                cwd=cwd,
                env={**CLEAN_ENV, **(more or {})},
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as e:
            return subprocess.CompletedProcess(cmd, 127, "", str(e))
        late = ""
        try:
            r.wait(timeout)
        except subprocess.TimeoutExpired:
            late = f"\ntimed out after {timeout}s"
        finally:
            for how in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(r.pid, how)
                    for _ in range(30 if how == signal.SIGTERM else 0):  # time to stop its own children
                        r.poll()
                        os.killpg(r.pid, 0)
                        time.sleep(0.1)
                except OSError:  # nothing is left
                    break
            r.wait()
        text = []
        for f in (out, err):
            f.seek(0)
            text.append(f.read().decode(errors="replace"))
        return subprocess.CompletedProcess(cmd, 124 if late else r.returncode, text[0], text[1] + late)


def docker_off(text):
    """True when this failure is about Docker and Docker really is not running."""
    return bool(DOCKER.search(text)) and not docker_up()


def docker_up():
    return sh(["docker", "version", "--format", "{{.Server.Version}}"], timeout=20).returncode == 0


def home(project):
    """Everything about a project lives in its own folder: harness.json, rules.md, items, eval, runs."""
    return ROOT / "projects" / project


def projects():
    out = {}
    for f in sorted((ROOT / "projects").glob("*/harness.json")):
        p = json.loads(f.read_text())
        if p.get("enabled"):
            out[f.parent.name] = {**p, "rules": str(f.parent / "rules.md")}
    return out


def audited():
    """Projects the security officer covers. A project can be audited while building is off."""
    out = {}
    for f in sorted((ROOT / "projects").glob("*/harness.json")):
        p = json.loads(f.read_text())
        if p.get("security_audit"):
            out[f.parent.name] = p
    return out


def at(p, it):
    """The project's settings as they apply to one item. In a project with several repos, that repo's settings win."""
    many = p.get("repos")
    return {**p, **many[it["repo"]], "repo_name": it["repo"]} if many else p


def main_repo(p):
    return str(Path(p.get("repo") or next(iter(p["repos"].values()))["repo"]).expanduser())


def new_state():
    return {
        "enabled": False,
        "ceiling": 2,
        "most": 4,
        "streak": 0,
        "pressure": 0,
        "quota_until": 0,
        "quota_hits": 0,
        "login_fails": 0,
        "pause": "",
        "turns": {},
        "no_pause": False,
        "held": {},
        "items": {},
        "seen": {},
        "triggers": {},
        "plans": {},
        "digest": [],
        "hold": {},
        "bad": {},
    }


def items(project):
    """Of a project, or of the harness folder with this full path."""
    out = {}
    for f in sorted((home(project) / "items").glob("*.json")):
        try:
            it = json.loads(f.read_text())
            out[f.stem] = it if isinstance(it, dict) else {"_error": "must be a JSON object"}
        except ValueError as e:
            out[f.stem] = {"_error": f"not valid JSON: {e}"}
    return out


def fingerprint(it):
    return hashlib.sha256(json.dumps(it, sort_keys=True).encode()).hexdigest()[:16]


def seal():
    """Fingerprint of the harness itself: scheduler, security rules and every project's settings and rules."""
    h = hashlib.sha256()
    for f in [
        ROOT / "swarm.py",
        ROOT / "defaults.json",
        ROOT / "security.py",
        ROOT / "officer.py",
        ROOT / "memory.py",
        ROOT / "corrections.py",
        ROOT / "gone.py",
        ROOT / "intake.py",
        ROOT / "exam.py",
        ROOT / "harbor.py",
        ROOT / "improve.py",
        ROOT / "trial.py",
        ROOT / "lessons.py",
        ROOT / "review.py",
        ROOT / "runners.py",
        ROOT / "codex.py",
        ROOT / "cleanup.py",
        ROOT / "container.py",
        ROOT / "inside.py",
        ROOT / "budget.py",
        ROOT / "faults.py",
        ROOT / "frontend.py",
        ROOT / "ui-check.mjs",
        ROOT / "steps.py",
        ROOT / "upgrade.py",
        ROOT / "wake.py",
        ROOT / "reports.py",
        ROOT / "measure.sh",
        *(f for f in sorted((ROOT / "evals").rglob("*")) if f.is_file()),
        ROOT / "security/sources.json",
        ROOT / "security/checklist.md",
        *sorted((ROOT / "projects").glob("*/security/checklist.md")),
        *sorted((ROOT / "projects").glob("*/harness.json")),
        *sorted((ROOT / "projects").glob("*/rules.md")),
        *sorted((ROOT / "projects").glob("*/memory.json")),
    ]:
        h.update(str(f.relative_to(ROOT)).encode() + (f.read_bytes() if f.exists() else b"missing"))
    return h.hexdigest()


def within(path, area):
    path, area = path.strip("/"), area.strip("/")
    return path == area or path.startswith(area + "/")


def overlaps(a, b):
    return any(within(x, y) or within(y, x) for x in a for y in b)


def settled(st, project, i, seen=()):
    """Merged, or replaced by items that are all merged."""
    e = st["items"].get(f"{project}/{i}", {})
    if e.get("state") == "replaced" and i not in seen:
        return bool(e.get("by")) and all(settled(st, project, x, (*seen, i)) for x in e["by"])
    return e.get("state") == "merged"


def paths(area):
    """True for a list of specific paths."""
    known = isinstance(area, list) and area and all(isinstance(a, str) for a in area)
    return bool(known) and not any(a.strip("/. ") == "" or ".." in a.split("/") for a in area)


def validate(found, p=None):
    """Return {id: problem}. An item with a problem never starts."""
    many = (p or {}).get("repos")
    bad = {}
    words = lambda x: isinstance(x, list) and all(isinstance(a, str) for a in x)  # noqa: E731
    for i, it in found.items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,40}", i):
            bad[i] = "id may only use letters, digits and dashes"
        elif "_error" in it:
            bad[i] = it["_error"]
        elif [f for f in FIELDS if f not in it]:
            bad[i] = "missing: " + ", ".join(f for f in FIELDS if f not in it)
        elif many and not (isinstance(it.get("repo"), str) and it["repo"] in many):
            bad[i] = "repo must be one of: " + ", ".join(many)
        elif not isinstance(it["proof"], str) or not it["proof"].strip():
            bad[i] = "proof must be a command"
        elif not isinstance(it["goal"], str) or not it["goal"].strip():
            bad[i] = "goal must be a sentence"
        elif not paths(it["area"]):
            bad[i] = "area must list specific paths"
        elif not words(it["blocked_by"]):
            bad[i] = "blocked_by must be a list of item ids"
        elif not words(it.get("fixes", [])):
            bad[i] = "fixes must be a list of item ids"
        elif not isinstance(it.get("priority", 9), (int, float)):
            bad[i] = "priority must be a number"
        elif it["size"] not in ("S", "M"):
            bad[i] = "size must be S or M; split anything larger"
        elif not frontend.good_pages(it.get("pages", [])):
            bad[i] = "pages must be paths such as /orders, or objects with path, name and steps"
        elif [b for b in it["blocked_by"] if b not in found]:
            bad[i] = "unknown blocker: " + ", ".join(b for b in it["blocked_by"] if b not in found)
    # anything that can reach itself is in a cycle
    edges = {
        i: [b for b in it["blocked_by"] if b in found] if words(it.get("blocked_by")) else [] for i, it in found.items()
    }
    for i in edges:
        todo, seen = list(edges[i]), set()
        while todo:
            n = todo.pop()
            if n == i:
                bad.setdefault(i, "circular blockers")
                break
            if n not in seen:
                seen.add(n)
                todo += edges[n]
    return bad


# ---------- machine ----------
def probe(timeout=120):
    r = sh(["bash", str(ROOT / "measure.sh")], timeout=timeout)
    if r.returncode == 124:
        raise TimeoutError(r.stderr)
    if not r.stdout.strip():
        raise OSError(r.stderr.strip()[-200:] or "measure.sh said nothing")
    return json.loads(r.stdout)


def under_pressure(m):
    return m["load1"] > 0.85 * m["cores"] or m["mem_free_gb"] < 0.15 * m["mem_total_gb"]


def no_room(m):
    """Why not even one bot can start on this computer, or nothing."""
    if m["disk_free_gb"] < 10:
        return f"only {m['disk_free_gb']} GB of disk is free, and 10 are needed"
    if m["cores"] < 3:
        return f"this computer has {m['cores']} processors, and 3 are needed"
    if m["mem_free_gb"] < 6:
        return f"only {m['mem_free_gb']} GB of memory is free, and 6 are needed"
    return ""


def slots(m, st, hard_max):
    if no_room(m):
        return 0
    by_cpu = m["cores"] - 2
    by_mem = int((m["mem_free_gb"] - 4) // 2)
    return max(0, min(by_cpu, by_mem, st["ceiling"], hard_max))


# ---------- Hermes board ----------
def board_card(board, card):
    """A card of Hermes, or one of our own for a bot that runs on another program. Both look the same."""
    if runners.ours(card):
        return runners.card(sys.modules[__name__], card)
    db = HERMES / "kanban/boards" / board / "kanban.db"
    if not db.exists():
        return None
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        t = con.execute(
            "SELECT status, coalesce(result,''), coalesce(last_failure_error,'') FROM tasks WHERE id=?", (card,)
        ).fetchone()
        runs = con.execute(
            "SELECT outcome, coalesce(summary,''), coalesce(error,''), started_at, ended_at "
            "FROM task_runs WHERE task_id=? ORDER BY id",
            (card,),
        ).fetchall()
    finally:
        con.close()
    if not t:
        return None
    return {
        "status": t[0],
        "result": t[1],
        "error": t[2],
        "runs": [dict(zip(("outcome", "summary", "error", "started", "ended"), r)) for r in runs],
    }


MAX_ARGUMENT = 100_000  # Linux refuses a single argument over 128 KB


def card_file(key):
    return ROOT / "jobs" / f"{re.sub(r'[^A-Za-z0-9-]', '_', key)}.md"


def card_command(board, verb, *args):
    """`hermes kanban --board <board> <verb> ...`, or the same done to a card of our own. One argument is the card."""
    card = next((a for a in args if runners.ours(a)), "")
    if card:
        return runners.command(sys.modules[__name__], card, verb, list(args))
    return sh(["hermes", "kanban", "--board", board, verb, *args])


def check_runners(p):
    """Never another program instead of the one that a wrong setting was meant to name: the item waits."""
    why = runners.wrong(p)
    if why:
        raise runners.Waits(why)


def bot_card(p, title, body, bot, wt, key, read=()):
    """A card for a bot that works on an item, in a container if the project wants that. `read` are the files that it names."""
    check_runners(p)
    if inside.on(p):
        body += inside.clear(sys.modules[__name__], p, wt)
        body += inside.for_card(sys.modules[__name__], p, wt)
        card_file(key).parent.mkdir(parents=True, exist_ok=True)
        card_file(key).write_text(body)  # what the container gets has to be there
        bot, wt = inside.seat(sys.modules[__name__], p, bot, wt, [card_file(key), p["rules"], *read])
    else:  # the setting may have been switched off in the middle of an item
        body += inside.news(wt)
    return make_card(p, title, body, bot, wt, key)


def make_card(p, title, body, assignee, workdir, key, runtime="60m"):
    if assignee in runners.BOTS:  # the planner and the officer stay on Hermes whatever it says
        check_runners(p)
    f = card_file(key)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body)
    if assignee in runners.BOTS and runners.settings(p, assignee):
        return runners.make(sys.modules[__name__], p, title, assignee, workdir, key, runtime)
    start = ["hermes", "kanban", "--board", p["board"], "create", title]
    rest = ["--assignee", assignee, "--workspace", f"dir:{workdir}", "--max-runtime", runtime, "--max-retries", "2"]
    rest += ["--idempotency-key", key, "--created-by", "swarm", "--json"]
    r = sh([*start, "--body-file", str(f), *rest])
    if r.returncode and re.search(r"unrecognized arguments:.*--body-file", r.stderr):  # Hermes 0.19.0 and older
        if len(body.encode()) > MAX_ARGUMENT:
            body = f"This card is too long to show here. Read all of it before you do anything: {f}\n"
        r = sh([*start, f"--body={body}", *rest])
    if r.returncode:
        raise RuntimeError(f"could not create card: {(r.stderr or r.stdout).strip()[-200:]}")
    data = json.loads(r.stdout)
    return data.get("id") or data["task"]["id"]


def board_switch(p, action, reason=""):
    cmd = ["hermes", "kanban", "boards", action, p["board"]]
    return sh(cmd + (["--reason", reason] if reason else []))


def hold_cards(st, board):
    """Hermes 0.19.0 and older cannot pause a board, so our waiting cards are taken out of its reach one by one."""
    db = HERMES / "kanban/boards" / board / "kanban.db"
    if not db.exists():
        return
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        ready = [c for (c,) in con.execute("SELECT id FROM tasks WHERE status='ready' AND created_by='swarm'")]
    finally:
        con.close()
    for c in ready:  # with no reason given, because Hermes would record one as a run of the bot
        if card_command(board, "schedule", c).returncode == 0:
            st["held"][c] = board


def release_cards(st):
    for c, board in list(st["held"].items()):
        card_command(board, "unblock", c)
        if (board_card(board, c) or {}).get("status") != "scheduled":  # else it is tried again on the next pass
            del st["held"][c]


def worktree(p, i):
    """A clean checkout from the latest main, made here so the base is never in doubt."""
    path, branch = Path(p["repo"]).expanduser() / ".worktrees" / f"swarm-{i}", p.get("branch", "{id}-s1").format(id=i)
    if path.exists() or path.is_symlink():
        runners.nested(sys.modules[__name__], path)  # before git looks at the folder
        steps.restore(sys.modules[__name__], path)
        return path, branch
    base = f"origin/{p.get('main', 'main')}"
    # to follow `base` is a setting of the repo, and those are locked while a command of a bot on Claude Code runs
    track = ["--no-track"] if runners.sandboxed(p) else []
    add = ["git", "worktree", "add", *track, str(path), "-b", branch, base]
    if cleanup.ours(sys.modules[__name__], p["repo"], branch) and cleanup.tip_of(sys.modules[__name__], p, branch):
        add = ["git", "worktree", "add", str(path), branch]  # an item tried again goes on from its earlier commits
    sh(
        ["git", "worktree", "remove", "--force", str(path)], cwd=p["repo"]
    )  # git may still list a folder deleted by hand
    for cmd in (["git", "fetch", "origin", "-q"], add, None):
        r = sh(cmd, cwd=p["repo"], timeout=300) if cmd else cleanup.mark(sys.modules[__name__], p["repo"], branch)
        if r and r.returncode:
            raise RuntimeError(f"{' '.join(r.args[:3])} failed: {r.stderr.strip()[-200:]}")
    return path, branch


def spawn(kind, project, i):
    """Slow steps run on their own so the scheduler never waits for them."""
    out = ROOT / "jobs" / f"{project}-{i}-{kind}.json"
    save(out, {"running": True})
    log = open(ROOT / "jobs" / f"{project}-{i}-{kind}.log", "w")
    pr = subprocess.Popen(
        [sys.executable, "-I", str(ROOT / "swarm.py"), "_" + kind, project, i],
        env=ENV,
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return pr.pid


def clean_up(only=""):
    """On its own as well, because removing a folder full of packages takes a while."""
    subprocess.Popen(
        [sys.executable, "-I", str(ROOT / "swarm.py"), "_clean", *([only] if only else [])],
        env=ENV,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a finished child stays visible until it is collected
        return os.waitpid(pid, os.WNOHANG)[0] == 0
    except ChildProcessError:
        return True


def still(pid, since):
    """Whether the program noted in the file `since` still runs. After a crash or a restart its number may belong to another
    program, which then started later than the note was written. In doubt it is ours."""
    if not alive(pid):
        return False
    if not since.exists():
        return True
    m = re.fullmatch(r"(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)", sh(["ps", "-o", "etime=", "-p", str(pid)]).stdout.strip())
    if not m:
        return True
    days, hours, minutes, seconds = (int(x or 0) for x in m.groups())
    began = time.time() - (((days * 24 + hours) * 60 + minutes) * 60 + seconds)
    return began < since.stat().st_mtime + 60


# ---------- slow steps, in steps.py ----------
def git(wt, *a):
    return sh(["git", *a], cwd=wt, timeout=300)


def check_change(p, it, wt):
    return steps.check_change(sys.modules[__name__], p, it, wt)


def do_verify(project, i):
    return steps.do_verify(sys.modules[__name__], project, i)


def has_senior():
    """The builder on the strong model. The installer adds it when the builder has a cheaper one."""
    return (HERMES / "profiles/senior/.ticket-swarm").exists()


def do_prepare(project, i):
    return steps.do_prepare(sys.modules[__name__], project, i)


def do_publish(project, i):
    return steps.do_publish(sys.modules[__name__], project, i)


def do_merge(project, i):
    return steps.do_merge(sys.modules[__name__], project, i)


def score(project):
    return reports.score(sys.modules[__name__], project)


def security_report(project):
    return reports.security_report(sys.modules[__name__], project)


# ---------- scheduler ----------
def build_body(p, pr, i, it, wt, feedback):
    text = (
        f"Goal: {it['goal']}\n\nProof (must exit 0): {it['proof']}\n\nOnly change files under: "
        f"{', '.join(it['area'] + p.get('also_allowed', []))}\n\nProject rules: {p['rules']}\n\n"
        f"Worktree: {wt}\nIt is already on the right branch, cut from the latest main. Commit there. Do not push, "
        f"open a pull request or merge.\n"
    )
    if it.get("notes"):
        text += f"\nDecisions already made:\n{it['notes']}\n"
    text += frontend.for_builder(sys.modules[__name__], p, pr, i, it, wt)
    text += faults.for_builder(sys.modules[__name__], p, it) + container.for_card(p)
    text += memory.for_card(sys.modules[__name__], pr, it["area"]) + lessons.for_card(p)
    if feedback:
        text += f"\nThe previous attempt was rejected. Fix this first:\n{feedback}\n"
    return text


def check_card(p, pr, it, sha, wt):
    """What every checker is told first, also in an exam."""
    text = (
        f"Goal: {it['goal']}\n\nProof (already passed): {it['proof']}\n\nReview commit {sha} in "
        f"{wt} against origin/{p.get('main', 'main')}.\n\nProject rules: {p['rules']}\n\n"
        "Do not change any file. Finish with kanban_complete and a summary that starts "
        "`VERDICT: PASS` or `VERDICT: FAIL`.\n"
        + container.for_card(p)
        + memory.for_card(sys.modules[__name__], pr, it["area"])
        + lessons.for_card(p)
        + review.for_card(p)
    )
    if p.get("auto"):
        text += "\nNobody reviews this after you. A pass is merged to main by code.\n"
    return text


def security_notes(notes):
    """The part of the checker's card with what code found."""
    more = f"\n{len(notes) - NOTES} more were found. Look for them yourself.\n" if len(notes) > NOTES else ""
    return (
        "\nSecurity notes. Answer each one on a line of its own that starts `SECURITY:`\n- "
        + "\n- ".join(notes[:NOTES])
        + f"\n{more}"
    )


def answered(text, notes):
    """One line for each note that was on the card."""
    return len(re.findall(r"^\W*SECURITY\W*:", text, re.M)) >= min(NOTES, len(notes))


def record(project, i, e, result, told=False):
    """One line for `swarm score`. `told` is true when the owner was asked for something."""
    path = home(project) / "runs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(
            json.dumps(
                {
                    "at": int(time.time()),
                    "project": project,
                    "id": i,
                    "result": result,
                    "attempts": e.get("attempt", 0),
                    "started": e.get("started"),
                    "why": e.get("why", ""),
                    "senior": bool(e.get("senior")),
                    "version": exam.team(sys.modules[__name__]),
                    "cards": len(e.get("cards", [])),
                    "fixes": (items(project).get(i) or {}).get("fixes", []),
                    "told": told,
                    "reviews": e.get("reviews", 0),
                    "review_fails": e.get("review_fails", 0),
                    "faults": e.get("faults", {}),
                    "used": reports.used(sys.modules[__name__], project, i),
                }
            )
            + "\n"
        )


def holds(st, pr, p, found, now):
    """Every reason why a project starts nothing new, as (kind, words for the owner). The scheduler stops at the first, and
    `swarm status` shows them all."""
    out = []
    if st["hold"].get(pr, 0) > now:
        out.append(("paused", f"paused until {time.strftime('%a %H:%M', time.localtime(st['hold'][pr]))}"))
    waits = [
        k.split("/", 1)[1] for k, e in st["items"].items() if e.get("waits") == "docker" and k.startswith(pr + "/")
    ]
    if waits:
        out.append(("docker", f"Docker was not running at the last check, and it is needed for {', '.join(waits)}"))
    if review.wanted(p) and not review.ready(sys.modules[__name__]):
        out.append(("reviewer", "the code reviewer is not installed (`python3 install.py --add-reviewer`)"))
    most, builders = p.get("max_open_prs", 5), p.get("max_builders", 4)
    known = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x  # noqa: E731  (NaN is no number)
    out += [
        ("limit", f"{key} must be a number, and it is {json.dumps(x)}")
        for key, x in (("max_open_prs", most), ("max_builders", builders))
        if not known(x)
    ]
    wrong = list(dict.fromkeys(x for x in (container.wrong(q) for q in cleanup.places(p)) if x))
    wrong += list(dict.fromkeys(x for x in (runners.wrong(q) for q in cleanup.places(p)) if x))
    out += [("limit", x) for x in wrong]
    if not wrong and not waits:
        why = (container.not_ready(sys.modules[__name__], q)[0] for q in cleanup.places(p))
        out += [("container", x) for x in dict.fromkeys(why) if x]
    why = (runners.not_ready(sys.modules[__name__], q) for q in cleanup.places(p))
    out += [("runner", x) for x in dict.fromkeys(why) if x]
    n = sum(st["items"].get(f"{pr}/{i}", {}).get("state") == "pr" for i in found)
    if known(most) and n >= most:
        why = f"{n} pull requests are waiting, not counting any that are being fixed or merged. The limit is {most} (max_open_prs)"
        out.append(("prs", why))
    n = sum(at_work(e) for k, e in st["items"].items() if k.startswith(pr + "/"))
    if known(builders) and n >= builders:
        what = "1 item is" if n == 1 else f"{n} items are"
        out.append(("builders", f"{what} being worked on, and the limit is {builders} (max_builders)"))
    return out


def at_work(e):
    """This item takes one of the places. One that waits for Docker or for a bot that is not installed takes none."""
    return e["state"] in ACTIVE and not e.get("waits") and not e.get("idle")


def in_its_way(st, pr, found, i):
    """The items that hold files this one wants to change. An open pull request still holds its files, so later work cannot
    collide with it. If its file does not say which files those are, it could hold any."""
    out = []
    for k, e in st["items"].items():
        if not k.startswith(pr + "/") or e["state"] not in HOLDING:
            continue
        h = found.get(k[len(pr) + 1 :], {})
        area, repo = h.get("area"), h.get("repo")
        if paths(area):
            held = repo == found[i].get("repo") and overlaps(found[i]["area"], area)
        else:
            held = not isinstance(repo, str) or repo == found[i].get("repo")
        if held:
            out.append(k[len(pr) + 1 :])
    return out


def tick(st, now=None, dry=False, woken=False):
    """One pass. Cards of our own that it made, or that may start again, are started at its end."""
    now = now or time.time()
    said = schedule(st, now, dry, woken)
    if not dry:
        # what the pass did is kept before any bot starts, and what it has to say too, should it end in there
        save(ROOT / "state.json", {**st, "unsaid": st.get("unsaid", []) + said})
        global MARKED
        MARKED = None  # from here on they are read from the file, as every other program does
        said += runners.step(sys.modules[__name__], st, now)
    return said


def schedule(st, now, dry, woken):
    said = []
    if not st["enabled"]:
        return said
    if not dry and st.get("seal") != seal():
        st["enabled"] = False
        return [
            "🔒 The harness's own code, settings or rules changed. Everything is stopped. "
            "If that was you, run `swarm resume`."
        ]
    st["closing"] = []
    projs = projects()
    if not dry:  # before any card is made in this pass
        said += gone.check(sys.modules[__name__], st, projs)

    def corrected(pr, i, e, source, texts):
        said.extend(corrections.keep(sys.modules[__name__], st, pr, projs[pr], i, e, source, texts))

    def park(pr, i, e, why, infra=False, final=False, told=False, log=False, keep=False):
        """Stop an item. In an auto project a glitch is retried, a real failure goes back to the planner once, then it is set aside.
        `log` says that the reason ends with the output of a command."""
        e.pop("waits", None)  # else it would hold up its project for ever
        try:  # what a builder in a container has committed, so that a person or a new plan finds it on the branch
            q = at(projs[pr], items(pr)[i])
            if reports.place(q, i).exists():
                lost = inside.take(sys.modules[__name__], q, reports.place(q, i), inside.SHORT, False)
                why += f"\nNot all of its commits could be kept: {lost}" if lost else ""
        except Exception:  # its folder goes only after this has been done
            pass
        n = e.get("glitches", 0)
        if e.get("reading") == "pr":  # the reviewer of an open pull request. It stays open, whatever went wrong
            e.update(state="pr", reading=False, why=why[:600])
            k = e.get("reads", 1) - e.get("reads_before", 0)  # since the last review that had a verdict
            if infra and k < 5:  # nobody's fault, so it is read again later, four times at most
                return e.update(polled=int(now + 1800 * 2 ** (k - 1)) - 600)
            e["deep"] = "failed"
            record(pr, i, e, "left for you", told=True)
            return said.append(
                f"🙋 {i}: the code reviewer could not read {e['url']}, so it is left for you: {why[:200]}"
            )
        if e.get("fixing") and keep and n < 4:  # the work is done, so later only the check runs again, and no builder
            return e.update(
                state="pr", glitches=n + 1, sha="", why=why[:600], verify_at=int(now + 1800 * 2**n), recheck=False
            )
        if e.get("fixing") and e.get("deep") == "fixing" and infra and n < 4:
            e["deep"] = "fix"  # what the reviewer found is not answered yet
        if e.get("fixing") and infra and n < 4:  # nobody's fault, so the same round starts again later
            e.update(
                state="pr",
                fixing=False,
                fixes=e.get("fixes", 1) - 1,
                glitches=n + 1,
                sha="",
                why=why[:600],
                recheck=False,
            )
            e.update(heard=e.get("before", ""), polled=int(now + 1800 * 2**n) - 600)
            return None
        if e.get("fixing") and not final:  # a person already has this pull request, so it stays open for them
            e.update(state="pr", fixing=False, fixes=MAX_FIXES + 1)
            theirs(e)  # the failed commits are still in its worktree
            record(pr, i, e, "left for you", told=True)
            return said.append(f"🙋 {i} still needs you, I could not fix it: {why[:200]} {e['url']}")
        e.update(state="parked", why=why[:600])
        record(pr, i, e, "parked", told=told or not projs[pr].get("auto"))
        if log:  # for `swarm status`. The line above keeps the start of the reason, which `swarm improve` compares
            e["why"] = steps.excerpt(why)
        if not projs[pr].get("auto"):
            return said.append(f"⏸ {i} is parked: {why[:200]}")
        if infra and e.get("glitches", 0) < 4:
            e["retry_at"] = int(now + 1800 * 2 ** e.get("glitches", 0))
            return None
        it = items(pr).get(i) or {}
        if not final and not infra and e.get("depth", 0) < 1:
            e["state"] = "replanning"
            intake.ask(
                sys.modules[__name__],
                st,
                pr,
                f"retry-{i}",
                f"{i} failed and needs a new plan",
                f"The item `{i}` could not be finished. Plan smaller or different items with new ids that reach the same goal, or skip it if it "
                f"should not be built. If a bot asked a question, answer it yourself and put the answer in the notes.\n\nWhy it failed:\n{why[:2500]}\n\n"
                f"The item:\n{json.dumps(it, indent=2)}\n\nIts branch, if any work is worth keeping: {projs[pr].get('branch', '{id}-s1').format(id=i)}\n",
                depth=1,
                failed=i,
            )
        else:
            e["state"] = "set aside"
            st["digest"].append(
                f"🧱 {pr}: {i} set aside: {why[:160]}" + reports.held_up(sys.modules[__name__], st, pr, i)
            )
        if e.get("url") and not final:
            sh(
                ["gh", "pr", "close", e["url"], "--comment", "Closed by the swarm. This work is being planned again."],
                cwd=main_repo(projs[pr]),
            )
        st["bad"][pr] = st["bad"].get(pr, 0) + 1
        if st["bad"][pr] >= 5:
            st["bad"][pr], st["hold"][pr] = 0, int(now + 86400)
            said.append(
                f"🛑 Five {pr} items in a row failed, so I paused it for a day instead of wasting your quota. Last one, {i}: {why[:200]}"
            )
        return None

    def start(pr, i, e, it, feedback=""):
        p = at(projs[pr], it)
        ready = ROOT / "jobs" / f"{pr}-{i}-prepare.json"
        wt = reports.place(p, i)
        fresh = wt.exists() and load(ready, {}).get("ok") and (not inside.on(p) or inside.prepared(p, wt))
        unread = inside.unread(wt)
        if unread and fresh:
            (inside.room(wt) / "take").write_text("ready")
        if unread or (p.get("setup") or inside.on(p)) and not fresh:
            worktree(p, i)
            e.update(state="preparing", feedback=feedback, started=e.get("started") or int(now), why="")
            e["pid"] = spawn("prepare", pr, i)
            return
        wt, _ = worktree(p, i)
        n = e.get("attempt", 0) + 1
        # a failed attempt or a failed plan is the signal that the cheap model is not enough, never the model's own opinion
        strong = has_senior() and (n > 1 or e.get("depth", 0) > 0)
        e["senior"] = strong or e.get("senior", False)
        by = "senior" if strong else "builder"
        run = budget.begin(sys.modules[__name__], p, i, it, by, wt)
        runners.codex.forget(sys.modules[__name__], wt, ("uncommitted",))  # it was about the builder before
        if not runners.settings(p, by):
            runners.codex.abandon(sys.modules[__name__], wt)  # code cannot see to it when a bot on Hermes starts
        body = build_body(p, pr, i, it, wt, feedback)
        if strong and n > 1:
            body += "\nThe earlier attempt's commits are on this branch. Find out why it failed, keep what is right and redo the rest.\n"
        e["card"] = bot_card(
            p,
            f"{i}: {it['goal']}"[:110],
            body,
            by,
            wt,
            f"swarm-{pr}-{i}-{e.get('round', 1)}-build-{n}",
        )
        e.setdefault("cards", []).append(e["card"])
        e.pop("idle", None)
        e.update(state="building", attempt=n, started=e.get("started") or int(now), why="")
        e["run"] = {**run, "card": e["card"]}

    def again(pr, i, e, it, why, log=False, tip=""):
        """`tip` is for the next builder only, and not for the planner or the owner."""
        if e["attempt"] >= MAX_ATTEMPTS:
            return park(pr, i, e, f"two attempts failed. Last: {why}", log=log)
        if not e.get("fixing"):  # a builder writes new code that no reviewer has seen, so none counts any more
            e.pop("read_rounds", None)
            if e.get("deep") in ("passed", "fixed"):
                del e["deep"]  # so the pull request is read again
        if asked(pr, i, e):
            why += "\n\nThis still has to be answered too:\n" + asked(pr, i, e)
        start(pr, i, e, it, f"{why}\n{tip}" if tip else why)

    def runaway(pr, i, e, it, run):
        """Stop a run that costs many times the normal. The next step starts only when the bot has really ended, because it
        works in the same folder. False if the bot was done after all."""
        p, me, stop = at(projs[pr], it), sys.modules[__name__], run["stop"]
        how, stop["tried"] = cleanup.halt(me, p["board"], e["card"]), True
        if how == "done":
            del run["stop"]
            e["why"] = ""
            return False
        if how == "waits":
            if now - stop["at"] > 600 and not stop.get("told"):
                stop["told"] = True
                said.append(
                    f"⚠️ {pr}: a run of {i} has cost {stop['times']:.1f} times as much as a normal one, and I could not stop it. "
                    f"Either its card {e['card']} on the board {p['board']} is still open, or a program still works on it, or I "
                    "cannot tell. I go on trying."
                )
            return True
        wt, _ = worktree(p, i)
        cleanup.stop_processes(me, wt)
        slow, lost, spoilt = False, "", runners.nested(me, wt)
        try:
            lost = inside.take(me, p, wt, inside.SHORT, False)
        except container.Stopped as x:
            if x.waits:
                raise
            slow = True  # the step before the next builder tries it again, and has more time
        e.pop("idle", None)
        status = git(wt, "status", "--porcelain")
        finished = (
            not lost
            and not spoilt
            and not slow
            and budget.committed(me, p, i, run)
            and status.returncode == 0
            and not status.stdout.strip()
        )
        budget.note(me, p, pr, i, e, stopped=True)
        st["digest"].append(
            f"✋ {pr}: I stopped a run of {i}. It had cost {stop['times']:.1f} times as much as a normal one."
            + " All it did is committed, so that is tested now." * finished
        )
        if finished:  # it may be good. If not, this was a failed attempt like any other
            e.pop("answer", None)
            e.update(state="verifying", why="", pid=spawn("verify", pr, i))
            return True
        tip = (
            "What it did is still in the worktree, perhaps not committed. Look at `git status` and `git log` first. Keep what is right, "
            "drop the rest, and take the most direct way to the goal."
        )
        why = f"the run was stopped before it was done, because it had cost {stop['times']:.1f} times as much as a normal one"
        tip += f" Not all of its commits could be kept: {lost}." if lost else ""
        tip += f" Also, {spoilt}." if spoilt else ""
        again(pr, i, e, it, why, tip=tip)
        return True

    def pr_review_text(pr, i):
        return load(ROOT / "jobs" / f"{pr}-{i}-pr-review.json", {}).get("text", "")

    def pr_found(pr, i):
        return (
            "The code review of the pull request found the following. A point marked `small` may stay as it is. If a point is wrong, "
            "do not change the code for it, but say why in your summary.\n" + review.short(pr_review_text(pr, i))
        )

    def asked(pr, i, e):
        """What this round of fixes has to answer: a review, a red check or what the owner wrote."""
        if not e.get("fixing"):
            return ""
        # an earlier version kept no `ask`
        return e.get("ask") or (pr_found(pr, i) if e.get("deep") == "fixing" else "")

    def theirs(e):
        """From now on code does not merge this pull request. A person decides."""
        e.pop("unrun", None)
        if e.get("deep"):
            e["deep"] = "left"

    def leave(pr, i, e, why):
        theirs(e)
        e["why"] = why[:600]
        record(pr, i, e, "left for you", told=True)
        said.append(f"🙋 {i}: {why}, so it is left for you: {e['url']}")

    def release(pr, i, e, p):
        """A pull request that waited takes its turn in the merge queue, if its worktree is still exactly what was pushed.
        Anything else there was never checked, or was checked and failed."""
        try:
            wt, _ = worktree(p, i)
            same = git(wt, "rev-parse", "HEAD").stdout.strip() == e.get("head")
        except Exception as x:  # looked at again in ten minutes
            return e.update(why=f"could not look at its worktree: {x}"[:600])
        if same and e.get("fixes", 0) <= MAX_FIXES:
            return e.update(state="queued", queued=int(now), back=True, why="")
        return leave(pr, i, e, "its worktree is not what was pushed")

    def unpaid(pr, e, checks):
        """Said once a day for each project, however many of its pull requests wait."""
        if now - st["seen"].get(pr + "-unpaid", 0) > 86400:
            st["seen"][pr + "-unpaid"] = int(now)
            said.append(
                f"💳 {pr}: GitHub did not run {checks} on {e['url']} because of billing. No bot can fix that, so I call none. "
                f"I still act on your comments, on conflicts and on checks that really fail. {BILLING}"
                + (" I merge it once they have run and passed." if e.get("unrun") else "")
            )

    def asked_in(pr, e):
        src = review.request(sys.modules[__name__], pr, e)
        return [src] if src else []

    def verified(pr, i, e, it):
        """The proof passed. A code review comes first if the project asks for one, and never instead of a check."""
        p = at(projs[pr], it)
        if not p.get("code_review"):
            return onward(pr, i, e, it)
        wt, _ = worktree(p, i)
        e["card"] = bot_card(
            p,
            f"Review {i}"[:110],
            review.card(sys.modules[__name__], p, pr, it, e, wt),
            review.BOT,
            wt,
            f"swarm-{pr}-{i}-{e.get('round', 1)}-review-{e['attempt']}",
            asked_in(pr, e),
        )
        e.setdefault("cards", []).append(e["card"])
        return e.update(state="checking", reading=True, second=False)

    def read(pr, i, e, it):
        """The reviewer reads the open pull request in depth. It is told what `verified` tells it, and nothing from GitHub."""
        p = at(projs[pr], it)
        e.update(reading="pr", reads=e.get("reads", 0) + 1)  # first, so that a failure below keeps the pull request
        wt, _ = worktree(p, i)
        e["card"] = bot_card(
            p,
            f"Review the pull request of {i}"[:110],
            review.deep(sys.modules[__name__], p, pr, it, e, wt),
            review.BOT,
            wt,
            f"swarm-{pr}-{i}-{e.get('round', 1)}-pr-review-{e['reads']}",
            asked_in(pr, e),
        )
        e.setdefault("cards", []).append(e["card"])
        e.update(state="checking", second=False, why="")

    def read_done(pr, i, e, it, text, v):
        """Code writes what the reviewer found on the pull request. Nothing else happens here: the pull request is looked
        at once more first, because a person may have closed it or written on it while it was read. That look gives a
        fail to a builder, and after a pass lets a project where code merges anyway go on to the merge queue."""
        p = at(projs[pr], it)
        found = v == "FAIL"
        left = found and ("no round of fixes is left" if e.get("fixes", 0) >= MAX_FIXES else review.stuck(text)) or ""
        nth, of = e.get("read_rounds", 0) + 1, review.rounds(p)
        e.update(state="pr", reading=False, polled=0, why="", read_rounds=nth, reads_before=e["reads"])
        e.update(deep=("left" if left else "fix") if found else "due" if nth < of else "passed")
        if e["deep"] == "due":
            e["why"] = review.due(p, e)
        which = f" at `{e.get('head', '')[:7]}`" + (f" (review {nth} of {of})" if 1 < of >= nth else "")
        e.update(reviews=e.get("reviews", 0) + 1, review_fails=e.get("review_fails", 0) + found)
        save(ROOT / "jobs" / f"{pr}-{i}-pr-review.json", {"head": e.get("head"), "text": text})
        r = sh(["gh", "pr", "comment", e["url"], "--body", review.comment(text, found, left, which)], cwd=p["repo"])
        if r.returncode:
            said.append(
                f"⚠️ {i}: I could not write the code review on {e['url']}."
                + (" A builder still fixes what it found." if found and not left else "")
            )
        if left:
            record(pr, i, e, "left for you", told=True)
            said.append(f"🙋 {i}: the code reviewer found something that must be fixed, but {left}: {e['url']}")
        elif e["deep"] == "passed" and not (p.get("auto") and not p.get("review")):
            said.append(
                f"✅ {i} is ready for you to review: {e['url']} The code reviewer found nothing that must be "
                "fixed. Small things, if there are any, are in its comment."
            )

    def reviewed(pr, i, e, it, text, rules):
        v = review.verdict(text)
        if not v:
            return park(pr, i, e, "the reviewer gave no verdict", infra=True)
        if v == "FAIL":
            corrected(pr, i, e, "review", [("", x) for x in rules])
        if e.get("reading") == "pr":
            return read_done(pr, i, e, it, text, v)
        e["reviews"] = e.get("reviews", 0) + 1
        if v == "FAIL":
            e["review_fails"] = e.get("review_fails", 0) + 1
            return again(pr, i, e, it, "the code review found: " + text[:5000])
        save(ROOT / "jobs" / f"{pr}-{i}-review.json", {"sha": e.get("sha"), "text": text})
        return onward(pr, i, e, it)

    def onward(pr, i, e, it):
        p = at(projs[pr], it)
        # with reviews of the open pull request, no round of fixes for it goes unread
        answers = e.get("fixing") and (p.get("pr_review") or e.get("deep") == "fixing")
        if e.get("risky", True) or answers:
            check(pr, i, e, it)
        else:
            e.update(state="publishing", pid=spawn("publish", pr, i))

    def check(pr, i, e, it, second=False):
        p = at(projs[pr], it)
        wt, _ = worktree(p, i)
        body = check_card(p, pr, it, e["sha"], wt)
        if p.get("auto"):
            src = review.request(sys.modules[__name__], pr, e)
            if src:
                body += (
                    f"\nThe original request is in {src}. This item may be one part of it. Fail it if what was built does not do what "
                    "that part asks, or if the proof would pass without the goal being met.\n"
                )
        if e.get("hints"):
            body += "\nWhat code noticed:\n- " + "\n- ".join(e["hints"]) + "\n"
        if second:
            body += (
                "\nThis is a second, independent check of a risky change. Assume the first one missed something. Look hardest at access "
                "between users and tenants, lost or changed data, whether a migration is safe on a full database, and what happens if it is deployed right now.\n"
            )
        body += frontend.for_checker(sys.modules[__name__], p, pr, i, it, wt, e.get("ui", ""))
        if asked(pr, i, e) and (p.get("pr_review") or e.get("deep") == "fixing"):
            body += review.answer(asked(pr, i, e), e.get("answer", ""))
        if e["security"]:
            body += security_notes(e["security"])
        # a change with screens is checked in a browser, and that runs outside
        e["card"] = (make_card if e.get("ui") else bot_card)(
            p,
            f"{'Second check' if second else 'Check'} {i}"[:110],
            body,
            "checker",
            wt,
            f"swarm-{pr}-{i}-{e.get('round', 1)}-check{'2' if second else ''}-{e['attempt']}",
            *([] if e.get("ui") else [asked_in(pr, e)]),
        )
        e.setdefault("cards", []).append(e["card"])
        e.update(state="checking", reading=False, second=second)

    def quota(why, login):
        if st["quota_until"] > now:
            return
        # One failed login is often a glitch, so the first pause is short and quiet. A failed login uses no quota.
        if login:
            st["login_fails"] += 1
            wait = 180 if st["login_fails"] == 1 else 900
        else:
            st["quota_hits"] += 1
            wait = min(4 * 3600, 1800 * 2 ** (st["quota_hits"] - 1))
            fewer = max(2 if st["quota_hits"] == 1 else 1, st["ceiling"] // 2)
            st.update(ceiling=min(st["ceiling"], fewer), streak=0)
        st.update(quota_until=int(now + wait), pause="login" if login else "limit")
        st["paused"] = list(dict.fromkeys([*(p["board"] for p in projs.values()), "swarm-security"]))
        for b in st["paused"]:
            p = {"board": b}
            r = board_switch(p, "pause", "swarm: " + ("login needed" if login else "usage limit"))
            st["no_pause"] = bool(r and r.returncode and "invalid choice" in r.stderr)
            if st["no_pause"]:
                hold_cards(st, p["board"])
        if not login:
            said.append(f"⏳ Usage limit reached. Everything is paused for {wait // 60} minutes.")
        elif st["login_fails"] == 2 and why.lstrip().startswith("claude:"):  # a card of our own, not of Hermes
            said.append(
                "🔑 Claude Code is not logged in, or its login has expired. Run `claude auth login`, or `claude setup-token`. "
                "Everything is paused. I try again every 15 minutes, or run `swarm resume` to go on right away."
            )
        elif st["login_fails"] == 2 and why.lstrip().startswith("codex:"):
            said.append(
                "🔑 Codex CLI is not logged in, or its login has expired. Run `codex login`. Everything is paused. I try "
                "again every 15 minutes, or run `swarm resume` to go on right away."
            )
        elif st["login_fails"] == 2:
            said.append(
                "🔑 The model login has expired. Sign in again (for Claude: `claude auth login`). Everything is paused. "
                "I try again every 15 minutes, or run `swarm resume` to go on right away."
            )

    def wait_for_docker(pr, i, e):
        """The work is fine, but this machine cannot run its tests. It keeps its place and nobody is blamed."""
        e.update(waits="docker", why="waiting for Docker to start")
        if not st["seen"].get("docker"):
            st["seen"]["docker"] = True
            said.append(
                f"🐳 Docker is not running, and {pr} needs it for its tests. Start Docker. I go on by myself after that."
            )

    def wait(pr, i, e, r):
        """A step could not run what it needs. It goes on when that is there again."""
        if r.get("midway"):  # Docker went off while a command ran. If that goes on, the command may be the reason
            e["cut"] = e.get("cut", 0) + 1
            if e["cut"] >= 3:
                del e["cut"]
                e["recheck"] = True
                said.append(f"🐳 {pr}: Docker went off three times while {i} was tested. I try it again later.")
                return park(pr, i, e, "Docker went off three times while it was tested", infra=True)
        if r["waits"] == "docker":
            return wait_for_docker(pr, i, e)
        return e.update(waits=r["waits"], why=f"waiting: {r['why']}")  # below the owner hears what is missing

    back = {}

    def missing(pr, p):
        """Why a command in this project's container could not run now, or nothing."""
        key = (pr, p.get("repo_name"))
        if key not in back:
            back[key] = container.not_ready(sys.modules[__name__], p)[0]
        return back[key]

    def is_back(pr, p, e):
        return docker_back if e["waits"] == "docker" else not missing(pr, p)

    def held(pr, p, e):
        """Something has ended, and the next bot works in a container that cannot start now. Then nothing is written down
        yet, and the next pass looks at the same result again. `holds` tells the owner."""
        why = missing(pr, p) if inside.on(p) else ""
        if why:
            e.update(idle=True, why=f"waiting: {why}")
        elif e.pop("idle", None):
            e["why"] = ""
        return bool(why)

    if dry:
        said.append("dry run: nothing will be changed")
    if st["quota_until"] and now >= st["quota_until"] and not dry:
        st["quota_until"] = 0
        # a project may have been switched off since, and its board would stay paused for ever
        for b in dict.fromkeys([*(p["board"] for p in projs.values()), "swarm-security", *st.pop("paused", [])]):
            board_switch({"board": b}, "resume")
    if not dry and st["quota_until"] > now and st["no_pause"]:  # a bot that hit the limit since then waits again
        for b in {*(p["board"] for p in projs.values()), "swarm-security"}:
            hold_cards(st, b)
    if not dry and st["quota_until"] <= now and st["held"]:
        release_cards(st)

    waiting = [e for k, e in st["items"].items() if e.get("waits") and k.split("/")[0] in projs]
    docker_back = bool(waiting) and not dry and docker_up()
    if st["seen"].get("docker") and (docker_back or not waiting) and not dry:
        st["seen"]["docker"] = False
        if docker_back:
            said.append("🐳 Docker is running again. Going on.")

    # 1. move running items forward
    for key, e in list(st["items"].items()):
        pr, i = key.split("/", 1)
        if dry or pr not in projs:
            continue
        if (
            e["state"] == "parked"
            and e.get("retry_at", now + 1) <= now
            and i in items(pr)
            and i not in validate(items(pr), projs[pr])
        ):
            if e.get("recheck"):  # the work is done and only main was broken, so no bot is needed again
                try:
                    wt, _ = worktree(at(projs[pr], items(pr)[i]), i)
                except Exception as x:  # GitHub cannot be reached, for example
                    e["glitches"] = e.get("glitches", 0) + 1
                    park(pr, i, e, f"could not check it again: {x}", infra=True)
                    continue
                main = at(projs[pr], items(pr)[i]).get("main", "main")
                save(ROOT / "jobs" / f"{pr}-{i}-prepare.json", {"ok": False})  # main may need other packages now
                git(wt, "fetch", "origin", "-q")
                # not where a commit is still to be made or a merge is open: the abort would take the bot's work
                held_back = runners.codex.held_back(sys.modules[__name__], wt)
                if not held_back and git(wt, "merge", f"origin/{main}", "--no-edit").returncode:
                    git(wt, "merge", "--abort")
                e.update(state="verifying", glitches=e.get("glitches", 0) + 1, recheck=False, sha="", why="")
                e.pop("ended", None)
                e["pid"] = spawn("verify", pr, i)
                continue
            keep = {
                k: e[k]
                for k in ("from", "depth", "url", "started", "senior", "cards", "reviews", "review_fails", "asked")
                if k in e
            }
            st["items"][key] = {
                **keep,
                "state": "approved",
                "round": e.get("round", 1) + 1,
                "glitches": e.get("glitches", 0) + 1,
                "hash": fingerprint(items(pr)[i]),
            }
            continue
        if e["state"] not in ACTIVE + ("pr",):
            continue
        p, it = projs[pr], items(pr).get(i)
        if it is None or "_error" in it:
            park(pr, i, e, "its planned item file is missing or broken")
            continue
        if e["state"] != "pr" and fingerprint(it) != e.get("hash"):
            park(pr, i, e, "its plan changed after you approved it")
            continue
        if p.get("repos") and it.get("repo") not in p["repos"]:
            park(pr, i, e, "its repo is not in the project's settings", final=True)
            continue
        p, was = at(p, it), copy.deepcopy(e)
        try:
            if e.get("waits"):
                if is_back(pr, p, e):
                    e.pop("waits")
                    e["why"] = ""
                    if e["state"] in ("preparing", "verifying", "merging"):
                        e["pid"] = spawn(STEPS[e["state"]], pr, i)
                    elif e["state"] == "publishing":  # through the queue, so still one at a time in each repo
                        e.update(state="queued", queued=e.get("queued") or int(now))
                    else:
                        card_command(p["board"], "unblock", e["card"])
                continue
            if e["state"] in ("building", "checking"):
                c = board_card(p["board"], e["card"])
                if e["card"] in st["held"]:
                    continue
                run = budget.of(e) if e["state"] == "building" and c else None
                if run and run.get("stop") and c["status"] != "archived" and not budget.limit(p):
                    del run["stop"]  # the owner has switched it off meanwhile
                    e["why"] = ""
                if run and not run.get("stop"):
                    budget.started(sys.modules[__name__], p, i, run, len(c["runs"]))
                    times = c["status"] == "running" and budget.over(sys.modules[__name__], p, pr, i, run)
                    if times:  # the next pass stops it. If that one is cut off, the state still says what was going on
                        run["stop"] = {"times": times, "at": int(now)}
                        e["why"] = f"being stopped, because it has cost {times:.1f} times as much as a normal run"
                        continue
                elif run:
                    if runaway(pr, i, e, it, run):
                        continue
                    c = board_card(p["board"], e["card"])  # it was done just before it could be stopped
                if c is None or c["status"] == "archived":
                    park(pr, i, e, "its card was removed from the board", infra=True)
                    continue
                if runners.lost_folder(sys.modules[__name__], e["card"]):  # the retry makes it new
                    park(pr, i, e, "the folder of the item is gone, so its card cannot start", infra=True)
                    continue
                last = c["runs"][-1] if c["runs"] else {"outcome": None, "summary": "", "error": ""}
                if woken and last.get("ended") and not wake.closed(sys.modules[__name__], e["card"], last["ended"]):
                    # Something else woke this pass. The watcher looks at this card again
                    st["closing"].append(e["card"])
                    continue
                fault = f"{last['error']} {c['error']}"
                if last["outcome"] == "rate_limited" or (
                    last["outcome"] not in (None, "completed") and LOGIN.search(fault)
                ):
                    if (last.get("ended") or 0) > e.get("quota_seen", 0):
                        e["quota_seen"] = last.get("ended") or int(now)
                        login, before = bool(LOGIN.search(fault)), len(said)
                        quota(fault, login)
                        record(pr, i, e, "login" if login else "limit", told=login and len(said) > before)
                    elif c["status"] in ("blocked", "triage") and st["quota_until"] <= now:
                        card_command(p["board"], "unblock", e["card"])
                    continue
                text = c["result"] or last["summary"]
                handed_over = c["status"] == "blocked" and (
                    runners.handed_over(last["summary"]) if e["state"] == "building" else review.starts(last["summary"])
                )
                if (handed_over or c["status"] in ("done", "review")) and held(pr, p, e):
                    continue
                if handed_over:
                    text = last["summary"]
                    card_command(p["board"], "complete", e["card"], "--summary", text[:500])
                if c["status"] in ("done", "review") or handed_over:
                    st["login_fails"] = 0
                    learned = memory.notes_in(text)
                    if learned:
                        memory.add(
                            sys.modules[__name__],
                            pr,
                            learned,
                            "builder" if e["state"] == "building" else review.BOT if e.get("reading") else "checker",
                            i,
                            it["area"],
                        )
                        st["seal"] = seal()
                    said += lessons.finished(sys.modules[__name__], st, pr, p, i, e, text, now)
                    text = lessons.without(text)  # what is left may go on the pull request
                    rules = []
                    if e["state"] == "checking" and p.get("suggest_notes") is True:  # rules are for the owner only
                        rules, text = review.rules(text), review.without_rules(text)
                    if e["state"] == "building":
                        if e.get("fixing"):
                            e["answer"] = security.redact(text or "").strip()[:4000]
                        e.update(state="verifying", pid=spawn("verify", pr, i))
                    elif e.get("reading"):
                        reviewed(pr, i, e, it, text, rules)
                    elif review.verdict(text) == "PASS" and not answered(text, e.get("security") or []):
                        park(pr, i, e, "the checker passed it without answering all the security notes", infra=True)
                    elif review.verdict(text) == "PASS" and p.get("auto") and e.get("twice") and not e.get("second"):
                        check(pr, i, e, it, second=True)
                    elif review.verdict(text) == "PASS" and p.get("auto"):
                        save(ROOT / "jobs" / f"{pr}-{i}-check.json", {"sha": e.get("sha"), "text": text})
                        e.update(state="queued", queued=int(now))
                    elif review.verdict(text) == "PASS":
                        save(ROOT / "jobs" / f"{pr}-{i}-check.json", {"sha": e.get("sha"), "text": text})
                        e.update(state="publishing", pid=spawn("publish", pr, i))
                    elif review.verdict(text) == "FAIL":
                        corrected(pr, i, e, "checker", [("", x) for x in rules])
                        again(pr, i, e, it, "the checker found: " + text[:5000])
                    else:
                        park(pr, i, e, "the checker gave no verdict", infra=True)
                elif c["status"] == "blocked" and docker_off(f"{last['summary']} {fault}"):
                    wait_for_docker(pr, i, e)
                elif c["status"] in ("blocked", "triage", "scheduled"):
                    why = last["summary"] or c["error"] or "the bot stopped and asked for help"
                    park(pr, i, e, why, infra=bool(c.get("infra")))
                elif c["status"] != "running" and sum(r["outcome"] not in runners.FREE for r in c["runs"]) >= 2:
                    card_command(p["board"], "block", "--kind", "capability", e["card"], "swarm: run limit")
                    park(pr, i, e, "the bot ended twice without a result: " + fault[:200], infra=True)
            elif e["state"] in STEPS:
                kind = STEPS[e["state"]]
                job = ROOT / "jobs" / f"{pr}-{i}-{kind}.json"
                r = load(job, {"running": True})
                if r.get("running"):
                    if still(e["pid"], job):
                        continue
                    r = load(job, {"running": True})  # it may have ended just now
                    if r.get("running"):
                        park(pr, i, e, f"the {kind} step crashed; see jobs/{pr}-{i}-{kind}.log", infra=True)
                        continue
                done = kind in ("publish", "merge") and r["ok"]  # no bot is needed now
                if kind != "prepare" and not done and not r.get("waits") and held(pr, p, e):
                    continue
                if e.pop("idle", None):
                    e["why"] = ""
                if r["ok"]:
                    e.pop("cut", None)
                    st["seen"].pop(f"{pr}-untested", None)
                if kind == "verify":  # by now the bot's program has written down all it used
                    budget.note(sys.modules[__name__], p, pr, i, e)
                unread = kind == "verify" and r["ok"] and p.get("code_review")
                if unread and not review.ready(sys.modules[__name__]):
                    # the work is done. It keeps its place, and the owner hears below what is missing
                    e.update(idle=True, why="waiting for the code reviewer to be installed")
                elif not r["ok"] and r.get("waits"):
                    wait(pr, i, e, r)
                elif kind == "prepare":
                    if r["ok"]:
                        start(pr, i, e, it, e.pop("feedback", ""))
                    else:
                        park(pr, i, e, r["why"], infra=True, log=True)
                elif (
                    kind == "verify"
                    and e.get("fixing")
                    and not (r.get("spoilt") or r.get("keep"))
                    and r.get("sha") in (e.get("head"), e.get("sha"))
                ):
                    says = " ".join(e.get("answer", "").split())[:160]
                    park(pr, i, e, "the builder found nothing to change" + (f'. It says: "{says}"' if says else ""))
                elif not r["ok"] and r.get("broken") and not e.get("from", "").startswith("main-broken"):
                    # main itself fails, so the builder is not blamed or sent back
                    e["recheck"] = True
                    park(pr, i, e, r["why"], infra=True, log=True)
                    old = st["triggers"].get(f"{pr}/main-broken", {})
                    over = (None, "merged", "set aside", "replaced", "dropped")
                    under_way = old.get("state") in ("new", "planning") or any(
                        st["items"].get(f"{pr}/{x}", {}).get("state") not in over for x in old.get("items", [])
                    )
                    if p.get("auto") and not under_way:
                        intake.ask(
                            sys.modules[__name__],
                            st,
                            pr,
                            "main-broken",
                            "a project check fails on main",
                            f"`{r['broken']}` fails on main before any new change{' in ' + p['repo_name'] if p.get('repo_name') else ''}. "
                            f"Plan the smallest fix.\n\n{r.get('tail', '')}",
                        )
                        said.append(f"⚠️ {pr}: `{r['broken']}` fails on main itself. A fix is being planned first.")
                elif not r["ok"] and kind == "merge" and "midway" not in r:  # else a container could not do its work
                    if r.get("unpaid"):  # nobody's fault. It waits as an open pull request and is looked at again
                        e.update(state="pr", unrun=True, polled=int(now), why=r["why"])
                        unpaid(pr, e, r["unpaid"])
                    elif r.get("person"):
                        park(pr, i, e, r["why"], final=True, told=True)
                        st["hold"][pr] = int(now + 86400)
                        said.append(
                            f"🙋 {pr}: {r['why']}. I won't work around that. Change the repo's rule, or merge {e['url']} yourself. New work is paused for a day."
                        )
                    elif r.get("closed"):
                        memory.settle(sys.modules[__name__], pr, i, False)
                        st["seal"] = seal()
                        park(pr, i, e, r["why"], final=True)
                    elif r.get("stale") and e.get("stale", 0) < 4:
                        e.update(state="queued", stale=e.get("stale", 0) + 1)
                    elif r.get("stale") or r.get("infra"):
                        park(pr, i, e, r["why"], infra=True, log=True)
                    else:
                        again(pr, i, e, it, f"{r['why']}\n{r.get('tail', '')}", log=True)
                elif not r["ok"]:
                    same = kind == "verify" and r["sha"] == e.get("sha") and not r.get("spoilt")
                    e["sha"] = r.get("sha", e.get("sha"))
                    if r.get("infra"):
                        # what is finished stays finished, if only a container could not do its work
                        e["recheck"] = kind == "verify" or bool(r.get("keep"))
                        if r.get("keep") and p.get("auto") and not st["seen"].get(f"{pr}-untested"):
                            st["seen"][f"{pr}-untested"] = True  # it may need the owner, and trying again takes hours
                            what = f"{i} is not pushed" if r.get("unpushed") else f"I could not test {i}"
                            said.append(f"⚠️ {pr}: {what}: {r['why'][:300]}. I try it again later.")
                        park(pr, i, e, r["why"], infra=True, log=True, keep=bool(r.get("keep")))
                    elif same:
                        park(pr, i, e, f"the second attempt changed nothing. {r['why']}")
                    elif r["why"] == "could not open the pull request":
                        park(pr, i, e, r["why"] + ": " + r["tail"][-200:], infra=True)
                    else:
                        again(pr, i, e, it, f"{r['why']}\n{r.get('tail', '')}", log=True)
                elif kind == "publish":
                    again_for_you = e.pop("fixing", False)
                    e.pop("ask", None)
                    e.pop("answer", None)
                    # it waited as an open pull request, for checks GitHub had not run or for its review
                    e.pop("unrun", None)
                    back = e.pop("back", False) and not again_for_you
                    e.update(state="pr", url=r["url"], opened=int(now), head=r.get("sha"), why="")
                    if again_for_you and e.get("deep") == "fixing":
                        # the builder answered the review, and the checker passed that
                        e.setdefault("read_rounds", 1)  # an earlier version kept no count
                        if e["read_rounds"] < review.rounds(p):
                            e.update(deep="due", polled=int(now) - 540)  # a new reviewer reads the answer
                        else:
                            e["deep"] = "fixed"
                    unread = p.get("pr_review") and not p.get("local") and not e.get("deep")
                    if unread:
                        e.update(deep="due", polled=int(now) - 540)  # read in a minute, when GitHub has the push
                    if e.get("deep") == "due" and p.get("pr_review"):
                        e["why"] = review.due(p, e)
                    st["quota_hits"] = 0
                    if not back:  # the same pull request is not counted twice
                        record(pr, i, e, "pr updated" if again_for_you else "pr")
                        st["streak"] += 1
                    if st["streak"] >= 3:
                        st.update(ceiling=max(st["ceiling"], min(st["ceiling"] + 1, st["most"])), streak=0)
                    by_code = p.get("auto") and (p.get("local") or not p.get("review"))
                    if by_code and e.get("deep") not in review.WAITS:
                        e.update(state="merging", pid=spawn("merge", pr, i))
                    elif e.get("deep") in ("due", "fix"):  # not ready for anyone yet
                        if not by_code and unread:
                            said.append(f"📖 {i} has a pull request, and the code reviewer reads it first: {r['url']}")
                    else:
                        said.append(
                            f"🔁 {i} is updated and ready for you again: {r['url']}"
                            if again_for_you
                            else f"✅ {i} is ready for you to review: {r['url']}"
                        )
                elif kind == "merge":
                    e.update(state="merged", merged=int(now), url=r["url"])
                    st["bad"][pr] = 0
                    memory.settle(sys.modules[__name__], pr, i, True)
                    st["seal"] = seal()
                    record(pr, i, e, "merged")
                    st["digest"].append(
                        f"✅ {pr}: {it['goal'][:110]} {r['url']}"
                        + (" (install with: swarm upgrade)" if pr == "harness" else "")
                    )
                    if r.get("untested"):
                        said.append(
                            f"⚠️ {pr}: {i} landed next to another change, and I could not test the two together: {r['untested']}."
                        )
                    if r.get("broken"):
                        record(pr, i, e, "main broke")
                        intake.ask(
                            sys.modules[__name__],
                            st,
                            pr,
                            f"main-broken-{i}",
                            f"main is broken after {i}",
                            "Main is broken. Plan the smallest fix, or an item that undoes the change.\n\n"
                            + r["broken"],
                        )
                        said.append(
                            f"⚠️ {pr}: main broke when {i} landed next to another change. A fix is being planned first."
                        )
                else:
                    e.update(
                        sha=r["sha"], security=r.get("security", []), twice=r.get("twice", False), ui=r.get("ui", "")
                    )
                    e.update(hints=r.get("hints", []), risky=r["risky"])
                    if r.get("faults"):
                        e["faults"] = r["faults"]
                    verified(pr, i, e, it)
            elif now - e.get("polled", 0) > 600:
                e["polled"] = int(now)
                s, why, heard = steps.look_at_pr(sys.modules[__name__], p, e)
                wrote = e.pop("wrote", None)
                if wrote:  # what the owner or another trusted author asked for
                    corrected(pr, i, e, "comment", wrote)
                deep, calm = e.get("deep") if st["quota_until"] <= now else "", s in ("", "unpaid", "green")
                by_code = p.get("auto") and not p.get("review")
                mine = e.get("deep") in ("due", "fix", "passed") or e.get("unrun") or e.get("verify_at")
                if s == "theirs" and mine:
                    e["pushed"] = e.get("pushed", 0) + 1  # twice, because GitHub may be a moment behind a push
                    if e["pushed"] > 1:
                        if e.pop("verify_at", None):
                            e["fixing"] = False
                        leave(pr, i, e, "someone pushed to its pull request")
                    continue
                if s != "unknown":
                    e.pop("pushed", None)
                # a fix is done and could not be checked. What people wrote meanwhile is read once it is pushed
                if e.get("verify_at") and s not in ("merged", "closed"):
                    if e["verify_at"] <= now and s != "unknown":
                        del e["verify_at"]
                        e.update(state="verifying", why="", pid=spawn("verify", pr, i))
                    continue
                # the owner switched it off, or lowered the number
                off = deep == "due" and e.get("read_rounds", 0) >= review.rounds(p)
                if off and (calm or s in ("fix", "conflict")):  # so it goes on as it did before
                    e["why"] = ""
                    if e.get("read_rounds") and p.get("pr_review"):
                        e["deep"] = "passed"  # enough reviews are answered
                    else:
                        del e["deep"]
                        e.pop("read_rounds", None)  # if it is switched on again, there may be new code by then
                    if calm and by_code:
                        release(pr, i, e, p)
                        continue
                    if calm:
                        said.append(f"✅ {i} is ready for you to review: {e['url']}")
                elif deep == "passed" and by_code and s in ("", "green"):  # read, and nothing was asked meanwhile
                    release(pr, i, e, p)
                    continue
                elif deep == "due" and calm and not off:  # open, and nobody pushed to it or asked for a change
                    if review.ready(sys.modules[__name__]):
                        read(pr, i, e, it)
                        continue
                    e["why"] = "waiting for the code reviewer to be installed"
                elif deep == "fix" and (calm or s == "fix") and not review.short(pr_review_text(pr, i)):
                    leave(pr, i, e, "what the review found is lost")
                    continue
                elif deep == "fix" and (calm or s == "fix"):  # what the reviewer found goes to a builder
                    found = pr_found(pr, i)
                    why, heard = (f"{why}\n\n{found}", heard) if s == "fix" else (found, e.get("heard", ""))
                    s = "fix"
                if s in ("fix", "conflict") and st["quota_until"] <= now:
                    n = e.get("fixes", 0) + 1
                    if deep == "fix" and s == "fix" and n <= MAX_FIXES:
                        e["deep"] = "fixing"
                    if n > MAX_FIXES:  # no round is left, so a person decides
                        theirs(e)
                    if n <= MAX_FIXES:
                        e.update(fixing=True, fixes=n, attempt=0, round=e.get("round", 1) + 1)
                        e.update(before=e.get("heard", ""), heard=heard, ask=why, answer="")
                        if s == "conflict":  # code merges main; a bot is only needed if that fails
                            e.update(state="queued", queued=int(now))
                        else:
                            start(pr, i, e, it, why)
                    elif n == MAX_FIXES + 1:
                        e["fixes"] = n
                        record(pr, i, e, "left for you", told=True)
                        said.append(f"🙋 {i} still needs you after {MAX_FIXES} rounds of fixes: {e['url']}")
                elif s == "unpaid":
                    unpaid(pr, e, why)
                elif s == "green" and e.get("unrun"):  # the checks ran after all, so it takes its turn to merge
                    release(pr, i, e, p)
                elif s == "merged":
                    e.update(state="merged", merged=int(now), why="")
                    memory.settle(sys.modules[__name__], pr, i, True)
                    st["seal"] = seal()
                    record(pr, i, e, "merged")
                elif s == "closed":
                    memory.settle(sys.modules[__name__], pr, i, False)
                    st["seal"] = seal()
                    park(pr, i, e, "you closed its pull request without merging", final=True)
        except Exception as x:  # one bad item must not stop the others
            # Docker went away just before a bot was to start. The next pass does this again
            if getattr(x, "waits", ""):
                if "run" not in e:  # its cost is written down already
                    was.pop("run", None)
                e.clear()
                e.update({**was, "idle": True, "why": f"waiting: {x}"})
                if e["state"] == "pr":  # which is looked at again in ten minutes, as always
                    e.pop("idle")
                    e["polled"] = int(now)
            else:
                park(pr, i, e, f"scheduler error: {x}", infra=True)

    for a in st.get("security", {}).get("audits", {}).values():  # the officer shares the same usage limit
        if not dry and a["state"] == "running":
            c = board_card("swarm-security", a["card"])
            last = c["runs"][-1] if c and c["runs"] else None
            if last and (
                last["outcome"] == "rate_limited"
                or (last["outcome"] not in (None, "completed") and LOGIN.search(last["error"]))
            ):
                if (last["ended"] or 0) > a.get("quota_seen", 0):
                    a["quota_seen"] = last["ended"]
                    quota(last["error"], bool(LOGIN.search(last["error"])))
                elif c["status"] in ("blocked", "triage") and st["quota_until"] <= now:
                    card_command("swarm-security", "unblock", a["card"])

    if not dry:  # one item at a time goes through the final gate, so what is tested is exactly what lands on main
        for pr, p in projs.items():
            mine = {k: e for k, e in st["items"].items() if k.startswith(pr + "/")}
            plans = items(pr) if any(e["state"] == "queued" for e in mine.values()) else {}
            where = lambda k: plans.get(k.split("/", 1)[1], {}).get("repo", "")  # noqa: E731
            taken = {where(k) for k, e in mine.items() if e["state"] in ("publishing", "merging")}
            for _, k in sorted((e.get("queued", 0), k) for k, e in mine.items() if e["state"] == "queued"):
                if where(k) not in taken:  # one at a time in each repo
                    taken.add(where(k))
                    st["items"][k].update(state="publishing", pid=spawn("publish", pr, k.split("/", 1)[1]))
            if p.get("auto"):
                intake.finished(sys.modules[__name__], st, pr, p)
                idle = not any(
                    a["state"] == "running"
                    for n, a in st.get("security", {}).get("audits", {}).items()
                    if n.split(":")[0] == pr
                )
                found = items(pr) if idle else {}
                bad = validate(found, p)
                for i in found:  # fixes the security officer wrote
                    if i.startswith("SEC-") and i not in bad and f"{pr}/{i}" not in st["items"]:
                        st["items"][f"{pr}/{i}"] = {"state": "approved", "round": 1, "hash": fingerprint(found[i])}
        for plan in st["plans"].values():
            if plan.get("quota"):
                quota(*plan.pop("quota"))
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        evening = time.localtime(now).tm_hour >= 18
        if evening and time.localtime(now).tm_wday == 6 and st["seen"].get("board") != day:
            st["seen"]["board"] = day
            board = []
            for pr in projs:
                try:
                    board += reports.digest_lines(sys.modules[__name__], pr, st, now)
                except Exception as x:  # a summary must never stop the work
                    said.append(f"⚠️ {pr}: I could not make its scoreboard: {str(x)[:200]}")
            if board:
                said.append("📋 Scoreboard, last 28 days:\n" + "\n".join(board))
        if evening and st["digest"] and st["seen"].get("digest") != day:
            st["seen"]["digest"] = day
            said.append(
                "📋 Today:\n"
                + "\n".join(st["digest"][:30])
                + (f"\n…and {len(st['digest']) - 30} more: swarm status" if len(st["digest"]) > 30 else "")
            )
            st["digest"] = []

        said += lessons.tick(sys.modules[__name__], st, now)
        said += corrections.tick(sys.modules[__name__], st, now)

    # 2. start new items if there is room
    if st["quota_until"] > now:
        return said
    if not dry:
        said += improve.step(sys.modules[__name__], st, now)
    if exam.running(sys.modules[__name__]):  # an exam and real work would spoil each other's results
        return said
    try:
        m = probe()
    except (ValueError, KeyError, OSError) as x:
        # what this pass did is still saved, or the same steps would start again and again
        if not st["seen"].get("probe"):
            said.append(f"⚠️ I could not measure this computer, so no new work starts: {str(x)[:200]}")
        st["seen"]["probe"] = True
        return said
    st["seen"]["probe"] = False
    if not woken:  # two regular passes in a row count. Woken ones come within seconds, just after something heavy
        swap_up = m["swap_used_mb"] > st["seen"].get("swap", m["swap_used_mb"]) + 512
        st["seen"]["swap"] = m["swap_used_mb"]
        st["pressure"] = st["pressure"] + 1 if under_pressure(m) or swap_up else 0
    if st["pressure"] >= 2:
        st.update(ceiling=max(1, st["ceiling"] - 1), pressure=0, streak=0)
    if m["disk_free_gb"] < 10 and not st["seen"].get("disk"):
        said.append(f"💾 Only {m['disk_free_gb']} GB of disk is free. No new work will start until there is 10 GB.")
    st["seen"]["disk"] = m["disk_free_gb"] < 10
    busy = {k: e for k, e in st["items"].items() if at_work(e) and k.split("/")[0] in projs}
    # Free memory goes up and down, and bots use it. So it is news only when nothing runs, work waits and it lasts an hour.
    waits = any(e["state"] == "approved" and k.split("/")[0] in projs for k, e in st["items"].items())
    waits = waits or any(t["state"] == "new" and k.split("/")[0] in projs for k, t in st["triggers"].items())
    small = no_room(m) if waits and not busy and not st["seen"]["disk"] else ""
    st["seen"]["small"] = (st["seen"].get("small") or int(now)) if small else 0
    if small and now - st["seen"]["small"] >= 3600 and now - st["seen"].get("small-told", 0) > 86400:
        st["seen"]["small-told"] = int(now)
        said.append(f"🐢 Nothing has started for an hour, although work is waiting: {small}.")
    if not dry:
        said += officer.step(sys.modules[__name__], st, now, len(busy) < slots(m, st, 4))
        said += intake.step(sys.modules[__name__], st, now, slots(m, st, 4) > 0)
    busy.update(
        {f"audit/{n}": a for n, a in st.get("security", {}).get("audits", {}).items() if a["state"] == "running"}
    )
    lines = {}
    news = {
        "reviewer": "👀 {} wants a code review, but the reviewer is not installed. New work is on hold. In your clone of "
        "ticket-swarm, run `git pull` and `python3 install.py --add-reviewer`, then `hermes gateway restart`.",
        "limit": "⚠️ {}: {why}, so nothing new starts there. Correct it in harness.json and run `swarm resume`.",
        "container": "🐳 {}: {why}. Its proofs and checks run in a container, so nothing new starts there. I go on by myself when "
        "that is in order.",
        "runner": "🤖 {}: {why}. Its bots that do not run on Hermes wait for that. I go on by myself when it is in order.",
        "prs": "📬 {} has {most} pull requests waiting for you. New work is on hold.",
    }
    for pr, p in projs.items():
        found = items(pr)
        every = holds(st, pr, p, found, now)
        why, words = next(iter(every), ("", ""))
        if why == "paused" and any(e.get("idle") for k, e in st["items"].items() if k.startswith(pr + "/")):
            # work that had begun goes on in a pause, and now it waits for the owner
            for kind, more in every:
                if kind in ("limit", "container", "runner") and not st["seen"].get(f"{pr}-{kind}"):
                    said.append(news[kind].format(pr, why=more))
                    st["seen"][f"{pr}-{kind}"] = True
        if why in ("paused", "docker"):  # the owner was told when it began
            continue
        for kind, text in news.items():  # in the order of holds(), so all before this one are over
            if kind == why and not st["seen"].get(f"{pr}-{kind}"):
                said.append(text.format(pr, why=words, most=p.get("max_open_prs", 5)))
            st["seen"][f"{pr}-{kind}"] = kind == why
            if kind == why:
                break
        if why:
            continue
        bad = validate(found, p)
        state = lambda i: st["items"].get(f"{pr}/{i}", {}).get("state")  # noqa: E731
        ready = [
            i
            for i in found
            if state(i) == "approved" and i not in bad and all(settled(st, pr, b) for b in found[i]["blocked_by"])
        ]
        ready.sort(key=lambda i: (found[i].get("priority", 9), i))
        lines[pr] = (found, ready)
    turns = dict(st["turns"])
    running = lambda pr: sum(k.startswith(pr + "/") for k in busy)  # noqa: E731
    while lines and len(busy) < slots(m, st, 12):
        # the project with the least running goes first, then the one that has waited longest
        pr = min(lines, key=lambda x: (running(x), turns.get(x, 0), x))
        found, ready = lines[pr]
        if not ready or running(pr) >= projs[pr].get("max_builders", 4):
            del lines[pr]
            continue
        i = ready.pop(0)
        if in_its_way(st, pr, found, i):
            continue
        e = st["items"][f"{pr}/{i}"]
        if fingerprint(found[i]) != e.get("hash"):
            if not dry:
                park(pr, i, e, "its plan changed after you approved it")
            continue
        turns[pr] = now
        if dry:
            said.append(f"would start {pr}/{i}")
            busy[f"{pr}/{i}"] = e
            continue
        st["turns"][pr] = now
        try:
            start(pr, i, e, found[i])
            busy[f"{pr}/{i}"] = e
        except Exception as x:
            if not getattr(x, "waits", ""):  # else the next pass says what is missing, and it keeps its place
                park(pr, i, e, f"could not start: {x}", infra=True)
    return said


# ---------- keep or reject a change to the agents ----------
def keep_change(old, new, max_cost_rise=0.20):
    """Compare two exam results from the same project. A change proven on one project says nothing about another.

    Self-Harness rule: neither exam set may get worse, one must improve, and cost per solved task may not rise past the
    project's limit (eval.max_cost_rise in its harness.json)."""
    for s in ("practice", "held_out"):
        if new[s]["runs"] != old[s]["runs"] or not new[s]["runs"]:
            return False, f"{s}: the two versions did not run the same number of tasks"
    d = {s: new[s]["passed"] - old[s]["passed"] for s in ("practice", "held_out")}
    if min(d.values()) < 0:
        return False, f"got worse on {min(d, key=d.get)}"
    if max(d.values()) == 0:
        return False, "no improvement"

    def per(x):
        return sum(x[s]["cost"] for s in d) / max(1, sum(x[s]["passed"] for s in d))

    if per(new) > per(old) * (1 + max_cost_rise):
        return False, "cost per solved task rose too much"
    return True, f"practice +{d['practice']}, held-out +{d['held_out']}"


# ---------- commands ----------
def owner_only():
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("HERMES_KANBAN_TASK"):
        sys.exit("Only the owner can do this, from a terminal.")


def new_project(name, repo):
    """Every project gets the same empty folder; the bots stay the same and learn it from there."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", name):
        sys.exit("use lowercase letters, digits and dashes for the name")
    if (home(name) / "harness.json").exists():
        sys.exit("that project already exists")
    plan = ROOT / "proposed" / name
    h = load(plan / "harness.json", {})
    repo = str(Path(repo or h.get("repo", "")).expanduser()) if repo or h.get("repo") else ""
    if not repo or not (Path(repo) / ".git").exists():
        sys.exit("give the path to the project's git repo")
    head = sh(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=repo).stdout.strip()
    base = {
        "repo": repo,
        "main": head.split("/", 1)[1] if "/" in head else "main",
        "branch": "{id}-s1",
        "setup": "",
        "checks": [],
        "protected": ["CLAUDE.md", "AGENTS.md", ".githooks", ".github"],
        "risky": [],
        "also_allowed": [],
        "max_builders": 4,
        "max_open_prs": 5,
        "security_audit": True,
        "auto": True,
        "review": True,
        "merge": "squash",
        "sources": [],
        **load(ROOT / "defaults.json", {}),
        "eval": {"practice": 15, "held_out": 10, "sealed": 5, "security": 3, "runs_per_task": 3, "max_cost_rise": 0.2},
    }
    h = {**base, **h, "repo": repo, "board": f"swarm-{name}", "enabled": False}
    rules = (
        (plan / "rules.md").read_text()
        if (plan / "rules.md").exists()
        else (
            f"# {name} rules\n\nThe repo's `CLAUDE.md` or `AGENTS.md` wins over this file. Keep this file under 8,000 characters.\n"
        )
    )
    if len(rules) > 8000:
        sys.exit("the proposed rules are over 8,000 characters")
    r = sh(["hermes", "kanban", "boards", "create", h["board"], "--name", name, "--default-workdir", repo])
    if r.returncode and "exist" not in (r.stdout + r.stderr).lower():
        sys.exit("could not create its board: " + (r.stderr or r.stdout).strip()[-200:])
    for d in ("items", "inbox", "intake", "eval/tasks", "eval/results", "security"):
        (home(name) / d).mkdir(parents=True, exist_ok=True)
    save(home(name) / "harness.json", h)
    (home(name) / "rules.md").write_text(rules)
    (home(name) / "security/checklist.md").write_text(
        "# Extra security checks for this project\n\nAdded with `swarm accept-check`.\n"
    )
    memory.write(sys.modules[__name__], name, [])
    checks = ", ".join(h["checks"]) or "none yet, only the proof on each item"
    print(
        f"Added {name}. Checks before each pull request: {checks}\n"
        f"Rules: {home(name)}/rules.md\n"
        + (
            'You merge its pull requests. For automatic merges, set "review": false in its harness.json.\n'
            if h.get("review")
            else "Work that passes every check is merged without a person.\n"
        )
        + f"Building is off. Turn it on with: swarm on {name}"
    )


def main(a):
    if not a or a[0] in ("-h", "--help"):
        return print(__doc__)
    cmd = a[0]
    if cmd == "_verify":
        return do_verify(a[1], a[2])
    if cmd == "_prepare":
        return do_prepare(a[1], a[2])
    if cmd == "_bot":
        return runners.supervise(sys.modules[__name__], a[1])
    if cmd == "_watch":
        return wake.watch(sys.modules[__name__], a[1])
    if cmd == "_intel":
        return officer.refresh(sys.modules[__name__])
    if cmd == "memory":
        n = memory.read(sys.modules[__name__], a[1])
        marked = gone.marks(sys.modules[__name__], a[1])
        return print(
            "\n".join(
                f"{k}. {x['note']}  [{x['by']}, {x['from']}{'' if x['kept'] else ', pending merge'}]"
                f"{'  (' + gone.mark(x, marked) + ')' if gone.mark(x, marked) else ''}"
                for k, x in enumerate(n, 1)
            )
            or "Nothing yet."
        )
    if cmd == "checks":
        c = load(home(a[1]) / "security/suggested-checks.json", [])
        return print(
            "\n".join(f"{n}. {x['check']}\n   Why: {x['why']}  {x['source']}" for n, x in enumerate(c, 1))
            or "No suggestions."
        )
    if cmd == "exam":
        return exam.command(sys.modules[__name__], a[1:])
    if cmd == "ui" and a[2:3] == ["--at"]:  # a builder in an exam runs this on its copy, which is no item
        return sys.exit(exam.look(sys.modules[__name__], a[1], "".join(a[3:4]), a[4:]))
    if cmd == "ui":  # a builder runs this on its own item
        it = items(a[1])[a[2]]
        p = at(json.loads((home(a[1]) / "harness.json").read_text()), it)
        wt = worktree(p, a[2])[0]
        p = frontend.resolve(sys.modules[__name__], p, it["area"], near=True)
        if not p:
            return print("This item changes no screens, so there is nothing to open.")
        new = git(wt, "ls-files", "-o", "--exclude-standard").stdout.splitlines()
        files = git(wt, "diff", "--name-only", f"origin/{p.get('main', 'main')}").stdout.splitlines() + new
        it = {**it, "routes": frontend.routes(p["frontend"], files)}
        why, text = frontend.run(sys.modules[__name__], p, a[1], a[2], it, wt)
        print(text)
        if why and why != frontend.PROBLEMS and p["frontend"].get("auto"):
            return print(
                "\nThe check could not run. If your change did not cause that, go on: the checker will test by hand."
            )
        return sys.exit(1 if why else 0)
    if cmd == "tickets":  # read only
        k = {}
        p = load(home(a[1]) / "harness.json", {})
        for s in (s for s in p.get("sources", []) if s["type"] == "tickets"):
            got, k = intake.tickets(p, s, intake.finished_ids(load(ROOT / "state.json", new_state()), a[1]))
            print(
                "\n".join(
                    f"{x['repo']:<20} {x['title'][:90]}"
                    for x in sorted(got.values(), key=lambda x: (x["rank"], x["weight"]))
                )
            )
        return print(json.dumps(k, indent=2))
    if cmd == "_merge":
        return do_merge(a[1], a[2])
    if cmd == "inbox":
        if not (home(a[1]) / "harness.json").exists() or not " ".join(a[2:]).strip():
            sys.exit('use: swarm inbox <project> "what you want"')
        f = home(a[1]) / "inbox" / f"{time.strftime('%Y%m%d-%H%M%S')}.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(" ".join(a[2:]) + "\n")
        return print(f"Got it. It will be planned within about 10 minutes: {f}")
    if cmd == "_improve":
        return trial.sit(sys.modules[__name__], a[1])
    if cmd == "_publish":
        return do_publish(a[1], a[2])
    if cmd == "score":
        print("\n".join(score(x) for x in a[1:] or projects()))
        return print("\n".join(lessons.top(sys.modules[__name__], load(ROOT / "state.json", {}), time.time())), end="")
    if cmd == "security":
        names = a[1:] or [f.parent.name for f in sorted((ROOT / "projects").glob("*/harness.json"))]
        return print("\n".join([*(security_report(x) for x in names), reports.settings_report(sys.modules[__name__])]))
    if cmd == "validate":
        p = load(home(a[1]) / "harness.json", {})
        bad = validate(items(a[1]), p)
        print("\n".join(f"{i}: {w}" for i, w in bad.items()) or f"{len(items(a[1]))} items, no problems")
        every = cleanup.places(p) if p.get("repo") or p.get("repos") else [p]
        wrong = list(dict.fromkeys(x for x in map(runners.wrong, every) if x))
        missing = [runners.not_ready(sys.modules[__name__], q) for q in every]
        for x in [*wrong, *dict.fromkeys(filter(None, missing))]:
            print(f"settings: {x}")
        return sys.exit(1 if bad or wrong else 0)
    # before the lock, because a slow computer must hold up nobody else
    room = reports.no_start(sys.modules[__name__], lambda: probe(5)) if cmd == "status" else None
    lock = open(ROOT / "state.lock", "w")
    # the watcher tries again by itself, and a person is told
    until = time.time() + (0 if "--woken" in a or "--dry-run" in a else LOCK_WAIT)
    code = lambda: (Path(__file__).stat().st_ino, Path(__file__).stat().st_mtime_ns)  # noqa: E731
    mine = code()
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if cmd == "tick" else 0))
            break
        except BlockingIOError:
            if time.time() >= until:
                if "--dry-run" in a or sys.stdout.isatty():
                    print("Another pass or command is running, so nothing was done. Try again in a moment.")
                return None
            time.sleep(0.2)
    if cmd == "tick" and code() != mine:  # it waited for `swarm upgrade`. The next pass has the new code
        return None
    st = {**new_state(), **load(ROOT / "state.json", {})}
    if cmd == "_clean":
        if st["enabled"]:
            cleanup.sweep(sys.modules[__name__], st, only="".join(a[1:]))
        return save(ROOT / "state.json", st)
    if cmd == "status":
        return print(reports.status(sys.modules[__name__], st, room))
    if cmd == "tick":
        dry, woken, began = "--dry-run" in a, "--woken" in a, time.time()
        if dry:
            st["enabled"] = True
        said = tick(st, dry=dry, woken=woken)
        if dry:
            return print("\n".join(said)) if said else None
        me, st["passed"] = sys.modules[__name__], began
        said = st.pop("unsaid", []) + said
        if woken:  # only what a regular pass prints reaches the owner
            save(ROOT / "state.json", {**st, "unsaid": said})
            if st["enabled"] and any(what == "stop" for _, what in cleanup.todo(me, st, time.time())):
                clean_up("stop")  # a bot whose item is over must not go on. The rest waits for a regular pass
            return None
        running = st["enabled"] and any(True for look in (wake.cards, wake.steps) for _ in look(me, st))
        st["watcher"] = f"{began:.6f}" if running else ""
        save(ROOT / "state.json", st)
        if running:
            try:
                wrong = wake.start(me, st["watcher"])
                fault = wrong and f"stopped: {security.redact(wrong)[:200]}. See swarm/jobs/watch.log.1."
            except OSError as x:
                fault = f"could not start: {x}"
            if fault and began - st["seen"].get("watcher", 0) > 86400:  # the regular passes go on without it
                said.append(f"⚠️ Finished work may wait for the next regular pass, because the watcher {fault}")
                st["seen"]["watcher"] = int(began)
                save(ROOT / "state.json", st)
        if said:  # first, because they are no longer in the state
            print("\n".join(said), flush=True)
        if st["enabled"] and cleanup.due(me, st, time.time()):
            clean_up()
        return None
    if cmd not in (
        "approve",
        "retry",
        "resume",
        "pause",
        "audit",
        "accept-check",
        "remember",
        "forget",
        "new",
        "on",
        "off",
        "upgrade",
        "parallel",
        "improve",
        "suggestion",
    ):
        sys.exit(f"unknown command: {cmd}")
    owner_only()
    me, clean = sys.modules[__name__], st.get("seal") == seal()
    if cmd in ("remember", "forget", "on", "off") and not (home(a[1]) / "harness.json").exists():
        sys.exit(f"no project called {a[1]}")
    if cmd in ("resume", "pause"):
        st["enabled"] = cmd == "resume"
        if cmd == "resume":
            st["seal"], st["hold"], st["bad"] = seal(), {}, {}
            if st["pause"] == "login":  # you may just have signed in. A usage limit still runs its course
                st["quota_until"] = min(st["quota_until"], 1)
            for name, p in projects().items():
                if not (HERMES / "kanban/boards" / p["board"]).exists():
                    r = sh(
                        [
                            "hermes",
                            "kanban",
                            "boards",
                            "create",
                            p["board"],
                            "--name",
                            name,
                            "--default-workdir",
                            main_repo(p),
                        ]
                    )
                    if r.returncode and "exist" not in (r.stdout + r.stderr).lower():
                        sys.exit(f"could not create the board for {name}: " + (r.stderr or r.stdout).strip()[-200:])
        print("Scheduler is " + ("on" if st["enabled"] else "off. Running bots will finish their current item."))
    elif cmd == "parallel":
        if len(a) < 2 or not re.fullmatch(r"[1-9]|1[0-2]", a[1]):
            sys.exit("say how many items may run at once, from 1 to 12: swarm parallel 3")
        st["most"] = st["ceiling"] = int(a[1])
        print(f"Up to {a[1]} at once, less when this machine is busy or a usage limit is reached")
    elif cmd == "upgrade":
        upgrade.upgrade(sys.modules[__name__], st, "--back" in a)
    elif cmd == "improve":
        improve.command(me, st, a[1:])
    elif cmd == "suggestion":
        corrections.command(me, st, a[1:])
    elif cmd == "audit":
        if a[1] not in audited():
            sys.exit("security_audit is not on for that project")
        s = st.setdefault("security", {"intel": 0, "audits": {}})
        for n in officer.units(sys.modules[__name__]):
            if n.split(":")[0] == a[1]:
                s["audits"].setdefault(n, {"state": "idle"})["asked"] = True
        print(
            f"A security audit of {a[1]} will start on the next pass"
            + ("." if st["enabled"] else " after you run `swarm resume`.")
        )
    elif cmd == "accept-check":
        f = home(a[1]) / "security/suggested-checks.json"
        c = load(f, [])
        x = c.pop(int(a[2]) - 1)
        with open(home(a[1]) / "security/checklist.md", "a") as out:
            out.write(f"- {x['check']} (source: {x['source']})\n")
        save(f, c)
        print("Added: " + x["check"])
    elif cmd == "remember":
        memory.add(me, a[1], [memory.owners(a[2:])], "owner", "you", kept=True)
        print("Every bot will know this when it works on " + a[1])
    elif cmd == "forget":
        n = memory.read(me, a[1])
        print("Forgot: " + n.pop(int(a[2]) - 1)["note"])
        memory.write(me, a[1], n)
    elif cmd in ("on", "off"):
        h = json.loads((home(a[1]) / "harness.json").read_text())
        save(home(a[1]) / "harness.json", {**h, "enabled": cmd == "on"})
        print(f"Building is {cmd} for {a[1]}")
    elif cmd == "new":
        new_project(a[1], a[2] if len(a) > 2 else "")
    elif cmd == "approve":
        found = items(a[1])
        bad = validate(found, load(home(a[1]) / "harness.json", {}))
        for i in a[2:] or list(found):
            if i in bad or i not in found:
                print(f"skipped {i}: {bad.get(i, 'not found')}")
            elif f"{a[1]}/{i}" not in st["items"]:
                print(f"approved {i}: {found[i]['goal']}\n    proof: {found[i]['proof']}")
                st["items"][f"{a[1]}/{i}"] = {"state": "approved", "round": 1, "hash": fingerprint(found[i])}
    else:
        e = st["items"].get(f"{a[1]}/{a[2]}")
        if not e or e["state"] not in ("parked", "set aside"):
            sys.exit("that item is not parked")
        it = items(a[1]).get(a[2])
        if it is None or a[2] in validate(items(a[1]), load(home(a[1]) / "harness.json", {})):
            sys.exit("fix that item's plan first")
        st["items"][f"{a[1]}/{a[2]}"] = {
            "state": "approved",
            "round": e.get("round", 1) + 1,
            "hash": fingerprint(it),
            "cards": e.get("cards", []),
            **{k: e[k] for k in ("from", "asked", "reviews", "review_fails") if k in e},
        }
        print(f"{a[2]} will be tried again: {it['goal']}\n    proof: {it['proof']}")
    if clean:  # an owner command may change sealed files, but never hides an earlier unexplained change
        st["seal"] = seal()
    save(ROOT / "state.json", st)


if __name__ == "__main__":
    main(sys.argv[1:])
