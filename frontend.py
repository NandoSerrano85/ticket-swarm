"""Work people can see gets a higher bar: a skill for the builder, one for the checker, and a browser check run by code.

A project turns it on with "frontend" in harness.json. Without it, nothing here runs. See docs/frontend.md.
"""

import json
import shlex
import shutil
import sys
from pathlib import Path

LOOKS = (".css", ".scss", ".less", ".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".astro")
PROBLEMS, NO_BUILD, NO_RUN = (
    "the interface check found problems",
    "the interface does not build",
    "the interface check could not run",
)


def touches(sw, p, paths):
    """True when these files or areas are part of the project's interface."""
    f = p.get("frontend")
    return bool(f) and any(
        y.strip("/.") == "" or sw.within(x, y) or sw.within(y, x)  # "." is the whole repo
        for x in paths
        for y in f["paths"]
    )


def shots(sw, project, i):
    return sw.ROOT / "jobs/ui" / f"{project}-{i}"


def brief(p, wt):
    """The design brief, if the project has one."""
    name = p["frontend"].get("design", "DESIGN.md")
    return name, (Path(wt) / name).exists()


def for_builder(sw, p, project, i, it, wt):
    if not touches(sw, p, it["area"]):
        return ""
    name, there = brief(p, wt)
    text = (
        "\nThis changes what people see. Load the `frontend` skill before you start and meet its bar.\n"
        + f"Design brief: {name}"
        + ("" if there else ". It does not exist yet, so take the look from the existing screens")
        + ".\n"
    )
    exam = "exam-work" in Path(wt).parts  # an exam card must not name its task
    if not exam and (p["frontend"].get("start") or p["frontend"].get("url")):
        text += (
            f"Check your work with: python3 {sw.ROOT}/swarm.py ui {project} {i}\n"
            f"Then open the screenshots in {shots(sw, project, i)} and look at all three sizes. "
            "The same check runs after you finish, and its problems send the work back"
            + (
                ", except those that were there before your change"
                if p["frontend"].get("strict", True) == "new"
                else ""
            )
            + ".\n"
        )
    return text


def for_checker(sw, p, project, i, it, wt, notes):
    if not touches(sw, p, it["area"]):
        return ""
    name, there = brief(p, wt)
    old = shots(sw, project, i) / "before"
    pages = [x if isinstance(x, str) else x.get("name") or x["path"] for x in it.get("pages", [])]
    return (
        "\nThis changes what people see. Load the `frontend-review` skill and follow it.\n"
        + (f"Design brief: {name}\n" if there else "There is no design brief. Compare with the existing screens.\n")
        + f"Screenshots at three sizes, if the check ran: {shots(sw, project, i)}\n"
        + (f"The same pages before this change: {old}\n" if (old / "report.json").exists() else "")
        + (
            f"Opened for this item: {', '.join(pages)}\n"
            if pages
            else "The item named no page of its own. Check that the changed screen is one of those opened. If not, open it yourself.\n"
        )
        + (f"To open the app: {p['frontend']['start']}\n" if p["frontend"].get("start") else "")
        + (f"\nWhat the browser check measured:\n{notes}\n" if notes else "")
    )


def good_pages(pages):
    """Pages an item adds to the check. They must be on the project's own site, so a path starts with one slash."""
    paths = [x.get("path") if isinstance(x, dict) else x for x in pages] if isinstance(pages, list) else [None]
    return all(isinstance(x, str) and x.startswith("/") and not x.startswith("//") for x in paths)


def run(sw, p, project, i, it, wt, out=None):
    """Returns (problem, detail). The settings and the check live outside the worktree, so a builder cannot change them."""
    f = p["frontend"]
    if not (f.get("start") or f.get("url")):
        return "", "No browser check is set up for this project. Test all three sizes by hand."
    out = out or shots(sw, project, i)
    (out / "report.json").unlink(missing_ok=True)  # never read an earlier answer
    if f.get("build"):
        r = sw.sh(f["build"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
        if r.returncode:
            return NO_BUILD, (r.stdout + r.stderr)[-1500:]
    cfg = {k: f[k] for k in ("start", "url", "modules", "budget", "wait", "browser", "minutes") if k in f}
    cfg["pages"] = f.get("pages", ["/"]) + [x for x in it.get("pages", []) if x not in f.get("pages", ["/"])]
    cfg["out"] = str(out)
    minutes = f.get("minutes", 10) + 1
    r = sw.sh(
        f"UI_CHECK={shlex.quote(json.dumps(cfg))} node {shlex.quote(str(sw.ROOT / 'ui-check.mjs'))}",
        cwd=wt,
        timeout=minutes * 60,
    )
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


def fresh(now, old):
    """Problems in one report that are not in the other, or are clearly worse. None when either report is missing."""
    if now is None or old is None:
        return None
    key = lambda x: (x["page"], x["size"], x["kind"])  # noqa: E731
    had = {}
    for x in old["problems"]:
        had[key(x)] = max(had.get(key(x), 0), x["count"])
    slack = {
        "lcp": 1.2,
        "block": 1.2,
        "cls": 1.2,
        "js": 1.02,
    }  # two runs of the same page never load in exactly the same time
    lines = {}
    for x in now["problems"]:
        if key(x) not in had or x["count"] > had[key(x)] * slack.get(x["kind"], 1):
            lines.setdefault((x["page"], x["text"]), []).append(x["size"])
    return [f"{page} ({', '.join(sizes)}): {text}" for (page, text), sizes in lines.items()]


def verify(sw, p, project, i, it, wt, undo):
    """The check as code runs it after the builder: (problem, detail, what is broken on main).

    `undo(files)` takes the change out for a moment. Without it, nothing can be compared with main."""
    out = shots(sw, project, i)
    shutil.rmtree(out / "before", ignore_errors=True)
    if not undo:
        return (*run(sw, p, project, i, it, wt), "")
    with undo([]):  # a build may rewrite tracked files, and those are put back
        why, text = run(sw, p, project, i, it, wt)
    if not why or (why == PROBLEMS and p["frontend"].get("strict", True) != "new"):
        return why, text, ""
    with undo(None):
        old, _ = run(sw, p, project, i, it, wt, out / "before")
    if why != PROBLEMS:
        if old in (NO_RUN, NO_BUILD):  # not this bot's fault, so it does not cost an attempt
            return "the browser check cannot run on main either, without this change", text, "the browser check"
        return why, text, ""
    new = fresh(sw.load(out / "report.json", None), sw.load(out / "before/report.json", None))
    if new is None or new:
        return why, "Caused by this change:\n- " + "\n- ".join(new[:25]) if new else text, ""
    if p["frontend"].get("build"):  # the checker opens the app next, so the built files must be the new ones again
        with undo([]):
            sw.sh(p["frontend"]["build"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
    return "", "These problems were there before this change, so they did not send it back.\n" + text[:2800], ""


# ---------- setting it up ----------
def suggest(sw, repo, main="main"):
    """Settings read from the repo's own files: (frontend, setup command, what to install), or None if it has no screens."""
    ref = f"origin/{main}"
    files = sw.git(repo, "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", ref).stdout.splitlines()
    best = None
    for f in (f for f in files if f.rsplit("/", 1)[-1] == "package.json"):
        folder = f.rpartition("/")[0]
        try:
            pkg = json.loads(sw.git(repo, "show", f"{ref}:{f}").stdout)
            scripts, deps = pkg.get("scripts", {}), {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        except (ValueError, AttributeError, TypeError):
            continue
        serve = next((x for x in ("vite", "astro") if x in deps), "") if "preview" in scripts else ""
        if not serve and "start" not in scripts:
            continue
        screens = sum(x.endswith(LOOKS) and (not folder or sw.within(x, folder)) for x in files)
        # the deepest folder wins a tie, so a monorepo's root is not picked over the app inside it
        if screens and (best is None or (screens, len(folder)) > best[0]):
            best = (screens, len(folder)), folder, scripts, deps, serve
    if not best:
        return None
    _, folder, scripts, deps, serve = best
    has = lambda name: name in files or f"{folder}/{name}" in files  # noqa: E731
    at = shlex.quote(folder)
    tool = "pnpm" if has("pnpm-lock.yaml") else "yarn" if has("yarn.lock") else "npm"
    flag = {"pnpm": f" -C {at}", "yarn": f" --cwd {at}", "npm": f" --prefix {at}"}[tool] if folder else ""
    dash = " --" if tool == "npm" else ""
    if serve:
        start = f"{tool}{flag} run preview{dash} --port {{port}} --host 127.0.0.1"
    else:  # most servers read PORT, which the check sets
        start = f"{tool}{flag} run start" + (f"{dash} --port {{port}}" if "next" in deps else "")
    # an app at the root shares it with other files, so name the folders that hold screens
    top = sorted({x.split("/")[0] for x in files if x.endswith(LOOKS)})
    settings = {
        "paths": [folder] if folder else top,
        "design": f"{folder}/DESIGN.md".lstrip("/"),
        "modules": folder or ".",
    }
    if "build" in scripts:
        settings["build"] = f"{tool}{flag} run build"
    settings.update(start=start, pages=["/"], strict="new")
    own = f"{folder}/package-lock.json" in files
    setup = {
        "pnpm": "pnpm install --frozen-lockfile",
        "yarn": "yarn install --frozen-lockfile",
        "npm": f"npm{flag if own else ''} ci",
    }[tool]
    need = [x for x in ("playwright", "axe-core") if x not in deps]
    add = {"pnpm": "add -D", "yarn": "add -D", "npm": "install -D"}[tool]
    return settings, setup, f"{tool}{flag} {add} {' '.join(need)}" if need else ""


def trial(sw, project, setup):
    """Run the check on main in a fresh checkout, the way bots will. Returns settings to save, by repo name."""
    whole, keep = json.loads((sw.home(project) / "harness.json").read_text()), {}
    tried = False
    for name in whole.get("repos") or [""]:
        p = sw.at(whole, {"repo": name})
        head = f"{name}: " if name else ""
        if not p.get("frontend"):
            found = suggest(sw, Path(p["repo"]).expanduser(), p.get("main", "main")) if setup else None
            if not found:
                print(
                    head
                    + ("no app with screens found." if setup else "no `frontend` settings. Add --setup to find them.")
                )
                continue
            keep[name] = {"frontend": found[0], **({} if p.get("setup") else {"setup": found[1]})}
            p = {**p, **keep[name]}
            print(f"{head}found these settings:\n{json.dumps(keep[name], indent=2)}")
            if found[2]:
                sys.exit(
                    f"{head}the app needs two packages first. In your own copy, run this, commit and push it, then try again:\n"
                    f"  {found[2]}\n  npx playwright install chromium\nNothing was saved."
                )
        tried = True
        repo = Path(p["repo"]).expanduser()
        wt = repo / ".worktrees" / "swarm-ui-try"
        print(f"{head}trying it on a fresh checkout of main. This can take a few minutes.", flush=True)
        try:
            sw.git(repo, "worktree", "remove", "--force", str(wt))
            sw.git(repo, "fetch", "origin", "-q")
            r = sw.git(repo, "worktree", "add", "--detach", str(wt), f"origin/{p.get('main', 'main')}")
            if r.returncode:
                sys.exit(f"{head}could not make a checkout: {r.stderr.strip()[-200:]}")
            if p.get("setup"):
                r = sw.sh(p["setup"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
                if r.returncode:
                    sys.exit(f"{head}`{p['setup']}` failed. Nothing was saved.\n{(r.stdout + r.stderr)[-1500:]}")
            why, text = run(sw, p, project, f"{name or 'main'}-try", {}, wt)
        finally:
            sw.git(repo, "worktree", "remove", "--force", str(wt))
        print(text)
        if why in (NO_RUN, NO_BUILD):
            sys.exit(f"\n{head}{why}. Nothing was saved.")
        print(f"\n{head}the check works.")
        if why:
            print(
                "The problems above are on main already. "
                + (
                    "They will not send new work back."
                    if p["frontend"].get("strict") == "new"
                    else 'They will send back every change to a screen. Set `"strict": "new"` to reject only new ones.'
                )
            )
    if not tried:
        sys.exit(1)
    return keep
