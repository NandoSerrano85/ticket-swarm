"""What the owner reads: status, scores and scans. Nothing here changes anything."""

import contextlib
import json
import re
import sqlite3
import statistics
import time
from pathlib import Path

import corrections
import inside
import review
import runners
import security
import steps

# What each kind of token costs next to a fresh input token. Most model prices are close to this.
WEIGHT = {"input_tokens": 1, "cache_write_tokens": 1.25, "cache_read_tokens": 0.1, "output_tokens": 5}


def tokens(sw, bot, where, args):
    """As `read_tokens`, and {} too when they cannot be read."""
    try:
        return read_tokens(sw, bot, where, args)
    except sqlite3.Error:
        return {}


def read_tokens(sw, bot, where, args):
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
    finally:
        con.close()


def weigh(t):
    return round(sum(t.get(c, 0) * w for c, w in WEIGHT.items()))


def place(p, i):
    return Path(p["repo"]).expanduser() / ".worktrees" / f"swarm-{i}"


def folder(p, i):
    """What finds the sessions of one item. Every bot works on it in the same folder, so that is what ties them together."""
    wt = place(p, i)
    places = sorted({str(wt), str(wt.resolve())})
    return f"cwd IN ({','.join('?' * len(places))})", places


def of_item(sw, p, i, bot):
    """What this bot has used for one item, outside a container and in one. Hermes writes down no folder for the latter, but
    its first message names the card."""
    got = [read_tokens(sw, bot, *folder(p, i)), runners.tokens(sw, p, place(p, i), bot)]
    db = sw.HERMES / "kanban/boards" / p["board"] / "kanban.db"
    if (sw.HERMES / "profiles" / (bot + inside.TWIN)).exists() and db.exists():
        room = f"{inside.room(place(p, i))}/"
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
        try:
            cards = [
                c
                for (c,) in con.execute("SELECT id FROM tasks WHERE substr(workspace_path,1,length(?))=?", (room, room))
            ]
        finally:
            con.close()
        said = [f"work kanban task {c}" for c in cards]
        first = f"SELECT session_id FROM messages WHERE role='user' AND content IN ({','.join('?' * len(said))})"
        # a long session goes on in another one
        tree = f"WITH RECURSIVE t(id) AS ({first} UNION SELECT s.id FROM sessions s JOIN t ON s.parent_session_id=t.id)"
        if said:
            got.append(read_tokens(sw, bot + inside.TWIN, f"id IN ({tree} SELECT id FROM t)", said))
    return {k: sum(t.get(k, 0) for t in got) for k in {k for t in got for k in t}}


def used(sw, project, i):
    """What one item has cost so far, by bot."""
    try:
        p, got = sw.at(sw.projects()[project], sw.items(project)[i]), {}
        for b in ("builder", "senior", review.BOT, "checker"):
            with contextlib.suppress(sqlite3.Error):  # one that cannot be read does not hide the others
                got[b] = of_item(sw, p, i, b)
        return {b: t for b, t in got.items() if t}
    except (KeyError, OSError):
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


DAY = 86400
TOO_FEW = 10
WINDOWS = (7, 28)
SUMS = ("merged", "first", "replanned", "set aside", "faults", "lost", "runs", "interrupted")


def rate(n, of):
    return f"{100 * n / of:.0f}% ({n} of {of})"


def read_rows(sw, project):
    """The run records that can be read. One odd or half-written line must not hide the others."""
    f = sw.home(project) / "runs.jsonl"
    out = []
    for x in f.read_text().splitlines() if f.exists() else []:
        try:
            r = json.loads(x)
        except ValueError:
            continue
        if (
            isinstance(r, dict)
            and r.get("result")
            and isinstance(r.get("id"), str)
            and isinstance(r.get("at"), (int, float))
        ):
            r["version"] = r["version"] if isinstance(r.get("version"), str) and r["version"] else "unknown"
            u = r.get("used") if isinstance(r.get("used"), dict) else {}
            r["used"] = {  # tokens by bot
                b: {k: n for k, n in t.items() if isinstance(n, (int, float))}
                for b, t in u.items()
                if isinstance(t, dict)
            }
            if not isinstance(r.get("started"), (int, float)):
                r["started"] = None
            r["fixes"] = [x for x in r["fixes"] if isinstance(x, str)] if isinstance(r.get("fixes"), list) else []
            for k in ("attempts", "cards"):
                r[k] = r[k] if isinstance(r.get(k), int) else 0
            out.append(r)
    return out


