"""Turns tickets, issues and product notes into approved work, with no owner in the loop.

A project lists where its work comes from in harness.json under "sources". Every project also has an inbox/ folder.
Only people named in a GitHub source can start work: anyone may be able to write an issue, and text there becomes code.
"""

import hashlib
import json
import re
import time
from pathlib import Path

import cleanup
import container
import security

EVERY, BATCH, BACKLOG, MAX_TEXT = 600, 8, 8, 24000


def digest_of(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:60]


def finished_ids(st, project):
    """Tickets this swarm has finished, whatever their files still say."""
    return {
        k.split("/tk-", 1)[1]
        for k, t in st["triggers"].items()
        if k.startswith(project + "/tk-") and t["state"] == "done"
    }


def tickets(p, s, done_here):
    """Ticket files with frontmatter. Returns the ones that can start now, and counts of what holds up the rest."""
    base, every = Path(s["path"]).expanduser(), {}
    if not base.is_dir():
        raise RuntimeError(f"folder not found: {base}")
    for f in sorted(base.glob(s.get("glob", "*/*.md"))):
        text = f.read_text(errors="replace")
        m = re.match(r"---\n(.*?)\n---\n", text, re.S)
        top = (
            {k: v.strip().strip("\"'") for k, v in re.findall(r"^([\w-]+):[ \t]*(.*)$", m.group(1), re.M)} if m else {}
        )
        if top.get("id"):
            deps = [d.strip().strip("\"'") for d in top.get("depends_on", "").strip("[]").split(",") if d.strip()]
            every[top["id"]] = {**top, "deps": deps, "text": text, "file": f}
    done = {i for i, t in every.items() if t.get("status") == "done"} | set(done_here)
    ours = {
        i
        for i, t in every.items()
        if i not in done
        and t.get("status") in ("todo", "in_progress")
        and t.get("lane") not in s.get("skip_lanes", [])
        and (not p.get("repos") or t.get("repo") in p["repos"])
    }
    needs, waits = {i: [d for d in every[i]["deps"] if d not in done] for i in ours}, {}
    for i in ours:
        for d in needs[i]:
            waits.setdefault(d, set()).add(i)

    def behind(i):
        seen, todo = set(), [i]
        while todo:
            for x in waits.get(todo.pop(), ()):
                if x not in seen:
                    seen.add(x)
                    todo.append(x)
        return seen

    can, more = set(done), True
    while more:  # what this swarm could reach on its own
        new = {i for i in ours - can if all(d in can for d in every[i]["deps"])}
        can, more = can | new, bool(new)
    ready = {i for i in ours if not needs[i]}
    outside = {d for i in ours for d in needs[i] if d not in ours}
    top5 = sorted(
        ((f"{d} {every.get(d, {}).get('title', 'not found')}"[:90], len(behind(d))) for d in outside),
        key=lambda x: (-x[1], x[0]),
    )[:5]
    out = {}
    for i in ready:
        t = every[i]
        body = re.sub(r"^(status|assignee):.*\n", "", t["text"], flags=re.M)
        body = re.sub(r"^## Status.*?(?=^## |\Z)", "", body, flags=re.M | re.S).strip()
        pri = re.search(r"[0-3]", t.get("priority", "")) or re.search("2", "2")
        note = (
            "\nIts file says work was started. Look for an unmerged branch in the repo and finish that work instead of starting again.\n"
            if t["status"] == "in_progress"
            else ""
        )
        out["tk-" + i] = {
            "title": f"{i} {t.get('title', '')}",
            "repo": t.get("repo", ""),
            "weight": -len(behind(i)),
            "hash": digest_of(body),
            "rank": 10 + 10 * (t.get("phase", "A") != "A") + int(pri.group()),
            "text": f"Repo: {t.get('repo', '')}\nTicket file: {t['file']}\n{note}\n{body}",
        }
    return out, {
        "open": len(ours),
        "ready": len(ready),
        "waiting": len((ours & can) - ready),
        "stuck": len(ours - can),
        "blockers": top5,
    }


