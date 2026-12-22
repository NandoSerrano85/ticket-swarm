"""Work people can see gets a higher bar: a skill for the builder, one for the checker, and a browser check run by code.

A project turns it on with "frontend" in harness.json. Without it, nothing here runs. See docs/frontend.md.
"""

import json
import shlex
from pathlib import Path

LOOKS = (".css", ".scss", ".less", ".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".astro")


def touches(sw, p, paths):
    """True when these files or areas are part of the project's interface."""
    f = p.get("frontend")
    return bool(f) and any(sw.within(x, y) or sw.within(y, x) for x in paths for y in f["paths"])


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
        f"\nThis changes what people see. Read {sw.ROOT}/skills/frontend/SKILL.md before you start and meet its bar.\n"
        + f"Design brief: {name}"
        + ("" if there else ". It does not exist yet, so take the look from the existing screens")
        + ".\n"
    )
    exam = "exam-work" in Path(wt).parts  # an exam card must not name its task
    if not exam and (p["frontend"].get("start") or p["frontend"].get("url")):
        text += (
            f"Check your work with: python3 {sw.ROOT}/swarm.py ui {project} {i}\n"
            f"Then open the screenshots in {shots(sw, project, i)} and look at all three sizes. "
            "The same check runs after you finish, and its problems send the work back.\n"
        )
    return text


def for_checker(sw, p, project, i, it, wt, notes):
    if not touches(sw, p, it["area"]):
        return ""
    name, there = brief(p, wt)
    return (
        f"\nThis changes what people see. Read {sw.ROOT}/skills/frontend-review/SKILL.md and follow it.\n"
        + (f"Design brief: {name}\n" if there else "There is no design brief. Compare with the existing screens.\n")
        + f"Screenshots at three sizes, if the check ran: {shots(sw, project, i)}\n"
        + (f"To open the app: {p['frontend']['start']}\n" if p["frontend"].get("start") else "")
        + (f"\nWhat the browser check measured:\n{notes}\n" if notes else "")
    )


def good_pages(pages):
    """Pages an item adds to the check. They must be on the project's own site, so a path starts with one slash."""
    paths = [x.get("path") if isinstance(x, dict) else x for x in pages] if isinstance(pages, list) else [None]
    return all(isinstance(x, str) and x.startswith("/") and not x.startswith("//") for x in paths)


def run(sw, p, project, i, it, wt):
    """Returns (problem, detail). The settings and the check live outside the worktree, so a builder cannot change them."""
    f = p["frontend"]
    if not (f.get("start") or f.get("url")):
        return "", "No browser check is set up for this project. Test all three sizes by hand."
    if f.get("build"):
        r = sw.sh(f["build"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
        if r.returncode:
            return "the interface does not build", (r.stdout + r.stderr)[-1500:]
    cfg = {k: f[k] for k in ("start", "url", "modules", "budget", "wait", "browser", "minutes") if k in f}
    cfg["pages"] = f.get("pages", ["/"]) + it.get("pages", [])
    cfg["out"] = str(shots(sw, project, i))
    minutes = f.get("minutes", 10) + 1
    r = sw.sh(
        f"UI_CHECK={shlex.quote(json.dumps(cfg))} node {shlex.quote(str(sw.ROOT / 'ui-check.mjs'))}",
        cwd=wt,
        timeout=minutes * 60,
    )
    text = (r.stdout + r.stderr).strip()
    if r.returncode == 0:
        return "", text[-3000:]
    if r.returncode == 1 and "problems:" in text:
        if not f.get("strict", True):
            return "", "Not strict yet, so these did not send the work back. Fail any this change caused.\n" + text[
                :3000
            ]
        return "the interface check found problems", text[:3000]
    return "the interface check could not run", text[-1500:]
