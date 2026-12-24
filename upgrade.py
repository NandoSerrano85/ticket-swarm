"""Install a newer version of this system over the running one, and go back if needed. Projects and results are never touched."""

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


def live_steps(sw, st):
    """Slow steps that run at this moment, as (project, item, kind). One that has finished or crashed is left for the next tick
    to collect, which may be a long time from now if its project is off."""
    out = []
    for key, e in st["items"].items():
        if e["state"] in sw.STEPS:
            (pr, i), kind = key.split("/", 1), sw.STEPS[e["state"]]
            job = sw.load(sw.ROOT / "jobs" / f"{pr}-{i}-{kind}.json", {"running": True})
            if job.get("running") and e.get("pid") and sw.alive(e["pid"]):
                out.append((pr, i, kind))
    return out


def upgrade(sw, st, back=False):
    keep = sw.ROOT / "previous"
    live = live_steps(sw, st)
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
    if back:
        if not keep.exists():
            sys.exit("there is no earlier version to go back to")
        install(sw, keep, st)
        return print("The earlier harness is back.")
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
                "improve.py",
                "trial.py",
                "lessons.py",
                "review.py",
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
        st["harness"] = new
    print("Installed. Go back with: swarm upgrade --back")
