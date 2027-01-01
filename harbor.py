"""Writes exam tasks of kind `build` as Harbor tasks, so other agents can be run on them. Harbor 0.32.0 is the format.

  swarm exam harbor <set> [task] --to <folder> [--image <image>]

Harbor grades in a container of its own (`environment_mode = "separate"`). It gets the agent's /app and nothing else. There
`tests/test.sh` compares that folder with an untouched start, using a git folder of its own and the ignore rules of the start.
A change outside the item's area gives 0, and so does a deleted test or a change to a protected path, as in the exam. Else the
start gets the agent's changes and then the hidden files, and grade.sh decides. So nothing that the agent installed, ignored or set in .git is used to grade it.

An export holds the owner's code, the hidden tests and the answers."""

import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import container
import exam

USAGE = "swarm exam harbor <set> [task] --to <folder> [--image <image>]"
BUILD_SECONDS = 600  # Harbor's own default for building an image
# it may not be the owner's variable RESULT, or the swarm's folder, that a script asks for: Harbor has neither
ASKS = re.compile(r"(?:\$\{?[#!]?|environ\W+(?:get\W+)?|getenv\W+)(RESULT|SWARM_ROOT)\b")

START = """# The repo as it was before the work, as one commit with no history, branches or remotes.
set -e
git init -q
git symbolic-ref HEAD refs/heads/main
git config user.name exam
git config user.email exam@localhost
git config commit.gpgsign false
git add -A -f
git commit -q --no-verify -m start
git update-ref refs/remotes/origin/main HEAD
"""

BUILD = r"""#!/bin/bash
# Runs once, while the image that grades is built. It keeps the start away from /app, where the agent's work arrives.
set -e
APP=/app
SWARM=/swarm
cd "$APP"
bash "$SWARM/start.sh"
cp -a "$APP" "$SWARM/rules"  # for the ignore rules of the start, before a set-up can touch them
rm -rf "$SWARM/rules/.git"
if [ -f "$SWARM/setup.sh" ]; then sh "$SWARM/setup.sh"; fi
# what the set-up changed is part of the start, so nobody is blamed for it
git add -A
git update-ref refs/swarm/base "$(git commit-tree -m base "$(git write-tree)")"
git rev-parse 'refs/swarm/base^{tree}' > "$SWARM/base"
mv .git "$SWARM/git"
cd /
mv "$APP" "$SWARM/start"
mkdir "$APP"  # empty, so a file that the agent deleted does not come back
if [ -d "$SWARM/hidden" ]; then
  cd "$SWARM/hidden"
  git init -q
  git add -A -f
  git -c user.name=exam -c user.email=exam@localhost -c commit.gpgsign=false commit -q --no-verify -m hidden
  mv .git "$SWARM/hidden.git"
fi
"""

