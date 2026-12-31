"""What a builder's run costs, what is normal here, and when one costs so much more that it is stopped.

Hermes writes the tokens of a run down after every call to the model, so the cost is known while the bot still works."""

import json
import math
import sqlite3
import statistics
import time

import reports

FEW = 10  # with fewer finished runs nobody can say what is normal
LAST = 30  # older runs no longer count, because models and projects change
LEAST = 2  # a lower limit would stop ordinary runs
USUAL = 3  # for `true`. A guess, not a finding


def limit(p):
    """How many times a normal run one may cost, or 0 if nothing is stopped."""
    v = p.get("stop_at")
    if v is True:
        return USUAL
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return 0
    return max(v, LEAST)


def spent(sw, p, i, bot):
    """What this bot has cost in the item's folder so far, or None if that cannot be read."""
    try:
        where, places = reports.folder(p, i)
        return reports.weigh(reports.read_tokens(sw, bot, where, places))
    except (OSError, sqlite3.Error):
        return None


def cost(sw, p, i, e):
    """What the run on the item's card has cost, or None if nobody knows. Hermes may have started its bot more than once."""
    now = spent(sw, p, i, e["maker"]) if e.get("spent") is not None else None
    return None if now is None else max(0, now - e["spent"])


def rows(sw, project):
    f, out = sw.home(project) / "costs.jsonl", []
    for x in f.read_text().splitlines() if f.exists() else []:
        try:
            r = json.loads(x)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("cost"), (int, float)) and r.get("bot") and r.get("size"):
            out.append(r)
    return out


def note(sw, p, project, i, it, e, stopped=False):
    """One line for each run that ended. One that was stopped counts too: if they all cost more now, that is the new normal."""
    n = cost(sw, p, i, e)
    if n:
        row = {"at": int(time.time()), "id": i, "bot": e["maker"], "size": it["size"], "cost": n}
        with open(sw.home(project) / "costs.jsonl", "a") as f:
            f.write(json.dumps({**row, "fix": bool(e.get("fixing")), "stopped": stopped}) + "\n")


def normal(sw, project, bot, size):
    """The median of the last runs and how many there were. A round of fixes is smaller, so it is left out."""
    got = [r["cost"] for r in rows(sw, project) if (r["bot"], r["size"]) == (bot, size) and not r.get("fix")][-LAST:]
    return (statistics.median(got) if got else 0), len(got)


def over(sw, p, project, i, it, e):
    """How many times a normal run this one has cost, once that is too much. Else 0."""
    most = limit(p)
    n = cost(sw, p, i, e) if most else None
    if not n:
        return 0
    usual, runs = normal(sw, project, e["maker"], it["size"])
    return n / usual if runs >= FEW and usual and n > most * usual else 0


def lines(sw, project):
    """For `swarm score`."""
    all_rows = rows(sw, project)
    kinds = sorted({(r["bot"], r["size"]) for r in all_rows if not r.get("fix")}, key=lambda k: (k[0], k[1] == "M"))
    if not kinds:
        return []
    most, stopped = limit(sw.load(sw.home(project) / "harness.json", {})), sum(bool(r.get("stopped")) for r in all_rows)
    out = ["  A normal run, weighted by price:"]
    for bot, size in kinds:
        usual, runs = normal(sw, project, bot, size)
        few = ", too few to tell" if runs < FEW else ""
        out.append(f"    {bot}, {size}: {usual:,.0f} ({runs} run{'s' * (runs > 1)}{few})")
    out.append(f"    {f'one is stopped at {most:g} times that' if most else 'nothing is stopped'}")
    return out + [f"    {stopped} {'was' if stopped == 1 else 'were'} stopped"] * bool(stopped)
