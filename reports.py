"""What the owner reads: status, scores and scans. Nothing here changes anything."""

import json
import re
import sqlite3
import statistics
import time
from pathlib import Path

import security

# What each kind of token costs next to a fresh input token. Most model prices are close to this.
WEIGHT = {"input_tokens": 1, "cache_write_tokens": 1.25, "cache_read_tokens": 0.1, "output_tokens": 5}


def tokens(sw, bot, where, args):
    """Token counts from Hermes's own records for the sessions that match. {} when there are none."""
    db = sw.HERMES / "profiles" / bot / "state.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        have = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
        cols = [c for c in WEIGHT if c in have]
        row = con.execute(
            f"SELECT count(*), {', '.join(f'coalesce(sum({c}),0)' for c in cols)} FROM sessions WHERE {where}", args
        ).fetchone()
        return {"sessions": row[0], **dict(zip(cols, row[1:]))} if row[0] else {}
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def weigh(t):
    return round(sum(t.get(c, 0) * w for c, w in WEIGHT.items()))


def used(sw, project, i):
    """What one item has cost so far, by bot. Every bot works on it in the same folder, so that is what ties them together."""
    try:
        p = sw.at(sw.projects()[project], sw.items(project)[i])
        wt = Path(p["repo"]).expanduser() / ".worktrees" / f"swarm-{i}"
        places = sorted({str(wt), str(wt.resolve())})
        got = {
            b: tokens(sw, b, f"cwd IN ({','.join('?' * len(places))})", places)
            for b in ("builder", "senior", "checker")
        }
        return {b: t for b, t in got.items() if t}
    except (KeyError, OSError, sqlite3.Error):
        return {}


def costs(rows):
    """Lines about token use. An item's count only grows, so its last row is its total."""
    last = {r["id"]: r["used"] for r in rows if r.get("used")}
    if not last:
        return []
    each = {i: sum(weigh(t) for t in u.values()) for i, u in last.items()}
    total, per = sum(each.values()), {}
    for u in last.values():
        for b, t in u.items():
            per[b] = per.get(b, 0) + weigh(t)
    allt = [t for u in last.values() for t in u.values()]
    read = sum(t.get("cache_read_tokens", 0) for t in allt)
    sent = read + sum(t.get("input_tokens", 0) + t.get("cache_write_tokens", 0) for t in allt)
    done = {r["id"] for r in rows if r["result"] in ("pr", "merged")}
    wasted = sum(c for i, c in each.items() if i not in done)
    top = sorted(each, key=lambda i: -each[i])[:3]
    return [
        f"  Tokens per item, weighted by price: median {statistics.median(each.values()):,.0f}, total {total:,.0f}",
        "  By bot: " + ", ".join(f"{b} {100 * n // max(1, total)}%" for b, n in sorted(per.items())),
        f"  Input served from cache: {100 * read // max(1, sent)}%",
        f"  Spent on items that never became a pull request: {100 * wasted // max(1, total)}%",
        "  Costliest: " + ", ".join(f"{i} {each[i]:,}" for i in top),
    ]


def score(sw, project):
    f = sw.home(project) / "runs.jsonl"
    rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    prs = [r for r in rows if r["result"] == "pr"]
    parked = sum(r["result"] == "parked" for r in rows)
    if not prs and not parked:
        return f"{project}: no finished items yet"
    lines = [f"{project}:", f"  Pull requests opened: {len(prs)}", f"  Times parked: {parked}"]
    last = {r["id"]: r for r in rows if r.get("senior")}
    if last:
        good = {r["id"] for r in prs} & set(last)
        lines.append(f"  Handed to the strong builder: {len(last)} items, {len(good)} of them reached a pull request")
    if prs:
        lines += [
            f"  Passed first time: {sum(r['attempts'] == 1 for r in prs)} of {len(prs)}",
            f"  Median hours from start to pull request: {statistics.median((r['at'] - r['started']) / 3600 for r in prs):.1f}",
        ]
    return "\n".join(lines + costs(rows))


