"""Notices within seconds that a bot or a step has finished, and runs the scheduler then. Without this, finished work waits for
the next regular pass, which comes every two minutes.

A regular pass that leaves work running starts one watcher. It only looks: every decision stays in the scheduler. It ends when
the next regular pass starts another, so it never runs old code for long, and if it dies only the regular passes are left.
"""

import os
import sqlite3
import subprocess
import sys
import time

EVERY = 5  # seconds between two looks
CLOSING = 30  # a bot gets this long to close down after its card has ended
LONGEST = 300  # then the regular passes have stopped, and so does this


def cards(sw, st):
    """(board, card) of every bot that the scheduler waits for."""
    projs = sw.projects()
    for key, e in st["items"].items():
        p = projs.get(key.split("/", 1)[0])
        if p and e["state"] in ("building", "checking") and e.get("card") and not e.get("waits"):
            yield p["board"], e["card"]
    for name, plan in st["plans"].items():
        if name in projs and plan.get("state") == "running" and plan.get("card"):
            yield projs[name]["board"], plan["card"]
    for name, r in st.get("improve", {}).items():
        if name in projs and r.get("state") == "asking" and r.get("card"):
            yield projs[name]["board"], r["card"]
    for a in st.get("security", {}).get("audits", {}).values():
        if a.get("state") == "running" and a.get("card"):
            yield "swarm-security", a["card"]


def steps(sw, st):
    """(job file, process number) of every slow step that the scheduler waits for."""
    projs = sw.projects()
    for key, e in st["items"].items():
        pr, i = key.split("/", 1)
        if pr in projs and e["state"] in sw.STEPS and not e.get("waits"):
            yield sw.ROOT / "jobs" / f"{pr}-{i}-{sw.STEPS[e['state']]}.json", e.get("pid")


def closed(sw, card, ended):
    """The bot's own program has ended too. Until then it may still write in the folder that the next step tests.

    Hermes 0.19.0 starts a bot with `work kanban task <card>`, and forgets its process number when the card ends."""
    return time.time() - ended >= CLOSING or gone(sw, card)


def gone(sw, card):
    """No program works on this card. If the list of programs cannot be read, nobody knows. Hermes starts a bot without a
    terminal, so a program that has one is a person who looks at the card."""
    table = sw.cleanup.processes(sw)
    return os.getpid() in table and not any(
        card in x[3].split() and x[2] in sw.cleanup.NO_TERMINAL for x in table.values()
    )


def stopping(st):
    """card -> what is known of its stop, for every bot that costs too much."""
    runs = [e["run"] for e in st["items"].values() if e["state"] == "building" and e.get("run")]
    return {run["card"]: run["stop"] for run in runs if run.get("stop")}


def over(sw, st):
    """Something has ended since the last pass began. A pass that saw it and left it as it is, is not woken for it again."""
    last, left = st.get("passed", 0), st.get("closing", [])
    for job, pid in steps(sw, st):
        if sw.load(job, {"running": True}).get("running"):
            if pid and not sw.alive(pid):
                return True
        elif job.stat().st_mtime > last:
            return True
    stops, held = stopping(st), st.get("held", {})
    for board, card in cards(sw, st):
        try:
            c = sw.board_card(board, card)
        except sqlite3.Error:  # it is being written, or is broken. That must hide no bot on another board
            continue
        if card in stops:  # a pass is of use only for the first try, and once the program has ended
            if card not in held and (
                not stops[card].get("tried") or c and c["status"] == "archived" and gone(sw, card)
            ):
                return True
            continue
        ended = c and c["runs"] and c["runs"][-1]["ended"]  # also after a crash or a usage limit
        if ended and (ended + 1 > last or card in left) and closed(sw, card, ended):  # Hermes notes whole seconds
            return True
    return False


def start(sw, mark):
    """Returns the last words of the one before. It has some only if something went wrong."""
    f = sw.ROOT / "jobs/watch.log"
    f.parent.mkdir(parents=True, exist_ok=True)
    wrong = f.read_text(errors="replace").strip() if f.exists() else ""
    if wrong:
        f.replace(f.with_name("watch.log.1"))
    log = open(f, "w")
    subprocess.Popen(
        [sys.executable, "-I", str(sw.ROOT / "swarm.py"), "_watch", mark],
        cwd=sw.ROOT,
        env=sw.ENV,
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return wrong.split("\n")[-1]


def wake(sw):
    """One pass in a program of its own, which is always the installed version."""
    return subprocess.run([sys.executable, "-I", str(sw.ROOT / "swarm.py"), "tick", "--woken"], env=sw.ENV).returncode


def watch(sw, mark):
    while time.time() - float(mark) < LONGEST:
        time.sleep(EVERY)
        st = {**sw.new_state(), **sw.load(sw.ROOT / "state.json", {})}
        if not st["enabled"] or st.get("watcher") != mark:
            return
        try:
            ended = over(sw, st)
        except (OSError, ValueError):  # a file that is just being written
            continue
        if ended and wake(sw):
            return  # it crashed. The regular pass will too, and tells the owner why
