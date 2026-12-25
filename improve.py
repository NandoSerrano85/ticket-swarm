"""The self-improvement loop: at most one small change a week per project, kept only if the exams get better.

  swarm improve                           where each project's round stands, and what was tried
  swarm improve on|off <project>          owner only; it starts off
  swarm improve accept|reject <project>   owner only; decide about a change that passed the exams

A round goes: idle -> asking (the planner proposes) -> testing (exams) -> offered (to the owner) -> watching -> idle.
Code decides everything except what the change says. The tested text is kept in state.json and is exactly what is applied.
"""

import json
import re
import shutil
import sys

import cleanup
import exam
import reports
import security
from trial import Refused, drop_trials, guard, label, launch, limit_file, ours, put, rules_folder

WEEK, FINISHED, EXAMPLES, ALONE_AFTER = 7 * 86400, 10, 3, 5
OPENED = re.compile(r"\bevals\b(?!\.md)|\beval/")


def cause(text):
    """The start of a failure, without what differs from one item to the next."""
    text = re.sub(r"(?:[~.\w-]*/)+[\w.@-]*", "<path>", (text or "").lower())
    text = re.sub(r"\b(?=[a-f]*\d)[0-9a-f]{7,64}\b", "#", text)
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip()[:60].strip()


# ---------- one round, a step at a time ----------
def end(r, result):
    file = r.get("change", {}).get("file", "")
    r["tried"] = [*r.get("tried", []), {"cause": r.get("cause", ""), "file": file, "result": result[:200]}][-10:]
    for k in set(r) - {"at", "accepted", "tried"}:
        del r[k]
    r["state"] = "idle"


def biggest(rows, since):
    """The most common cause and {item: its last failure}. An item that fails often is still one example."""
    groups = {}
    for x in rows:
        if x["at"] > since and x["result"] in ("parked", "left for you") and cause(x.get("why")):
            groups.setdefault(cause(x["why"]), {})[x["id"]] = x
    return max(groups.items(), key=lambda g: (len(g[1]), g[0]), default=("", {}))


def idle(sw, st, project, p, r, now):
    since = r.get("at", 0)
    if now - since < WEEK or sum(x["at"] > since for x in reports.finished(sw, project, st)) < FINISHED:
        return []
    why, found = biggest(reports.read_rows(sw, project), since)
    if len(found) < EXAMPLES:
        return []
    empty = [s for s, t in ours(sw, project).items() if not t]
    if empty:
        said = (
            [] if r.get("no_exam") else [f"🧪 {project}: nothing will be improved without {' and '.join(empty)} tasks."]
        )
        r["no_exam"] = True
        return said
    out = sw.home(project) / "proposal.json"
    out.write_text("{}")
    r["cause"] = why
    made = sw.make_card(
        p,
        f"Propose one improvement for {project}",
        card(sw, project, r, found, out),
        "planner",
        sw.main_repo(p),
        f"improve-{project}-{int(now)}",
    )
    r.update(state="asking", card=made, at=int(now), asked=int(now), ids=sorted(found), old=label(sw, project))
    return []


