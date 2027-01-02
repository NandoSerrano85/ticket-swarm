"""Puts things back when work ends: stops what still runs, removes the worktree, and later the branch, cards and files.

It runs on its own after a scheduler pass, and holds the scheduler's lock so that nothing starts on what it is removing.
Nothing that exists only here is thrown away at once: see `release`."""

import contextlib
import hashlib
import os
import re
import shutil
import signal
import sqlite3
import time
from pathlib import Path

import container
import inside

DAY = 86400
OVER = ("merged", "set aside", "replaced", "dropped")
PARKED_DAYS = 3  # a parked item may be tried again soon, so its folder stays a while
KEEP_DAYS = 14  # how long an unmerged branch and the records of an item stay
AT_ONCE = 5  # items per pass, so the scheduler never waits long
MARK = "ticketswarm"  # set in git's own settings for a branch, so only branches we made are ever reused or deleted


def places(p):
    """The project once for each of its repos."""
    return [{**p, **r, "repo_name": n} for n, r in p["repos"].items()] if p.get("repos") else [p]


def folder(p, i):
    return Path(p["repo"]).expanduser() / ".worktrees" / f"swarm-{i}"


def branch_of(p, i):
    return p.get("branch", "{id}-s1").format(id=i)


# ---------- processes ----------
NO_TERMINAL = ("?", "??", "-")  # what `ps` shows for a program without one


def processes(sw):
    r = sw.sh(["ps", "-A", "-ww", "-o", "pid=,ppid=,uid=,tty=,args="])
    rows = [ln.split(None, 4) for ln in r.stdout.splitlines()]
    return {int(x[0]): (int(x[1]), int(x[2]), x[3], x[4]) for x in rows if len(x) == 5}


def cwd_of(sw, pids):
    if Path("/proc/self/cwd").exists():
        out = {}
        for pid in pids:
            try:
                out[pid] = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
        return out
    if not pids:
        return {}
    got, pid = {}, 0
    for ln in sw.sh(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, pids))]).stdout.splitlines():
        if ln[:1] == "p":
            pid = int(ln[1:])
        elif ln[:1] == "n":
            got[pid] = ln[1:]
    return got


def left_behind(sw, wt):
    """Processes a finished bot or check left running in this folder, such as a dev server.

    Only ones that lost their parent and have no terminal, so a person's own shell or editor there is never touched."""
    table, wt = processes(sw), os.path.realpath(wt)
    kids = {}
    for pid, (parent, *_) in table.items():
        kids.setdefault(parent, []).append(pid)
    top = {1} | {n for n, x in table.items() if re.match(r"(\S*/)?(systemd|launchd|init)\b", x[3])}
    lost = [n for n, x in table.items() if x[0] in top and n not in top and n != os.getpid() and x[1] == os.getuid()]
    out = []
    for pid, where in cwd_of(sw, lost).items():
        if where != wt and not where.startswith(wt + "/"):
            continue
        family, todo = [], [pid]
        while todo:
            family.append(todo.pop())
            todo += kids.get(family[-1], [])
        busy = any(table[n][2] not in NO_TERMINAL or re.search(r"\bhermes\b|swarm\.py", table[n][3]) for n in family)
        if not busy:
            out += family
    return out


def stop_processes(sw, wt):
    pids = left_behind(sw, wt)
    for how, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 0)):
        for pid in pids:
            try:
                os.kill(pid, how)
            except OSError:
                pass
        until = time.time() + wait
        while pids and time.time() < until:
            pids = [n for n in pids if sw.alive(n)]
            time.sleep(0.1)
    return pids


# ---------- one item ----------
def end_card(sw, board, card):
    """Put a card away. If a bot still works on it, that is stopped first, before it spends more tokens."""
    c = sw.board_card(board, card)
    if c and c["status"] == "running":
        sw.card_command(board, "reclaim", card, "--reason", "swarm: this work has ended")
    if c and c["status"] != "archived":
        sw.card_command(board, "archive", card)


def halt(sw, board, card):
    """Stop a bot that still works. `stopped` once its card was put away in an earlier pass and its program has ended, `done`
    if it finished just before, and else `waits`: then it is tried again on the next pass. A program that Hermes is just
    starting cannot be seen yet, so putting the card away is never the last step."""
    try:
        c = sw.board_card(board, card)
        if c and c["status"] == "archived":
            return "stopped" if sw.wake.gone(sw, card) else "waits"
        if c and c["status"] == "running":
            sw.card_command(board, "reclaim", card, "--reason", "swarm: it cost too much")
            c = sw.board_card(board, card)
        limited = c and c["status"] == "blocked" and c["runs"] and c["runs"][-1]["outcome"] == "rate_limited"
        if c and (c["status"] == "ready" or limited):  # it would be started again
            sw.card_command(board, "archive", card)
            return "waits"
    except sqlite3.Error:
        return "waits"
    return "waits" if not c or c["status"] == "running" else "done"


