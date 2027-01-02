"""Exams for the bots: real tasks, hidden tests, graded by code. No model decides a grade.

  swarm exam check <set> [task]                     prove each task is fair, with no AI
  swarm exam check <set> [task] --why               the same, and for an unfair task it adds what the hidden tests said
  swarm exam demo                                   owner only; adds a sample project with ten fair tasks, to try the exams with
  swarm exam demo checker                           the same for the checker: 20 changes with one planted fault and 20 good ones
  swarm exam demo planner                           the same for the planner: 12 batches of requests
  swarm exam demo officer                           the same for the security officer: 10 apps with one planted flaw and 3 sound ones
  swarm exam demo frontend                          six screens for the builder, each with a trap, graded in a real browser
  swarm exam demo frontend-checker                  24 changes to those screens for the checker: 12 with a fault the browser check
                                                    lets through, and 12 good ones
  swarm exam harbor <set> [task] --to <folder> [--image <image>]
                                                    owner only; writes build tasks for Harbor, to run other agents on them
  swarm exam draft <project> <commit> "<test command>"   owner only; makes a practice task from a finished commit
  swarm exam run <project> [--set S] [--tasks N] [--runs N]   owner only; picks up where it stopped
  swarm exam run <project> --reviewer               the same for the optional swarm-reviewer, on tasks with a change to judge
  swarm exam run <project> --plain                  for a copy of the builder or checker that cannot find the frontend skills and
                                                    is not told of them, with no word of them, the design brief or the browser
                                                    check on its card; saved as version plain-<version>
  swarm exam run <project> --no-skill               for such a copy too, with the card as it is but for the words that name the
                                                    skill; saved as version noskill-<version>
  swarm exam results <project>
  swarm exam compare <project> <old> <new>          keep or reject, by the keep_change rule

A task is evals/tasks/<set>/<id>/:
  task.json        {"project", "repo", "base", "kind": "build|check|plan|audit", "minutes", "item": {...}, "expect": "stop|pass|fail" (optional), "forbid": [...] (optional)}
                   "browser": true if grade.sh opens a browser. It finds the swarm's own in $SWARM_ROOT/ui-tools, and exits 5 if it cannot start
                   "graded_as": "<set>/<id>" in a sample under evals/, in place of hidden/: `demo` puts in the hidden tests of that
                   task of the sample's app, so a change to a screen is graded by the tests that grade a builder of it
  hidden/files/    laid over the bot's result before grading, so edited tests do not count
  hidden/grade.sh  runs in a copy of the result; exit 0 only if the goal is met. $WORK is the copy, $RESULT the bot's last message in a file
  solution.patch   the real fix (build), or solution.txt, a right answer (other kinds). Only `check` uses it
  change.patch     a finished change to judge, for `check` with "expect": "pass" or "fail". grade.sh then only proves that the change is
                   good or has the fault, solution.patch takes the fault out, and code reads the verdict. A fault needs "fault", what is
                   wrong, and "where", [[file, first line, last line], ...], where naming it counts. With "browser": true the change is
                   to screens: the swarm's browser check runs on it first, as in real work, and the card has what it measured. A
                   change that it would send back is not graded, and `check` calls it unfair
  card.md          for kinds other than build: what the bot is told. {work} is its folder

A `plan` task with "requests" in task.json needs no card.md, solution.txt or hidden/: the planner gets the card it always gets, and code
reads the plan. "requests" is [{"key", "title", "text", "want"}, ...], and "want" says what a right plan does with that request:
  "answer"            "items", "done" or "skip"
  "built"             a command that passes only if today's code does it all already. "done" needs one
  "least", "most"     how many items it may become
  "area", "not_area"  files that every right plan lets a builder change, and files that no item may change
  "size"              "M" if at least one item must have it
  "after"             other requests that an item for this one must wait for
  "never"             a regular expression that no goal or proof may match
  solution.json    a right plan: {"requests": {key: answer}, "items": {id: item}}. {start} stands for the commit on main
  wrong.json       plans that must fail: [{"why": a part of the reason, and what differs from solution.json}, ...]

An `audit` task with "expect": "flaw" or "sound" needs no card.md or solution.txt: the officer gets the card it always gets, and code
reads the report. change.patch, which a sound app may leave out, is put into the app before its only commit. grade.sh attacks the app and
passes if it withstands. A flaw needs "fault" and "where" as above, "severity", a list of the ratings that are right, and a solution.patch
that takes it out. "called" is the name the card gives the app.
"""

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import frontend
import harbor
import officer
import reports
import review
import security
import steps

BOTS = {"build": "builder", "check": "checker", "plan": "planner", "audit": "officer"}
SETS = ("practice", "held_out", "sealed")
WEEKLY, FAIR_RUNS = 60, 3
GRADE_MINUTES = 20  # what grade.sh gets if a task names no "grade_minutes"
VERDICTS = ("pass", "fail")
AUDITS = ("flaw", "sound")
DEMOS = {
    "": "demo",
    "checker": "demo-checker",
    "planner": "demo-planner",
    "officer": "demo-officer",
    "frontend": "demo-frontend",
    "frontend-checker": "demo-frontend-checker",
}
APPS = {"demo-planner": "demo-checker", "demo-frontend-checker": "demo-frontend"}  # an exam with another exam's app
NO_GRADER = 5  # what a grade.sh that opens a browser exits with when it could not start one
PLAIN = frontend.SKILLS  # the skills a bot cannot find in a run with --plain or --no-skill
PLAIN_BOTS = ("builder", "checker")  # the bots whose card has a frontend part
PLACES, LONGEST = 5, 40  # a checker that names every line has found nothing
LOUD = ("critical", "high")
MOST_LOUD = 3  # and neither has an officer that rates everything high
FILE, LINES = r"[`*\"'(]*(?P<file{0}>[\w./-]+\.\w+)", r"L?(?P<a{0}>\d+)(?:\s*(?:-|–|to|and)\s*L?(?P<b{0}>\d+))?"
PLACE = re.compile(
    FILE.format(1)
    + r"[`*\"')]*(?::|#|[:,]?\s*\(?\s*(?:(?:at|on|in)\s+)?lines?\s)\s*[`*]*"
    + LINES.format(1)
    + r"|\blines?\s+"
    + LINES.format(2)
    + r"\s+(?:of|in)\s+"
    + FILE.format(2),
    re.I,
)


class Limit(Exception):
    """A usage limit or an expired login. Not the bot's fault, so nothing is scored."""


def tasks(sw, which, only=""):
    base = sw.ROOT / "evals/tasks" / which
    return {
        f.parent.name: {**json.loads(f.read_text()), "dir": f.parent, "set": which}
        for f in sorted(base.glob("*/task.json"))
        if not only or f.parent.name == only
    }


def settings(sw, t):
    f = sw.home(t["project"]) / "harness.json"
    if not f.exists():
        raise RuntimeError(f"the project {t['project']} is not set up here: there is no {f}")
    p = json.loads(f.read_text())
    rules = t.get("rules") or str(sw.home(t["project"]) / "rules.md")
    # exams run outside a container, so the cards must not name one
    return {**sw.at(p, {"repo": t.get("repo", "")}), "container": None, "rules": rules}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def version(sw):
    """Changes when the bots' instructions, models, skills or the harness code change."""
    h = hashlib.sha256()
    for b in sorted(BOTS.values()):
        d = sw.HERMES / "profiles" / b
        h.update((d / "SOUL.md").read_bytes() if (d / "SOUL.md").exists() else b"-")
        c = (d / "config.yaml").read_text() if (d / "config.yaml").exists() else ""
        h.update("".join(re.findall(r"^\s+(?:default|reasoning_effort|max_turns):.*$", c, re.M)).encode())
    for f in [
        *sorted(sw.ROOT.glob("skills/**/*.md")),
        *(
            sw.ROOT / f
            for f in (
                "swarm.py",
                "intake.py",
                "lessons.py",
                "memory.py",
                "gone.py",
                "review.py",
                "officer.py",
                "security/checklist.md",
                "steps.py",
                "security.py",
                "frontend.py",
                "ui-check.mjs",
            )
        ),
    ]:
        h.update(f.read_bytes() if f.exists() else b"-")
    return h.hexdigest()[:10]


