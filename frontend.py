"""Work people can see gets a higher bar: a skill for the builder, one for the checker, and a browser check run by code.

Nobody turns this on. Code sees from the paths and files of an item that it changes screens, and reads from the repo how
to run the app. "frontend" in harness.json overrides what it found, and `false` there turns it off. See docs/frontend.md.
"""

import fcntl
import json
import os
import re
import shlex
import shutil
import time
from pathlib import Path

import security

LOOKS = (".css", ".scss", ".less", ".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".astro")
PROBLEMS, NO_BUILD, NO_RUN = (
    "the interface check found problems",
    "the interface does not build",
    "the interface check could not run",
)
NO_TOOLS = 5  # ui-check.mjs ends with this when it finds no browser
UNSURE = "Look at these by hand:"  # ui-check.mjs's heading over what it saw and could not judge, so it let it through
BY_HAND = (
    "The browser check did not run, because code could not tell how to start this app. Test all three sizes by hand."
)
SKILLS = ("frontend", "frontend-review")  # the skills an exam can take away from a copy of a bot
_NAME = rf"[`*_\"']*(?:{'|'.join(sorted(SKILLS, key=len, reverse=True))})[`*_\"']*"
# How a card or a bot's instructions send it to one of them: the name and the word "skill", with or without marks.
NAMED = re.compile(rf"(?<![\w/-]){_NAME}\s+skills?\b|\bskills?\b[^.!?\n]{{0,60}}`(?:{'|'.join(SKILLS)})`", re.I)
# A sentence goes from a bot's instructions only if it says nothing but "use the skill". These are the words that may
# follow the name, and the words before it that show another order in the same sentence.
ONLY = re.compile(
    rf"(?:\s*(?:,|and|or)\s*{_NAME})*(?:\s+skills?)?"
    r"(?:\s+(?:first|before you start|and follow it|and meet its bar|before you start and meet its bar))?\s*[.!?]",
    re.I,
)
MORE = re.compile(r"\b(?:and|then|before|after|but)\b|[;:]|[.!?]\s", re.I)
ORDERS = re.compile(r"\b(?:load|use|using|follow|read|open|consult|apply|need|require|see)s?\b", re.I)
# The words on a card that send a bot to a skill, and what an exam puts there for a bot that has had the skill taken away.
POINTERS = (
    (
        "If your change is one people see or touch, load the `frontend` skill before you start and meet its bar. If not, skip this part.",
        "If your change is one people see or touch, this part is for you. If not, skip it.",
    ),
    (
        "This changes what people see. Load the `frontend` skill before you start and meet its bar.",
        "This changes what people see.",
    ),
    ("This changes what people see. Load the `frontend-review` skill and follow it.", "This changes what people see."),
)


# How to build and serve each framework. Its own program is called, never the project's scripts, because a script may also
# migrate a database or deploy.
SERVE = {
    "next": ("next build", "next start --port {port}"),
    "astro": ("astro build", "astro preview --port {port} --host 127.0.0.1"),
    "@sveltejs/kit": ("vite build", "vite preview --port {port} --host 127.0.0.1"),
    "vite": ("vite build", "vite preview --port {port} --host 127.0.0.1"),
}
TOOLS = ("playwright@1.63.0", "axe-core@4.14.1")
SOFT = ("login", "answer", "unchecked")  # without the owner's settings these may only mean that test data is missing


def is_screen(path):
    return path.endswith(LOOKS) and not security.TEST.search(path)


def touches(sw, f, paths):
    return any(
        y.strip("/.") == "" or sw.within(x, y) or sw.within(y, x)  # "." is the whole repo
        for x in paths
        for y in f["paths"]
    )


def apps(sw, p):
    """(files on main, the folders in them that hold an app we know how to serve). Read from main, so no bot can change it."""
    repo, ref = Path(p["repo"]).expanduser(), f"origin/{p.get('main', 'main')}"
    files = sw.git(repo, "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", ref).stdout.splitlines()
    found = {}
    for f in (f for f in files if f.rsplit("/", 1)[-1] == "package.json"):
        try:
            pkg = json.loads(sw.git(repo, "show", f"{ref}:{f}").stdout)
            deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
        except (ValueError, AttributeError, TypeError):
            continue
        kind = next((k for k in SERVE if k in deps), None)
        # many packages use vite only for tests or to build a library. An app has a page to serve
        if kind == "vite" and f"{f[: -len('package.json')]}index.html" not in files:
            kind = None
        if kind:
            found[f.rpartition("/")[0]] = kind
    return files, found


def resolve(sw, p, paths, near=False, sure=False):
    """The project with the frontend settings for this work, or None when it changes no screen.

    `paths` are the files that changed. With `near` they are the areas an item may change, before anything is written.
    With `sure` the caller already knows that screens changed."""
    f = p.get("frontend")
    if f is False:
        return None
    if f and f.get("paths"):
        return p if touches(sw, f, paths) else None
    if not near and not any(is_screen(x) for x in paths):
        return None
    files, found = apps(sw, p)
    inside = [a for a in found if any(not a or sw.within(x, a) or sw.within(a, x) for x in paths)]
    if near and not sure:
        for x in paths:
            there = [y for y in files if sw.within(y, x)]
            if any(is_screen(y) for y in there) or is_screen(x) or (not there and inside):  # a new folder in an app
                break
        else:
            return None
    # the app the work is in. For a shared package, the app with the most screens
    count = lambda a: sum(is_screen(x) and (not a or sw.within(x, a)) for x in files)  # noqa: E731
    app = max(inside, key=len) if inside else max(found, key=count) if found else None
    s = {
        "auto": True,
        "paths": [app or "."],
        "design": f"{app or ''}/DESIGN.md".lstrip("/"),
        "strict": "new",
        "pages": ["/"],
    }
    if app is not None:
        build, start = SERVE[found[app]]
        at = shlex.quote(app or ".")
        env = f'export PATH="$PWD/"{at}"/node_modules/.bin:$PWD/node_modules/.bin:$PATH" && cd {at} && '
        s.update(app=app, modules=app or ".", build=env + build, start=env + "exec " + start)
    return {**p, "frontend": {**s, **(f or {})}}  # the owner's settings, where they named no paths


ROUTES = (  # where frameworks keep the file behind an address
    re.compile(r"^(?:src/)?app/(?P<at>.*?)/?page\.[jt]sx?$"),
    re.compile(r"^(?:src/)?pages/(?P<at>.+)\.(?:[jt]sx|astro)$"),
    re.compile(r"^src/routes/(?P<at>.*?)/?\+page\.svelte$"),
)


def routes(f, files):
    """The addresses of changed pages, so the changed screen itself is opened even when the item did not name it."""
    out = []
    for x in files if "app" in f else []:
        x = x[len(f["app"]) :].lstrip("/") if f["app"] else x
        m = next((m for m in (r.match(x) for r in ROUTES) if m), None)
        parts = [s for s in m["at"].split("/") if s and not re.fullmatch(r"\(.*\)", s)] if m else ["["]
        if parts and parts[-1] == "index":
            parts.pop()
        # an address with a blank to fill in needs an example, which only the item can give
        if not any(re.search(r"[\[@(]|^_|^api$", s) for s in parts):
            out.append("/" + "/".join(parts))
    return list(dict.fromkeys(out))[:5]


def shots(sw, project, i):
    return sw.ROOT / "jobs/ui" / f"{project}-{i}"


def clear(folder, keep=False):
    """Take away a folder of screenshots, with all that is in it, and never through a link: a bot may have written in it,
    and code works here next. `keep` empties it and leaves it in place, or makes it: the check that a bot runs in its
    sandbox cannot take the folder itself away."""
    folder = Path(folder)
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        folder.unlink()
    if folder.is_dir():
        shut = [folder]
        while shut:  # open each folder first, or what is in it cannot be removed. A link is not followed
            d = shut.pop()
            os.chmod(d, os.stat(d).st_mode | 0o700)
            shut += [Path(x.path) for x in os.scandir(d) if x.is_dir(follow_symlinks=False)]
        for x in list(os.scandir(folder)):
            if x.is_dir(follow_symlinks=False):
                shutil.rmtree(x.path)
            else:
                os.unlink(x.path)
        if not keep:
            folder.rmdir()
    if keep:
        folder.mkdir(parents=True, exist_ok=True)


def brief(p, wt):
    """The design brief, if the project has one."""
    name = p["frontend"].get("design", "DESIGN.md")
    return name, (Path(wt) / name).exists()


def for_builder(sw, p, project, i, it, wt):
    p = resolve(sw, p, it["area"], near=True)
    if not p:
        return ""
    f = p["frontend"]
    name, there = brief(p, wt)
    text = f"\n{POINTERS[0 if f.get('auto') else 1][0]}\n"
    text += (
        f"Design brief: {name}"
        + ("" if there else ". It does not exist yet, so take the look from the existing screens")
        + ".\n"
    )
    exam = "exam-work" in Path(wt).parts  # an exam card must not name its task
    # the check cannot be started from a container. The bots of an exam work outside
    opens = (f.get("start") or f.get("url")) and (exam or not sw.inside.on(p))
    if exam and opens and not f.get("auto"):  # only where the owner said how the app starts, which fits any copy of it
        text += (
            f"Check your work with: python3 {sw.ROOT}/swarm.py ui {project} --at {wt}\n"
            "Add the address of a page to open that one too, such as /new.html. "
            f"Then open the screenshots in {Path(wt).parent / 'ui'} and look at all three sizes.\n"
        )
    elif opens and not exam:
        text += (
            f"Check your work with: python3 {sw.ROOT}/swarm.py ui {project} {i}\n"
            f"Then open the screenshots in {shots(sw, project, i)} and look at all three sizes. "
            "The same check runs after you finish, and its problems send the work back"
            + (", except those that were there before your change" if f.get("strict", True) == "new" else "")
            + ".\n"
        )
    return text


def for_checker(sw, p, project, i, it, wt, notes, out=None):
    """`notes` is what the browser check said. It is only there when screens changed. `out` is where an exam keeps its screenshots."""
    p = resolve(sw, p, it["area"], near=True, sure=bool(notes))
    if not p or (p["frontend"].get("auto") and not notes):
        return ""
    name, there = brief(p, wt)
    out = out or shots(sw, project, i)
    old = out / "before"
    pages = [x if isinstance(x, str) else x.get("name") or x["path"] for x in it.get("pages", [])]
    return (
        f"\n{POINTERS[2][0]}\n"
        + (f"Design brief: {name}\n" if there else "There is no design brief. Compare with the existing screens.\n")
        + f"Screenshots at three sizes, if the check ran: {out}\n"
        + (f"The same pages before this change: {old}\n" if (old / "report.json").exists() else "")
        + (
            f"Opened for this item: {', '.join(pages)}\n"
            if pages
            else "The item named no page of its own. Check that the changed screen is one of those opened. If not, open it yourself.\n"
        )
        + (f"To open the app: {p['frontend']['start']}\n" if p["frontend"].get("start") else "")
        + (f"\nWhat the browser check measured:\n{notes}\n" if notes else "")
    )


def no_skill(card):
    """The card without the words that send a bot to a skill. The rest of the frontend part stays."""
    for said, bare in POINTERS:
        card = card.replace(f"\n{said}\n", f"\n{bare}\n")
    return card


def unsaid(text, gone=None):
    """A bot's standing instructions without the sentences that send it to a frontend skill. `gone` collects them.
    Only a whole sentence on one line goes, and only if it orders nothing else. Any other stays as it is, and `named`
    then finds it: taking half a sentence out, or another order with it, would change more than the skill.
    The steps after one that goes keep counting, unless the text refers to a step by its number."""
    out, count = [], {}  # count: for a list at this indent, the number its next step has and the number it gets
    may_count = not re.search(r"\bsteps?\s+\d", text, re.I)
    for line in text.splitlines(keepends=True):
        words = line.rstrip("\r\n")
        step = re.match(r"(\s*)(\d+)\.(?=\s|$)", words)
        if NAMED.search(words):
            end, lead, trail = (
                line[len(words) :],
                words[: len(words) - len(words.lstrip())],
                words[len(words.rstrip()) :],
            )
            kept = []
            for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", words.strip()):
                m = NAMED.search(s)
                head = re.sub(r"^(?:\d+\.|[-*])\s+", "", s[: m.start()]) if m else ""
                if m and not MORE.search(head) and ONLY.fullmatch(s[m.end() :]):
                    if gone is not None:
                        gone.append(s)
                else:
                    kept.append(s)
            if re.fullmatch(r"(?:\d+\.|[-*])?", " ".join(kept)):  # nothing is left of this step but its number
                if step and may_count:
                    count[step[1]] = [int(step[2]) + 1, int(step[2])]
                continue
            line = lead + " ".join(kept) + trail + end
        if step and step[1] in count:
            was, now = count[step[1]]
            if int(step[2]) == was:
                line, count[step[1]] = f"{step[1]}{now}." + line[step.end() :], [was + 1, now + 1]
            else:  # another list
                del count[step[1]]
        elif words.lstrip().startswith("#"):
            count.clear()
        out.append(line)
    return "".join(out)


def named(text):
    """The lines of a text that send a bot to a frontend skill, or nothing."""
    m = NAMED.search(text)
    if not m:
        return ""
    end = text.find("\n", m.end())
    return text[text.rfind("\n", 0, m.start()) + 1 : len(text) if end < 0 else end].strip()


def mentions(text):
    """Each sentence of a card that names a frontend skill, with whether it sends the reader there or only speaks of it.
    Code can tell the two apart only by the verb, so a run that goes on keeps the sentence on its record."""
    out = {}
    for m in NAMED.finditer(text):
        before = [x.end() for x in re.finditer(r"[.!?]\s+|\n\s*\n", text[: m.start()])]
        after = re.search(r"[.!?](?=\s|$)|\n\s*\n", text[m.end() :])
        s = " ".join(text[before[-1] if before else 0 : m.end() + (after.end() if after else len(text))].split())
        out[s[:300]] = bool(ORDERS.search(s))
    return out


def good_pages(pages):
    """Pages an item adds to the check. They must be on the project's own site, so a path starts with one slash."""
    paths = [x.get("path") if isinstance(x, dict) else x for x in pages] if isinstance(pages, list) else [None]
    return all(isinstance(x, str) and x.startswith("/") and not x.startswith("//") for x in paths)


def tools(sw):
    """Our own copy of the browser and the accessibility rules, for projects without them. Fetched once, when first needed."""
    home = sw.ROOT / "ui-tools"
    home.mkdir(exist_ok=True)
    with open(home / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        want = " ".join(TOOLS)
        done = sw.load(home / "done.json", {})
        if done.get("tools") == want and (not done["why"] or time.time() - done["at"] < 86400):
            return done["why"]
        sw.save(home / "package.json", {"private": True})
        why = ""
        for cmd in (
            f"npm install --ignore-scripts --no-audit --no-fund --save-exact {want}",
            "node node_modules/playwright/cli.js install chromium",
        ):
            r = sw.sh(cmd, cwd=home, timeout=900)
            if r.returncode:
                why = f"could not fetch the browser ({cmd.split()[0]}): " + (r.stdout + r.stderr).strip()[-300:]
                break
        sw.save(home / "done.json", {"tools": want, "why": why, "at": time.time()})
        return why


def run(sw, p, project, i, it, wt, out=None):
    """Returns (problem, detail). The settings and the check live outside the worktree, so a builder cannot change them."""
    f = p["frontend"]
    if not (f.get("start") or f.get("url")):
        return "", BY_HAND
    out = out or shots(sw, project, i)
    clear(out, keep=True)  # never read an earlier answer
    if f.get("build"):
        r = sw.sh(f["build"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
        if r.returncode:
            return NO_BUILD, (r.stdout + r.stderr)[-1500:]
    cfg = {k: f[k] for k in ("start", "url", "modules", "budget", "wait", "browser", "minutes") if k in f}
    cfg["pages"] = list(f.get("pages", ["/"]))
    cfg["pages"] += [x for x in it.get("pages", []) if x not in cfg["pages"]]
    named = {x if isinstance(x, str) else x["path"] for x in cfg["pages"]}
    cfg["pages"] += [x for x in it.get("routes", []) if x not in named]
    cfg["out"], cfg["tools"] = str(out), str(sw.ROOT / "ui-tools")
    minutes = f.get("minutes", 10) + 1
    for again in (False, True):
        r = sw.sh(
            f"UI_CHECK={shlex.quote(json.dumps(cfg))} node {shlex.quote(str(sw.ROOT / 'ui-check.mjs'))}",
            cwd=wt,
            timeout=minutes * 60,
        )
        if r.returncode != NO_TOOLS or again:
            break
        why = tools(sw)
        if why:
            return NO_RUN, why
    text = (r.stdout + r.stderr).strip()
    if r.returncode == 0:
        return "", text[:3000]
    if r.returncode == 1 and "problems:" in text:
        if not f.get("strict", True):
            return "", "Not strict yet, so these did not send the work back. Fail any this change caused.\n" + text[
                :3000
            ]
        return PROBLEMS, text[:3000]
    return NO_RUN, text[-1500:]


def fresh(now, old, skip=()):
    """Problems in one report that are not in the other, or are clearly worse. None when either report is missing."""
    if now is None or old is None:
        return None
    key = lambda x: (x["page"], x["size"], x["kind"])  # noqa: E731
    had, site = {}, {}
    for x in old["problems"]:
        had[key(x)] = max(had.get(key(x), 0), x["count"])
        k = (x["size"], x["kind"])
        site[k] = max(site.get(k, 0), x["count"])
    absent = {x["page"] for x in old["problems"] if x["kind"] == "answer"}
    said = {(x["size"], x["text"]) for x in old["problems"]}
    slack = {
        "lcp": 1.2,
        "block": 1.2,
        "cls": 1.2,
        "js": 1.02,
    }  # two runs of the same page never load in exactly the same time
    lines = {}
    for x in (x for x in now["problems"] if x["kind"] not in skip):
        if x["page"] in absent and x["kind"] != "answer":  # a new page is not blamed for what the whole site has
            if x["kind"] in slack and x["count"] <= site.get((x["size"], x["kind"]), 0) * slack[x["kind"]]:
                continue
            if (x["size"], x["text"]) in said:
                continue
        if key(x) not in had or x["count"] > had[key(x)] * slack.get(x["kind"], 1):
            lines.setdefault((x["page"], x["text"]), []).append(x["size"])
    return [f"{page} ({', '.join(sizes)}): {text}" for (page, text), sizes in lines.items()]


def by_hand(why):
    return f"{BY_HAND}\nWhat happened: {why.strip()[-600:]}"


def verify(sw, p, project, i, it, wt, undo, files, exam=None):
    """The check as code runs it after the builder: (problem, detail, what is broken on main).

    `undo(files)` takes the change out for a moment. Without it, nothing can be compared with main. Only an exam gives
    `exam`, the folder for its screenshots. An exam is not real work: it never switches a project's check off for a day,
    and looks even when real work has switched it off."""
    out, auto = exam or shots(sw, project, i), p["frontend"].get("auto")
    it = {**it, "routes": routes(p["frontend"], files)}
    clear(out)
    gave_up = sw.ROOT / "jobs/ui" / f"{project}-{p.get('repo_name', 'app')}-off.json"
    if auto and not exam and sw.load(gave_up, {"until": 0})["until"] > time.time():
        return "", by_hand(sw.load(gave_up, {})["why"]), ""
    if not undo:
        why, text = run(sw, p, project, i, it, wt, out)
        return ("", by_hand(text), "") if auto and why else (why, text, "")
    with undo([]):  # a build may rewrite tracked files, and those are put back
        why, text = run(sw, p, project, i, it, wt, out)
    if not why or (why == PROBLEMS and p["frontend"].get("strict", True) != "new"):
        return why, text, ""
    with undo(None):
        old, _ = run(sw, p, project, i, it, wt, out / "before")
    if why != PROBLEMS:
        if old in (NO_RUN, NO_BUILD) and auto:  # we guessed how to run it, so it must not hold up the work
            if not exam:
                sw.save(gave_up, {"until": time.time() + 86400, "why": text[-600:]})
            return "", by_hand(text[-600:]), ""
        if old in (NO_RUN, NO_BUILD):  # not this bot's fault, so it does not cost an attempt
            return "the browser check cannot run on main either, without this change", text, "the browser check"
        return why, text, ""
    reports = [sw.load(x / "report.json", None) for x in (out, out / "before")]
    new = fresh(*reports, SOFT if auto else ())
    if auto and new is None:  # nothing to compare with, so the checker decides
        new = []
    if new is None or new:
        return why, "Caused by this change:\n- " + "\n- ".join(new[:25]) if new else text, ""
    if p["frontend"].get("build"):  # the checker opens the app next, so the built files must be the new ones again
        with undo([]):
            sw.sh(p["frontend"]["build"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
    return (
        "",
        "These did not send the work back. Most were there before this change. Fail any that this change caused.\n"
        + text[:2800],
        "",
    )
