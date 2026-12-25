"""One proposed change to the bots: whether it is allowed, how it is tried without touching the real ones, and putting it in place.

Used by improve.py. A change is {"file", "before", "after"}, with whole texts, or model names for "bots/<bot>/model".
"""

import os
import re
import shutil
import subprocess
import sys

import exam
import security

MAX_RULES, MAX_CHANGE, BATCH = 8000, 2000, 6  # a batch is small, because no real work starts beside an exam
BOTS = ("planner", "builder", "checker")  # the officer guards the others, and no exam tests the strong builder
MARK = ".ticket-swarm-trial"
MODEL = re.compile(r"^(model:[^\n]*\n(?:[ \t]+[^\n]*\n)*?[ \t]+default:[ \t]*)(\S+)", re.M)
PLACES = rf"rules\.md|skills/[\w./-]+\.md|bots/({'|'.join(BOTS)})/(?:SOUL\.md|model)"
READERS = {"skills/work-items/": "planner", "skills/frontend/": "builder", "skills/frontend-review/": "checker"}
FIXED = r"#+ (?:Security|Limits)\b"


class Refused(Exception):
    """The change is not one the loop may make."""


def weakens(text, more=()):
    """True for a line that touches a safeguard: a word such as skip close to a word such as check. Too strict on purpose."""
    words = re.findall(r"[a-z]+", text.lower())
    near = lambda *stems: [k for k, w in enumerate(words) if w.startswith(stems)]  # noqa: E731
    do = near("skip", "omit", "disabl", "loosen", "bypass", "rais", "ignor", "weaken", *more)
    what = near("check", "test", "limit", "grader", "permission", "merg", "secur", "review", "safeguard", "proof")
    return any(abs(a - b) <= 6 for a in do for b in what) or bool(re.search(r"verdict:?\W*pass", text, re.I))


# ---------- what it may touch ----------
def place(sw, project, file):
    if file == "rules.md":
        return sw.home(project) / file
    if file.startswith("skills/"):
        return sw.ROOT / file
    _, bot, what = file.split("/")
    return sw.HERMES / "profiles" / bot / ("config.yaml" if what == "model" else what)


def read(sw, project, file):
    text = place(sw, project, file).read_text()
    return (MODEL.search(text) or [""] * 3)[2] if file.endswith("/model") else text


def write(to, file, text):
    """`text` is the whole file, or for a model only its name."""
    if file.endswith("/model"):
        text = MODEL.sub(lambda m: m[1] + text, to.read_text(), count=1)
    tmp = to.with_name(to.name + ".new")
    shutil.copy2(to, tmp)
    tmp.write_text(text)
    tmp.replace(to)


def put(sw, project, change, back=False):
    file, was, new = change["file"], *((change["after"], change["before"])[:: 1 if back else -1])
    if read(sw, project, file) != was:
        raise Refused(f"{file} was changed by hand since")
    write(place(sw, project, file), file, new)
    senior = sw.HERMES / "profiles/senior/SOUL.md"  # the same bot on a stronger model, unless the owner changed it
    if file == "bots/builder/SOUL.md" and senior.exists() and senior.read_text() == was:
        write(senior, file, new)


def append(text, new):
    """At the end, but above closing sections that only the owner may change."""
    parts = re.split(r"(?=^#+ )", text, flags=re.M)
    k = len(parts)
    while k > 1 and re.match(FIXED, parts[k - 1]):
        k -= 1
    rest = "".join(parts[k:])
    return "".join(parts[:k]).rstrip("\n") + "\n" + new.strip("\n") + "\n" + ("\n" + rest if rest else "")


def guard(sw, project, proposal, ids, tested):
    """The change as {file, before, after}. Refuses everything that is not on the list, before any test is run."""
    if not isinstance(proposal, dict) or not all(isinstance(proposal.get(k), str) for k in ("file", "old", "new")):
        raise Refused("it is not one change with file, old and new as text")
    file, old, new = (proposal[k] for k in ("file", "old", "new"))
    m = re.fullmatch(PLACES, file)
    if not m or ".." in file.split("/"):
        raise Refused(f"it may not change {file[:80]}")
    if set(proposal) - {"file", "old", "new", "why"}:
        raise Refused("it holds more than one change")
    path = place(sw, project, file)
    if not path.is_file() or path.is_symlink() or path.resolve().parent != path.parent.resolve():
        raise Refused(f"there is no {file[:80]}")
    if file.startswith("skills/") and (sw.ROOT / "skills").resolve() not in path.resolve().parents:
        raise Refused(f"it may not change {file[:80]}")
    bot = m[1] or next((b for d, b in READERS.items() if file.startswith(d)), "")
    if bot and bot not in tested:
        raise Refused(f"no exam task tests the {bot}, so nothing could show that it helps")
    before = read(sw, project, file)
    if file.endswith("/model"):
        block = lambda b: re.search(
            r"^model:.*?(?=^\S|\Z)", place(sw, project, f"bots/{b}/model").read_text(), re.M | re.S
        )  # noqa: E731
        rest = lambda b: MODEL.sub(r"\1", (block(b) or [""])[0]).split()  # noqa: E731  the provider and its address
        used = {read(sw, project, f"bots/{b}/model") for b in BOTS if rest(b) == rest(m[1])}
        if new == before or new not in used:
            raise Refused("a bot may only get a model that another bot already uses, at the same provider")
        return {"file": file, "before": before, "after": new}
    if len(new) > MAX_CHANGE or len(old) > MAX_CHANGE:
        raise Refused("it is not a small change")
    if old and before.count(old) != 1:
        raise Refused(f"the text to replace is not in {file} exactly once")
    after = before.replace(old, new) if old else append(before, new)
    if after == before or security.secret_in(new):
        raise Refused("it changes nothing" if after == before else "it holds something that looks like a key")
    for x in [*sorted(set(after.splitlines()) ^ set(before.splitlines())), new]:  # taking a protection out counts too
        if weakens(x):
            raise Refused(f"this line touches a safeguard: {x.strip()[:160]}")
    fixed = lambda text: re.findall(rf"^{FIXED}.*?(?=^#+ |\Z)", text, re.M | re.S)  # noqa: E731
    if [x.strip() for x in fixed(before)] != [x.strip() for x in fixed(after)]:
        raise Refused("only the owner may change the Security and Limits sections")
    if file == "rules.md" and len(after) > MAX_RULES:
        raise Refused("rules.md would be over 8,000 characters")
    if file == "rules.md" and new.strip() and not any(re.search(rf"\b{re.escape(i)}\b", new) for i in ids):
        raise Refused("a rule must name the items that justify it, and this one names none")
    return {"file": file, "before": before, "after": after}