def stop_card(sw, p, e):
    c = sw.board_card(p["board"], e["card"])
    if c and c["status"] in ("running", "ready"):
        end_card(sw, p["board"], e["card"])


def working(sw, e):
    """A step of ours, such as a check, still runs for this item."""
    return bool(e.get("pid")) and "swarm.py" in processes(sw).get(e["pid"], ("", "", "", ""))[3]


def drop_folder(sw, p, wt):
    """Remove one of our worktrees. A folder that is not a worktree of this repo is left alone."""
    shared = lambda d: sw.git(d, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()  # noqa: E731
    if wt.is_symlink() or not (wt / ".git").is_file() or not shared(wt) or shared(wt) != shared(p["repo"]):
        raise RuntimeError(f"{wt} is not a worktree of this repo, so it was left alone")
    r = sw.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=p["repo"], timeout=300)
    if wt.exists():
        if "locked" in r.stderr:
            raise RuntimeError(f"{wt} is locked")
        shutil.rmtree(wt)
        sw.git(p["repo"], "worktree", "remove", "--force", str(wt))  # git's own note of it
    sw.steps.marker(wt).unlink(missing_ok=True)


def note(sw, repo, branch):
    """Where the mark of a branch is kept, if git's settings were locked when it was made."""
    name = f"{os.path.realpath(Path(repo).expanduser())}\n{branch}"
    return sw.ROOT / "marks" / hashlib.sha256(name.encode()).hexdigest()[:32]


def dropped(sw, repo, branch):
    """Where it is kept that the mark of a deleted branch is still to be taken out of git's settings."""
    return note(sw, repo, branch).with_suffix(".gone")


def ours(sw, repo, branch):
    if dropped(sw, repo, branch).exists():
        return False  # the mark is left from a branch of ours that is gone
    return bool(sw.git(repo, "config", f"branch.{branch}.{MARK}").stdout.strip()) or note(sw, repo, branch).exists()


def mark(sw, repo, branch):
    """Say that the branch is one of ours. git's settings are locked while a command of a bot on Claude Code runs in the
    repo, and then a file of our own says it. Returns what git said, if the mark could not be made."""
    dropped(sw, repo, branch).unlink(missing_ok=True)
    r = sw.sh(["git", "config", f"branch.{branch}.{MARK}", "true"], cwd=repo)
    if r.returncode and "could not lock config" in r.stderr:
        note(sw, repo, branch).parent.mkdir(exist_ok=True)
        note(sw, repo, branch).touch()
        return None
    return r if r.returncode else None


def tip_of(sw, p, branch):
    return sw.git(p["repo"], "rev-parse", "-q", "--verify", f"refs/heads/{branch}").stdout.strip()


def drop_branch(sw, p, branch, tip):
    """Delete a branch we made, but only if nobody has added to it since."""
    if tip and ours(sw, p["repo"], branch) and tip_of(sw, p, branch) == tip:
        sw.git(p["repo"], "branch", "-D", branch)  # git refuses if someone has it checked out
        if not tip_of(sw, p, branch):
            unmark(sw, p["repo"], branch)


def unmark(sw, repo, branch):
    """Take the mark of a branch that is gone, so that a later branch of a person with its name is not taken for ours.
    git's settings may be locked just now, and then a later pass tries again."""
    r = sw.sh(["git", "config", "--unset-all", f"branch.{branch}.{MARK}"], cwd=repo)
    gone = dropped(sw, repo, branch)
    if r.returncode in (0, 5):  # 5: there was none
        gone.unlink(missing_ok=True)
        note(sw, repo, branch).unlink(missing_ok=True)
    else:
        gone.parent.mkdir(exist_ok=True)
        sw.save(gone, [str(repo), branch])


def unmark_dropped(sw):
    for f in (sw.ROOT / "marks").glob("*.gone"):
        repo, branch = sw.load(f, ["", ""])
        if Path(repo).expanduser().is_dir():
            unmark(sw, repo, branch)
        else:
            f.unlink()