def sent_back(rows):
    """Items that went back to a builder at least once, also from CI or a review."""
    return {r["id"] for r in rows if r["attempts"] > 1 or (r["result"] == "pr updated" and r["attempts"])}


def faults(rows, merged):
    """(faulty item's row, when, item): main broke, or a merged item repairs one merged up to 14 days before."""
    out = [(r, r["at"], r["id"]) for r in rows if r["result"] == "main broke"]
    for i, r in merged.items():
        for x in r["fixes"]:
            if x != i and x in merged and 0 <= r["at"] - merged[x]["at"] <= 14 * DAY:
                out.append((merged[x], r["at"], x))
    return out


def finished(sw, project, st):
    """Items that are over, oldest first: merged, replaced or set aside, and whether each passed first time."""
    rows, last = read_rows(sw, project), {}
    for r in rows:
        state = st["items"].get(f"{project}/{r['id']}", {}).get("state")
        if r["result"] == "merged" or (r["result"] == "parked" and state in ("replaced", "set aside")):
            last[r["id"]] = r
    back = sent_back(rows)
    return [
        {"id": i, "at": r["at"], "started": r.get("started") or 0, "first": r["result"] == "merged" and i not in back}
        for i, r in sorted(last.items(), key=lambda x: x[1]["at"])
    ]


def faults_since(sw, project, when):
    """Items that were merged after `when` and turned out to be faulty."""
    rows = read_rows(sw, project)
    merged = {r["id"]: r for r in rows if r["result"] == "merged"}
    return sorted({i for r, _, i in faults(rows, merged) if r["at"] >= when})


def asked_at(st, project, i, replaced):
    """When the ticket behind an item was first seen, through every item it replaced. None when any part is not known."""
    todo, seen, firsts = [i], set(), []
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        src = st.get("items", {}).get(f"{project}/{x}", {}).get("from")
        firsts.append(st.get("triggers", {}).get(f"{project}/{src}", {}).get("first"))
        todo += replaced.get(x, [])
    return None if None in firsts else min(firsts)


def tally(sw, project, st, now):
    """Counts per (version, days), from the run records and the state alone. A row without a version is `unknown`."""
    rows = read_rows(sw, project)
    ver = lambda r: r["version"]  # noqa: E731
    state, replaced = {}, {}
    for k, e in st.get("items", {}).items():
        if k.startswith(project + "/"):
            state[k.split("/", 1)[1]] = e.get("state")
            for x in e.get("by") or []:
                replaced.setdefault(x, []).append(k.split("/", 1)[1])
    merged, parked, cards, back = {}, {}, {}, sent_back(rows)
    for r in rows:
        i, n = r["id"], r["cards"]
        # each card is one run, and a run lost to a limit is one more, because its card is started again
        r["runs"] = max(0, n - cards.get(i, 0)) + (r["result"] in ("limit", "login"))
        cards[i] = max(n, cards.get(i, 0))
        if r["result"] in ("merged", "parked"):
            (merged if r["result"] == "merged" else parked)[i] = r
    bad = faults(rows, merged)
    out = {}
    for days in WINDOWS:
        for v in sorted({ver(r) for r in rows}):
            here = lambda r: ver(r) == v and now - days * DAY <= r["at"] <= now  # noqa: B023, E731
            mine, m = [r for r in rows if here(r)], [r for r in merged.values() if here(r)]
            stopped = [state.get(i) for i, r in parked.items() if here(r)]
            asked = [(r["at"], asked_at(st, project, r["id"], replaced)) for r in m]
            hours = [(at - t) / 3600 for at, t in asked if t is not None and t <= at]
            out[v, days] = {
                "merged": len(m),
                "first": sum(r["id"] not in back for r in m),
                "replanned": sum(s in ("replaced", "replanning") for s in stopped),
                "set aside": stopped.count("set aside"),
                "faults": len({i for f, at, i in bad if ver(f) == v and now - days * DAY <= at <= now}),
                "lost": sum(r["result"] in ("limit", "login") for r in mine),
                "runs": sum(r["runs"] for r in mine),
                "interrupted": sum(bool(r.get("told")) for r in mine),
                "hour_list": hours,
            }
    return out