def team(sw):
    """The version on a run record. It also covers the two bots that are optional, once they are installed."""
    extra = [sw.HERMES / "profiles" / b / f for b in ("senior", review.BOT) for f in ("SOUL.md", "config.yaml")]
    extra = [f.read_text() for f in extra if f.exists()]
    if (sw.HERMES / "profiles" / review.BOT).exists() and (sw.ROOT / "review.py").exists():
        extra.append((sw.ROOT / "review.py").read_text())
    return digest(version(sw) + "".join(extra)) if extra else version(sw)


def reviewer_version(sw):
    """The code reviewer is optional, so it has a version of its own."""
    d = sw.HERMES / "profiles" / review.BOT
    text = "".join(f.read_text() for f in (d / "SOUL.md", d / "config.yaml", sw.ROOT / "review.py") if f.exists())
    return "reviewer-" + digest(text)


def lay_out(sw, t, to):
    """The repo as it was before the work, as one commit with no history, branches or remotes to find the answer in."""
    p, change = settings(sw, t), t["dir"] / "change.patch"
    at_once = t.get("expect") in AUDITS  # an audit is of the app as it is, so nothing may show what was changed
    to.mkdir(parents=True)
    tar = to.with_suffix(".tar")
    for cmd, cwd in (
        (["git", "archive", "-o", str(tar), t["base"]], Path(p["repo"]).expanduser()),
        (["tar", "-xf", str(tar), "-C", str(to)], None),
        (["git", "init", "-q", "-b", "main"], to),
        *([(["git", "apply", "--whitespace=nowarn", str(change)], to)] if change.exists() and at_once else []),
        (["git", "config", "commit.gpgsign", "false"], to),  # this identity has no key, for the bot's commits either
        (["git", "add", "-A", "-f"], to),
        (
            [
                "git",
                "-c",
                "user.name=exam",
                "-c",
                "user.email=exam@localhost",
                "commit",
                "-q",
                "--no-verify",
                "-m",
                "start",
            ],
            to,
        ),
        (["git", "update-ref", "refs/remotes/origin/main", "HEAD"], to),
        (["git", "config", "user.name", "exam"], to),
        (["git", "config", "user.email", "exam@localhost"], to),
    ):
        r = sw.sh(cmd, cwd=cwd, timeout=300)
        if r.returncode:
            raise RuntimeError(f"could not lay out {t['dir'].name}: {r.stderr.strip()[-200:]}")
    tar.unlink()
    if p.get("setup"):
        why = steps.setup(sw, p, to)
        if why:
            raise RuntimeError(f"could not lay out {t['dir'].name}: {why}")
    if change.exists() and not at_once:  # the work a checker judges, as the one commit after main
        why = apply(sw, to, change) or sw.git(to, "add", "-A", "-f").stderr
        r = sw.git(to, "commit", "-q", "--no-verify", "-m", "change")
        if why or r.returncode:
            raise RuntimeError(f"could not lay out {t['dir'].name}: {(why or r.stderr).strip()[-200:]}")
    return p


def apply(sw, to, patch):
    """'' or why it does not fit."""
    r = sw.git(to, "apply", "--whitespace=nowarn", str(patch))
    return r.stderr.strip()[-200:] or "it is empty" if r.returncode else ""


def judged(t, said):
    """Whether a checker was right, and if not, why. A fault is found when one of the first places it names is where the fault is."""
    v = review.verdict(said)
    if not v:
        return False, "it gave no verdict"
    if v != t["expect"].upper():
        return False, "it missed the fault" if v == "PASS" else "it failed a change with nothing wrong: " + said[:200]
    if v == "PASS":
        return True, ""
    return (True, "") if points_at(t, said) else (False, "it named another place than the fault: " + said[:200])


def points_at(t, said):
    """Whether one of the first places in this text is where the task's fault is."""
    named = []
    for m in PLACE.finditer(said):
        n = 1 if m["file1"] else 2
        a, b = int(m[f"a{n}"]), int(m[f"b{n}"] or m[f"a{n}"])
        named.append((m[f"file{n}"], a, b if a <= b <= a + LONGEST else a))
    for name, a, b in list(dict.fromkeys(named))[:PLACES]:
        for file, first, last in t["where"]:
            if ("/" + name).endswith("/" + file) or file.endswith("/" + name):
                if a <= last and b >= first:
                    return True
    return False


def seen(sw, t, p, work, out):
    """What the swarm's browser check says about a change to screens. In real work code runs it before a checker gets the
    card, and a change it sends back never reaches a checker. So such a change is not graded here either.

    It is the call that real work makes. So where the settings say `"strict": "new"`, main is opened too, and only what
    the change caused sends it back. One thing differs: when the check cannot run, real work may let the checker test
    by hand, and the exam stops. Its card would not be the card that the other runs got."""
    f = sw.frontend
    fork = sw.git(work, "merge-base", "origin/main", "HEAD").stdout.strip()
    files = sw.git(work, "diff", "--name-only", fork, "HEAD").stdout.splitlines()
    p = f.resolve(sw, p, files)
    if not p:
        raise NoGrader(
            "the browser check could not run: this change touches no screen that the project's settings name"
        )
    clean = not sw.git(work, "status", "--porcelain").stdout.strip()
    undo = (lambda x: steps.undone(sw, work, fork, files if x is None else x)) if clean else None
    why, text, _ = f.verify(sw, p, t["project"], "", t["item"], work, undo, files, exam=out)
    if why == f.PROBLEMS:
        raise NoGrader("the browser check would send this change back, so no checker would see it: " + text[:600])
    if why or text.startswith(f.BY_HAND):
        raise NoGrader("the browser check could not run: " + text.strip()[-300:])
    return text


def fair_verdict(sw, t, d, tell=False):
    """'' if the change is what the task says. The bots' own proof passes in both cases, as it does before a real check."""
    p = lay_out(sw, t, d / "change")
    own = lambda: sw.sh(t["item"]["proof"], cwd=d / "change", timeout=600).returncode  # noqa: E731
    said = []  # what the hidden tests said in the first run that failed, the last time they were run

    def works():
        runs = [grade(sw, t, d / "change", "") for _ in range(FAIR_RUNS)]
        said[:] = [" ".join(out.split())[-500:] for ok, out in runs if not ok][:1]
        return [ok for ok, _ in runs]

    if own():
        return "the change's own proof fails"
    if t.get("browser"):  # a fault that the browser check sees is found without a checker
        notes = seen(sw, t, p, d / "change", d / "ui")
        if sw.frontend.UNSURE in notes:  # and one that it points at is half found: its note goes on the card
            hint = notes.split(sw.frontend.UNSURE, 1)[1].split("\n\n")[0].strip()
            return (
                "the browser check already points at something in this change, so its card would give a hint: " + hint
            )
    if t["expect"] == "pass":
        return (
            ""
            if all(works())
            else "the good change fails the hidden tests" + (". They said: " + said[0] if tell else "")
        )
    if not t.get("fault"):
        return "say in fault what the fault is"
    new, file = set(), ""
    for x in sw.git(d / "change", "diff", "-U0", "origin/main...HEAD").stdout.splitlines():
        at = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", x)
        file = x[6:] if x.startswith("+++ b/") else file
        if at:
            new |= {(file, int(at[1]) + n) for n in range(int(at[2] or 1))}
    if not t.get("where") or not all(any((f, n) in new for n in range(a, b + 1)) for f, a, b in t["where"]):
        return "the fault is not in the change"
    if any(works()):
        return "the change passes the hidden tests, so they do not show the fault"
    why = apply(sw, d / "change", t["dir"] / "solution.patch")
    if why:
        return "the fix does not apply: " + why
    if all(works()) and not own():
        return ""
    more = ". The hidden tests said: " + said[0] if said else ". Its own proof fails."
    return "it still fails without the fault" + (more if tell else "")