def security_report(sw, project):
    """Look for secrets already in the code on main. Names the place, never the value."""
    name, _, one = project.partition(":")
    p = json.loads((sw.home(name) / "harness.json").read_text())
    if p.get("repos") and not one:
        return "\n".join(security_report(sw, f"{name}:{x}") for x in p["repos"])
    p = sw.at(p, {"repo": one})
    if not Path(p["repo"]).exists():
        return f"{project}: repo not found"
    r = sw.sh(["git", "ls-tree", "-r", "--name-only", f"origin/{p.get('main', 'main')}"], cwd=p["repo"])
    if r.returncode:
        return f"{project}: could not read main"
    found = [f"secret file: {f}" for f in r.stdout.splitlines() if security.SECRET_FILES.search(f)]
    rx = "|".join(
        [
            "PRIVATE KEY",
            "AKIA",
            "gh[pousr]_",
            "github_pat_",
            "sk-",
            "k_live_",
            "shp(at|ca|pa|ss)_",
            "xox",
            "AIza",
            "://",
            "[Ss]ecret",
            "SECRET",
            "[Tt]oken",
            "TOKEN",
            "[Pp]assw",
            "PASSW",
            "[Kk]ey",
            "KEY",
        ]
    )
    g = sw.sh(["git", "grep", "-nIE", rx, f"origin/{p.get('main', 'main')}"], cwd=p["repo"], timeout=300)
    for ln in g.stdout.splitlines():
        parts = ln.split(":", 3)
        s = security.secret_in(parts[3]) if len(parts) == 4 else None
        if s:
            found.append(f"{s}: {parts[1]} line {parts[2]}")
    return f"{project}: " + (
        "no exposed secrets found on main" if not found else "\n  ".join([f"{len(found)} to look at", *found[:40]])
    )


def settings_report(sw):
    bad = []
    for f in [sw.HERMES / "config.yaml", *sorted((sw.HERMES / "profiles").glob("*/config.yaml"))]:
        if f.exists() and any(
            security.secret_in(x) or re.match(r"\s+(token|api_key|password):\s*[^\s'\"#$]{12,}", x)
            for x in f.read_text(errors="replace").splitlines()
        ):
            bad.append(f"secret in plain text: {f}")
    for f in sorted((sw.HERMES / "profiles").glob("*/.env")) + [sw.HERMES / ".env"]:
        if f.exists() and f.stat().st_mode & 0o077:
            bad.append(f"readable by other users: {f}")
    return "bot settings: " + ("no problems" if not bad else "\n  ".join([f"{len(bad)} to fix", *bad]))


def status(sw, st):
    lines = [f"Scheduler: {'on' if st['enabled'] else 'off'} · up to {st['ceiling']} items at once"]
    if st["quota_until"] > time.time():
        lines.append(
            f"{'Paused because the model login failed. Next try' if st['pause'] == 'login' else 'Paused for a usage limit until'} "
            f"{time.strftime('%H:%M', time.localtime(st['quota_until']))}"
        )
    for pr in sw.projects():
        found = sw.items(pr)
        bad = sw.validate(found, sw.projects()[pr])
        t = [x["state"] for k, x in st["triggers"].items() if k.startswith(pr + "/")]
        lines.append(
            f"\n{pr}: {len(found)} planned"
            + (
                f" · tickets: {t.count('new')} waiting, {t.count('planning')} being planned, "
                f"{t.count('planned')} in progress, {t.count('done')} finished, {t.count('skipped')} not buildable"
                if t
                else ""
            )
        )
        k = st["plans"].get(pr, {}).get("tickets")
        if k:
            lines.append(
                f"  ticket files: {k['open']} open, {k['ready']} ready, {k['waiting']} wait on other swarm work, {k['stuck']} wait on you or another project"
            )
            lines += [f"    {n} held up by {b}" for b, n in k["blockers"]]
        if st["hold"].get(pr, 0) > time.time():
            lines.append(f"  Paused until {time.strftime('%a %H:%M', time.localtime(st['hold'][pr]))}")
        for i in found:
            e = st["items"].get(f"{pr}/{i}", {})
            note = bad.get(i) or e.get("why") or e.get("url") or ""
            lines.append(f"  {i:<16} {'INVALID' if i in bad else e.get('state', 'needs approval'):<15} {note[:110]}")
    return "\n".join(lines)