def rates(c):
    """First time, hours and losses in words, for one set of counts."""
    if c["merged"] < TOO_FEW:
        return [f"too few to tell ({c['merged']} merged)"] * 3
    hours = f"{statistics.median(c['hour_list']):.1f}" if c["hour_list"] else "no ticket times"
    return [
        f"{rate(c['first'], c['merged'])} (target at least 70%)",
        f"{hours} ({len(c['hour_list'])} of {c['merged']} timed, target under 4)",
        # rows from before the scoreboard do not say how many runs there were, so 0% would be a guess
        f"{rate(c['lost'], c['runs'])} (target under 5%)" if c["runs"] else "not recorded (target under 5%)",
    ]


def scoreboard(sw, project, st, now):
    """Live scoreboard lines for one project: per bot version, for the last 7 and 28 days."""
    t = tally(sw, project, st, now)
    lines = []
    for v in sorted({v for v, _ in t}):
        for days in WINDOWS:
            c = t[v, days]
            first, hours, lost = rates(c)
            few = [f"    {first}"] if c["merged"] < TOO_FEW else []
            lines += [
                f"  version {v}, last {days} days: {c['merged']} merged",
                *(few or [f"    passed first time: {first}", f"    median hours ticket to merge: {hours}"]),
                *([] if few else [f"    lost to limits: {lost}"]),
                f"    faults reaching main: {c['faults']} (target none in 28 days); replanned {c['replanned']}, "
                f"set aside {c['set aside']}, owner interrupted {c['interrupted']}",
            ]
    return lines


def digest_lines(sw, project, st, now):
    """Five lines for the Sunday summary: the 28 days, all versions together. Nothing for a project with no work in them."""
    month = [x for (_, d), x in tally(sw, project, st, now).items() if d == 28]
    c = {k: sum(x[k] for x in month) for k in SUMS}
    c["hour_list"] = [h for x in month for h in x["hour_list"]]
    if not any(c.values()):
        return []
    first, hours, lost = rates(c)
    return [
        f"  {project} merged: {c['merged']}, first time {first}",
        f"  {project} median hours ticket to merge: {hours}",
        f"  {project} lost to limits: {lost}",
        f"  {project} faults reaching main: {c['faults']} (target none in 28 days)",
        f"  {project} replanned {c['replanned']}, set aside {c['set aside']}, owner interrupted {c['interrupted']}",
    ]


def score(sw, project, st=None, now=None):
    rows = read_rows(sw, project)
    prs = [r for r in rows if r["result"] == "pr"]
    parked = sum(r["result"] == "parked" for r in rows)
    board = scoreboard(sw, project, st if st is not None else sw.load(sw.ROOT / "state.json", {}), now or time.time())
    usual = sw.budget.lines(sw, project)
    if not prs and not parked:
        return "\n".join([f"{project}: no finished items yet", *board, *usual])
    lines = [f"{project}:", f"  Pull requests opened: {len(prs)}", f"  Times parked: {parked}"]
    last = {r["id"]: r for r in rows if r.get("senior")}
    if last:
        good = {r["id"] for r in prs} & set(last)
        lines.append(f"  Handed to the strong builder: {len(last)} items, {len(good)} of them reached a pull request")
    read = {
        r["id"]: r for r in rows if r.get("reviews")
    }  # the counts of an item only grow, so its last row has them all
    if read:
        back = sum(bool(r.get("review_fails")) for r in read.values())
        lines.append(f"  Code review: {len(read)} item{'s' * (len(read) > 1)} read, {back} sent back")
    tried = [r["faults"] for r in {r["id"]: r for r in rows if r.get("faults")}.values()]
    if tried:
        n, seen, only, slow = (sum(x[k] for x in tried) for k in ("tried", "noticed", "only_check", "slow"))
        lines.append(
            f"  Small faults: {n} tried in {len(tried)} item{'s' * (len(tried) > 1)}, {seen} noticed by the proof"
            + f", {only} only by a project check" * bool(only)
            + f", {slow} ran out of time" * bool(slow)
        )
    if prs:
        lines.append(f"  Passed first time: {sum(r['attempts'] == 1 for r in prs)} of {len(prs)}")
        hours = [(r["at"] - r["started"]) / 3600 for r in prs if r["started"] is not None]
        if hours:
            lines.append(f"  Median hours from start to pull request: {statistics.median(hours):.1f}")
    return "\n".join(lines + board + costs(rows) + usual)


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


