"""Notes that name a file which main no longer has. They stay off the cards, and are never deleted. No model is used.

The marks are kept in state.json, by the note's text. memory.json is sealed, and is not written for them. Where this file is
in doubt, the note stays on the cards and is only marked. `"check_notes": false` in harness.json switches it all off.
"""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import cleanup
import lessons

SHOWN, SEARCH = 3, 60  # notes named in the summary, and seconds for a search of the history
# a note with one of these may say that the file is not wanted, and is then still right when the file is not there
DENIAL = re.compile(
    r"\b(?:no|not|never|none|nothing|neither|nor|without|cannot|avoid\w*|forb\w+|ban(?:ned)?|stop\w*|obsolete|deprecated|"
    r"legacy|retired|former\w*|old|absent|missing|used to|drop\w*|remov\w*|delet\w*|gone|replac\w*|renam\w*|mov(?:e|ed|ing)|"
    r"instead|re-?add\w*|re-?creat\w*|on purpose|deliberate\w*)\b|n['’]t\b",
    re.I,
)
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


def git(sw, repo, *a, ok=(0,)):
    """(exit code, output). Names that are not UTF-8 are read too."""
    cmd, env = sw.runners.without_hooks(sw, ["git", *a], repo)
    r = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, timeout=SEARCH)
    if r.returncode not in ok:
        raise RuntimeError(f"git {a[0]} failed: {r.stderr.decode(errors='replace').strip()[-150:]}")
    return r.returncode, r.stdout.decode("utf-8", "surrogateescape")


def there(names, w):
    """Whether a name, or the end of a longer one, is `w`. Folders count."""
    return re.search(rf"[\n/]{re.escape(w)}[\n/]", names)


def search(sw, repos, paths, was):
    """Of these paths, (gone, moved): the ones that were on main once and are not now, and of those the ones whose file
    name is still somewhere. A path in any repo of the project is there. `was` remembers what was ever on main, so the
    history is searched once for each path."""

    def names(*a):  # every name on a line of its own, from all repos
        out = "".join(git(sw, repo, *a[:-1], ref, *a[-1])[1] for repo, ref in repos)
        return "\n" + out.replace("\0", "\n") + "\n"

    now = names("ls-tree", "-r", "-z", "--name-only", ())
    was.update({w: True for w in paths if there(now, w)})
    lost = [w for w in paths if not there(now, w)]
    new = [w for w in lost if w not in was]
    if new:
        specs = [f":(glob)**/{w}{end}" for w in new for end in ("", "/**")]
        once = names("log", "--no-renames", "--format=", "--name-only", "-z", ("--", *specs))
        was.update({w: bool(there(once, w)) for w in new})
    # 0 is ignored by git, and 128 is a path that git will not look at, such as one behind a link. Both are in doubt
    quiet = lambda w: all(  # noqa: E731
        git(sw, repo, "check-ignore", "-q", "--no-index", "--", w, ok=(0, 1, 128))[0] == 1 for repo, _ in repos
    )
    found = {w for w in lost if was[w] and quiet(w)}
    return found, {w for w in found if there(now, w.rsplit("/", 1)[-1])}


def marks(sw, project):
    """{note: its mark}. A pass has them in memory, before state.json is saved. Everything else reads the file."""
    if not sw.load(sw.home(project) / "harness.json", {}).get("check_notes", True):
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
    return f"names {', '.join(m['gone'])}, which main no longer has" + (
        ", so no card carries it" if off(n, found) else ""
    )


def look(sw, st, project, p):
    """Mark the notes of one project, and say what is new. Nothing is searched while main and the notes are as they were."""
    every = st.setdefault("gone", {})
    mine = every.get(project, {})
    notes = sw.memory.read(sw, project)
    if not p.get("check_notes", True):
        if every.pop(project, None):
            sw.memory.render(sw, project, notes)
        return []
    found = {n["note"]: named(n["note"]) for n in notes if n["kept"]}
    paths = list(dict.fromkeys(w for ws, _ in found.values() for w in ws))
    if not paths and not mine.get("marks"):
        return []
    said, before, failed, key = [], mine.get("marks", {}), False, ""
    try:
        places = cleanup.places(p)
        repos = [(Path(q["repo"]).expanduser(), f"origin/{q.get('main', 'main')}") for q in places]
        tips = [git(sw, repo, "rev-parse", "--verify", "-q", ref, ok=(0, 1))[1] for repo, ref in repos]
        key = hashlib.sha256(json.dumps([str(repos), tips, list(found)]).encode()).hexdigest()[:16]
        today = time.strftime(" failed %Y-%m-%d")
        if mine.get("key") == (key if all(tips) else key + today):
            return []
        was = dict(mine.get("was", {})) if mine.get("repos") == str(repos) else {}
        lost, moved = search(sw, repos, paths, was)
        st["seen"].pop(f"{project}-gone", None)
    except Exception as x:
        # in doubt every note stays on the cards. A search can take long, so the next one is tomorrow
        key += time.strftime(" failed %Y-%m-%d")
        failed, was, lost, moved, repos = True, mine.get("was", {}), set(), set(), mine.get("repos", "")
        said = lessons.trouble(
            st,
            x,
            f"{project}-gone",
            f"{project}: I could not check the files that notes name, so all stay on the cards",
        )
    new, fresh = {}, []
    for n in notes:
        ws, unread = found.get(n["note"], ([], False))
        missing = [w for w in ws if w in lost]
        told = before.get(n["note"], {}).get("told")
        if missing:
            stays = (
                unread
                or len(missing) < len(ws)
                or any(w in moved for w in missing)
                or bool(DENIAL.search(re.sub(r"\S*[/.]\w\S*", " ", n["note"])))  # not in the names themselves
            )
            new[n["note"]] = {"gone": missing, "stays": stays, "told": missing}
            if told != missing:
                fresh.append(n)
        elif told and failed:  # it could not be checked, which is no reason to say it all again
            new[n["note"]] = {"told": told}
    every[project] = {"marks": new, "was": {w: was[w] for w in paths if w in was}, "repos": str(repos), "key": key}
    sw.memory.render(sw, project, notes)
    if fresh:
        left = sum(off(n, new) for n in fresh)
        st["digest"].append(
            f"🗂️ {project}: {len(fresh)} note{'s name' if len(fresh) > 1 else ' names'} a file that main no longer has, and "
            f"{left} {'are' if left != 1 else 'is'} left off the cards: "
            + " | ".join(n["note"][:100] for n in fresh[:SHOWN])
            + (" | …" if len(fresh) > SHOWN else "")
            + f" (see `swarm memory {project}`, remove one with `swarm forget {project} <number>`)"
        )
    return said


def check(sw, st, projects):
    """Before any card of a pass is made."""
    sw.MARKED = st.setdefault("gone", {})
    said = []
    for project, p in projects.items():
        try:
            said += look(sw, st, project, p)
        except Exception as x:
            said += lessons.trouble(st, x, f"{project}-gone", f"{project}: I could not check the notes of the project")
    return said