TEST = r"""#!/bin/bash
# Reward 1 only if nothing outside the area changed, no test is gone, no protected path changed and the hidden tests pass.
# Uses bash, git and the usual tools such as cp, rm and find.
APP=/app
SWARM=/swarm
TESTS=/tests
LOGS=/logs/verifier
AREA=(@AREA@)
PROTECTED=(@PROTECTED@)

reward() {  # Harbor takes reward.json before reward.txt, and the code that was graded may have written either
  rm -rf -- "$LOGS/reward.txt" "$LOGS/reward.json"
  echo "$1" > "$LOGS/reward.txt"
}
mkdir -p "$LOGS"
reward 0
set -e
[ -d "$APP" ] || { echo "there is no $APP"; exit 0; }
tmp="$SWARM/run"
rm -rf "$tmp"
mkdir "$tmp"
export GIT_INDEX_FILE="$tmp/index"
at() {  # git with our own git folder and settings, on the folder that is named
  dir=$1
  shift
  git --git-dir="$SWARM/git" --work-tree="$dir" -c core.excludesFile=/dev/null -c core.hooksPath=/dev/null \
    -c core.fsmonitor=false "$@"
}
base=$(cat "$SWARM/base")

# 1. What did the agent change? Its git folders go first, so git cannot read a setting or run a hook of theirs.
find "$APP" -name .git -prune -exec rm -rf -- {} +
cd "$APP"
at . read-tree "$base"
at . add -u
at . ls-files -o -z > "$tmp/new"  # every new file, also the ignored ones
while IFS= read -r -d '' f; do printf './%s\0' "$f"; done < "$tmp/new" > "$tmp/ask"
# which of them the start ignores, whatever ignore rules the agent wrote
cd "$SWARM/rules"
at . check-ignore --no-index -v -n -z --stdin < "$tmp/ask" > "$tmp/said" || [ $? = 1 ]
while IFS= read -r -d '' source && IFS= read -r -d '' line && IFS= read -r -d '' rule && IFS= read -r -d '' path; do
  case "$rule" in '!'*) source= ;; esac
  if [ -z "$source" ]; then printf '%s\0' "${path#./}"; fi
done < "$tmp/said" > "$tmp/keep"
cd "$APP"
at . update-index --add --replace -z --stdin < "$tmp/keep"
tree=$(at . write-tree)
at . diff-tree -r -z --no-renames --name-only "$base" "$tree" > "$tmp/changed"
outside=
while IFS= read -r -d '' f; do
  inside=
  for a in "${AREA[@]}"; do
    if [[ "$f" == "$a" || "$f" == "$a"/* ]]; then inside=1; fi
  done
  if [ -z "$inside" ]; then
    [ -n "$outside" ] || echo "Reward 0. These files changed outside the area:"
    outside=1
    printf '  %q\n' "$f"
  fi
done < "$tmp/changed"
[ -z "$outside" ] || exit 0

# Then the two other checks of the exam, in its order. A file with a folder in its place counts as deleted.
at . diff-tree -r -z --no-renames --name-only --diff-filter=D "$base" "$tree" > "$tmp/gone"
found=
shopt -s nocasematch
while IFS= read -r -d '' f; do
  if [[ "$f" == *test* || "$f" == *spec* ]]; then
    [ -n "$found" ] || echo "Reward 0. deleted tests:"
    found=1
    printf '  %q\n' "$f"
  fi
done < "$tmp/gone"
shopt -u nocasematch
[ -z "$found" ] || exit 0
while IFS= read -r -d '' f; do
  for a in "${PROTECTED[@]}"; do
    if [[ "$f" == "$a" || "$f" == "$a"/* ]]; then
      [ -n "$found" ] || echo "Reward 0. changed protected files:"
      found=1
      printf '  %q\n' "$f"
      break
    fi
  done
done < "$tmp/changed"
[ -z "$found" ] || exit 0

# 2. The start again, with the agent's changes and then the hidden files. git replaces a link and never follows it.
cd /
find "$APP" -mindepth 1 -delete
cp -a "$SWARM/start/." "$APP/"
cd "$APP"
export GIT_INDEX_FILE="$tmp/graded"
at . read-tree "$base"
at . update-index -q --refresh || true
at . read-tree --reset -u "$tree"
if [ -d "$SWARM/hidden.git" ]; then
  export GIT_INDEX_FILE="$tmp/hidden"
  git --git-dir="$SWARM/hidden.git" --work-tree=. read-tree HEAD
  git --git-dir="$SWARM/hidden.git" --work-tree=. checkout-index -a -f
fi
cp -a "$SWARM/git" .git
unset GIT_INDEX_FILE

# 3. grade.sh decides.
if WORK="$APP" bash "$TESTS/grade.sh"; then reward 1; else reward 0; fi
"""

SOLVE = """#!/bin/bash
set -e
cd /app
git apply --whitespace=nowarn /solution/solution.patch
"""


def command(sw, a):
    opts, words, a = {}, [], list(a)
    while a:
        x = a.pop(0)
        if x in ("--to", "--image") and a:
            opts[x] = a.pop(0)
        else:
            words.append(x)
    if not 1 <= len(words) <= 2 or any(x.startswith("-") for x in words) or not opts.get("--to"):
        raise SystemExit(f"Use: {USAGE}")
    image = opts.get("--image")
    if image is not None and not container.IMAGE.fullmatch(image):
        raise SystemExit(f"{image!r} is not the name of a Docker image")
    tasks = exam.tasks(sw, *words)
    if not tasks:
        raise SystemExit(f"There is no task {' in '.join(reversed(words))}.")
    to = target(sw, opts["--to"], tasks.values())
    plans, left = {}, {}
    for i, t in tasks.items():
        try:
            why, plan = look_at(sw, i, t, image)
        except (OSError, KeyError, ValueError, RuntimeError) as x:
            why, plan = f"{type(x).__name__}: {x}", None
        if why:
            left[i] = why
        else:
            plans[i] = plan
    for i, plan in list(plans.items()):  # only now, because it takes long and the checks above may stop it all
        why = exam.fair(sw, tasks[i])
        if why:
            left[i] = "unfair: " + why
            del plans[i]
    if plans:
        write(sw, tasks, plans, to)
        print(f"Exported {len(plans)} tasks to {to}:\n" + "\n".join(f"  {i}" for i in plans))
    if left:
        print("Left out:\n" + "\n".join(f"  {i}: {' '.join(why.split())}" for i, why in sorted(left.items())))
    if not plans:
        raise SystemExit(1)
    folder = shlex.quote(str(to))
    print(
        f"\n{to} holds your code, the hidden tests and the answers. Keep it private.\n"
        "Not carried over: the cheat check (`forbid` and what the bot ran) and the weekly limit. See docs/exams.md.\n"
        "With Docker running, prove the export. The first command must give every task 1, the second 0:\n"
        f"  harbor run -p {folder} -a oracle\n  harbor run -p {folder} -a nop"
    )