def collect(sw, project, p, st=None):
    """Return {key: {title, text, rank, issue?}} for everything that is asking for work right now."""
    out = {}
    folders = [{"path": str(sw.home(project) / "inbox"), "glob": "*.md"}] + [
        s for s in p.get("sources", []) if s["type"] == "folder"
    ]
    for s in folders:
        base = Path(s["path"]).expanduser()
        if not base.is_dir():
            if s is folders[0]:
                continue
            raise RuntimeError(f"folder not found: {base}")
        for f in sorted(base.glob(s.get("glob", "*.md"))):
            text = f.read_text(errors="replace")
            if text.strip() and not re.search(s["skip"], text) if s.get("skip") else text.strip():
                out["doc-" + slug(str(f.relative_to(base).with_suffix("")))] = {
                    "title": f.stem,
                    "text": text,
                    "rank": 1,
                }
    for s in (s for s in p.get("sources", []) if s["type"] == "tickets"):
        got, count = tickets(p, s, finished_ids(st, project))
        out.update(got)
        st["plans"].setdefault(project, {})["tickets"] = count
    for s in (s for s in p.get("sources", []) if s["type"] == "github"):
        r = sw.sh(
            [
                "gh",
                "issue",
                "list",
                "-R",
                s["repo"],
                "--state",
                "open",
                "--limit",
                "1000",
                "--json",
                "number,title,body,author,assignees,labels",
            ],
            timeout=120,
        )
        if r.returncode:
            raise RuntimeError("GitHub issues: " + (r.stderr or r.stdout).strip()[-160:])
        for x in json.loads(r.stdout):
            who = [a["login"] for a in x["assignees"]]
            if x["author"]["login"] not in s["authors"] or (who and s.get("me") and s["me"] not in who):
                continue
            labels = " ".join(la["name"] for la in x["labels"])
            pr = re.search(r"\bP([0-3])\b", labels, re.I)
            out[f"gh-{x['number']}"] = {
                "title": x["title"],
                "text": f"{x['title']}\nLabels: {labels}\n\n{x['body'] or ''}",
                "rank": int(pr.group(1)) if pr else 2,
                "issue": x["number"],
                "repo": s["repo"],
            }
    return out


def store(sw, project, key, text):
    f = sw.home(project) / "intake" / f"{key}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(security.redact(text)[:MAX_TEXT])
    return f


def ask(sw, st, project, key, title, text, rank=0, **more):
    """Work the system raises for itself: a failed item to rethink, or a broken main."""
    store(sw, project, key, text)
    st["triggers"][f"{project}/{key}"] = {
        "state": "new",
        "title": title[:140],
        "hash": digest_of(text),
        "rank": rank,
        "own": True,
        "first": int(time.time()),
        **more,
    }


def refresh(sw, st, project, p, now):
    for key, x in collect(sw, project, p, st).items():
        k, h = f"{project}/{key}", x.get("hash") or digest_of(x["text"])
        t = st["triggers"].get(k)
        if t and (t["hash"] == h or t["state"] == "planning"):
            t["seen"] = int(now)
            if t["state"] == "closed":  # reopened
                t.update(state="new", before=t.get("items", []))
            continue
        store(sw, project, key, x["text"])
        if t:  # it was rewritten: anything from the old text that has not started is dropped
            for i in t.get("items", []):
                e = st["items"].get(f"{project}/{i}", {})
                if e.get("state") == "approved":
                    e.update(state="dropped", why="its ticket was rewritten")
        st["triggers"][k] = {
            "state": "new",
            "title": x["title"][:140],
            "hash": h,
            "rank": x["rank"],
            "seen": int(now),
            "before": (t or {}).get("items", []),
            # for the scoreboard, and never changed again. A request from before it was kept gets none: a guess would be wrong
            **({"first": int(now)} if not t else {"first": t["first"]} if "first" in t else {}),
            **{f: x[f] for f in ("issue", "repo", "weight") if f in x},
        }
    for k, t in st["triggers"].items():  # closed or deleted at the source
        if (
            k.startswith(project + "/")
            and not t.get("own")
            and t.get("seen", 0) < int(now)
            and t["state"] in ("new", "planned", "skipped")
        ):
            for i in t.get("items", []):
                e = st["items"].get(f"{project}/{i}", {})
                if e.get("state") == "approved":
                    e.update(state="dropped", why="its ticket was closed")
            t["state"] = "closed" if t["state"] != "planned" else "planned"


