"""What a builder's run costs, what is normal here, and when one costs so much more that it is stopped.

Hermes writes the tokens of a run down after every call to the model, so the cost is known while the bot still works.
A record that cannot be read or written stops nothing and holds nothing up."""

import json
import math
import sqlite3
import statistics
import time

import reports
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
        where, places = reports.folder(p, i)
        return reports.weigh(reports.read_tokens(sw, bot, where, places))
    except (OSError, sqlite3.Error):
        return None


def model(sw, bot):
    try:
        found = trial.MODEL.search((sw.HERMES / "profiles" / bot / "config.yaml").read_text(errors="replace"))
    except OSError:
        found = None
    return found[2].strip("\"'") if found else ""


def begin(sw, p, i, it, bot, attempt):
    """What is known when a card is made. Earlier runs in the same folder are not this one's cost."""
    kind = {"repo": p.get("repo_name", ""), "bot": bot, "model": model(sw, bot), "size": it["size"]}
    return {**kind, "attempt": attempt, "starts": 1, "spent": spent(sw, p, i, bot)}


def started(sw, p, i, e, starts):
    """Hermes starts a bot again after a usage limit or a crash. What the lost start cost is not the new one's."""
    run = e.get("run")
    if run and starts > run["starts"]:
        run.update(starts=starts, spent=spent(sw, p, i, run["bot"]))


def cost(sw, p, i, run):
    """What a run has cost, or None if nobody knows."""
    now = spent(sw, p, i, run["bot"]) if run and run["spent"] is not None else None
    return None if now is None else max(0, now - run["spent"])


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
    """One line for a run that ended with a commit or was stopped. One that was stopped counts too: if they all cost more
    now, that is the new normal."""
    run = e.pop("run", None)
    n = cost(sw, p, i, run)
    if not n:
        return
    row = {"at": int(time.time()), "id": i, **{k: run[k] for k in (*ALIKE, "attempt")}, "cost": n}
    row.update(fix=bool(e.get("fixing")), part=run["starts"] > 1, stopped=stopped)
    try:
        with open(sw.home(project) / "costs.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def whole(r):
    """A round of fixes, a second attempt and what is left after a usage limit are often smaller than a run from the start.
    The strong builder mostly gets second attempts, so for it those are normal."""
    return not r.get("fix") and not r.get("part") and (r["bot"] == "senior" or r.get("attempt") == 1)


def normal(all_rows, run):
    """The median of the last runs of the same kind, and how many there were."""
    got = [r["cost"] for r in all_rows if whole(r) and all(r[k] == run[k] for k in ALIKE)][-LAST:]
    return (statistics.median(got) if got else 0), len(got)


def over(sw, p, project, i, e):
    """How many times a normal run this one has cost, once that is too much. Else 0."""
    most = limit(p)
    n = cost(sw, p, i, e.get("run")) if most else None
    if not n:
        return 0
    usual, runs = normal(rows(sw, project), e["run"])
    return n / usual if runs >= FEW and n > most * usual else 0


def lines(sw, project):
    """For `swarm score`: what is normal for the model that each bot used last."""
    all_rows, p = rows(sw, project), sw.load(sw.home(project) / "harness.json", {})
    last = {(r["repo"], r["bot"], r["size"] == "M", r["size"]): r for r in all_rows if whole(r)}
    if not last:
        return []
    out, stops = ["  A normal run, weighted by price:"], False
    for _, r in sorted(last.items()):
        usual, runs = normal(all_rows, r)
        most = limit({**p, **(p.get("repos") or {}).get(r["repo"], {})})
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
