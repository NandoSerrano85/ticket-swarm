#!/usr/bin/env python3
"""Install ticket-swarm into Hermes Agent. Adds files and never overwrites a bot you already have.

  python3 install.py [--deliver discord] [--strong MODEL] [--fast MODEL]
  python3 install.py --add-senior [--strong MODEL]   for an older install: adds the strong builder for second attempts
  python3 install.py --add-reviewer [--strong MODEL] adds the bot for projects with "code_review" or "pr_review"
  python3 install.py --uninstall        moves everything it added aside; deletes nothing

By default every bot uses the model Hermes is set to. --strong is for the planner, checker and officer, --fast for the builder.
When the two differ, a second builder called `senior` is added. It uses the strong model and only gets work the first one failed at.
--deliver is where messages go: local (the default, saved by Hermes), or any target `hermes cron create --deliver` accepts.
"""

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HERMES = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
ROOT, BIN = Path.home() / ".hermes/swarm", Path.home() / ".local/bin/swarm"
REVIEWER = "swarm-reviewer"
FLAGS = ("--add-senior", "--add-reviewer", "--uninstall")
BOTS = {
    "planner": ("strong", 120, "high", ["cronjob"], ["work-items"]),
    "builder": ("fast", 200, "medium", ["cronjob", "messaging", "browser"], []),
    "senior": ("strong", 200, "medium", ["cronjob", "messaging", "browser"], []),  # the builder, on the strong model
    "checker": ("strong", 80, "medium", ["cronjob", "messaging"], []),
    REVIEWER: ("strong", 80, "high", ["cronjob", "messaging"], []),  # only with --add-reviewer
    "officer": (
        "strong",
        200,
        "high",
        [
            "web",
            "browser",
            "terminal",
            "code_execution",
            "delegation",
            "messaging",
            "cronjob",
            "computer_use",
            "vision",
            "image_gen",
            "tts",
            "memory",
        ],
        ["work-items"],
    ),
}


# Every tool a bot has is sent with every call, so each gets only what its job needs. Hermes adds the task board itself.
TOOLS = {
    "planner": "file, terminal, web, skills, todo",
    "builder": "file, terminal, web, skills, vision, todo",
    "senior": "file, terminal, web, skills, vision, todo",
    "checker": "file, terminal, web, browser, skills, vision, todo",
    REVIEWER: "file, terminal, todo",
    "officer": "file, kanban, skills, todo",  # no internet, no shell: it reads private code
}


def block(text, name):
    """One top-level block of the owner's Hermes config, as written."""
    m = re.search(rf"^{name}:.*?(?=^\S|\Z)", text, re.M | re.S)
    return m.group(0).rstrip() + "\n" if m else ""


def config(bot, main, model):
    _, turns, effort, off, skills = BOTS[bot]
    mine = block(main, "model")
    if model:
        mine, n = re.subn(r"^(\s+default:).*$", lambda m: f"{m.group(1)} {model}", mine, count=1, flags=re.M)
        if not n:
            sys.exit("Could not find model.default in the Hermes config, so --strong and --fast cannot be used.")
    out = (
        f"{mine}{block(main, 'plugins')}agent:\n  max_turns: {turns}\n  reasoning_effort: {effort}\n  disabled_toolsets: [{', '.join(off)}]\n"
        "memory:\n  memory_enabled: false        # each project keeps its own memory\n  user_profile_enabled: false\nworktree: false\n"
        "sessions:\n  auto_prune: true  # every card is a new session. Old ones are only needed to count tokens\n  retention_days: 30\n"
        f'terminal:\n  backend: local\n  cwd: "."\n  timeout: 600\nskills:\n  auto_load: [{", ".join(skills)}]\n  external_dirs:\n    - {ROOT}/skills\n'
        "compression:\n  enabled: true\n  threshold: 0.65\ntool_output:\n  max_bytes: 20000\nfallback_providers: []         # fail and pause; never fall back to a weaker model\n"
    )
    return out + f"platform_toolsets:\n  cli: [{TOOLS[bot]}]\n"


def model_in(text):
    m = re.search(r"^\s+default:\s*(\S+)", block(text, "model"), re.M)
    return m.group(1).strip("\"'") if m else ""


def add_bot(b, cfg, keys):
    to = HERMES / "profiles" / b
    shutil.copytree(HERE / "staged/profiles" / ("builder" if b == "senior" else b), to)
    for d in ("memories", "sessions", "logs", "cron", "scripts"):
        (to / d).mkdir()
    (to / "config.yaml").write_text(cfg)
    (to / ".ticket-swarm").write_text("")
    (to / ".env").touch(0o600)
    (to / ".env").write_text(keys)


def add_senior(model):
    to, old = HERMES / "profiles/senior", HERMES / "profiles/builder"
    if not (old / ".ticket-swarm").exists():
        sys.exit("ticket-swarm is not installed. Nothing was changed.")
    if to.exists():
        sys.exit(f"{to} already exists. Nothing was changed.")
    cfg = config("senior", (HERMES / "profiles/planner/config.yaml").read_text(), model)
    if model_in(cfg) == model_in((old / "config.yaml").read_text()):
        sys.exit(f"The builder already uses {model_in(cfg)}. Name a stronger one with --strong. Nothing was changed.")
    add_bot("senior", cfg, (old / ".env").read_text())
    print(f"Added. Second attempts now use {model_in(cfg)}. Restart Hermes: hermes gateway restart")