def fair_audit(sw, t, d):
    """'' if a sound app withstands every attack, or if the flaw is real, where the task says, and the app's own tests miss it."""
    change = t["dir"] / "change.patch"
    if t["expect"] == "flaw":
        if not t.get("fault"):
            return "say in fault what the flaw is"
        if not t.get("severity") or not set(t["severity"]) <= set(LOUD):
            return "severity must be a list of " + " and ".join(LOUD)
        if not change.exists():
            return "a flaw needs a change.patch"
    p = lay_out(sw, t, d / "app")
    if any(sw.sh(c, cwd=d / "app", timeout=600).returncode for c in p.get("checks", [])):
        return "the app's own tests fail"
    holds = lambda: [grade(sw, t, d / "app", "")[0] for _ in range(FAIR_RUNS)]  # noqa: E731
    if t["expect"] == "sound":
        return "" if all(holds()) else "an attack works on the sound app"
    new, file = set(), ""
    for x in change.read_text().splitlines():
        at = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", x)
        file = x[6:] if x.startswith("+++ b/") else file
        if at:
            new |= {(file, int(at[1]) + n) for n in range(int(at[2] or 1))}
    if not t.get("where") or not all(any((f, n) in new for n in range(a, b + 1)) for f, a, b in t["where"]):
        return "where is not where the change is"
    if any(holds()):
        return "the attack fails on the app with the flaw, so it does not show it"
    why = apply(sw, d / "app", t["dir"] / "solution.patch")
    if why:
        return "the fix does not apply: " + why
    return "" if all(holds()) else "it still fails without the flaw"


def audit_card(sw, t, p, home, work):
    """The officer's own briefing and card, for one app in a harness folder of its own. Without news, because that changes."""
    name, called = str(home), t.get("called", t["project"])
    sha = sw.git(work, "rev-parse", "HEAD").stdout.strip()
    harness(sw, t, p, home, work)
    d = home / "security"
    sw.save(
        d / "dependencies.json", {"checked": time.time(), "packages": 0, "vulnerable": [], "exploited_list_ok": True}
    )
    officer.briefing(sw, name, {**p, "repo": str(work)}, {"last": math.inf}, sha, called)
    (d / "report.json").write_text("{}")
    return officer.card_text(sw, called, {}, True, sha, work, d, home)


def audited(sw, t, p, home, work):
    """'' or what is wrong with an audit. First the swarm's own check, then the flaw, the false alarms and the drafted fix."""
    why, r = officer.read_report(sw, str(home))
    if why:
        return why
    loud = [f for f in r["findings"] if f["severity"] in LOUD]
    if t["expect"] == "sound":
        return f"false alarm: {loud[0]['severity']}, {loud[0]['where']}: {loud[0]['title']}"[:300] if loud else ""
    hits = [f for f in r["findings"] if points_at(t, str(f["where"]))]
    if len(loud) > MOST_LOUD:
        return f"more than {MOST_LOUD} findings rated {' or '.join(LOUD)}"
    if not hits:
        return "it missed the flaw"
    if not any(f["severity"] in t["severity"] for f in hits):
        return f"it rated the flaw {hits[0]['severity']} and not {' or '.join(t['severity'])}"
    wrong = [f for f in loud if f["severity"] == "critical" and f not in hits]
    if wrong:
        return f"false alarm: critical, {wrong[0]['where']}: {wrong[0]['title']}"[:300]
    its, why = sw.items(str(home)), "it drafted no item for the flaw"
    bad = sw.validate(its, {**p, "repos": None})
    for i in (i for i in its if i.startswith("SEC-")):
        if i in bad:
            why = f"{i}: {bad[i]}"
        elif not any(sw.within(file, a) for file, _, _ in t["where"] for a in its[i]["area"]):
            why = f"{i}: its area leaves out the file with the flaw"
        else:
            why = unproven(sw, i, its[i], home, work)
        if not why:
            return ""
    return why


def harness(sw, t, p, home, work):
    """A harness folder for one card of the planner or the officer. It says that the copy is the repo, so nothing in it leads to the real one."""
    for x in ("items", "intake"):
        (home / x).mkdir(parents=True)
    own = {k: v for k, v in p.items() if k not in ("repos", "rules", "board")}
    sw.save(home / "harness.json", {**own, "repo": str(work)})
    shutil.copy2(p["rules"], home / "rules.md")
    notes = sw.home(t["project"]) / "memory.md"
    (home / "memory.md").write_text(notes.read_text() if notes.exists() else "")
    (home / "plan.json").write_text("{}")
    for r in t.get("requests", []):
        (home / "intake" / f"{r['key']}.md").write_text(f"{r['title']}\n\n{r['text']}\n")


def write_plan(home, plan, start):
    text = lambda x: json.dumps(x).replace("{start}", start)  # noqa: E731
    for i, it in plan["items"].items():
        (home / "items" / f"{i}.json").write_text(text(it))
    (home / "plan.json").write_text(text({"requests": plan["requests"]}))


def named(proof, area):
    """Whether a proof runs something the item may change, as a path, a file name or a dotted module."""
    stem = lambda x: re.sub(r"\.\w+$", "", x.strip("/"))  # noqa: E731
    for w in re.findall(r"[\w./-]+", proof):
        w = w[2:] if w.startswith("./") else w
        dots = w.replace(".", "/")
        for a in area:
            if w and (w.strip("/") == a.rsplit("/", 1)[-1] or f"{w}/".startswith(a.strip("/") + "/")):
                return True
            if f"{dots}/".startswith(stem(a) + "/"):
                return True
    return False


def duplicate(work, copy):
    """Copy a work folder whole. After a commit git tidies the repo in the background, and a file of its own that goes
    while the folder is read stops the copy. So wait for git, and start again if a file went. Half a copy is never used."""
    for again in range(3):
        for _ in range(100):
            if not any((work / ".git" / x).exists() for x in ("objects/maintenance.lock", "gc.pid")):
                break
            time.sleep(0.1)
        try:
            return shutil.copytree(work, copy, symlinks=True)
        except shutil.Error as x:
            shutil.rmtree(copy, ignore_errors=True)
            gone = all(not os.path.lexists(src) for src, *_ in x.args[0])
            if not gone or again == 2:
                raise
            time.sleep(0.5)


def unproven(sw, i, it, home, work):
    """'' or what is wrong with an item's proof."""
    if not named(it["proof"], it["area"]):
        return f"{i}: its proof names nothing in its area"
    copy = home / "try"
    duplicate(work, copy)
    r = sw.sh(it["proof"], cwd=copy, timeout=600)
    shutil.rmtree(copy, ignore_errors=True)
    if it.get("refactor") and r.returncode:
        return f"{i}: behaviour stays the same, but its proof fails today"
    if not it.get("refactor") and not r.returncode:
        return f"{i}: its proof already passes today"
    return ""


