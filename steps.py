"""The slow steps of one item: check the change, publish it, merge it. Each runs as its own process, so the scheduler never waits."""

import json
import re
import time

import frontend
import security


def check_change(sw, p, it, wt):
    """Path checks: judge the diff itself, never the builder's own account of it."""
    base = f"origin/{p.get('main', 'main')}"
    if sw.git(wt, "status", "--porcelain").stdout.strip():
        return "uncommitted files were left in the worktree", []
    rows = [
        ln.split("\t")
        for ln in sw.git(wt, "diff", "--name-status", "--no-renames", f"{base}...HEAD").stdout.splitlines()
    ]
    files = [r[-1] for r in rows]
    if not files:
        return "no committed change", files
    outside = [f for f in files if not any(sw.within(f, a) for a in it["area"] + p.get("also_allowed", []))]
    if outside:
        return "changed files outside the item's area: " + ", ".join(outside[:5]), files
    gone = [r[-1] for r in rows if r[0] == "D" and re.search(r"test|spec", r[-1], re.I)]
    if gone:
        return "deleted tests: " + ", ".join(gone[:5]), files
    locked = [f for f in files if any(sw.within(f, a) for a in p.get("protected", []))]
    if locked:
        return "changed protected files: " + ", ".join(locked[:5]), files
    return "", files