def unsee(sw, q, i):
    """With the folder and the branch of an item, what a bot did there is gone, and so the note that one worked there."""
    wt = folder(q, i)
    if not wt.exists():
        sw.runners.codex.forget(sw, wt)
    if not wt.exists() and not tip_of(sw, q, branch_of(q, i)):
        sw.runners.seen_by_a_bot(sw, wt).unlink(missing_ok=True)


def release(sw, st, p, pr, i, e):
    """The item is over. Its folder goes now. Edits that were never committed are saved as a patch, and a branch that was
    not merged stays for KEEP_DAYS."""
    trouble = None
    for q in places(p):
        wt, branch = folder(q, i), branch_of(q, i)
        lost = (
            inside.take(sw, q, wt, inside.SHORT) if wt.exists() else ""
        )  # if this cannot be done now, the folder stays
        if lost:
            st["digest"].append(f"✂️ {pr}: some commits of {i} are not on its branch: {lost}"[:400])
        try:
            sw.steps.faults.drop(sw, q, wt)  # left by a check that was killed
        except Exception as x:  # all else is still cleaned, and this is tried again
            trouble = x
        try:
            container.drop(sw, q, wt)
        except Exception as x:
            trouble = x
        if wt.exists():
            sw.runners.nested(sw, wt)  # before git looks at the folder
            sw.steps.restore(sw, wt)
            stop_processes(sw, wt)
            # Another repo in here may have settings of its own that run a program, so git does not look into it
            r = sw.git(wt, "status", "--porcelain", "--ignore-submodules=dirty")
            if r.returncode or r.stdout.strip():
                patch = sw.ROOT / "jobs" / f"{pr}-{i}-unfinished.patch"
                patch.parent.mkdir(exist_ok=True)
                for cmd in (
                    ["add", "-A", "-N"],
                    ["diff", "--binary", "--ignore-submodules=dirty", f"--output={patch}", "HEAD"],
                ):
                    r = sw.git(wt, *cmd)
                    if r.returncode:  # the folder stays until its edits are safe
                        raise RuntimeError("could not save its edits: " + r.stderr.strip()[-120:])
            on = sw.git(wt, "branch", "--show-current").stdout.strip()
            drop_folder(sw, q, wt)
            if on == branch:
                mark(sw, q["repo"], branch)  # for work begun before marks existed
        tip = tip_of(sw, q, branch)
        if tip and e["state"] == "merged" and tip == e.get("head"):
            drop_branch(sw, q, branch, tip)
            drop_remote(sw, q, e, branch)
        elif tip:
            e.setdefault("tips", {})[q.get("repo_name", "")] = tip
        unsee(sw, q, i)
    for card in dict.fromkeys([*e.get("cards", []), *([e["card"]] if e.get("card") else [])]):
        end_card(sw, p["board"], card)
    if trouble:
        raise trouble


def drop_remote(sw, p, e, branch):
    """The merged branch on GitHub, if it still holds exactly what was merged."""
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/", e.get("url", ""))
    if m:
        ref = f"repos/{m[1]}/git/ref/heads/{branch}"
        if sw.sh(["gh", "api", ref, "--jq", ".object.sha"], cwd=p["repo"]).stdout.strip() == e["head"]:
            sw.sh(["gh", "api", "-X", "DELETE", ref.replace("/git/ref/", "/git/refs/")], cwd=p["repo"])


def forget(sw, p, pr, i, e):
    """The last traces, some time later. The run record used by `swarm score` stays."""
    for q in places(p):
        drop_branch(sw, q, branch_of(q, i), e.get("tips", {}).get(q.get("repo_name", "")))
        unsee(sw, q, i)
    jobs = sw.ROOT / "jobs"
    for kind in ("prepare", "verify", "publish", "merge"):
        for end in ("json", "log"):
            (jobs / f"{pr}-{i}-{kind}.{end}").unlink(missing_ok=True)
    for name in ("check.json", "review.json", "pr-review.json", "merged.json", "unfinished.patch"):
        (jobs / f"{pr}-{i}-{name}").unlink(missing_ok=True)
    slug = re.escape(re.sub(r"[^A-Za-z0-9-]", "_", f"swarm-{pr}-{i}"))
    for f in jobs.glob("swarm-*.md"):
        if re.fullmatch(slug + r"-\d+-(build|review|pr-review|check2?)-\d+", f.stem):
            f.unlink()
    sw.frontend.clear(jobs / "ui" / f"{pr}-{i}")
    sw.runners.remove(sw, e.get("cards", []))