def held_up(sw, st, project, i):
    """What will never start, because it waits for an item that was given up."""
    found, stuck = sw.items(project), {i}
    while True:
        more = {
            k
            for k, it in found.items()
            if k not in stuck
            and st["items"].get(f"{project}/{k}", {}).get("state") == "approved"
            and isinstance(it.get("blocked_by"), list)
            and any(b in stuck for b in it["blocked_by"])
        }
        if not more:
            break
        stuck |= more
    stuck.discard(i)
    n = len(stuck)
    return f". {n} item{'s wait' if n > 1 else ' waits'} for it: {', '.join(sorted(stuck))}" if n else ""


def one_line(text, n=110):
    """A reason on one line of at most n letters: its first line, then what follows. An … stands for what is left out."""
    cut = lambda x, n: x if len(x) <= n else x[: n - 1].rstrip() + "…"  # noqa: E731
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    first, *rest = [" ".join(x.split()) for x in text.splitlines() if x.strip()] or [""]
    gap = rest[:1] == ["..."]  # from steps.excerpt()
    rest = rest[gap:]
    if not rest:
        return cut(first, n)
    if steps.names_error(rest[0]):  # a long command must not hide the error
        first = cut(first, max(n // 2, n - 3 - len(rest[0])))
    return cut(first + (" … " if gap else " · ") + " ".join("…" if x == "..." else x for x in rest), n)


def no_start(sw, measure):
    """A line for every reason why no project starts anything new. A usage limit has a line of its own."""
    out = ["New work is on hold: an exam is running"] if sw.exam.running(sw) else []
    try:
        why = sw.no_room(measure())
    except TimeoutError:
        out.append(
            "New work may be on hold: this computer could not be measured in 5 seconds. The scheduler waits up to 120, so it may still go on"
        )
        return out
    except (ValueError, KeyError, OSError) as x:  # the same as in the scheduler
        why = "this computer cannot be measured: " + one_line(str(x))
    return out + [f"New work is on hold: {why}"] * bool(why)


def status(sw, st, room=None):
    lines = [f"Scheduler: {'on' if st['enabled'] else 'off'} · up to {st['ceiling']} items at once"]
    if st["quota_until"] > time.time():
        lines.append(
            f"{'Paused because the model login failed. Next try' if st['pause'] == 'login' else 'Paused for a usage limit until'} "
            f"{time.strftime('%H:%M', time.localtime(st['quota_until']))}"
        )
    lines += no_start(sw, sw.probe) if room is None else room
    for pr in sw.projects():
        found, p = sw.items(pr), sw.projects()[pr]
        bad = sw.validate(found, p)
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
        lines += [f"  New work is on hold: {why}" for _, why in sw.holds(st, pr, p, found, time.time())]
        if corrections.waiting(sw, st, pr):
            lines.append("  A suggested note waits for you: `swarm suggestion`")
        for i in found:
            e = st["items"].get(f"{pr}/{i}", {})
            note = bad.get(i) or e.get("why") or e.get("url") or ""
            if not note and e.get("state") == "approved":
                over = lambda b: st["items"].get(f"{pr}/{b}", {}).get("state")  # noqa: E731
                late = [b for b in found[i]["blocked_by"] if not sw.settled(st, pr, b)]
                late = [f"{b}, which was {over(b)}" if over(b) in ("set aside", "dropped") else b for b in late]
                note = "waits for " + "; ".join(late) if late else ""
                if not late and i not in bad:
                    does = lambda k: (  # noqa: E731
                        "whose item file is gone"
                        if k not in found
                        else "whose item file is not valid"
                        if k in bad
                        else "whose open pull request changes the same files"
                        if over(k) == "pr"
                        else "which works on the same files"
                    )
                    way = [f"{k}, {does(k)}" for k in sw.in_its_way(st, pr, found, i)]
                    note = "waits for " + "; ".join(way) if way else ""
            lines.append(
                f"  {i:<16} {'INVALID' if i in bad else e.get('state', 'needs approval'):<15} {one_line(note)}"
            )
    return "\n".join(lines)