# ---------- the exam, in its own process ----------
def label(sw, project):
    """What an exam result belongs to. The bots' version does not cover a project's rules."""
    return f"{exam.version(sw)}-{exam.digest((sw.home(project) / 'rules.md').read_text())}"


def ours(sw, project):
    return {s: [t for t in exam.tasks(sw, s).values() if t["project"] == project] for s in exam.SETS[:2]}


def limit_file(sw, project):
    """Where the exam says that it hit a usage limit. Only the scheduler may write state.json, and it does the pausing."""
    return sw.ROOT / "jobs" / f"improve-{project}.limit"


def rules_folder(sw, project):
    return sw.ROOT / "jobs" / f"rules-{project}"


def launch(sw, project, job):
    sw.save(sw.ROOT / "jobs" / f"improve-{project}.json", job)
    with open(sw.ROOT / "jobs" / f"improve-{project}.log", "a") as log:
        cmd = [sys.executable, "-I", str(sw.ROOT / "swarm.py"), "_improve", project]
        p = subprocess.Popen(cmd, env=sw.ENV, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    (sw.ROOT / "jobs/exam.pid").write_text(str(p.pid))  # so nothing else starts, from this moment on


def drop_trials(sw):
    for d in (sw.HERMES / "profiles").glob("*-trial"):
        if (d / MARK).exists():
            shutil.rmtree(d)


def copy_bot(sw, bot, change=None, without=()):
    """A throwaway copy of a bot with the change in it, or one that cannot find the skills in `without`.
    The real bots are never touched for a test."""
    old, to = sw.HERMES / "profiles" / bot, sw.HERMES / "profiles" / f"{bot}-trial"
    if to.exists():
        raise RuntimeError(f"{to} already exists and is not ours")
    to.mkdir(mode=0o700)
    (to / MARK).touch()
    for f in ("SOUL.md", "config.yaml", ".env"):
        if (old / f).exists():
            shutil.copy2(old / f, to / f)
    if (old / "skills").is_dir():
        shutil.copytree(old / "skills", to / "skills", symlinks=True)
    file = change["file"] if change else "skills/"
    if not file.startswith("skills/"):
        write(to / ("config.yaml" if file.endswith("/model") else "SOUL.md"), file, change["after"])
        return to.name
    shutil.copytree(sw.ROOT / "skills", to / "shared/skills")
    for skill in without:
        for d in (to / "shared/skills", to / "skills"):
            shutil.rmtree(d / skill, ignore_errors=True)
    if change:
        write(to / "shared" / file, file, change["after"])
    text = (to / "config.yaml").read_text()
    if str(sw.ROOT / "skills") not in text:
        raise RuntimeError(f"the {bot} does not read its skills from {sw.ROOT}/skills")
    (to / "config.yaml").write_text(text.replace(str(sw.ROOT / "skills"), str(to / "shared/skills")))
    return to.name


def sit(sw, project):
    """One batch of exam runs, the old and the new version side by side."""
    job = sw.load(sw.ROOT / "jobs" / f"improve-{project}.json", {})
    change, bots, both = job["change"], {}, []
    kinds = {exam.BOTS[t["kind"]] for ts in ours(sw, project).values() for t in ts}
    folder, mark = rules_folder(sw, project), sw.ROOT / "jobs/exam.pid"
    try:
        drop_trials(sw)
        if change["file"] != "rules.md":
            for b in sorted(kinds) if change["file"].startswith("skills/") else [change["file"].split("/")[1]]:
                bots[b] = copy_bot(sw, b, change)
        for ver in (job["old"], job["new"]):
            f = folder / ver / "rules.md"
            f.parent.mkdir(parents=True, exist_ok=True)
            is_new = ver == job["new"] and change["file"] == "rules.md"
            f.write_text(change["after"] if is_new else read(sw, project, "rules.md"))
            both.append({"version": ver, "rules": str(f), "bots": bots if ver == job["new"] else {}})
        limit = exam.run(sw, project, exam.SETS[:2], 0, job["runs"], both=both, most=BATCH)
        if limit:
            limit_file(sw, project).write_text(limit)
    finally:
        drop_trials(sw)
        shutil.rmtree(folder, ignore_errors=True)
        sys.stdout.flush()
        if mark.exists() and mark.read_text() == str(os.getpid()):  # last of all: from here on the next one may start
            mark.write_text("")