# ---------- all of it ----------
def todo(sw, st, now):
    """(item, what to do), read only. The scheduler asks this to see whether a cleaning is needed."""
    projs = sw.projects()
    for key, e in st["items"].items():
        pr = key.split("/", 1)[0]
        if pr not in projs or e["state"] not in ("parked", *OVER):
            continue
        if e.get("card") and e.get("stopped") != e["card"]:
            yield key, "stop"
        if e.get("cleaned"):  # an item that is only parked may still be wanted, so its branch stays
            if e["state"] in OVER and not e.get("forgotten") and now - e["cleaned"] > KEEP_DAYS * DAY:
                yield key, "forget"
        elif e["state"] in OVER:
            yield key, "release"
        elif not e.get("ended"):
            yield key, "note"
        elif now - max(e["ended"], e.get("retry_at", 0)) > PARKED_DAYS * DAY:
            yield key, "release"


def idle_audits(sw, st):
    """Checkouts the security officer no longer needs."""
    audits = st.get("security", {}).get("audits", {})
    busy = {n.split(":")[0] for n, a in audits.items() if a["state"] == "running"}
    return [
        (q, folder(q, "security"))
        for n, p in {**sw.audited(), **sw.projects()}.items()
        if n not in busy
        for q in places(p)
        if folder(q, "security").exists()
    ]


def due(sw, st, now):
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if any((sw.ROOT / "marks").glob("*.gone")):
        return True
    return st["seen"].get("swept") != day or any(True for _ in todo(sw, st, now)) or bool(idle_audits(sw, st))


def sweep(sw, st, now=None, only=""):
    """`only` limits it to one kind of work. That is for after an extra pass, and those can follow each other within seconds,
    so a failure then does not count as one of the three tries."""
    now = now or time.time()
    projs, heavy = sw.projects(), 0
    for key, what in list(todo(sw, st, now)):
        (pr, i), e = key.split("/", 1), st["items"][key]
        if only not in ("", what):
            continue
        if what in ("release", "forget"):
            heavy += 1
            if heavy > AT_ONCE or working(sw, e):
                continue
        try:
            if what == "stop":
                stop_card(sw, projs[pr], e)
                e["stopped"] = e["card"]
            elif what == "note":
                e["ended"] = int(now)
            elif what == "release":
                release(sw, st, projs[pr], pr, i, e)
                e["cleaned"] = int(now)
            else:
                forget(sw, projs[pr], pr, i, e)
                e["forgotten"] = True
        except Exception as x:  # one item that cannot be cleaned must not stop the others, or be tried for ever
            if only:
                continue
            e["clean_tries"] = e.get("clean_tries", 0) + 1
            if e["clean_tries"] >= 3:
                e.update(
                    {"stop": {"stopped": e.get("card")}, "forget": {"forgotten": True}}.get(what, {"cleaned": int(now)})
                )
                e["clean_tries"] = 0
                st["digest"].append(f"🧹 {pr}: could not clean up after {i}: {str(x)[:160]}")
    if only:
        return
    unmark_dropped(sw)
    for p, wt in idle_audits(sw, st):
        try:
            stop_processes(sw, wt)
            drop_folder(sw, p, wt)
        except Exception:  # the next audit makes the folder right again
            pass
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if st["seen"].get("swept") != day:
        st["seen"]["swept"] = day
        daily(sw, projs, now)


def daily(sw, projs, now):
    for board in {*(p["board"] for p in projs.values()), "swarm-security", "swarm-exam"}:
        sw.sh(["hermes", "kanban", "--board", board, "gc"])  # its old logs and events

    def older(f, days):
        with contextlib.suppress(FileNotFoundError):  # something that works just now may take it away
            return now - f.stat().st_mtime > days * DAY
        return False

    found = [*(sw.ROOT / "submodules").glob("*"), *(sw.ROOT / "filtered").glob("*")]
    for f in found:  # what was found in a commit of `main`. Asked again if still needed
        if older(f, 30):
            f.unlink(missing_ok=True)
    for f in (sw.ROOT / "jobs").glob("*"):  # cards and logs of planning and audits
        if f.suffix in (".md", ".log") and older(f, 30):
            f.unlink(missing_ok=True)
    for d in sw.ROOT.glob("gate-*"):  # left by a push that was killed. It can hold the URL of the remote
        if older(d, 1):
            shutil.rmtree(d, ignore_errors=True)
    if not sw.exam.running(sw):  # left by an exam that was killed
        for d in (sw.HERMES / "exam-work").glob("*"):
            if d.is_dir() and older(d, 1):
                shutil.rmtree(d, ignore_errors=True)