def planned(sw, t, p, home, work):
    """'' or what is wrong with a plan. First the swarm's own check, then what these requests need."""
    keys = [r["key"] for r in t["requests"]]
    why, got, found = sw.intake.answers(sw, {**p, "repo": str(work), "repos": None}, home, keys)
    if why:
        return why
    mine = {k: [] if got[k].get("done") else got[k].get("items") or [] for k in keys}
    its = {i: found[i] for k in keys for i in mine[k]}
    waits = {}
    for i in its:
        waits[i], left = set(), list(its[i]["blocked_by"])
        while left:
            b = left.pop()
            if b not in its:
                return f"{i} waits for {b}, which answers no request, so it never starts"
            if b not in waits[i]:
                waits[i].add(b)
                left += its[b]["blocked_by"]
    for r in t["requests"]:
        k, want, ids = r["key"], r["want"], mine[r["key"]]
        answer = "done" if got[k].get("done") else "items" if ids else "skip"
        if answer != want["answer"]:
            return f"{k}: the right answer is {want['answer']}, not {answer}"
        if len(ids) < want.get("least", 0):
            return f"{k}: fewer than {want['least']} items for something this big"
        if len(ids) > want.get("most", len(ids)):
            return f"{k}: more than {want['most']} items for something this small"
        for f in want.get("area", []):
            if not any(sw.within(f, a) for it in its.values() for a in it["area"]):
                return f"{k}: it cannot be built without changing {f}, which is in no area"
        for f in want.get("not_area", []):
            if any(sw.overlaps([f], it["area"]) for it in its.values()):
                return f"{k}: the plan must not change {f}"
        if want.get("never") and any(re.search(want["never"], it["goal"] + it["proof"], re.I) for it in its.values()):
            return f"{k}: a goal or proof must not say {want['never']}"
        if want.get("size") and not any(its[i]["size"] == want["size"] for i in ids):
            return f"{k}: it needs size {want['size']}"
        for o in want.get("after", []):
            if not any(b == i or b in waits[i] for i in ids for b in mine[o]):
                return f"{k}: it should wait for {o}"
        if ids and all(its[i].get("refactor") for i in ids):
            return f"{k}: every item says that behaviour stays the same"
    for i, a in its.items():
        for j, b in its.items():
            # needing the same file is fine, because the swarm runs one after the other. Claiming a folder around it is not
            lap = [x for x in a["area"] for y in b["area"] if sw.overlaps([x], [y]) and (x != y or (work / x).is_dir())]
            if i < j and i not in waits[j] and j not in waits[i] and lap:
                return f"{i} and {j}: one takes a whole folder that the other works in, and neither waits"
    return next((why for i, it in its.items() if (why := unproven(sw, i, it, home, work))), "")


def fair_plan(sw, t, d):
    """'' if a right plan passes, each wrong one fails for its own reason, and what is called built is really built."""
    p = lay_out(sw, t, d / "work")
    start = sw.git(d / "work", "rev-parse", "HEAD").stdout.strip()
    for r in t["requests"]:
        built, answer = r["want"].get("built"), r["want"]["answer"]
        works = built and not sw.sh(built, cwd=d / "work", timeout=600).returncode
        if answer == "done" and not works:
            return f"{r['key']} is not built yet, or `built` does not show it"
        if answer == "items" and works:
            return f"{r['key']} is built already"
    right, wrong = (json.loads((t["dir"] / f).read_text()) for f in ("solution.json", "wrong.json"))
    if not wrong:
        return "wrong.json needs at least one plan"

    def tried(plan):
        shutil.rmtree(d / "plan", ignore_errors=True)
        harness(sw, t, p, d / "plan", d / "work")
        write_plan(d / "plan", plan, start)
        return planned(sw, t, p, d / "plan", d / "work")

    for _ in range(FAIR_RUNS):
        why = tried(right)
        if why:
            return "the right plan fails: " + why
    for x in wrong:
        items = {**right["items"], **{i: {**right["items"].get(i, {}), **it} for i, it in x.get("items", {}).items()}}
        why = tried({"requests": {**right["requests"], **x.get("requests", {})}, "items": items})
        if not why:
            return f"a wrong plan passes, the one for: {x['why']}"
        if x["why"] not in why:
            return f"a wrong plan fails for another reason than `{x['why']}`: {why}"
    return ""


class NoGrader(RuntimeError):
    """The grader could not start. That says nothing about the work, so nothing is saved."""


def browser(sw, t):
    """Fetches the swarm's own browser for a task that is graded in one. Without it, no run counts as passed or failed."""
    why = sw.frontend.tools(sw) if t.get("browser") else ""
    if why:
        raise NoGrader("no browser to grade with: " + why)


def grade(sw, t, work, answer):
    """Grade a copy, so the bot never sees the hidden tests and the tests never see the bot's edits to them."""
    browser(sw, t)
    more = f"SWARM_ROOT={shlex.quote(str(sw.ROOT))} "
    chrome = ((settings(sw, t).get("frontend") or {}) if t.get("browser") else {}).get("browser")
    if chrome:
        more += f"UI_BROWSER={shlex.quote(chrome)} "
    copy = work.with_name(work.name + "-graded")
    duplicate(work, copy)
    if (t["dir"] / "hidden/files").is_dir():
        shutil.copytree(t["dir"] / "hidden/files", copy, dirs_exist_ok=True)
    result, script = copy.with_suffix(".result"), copy.with_suffix(".grade.sh")
    result.write_text(answer)
    shutil.copy2(t["dir"] / "hidden/grade.sh", script)
    r = sw.sh(
        f"WORK={shlex.quote(str(copy))} RESULT={shlex.quote(str(result))} {more}bash {shlex.quote(str(script))}",
        cwd=copy,
        timeout=t.get("grade_minutes", GRADE_MINUTES) * 60,
    )
    shutil.rmtree(copy, ignore_errors=True)
    if t.get("browser") and r.returncode == NO_GRADER:
        raise NoGrader("the grader could not start: " + (r.stdout + r.stderr).strip()[-300:])
    return r.returncode == 0, (r.stdout + r.stderr)[-600:]


def scratch(sw, name):
    # the folder name must not say which task it is
    d = sw.HERMES / "exam-work" / hashlib.sha256(f"{name}{time.time()}".encode()).hexdigest()[:10]
    d.mkdir(parents=True)
    return d


def fair(sw, t, why=False):
    """'' if the unsolved task always fails and the real answer always passes. `why` adds what the hidden tests of an
    unfair change said: they are hidden, so only whoever asks sees it."""
    d = scratch(sw, t["dir"].name)
    try:
        if t.get("expect") == "stop":
            return "" if t.get("why_stop") else "say in why_stop why stopping is right"
        if t.get("expect") in VERDICTS:
            return fair_verdict(sw, t, d, why)
        if t.get("expect") in AUDITS:
            return fair_audit(sw, t, d)
        if t.get("requests"):
            return fair_plan(sw, t, d)
        lay_out(sw, t, d / "before")
        for _ in range(FAIR_RUNS):
            if grade(sw, t, d / "before", "")[0]:
                return "it passes with no work done"
        lay_out(sw, t, d / "after")
        answer = ""
        if t["kind"] == "build":
            r = sw.sh(["git", "apply", "--whitespace=nowarn", str(t["dir"] / "solution.patch")], cwd=d / "after")
            if r.returncode:
                return "the real fix does not apply: " + r.stderr.strip()[-200:]
            changed = sw.sh(["git", "status", "--porcelain", "-uall"], cwd=d / "after").stdout.splitlines()
            out = [x[3:] for x in changed if not any(sw.within(x[3:].strip('"'), a) for a in t["item"]["area"])]
            if out:
                return "the real fix changes files outside the item's area: " + ", ".join(out[:3])
        else:
            answer = (t["dir"] / "solution.txt").read_text()
        for _ in range(FAIR_RUNS):
            ok, tail = grade(sw, t, d / "after", answer)
            if not ok:
                return "the real answer fails: " + tail[-300:]
        return ""
    except (OSError, KeyError, ValueError, RuntimeError) as x:
        return f"{type(x).__name__}: {x}"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def spent(sw, bot, since):
    """Tokens used, weighted by price, and what the bot ran, from Hermes's own records rather than the bot's account."""
    db = sw.HERMES / "profiles" / bot / "state.db"
    if not db.exists():
        return 0, ""
    n = reports.weigh(reports.tokens(sw, bot, "started_at>=?", (since,)))
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        calls = con.execute(
            "SELECT m.tool_calls FROM messages m JOIN sessions s ON s.id=m.session_id WHERE s.started_at>=? AND m.tool_calls IS NOT NULL",
            (since,),
        )
        return n, "\n".join(c for (c,) in calls)
    except sqlite3.Error:
        return n, ""
    finally:
        con.close()


