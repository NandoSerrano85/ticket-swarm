"""Notes that name a file which main no longer has. They stay off the cards, and are never deleted. No model is used.
Off unless a project's harness.json says `"check_notes": true`. What a note says of a file is read as English.

The marks are kept in state.json, by the note's text. memory.json is sealed, and is not written for them. Where this file is
in doubt, the note stays on the cards and is only marked.
"""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import cleanup
import lessons

SHOWN, SEARCH, PASS = 3, 10, 20  # notes named in the summary. Seconds of git for one project, and for all in one pass
RENAMES = 3  # how often a file that was renamed is followed
# a note with one of these may say that the file is not wanted, and is then still right when the file is not there
DENIAL = re.compile(
    r"\b(?:no|not|never|none|nothing|neither|nor|without|cannot|avoid\w*|forb\w+|ban(?:ned)?|stop\w*|obsolete|deprecated|"
    r"legacy|retired|former\w*|old|absent|missing|used to|drop\w*|remov\w*|delet\w*|gone|replac\w*|renam\w*|mov(?:e|ed|ing)|"
    r"instead|re-?add\w*|re-?creat\w*|on purpose|deliberate\w*)\b|n['’]t\b",
    re.I,
)
# a note is left off only if it says plainly where something is or what a file holds
BEFORE = re.compile(r"(?:\b(?:is|are|lives?|defined) in|\b(?:see|read))[ \t]+[`'\"(\[]*$", re.I)
AFTER = re.compile(r"^[`'\")\]]*[ \t]+(?:holds|has|contains|defines)\b", re.I)
PLAIN = r"[\w.@+-]+(?:/[\w.@+-]+)*"
PLACE = re.compile(r"(?:(?:(?:::?|#)[\w.()\[\]-]*)+|['’]s)$")  # a line, a function or a test in the file, or "its"


def named(note):
    """(paths, unread) of a note. A path has a slash or a known ending. `unread` is true when there is a word like that
    which cannot be read as one plain path: a glob, a command, a link. What it names may still be there."""
    note = re.sub(r"\[([^\[\]]*)\]\(([^()\s]*)\)", r"\1 \2", note)  # a link in Markdown
    note = re.sub(r"\*\*([^\s*](?:[^*]*[^\s*])?)\*\*", r"\1", note)
    looks = lambda w: "/" in w or re.search(lessons.FILE + "$", w, re.I)  # noqa: E731
    paths, unread = [], False
    for command in re.findall(r"`([^`]* [^`]*)`", note):
        unread = unread or any(map(looks, command.split()))
    for word in re.sub(r"`[^`]* [^`]*`", " ", note).split():
        w = word.lstrip("`'\"([{<").rstrip("`'\")]}>,;:!?.")
        if "://" not in w:
            w = PLACE.sub("", w).rstrip("`'\")]}>,;:!?.")
        if not looks(w):
            continue
        w = w.removeprefix("./").rstrip("/")
        odd = w.startswith("-") or ".." in w.split("/") or re.match(r"www\.|[\w-]+\.(?:com|org|net|io|dev|app|ai)/", w)
        if re.fullmatch(PLAIN, w) and not odd:
            paths.append(w)
        else:
            unread = True
    return list(dict.fromkeys(paths)), unread


def says(note, w):
    """Whether every place in the note that has this path says that something is there."""
    note = re.sub(r"\[[^\[\]]*\]\(([^()\s]*)\)", r"\1", note).replace("**", "")
    found = list(re.finditer(rf"(?:\./)?(?<![\w-]){re.escape(w)}(?![\w-])/?(?:(?:::?|#)[\w.()\[\]-]+|['’]s)*", note))
    return bool(found) and all(BEFORE.search(note[: m.start()]) or AFTER.search(note[m.end() :]) for m in found)


def git(sw, repo, *a, until, ok=(0,)):
    """(exit code, output). Names that are not UTF-8 are read too. `until` ends the turn of one project."""
    cmd, env = sw.runners.without_hooks(sw, ["git", *a], repo)
    left = until - time.monotonic()
    try:
        if left <= 0:
            raise subprocess.TimeoutExpired(cmd, SEARCH)
        r = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, timeout=left)
    except subprocess.TimeoutExpired:
        raise RuntimeError("git took too long") from None
    if r.returncode not in ok:
        raise RuntimeError(f"git {a[0]} failed: {r.stderr.decode(errors='replace').strip()[-150:]}")
    return r.returncode, r.stdout.decode("utf-8", "surrogateescape")


def there(names, w):
    """Whether a name, or the end of a longer one, is `w`. Folders count."""
    return re.search(rf"[\n/]{re.escape(w)}[\n/]", names)