def plan_text(p, project, home, asked):
    """What the planner is told, also in an exam. `asked` holds (key, title, more) for each request."""
    lines = [f"- `{k}`: {title} (read {home}/intake/{k}.md){more}" for k, title, more in asked]
    return (
        f"Plan work for the project `{project}`. "
        + (
            f"Its repos, and every item must name one in `repo`: {', '.join(f'{n} at {r}' for n, r in ((n, x['repo']) for n, x in p['repos'].items()))}"
            if p.get("repos")
            else f"Repo: {p['repo']}"
        )
        + f". Harness: {home}/\n\nRequests in this batch:\n"
        + "\n".join(lines)
        + f"\n\nWrite items in {home}/items/ and then the answer for every request in {home / 'plan.json'}:\n"
        '`{"requests": {"gh-12": {"items": ["APP-12"]}, "gh-13": {"skip": "why nothing can be built"}, "gh-14": {"done": "<commit on main that already does all of it>"}}}`\n'
        "Nobody will read or approve this plan. Valid items start building at once, so decide every open question yourself.\n"
        + container.for_card(*cleanup.places(p))
    )


def plan_card(sw, st, project, p, keys, problem=""):
    n = st["plans"].setdefault(project, {}).get("n", 0) + 1
    (sw.home(project) / "plan.json").write_text("{}")
    asked = []
    for k in keys:
        t = st["triggers"][f"{project}/{k}"]
        old = f" Earlier items for it: {', '.join(t['before'])}." if t.get("before") else ""
        old += f" Repo: {t['repo']}." if p.get("repos") and t.get("repo") else ""
        asked.append((k, t["title"], old))
    body = plan_text(p, project, sw.home(project), asked)
    if problem:
        body += f"\nYour last plan was rejected by code. Fix this:\n{problem}\n"
    st["plans"][project] = {
        "n": n,
        "state": "running",
        "keys": keys,
        "tries": st["plans"][project].get("tries", 0) if problem else 0,
        "at": int(time.time()),
        "tickets": st["plans"][project].get("tickets"),
        "card": sw.make_card(
            p, f"Plan {len(keys)} requests"[:110], body, "planner", sw.main_repo(p), f"plan-{project}-{n}", "60m"
        ),
    }
    for k in keys:
        st["triggers"][f"{project}/{k}"]["state"] = "planning"


def on_main(sw, p, commit):
    if not re.fullmatch(r"[0-9a-f]{7,40}", str(commit)):
        return False
    return any(
        sw.sh(
            ["git", "merge-base", "--is-ancestor", commit, f"origin/{r.get('main', 'main')}"],
            cwd=str(Path(r["repo"]).expanduser()),
        ).returncode
        == 0
        for r in ([sw.at(p, {"repo": n}) for n in p["repos"]] if p.get("repos") else [p])
    )