def card(sw, project, r, found, out):
    items, rows = sw.items(project), exam.rows(sw, project)
    rows = [x for x in rows if x["version"] in (exam.version(sw), label(sw, project))]  # the bots as they are now
    goals = {t["dir"].name: exam.goal(t) for t in ours(sw, project)["practice"]}
    failed = [
        f"- `{i}`: {(items.get(i) or {}).get('goal', '')}\n  Plan: {sw.home(project)}/items/{i}.json\n  Why: {x['why']}"
        for i, x in sorted(found.items())[:8]
    ]
    exams = [
        f"- `{x['task']}`: {goals.get(x['task'], '')}\n  Why: {x['why']}"
        for x in rows
        if x["set"] == "practice" and not x["ok"]
    ]
    counts = {s: [x["ok"] for x in rows if x["set"] == s] for s in exam.SETS[1:]}
    return security.redact(
        f"Propose ONE small change that would prevent the failures below in `{project}`. Change no file yourself: write the "
        f"proposal to {out}. Code checks it, exams test it, and it is kept only if they get better.\n\n"
        f"The failures, all with the cause `{r['cause']}`. The full record is {sw.home(project)}/runs.jsonl\n"
        + "\n".join(failed)
        + "\n\nPractice exam runs that failed:\n"
        + ("\n".join(exams) or "- none yet")
        + "\n\nOther exams, passes only:\n"
        + "\n".join(f"- {s}: {sum(x)} of {len(x)}" for s, x in counts.items())
        + "\n\nTried before:\n"
        + (
            "\n".join(f"- {x['file'] or 'nothing'}, for `{x['cause']}`: {x['result']}" for x in r.get("tried", []))
            or "- none"
        )
        + f"\n\nYou may change one of:\n- `rules.md`: {sw.home(project)}/rules.md\n- `skills/<name>/<file>.md`: {sw.ROOT}/skills/\n"
        f"- `bots/<planner, builder or checker>/SOUL.md`: {sw.HERMES}/profiles/<bot>/SOUL.md\n"
        "- `bots/<bot>/model`: a model that another bot already uses, as `new`, with `old` empty\n\n"
        'Write `{"file": "rules.md", "old": "", "new": "- One rule, in one sentence (APP-1, APP-2).", "why": "..."}`. `old` is text that '
        "is in the file exactly once, and `new` takes its place. With an empty `old`, `new` goes at the end. A rule names the items "
        "that justify it. rules.md stays under 8,000 characters.\n"
        'If no such change would help, write `{"none": "why"}`.\n\n'
        "Refused by code: anything else, more than one change, the Security and Limits sections, and any line that touches a "
        "safeguard. Do not open the exam folders: a proposal from a run that did is refused.\n"
    )


def pause(sw, st, project, fault):
    """tick() reads this and pauses everything, as it does for a planner."""
    st["plans"].setdefault(project, {})["quota"] = [fault, bool(sw.LOGIN.search(fault))]


