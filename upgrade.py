"""Install a newer version of this system over the running one, and go back if needed. Projects and results are never touched."""

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

CODE = (
    "*.py",
    "measure.sh",
    "ui-check.mjs",
    "gateway.sh",
    "README.md",
    "skills/**/*",
    "security/*",
    "tests/*.py",
    "tests/gitconfig",
    "tests/ui/*",
    "evals/**/*",
    "staged/profiles/*/SOUL.md",
)


def code_files(sw, base):
    return sorted(
        {
            f.relative_to(base)
            for g in CODE
            for f in Path(base).glob(g)
            if f.is_file()
            and "__pycache__" not in f.parts
            and f.name not in ("news.json", "install.py", "test_install.py")
            and (f.relative_to(base).parts[:2] != ("evals", "tasks") or f.name == "README.md")  # the owner's own exams
        }
    )


def install(sw, src, st):
    """Copy harness code only. Projects, memory, state and results are never touched."""
    for f in code_files(sw, src):
        to = sw.ROOT / f
        to.parent.mkdir(parents=True, exist_ok=True)
        tmp = to.with_name(to.name + ".new")
        shutil.copy2(src / f, tmp)
        tmp.replace(to)
        if f.name == "SOUL.md" and (sw.HERMES / "profiles" / f.parent.name).is_dir():
            shutil.copy2(src / f, sw.HERMES / "profiles" / f.parent.name / "SOUL.md")
            if f.parent.name == "builder" and sw.has_senior():  # the same bot on a stronger model
                shutil.copy2(src / f, sw.HERMES / "profiles/senior/SOUL.md")
    st["seal"] = sw.seal()
    st["watcher"] = ""  # the one that runs is of the version before


def other_tools(sw, src):
    """Bots whose tool list differs from the installer's. The owner may have chosen that, so it is only said."""
    f = src / "install.py"
    block = re.search(r"^TOOLS = \{.*?^\}", f.read_text() if f.exists() else "", re.M | re.S)
    out = []
    for bot, tools in re.findall(r"^\s+[\"']?([\w-]+)[\"']?: \"([\w, ]+)\"", block[0] if block else "", re.M):
        d = sw.HERMES / "profiles" / {"REVIEWER": sw.review.BOT}.get(bot, bot)
        if (d / ".ticket-swarm").exists() and (d / "config.yaml").exists():
            m = re.search(r"^platform_toolsets:\s*\n\s+cli: \[(.*)\]", (d / "config.yaml").read_text(), re.M)
            if {x.strip() for x in (m[1] if m else "").split(",")} != {x.strip() for x in tools.split(",")}:
                out.append(d.name)
    return out


def live_steps(sw):
    """Slow steps that run at this moment, as (project, item, kind).

    The list of programs is asked, not the state. A finished or crashed step may stay in the state for a long time if its
    project is off, a parked item's step may still run, and the number of a dead step may belong to another program."""
    running = sw.cleanup.processes(sw)
    if os.getpid() not in running:  # then the list is not to be trusted
        sys.exit(
            "`ps` does not show which programs run, so I cannot tell if a change is being tested. Nothing was changed."
        )
    step = re.compile(rf"{re.escape(str(sw.ROOT / 'swarm.py'))} _({'|'.join(sw.STEPS.values())}) (\S+) (\S+)$")
    found = (step.search(args.strip()) for *_, args in running.values())
    return sorted({(m[2], m[3], m[1]) for m in found if m})


def unknown_cards(sw, st, keep):
    """The items whose card is for a program that the version in `keep` does not have, and has not ended."""
    old = keep / "runners.py"
    if not old.exists() or re.search(r"^import codex$", old.read_text(errors="replace"), re.M):
        return []  # one without `runners.py` takes every card of ours for gone, and parks its item
    ours = {c["id"] for c in sw.runners.every(sw) if c["settings"].get("use") == "codex"}
    held = {k for k, e in st["items"].items() if e["state"] in ("building", "checking") and e.get("card") in ours}
    for k in st["items"]:
        pr, i = k.split("/", 1)
        p = sw.projects().get(pr)
        for q in (p.get("repos") or {"": {}}).values() if p else ():
            wt = sw.reports.place({**p, **q}, i)
            if sw.runners.codex.pending(sw, wt):  # it would end the merge, or take the work for a fault
                held.add(k)
    return sorted(held)