def answers(sw, p, home, keys):
    """Check a plan with code, also in an exam. Returns (problem, answers, items)."""
    try:
        got = json.loads((home / "plan.json").read_text())["requests"]
        missing = [
            k
            for k in keys
            if not (
                got.get(k, {}).get("items") or got.get(k, {}).get("done") or str(got.get(k, {}).get("skip", "")).strip()
            )
        ]
        lists = [got[k].get("items") or [] for k in keys if k not in missing]
        if not all(isinstance(x, list) and all(isinstance(i, str) for i in x) for x in lists):
            raise TypeError
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as x:
        return f"plan.json is missing or broken ({type(x).__name__})", {}, {}
    if missing:
        return "no answer for: " + ", ".join(missing), {}, {}
    found = sw.items(str(home))
    bad = sw.validate(found, p)
    for k in keys:
        if got[k].get("done") and not on_main(sw, p, got[k]["done"]):
            return f"{k}: {str(got[k]['done'])[:50]} is not a commit on main", {}, {}
        for i in got[k].get("items") or []:
            if i not in found:
                return f"{k} names {i}, but there is no such item file", {}, {}
            if i in bad:
                return f"{i}: {bad[i]}", {}, {}
    return "", got, found


def accept(sw, st, project, keys):
    """Returns the problem, or '' after approving the plan's items."""
    why, got, found = answers(sw, sw.projects()[project], sw.home(project), keys)
    if why:
        return why
    new = {i for k in keys if not got[k].get("done") for i in got[k].get("items") or []}
    for k in keys:
        for i in got[k].get("items") or []:
            for b in found[i]["blocked_by"]:
                gone = st["items"].get(f"{project}/{b}", {}).get("state") in (None, "set aside", "dropped")
                if (gone and b not in new) or b == st["triggers"][f"{project}/{k}"].get("failed"):
                    return f"{i} waits for {b}, which nobody will build. Plan it for a request, or take it out of blocked_by"
            e = st["items"].get(f"{project}/{i}")
            if e and e["state"] not in ("dropped", "merged", "approved"):
                return f"{i} already exists and is {e['state']}. Use a new id"
    for k in keys:
        failed = st["items"].get(f"{project}/{st['triggers'][f'{project}/{k}'].get('failed')}", {})
        asked = failed.get("asked") or failed.get("from")
        t, ids = st["triggers"][f"{project}/{k}"], got[k].get("items") or []
        if got[k].get("done"):
            t.update(state="done", items=[], why=f"already on main at {got[k]['done']}")
            if t.get("failed"):
                st["items"][f"{project}/{t['failed']}"].update(state="merged", url=got[k]["done"])
            continue
        for i in ids:
            e = st["items"].get(f"{project}/{i}")
            if not e or e["state"] == "dropped":
                st["items"][f"{project}/{i}"] = {
                    "state": "approved",
                    "round": (e or {}).get("round", 0) + 1,
                    "hash": sw.fingerprint(found[i]),
                    "from": k,
                    "depth": t.get("depth", 0),
                    **({"asked": asked} if asked else {}),
                }
        t.update(state="planned" if ids else "skipped", items=ids, why=str(got[k].get("skip", ""))[:200])
        if t.get("failed"):
            st["items"][f"{project}/{t['failed']}"].update(state="replaced" if ids else "set aside", by=ids)
        if not ids:
            st["digest"].append(f"➖ {project}: not built, {t['title'][:80]}: {t['why']}")
    return ""