def do_verify(sw, project, i):
    it, out = sw.items(project)[i], sw.ROOT / "jobs" / f"{project}-{i}-verify.json"
    p = sw.at(sw.projects()[project], it)
    wt, _ = sw.worktree(p, i)
    sha, t0 = sw.git(wt, "rev-parse", "HEAD").stdout.strip(), time.time()
    why, files = check_change(sw, p, it, wt)
    tail, notes = "", []
    if files:  # before any of the new code runs
        base = f"origin/{p.get('main', 'main')}"
        stop, notes = security.scan(
            sw.git(wt, "log", "-p", "--no-color", "--no-ext-diff", f"{base}..HEAD").stdout,
            sw.git(wt, "diff", "--no-color", "--no-ext-diff", f"{base}...HEAD").stdout,
            files,
        )
        if stop:
            why, tail = "security: " + "; ".join(stop[:5]), ""
    if not why:
        r = sw.sh(it["proof"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
        tail = (r.stdout + r.stderr)[-1500:]
        if r.returncode:
            why = f"proof failed (exit {r.returncode})"
        for c in [] if why else p.get("checks", []):  # this project's own checks
            r = sw.sh(c, cwd=wt, timeout=sw.PROOF_TIMEOUT)
            if r.returncode:
                why, tail = f"project check failed: {c} (exit {r.returncode})", (r.stdout + r.stderr)[-1500:]
                break
    ui, seen = frontend.touches(sw, p, files), ""
    if not why and ui:
        why, seen = frontend.run(sw, p, project, i, it, wt)
        tail = seen if why else tail
    if not why and p.get("dependency_check") and any(security.DEPS.search(f) for f in files):
        r = sw.sh(p["dependency_check"], cwd=wt, timeout=300)
        if r.returncode:  # may be an old problem on main, so the checker decides
            notes.append("the dependency audit reported problems:\n" + (r.stdout + r.stderr)[-800:])
    risky = bool(notes) or it["size"] == "M" or any(sw.within(f, a) for f in files for a in p.get("risky", []))
    sw.save(
        out,
        {
            "ok": not why,
            "why": why,
            "tail": security.redact(tail),
            "sha": sha,
            "risky": risky or ui or bool(p.get("auto")),
            "twice": risky,
            "ui": security.redact(seen),
            "security": [security.redact(n) for n in notes],
            "secs": round(time.time() - t0),
        },
    )


def do_publish(sw, project, i):
    it, out = sw.items(project)[i], sw.ROOT / "jobs" / f"{project}-{i}-publish.json"
    p = sw.at(sw.projects()[project], it)
    wt, branch = sw.worktree(p, i)
    checked = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-verify.json", {}).get("sha")
    if sw.git(wt, "rev-parse", "HEAD").stdout.strip() != checked or sw.git(wt, "status", "--porcelain").stdout.strip():
        return sw.save(out, {"ok": False, "why": "the code changed after it was checked", "tail": ""})
    sw.git(wt, "fetch", "origin", "-q")
    before = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    m = sw.git(wt, "merge", f"origin/{p.get('main', 'main')}", "--no-edit")
    if m.returncode:
        sw.git(wt, "merge", "--abort")
        return sw.save(
            out,
            {
                "ok": False,
                "why": "conflicts with main",
                "tail": m.stdout[-1000:]
                + f"\nIn the worktree, run `git merge origin/{p.get('main', 'main')}`, keep what both sides meant, and commit.",
            },
        )
    r = sw.sh(it["proof"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
    if r.returncode:
        return sw.save(
            out,
            {
                "ok": False,
                "why": "proof fails after merging main",
                "tail": security.redact((r.stdout + r.stderr)[-1500:]),
            },
        )
    head = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    for c in p.get("checks", []) if p.get("auto") and head != before else []:  # main moved, so check the combined code
        r = sw.sh(c, cwd=wt, timeout=sw.PROOF_TIMEOUT)
        if r.returncode:
            return sw.save(
                out,
                {
                    "ok": False,
                    "why": f"after merging main, a project check failed: {c}",
                    "tail": security.redact((r.stdout + r.stderr)[-1500:]),
                },
            )
    # the repo's own pre-push gate runs here and is never skipped
    r = sw.sh(["git", "push", "-u", "origin", branch], cwd=wt, timeout=sw.PUBLISH_TIMEOUT)
    if r.returncode:
        return sw.save(
            out,
            {
                "ok": False,
                "why": "push or pre-push gate failed",
                "tail": security.redact((r.stdout + r.stderr)[-1500:]),
            },
        )
    if p.get("local"):  # a repo with no GitHub: the pushed branch is all there is
        return sw.save(out, {"ok": True, "why": "", "tail": "", "url": f"branch {branch}", "sha": head})
    body = f"{it['goal']}\n\nProof run on the exact commit:\n\n```\n{it['proof']}\n```\n"
    if re.fullmatch(r"\d+", str(it.get("issue", ""))):
        body += f"\n{'Part of' if p.get('auto') else 'Closes'} #{it['issue']}\n"
    r = sw.sh(
        [
            "gh",
            "pr",
            "create",
            "--base",
            p.get("main", "main"),
            "--head",
            branch,
            "--title",
            f"{i}: {it['goal']}"[:100],
            "--body",
            body,
        ],
        cwd=wt,
    )
    if r.returncode and "already exists" in r.stdout + r.stderr:
        r = sw.sh(["gh", "pr", "view", branch, "--json", "url"], cwd=wt)
    url = re.search(r"https://[^\s\"]+/pull/\d+", r.stdout + r.stderr)
    sw.save(
        out,
        {
            "ok": bool(url),
            "why": "" if url else "could not open the pull request",
            "tail": "" if url else r.stderr[-800:],
            "url": url.group(0) if url else "",
            "sha": head,
        },
    )


def do_merge(sw, project, i):
    """Merge exactly the commit that passed. Never overrides a rule the repo sets."""
    p, out = sw.at(sw.projects()[project], sw.items(project)[i]), sw.ROOT / "jobs" / f"{project}-{i}-merge.json"
    wt, branch = sw.worktree(p, i)
    pub = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-publish.json", {})
    main, sha, url = f"origin/{p.get('main', 'main')}", pub["sha"], pub["url"]
    no = lambda why, tail="", **k: sw.save(out, {"ok": False, "why": why, "tail": security.redact(tail)[-1500:], **k})  # noqa: E731
    if p.get("local"):
        r = sw.git(
            wt, "push", "-q", "origin", f"{sha}:refs/heads/{p.get('main', 'main')}"
        )  # refused unless it moves main straight forward
        if r.returncode:
            return no("main moved", r.stderr, stale=True)
        sw.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=p["repo"], timeout=300)
        sw.sh(["git", "branch", "-D", branch], cwd=p["repo"])
        return sw.save(out, {"ok": True, "url": sha[:10], "broken": ""})
    time.sleep(p.get("ci_grace", 30))  # GitHub needs a moment to list its checks
    until = time.time() + 45 * 60
    while True:
        r = sw.sh(
            ["gh", "pr", "view", url, "--json", "state,headRefOid,reviewDecision,statusCheckRollup"], cwd=p["repo"]
        )
        if r.returncode:
            return no("GitHub did not answer", r.stderr, infra=True)
        v = json.loads(r.stdout)
        if v["state"] == "MERGED":
            break
        if v["state"] == "CLOSED":
            return no("its pull request was closed by someone", closed=True)
        if v["headRefOid"] != sha:
            return no("someone else pushed to its pull request", closed=True)
        if v.get("reviewDecision") in ("REVIEW_REQUIRED", "CHANGES_REQUESTED"):
            return no("GitHub requires a person's review on this repo", person=True)
        checks = v.get("statusCheckRollup") or []
        failed = [
            c
            for c in checks
            if (c.get("conclusion") or c.get("state") or "")
            in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE")
        ]
        if failed:
            names = ", ".join(c.get("name") or c.get("context") or "?" for c in failed)
            return no(f"checks failed on GitHub: {names}", "Read them with: gh pr checks " + url)
        waiting = [
            c
            for c in checks
            if c.get("status", "COMPLETED") != "COMPLETED" or c.get("state") in ("PENDING", "EXPECTED")
        ]
        if waiting:
            if time.time() > until:
                return no("GitHub's checks did not finish in 45 minutes", infra=True)
            time.sleep(30)
            continue
        if sw.git(wt, "fetch", "origin", "-q").returncode:
            return no("could not fetch main", infra=True)
        if sw.git(wt, "merge-base", "--is-ancestor", main, sha).returncode:
            return no("main moved", stale=True)
        for how in dict.fromkeys([p.get("merge", "squash"), "merge", "rebase"]):
            r = sw.sh(["gh", "pr", "merge", url, "--" + how, "--match-head-commit", sha], cwd=p["repo"])
            if not (
                r.returncode
                and re.search(r"(merge commits|squash merges|rebase merges|merge method).*not allowed", r.stderr, re.I)
            ):
                break
        if r.returncode:
            person = re.search(r"review|protected|not authorized|permission|policy", r.stderr, re.I)
            return no(
                "GitHub refused the merge: " + security.redact(r.stderr.strip())[-200:],
                r.stderr,
                person=bool(person),
                infra=not person,
            )
        break
    sw.git(wt, "fetch", "origin", "-q")
    same = sw.git(wt, "rev-parse", f"{main}^{{tree}}").stdout == sw.git(wt, "rev-parse", f"{sha}^{{tree}}").stdout
    broken = ""
    if not same:  # something else landed at the same moment, so nobody has tested this combination
        sw.git(wt, "checkout", "-q", "--detach", main)
        for c in [sw.items(project)[i]["proof"], *p.get("checks", [])]:
            r = sw.sh(c, cwd=wt, timeout=sw.PROOF_TIMEOUT)
            if r.returncode:
                broken = security.redact(f"`{c}` fails on main after merging {i}:\n{(r.stdout + r.stderr)[-1500:]}")
                break
    repo = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/", url)
    if repo:  # through the API, because pushing a delete would run the whole pre-push gate
        sw.sh(["gh", "api", "-X", "DELETE", f"repos/{repo.group(1)}/git/refs/heads/{branch}"], cwd=p["repo"])
    if not broken:
        sw.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=p["repo"], timeout=300)
        sw.sh(["git", "branch", "-D", branch], cwd=p["repo"])
    sw.save(out, {"ok": True, "url": url, "broken": broken})