def upgrade(sw, st, back=False):
    keep = sw.ROOT / "previous"
    live = live_steps(sw)
    if live:
        off = sorted({pr for pr, _, _ in live} - set(sw.projects()))
        sys.exit(
            "A change is being tested or merged right now: "
            + ", ".join(f"{pr}/{i} ({kind})" for pr, i, kind in live)
            + ". "
            + "".join(f"{pr} is off, but a step that has started runs to its end. " for pr in off)
            + ("" if st["enabled"] else "The swarm is paused, but a step that has started runs to its end. ")
            + "Run this again in a few minutes."
        )
    if sw.exam.running(sw):
        sys.exit("An exam is running, and it must end with the bots it started with. Run this again when it is over.")
    at_work = sw.runners.busy(sw) if back else []
    if at_work:  # an earlier version may not know these cards, and would start a second bot in the same folder
        sys.exit(
            f"A bot on Claude Code or Codex CLI is at work ({', '.join(at_work)}), and an earlier version may not know "
            "of it. "
            "Run this again when it is done."
        )
    if back:
        if not keep.exists():
            sys.exit("there is no earlier version to go back to")
        waiting = unknown_cards(sw, st, keep)
        if waiting:  # it would fail on them in every pass
            sys.exit(
                "The earlier version does not know Codex CLI, and items still wait for a bot on it, or hold work that "
                f"is not committed yet ({', '.join(waiting)}). "
                "Let them end, or drop them, and run this again."
            )
        install(sw, keep, st)
        st["harness"] = st.pop("harness_before", "")  # so the newer version can be installed again
        print("\n".join([*st.pop("unsaid", []), "The earlier harness is back."]))  # it may not know of kept messages
        return
    repo = (
        sw.load(sw.home("harness") / "harness.json", {}).get("repo") or (sw.ROOT / "source").read_text().strip()
    )  # else the clone it was installed from
    repo = Path(repo).expanduser()
    sw.sh(["git", "fetch", "-q", "origin"], cwd=repo)
    new = sw.sh(["git", "rev-parse", "origin/main"], cwd=repo).stdout.strip()
    if not new or new == st.get("harness"):
        return print("Already on the newest version.")
    with tempfile.TemporaryDirectory() as d:
        tar = Path(d) / "new.tar"
        src = Path(d) / "src"
        src.mkdir()
        r = sw.sh(["git", "archive", "-o", str(tar), new], cwd=repo)
        if r.returncode or sw.sh(["tar", "-xf", str(tar), "-C", str(src)]).returncode:
            sys.exit("could not read the new version")
        print("Testing the new version...")
        r = sw.sh("python3 -B tests/test_swarm.py", cwd=src, timeout=1200)
        if r.returncode:
            sys.exit("Its own tests fail, so nothing was installed.\n" + (r.stdout + r.stderr)[-800:])
        changed = [
            f
            for f in code_files(sw, src)
            if not (sw.ROOT / f).exists() or (sw.ROOT / f).read_bytes() != (src / f).read_bytes()
        ]
        log = sw.sh(
            [
                "git",
                "log",
                "--no-merges",
                "--format=  %s",
                *([f"{st['harness']}..{new}"] if st.get("harness") else [new]),
            ],
            cwd=repo,
        ).stdout
        print(f"Tests pass. What changed:\n{log[-3000:]}\nFiles: {', '.join(map(str, changed)) or 'none'}")
        rules = [
            f
            for f in changed
            if f.name
            in (
                "security.py",
                "exam.py",
                "harbor.py",
                "improve.py",
                "trial.py",
                "lessons.py",
                "memory.py",
                "corrections.py",
                "gone.py",
                "review.py",
                "runners.py",
                "codex.py",
                "budget.py",
                "faults.py",
                "container.py",
                "inside.py",
                "sources.json",
                "checklist.md",
            )
            or f.parts[0] == "evals"
        ]
        if rules:
            print("These grade or guard the bots, so they are worth a look: " + ", ".join(map(str, rules)))
        if input("Install it? [y/N] ").strip().lower() != "y":
            return print("Nothing was installed.")
        for f in code_files(sw, sw.ROOT):
            (keep / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sw.ROOT / f, keep / f)
        install(sw, src, st)
        st.update(harness=new, harness_before=st.get("harness", ""))
        other = other_tools(sw, src)
    print("Installed. Go back with: swarm upgrade --back")
    if other:
        print(
            f"These bots have other tools than a new install would give them: {', '.join(other)}. An upgrade never changes that. "
            "See `platform_toolsets` in docs/configuration.md."
        )