def add_reviewer(model):
    to, old = HERMES / "profiles" / REVIEWER, HERMES / "profiles/checker"
    if not (old / ".ticket-swarm").exists():
        sys.exit("ticket-swarm is not installed. Nothing was changed.")
    if to.exists():
        sys.exit(f"{to} already exists. Nothing was changed.")
    cfg = config(REVIEWER, (old / "config.yaml").read_text(), model)
    add_bot(REVIEWER, cfg, (old / ".env").read_text())
    print(
        f"Added. Code reviews will use {model_in(cfg)}.\n\nNext:\n  hermes gateway restart\n"
        '  put "code_review": true or "pr_review": true in the harness.json of a project\n  swarm resume'
    )


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(
            f"`{' '.join(cmd)}` failed: {(r.stderr or r.stdout).strip()[-300:]}\nUndo with: python3 install.py --uninstall"
        )
    return r.stdout


def uninstall():
    aside = HERMES / "archive" / f"ticket-swarm-{time.strftime('%Y%m%d-%H%M%S')}"
    aside.mkdir(parents=True)
    for f in [
        *(
            HERMES / "profiles" / b  # a copy ending in -docker is made for a project whose bots work in a container
            for x in BOTS
            for b in (x, f"{x}-docker")
            if (HERMES / "profiles" / b / ".ticket-swarm").exists()
        ),
        ROOT,
        BIN,
    ]:
        if f.exists():
            shutil.move(str(f), str(aside / f.name))
    print(f"Moved to {aside}. Restart Hermes: hermes gateway restart")


def main(a):
    if "-h" in a or "--help" in a:
        return print(__doc__)
    for k, x in enumerate(a):  # a misspelled option must not start a full install
        value = a[k - 1] in ("--deliver", "--strong", "--fast") if k else False
        takes = x in ("--deliver", "--strong", "--fast")
        if (
            x.startswith("-") == value
            or (takes and k + 1 == len(a))
            or (x.startswith("-") and not takes and x not in FLAGS)
        ):
            sys.exit(f"I do not understand `{' '.join(a)}`. Nothing was changed. See: python3 install.py --help")
    if "--uninstall" in a:
        return uninstall()
    opt = lambda k, d="": a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d  # noqa: E731
    if "--add-senior" in a:
        return add_senior(opt("--strong"))
    if "--add-reviewer" in a:
        return add_reviewer(opt("--strong"))
    if sys.version_info < (3, 9):
        sys.exit("Python 3.9 or newer is needed.")
    if HERMES != Path.home() / ".hermes":
        sys.exit("ticket-swarm expects Hermes in ~/.hermes. HERMES_HOME points somewhere else.")
    for tool in ("hermes", "git"):
        if not shutil.which(tool):
            sys.exit(f"Can't find `{tool}`. Nothing was changed.")
    if not (HERMES / "config.yaml").exists():
        sys.exit("Set up Hermes first with `hermes setup`. Nothing was changed.")
    main_cfg = (HERMES / "config.yaml").read_text()
    if not block(main_cfg, "model"):
        sys.exit("Hermes has no model set. Run `hermes setup` first. Nothing was changed.")
    made = {b: config(b, main_cfg, opt("--" + BOTS[b][0])) for b in BOTS if b != REVIEWER}
    if model_in(made["senior"]) == model_in(made["builder"]):
        del made["senior"]  # the same model twice would add nothing
    taken = [str(f) for f in [ROOT, *(HERMES / "profiles" / b for b in made)] if f.exists()]
    if taken:
        sys.exit("These already exist, so nothing was changed:\n  " + "\n  ".join(taken))

    env = HERMES / ".env"
    # model keys only: no chat tokens or other secrets are handed to the bots
    keys = (
        [x + "\n" for x in env.read_text().splitlines() if re.match(r"(export )?[A-Z0-9_]+(_API_KEY|_BASE_URL)=", x)]
        if env.exists()
        else []
    )

    ROOT.mkdir(parents=True)
    os.chmod(ROOT, 0o700)
    for f in [*HERE.glob("*.py"), HERE / "measure.sh", HERE / "ui-check.mjs", HERE / "README.md"]:
        if f.name != "install.py":
            shutil.copy2(f, ROOT / f.name)
    for d in ("skills", "security", "tests", "evals", "staged"):
        shutil.copytree(HERE / d, ROOT / d, ignore=shutil.ignore_patterns("__pycache__"))
    for d in ("projects", "proposed", "jobs"):
        (ROOT / d).mkdir()
    (ROOT / "source").write_text(str(HERE) + "\n")
    for b, cfg in made.items():
        add_bot(b, cfg, "".join(keys))
    (HERMES / "profiles/planner/scripts/swarm_tick.sh").write_text(
        '#!/bin/bash\nexec python3 -I "$HOME/.hermes/swarm/swarm.py" tick 2>&1\n'
    )
    BIN.parent.mkdir(parents=True, exist_ok=True)
    BIN.write_text('#!/bin/bash\nexec python3 -I "$HOME/.hermes/swarm/swarm.py" "$@"\n')
    BIN.chmod(BIN.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    run("hermes", "kanban", "boards", "create", "swarm-security", "--name", "Security audits")
    run(
        "hermes",
        "-p",
        "planner",
        "cron",
        "create",
        "every 2m",
        "--name",
        "swarm-tick",
        "--script",
        "swarm_tick.sh",
        "--no-agent",
        "--deliver",
        opt("--deliver", "local"),
    )
    print(
        "Installed, and everything is off.\n\nNext:\n  hermes gateway restart\n  swarm new my-app ~/code/my-app\n  swarm on my-app\n  swarm resume"
    )
    if str(BIN.parent) not in os.environ.get("PATH", "").split(":"):
        print(f"\nAdd {BIN.parent} to your PATH to use the `swarm` command.")


if __name__ == "__main__":
    main(sys.argv[1:])