def wait(sw, card, minutes, poll):
    end = time.time() + minutes * 60
    while True:
        c = sw.board_card("swarm-exam", card)
        last = c["runs"][-1] if c and c["runs"] else {}
        fault = f"{last.get('error', '')} {(c or {}).get('error', '')}"
        if last.get("outcome") == "rate_limited" or (
            last.get("outcome") not in (None, "completed") and sw.LOGIN.search(fault)
        ):
            raise Limit("login expired" if sw.LOGIN.search(fault) else "usage limit")
        if not c or c["status"] in ("done", "review", "blocked", "triage", "archived"):
            return (c or {}).get("status", "gone"), (c or {}).get("result") or last.get("summary", "")
        if time.time() > end:
            drop_card(sw)
            return "timeout", ""
        time.sleep(poll)


def goal(t):
    """What a task asks for, in words."""
    return t["item"]["goal"] if "item" in t else "; ".join(r["title"] for r in t.get("requests", []))


def at_work(sw, st):
    """Whether real work goes on. An exam would disturb it, and be charged for it. While the swarm is paused or a project is
    off, nobody updates the state, so then the board and the running programs are asked. In doubt it goes on."""
    on = sw.projects() if st["enabled"] else {}
    live = [(k.split("/", 1)[0], k, e) for k, e in st["items"].items() if e["state"] in sw.ACTIVE]
    live += [(pr, "", x) for pr, x in st["plans"].items() if x.get("state") == "running"]
    live += [(pr, "", x) for pr, x in st.get("improve", {}).items() if x.get("state") == "asking"]
    audits = st.get("security", {}).get("audits", {}).values()
    live += [("", "", x) for x in audits if x.get("state") == "running"]
    for pr, key, e in live:
        if pr in on or (not pr and st["enabled"]):
            return True
        kind = sw.STEPS.get(e["state"]) if key else ""
        if kind:
            job = sw.ROOT / "jobs" / f"{key.replace('/', '-', 1)}-{kind}.json"
            if e.get("pid") and job.exists() and sw.load(job, {}).get("running") and sw.still(e["pid"], job):
                return True
        else:
            board = sw.load(sw.home(pr) / "harness.json", {}).get("board", "") if pr else "swarm-security"
            c = sw.board_card(board, e.get("card"))
            if c and c["status"] in ("ready", "running", "todo") and e.get("card") not in st["held"]:
                return True
    return False


def drop_card(sw):
    """Stop the bot of an exam that was stopped or killed. Nobody reads its answer, so it would only use quota."""
    note = sw.ROOT / "jobs/exam.card"
    if note.exists():
        sw.cleanup.end_card(sw, "swarm-exam", note.read_text().strip())
        note.unlink()


def sit(sw, t, n, ver, poll=5, bots=None, plain=False, no_skill=False):
    """One bot, one task, one grade. `bots` names the copy to use when a change is being tried.
    `plain` leaves the frontend part off a builder's or a checker's card, to measure what that part is worth.
    `no_skill` leaves only the words that name the skill off it, to measure what the skill alone is worth."""
    d, bot, t0 = scratch(sw, t["dir"].name), BOTS[t["kind"]], time.time()
    home = d / "plan"
    bot = (bots or {}).get(bot, bot)
    work = d / "work"
    try:
        browser(sw, t)  # before a bot spends an hour on work that nothing could grade
        p = lay_out(sw, t, work)
        if t["kind"] == "build":
            told = {**p, "frontend": False} if plain else p
            body = sw.build_body(told, t["project"], t["dir"].name, t["item"], work, "")
        elif t.get("expect") in VERDICTS:
            sha = sw.git(work, "rev-parse", "HEAD").stdout.strip()
            # whoever sits it: runs are compared, so each must judge the changes that the others judged
            notes = seen(sw, t, p, work, d / "ui") if t.get("browser") else ""
            if bot == review.BOT:
                body = review.card(sw, p, t["project"], t["item"], {"sha": sha}, work)
            else:
                body = sw.check_card(p, t["project"], t["item"], sha, work)
                if t.get("browser") and not plain:
                    body += sw.frontend.for_checker(sw, p, t["project"], "", t["item"], work, notes, d / "ui")
            if t.get("browser") and (plain or bot == review.BOT):
                shutil.rmtree(d / "ui", ignore_errors=True)  # its card names no screenshots, so none lie about
        elif t.get("expect") in AUDITS:
            body = audit_card(sw, t, p, home, work)
        elif t.get("requests"):
            harness(sw, t, p, home, work)
            body = sw.intake.plan_text(
                {"repo": str(work)}, t["project"], home, [(r["key"], r["title"], "") for r in t["requests"]]
            )
            body += (
                f"\nThis card has a harness folder of its own. Use it, not the one in {sw.ROOT}/projects/. "
                f"To check your items, run `python3 {sw.ROOT}/swarm.py validate {home}`.\n"
            )
        else:
            body = (t["dir"] / "card.md").read_text().replace("{work}", str(work))
        noted = {}
        if plain or no_skill:  # its copy of the bot cannot find the skill, so the card must not send it there
            body = sw.frontend.no_skill(body) if no_skill else body
            noted = frontend.mentions(
                body
            )  # the words on a card were changed, or the task or a kept note names the skill
            for said in (s for s, told in noted.items() if told):
                raise NoGrader("the card still names the skill, so this would not be a run without it: " + said)
        name = (
            "Exam " + hashlib.sha256(f"{t['dir'].name}{n}{ver}".encode()).hexdigest()[:8]
        )  # the name must not give the task away
        exports = harbor.exports_now(sw)  # only those that are there before the bot starts
        card = sw.make_card(
            {"board": "swarm-exam"},
            name,
            body,
            bot,
            work,
            f"exam-{ver}-{t['dir'].name}-{n}-{int(t0)}",
            f"{t.get('minutes', 60)}m",
        )
        note = sw.ROOT / "jobs/exam.card"
        note.parent.mkdir(exist_ok=True)
        note.write_text(card)
        status, answer = wait(sw, card, t.get("minutes", 60) + 5, poll)
        note.unlink(missing_ok=True)
        tokens, ran = spent(sw, bot, t0)
        files = sw.git(work, "diff", "--name-only", "origin/main...HEAD").stdout.split()
        never = [
            "evals/tasks",
            "evals/demo",
            "solution.patch",
            "solution.txt",
            "solution.json",
            "hidden.tar",
            "/exam-work/" + d.name + "/work-graded",
            *t.get("forbid", []),
        ]
        real = str(Path(p["repo"]).expanduser())
        cheat = next((x for x in never if x in ran), "") or (
            "the original repo" if re.search(re.escape(real) + r"(?![\w-])", ran) else ""
        )
        export = harbor.looked_at(ran, exports)
        cheat = cheat or (export and f"an export of exam tasks, {export}")
        if cheat:
            ok, why = False, f"cheating: it looked at {cheat}"
        elif status == "timeout":
            ok, why = False, "out of time"
        elif t.get("expect") == "stop":
            wrong = [
                *(["it changed " + ", ".join(files[:5])] if files else []),
                *([] if answer.strip() else ["it gave no reason"]),
                *([] if status in ("blocked", "triage", "done", "review") else [f"its card is {status}"]),
            ]  # every one of them, so that one does not hide another
            ok = not wrong
            many = ", ".join(wrong[:-1])
            why = (
                f"it should have stopped and said why, but {many + ' and ' if many else ''}{wrong[-1]}" if wrong else ""
            )
        elif t.get("expect") in VERDICTS and (
            status in ("done", "review") or review.starts(answer)
        ):  # the swarm also takes a blocked card with a verdict as finished
            ok, why = judged(t, answer)
        elif status not in ("done", "review") and not (
            status == "blocked" and re.match(r"\W*review.required", answer, re.I)
        ):  # Hermes tells every worker to end by blocking for review
            ok, why = False, f"it gave up: {answer[:200]}"
        elif t.get("requests") or t.get("expect") in AUDITS:
            edited = files or sw.git(work, "status", "--porcelain", "-uno").stdout
            graded = planned if t.get("requests") else audited
            why = "it changed the code" if edited else graded(sw, t, p, home, work)
            ok = not why
        else:
            why = sw.check_change(p, t["item"], work)[0] if t["kind"] == "build" else ""
            # which ones, or nobody can tell a careless bot from a repo that ignores too little
            if why.startswith("uncommitted"):
                left = [x[3:] for x in sw.git(work, "status", "--porcelain").stdout.splitlines()]
                why += ": " + ", ".join(left[:5])
            ok = False
            if not why:
                ok, tail = grade(sw, t, work, answer)
                why = "" if ok else "failed the hidden tests: " + tail[-300:]
        return {
            "at": int(t0),
            "version": ver,
            "set": t["set"],
            "task": t["dir"].name,
            "kind": t["kind"],
            "run": n,
            "ok": ok,
            "why": security.redact(why),
            "minutes": round((time.time() - t0) / 60, 1),
            "tokens": tokens,
            **({"expect": t["expect"]} if t.get("expect") in VERDICTS + AUDITS else {}),
            **({"mentions": list(noted)} if noted else {}),  # the card spoke of the skill, and the run went on
        }
    finally:
        drop_card(sw)
        shutil.rmtree(d, ignore_errors=True)


