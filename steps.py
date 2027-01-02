"""The slow steps of one item: check the change, publish it, merge it. Each runs as its own process, so the scheduler never waits."""

import contextlib
import json
import re
import time
from pathlib import Path

import cleanup
import container
import faults
import frontend
import inside
import security


def check_change(sw, p, it, wt):
    """Path checks: judge the diff itself, never the builder's own account of it."""
    base = f"origin/{p.get('main', 'main')}"
    hidden = shallowed(sw, wt, base)
    if hidden:
        return hidden, []
    if sw.git(wt, "status", "--porcelain").stdout.strip():
        return "uncommitted files were left in the worktree", []
    rows = [
        ln.split("\t")
        for ln in sw.git(
            wt, "-c", "core.quotePath=false", "diff", "--name-status", "--no-renames", f"{base}...HEAD"
        ).stdout.splitlines()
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


def shallowed(sw, wt, base):
    """Why the history of the change cannot be read whole, or nothing. git takes a commit that the `shallow` file names
    to have no parents, so what was done before it does not show. A clone that is shallow names only commits of the
    remote there."""
    try:
        f = Path(wt, sw.git(wt, "rev-parse", "--git-path", "shallow").stdout.strip())
        named = set(f.read_text(errors="replace").split()) if f.is_file() else set()
    except OSError:
        named = set()
    if not named:
        return ""
    hit = sorted(named & set(sw.git(wt, "rev-list", f"{base}..HEAD").stdout.split()))
    if not hit:
        return ""
    return (
        f"git's `shallow` file in the repo names a commit of this change ({hit[0][:10]}), which hides the work before it. "
        f"Take that line out of {f}"
    )


def shorten(text, n=3000):
    """What a bot needs from a long log: the lines that name an error, then the end."""
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    if len(text) <= n:
        return text
    end = text[-n // 2 :]
    named = [
        ln[:300] for ln in text[: -n // 2].splitlines() if re.search(r"error|fail|assert|panic|exception", ln, re.I)
    ]
    return "\n".join(dict.fromkeys(named))[: n // 2] + "\n...\n" + end


BAD = re.compile(
    r"error|fail|assert|panic|exception|fatal|killed|timed out|timeout|segmentation fault|out of memory"
    r"|not found|\beconn\w+|\benoent\b|\beacces\b|\bexit(ed with)? (code|status) [1-9]|^\s*not ok\b",
    re.I,
)
FINE = re.compile(  # a test that passed or its name, a count of zero, a path, and a way to fail that somebody chose
    r"^\s*(✓|✔|√|ok\b|PASS\b|# Subtest:).*|^.*\.\.\. ok$|\btest_\w+|\b(0|no) (errors?|fail\w*|assert\w*|exceptions?)|\b(errors?|fail\w*)[:=] ?0\b"
    r"|\S*/\S*|\bfail-(open|closed|safe|fast)\b",
    re.I,
)


def names_error(line):
    """A search for words, so it can be wrong. It only chooses what the owner reads first and decides nothing."""
    return bool(BAD.search(FINE.sub("", line)))


def excerpt(why, n=600):
    """What is kept of a reason that ends with the output of a command: its first line, then all from the first line
    that names an error. A line of three dots says that lines between them were left out."""
    first, *rest = [x for x in re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", why).splitlines() if x.strip()] or [""]
    at = next((k for k, x in enumerate(rest) if names_error(x)), None)
    if at is None:
        return why[:n]
    return "\n".join([first[: n // 2], *(["..."] if at else []), *rest[at:]])[:n]


def needs(sw, r):
    """What this machine was missing, when that is why a command failed. Else nothing."""
    return "docker" if sw.docker_off(r.stdout + r.stderr) else ""


def marker(wt):
    return wt.with_name(wt.name + ".undone")


def restore(sw, wt):
    """Put the folder and the bot's commit back if a check or a gate was killed while it had changed them. It raises
    rather than leave the branch at another commit, where a bot would go on from and a later reset would take its work."""
    sw.runners.put_back(sw, wt)
    if marker(wt).exists():
        to = marker(wt).read_text().strip()
        failed = sw.git(wt, "reset", "-q", "--hard", to).returncode
        if failed and sw.git(wt, "rev-parse", "HEAD").stdout.strip() != to:  # only `at_fork` moves the branch
            raise RuntimeError(
                f"git cannot put the branch in {wt} back on its commit. Delete the lock file that git names, if there "
                f"is one, and run `git -C {wt} reset --hard {to}`"
            )
        marker(wt).unlink()


@contextlib.contextmanager
def undone(sw, wt, base, files):
    """The worktree with these files as they were on main. It keeps installed packages, and is put back exactly after."""
    new = lambda: set(sw.git(wt, "ls-files", "-o", "--exclude-standard", "-z").stdout.split("\0")) - {""}  # noqa: E731
    before = new()
    marker(wt).write_text(sw.git(wt, "rev-parse", "HEAD").stdout)
    try:
        for f in files:
            if sw.git(wt, "cat-file", "-e", f"{base}:{f}").returncode:
                r = sw.git(wt, "rm", "-q", "-f", "--ignore-unmatch", "--", f)
            else:
                r = sw.git(wt, "checkout", "-q", base, "--", f)
            if r.returncode:
                raise RuntimeError(f"could not take out {f}: {r.stderr.strip()[-200:]}")
        yield
    finally:
        restore(sw, wt)
        for f in new() - before:  # only what the check itself just left behind
            if not f.endswith("/"):  # a nested repo is listed as a folder; leave it to fail the clean check
                (wt / f).unlink(missing_ok=True)


@contextlib.contextmanager
def at_fork(sw, wt, base):
    """The branch itself at `base`, for a second run of a push gate. `restore` puts it back, also after a crash."""
    marker(wt).write_text(sw.git(wt, "rev-parse", "HEAD").stdout)
    try:
        if sw.git(wt, "reset", "-q", "--hard", base).returncode:
            raise RuntimeError("git cannot take the branch back for a second run")
        yield
    finally:
        restore(sw, wt)


def probe(sw, p, cmd, wt, timeout=None, at=None):
    # no bytecode is kept, so nothing compiled from the old code can be picked up later
    return container.run(sw, p, "export PYTHONDONTWRITEBYTECODE=1\n" + cmd, wt, timeout or sw.PROOF_TIMEOUT, at)


def tests_the_change(sw, p, it, wt, base, files, diff):
    """Return (problem, hint). A proof that also passes without the change proves nothing."""
    tests = [f for f in files if security.TEST.search(f)]
    code = [f for f in files if f not in tests]
    if it.get("refactor"):
        return "", "planned as a refactor, so the proof also passes on the old code. Check that behaviour is unchanged"
    if not code:
        return "", ""
    if tests and all(f.endswith((".md", ".mdx")) for f in code):  # nothing to take out that a test could miss
        return "", "only tests and documents changed. Check that the new tests would catch a real fault"
    if not tests or any(re.search(r"#\[(cfg\()?test", ln) for _, ln in security.added(diff)):
        return "", "code could not tell whether a test covers this change. Check that one would fail without it"
    with undone(sw, wt, base, code):
        r = probe(sw, p, it["proof"], wt)
    if r.returncode:
        return "", ""
    return (
        "the proof also passes without your change, so it does not test it. Add or fix a test, run by the proof, that "
        "fails on the old code and passes on yours"
    ), ""


def setup(sw, p, wt):
    """The project's own command that makes a fresh checkout ready, such as installing packages."""
    r = sw.sh(p["setup"], cwd=wt, timeout=sw.PROOF_TIMEOUT)
    return "" if r.returncode == 0 else f"setup failed (exit {r.returncode}): " + shorten(r.stdout + r.stderr, 1000)


def contained(kind):
    """A step that a container could not do ends here. Nobody is blamed, and it is tried again."""

    def around(step):
        def run(sw, project, i):
            try:
                return step(sw, project, i)
            except container.Stopped as x:
                wt, _ = sw.worktree(sw.at(sw.projects()[project], sw.items(project)[i]), i)
                more = {"sha": sw.git(wt, "rev-parse", "HEAD").stdout.strip()} if kind == "verify" else {}
                r = {
                    "ok": False,
                    "why": str(x),
                    "tail": "",
                    "waits": x.waits,
                    "midway": x.midway,
                    "infra": True,
                    "keep": True,
                    **({"unpushed": True} if kind == "merge" else {}),  # only its push can end here
                    **more,
                }
                return sw.save(sw.ROOT / "jobs" / f"{project}-{i}-{kind}.json", r)

        return run

    return around


def box_setup(sw, p, wt, base, files):
    """(problem, log, whether it is nobody's fault) of the set-up in the container. Without the change it shows whose fault it is."""
    r = container.install(sw, p, wt)
    if not r or not r.returncode:
        return "", "", False
    why, tail = f"the container's setup failed (exit {r.returncode})", shorten(r.stdout + r.stderr)
    with undone(sw, wt, base, files):
        fine = not container.install(sw, p, wt).returncode
    # once more, because what was wrong may have passed by now, such as a server that did not answer
    return ("", "", False) if fine and not container.install(sw, p, wt).returncode else (why, tail, not fine)


@contained("prepare")
def do_prepare(sw, project, i):
    p = sw.at(sw.projects()[project], sw.items(project)[i])
    wt, _ = sw.worktree(p, i)
    out = sw.ROOT / "jobs" / f"{project}-{i}-prepare.json"
    if inside.unread(wt):  # before anything else, because this can take long
        d = inside.room(wt)
        kept = inside.text(d / "take") == "ready"
        inside.close(wt)
        if inside.on(p):
            container.begin(sw, p, wt)
        (d / "lost").write_text(inside.take(sw, p, wt))
        if kept:  # only the commits were missing, and the set-up is still there
            return sw.save(out, {"ok": True, "why": "", "tail": ""})
    why = setup(sw, p, wt) if p.get("setup") else ""
    if p.get("setup") and not why and sw.git(wt, "status", "--porcelain").stdout.strip():
        why = "setup leaves files that git does not ignore. Add them to .gitignore, or use a command that does not change tracked files"
    if not why and inside.on(p):  # what the proofs get, the bots need too
        inside.close(wt)
        container.begin(sw, p, wt)
        r = container.install(sw, p, wt)
        if r and r.returncode:
            why = f"the container's setup failed (exit {r.returncode}): " + shorten(r.stdout + r.stderr, 1000)
        why = why or inside.check(sw, p, wt)
    sw.save(out, {"ok": not why, "why": security.redact(why), "tail": ""})


@contained("verify")
def do_verify(sw, project, i):
    it, out = sw.items(project)[i], sw.ROOT / "jobs" / f"{project}-{i}-verify.json"
    p = sw.at(sw.projects()[project], it)
    wt, _ = sw.worktree(p, i)
    cleanup.stop_processes(sw, wt)  # a dev server the builder forgot would disturb the checks
    try:  # and so would one with a fault in it, left by a check that was killed
        faults.drop(sw, p, wt)
    except container.Stopped:
        raise
    except Exception:
        pass
    inside.close(wt)
    container.begin(sw, p, wt)
    spoilt = sw.runners.nested(sw, wt)
    unmade, nobody = sw.runners.codex.settle(sw, wt)  # a commit that code could not make for a bot is made now
    spoilt = spoilt or ("" if nobody else unmade) or inside.take(sw, p, wt)
    frontend.clear(frontend.shots(sw, project, i))  # what the builder left there, before anyone reads it
    sha, t0 = sw.git(wt, "rev-parse", "HEAD").stdout.strip(), time.time()
    if nobody:
        return sw.save(out, {"ok": False, "why": unmade, "tail": "", "sha": sha, "infra": True, "keep": True})
    ready = sw.ROOT / "jobs" / f"{project}-{i}-prepare.json"
    if p.get("setup") and not sw.load(ready, {"ok": True})["ok"]:  # main changed under finished work
        do_prepare(sw, project, i)
        r = sw.load(ready, {})
        if not r["ok"]:
            return sw.save(out, {**r, "sha": sha, "infra": True})
    why, files = (spoilt, []) if spoilt else check_change(sw, p, it, wt)
    if not why and container.hidden(p, files):  # else no proof would ever see them
        why = "changed files in a folder that the container keeps for itself: " + ", ".join(
            container.hidden(p, files)[:5]
        )
    tail, notes, hints, broken, waits, infra = "", [], [], "", "", False
    base = f"origin/{p.get('main', 'main')}"
    diff = sw.git(wt, "diff", "--no-color", "--no-ext-diff", f"{base}...HEAD").stdout
    if files:  # before any of the new code runs
        stop, notes = security.scan(
            sw.git(wt, "log", "-p", "--no-color", "--no-ext-diff", f"{base}..HEAD").stdout,
            diff,
            files,
        )
        if stop:
            why, tail = "security: " + "; ".join(stop[:5]), ""
    if not why:
        why, tail, infra = box_setup(sw, p, wt, sw.git(wt, "merge-base", base, "HEAD").stdout.strip(), files)
    if not why:
        r = container.run(sw, p, it["proof"], wt, sw.PROOF_TIMEOUT)
        tail = shorten(r.stdout + r.stderr)
        fork = sw.git(wt, "merge-base", base, "HEAD").stdout.strip()
        if r.returncode:
            why, waits = f"proof failed (exit {r.returncode})", needs(sw, r)
        elif not sw.git(wt, "status", "--porcelain").stdout.strip():
            why, hint = tests_the_change(sw, p, it, wt, fork, files, diff)
            hints += [hint] if hint else []
            tail = "" if why else tail
        for c in [] if why else p.get("checks", []):  # this project's own checks
            r = container.run(sw, p, c, wt, sw.PROOF_TIMEOUT)
            if not r.returncode:
                continue
            tail = shorten(r.stdout + r.stderr)
            if container.run(sw, p, c, wt, sw.PROOF_TIMEOUT).returncode == 0:
                hints.append(
                    f"`{c}` failed once and then passed on the same code. Check that this change is not the cause"
                )
                continue
            why, waits = f"project check failed: {c} (exit {r.returncode})", needs(sw, r)
            if not waits and not sw.git(wt, "status", "--porcelain").stdout.strip():
                with undone(sw, wt, fork, files):
                    if probe(sw, p, c, wt).returncode:  # not this bot's fault, so it does not cost an attempt
                        why, broken = f"`{c}` fails on main too, without this change", c
            break
    screens, seen = frontend.resolve(sw, p, files), ""
    ui = bool(screens)
    if not why and ui:
        clean = not sw.git(wt, "status", "--porcelain").stdout.strip()
        why, seen, broken = frontend.verify(
            sw,
            screens,
            project,
            i,
            it,
            wt,
            (lambda f: undone(sw, wt, fork, files if f is None else f)) if clean else None,
            files,
        )
        if why and why != frontend.PROBLEMS and sw.docker_off(seen):
            waits, broken = "docker", ""
        if seen.startswith(frontend.BY_HAND):
            hints.append("no browser opened these screens. Look at them yourself, on a phone and on a computer")
        tail = seen if why else tail
    if not why and p.get("dependency_check") and any(security.DEPS.search(f) for f in files):
        r = sw.sh(p["dependency_check"], cwd=wt, timeout=300)
        if r.returncode:  # may be an old problem on main, so the checker decides
            notes.append("the dependency audit reported problems:\n" + (r.stdout + r.stderr)[-800:])
    tested = {}  # last, because it takes long and rejects nothing
    if not why and not sw.git(wt, "status", "--porcelain").stdout.strip():
        more, tested = faults.check(sw, p, it, wt, fork, files)
        hints += [security.redact(x) for x in more]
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
            "hints": hints,
            "spoilt": bool(spoilt),
            "faults": {k: tested[k] for k in ("tried", "noticed", "only_check", "slow", "why") if tested},
            "broken": broken,
            "waits": waits,
            "infra": infra,
            "secs": round(time.time() - t0),
        },
    )


@contained("publish")
def do_publish(sw, project, i):
    it, out = sw.items(project)[i], sw.ROOT / "jobs" / f"{project}-{i}-publish.json"
    p = sw.at(sw.projects()[project], it)
    wt, branch = sw.worktree(p, i)
    inside.take(sw, p, wt)  # the checker is over
    spoilt = sw.runners.nested(sw, wt)
    if spoilt:
        return sw.save(out, {"ok": False, "why": spoilt, "tail": ""})
    checked = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-verify.json", {}).get("sha")
    # an earlier publish may have merged main into the checked code, and that commit is just as good
    ours = sw.ROOT / "jobs" / f"{project}-{i}-merged.json"
    mine, verified = sw.load(ours, {}), checked
    if mine.get("from") == verified and sw.git(wt, "rev-parse", "HEAD").stdout.strip() == mine["to"]:
        checked = mine["to"]
    if sw.git(wt, "rev-parse", "HEAD").stdout.strip() != checked or sw.git(wt, "status", "--porcelain").stdout.strip():
        return sw.save(out, {"ok": False, "why": "the code changed after it was checked", "tail": ""})
    container.begin(sw, p, wt)
    sw.git(wt, "fetch", "origin", "-q")
    before = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    if sw.runners.codex.ours_open(sw, wt):  # not begun here, so it is not ended either
        why = "a merge is open in the folder. Finish it and commit"
        return sw.save(out, {"ok": False, "why": why, "tail": ""})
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
    head = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    sw.save(ours, {"from": verified, "to": head})
    moved = sw.git(wt, "diff", "--name-only", before, head).stdout.splitlines()
    if p.get("setup") and any(security.DEPS.search(f) for f in moved):  # main brought in new packages
        why = setup(sw, p, wt)
        if why:
            return sw.save(out, {"ok": False, "why": why, "tail": "", "infra": True})
    r = container.install(sw, p, wt) if head != verified else None  # also if an earlier try had merged main
    if r and r.returncode:
        why = f"the container's setup failed after merging main (exit {r.returncode})"
        tail = security.redact(shorten(r.stdout + r.stderr))
        return sw.save(out, {"ok": False, "why": why, "tail": tail, "infra": True, "keep": True})
    r = container.run(sw, p, it["proof"], wt, sw.PROOF_TIMEOUT)
    if r.returncode:
        return sw.save(
            out,
            {
                "ok": False,
                "why": "proof fails after merging main",
                "tail": security.redact(shorten(r.stdout + r.stderr)),
                "waits": needs(sw, r),
            },
        )
    # main moved, now or in an earlier try that was broken off, so check the combined code
    for c in p.get("checks", []) if p.get("auto") and head != verified else []:
        r = container.run(sw, p, c, wt, sw.PROOF_TIMEOUT)
        if r.returncode:
            return sw.save(
                out,
                {
                    "ok": False,
                    "why": f"after merging main, a project check failed: {c}",
                    "tail": security.redact(shorten(r.stdout + r.stderr)),
                    "waits": needs(sw, r),
                },
            )

    # the repo's own pre-push gate runs here and is never skipped
    why, r, _ = sw.runners.push(sw, p, wt, ["-u", "origin", branch], sw.PUBLISH_TIMEOUT, True)
    if why:
        tail = security.redact(shorten(r.stdout + r.stderr)) if r else ""
        return sw.save(out, {"ok": False, "why": why, "tail": tail, "infra": True, "keep": True, "unpushed": True})
    if r.returncode:
        return sw.save(
            out,
            {
                "ok": False,
                "why": "push or pre-push gate failed",
                "tail": security.redact(shorten(r.stdout + r.stderr)),
                "waits": needs(sw, r),
            },
        )
    if p.get("local"):  # a repo with no GitHub: the pushed branch is all there is
        return sw.save(out, {"ok": True, "why": "", "tail": "", "url": f"branch {branch}", "sha": head})
    body = f"{it['goal']}\n\nProof run on the exact commit:\n\n```\n{it['proof']}\n```\n"
    if re.fullmatch(r"\d+", str(it.get("issue", ""))):
        body += f"\n{'Part of' if p.get('auto') else 'Closes'} #{it['issue']}\n"
    body += evidence(sw, project, i, wt, p)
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
    mine = sw.ROOT / "jobs" / f"{project}-{i}-body.md"
    if r.returncode and "already exists" in r.stdout + r.stderr:
        r = sw.sh(["gh", "pr", "view", branch, "--json", "url,body"], cwd=wt)
        try:
            now = json.loads(r.stdout)["body"].replace("\r\n", "\n").strip()
        except (ValueError, KeyError, AttributeError, TypeError):
            now = None
        if mine.exists() and now == mine.read_text().strip():  # what a person wrote there stays
            if sw.sh(["gh", "pr", "edit", branch, "--body", body], cwd=wt).returncode == 0:
                mine.write_text(body)
    elif not r.returncode:
        mine.write_text(body)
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


def evidence(sw, project, i, wt, p):
    """What a reviewer needs to decide quickly. Bot text goes in a code block, where GitHub acts on no mention or keyword."""
    v = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-verify.json", {})
    look = [*v.get("security", []), *v.get("hints", [])]
    size = sw.git(wt, "diff", "--shortstat", f"origin/{p.get('main', 'main')}...HEAD").stdout.strip()
    out = f"\n**Size:** {size}\n" if size else ""
    if look:
        out += "\n**Look here first**\n\n" + "\n".join("- " + x.splitlines()[0][:200] for x in look[:12]) + "\n"
    for kind, title in (("review", "What the code review said"), ("check", "What the checker tried")):
        said = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-{kind}.json", {})
        if said.get("text") and said.get("sha") == v.get("sha"):
            text = security.redact(said["text"])[:3000].replace("```", "~~~")
            out += f"\n**{title}**\n\n```text\n{text}\n```\n"
    return out


def ci(view):
    """(failed, waiting) from GitHub's list of checks."""
    checks = view.get("statusCheckRollup") or []
    failed = [
        c
        for c in checks
        if (c.get("conclusion") or c.get("state") or "")
        in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE")
    ]
    waiting = [
        c for c in checks if c.get("status", "COMPLETED") != "COMPLETED" or c.get("state") in ("PENDING", "EXPECTED")
    ]
    return failed, waiting


# GitHub's own sentence, from its start. Its words further on in a note may be quoted from a workflow file
UNPAID = re.compile(
    r"\s*The job was not started because recent account payments have failed or your spending limit needs to be increased",
    re.I,
)
ASK_AGAIN = 3  # looks at a failed check that GitHub would not explain, before it counts as a failure like any other


def unpaid(sw, p, url, failed, asked):
    """(unpaid, unexplained) from the failed checks.

    Unpaid: GitHub never started the job because of the account's billing. No bot can fix those. GitHub says so in a note
    on the job. A job that ran can write any note, so only a job without a single step counts, and only a job of the pull
    request's own repo. Unexplained: GitHub did not answer, so nobody knows yet. Any other failed check is a failure like
    any other. `asked` keeps each answer, so GitHub is asked about a job once."""
    out, unknown = [], []
    repo = (re.match(r"https://github\.com/([^/]+/[^/]+)/pull/", url or "") or ["", ""])[1].lower()
    for c in failed:
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/actions/runs/\d+/job/(\d+)", c.get("detailsUrl") or "")
        if not m or m[1].lower() != repo:
            continue
        if m[2] not in asked:
            notes = sw.sh(["gh", "api", f"repos/{m[1]}/check-runs/{m[2]}/annotations"], cwd=p["repo"])
            job = sw.sh(["gh", "api", f"repos/{m[1]}/actions/jobs/{m[2]}"], cwd=p["repo"])
            if notes.returncode or job.returncode:  # an error, a time limit or a refusal: nobody knows yet
                unknown.append(c)
                continue
            try:
                notes, job = json.loads(notes.stdout), json.loads(job.stdout)
                said = [x.get(k) for x in notes if isinstance(x, dict) for k in ("message", "title")]
                billing = any(isinstance(x, str) and UNPAID.match(x) for x in said)
                asked[m[2]] = billing and job["id"] == int(m[2]) and not job.get("steps")
            except (ValueError, KeyError, TypeError):  # an answer nobody can read is no word that the job never ran
                asked[m[2]] = False
        if asked[m[2]]:
            out.append(c)
    return out, unknown


def names(checks):
    return ", ".join(c.get("name") or c.get("context") or "?" for c in checks)


def ci_log(sw, p, url, failed):
    """The part of the failed jobs' logs that says what broke, so a bot does not spend tokens fetching them."""
    out = ""
    for run in dict.fromkeys(re.findall(r"/actions/runs/(\d+)", " ".join(c.get("detailsUrl") or "" for c in failed))):
        r = sw.sh(["gh", "run", "view", run, "--log-failed"], cwd=p["repo"], timeout=120)
        out += shorten(r.stdout, 4000) + "\n" if r.returncode == 0 else ""
    return security.redact(out)[:6000] or "Read them with: gh pr checks " + url


def look_at_pr(sw, p, e):
    """What an open pull request needs: merged, closed, conflict, fix (with the reason), unpaid (with the checks GitHub did
    not run), green when every check has passed, or '' for nothing yet. It is `theirs` once a person pushed to it, and
    `unknown` when GitHub did not answer.
    The third value is the time up to which people were heard, so what they write during a fix is read after it."""
    fields = "state,headRefOid,mergeable,statusCheckRollup,reviews,comments"
    r = sw.sh(["gh", "pr", "view", e["url"], "--json", fields], cwd=p["repo"])
    if r.returncode:
        return "unknown", "", ""
    v = json.loads(r.stdout)
    if v["state"] in ("MERGED", "CLOSED"):
        return v["state"].lower(), "", ""
    if not e.get("head") or v.get("headRefOid") != e["head"]:
        return "theirs", "", ""  # a person pushed to it, so it is theirs now
    # only people who may start work can change it, and only what they wrote since the last push
    people = {a for s in p.get("sources", []) if s["type"] == "github" for a in s["authors"]}
    since = e.get("heard") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e.get("opened", 0)))
    may = lambda x: (  # noqa: E731
        (x.get("author") or {}).get("login") in people if people else x.get("authorAssociation") == "OWNER"
    )
    # the swarm's own review starts with the same line, and code hands that one to a builder itself
    asks = lambda x: re.match(r"\s*/swarm\b", x.get("body") or "") and sw.review.MARK not in x["body"]  # noqa: E731
    said = [x for x in v.get("comments") or [] if may(x) and asks(x) and x.get("createdAt", "") > since]
    reviews = [
        x
        for x in v.get("reviews") or []
        if may(x) and (x.get("state") == "CHANGES_REQUESTED" or asks(x)) and (x.get("submittedAt") or "") > since
    ]
    text = [re.sub(r"^\s*/swarm\b\s*", "", x.get("body") or "") for x in [*said, *reviews]]
    where = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", e["url"])
    inline = []
    if reviews and where:
        r = sw.sh(["gh", "api", f"repos/{where[1]}/pulls/{where[2]}/comments?per_page=100"], cwd=p["repo"])
        who = {(x.get("author") or {}).get("login") for x in reviews}
        for c in json.loads(r.stdout or "[]") if r.returncode == 0 else []:
            if (c.get("user") or {}).get("login") in who and c.get("created_at", "") > since:
                inline.append(c)
                text.append(f"{c.get('path')}:{c.get('line') or c.get('original_line') or '?'}: {c.get('body')}")
    if any(x.strip() for x in text):
        # swarm.py takes it off at once, and keeps it as corrections, with who wrote it
        by = [x.get("author") for x in [*said, *reviews]]
        by += [c.get("user") for c in inline]
        e["wrote"] = [[(a or {}).get("login") or "", x] for a, x in zip(by, text) if x.strip()]
        heard = max([x["createdAt"] for x in said] + [x["submittedAt"] for x in reviews])
        why = "The reviewer asked for changes:\n- " + "\n- ".join(x for x in text if x.strip())
        return "fix", security.redact(why)[:6000], heard
    if v.get("mergeable") == "CONFLICTING":
        return "conflict", "", since
    red, waiting = ci(v)
    asked = e.get("ci_jobs", {})  # what GitHub said about each failed job
    skipped, unknown = unpaid(sw, p, e["url"], red, asked)
    if asked:
        e["ci_jobs"] = asked
    tries = e.pop("ci_unexplained", 0)
    tries = tries + 1 if unknown else 0
    if tries >= ASK_AGAIN:  # GitHub never says, so it is a failure, as it was before anyone asked
        unknown = []
    if tries:
        e["ci_unexplained"] = tries
    failed = [c for c in red if c not in skipped and c not in unknown]
    if failed and not waiting:
        return "fix", f"checks failed on GitHub: {names(failed)}\n" + ci_log(sw, p, e["url"], failed), since
    if unknown or waiting:
        return "", "", ""  # looked at again in ten minutes
    if skipped:
        return "unpaid", names(skipped), since
    return ("green" if red == [] and v.get("statusCheckRollup") else ""), "", since


@contained("merge")
def do_merge(sw, project, i):
    """Merge exactly the commit that passed. Never overrides a rule the repo sets."""
    p, out = sw.at(sw.projects()[project], sw.items(project)[i]), sw.ROOT / "jobs" / f"{project}-{i}-merge.json"
    wt, branch = sw.worktree(p, i)
    pub = sw.load(sw.ROOT / "jobs" / f"{project}-{i}-publish.json", {})
    main, sha, url = f"origin/{p.get('main', 'main')}", pub["sha"], pub["url"]
    no = lambda why, tail="", **k: sw.save(out, {"ok": False, "why": why, "tail": security.redact(tail)[-6000:], **k})  # noqa: E731
    if p.get("local"):
        # refused unless it moves main straight forward
        why, r, failed = sw.runners.push(sw, p, wt, ["-q", "origin", f"{sha}:refs/heads/{p.get('main', 'main')}"], 300)
        said = r.stdout + r.stderr if r else ""
        if failed:  # the gate's words, and `main` has not moved
            why = f"the pre-push gate failed, so nothing is merged: {security.redact(said.strip())[-300:]}"
        if why:
            return no(why, said, infra=True, keep=True, unpushed=True)
        if r.returncode:
            return no("main moved", r.stderr, stale=True)
        cleanup.stop_processes(sw, wt)
        sw.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=p["repo"], timeout=300)
        sw.sh(["git", "branch", "-D", branch], cwd=p["repo"])
        if not cleanup.tip_of(sw, p, branch):
            cleanup.unmark(sw, p["repo"], branch)
        return sw.save(out, {"ok": True, "url": sha[:10], "broken": ""})
    # GitHub lists some checks late, and an empty list holds up nothing. This step used to start up to two minutes after the
    # publish step had ended. Now it starts at once, so it waits as long as that ever took.
    grace, ended = p.get("ci_grace", 30), (sw.ROOT / "jobs" / f"{project}-{i}-publish.json").stat().st_mtime
    time.sleep(max(grace, ended + grace + min(120, 4 * grace) - time.time()))
    until, asked, tries = time.time() + 45 * 60, {}, 1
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
        failed, waiting = ci(v)
        skipped, unknown = unpaid(sw, p, url, failed, asked)
        if unknown and tries < ASK_AGAIN:  # GitHub did not say why. Ask again before a builder is blamed
            tries += 1
            time.sleep(p.get("ci_grace", 30))
            continue
        failed = [c for c in failed if c not in skipped]
        if failed:
            return no(f"checks failed on GitHub: {names(failed)}", ci_log(sw, p, url, failed))
        if waiting:
            if time.time() > until:
                return no("GitHub's checks did not finish in 45 minutes", infra=True)
            time.sleep(30)
            continue
        if skipped and not p.get("ignore_unpaid_checks"):  # nothing ran, so nothing says the change is sound
            return no(f"GitHub did not run {names(skipped)} because of billing", unpaid=names(skipped))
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
    broken, untested = "", ""
    if not same:  # something else landed at the same moment, so nobody has tested this combination
        sw.git(wt, "checkout", "-q", "--detach", main)
        try:
            inside.close(wt)
            container.begin(sw, p, wt)
            r = container.install(sw, p, wt)
            untested = "the container's setup failed" if r and r.returncode else ""
            for c in [] if untested else [sw.items(project)[i]["proof"], *p.get("checks", [])]:
                r = container.run(sw, p, c, wt, sw.PROOF_TIMEOUT)
                if r.returncode and needs(sw, r):
                    untested = "Docker was off"
                    break
                if r.returncode:
                    broken = security.redact(f"`{c}` fails on main after merging {i}:\n{(r.stdout + r.stderr)[-1500:]}")
                    break
        except container.Stopped as x:  # it is merged, whatever happens here
            untested = str(x)
    repo = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/", url)
    if repo:  # through the API, because pushing a delete would run the whole pre-push gate
        sw.sh(["gh", "api", "-X", "DELETE", f"repos/{repo.group(1)}/git/refs/heads/{branch}"], cwd=p["repo"])
    if not broken:
        cleanup.stop_processes(sw, wt)
        sw.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=p["repo"], timeout=300)
        sw.sh(["git", "branch", "-D", branch], cwd=p["repo"])
    sw.save(out, {"ok": True, "url": url, "broken": broken, "untested": untested})