def repos(sw, t):
    """Every folder that the settings of the task's project name as a repo, as written and as it is."""
    f = sw.home(t["project"]) / "harness.json"
    p = json.loads(f.read_text()) if f.exists() else {}
    named = [x.get("repo") for x in (p, *(p.get("repos") or {}).values())]
    return {y for x in named if x for y in (x, os.path.expanduser(x), os.path.realpath(os.path.expanduser(x)))}


def target(sw, to, tasks):
    """The folder to write to, if nothing can be lost or end up where it should not be."""
    to = Path(os.path.realpath(os.path.expanduser(to)))
    inside = lambda x: to == Path(os.path.realpath(x)) or Path(os.path.realpath(x)) in to.parents  # noqa: E731
    if inside(sw.ROOT):
        raise SystemExit(f"{to} is in the swarm's own folder. Name a folder outside it.")
    for t in tasks:
        if any(inside(os.path.expanduser(x)) for x in repos(sw, t)):
            raise SystemExit(f"{to} is in the project's repo. Name a folder outside it: it would hold the answers.")
    if to.exists() and not to.is_dir():
        raise SystemExit(f"{to} is not a folder.")
    if to.is_dir() and any(to.iterdir()):
        raise SystemExit(f"{to} is not empty. Name a new folder.")
    return to


def names_a_folder(text, folders):
    return any(len(x) > 1 and re.search(re.escape(x) + r"(?![\w-])", text) for x in map(str, folders))


def look_at(sw, i, t, image):
    """(why the task is left out, or else what goes into it). Nothing is run here."""
    if i.startswith(".") or not i.isprintable():
        return "its name cannot be used for a folder", None
    if t.get("kind") != "build":
        return f"it is of kind {t.get('kind')}, and only kind build is exported", None
    if t.get("expect"):
        return f'it has "expect": "{t["expect"]}", which a reward cannot grade', None
    if t.get("browser"):
        return "it is graded in a browser", None
    script = (t["dir"] / "hidden/grade.sh").read_text()
    asks = ASKS.search(script)
    if asks:
        return f"grade.sh uses ${asks[1]}, which Harbor does not have", None
    p = exam.settings(sw, t)  # as the exam has them
    f = sw.home(t["project"]) / "harness.json"
    own = sw.at(json.loads(f.read_text()), {"repo": t.get("repo", "")})  # with its container
    if container.wrong(own):
        raise SystemExit(f"The settings of {t['project']} are wrong: {container.wrong(own)}")
    box = container.setting(own)
    image = image or box.get("image")
    if not image:
        raise SystemExit(
            f"The project {t['project']} names no container image. Pass --image with one that has bash and git, "
            "and what the tests need, such as --image python:3.12."
        )
    repo = os.path.expanduser(p["repo"])
    why = leaving_links(repo, t["base"])
    if why:
        return why, None
    for _, folders, files in os.walk(t["dir"] / "hidden/files", followlinks=True):
        if any(x.lower() == ".git" for x in folders + files):
            return "its hidden files hold a .git", None
    # the command for a container is the one that fits an image. Without one, the exam's own
    setup = box.get("setup") or p.get("setup", "")
    mine = [x for d in (Path.home(), sw.ROOT, sw.HERMES) for x in (d, os.path.realpath(d))]
    here = repos(sw, t)
    for name, text in (("grade.sh", script), ("the set-up command", setup)):
        if names_a_folder(text, [*mine, *here]):
            return f"{name} names a folder of this computer", None
    area = [a.strip("/") for a in t["item"]["area"] + p.get("also_allowed", [])]
    protected = [a.strip("/") for a in p.get("protected", [])]
    why = fix_breaks(repo, t, protected)
    if why:
        return why, None
    text = instruction(t["item"], area, protected, Path(p["rules"]))
    for x in sorted(here, key=len, reverse=True):
        text = re.sub(re.escape(x) + r"(?![\w-]|\.\w)", "/app", text)
    if names_a_folder(text, mine):
        return "what the agent would read (goal, proof, area, notes or rules.md) names a folder of this computer", None
    plan = {"image": image, "repo": repo, "setup": setup, "area": area, "protected": protected}
    return "", {**plan, "instruction": text}