def step(sw, st, now, room):
    said = []
    for project, p in sw.projects().items():
        if not p.get("auto"):
            continue
        plan = st["plans"].setdefault(project, {})
        if now - plan.get("looked", 0) > EVERY or plan.get("looked", 0) > now:
            plan["looked"] = int(now)
            try:
                refresh(sw, st, project, p, now)
                plan.pop("blind", None)
            except Exception as x:
                plan["blind"] = plan.get("blind", 0) + 1
                if plan["blind"] == 6:  # an hour of failures, said once
                    said.append(f"⚠️ I can't read new work for {project}: {security.redact(str(x))[:200]}")
        looked, blind = plan["looked"], plan.get("blind")
        if plan.get("state") == "running":
            c = sw.board_card(p["board"], plan["card"])
            last = c["runs"][-1] if c and c["runs"] else {}
            fault = f"{last.get('error', '')} {(c or {}).get('error', '')}"
            if last.get("outcome") == "rate_limited" or (
                last.get("outcome") not in (None, "completed") and sw.LOGIN.search(fault)
            ):
                if (last.get("ended") or 0) > plan.get("quota_seen", 0):
                    plan["quota_seen"] = last.get("ended") or int(now)
                    plan["quota"] = [fault, bool(sw.LOGIN.search(fault))]  # tick() pauses everything
                elif c["status"] in ("blocked", "triage") and st["quota_until"] <= now:
                    sw.sh(["hermes", "kanban", "--board", p["board"], "unblock", plan["card"]])
                continue
            if plan["card"] in st["held"]:  # taken off the board during a usage limit
                continue
            # Hermes tells every worker to end by blocking for review
            over = c and c["status"] == "blocked" and re.match(r"\W*review.required", last.get("summary") or "", re.I)
            if c and c["status"] in ("done", "review") or over:
                why = accept(sw, st, project, plan["keys"])
            elif not c or c["status"] in ("blocked", "triage", "archived", "scheduled") or now - plan["at"] > 4 * 3600:
                why = "the planner stopped without a plan. Decide open questions yourself, or skip the request with a reason"
            else:
                continue
            keys, tries = plan["keys"], plan.get("tries", 0)
            plan["state"] = "idle"
            cleanup.end_card(sw, p["board"], plan["card"])
            if why and tries < 2:
                plan["tries"] = tries + 1
                try:
                    plan_card(sw, st, project, p, keys, why)
                except Exception as x:
                    why, plan["state"] = str(x), "idle"
                    for k in keys:
                        st["triggers"][f"{project}/{k}"]["state"] = "new"
            elif why:
                for k in keys:
                    t = st["triggers"][f"{project}/{k}"]
                    t.update(state="skipped", why="could not be planned: " + why[:160])
                    if t.get("failed"):
                        st["items"][f"{project}/{t['failed']}"].update(state="set aside")
                st["digest"].append(f"➖ {project}: could not plan {', '.join(keys)}: {why[:160]}")
            st["plans"][project].update(looked=looked, **({"blind": blind} if blind else {}))
            continue
        busy = lambda t: any(
            st["items"].get(f"{project}/{i}", {}).get("state") in sw.HOLDING for i in t.get("before", [])
        )  # noqa: E731
        new = sorted(
            (t["rank"], t.get("weight", int(t.get("issue", 0))), k.split("/", 1)[1])
            for k, t in st["triggers"].items()
            if k.startswith(project + "/") and t["state"] == "new" and not busy(t)
        )
        waiting = sum(e["state"] == "approved" for k, e in st["items"].items() if k.startswith(project + "/"))
        if (
            new
            and room
            and st["quota_until"] <= now
            and st["hold"].get(project, 0) <= now
            and (waiting < BACKLOG or new[0][0] == 0 and waiting < 2 * BACKLOG)
        ):
            try:
                plan_card(sw, st, project, p, [k for _, _, k in new[:BATCH]])
            except Exception as x:
                said.append(f"⚠️ Planning for {project} could not start: {security.redact(str(x))[:200]}")
                st["hold"][project] = int(now + 3600)
            st["plans"][project].update(looked=looked, **({"blind": blind} if blind else {}))
    return said


def finished(sw, st, project, p):
    """Close an issue once every item planned from it is merged."""
    for k, t in st["triggers"].items():
        if (
            k.startswith(project + "/")
            and t["state"] == "planned"
            and t.get("items")
            and all(sw.settled(st, project, i) for i in t["items"])
        ):
            t["state"] = "done"
            if t.get("issue"):  # tickets in files stay as they are; the swarm keeps its own record
                urls = [st["items"][f"{project}/{i}"].get("url", "") for i in t["items"]]
                r = sw.sh(
                    [
                        "gh",
                        "issue",
                        "close",
                        str(t["issue"]),
                        "-R",
                        t["repo"],
                        "--comment",
                        "Built, checked and merged by the swarm: " + " ".join(u for u in urls if u),
                    ]
                )
                if r.returncode:
                    st["digest"].append(f"⚠️ {project}: issue #{t['issue']} is finished but I could not close it")