def renamed(sw, repos, w, files, until):
    """The name on main of what `w` named, if git saw it renamed, or "". For a folder, its first file says where it went."""
    first = files[0]
    inside = f"/{first}".rpartition(f"/{w}/")[2] if f"/{w}/" in f"/{first}" else ""
    if not inside and len(files) > 1:  # several files have this name
        return ""
    for repo, ref in repos:
        name = first
        for _ in range(RENAMES):
            removed = ("log", "-1", "--diff-filter=D", "--no-renames", "--format=%H", ref, "--", f":(literal){name}")
            commit = git(sw, repo, *removed, until=until)[1].strip()
            if not commit:
                break
            shown = ("show", "-M", "--name-status", "--diff-filter=R", "--format=", "-z", commit)
            parts = git(sw, repo, *shown, until=until)[1].lstrip("\n").split("\0")
            new = dict(zip(parts[1::3], parts[2::3])).get(name)
            if not new:
                break
            name = new
        if name != first and git(sw, repo, "ls-tree", "--name-only", ref, "--", name, until=until)[1]:
            if not inside:
                return name
            return name[: -len(inside) - 1] if name.endswith(f"/{inside}") else ""
    return ""


def search(sw, repos, paths, was, names_now, until, history):
    """Of these paths, (gone, moved, error): the ones that were on main once and are not now, and of those the ones whose
    file name is still somewhere. A path in any repo of the project is there. `was` remembers the files that each path ever
    stood for, and `names_now` the new name of each lost one, so the history is asked once for each. Without `history` it
    is not asked at all. The paths without an answer are in doubt, and `error` says why if asking failed. Raises if main
    cannot be listed."""

    def names(*a):  # every name on a line of its own, from all repos
        out = "".join(git(sw, repo, *a[:-1], ref, *a[-1], until=until)[1] for repo, ref in repos)
        return "\n" + out.replace("\0", "\n") + "\n"

    def files(text, w):  # the whole names of the files that `w` stands for
        return sorted(set(re.findall(rf"(?<=\n)((?:[^\n]*/)?{re.escape(w)}(?:/[^\n]*)?)(?=\n)", text)))[:20]

    now, error = names("ls-tree", "-r", "-z", "--name-only", ()), None
    was.update({w: files(now, w) for w in paths if there(now, w)})
    lost = [w for w in paths if not there(now, w)]
    new = [w for w in lost if w not in was]
    try:
        if new and history:
            specs = [f":(glob)**/{w}{end}" for w in new for end in ("", "/**")]
            log = ("log", "--no-renames", "--format=", "--name-only", "-z")
            # this ends early, which leaves time for the questions about the paths whose files are known
            early = until - SEARCH / 5
            once = "".join(git(sw, r, *log, ref, "--", *specs, until=early)[1] for r, ref in repos)
            once = "\n" + once.replace("\0", "\n") + "\n"
            was.update({w: files(once, w) for w in new})
    except Exception as x:
        error = x
    found = set()
    for w in (w for w in lost if was.get(w)):
        # 0 is ignored by git, and 128 is a path that git will not look at, such as one behind a link. Both are in doubt
        try:
            asked = ("check-ignore", "--no-index", "--", w, *was[w])
            if all(git(sw, repo, *asked, ok=(0, 1, 128), until=until)[0] == 1 for repo, _ in repos):
                found.add(w)
        except Exception as x:
            error = x
    for w in [w for w in names_now if w not in found or names_now[w] and not there(now, names_now[w])]:
        del names_now[w]  # back again, or the new name has gone too
    for w in sorted(found - set(names_now)):
        try:
            if history:
                names_now[w] = renamed(sw, repos, w, was[w], until)
        except Exception as x:
            error = x
    found &= set(names_now)
    return found, {w for w in found if there(now, w.rsplit("/", 1)[-1])}, error


def marks(sw, project):
    """{note: its mark}. A pass has them in memory, before state.json is saved. Everything else reads the file."""
    if sw.load(sw.home(project) / "harness.json", {}).get("check_notes") is not True:
        return {}
    every = sw.MARKED if sw.MARKED is not None else sw.load(sw.ROOT / "state.json", {}).get("gone", {})
    return every.get(project, {}).get("marks", {})


def off(n, found):
    """Left off every card. The owner's own note never is."""
    m = found.get(n["note"], {})
    return bool(m.get("gone")) and not m.get("stays") and n["by"] != "owner"


def mark(n, found):
    m = found.get(n["note"], {})
    if not m.get("gone"):
        return ""
    now = f", now {', '.join(m['now'])}" if m.get("now") else ""
    return f"names {', '.join(m['gone'])}, which main no longer has{now}" + (
        ", so no card carries it" if off(n, found) else ""
    )