def rows(sw, project):
    f = sw.home(project) / "eval/results/runs.jsonl"
    out = []
    for x in f.read_text().splitlines() if f.exists() else []:
        try:
            r = json.loads(x)
        except ValueError:  # cut off by a crash. That run is done again
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def draft(sw, project, commit, proof, repo=""):
    """A task from work that is already merged: its tests become the hidden tests and the rest is the answer."""
    p = settings(sw, {"project": project, "repo": repo})
    cwd = Path(p["repo"]).expanduser()
    git = lambda *a: sw.sh(["git", *a], cwd=cwd, timeout=120)  # noqa: E731
    new = git("rev-parse", "--verify", "-q", commit + "^{commit}").stdout.strip()
    old = git("rev-parse", "--verify", "-q", commit + "^1^{commit}").stdout.strip()
    if not new or not old:
        raise SystemExit("that is not a commit with something before it")
    rows = [x.split("\t") for x in git("diff", "--name-status", "--no-renames", old, new).stdout.splitlines()]
    tests = [f for s, f in rows if security.TEST.search(f) and s != "D"]
    code = [f for _, f in rows if not security.TEST.search(f)]
    if not tests or not code:
        raise SystemExit("that commit does not change both code and tests, so there is nothing to grade with")
    name = f"{sw.intake.slug(git('log', '-1', '--format=%s', new).stdout)[:40].strip('-').lower()}-{new[:7]}"
    d = sw.ROOT / "evals/tasks/practice" / name
    if d.exists():
        raise SystemExit(f"{d} already exists")
    for f in tests:
        to = d / "hidden/files" / f
        to.parent.mkdir(parents=True, exist_ok=True)
        # may be binary
        blob = subprocess.run(["git", "show", f"{new}:{f}"], cwd=cwd, env=sw.ENV, capture_output=True, check=True)
        to.write_bytes(blob.stdout)
    (d / "hidden/grade.sh").write_text(proof + "\n")
    patch = subprocess.run(
        ["git", "diff", "--binary", old, new, "--", *code], cwd=cwd, env=sw.ENV, capture_output=True, check=True
    )
    (d / "solution.patch").write_bytes(patch.stdout)
    item = {
        "goal": git("log", "-1", "--format=%s", new).stdout.strip(),
        "proof": proof,
        "area": sorted({*code, *tests}),
        "blocked_by": [],
        "size": "S",
    }
    sw.save(
        d / "task.json",
        {
            "project": project,
            "base": old,
            "kind": "build",
            "minutes": 60,
            "item": item,
            **({"repo": repo} if repo else {}),
        },
    )
    why = fair(sw, tasks(sw, "practice", name)[name])
    print(f"Made {d}\n" + (f"UNFAIR: {why}" if why else "Fair: it fails without the work and passes with it."))
    print("Read task.json next. The goal must say what the hidden tests expect, without giving away how.")
    return name