def asking(sw, st, project, p, r, now):
    if now - r.get("seen", now) > 600:  # paused, or the computer was asleep. That is not the planner's time
        r["asked"] += int(now - r["seen"])
    r["seen"] = int(now)
    if r["card"] in st["held"]:  # taken off the board during a usage limit
        return []
    c = sw.board_card(p["board"], r["card"])
    last = c["runs"][-1] if c and c["runs"] else {}
    fault = f"{last.get('error', '')} {(c or {}).get('error', '')}"
    if last.get("outcome") == "rate_limited" or (
        last.get("outcome") not in (None, "completed") and sw.LOGIN.search(fault)
    ):
        if (last.get("ended") or 0) > r.get("quota_seen", 0):
            r.update(quota_seen=last["ended"], asked=int(now))  # the wait does not count as the planner's time
            pause(sw, st, project, fault)
        elif c["status"] in ("blocked", "triage"):
            sw.sh(["hermes", "kanban", "--board", p["board"], "unblock", r["card"]])
        return []
    done = c and c["status"] in ("done", "review")
    if c and not done and c["status"] in ("ready", "running", "todo") and now - r["asked"] < 4 * 3600:
        return []
    cleanup.end_card(sw, p["board"], r["card"])
    if label(sw, project) != r["old"]:
        end(r, "a bot, a skill or the rules changed during the round")
        return [
            f"⚠️ {project}: a bot, a skill or the rules changed while an improvement was being written. I dropped it."
        ]
    try:
        got = json.loads((sw.home(project) / "proposal.json").read_text()) if done else {}
    except (OSError, ValueError):
        got = {}
    if not got or isinstance(got, dict) and got.get("none"):
        end(
            r,
            "no proposal: " + security.redact(str(got.get("none", "the planner gave none"))) if got else "no proposal",
        )
        return []
    try:
        if OPENED.search(exam.spent(sw, "planner", r["at"])[1]):
            raise Refused("the planner opened the exams")
        tasks = [t for ts in ours(sw, project).values() for t in ts]
        change = guard(sw, project, got, r["ids"], {exam.BOTS[t["kind"]] for t in tasks})
    except Refused as x:
        why = security.redact(str(x))
        end(r, f"refused: {why}")
        return [f"🚫 {project}: I refused an improvement the planner proposed: {why}"]
    runs = min(p.get("eval", {}).get("runs_per_task", 3), exam.WEEKLY // (2 * len(tasks)))
    new = exam.digest(r["old"] + json.dumps(change, sort_keys=True))
    r.update(state="testing", change=change, runs=max(1, runs), new=new, since=int(now))
    return []


def testing(sw, st, project, p, r, now):
    if exam.running(sw):
        return []
    left = exam.todo(sw, project, exam.SETS[:2], 0, r["runs"], [r["old"], r["new"]])
    if label(sw, project) != r["old"]:
        end(r, "a bot, a skill or the rules changed during the round")
        return []
    if left:
        stuck = r.get("left") == len(left)
        if now - r["since"] > 2 * WEEK or (stuck and r["stuck"] >= 2 and now - r["launched"] >= 3600):
            end(r, "the exams could not be finished")
            st["digest"].append(f"🧪 {project}: the exams for an improvement could not be finished, so nothing changed")
            return []
        if r.pop("rest", False):  # a batch just ended, so this pass may start real work first
            return []
        if exam.at_work(sw, st) or not exam.allowed(sw, project) or (stuck and now - r["launched"] < 3600):
            return []
        r.update(left=len(left), launched=int(now), stuck=r.get("stuck", 0) + 1 if stuck else 0, rest=True)
        launch(sw, project, {k: r[k] for k in ("change", "old", "new", "runs")})
        return []
    ok, why, a, b = exam.compare(sw, project, r["old"], r["new"])
    file = r["change"]["file"]
    if not ok:
        end(r, f"rejected: {why}")
        st["digest"].append(f"🧪 {project}: a change to {file} was tested and rejected: {why}")
        return []
    luck = exam.chance(sw, project, r["old"], r["new"])[2]
    r["result"] = (
        "; ".join(f"{s} {a[s]['passed']} to {b[s]['passed']} of {b[s]['runs']}" for s in exam.SETS[:2])
        + f". Chance of a gap like this by luck alone: {luck:.0%}"
    )
    if file == "rules.md" and r.get("accepted", 0) >= ALONE_AFTER:
        apply(sw, st, project, r, now)
        return [
            f"🧪 {project}: I changed {file}, because the exams got better. I will watch the next {FINISHED} items.\n{show(r)}"
        ]
    r["state"] = "offered"
    return [
        f"🧪 {project}: a change to {file} did better in the exams.\n{show(r)}\n"
        f"Use it with `swarm improve accept {project}`, or `swarm improve reject {project}`."
        + ("" if file == "rules.md" else " It would apply to every project, and the next `swarm upgrade` replaces it.")
    ]


def show(r):
    a, b = (r["change"][k].splitlines() for k in ("before", "after"))
    lines = [f"  - {x}" for x in a if x not in b] + [f"  + {x}" for x in b if x not in a]
    return security.redact("\n".join(x[:300] for x in lines[:20] if x.strip(" +-"))) + f"\n  {r['result']}"


def swap(sw, st, project, change, back=False):
    sealed = st.get("seal") == sw.seal()
    put(sw, project, change, back)
    if sealed:  # only its own change is accepted, never one that was there before
        st["seal"] = sw.seal()


def apply(sw, st, project, r, now):
    swap(sw, st, project, r["change"])
    before = reports.finished(sw, project, st)[-FINISHED:]
    r.update(state="watching", applied=int(now), first=sum(x["first"] for x in before))


def watching(sw, st, project, p, r, now):
    new = [x for x in reports.finished(sw, project, st) if x["started"] >= r["applied"]][:FINISHED]
    first, file = sum(x["first"] for x in new), r["change"]["file"]
    if reports.faults_since(sw, project, r["applied"]):
        why = "a fault reached main"
    elif r["first"] - first - (FINISHED - len(new)) >= 2:  # even if all that are still to come pass
        why = f"{first} of {len(new)} items passed first time, and {r['first']} of the {FINISHED} before"
    elif len(new) == FINISHED:
        end(r, f"kept: {first} of {FINISHED} passed first time, {r['first']} before")
        st["digest"].append(f"🧪 {project}: the change to {file} is kept. {r['tried'][-1]['result']}")
        return []
    else:
        return []
    try:
        swap(sw, st, project, r["change"], back=True)
        said = f"↩️ {project}: I put the old {file} back, because {why}."
    except Refused as x:
        said = f"⚠️ {project}: after the change to {file}, {why}. I did not put the old one back: {x}."
    end(r, f"put back: {why}")
    return [said]


STEPS = {"idle": idle, "asking": asking, "testing": testing, "watching": watching, "offered": lambda *a: []}


def tidy(sw, st):
    """After an exam, also one that was killed, given up or switched off: no copy stays, and a limit it hit pauses everything."""
    if exam.running(sw):
        return
    drop_trials(sw)
    exam.drop_card(sw)
    for project, r in st.get("improve", {}).items():
        shutil.rmtree(rules_folder(sw, project), ignore_errors=True)
        if limit_file(sw, project).exists():
            pause(sw, st, project, limit_file(sw, project).read_text())
            limit_file(sw, project).unlink()
            for k in ("left", "rest"):  # a limit is not a failed try, and real work has its turn after the pause
                r.pop(k, None)
            r["limited"] = True


def step(sw, st, now):
    said = []
    try:
        tidy(sw, st)
    except OSError as x:
        if st["seen"].get("tidy") != str(x):
            said.append(f"⚠️ I could not clear up after an exam: {security.redact(str(x))[:200]}")
        st["seen"]["tidy"] = str(x)
    for project, p in sw.projects().items():
        r = st.get("improve", {}).get(project, {})
        if not p.get("improve") and r.get("state") != "watching":  # a change that is in use is watched to the end
            continue
        r = st.setdefault("improve", {}).setdefault(project, r)
        try:
            if not r.pop("limited", False):  # else the pause comes first
                said += STEPS[r.get("state", "idle")](sw, st, project, p, r, now)
            r.pop("crash", None)
        except Exception as x:  # it must never stop the work
            if r.get("crash") != str(x)[:200]:
                r["crash"] = str(x)[:200]
                said.append(f"⚠️ {project}: the improvement loop failed: {security.redact(str(x))[:200]}")
    return said


def command(sw, st, a):
    if len(a) != 2 or a[0] not in ("on", "off", "accept", "reject"):
        for f in sorted((sw.ROOT / "projects").glob("*/harness.json")):
            project, p = f.parent.name, sw.load(f, {})
            r = st.get("improve", {}).get(project, {})
            print(f"{project}: {'on' if p.get('improve') else 'off'}, {r.get('state', 'idle')}")
            if r.get("state") == "offered":
                print(show(r))
            print("".join(f"  {x['file'] or 'no change'}: {x['result']}\n" for x in r.get("tried", [])), end="")
        return
    do, project = a
    if not (sw.home(project) / "harness.json").exists():
        sys.exit(f"no project called {project}")
    if do in ("on", "off"):
        h = json.loads((sw.home(project) / "harness.json").read_text())
        sw.save(sw.home(project) / "harness.json", {**h, "improve": do == "on"})
        n = {s: len(t) for s, t in ours(sw, project).items()}
        print(f"Self-improvement is {do} for {project}")
        if do == "on":
            print(
                f"Its exams have {n['practice']} practice and {n['held_out']} held_out tasks. Check that they are fair first."
            )
        return
    r = st.get("improve", {}).get(project, {})
    if r.get("state") != "offered":
        sys.exit("there is no change waiting for you")
    if do == "reject":
        end(r, "the owner said no")
        return print("Nothing was changed.")
    if label(sw, project) != r["old"]:
        sys.exit(
            "Not applied: a bot, a skill or the rules changed since the exams, so nobody tested this change with them. "
            f"Use `swarm improve reject {project}` to drop it."
        )
    try:
        apply(sw, st, project, r, sw.time.time())
    except Refused as x:
        sys.exit(f"Not applied: {x}. Use `swarm improve reject {project}` to drop it.")
    r["accepted"] = r.get("accepted", 0) + (r["change"]["file"] == "rules.md")
    print(f"Applied. If the next {FINISHED} items go worse, the old text comes back.")