def look(sw, every, st, project, p, until):
    """Mark the notes of one project, and say what is new. Nothing is searched while main and the notes are as they were.
    After a failed search the history waits for the next day, and main is still listed. Where main cannot be listed, all
    waits for the next day and every mark is in doubt."""
    mine = every.get(project, {})
    mine.pop("waits", None)
    notes = sw.memory.read(sw, project)
    found = {n["note"]: named(n["note"]) for n in notes if n["kept"]}
    paths = list(dict.fromkeys(w for ws, _ in found.values() for w in ws))
    today = time.strftime("%Y-%m-%d")
    if not paths and not mine.get("marks") or mine.get("failed") == today:
        return []
    said, before, key, was, repos, lost = [], mine.get("marks", {}), "", {}, mine.get("repos", ""), None
    waited, names_now = mine.get("searched") == today, {}
    try:
        places = [(Path(q["repo"]).expanduser(), f"origin/{q.get('main', 'main')}") for q in cleanup.places(p)]
        tips = [git(sw, repo, "rev-parse", "--verify", "-q", ref, ok=(0, 1), until=until)[1] for repo, ref in places]
        key = hashlib.sha256(json.dumps([str(places), tips, list(found)]).encode()).hexdigest()[:16]
        if mine.get("key") == key and (waited or not mine.get("searched")):
            return []
        repos = str(places)
        if mine.get("repos") == repos:
            was = {w: x for w, x in mine.get("was", {}).items() if isinstance(x, list)}
            names_now = {w: x for w, x in mine.get("now", {}).items() if isinstance(x, str)}
        lost, moved, error = search(sw, places, paths, was, names_now, until, not waited)
    except Exception as x:
        error = x
    if error:
        said = lessons.trouble(
            st,
            error,
            f"{project}-gone",
            f"{project}: I could not check every file that notes name, so where I do not know, notes stay on the cards",
        )
    elif not waited:
        st["seen"].pop(f"{project}-gone", None)
    if lost is None:  # main could not be listed, so nothing that was found before is sure
        doubted = {note: {**m, "stays": True} for note, m in before.items()}
        every[project] = {**mine, "marks": doubted, "key": "", "failed": today}
        sw.memory.render(sw, project, notes)
        return said
    new, fresh = {}, []
    for n in notes:
        ws, unread = found.get(n["note"], ([], False))
        missing = [w for w in ws if w in lost]
        told = before.get(n["note"], {}).get("told")
        if missing:
            stays = (
                unread
                or any(names_now[w] for w in missing)
                or len(missing) < len(ws)
                or any(w in moved or not says(n["note"], w) for w in missing)
                or bool(DENIAL.search(re.sub(r"\S*[/.]\w\S*", " ", n["note"])))  # not in the names themselves
            )
            now = [names_now[w] for w in missing if names_now[w]]
            new[n["note"]] = {"gone": missing, "stays": stays, "told": missing, "now": now}
            if told != missing:
                fresh.append((n, f" (now {', '.join(now)})" if now else ""))
        elif told and error:  # it could not be checked, which is no reason to say it all again
            new[n["note"]] = {"told": told}
    every[project] = {"marks": new, "was": {w: was[w] for w in paths if w in was}, "now": names_now, "repos": repos}
    every[project].update({"key": key, **({"searched": today} if error or waited else {})})
    sw.memory.render(sw, project, notes)
    if fresh:
        left = sum(off(n, new) for n, _ in fresh)
        st["digest"].append(
            f"🗂️ {project}: {len(fresh)} note{'s name' if len(fresh) > 1 else ' names'} a file that main no longer has, and "
            f"{left} {'are' if left != 1 else 'is'} left off the cards: "
            + " | ".join(n["note"][:100] + now for n, now in fresh[:SHOWN])
            + (" | …" if len(fresh) > SHOWN else "")
            + f" (see `swarm memory {project}`, remove one with `swarm forget {project} <number>`)"
        )
    return said


def prune(sw, entries):
    """What is kept in state.json for a project that was removed goes with it."""
    for project in [x for x in entries if not (sw.home(x) / "harness.json").exists()]:
        del entries[project]


def check(sw, st, projects):
    """Before any card of a pass is made. A project gets a turn while half of its time is left in the pass, and one that got
    none comes first in the next pass. Where no project asks for this, nothing is done and nothing kept."""
    every = st.get("gone", {})
    sw.MARKED = every
    prune(sw, every)
    said, until = [], time.monotonic() + PASS
    on = [x for x, p in projects.items() if p.get("check_notes") is True]
    for project in [x for x in projects if x not in on and x in every]:  # switched off: the marks are taken back
        del every[project]
        sw.memory.render(sw, project, sw.memory.read(sw, project))
    for project in sorted(on, key=lambda x: not every.get(x, {}).get("waits")):
        left = until - time.monotonic()
        if left < SEARCH / 2:
            every.setdefault(project, {})["waits"] = True
            continue
        try:
            end = time.monotonic() + min(SEARCH, left)
            said += look(sw, every, st, project, projects[project], end)
        except Exception as x:
            said += lessons.trouble(st, x, f"{project}-gone", f"{project}: I could not check the notes of the project")
    if every:
        st["gone"] = every
    else:
        st.pop("gone", None)
    return said