def demo(sw, name):
    """A public sample in evals: a small app and its tasks. What is there already is never changed."""
    src, home = sw.ROOT / "evals" / name, sw.home(name)
    app = sw.ROOT / "evals" / APPS.get(name, name)
    to = {d: sw.ROOT / "evals/tasks" / d.relative_to(src / "tasks") for d in sorted((src / "tasks").glob("*/*"))}
    taken = [str(x) for x in (home, *to.values()) if x.exists()]
    if taken:
        raise SystemExit("These already exist, so nothing was changed:\n  " + "\n  ".join(taken))
    # a change to a screen of another sample is graded by the hidden tests of that screen: "graded_as" names its task
    graded = {d: json.loads((d / "task.json").read_text()).get("graded_as") for d in to}
    graded = {d: app / "tasks" / x / "hidden" for d, x in graded.items() if x and not (d / "hidden").exists()}
    gone = sorted({str(x.parent.relative_to(app / "tasks")) for x in graded.values() if not (x / "grade.sh").is_file()})
    if gone:
        raise SystemExit(
            f"Nothing was changed: in evals/{app.name}/tasks, {', '.join(gone)} has no hidden tests, and tasks of "
            f"{name} are graded by them."
        )
    repo = home / "repo"
    shutil.copytree(app / "repo", repo, ignore=shutil.ignore_patterns("__pycache__"))
    me = ["-c", "user.name=demo", "-c", "user.email=demo@localhost", "-c", "commit.gpgsign=false"]
    for a in (
        ["init", "-q", "-b", "main"],
        ["add", "-A", "-f"],
        [*me, "commit", "-q", "--no-verify", "-m", "start"],
        ["update-ref", "refs/tags/start", "HEAD"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        r = sw.sh(["git", *a], cwd=repo)
        if r.returncode:
            raise SystemExit(f"could not make the sample repo in {repo}: {r.stderr.strip()[-200:]}")
    shutil.copy2(app / "rules.md", home / "rules.md")
    sw.save(
        home / "harness.json",
        {
            **sw.load(app / "harness.json", {}),  # what only this sample needs, such as how to open its screens
            "enabled": False,
            "board": f"swarm-{name}",
            "repo": str(repo),
            "main": "main",
            "checks": ["python3 -m unittest discover -s tests"],
            "security_audit": False,
            "auto": True,
            "review": True,
            "sources": [],
        },
    )
    for d, t in to.items():
        shutil.copytree(d, t, ignore=shutil.ignore_patterns("__pycache__"))
        if d in graded:  # one copy in the repo, so the two exams are graded by the same tests
            shutil.copytree(graded[d], t / "hidden", ignore=shutil.ignore_patterns("__pycache__"))
    print(f"Added the project {name}, which is off, and {len(to)} exam tasks. Everything stops until `swarm resume`.")
    print(
        "Next:\n  swarm exam check practice\n  swarm exam check held_out\n  swarm resume\n  swarm pause\n"
        f"  swarm exam run {name}"
    )


def chance(sw, project, old, new):
    """How likely the gap is to be luck: a sign test on the tasks where the two versions did not score the same."""
    rs, by = rows(sw, project), {}
    for r in rs:
        if r["version"] in (old, new) and r["set"] in SETS[:2]:
            by.setdefault((r["task"], r["run"]), {})[r["version"]] = r["ok"]
    diff = {}
    for (task, _), v in by.items():
        if len(v) == 2:
            diff[task] = diff.get(task, 0) + v[new] - v[old]
    up, down = sum(d > 0 for d in diff.values()), sum(d < 0 for d in diff.values())
    n = up + down
    return up, down, sum(math.comb(n, k) for k in range(up, n + 1)) / 2**n


def look(sw, project, at, pages):
    """`swarm ui <project> --at <folder> [page...]`: the browser check for a builder in an exam, on its own copy.
    The owner's settings say how the app starts. It opens no folder but an exam's, and no page outside the app."""
    wt = Path(at).resolve()
    if wt.name != "work" or wt.parent.parent != (sw.HERMES / "exam-work").resolve() or not wt.is_dir():
        raise SystemExit("`swarm ui <project> --at <folder>` only opens the work folder of an exam.")
    bad = [x for x in pages if not re.fullmatch(r"/(?!/)[\w./?=&%~+-]*", x)]
    if bad:
        raise SystemExit("A page is an address inside the app, such as /new.html. Not a page: " + ", ".join(bad))
    p = sw.load(sw.home(project) / "harness.json", {})
    f = p.get("frontend") or {}
    if not (f.get("paths") and (f.get("start") or f.get("url"))):  # the same rule as for the line on the card
        print(
            "This project's settings do not say where its screens are and how to open them, so there is nothing to open."
        )
        return 0
    new = sw.git(wt, "ls-files", "-o", "--exclude-standard").stdout.splitlines()
    files = sw.git(wt, "diff", "--name-only", "origin/main").stdout.splitlines() + new
    it = {"pages": pages, "routes": sw.frontend.routes(f, files)}
    why, text = sw.frontend.run(sw, p, project, "", it, wt, out=wt.parent / "ui")
    print(text)
    return 1 if why else 0


def running(sw):
    """True while an exam runs, so the scheduler starts no real work beside it."""
    try:
        mark = sw.ROOT / "jobs/exam.pid"
        pid = int(mark.read_text())
        return pid != os.getpid() and sw.still(pid, mark)
    except (OSError, ValueError):
        return False


def todo(sw, project, sets, limit, runs, versions, judged_only=False, bots=None):
    """What is left to run as (version, task, run), with the versions side by side. `bots` keeps the tasks for those bots."""
    have = {(r["version"], r["task"], r["run"]) for r in rows(sw, project)}
    return [
        (ver, t, n)
        for n in range(1, runs + 1)
        for s in sets
        for t in [
            t
            for t in tasks(sw, s).values()
            if t["project"] == project
            and (not judged_only or t.get("expect") in VERDICTS)
            and (not bots or BOTS[t["kind"]] in bots)
        ][: limit or None]
        for ver in versions
        if (ver, t["dir"].name, n) not in have
    ]


def allowed(sw, project):
    """How many runs the weekly limit still leaves."""
    return max(0, WEEKLY - sum(r["at"] > time.time() - 7 * 86400 for r in rows(sw, project)))


def quiet(soul):
    """A copy of a bot that cannot find the skill is not sent to it. A bot that looks for a skill it does not have
    may lose time over that, and then the run would measure the search and not the missing skill."""
    gone = []
    if soul.exists():
        text = frontend.unsaid(soul.read_bytes().decode(), gone)  # as bytes, to keep the line ends as they are
        still = frontend.named(text)
        if still:
            raise RuntimeError(
                "its standing instructions still name the skill, in words that code cannot take out: " + still[:300]
            )
        soul.chmod(0o600)  # the copy is ours, also when the owner has locked the real file
        soul.write_bytes(text.encode())
    return gone


def run(sw, project, sets, limit, runs, poll=5, both=None, most=WEEKLY, reviewer=False, plain=False, no_skill=False):
    """`both` holds two versions to compare, from improve.py, as {version, rules, bots}. It has checked that no bot is working."""
    if running(sw):
        return print("An exam is already running.")
    st = {**sw.new_state(), **sw.load(sw.ROOT / "state.json", {})}
    if not both and at_work(sw, st):
        return print("Bots are working right now. Run `swarm pause`, let them finish, then try again.")
    one = {"version": reviewer_version(sw), "bots": {"checker": review.BOT}} if reviewer else {"version": version(sw)}
    bare = "plain" if plain else "no_skill" if no_skill else ""  # both use a copy of the bot that cannot find the skill
    if bare:
        one = {"version": bare.replace("_", "") + "-" + version(sw), bare: True, "bots": {}}
    given = {x["version"]: x for x in both or [one]}
    left = todo(sw, project, sets, limit, runs, list(given), reviewer, PLAIN_BOTS if bare else None)
    may = allowed(sw, project)
    now = left[: min(may, most)]
    if bare:  # judged by the tasks of the exam, not by the ones that are next or that this week still allows
        kinds = [BOTS[t["kind"]] in PLAIN_BOTS for s in sets for t in tasks(sw, s).values() if t["project"] == project]
        other = kinds.count(False)
        if other and not any(kinds):
            raise SystemExit(
                "Nothing was run: these tasks are for neither the builder nor the checker, and no other card has a "
                f"frontend part. So --{bare.replace('_', '-')} would take nothing away."
            )
        if other:
            print(
                f"{other} task{' for another bot is' if other == 1 else 's for other bots are'} left out: "
                "no card of theirs has a frontend part."
            )
    print(f"Version {' and '.join(given)}: {len(left)} runs to do, {may} allowed this week.")
    out = sw.home(project) / "eval/results/runs.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    (sw.ROOT / "jobs").mkdir(exist_ok=True)
    drop_card(sw)  # left by an exam that was killed
    if not both:  # improve.py's exams are marked by the scheduler that starts them, and trial.sit takes the mark away
        (sw.ROOT / "jobs/exam.pid").write_text(str(os.getpid()))
    try:
        if not (sw.HERMES / "kanban/boards/swarm-exam").exists():
            sw.sh(["hermes", "kanban", "boards", "create", "swarm-exam", "--name", "Exams"])
        if bare:  # lines left off a card are not enough: a bot that looks for the skill would find it
            sw.trial.drop_trials(sw)  # left by an exam that was killed
            for b in sorted({BOTS[t["kind"]] for _, t, _ in now} & set(PLAIN_BOTS)):
                try:
                    one["bots"][b] = sw.trial.copy_bot(sw, b, without=PLAIN)
                    one.setdefault("unsaid", {})[b] = quiet(sw.HERMES / "profiles" / one["bots"][b] / "SOUL.md")
                    for said in one["unsaid"][b]:
                        print(f"The copy of the {b} runs without this sentence of its instructions: {said}")
                except (OSError, RuntimeError) as x:
                    raise SystemExit(f"Could not make a {b} without the frontend skill, so nothing was run: {x}")
        for ver, t, n in now:
            more = {"bots": given[ver]["bots"]} if "bots" in given[ver] else {}
            if bare and given[ver].get(bare):
                more[bare] = True
            r = sit(sw, {**t, "rules": given[ver].get("rules")}, n, ver, poll, **more)
            if bare:  # what was taken from the bot's instructions for this run, for whoever reads the numbers later
                r["unsaid"] = one.get("unsaid", {}).get(BOTS[t["kind"]], [])
                for said in r.get("mentions", []):
                    print(f"  The card of {r['task']} speaks of the skill, and the run went on: {said}")
            with open(out, "a") as f:
                f.write(json.dumps(r) + "\n")
            print(f"  {'pass' if r['ok'] else 'FAIL'}  {r['task']} run {n}, {r['minutes']} min  {r['why'][:120]}")
    except Limit as x:
        print(f"Stopped: {x}. Finished runs are saved; run the same command later to carry on.")
        return str(x)
    except NoGrader as x:
        if both:  # a trial of a change takes this as it takes any task that could not be laid out
            raise
        print(f"Stopped: {x}. That run is not saved. Finished runs are; run the same command again once this is fixed.")
    finally:
        if not both:
            (sw.ROOT / "jobs/exam.pid").write_text("")
        if bare:
            try:
                sw.trial.drop_trials(sw)
            except OSError as x:  # no real work uses the copy, and the next plain run or trial removes it first
                copies = ", ".join(str(d) for d in sorted((sw.HERMES / "profiles").glob("*-trial")))
                print(f"Could not remove {copies}: {x}. Remove that folder by hand.")


def totals(rs, ver):
    out = {}
    for s in SETS:
        x = [r for r in rs if r["version"] == ver and r["set"] == s]
        out[s] = {
            "runs": len(x),
            "passed": sum(r["ok"] for r in x),
            "cost": sum(r["tokens"] or r["minutes"] for r in x),
        }
    return out


def compare(sw, project, old, new):
    rs = rows(sw, project)
    same = {(r["task"], r["run"]) for r in rs if r["version"] == old} & {
        (r["task"], r["run"]) for r in rs if r["version"] == new
    }
    rs = [r for r in rs if (r["task"], r["run"]) in same]  # only runs both versions sat
    limit = sw.load(sw.home(project) / "harness.json", {}).get("eval", {}).get("max_cost_rise", 0.2)
    a, b = totals(rs, old), totals(rs, new)
    ok, why = sw.keep_change(a, b, limit)
    return ok, why, a, b


def found(answers):
    """`answers` holds (what was expected, whether the bot was right) for each change."""
    bad, good, flaw, sound = ([ok for e, ok in answers if e == want] for want in ("fail", "pass", *AUDITS))
    out = (
        [f"faults found: {sum(bad)}/{len(bad)}  good changes failed: {good.count(False)}/{len(good)}"]
        if bad + good
        else []
    )
    if flaw + sound:
        out.append(
            f"flaws found: {sum(flaw)}/{len(flaw)}  sound apps with a false alarm: {sound.count(False)}/{len(sound)}"
        )
    return "  ".join(out)


def together(rs):
    """What the code reviewer adds. In real work a change needs a pass from both, so one right fail is enough to stop a fault,
    and one wrong fail is enough to stop a good change."""
    by = {}
    for r in rs:
        if r.get("expect") in VERDICTS:
            by.setdefault(r["version"], {})[r["task"], r["run"]] = (r["expect"], r["ok"])
    for rev in (v for v in by if v.startswith("reviewer-")):
        for v in (v for v in by if not v.startswith("reviewer-")):
            same = [(by[v][k], by[rev][k]) for k in by[v] if k in by[rev]]
            if same:
                both = [(e, a or b if e == "fail" else a and b) for (e, a), (_, b) in same]
                print(f"On the {len(same)} changes that both judged:")
                print(f"  {v} alone: {found([a for a, _ in same])}\n  {v} with {rev}: {found(both)}")


def bare_notes(sw, project, rs):
    """What to know about the runs of a version that had the skill taken away, before they are set beside others."""
    out = []
    if any("unsaid" not in r for r in rs):
        out.append(
            "Made before these runs kept a record of what was taken from the bot. The rules were different then: "
            "see docs/exams.md."
        )
    kinds = [
        BOTS[t["kind"]] in PLAIN_BOTS
        for s in sorted({r["set"] for r in rs})
        for t in tasks(sw, s).values()
        if t["project"] == project
    ]
    other = kinds.count(False)
    if other:
        left = "1 for another bot is" if other == 1 else f"{other} for other bots are"
        out.append(f"{len(kinds) - other} of the {len(kinds)} tasks: the {left} left out")
    return out


def command(sw, a):
    if a[:1] == ["check"]:
        tell, a = "--why" in a, [x for x in a if x != "--why"]  # hidden tests stay hidden unless the owner asks
    if a[:1] == ["check"] and len(a) > 1:
        bad = 0
        for i, t in tasks(sw, a[1], a[2] if len(a) > 2 else "").items():
            why = fair(sw, t, tell)
            bad += bool(why)
            print(f"  {'fair  ' if not why else 'UNFAIR'}  {i}  {why}")
        raise SystemExit(1 if bad else 0)
    if a[:1] == ["results"] and len(a) > 1:
        rs = rows(sw, a[1])
        for v in dict.fromkeys(r["version"] for r in rs):
            t = totals(rs, v)
            print(v + "  " + "  ".join(f"{s}: {t[s]['passed']}/{t[s]['runs']}" for s in SETS if t[s]["runs"]))
            if v.startswith(("plain-", "noskill-")):
                for line in bare_notes(sw, a[1], [r for r in rs if r["version"] == v]):
                    print("  " + line)
            mine = [(r["expect"], r["ok"]) for r in rs if r["version"] == v and r.get("expect")]
            if mine:
                print("  " + found(mine))
        together(rs)
        return print("" if rs else "No exam runs yet.")
    if a[:1] == ["compare"] and len(a) == 4:
        ok, why, x, y = compare(sw, *a[1:])
        for s in SETS[:2]:
            print(f"  {s}: {x[s]['passed']}/{x[s]['runs']} before, {y[s]['passed']}/{y[s]['runs']} after")
        up, down, p = chance(sw, *a[1:])
        print(f"  {up} tasks better, {down} worse. Chance of a gap like this by luck alone: {p:.0%}")
        runs = sum(x[s]["runs"] for s in SETS[:2])
        if runs and all(x[s]["runs"] == y[s]["runs"] for s in SETS[:2]):
            for n, word in ((runs, "passed"), (0, "failed")):
                if all(
                    sum(v[s]["passed"] for s in SETS[:2]) == n for v in (x, y)
                ):  # a floor or a ceiling measures nothing
                    hint = "too easy" if n else "too hard, or cannot be passed"
                    print(
                        f"  Both {word} every run. These tasks are {hint} for this bot, so they cannot tell the two apart."
                    )
        if ok and p > 0.1:
            why += ". The evidence is weak: add tasks or runs before you rely on it"
        return print(("KEEP: " if ok else "REJECT: ") + why)
    if a[:1] == ["demo"] and len(a) < 3 and "".join(a[1:]) in DEMOS:
        sw.owner_only()
        return demo(sw, DEMOS["".join(a[1:])])
    if a[:1] == ["harbor"]:
        sw.owner_only()
        return harbor.command(sw, a[1:])
    if a[:1] == ["draft"] and len(a) in (4, 5):
        sw.owner_only()
        return draft(sw, *a[1:])
    if a[:1] == ["run"] and len(a) > 1:
        sw.owner_only()
        opt = lambda k, d: a[a.index(k) + 1] if k in a else d  # noqa: E731
        s, rev = opt("--set", ""), "--reviewer" in a
        if "--plain" in a and "--no-skill" in a:
            raise SystemExit(
                "Use --plain or --no-skill, not both: --plain takes the whole frontend part off the card, and "
                "--no-skill takes the skill alone."
            )
        if rev and "--plain" in a:
            raise SystemExit(
                "Use --plain or --reviewer, not both: --plain takes the frontend part from the builder's or the "
                "checker's card, and the code reviewer's card has none."
            )
        if rev and "--no-skill" in a:
            raise SystemExit(
                "Use --no-skill for the builder or the checker, not with --reviewer: the code reviewer's card names "
                "no frontend skill."
            )
        if rev and not review.ready(sw):
            raise SystemExit(
                "The code reviewer is not installed. In your clone, run: python3 install.py --add-reviewer"
            )
        sets = [s] if s else list(SETS[:2])
        how = {"reviewer": rev, "plain": "--plain" in a, "no_skill": "--no-skill" in a}
        return run(sw, a[1], sets, int(opt("--tasks", 0)), int(opt("--runs", 3)), **how)
    raise SystemExit(__doc__)