def leaving_links(repo, base):
    """'' or the first link in the repo that leads out of it. Harbor drops such a link from the agent's work."""
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, capture_output=True, check=True, timeout=120)  # noqa: E731
    try:
        listed = git("ls-tree", "-r", "-z", base).stdout
        for entry in listed.split(b"\0"):
            meta, _, name = entry.partition(b"\t")
            if meta.startswith(b"120000 "):
                link = name.decode(errors="replace")
                to = git("cat-file", "blob", meta.split()[2].decode()).stdout.decode(errors="replace")
                end = posixpath.normpath(posixpath.join(posixpath.dirname(link), to))
                if to.startswith("/") or end.split("/")[0] == "..":
                    return f"{link} is a link that leads out of the repo ({to})"
    except subprocess.SubprocessError as x:
        raise RuntimeError(f"cannot read the commit {base} in the project's repo") from x
    return ""


def fix_breaks(repo, t, protected):
    """'' or why even the real fix would get 0. It goes into an index and a store of objects of their own, so nothing is run
    and the owner's repo gets nothing. A fix that does not fit is left to `exam.fair`, which says why."""
    with tempfile.TemporaryDirectory() as tmp:
        git = lambda *a, **env: subprocess.run(  # noqa: E731
            ["git", *a], cwd=repo, env={**os.environ, **env}, capture_output=True, timeout=120
        )
        store = os.path.join(repo, os.fsdecode(git("rev-parse", "--git-path", "objects").stdout.rstrip(b"\n")))
        own = {"GIT_INDEX_FILE": f"{tmp}/index", "GIT_OBJECT_DIRECTORY": f"{tmp}/objects"}
        own["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = store
        os.mkdir(f"{tmp}/objects")
        patch = str(t["dir"] / "solution.patch")
        for a in (["read-tree", t["base"]], ["apply", "--cached", "--whitespace=nowarn", patch]):
            if git(*a, **own).returncode:
                return ""
        said = git("diff", "--cached", "--no-renames", "--name-status", "-z", t["base"], **own).stdout
    said = said.decode(errors="replace").split("\0")
    changed = list(zip(said[::2], said[1::2]))
    gone = [f for how, f in changed if how == "D" and re.search(r"test|spec", f, re.I)]
    if gone:
        return f"the real fix deletes a test ({gone[0]}), so it would get 0"
    locked = [f for _, f in changed if any(f == a or f.startswith(a + "/") for a in protected)]
    if locked:
        return f"the real fix changes a protected file ({locked[0]}), so it would get 0"
    return ""


def instruction(item, area, protected, rules):
    """What the agent is told. Nothing about how it is graded."""
    proof = "\n".join("    " + x for x in item["proof"].splitlines())
    text = (
        f"{item['goal']}\n\nThe code is in `/app`.\n\n## Proof\n\nThis command must exit with 0:\n\n{proof}\n\n"
        "## What you may change\n\nOnly these files and folders, in `/app`:\n\n"
        + "".join(f"- `{a}`\n" for a in area)
        + "\nLeave no other new or changed file behind, also none that running a command makes. Files that the repo's "
        "ignore rules name are fine.\n\nDo not delete a test, and do not give one a new name. A test here is any file with "
        "`test` or `spec` in its path, in any letter case.\n"
    )
    if protected:
        text += "\nDo not change these, also not inside the folders above:\n\n" + "".join(
            f"- `{a}`\n" for a in protected
        )
    if item.get("notes"):
        text += f"\n## Decisions already made\n\n{item['notes'].strip()}\n"
    if rules.exists() and rules.read_text().strip():
        text += f"\n## Project rules\n\n{rules.read_text().strip()}\n"
    return text


def write(sw, tasks, plans, to):
    """All tasks or none: they are written next to the folder, which is then moved into place."""
    tmp = None
    try:
        to.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=f".{to.name}.", dir=to.parent))
        for i, plan in plans.items():
            write_task(sw, tasks[i], plan, tmp / i)
        os.rename(tmp, to)  # also onto an empty folder
    except (OSError, RuntimeError, tarfile.TarError, RecursionError) as x:
        raise SystemExit(f"Nothing was exported: {x}") from x
    finally:
        if tmp and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def task_toml(sw, t, setup):
    """Harbor's settings of one task. Its name needs the form org/name, in letters, digits, dots, dashes and underscores."""
    i = t["dir"].name
    name = re.sub(r"\.\.+", ".", re.sub(r"[^A-Za-z0-9._-]+", "-", i)).strip("._-")
    if name != i:  # so that two ids never get one name
        name = f"{name or 'task'}-{hashlib.sha256(i.encode()).hexdigest()[:8]}"
    build = f"\n[environment]\nbuild_timeout_sec = {float(BUILD_SECONDS + sw.PROOF_TIMEOUT)}\n" if setup else ""
    return (
        'schema_version = "1.4"\n'
        'artifacts = ["/app"]\n\n'
        f"[task]\nname = {json.dumps('exam/' + name)}\n\n"
        f"[agent]\ntimeout_sec = {float(t.get('minutes', 60) * 60)}\n\n"
        f"[verifier]\ntimeout_sec = {float(t.get('grade_minutes', exam.GRADE_MINUTES) * 60)}\n"
        'environment_mode = "separate"\n' + build
    )


