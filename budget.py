"""What a builder's run costs, what is normal here, and when one costs so much more that it is stopped.

Hermes writes the tokens of a run down after every call to the model, so the cost is known while the bot still works.
A record that cannot be read or written stops nothing and holds nothing up."""

import json
import math
import sqlite3
import statistics
import time

import reports
import runners
import trial

FEW = 10  # with fewer finished runs nobody can say what is normal
LAST = 30  # older runs no longer count, because projects change
LEAST = 2  # a lower limit would stop ordinary runs
USUAL = 3  # for `true`. A guess, not a finding
TAIL = 250_000  # bytes of the record that are read, which is more than a thousand runs
ALIKE = ("repo", "bot", "model", "size")  # only runs with the same of these are compared


def number(v):
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0
    except OverflowError:
        return False


def limit(p):
    """How many times a normal run one may cost, or 0 if nothing is stopped."""
    v = p.get("stop_at")
    return USUAL if v is True else max(v, LEAST) if number(v) else 0


def spent(sw, p, i, bot):
    """What this bot has cost in the item's folder so far, or None if that cannot be read."""
    try:
        return reports.weigh(reports.of_item(sw, p, i, bot))
    except (OSError, sqlite3.Error):
        return None


def model(sw, bot):
    try:
        found = trial.MODEL.search((sw.HERMES / "profiles" / bot / "config.yaml").read_text(errors="replace"))
    except OSError:
        found = None
    return found[2].strip("\"'") if found else ""


def begin(sw, p, i, it, bot, wt):
    """What is known before a card is made. Earlier runs in the same folder are not this one's cost."""
    # a run on another program says its model itself, once it works
    named = "" if runners.settings(p, bot) else model(sw, bot)
    run = {"repo": p.get("repo_name", ""), "bot": bot, "model": named, "size": it["size"]}
    return {**run, "head": sw.git(wt, "rev-parse", "HEAD").stdout.strip(), "starts": 1, "spent": spent(sw, p, i, bot)}


def of(e):
    """The run of the item's present card. An older version leaves what it does not know on the item."""
    run = e.get("run")
    return run if run and run["card"] == e.get("card") else None


def started(sw, p, i, run, starts):
    """Hermes starts a bot again after a usage limit or a crash. What the lost start cost is not the new one's.
    If the cost cannot be read, the next pass tries again."""
    run["model"] = runners.model_of(sw, run["card"]) or run["model"]
    if run["spent"] is None or starts > run["starts"]:
        n = spent(sw, p, i, run["bot"])
        if n is not None:
            run.update(starts=max(starts, 1), spent=n)


def cost(sw, p, i, run):
    """What a run has cost, or None if nobody knows."""
    now = spent(sw, p, i, run["bot"]) if run["spent"] is not None else None
    return None if now is None else max(0, now - run["spent"])


def committed(sw, p, i, run):
    wt = reports.place(p, i)
    head = wt.exists() and sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    return bool(head) and head != run["head"]


def rows(sw, project):
    """The last runs that were written down. One odd or half-written line must not hide the others."""
    out = []
    try:
        with open(sw.home(project) / "costs.jsonl", "rb") as f:
            f.seek(max(0, f.seek(0, 2) - TAIL))
            text = f.read().decode(errors="replace")
    except OSError:
        return out
    for x in text.splitlines():
        try:
            r = json.loads(x)
        except ValueError:
            continue
        if isinstance(r, dict) and number(r.get("cost")) and all(isinstance(r.get(k), str) for k in ALIKE):
            out.append(r)
    return out


def note(sw, p, project, i, e, stopped=False):
    """One line for a run that committed something or was stopped. One that was stopped counts too: if they all cost more now,
    that is the new normal. `first` is a bot's first run on an item. Later ones, and what is left after a usage limit, are
    often smaller, and so are rounds of fixes."""
    run = of(e)
    e.pop("run", None)
    if run:
        run["model"] = runners.model_of(sw, run["card"]) or run["model"]
    n = cost(sw, p, i, run) if run and (stopped or committed(sw, p, i, run)) else 0
    if not n:
        return
    row = {"at": int(time.time()), "id": i, **{k: run[k] for k in ALIKE}, "cost": n}
    row.update(first=run["spent"] == 0 and not e.get("fixing"), stopped=stopped)
    try:
        with open(sw.home(project) / "costs.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def normal(all_rows, run):
    """The median of the last runs of the same kind, and how many there were."""
    got = [r["cost"] for r in all_rows if r.get("first") is True and all(r[k] == run[k] for k in ALIKE)][-LAST:]
    return (statistics.median(got) if got else 0), len(got)


def over(sw, p, project, i, run):
    """How many times a normal run this one has cost, once that is too much. Else 0."""
    most = limit(p)
    n = cost(sw, p, i, run) if most else None
    if not n:
        return 0
    usual, runs = normal(rows(sw, project), run)
    return n / usual if runs >= FEW and n > most * usual else 0


def lines(sw, project):
    """For `swarm score`: what is normal for the model that each bot used last."""
    all_rows, p = rows(sw, project), sw.load(sw.home(project) / "harness.json", {})
    last = {(r["repo"], r["bot"], r["size"] == "M", r["size"]): r for r in all_rows if r.get("first") is True}
    if not last:
        return []
    out, stops = ["  A normal run, weighted by price:"], False
    for _, r in sorted(last.items()):
        usual, runs = normal(all_rows, r)
        q = {**p, **(p.get("repos") or {}).get(r["repo"], {})}
        chosen = runners.settings(q, r["bot"])  # some programs say what they used only at the end: nothing stops them
        most = limit(q) if not chosen or runners.PROGRAMS[chosen["use"]].live else None
        stops = stops or bool(most)
        few = ", too few to tell" if runs < FEW else ""
        out.append(
            f"    {r['bot']}, {r['size']}{' in ' + r['repo'] if r['repo'] else ''}: {usual:,.0f} "
            f"({runs} run{'s' * (runs > 1)}{few})"
            + (f", stopped above {most * usual:,.0f}" if most and not few else "")
        )
    n = sum(r.get("stopped") is True for r in all_rows)
    out += [f"    {n} of the last {len(all_rows)} runs {'was' if n == 1 else 'were'} stopped"] * bool(n)
    return out + ["    nothing is stopped, because `stop_at` is not set"] * (not stops)