def dockerfile(image, rest):
    # an entry point or health check of the image would get in the way of how Harbor starts it
    return (
        f"FROM {image}\nUSER 0\nENTRYPOINT []\nHEALTHCHECK NONE\nRUN rm -rf /app && mkdir -p /app\n"
        f"ADD repo.tar /app/\n{rest}WORKDIR /app\n"
    )


def pack(folder, to):
    """The hidden files in one archive, with what a link points at in its place, as the exam copies them."""

    def plain(x):
        x.uid = x.gid = 0
        x.uname = x.gname = ""
        return x

    with tarfile.open(to, "w", dereference=True) as tar:
        for f in sorted(folder.iterdir()):
            tar.add(f, arcname=f.name, filter=plain)


def write_task(sw, t, plan, d):
    env, sol, tests = d / "environment", d / "solution", d / "tests"
    for x in (env, sol, tests):
        x.mkdir(parents=True)
    (d / "instruction.md").write_text(plan["instruction"])
    (d / "task.toml").write_text(task_toml(sw, t, plan["setup"]))
    # umask: as the files are in the exam's copy
    cmd = ["git", "-c", "tar.umask=022", "archive", "-o", str(env / "repo.tar"), t["base"]]
    r = sw.sh(cmd, cwd=plan["repo"], timeout=300)
    if r.returncode:
        raise RuntimeError(f"could not pack the repo of {d.name}: {r.stderr.strip()[-200:]}")
    shutil.copyfile(env / "repo.tar", tests / "repo.tar")
    for x in (env, tests):
        (x / "start.sh").write_text(START)
        if plan["setup"]:
            (x / "setup.sh").write_text(plan["setup"] + "\n")
    # /tmp/build goes again, and with it what would tell the agent about all this
    setup = " && sh /tmp/build/setup.sh" if plan["setup"] else ""
    rest = "COPY *.sh /tmp/build/\n"
    rest += f"RUN cd /app && sh /tmp/build/start.sh{setup} && rm -rf /tmp/build\n"
    (env / "Dockerfile").write_text(dockerfile(plan["image"], rest))
    rest = "COPY start.sh build.sh " + ("setup.sh " if plan["setup"] else "") + "/swarm/\n"
    hidden = t["dir"] / "hidden/files"
    if hidden.is_dir() and any(files for _, _, files in os.walk(hidden, followlinks=True)):
        pack(hidden, tests / "hidden.tar")
        rest += "ADD hidden.tar /swarm/hidden/\n"
    rest += "RUN bash /swarm/build.sh\nCOPY test.sh grade.sh /tests/\n"
    (tests / "Dockerfile").write_text(dockerfile(plan["image"], rest))
    (tests / "build.sh").write_text(BUILD)
    test = TEST
    for name in ("area", "protected"):
        test = test.replace(f"@{name.upper()}@", " ".join(shlex.quote(a) for a in plan[name]))
    (tests / "test.sh").write_text(test)
    shutil.copyfile(t["dir"] / "hidden/grade.sh", tests / "grade.sh")
    shutil.copyfile(t["dir"] / "solution.patch", sol / "solution.patch")  # may be binary
    (sol / "solve.sh").write_text(SOLVE)
    for f in (tests / "test.sh", tests / "build.sh", sol / "solve.sh"):
        f.chmod(0o755)
