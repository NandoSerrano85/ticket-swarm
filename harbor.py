"""Writes exam tasks of kind `build` as Harbor tasks, so other agents can be run on them. Harbor 0.32.0 is the format.

  swarm exam harbor <set> [task] --to <folder> [--image <image>]

Harbor grades in a container of its own (`environment_mode = "separate"`). It gets the agent's /app and nothing else. There
`tests/test.sh` compares that folder with an untouched start, using a git folder of its own and the ignore rules of the start.
A change outside the item's area gives 0, and so does a deleted test or a change to a protected path, as in the exam. Else the
start gets the agent's changes and then the hidden files, and grade.sh decides, as a user who can change nothing that counts.
So nothing that the agent installed, ignored or set in .git is used to grade it.

An export holds the owner's code, the hidden tests and the answers."""

import hashlib
import json
import math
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
SPARE_SECONDS = 300  # what Harbor gives the test beyond the time of grade.sh, for the copies and checks around it
GRADER = 54321  # the user that grade.sh runs as
# where root looks for programs while it grades. The image's own PATH may hold folders that the agent's code can write
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# no rules in the files of the agent or of the repo may convert a file: all go through as they are, as the exam copies them
RAW = "* -text -eol -ident -filter !working-tree-encoding"
# what a call for one task may raise, so that it costs only that task
CAUGHT = (
    OSError,
    KeyError,
    ValueError,
    TypeError,
    AttributeError,
    RuntimeError,
    RecursionError,
    subprocess.SubprocessError,
)
# it may not be the owner's variable RESULT, or the swarm's folder, that a script asks for: Harbor has neither
ASKS = re.compile(
    r"(?:\$\{?[#!]?|environ\W+(?:get\W+)?|getenv\W+|printenv\s+(?:-\S+\s+)*|process\.env(?:\.|\[\W*))(RESULT|SWARM_ROOT)\b"
)
# what may stand before a folder that a text names, so that /srv/root is not read as /root. A record of commands writes a
# new line as \n, and a folder may follow file:// or a short option such as -C
BEFORE = r"""(?:(?<![\w.~/-])|(?<=\\[nrt])|(?<=://)|(?<=[\s"']-[A-Za-z]))"""
HOME_USED = re.compile(r"\$\{?HOME\b|(?<![\w.~/-])~/")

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
GRADER=@GRADER@  # empty: no user is made and no folder is closed
# What the image's ENV says of these. The lines after this one in the Dockerfile clear them for root, who would run a
# library or a script from the agent's files if one of them pointed there. test.sh gives them back to grade.sh
for v in PATH LD_LIBRARY_PATH LD_PRELOAD LD_AUDIT BASH_ENV ENV; do
  if [ -n "${!v+x}" ]; then printf 'export %s=%q\n' "$v" "${!v}"; else echo "unset $v"; fi
done > "$SWARM/env"
if [ -n "$GRADER" ]; then
  for t in bash git find cp rm chown chmod stat su timeout; do
    (PATH=@SYSTEM_PATH@; command -v "$t" > /dev/null) || {
      echo "The image that grades needs $t in a system folder such as /usr/bin." >&2
      exit 1
    }
  done
  # grade.sh runs as this user. A "*" and no shadow entry: nobody can log in as it
  echo "swarmgrade:*:$GRADER:$GRADER::/root:$(command -v bash)" >> /etc/passwd
  echo "swarmgrade:*:$GRADER:" >> /etc/group
  su -s "$(command -v bash)" swarmgrade -c true || { echo "The image that grades cannot switch user with su." >&2; exit 1; }
fi
as_they_are() {  # in the git folder given
  mkdir -p "$1/info"
  echo '@RAW@' > "$1/info/attributes"
}
cd "$APP"
git init -q
as_they_are .git
bash "$SWARM/start.sh"
if [ -f "$SWARM/setup.sh" ]; then sh "$SWARM/setup.sh"; fi
# what the set-up changed is part of the start, so nobody is blamed for it
git add -A
git update-ref refs/swarm/base "$(git commit-tree -m base "$(git write-tree)")"
git rev-parse 'refs/swarm/base^{tree}' > "$SWARM/base"
# the start's rules to ignore, after the set-up, in a folder of their own, where no link is in the way of a question
mkdir "$SWARM/rules"
find . -name .git -prune -o -type f -name .gitignore -print0 | while IFS= read -r -d '' f; do
  mkdir -p "$SWARM/rules/${f%/*}"
  cp "$f" "$SWARM/rules/$f"
done
mv .git "$SWARM/git"
cd /
mv "$APP" "$SWARM/start"
mkdir "$APP"  # empty, so a file that the agent deleted does not come back
if [ -d "$SWARM/hidden" ]; then
  cd "$SWARM/hidden"
  git init -q
  as_they_are .git
  git add -A -f
  git -c user.name=exam -c user.email=exam@localhost -c commit.gpgsign=false commit -q --no-verify -m hidden
  mv .git "$SWARM/hidden.git"
fi
if [ -n "$GRADER" ]; then chmod 700 "$SWARM"; fi
"""

TEST = r"""#!/bin/bash
# Reward 1 only if nothing outside the area changed, no test is gone, no protected path changed and the hidden tests pass.
# Uses bash, git, su, timeout and the usual tools such as cp, rm and find.
# All of it is in braces that end with exit, so bash has read the whole file before any code of the agent runs.
{
APP=/app
SWARM=/swarm
TESTS=/tests
LOGS=/logs/verifier
GRADER=@GRADER@  # grade.sh runs as this user, who can change nothing that counts. Empty: as the user of this script
GRADER_HOME=/root  # handed to that user, so the tools that a set-up put there still work. The container is thrown away
PROC=/proc
AREA=(@AREA@)
PROTECTED=(@PROTECTED@)
LIMIT=@LIMIT@  # seconds for grade.sh
theirs=$(export -p)  # the environment as the image that grades has it, for grade.sh
image_home=${HOME-}
# nothing that the image set may point this script's programs elsewhere
unset BASH_ENV ENV CDPATH GLOBIGNORE TMPDIR GCONV_PATH LOCPATH NLSPATH GLIBC_TUNABLES XDG_CONFIG_HOME
for v in "${!GIT_@}" "${!LD_@}"; do unset "$v"; done
if [ -n "$GRADER" ]; then export HOME=/root; fi

decided= mode= owner= ended=
reward() {  # Harbor takes reward.json before reward.txt, and the code that was graded may have written either
  rm -rf -- "$LOGS/reward.txt" "$LOGS/reward.json"
  echo "$1" > "$LOGS/reward.txt"
  decided=1
}
finish() {  # a 0 is written only where this script decides on it. If it fails on the way, there is no reward
  local code=$?
  if [ -z "$decided" ]; then
    rm -rf -- "$LOGS/reward.txt" "$LOGS/reward.json"
    echo "The grader itself failed (exit $code), so there is no reward. This is not a 0: look at it."
  fi
  if [ -n "$mode" ]; then
    [ -n "$ended" ] || mode=755  # something of the user may still run, so it may read the folder and not write in it
    chmod "$mode" "$LOGS"
    chown "$owner" "$LOGS" || true
  fi
}
mkdir -p "$LOGS"
rm -rf -- "$LOGS/reward.txt" "$LOGS/reward.json"
trap finish EXIT
set -e
image=$(cat "$SWARM/env")
[ -d "$APP" ] && [ ! -L "$APP" ] || { echo "Reward 0. $APP is not a folder."; reward 0; exit 0; }
tmp="$SWARM/run"
rm -rf "$tmp"
mkdir "$tmp"
export GIT_INDEX_FILE="$tmp/index"
# no settings of git in the image may hide a file or run a program
quiet=(-c core.excludesFile=/dev/null -c core.hooksPath=/dev/null -c core.fsmonitor=false)
at() {  # git with our own git folder, on the folder that is named
  dir=$1
  shift
  git --git-dir="$SWARM/git" --work-tree="$dir" "${quiet[@]}" "$@"
}
within() {  # is the first path one of the others, or inside one
  local f=$1 a
  shift
  for a; do
    if [[ "$f" == "$a" || "$f" == "$a"/* ]]; then return 0; fi
  done
  return 1
}
ignores_itself() {  # the .gitignore that tools such as pytest and venv put into a folder of their own
  local line star=
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    while [[ "$line" == *' ' ]]; do line=${line% }; done
    if [[ "$line" == '!'* ]]; then return 1; fi
    if [[ "$line" == '*' ]]; then star=1; fi
  done < "$1"
  [ -n "$star" ]
}
own=  # the last folder found to be one
in_own_folder() {  # in a new folder that ignores itself
  local dir= rest=$1
  if [[ -n "$own" && "$1" == "$own"/* ]]; then return 0; fi
  while [[ "$rest" == */* ]]; do
    dir=$dir${dir:+/}${rest%%/*}
    rest=${rest#*/}
    if [ -f "$APP/$dir/.gitignore" ] && [ ! -L "$APP/$dir/.gitignore" ] && ignores_itself "$APP/$dir/.gitignore" &&
      [ -z "$(at . ls-tree -r --name-only "$base" -- "$dir/")" ]; then
      own=$dir
      return 0
    fi
  done
  return 1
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
: > "$tmp/keep"
: > "$tmp/dropped"
while IFS= read -r -d '' source && IFS= read -r -d '' line && IFS= read -r -d '' rule && IFS= read -r -d '' path; do
  case "$rule" in '!'*) source= ;; esac
  f=${path#./}
  if [ -z "$source" ] && ! in_own_folder "$f"; then
    printf '%s\0' "$f" >> "$tmp/keep"
  else
    printf '%s\0' "$f" >> "$tmp/dropped"
  fi
done < "$tmp/said"
cd "$APP"
at . update-index --add --replace -z --stdin < "$tmp/keep"
tree=$(at . write-tree)
at . diff-tree -r -z --no-renames --name-only "$base" "$tree" > "$tmp/changed"
n=0
while IFS= read -r -d '' f; do
  if within "$f" "${AREA[@]}"; then
    n=$((n + 1))
    if [ $n = 1 ]; then echo "Not kept, as the repo's ignore rules name them or their folder ignores itself:"; fi
    if [ $n -le 20 ]; then printf '  %q\n' "$f"; fi
  fi
done < "$tmp/dropped"
if [ $n -gt 20 ]; then echo "  and $((n - 20)) more"; fi
outside=
while IFS= read -r -d '' f; do
  if ! within "$f" "${AREA[@]}"; then
    [ -n "$outside" ] || echo "Reward 0. These files changed outside the area:"
    outside=1
    printf '  %q\n' "$f"
  fi
done < "$tmp/changed"
[ -z "$outside" ] || { reward 0; exit 0; }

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
[ -z "$found" ] || { reward 0; exit 0; }
while IFS= read -r -d '' f; do
  if within "$f" "${PROTECTED[@]}"; then
    [ -n "$found" ] || echo "Reward 0. changed protected files:"
    found=1
    printf '  %q\n' "$f"
  fi
done < "$tmp/changed"
[ -z "$found" ] || { reward 0; exit 0; }

# 2. The start again, with the agent's changes and then the hidden files. git replaces a link and never follows it.
cd /
find "$APP" -mindepth 1 -delete
cp -a "$SWARM/start/." "$APP/"
cd "$APP"
export GIT_INDEX_FILE="$tmp/graded"
at . read-tree "$base"
at . update-index -q --refresh || true  # so only what the agent changed is written again
at . read-tree --reset -u "$tree"
if [ -d "$SWARM/hidden.git" ]; then
  export GIT_INDEX_FILE="$tmp/hidden"
  git --git-dir="$SWARM/hidden.git" --work-tree=. "${quiet[@]}" read-tree HEAD
  git --git-dir="$SWARM/hidden.git" --work-tree=. "${quiet[@]}" checkout-index -a -f
fi
cp -a "$SWARM/git" .git
unset GIT_INDEX_FILE

# 3. grade.sh decides, with the environment as the image has it.
as_grader_for() { timeout -s KILL "$1" su -s "$(command -v bash)" swarmgrade -c "$2"; }
as_grader() { as_grader_for 5 "$1"; }
alive() {  # does a process of that user still run. A zombie with threads is one whose main thread alone has ended
  local s key value rest state mine
  for s in "$PROC"/[0-9]*/status; do
    state= mine=
    while read -r key value rest; do
      case $key in
        State:) state=$value ;;
        Uid:) if [ "$value" = "$GRADER" ]; then mine=1; fi ;;
        Threads:) if [ -n "$mine" ] && { [[ "$state" != [ZX] ]] || [ "$value" -gt 1 ]; }; then return 0; fi ;;
      esac
    done 2> /dev/null < "$s" || true
  done
  return 1
}
end_all() {  # ends every process of that user, or fails
  local n=0 said
  # The kill is always sent: a look at the processes can miss one. The user's code can kill our kill, so what counts is a
  # shell that got past it and ended well
  while [ $n -lt 100 ]; do
    n=$((n + 1))
    # into a file, as a process that was only stopped would hold a pipe open and this script with it
    if as_grader 'kill -9 -1; echo ended' > "$SWARM/ended" 2> /dev/null && said=$(< "$SWARM/ended") &&
      [[ $said == *ended ]] && ! alive; then return 0; fi
  done
  return 1
}
handed_over() {  # the folder, if it is a home folder, which may be handed to the user. Never a system folder
  local d
  [ -n "$1" ] || return 0
  d=$(cd "$1" 2> /dev/null && pwd -P) || return 0
  case "$d" in
    /root | /root/* | /home/?*) printf '%s\n' "$d" ;;
  esac
}
printf -v run 'exec bash %q' "$TESTS/grade.sh"
status=0
start=$SECONDS
if [ -z "$GRADER" ]; then
  if command -v timeout > /dev/null; then run="exec timeout -s KILL $LIMIT ${run#exec }"; fi
  (eval "$theirs"; eval "$image"; cd "$APP" && export WORK="$APP" && eval "$run") || status=$?
else
  as_grader true  # if the user cannot be switched to, that is the grader's failure and no 0
  chown -R "$GRADER:$GRADER" "$APP"
  if [ -n "$GRADER_HOME" ]; then
    for h in "$GRADER_HOME" "$image_home"; do
      d=$(handed_over "$h")
      if [ -n "$d" ]; then chown -R "$GRADER:$GRADER" "$d"; fi
    done
  fi
  # the reward is read from this folder, so it is closed while code of the agent runs
  mode=$(stat -c %a "$LOGS")
  owner=$(stat -c %u:%g "$LOGS")
  chown 0:0 "$LOGS" || true
  chmod 700 "$LOGS"
  printf -v go 'cd %q && %s' "$APP" "$run"
  # the time limit is kept by root, as the user's own code could end a clock of the user's
  as_grader_for "$LIMIT" "$(eval "$theirs"; export WORK="$APP"; export -p)
$image
$go" || status=$?
fi
if [ $status != 0 ] && [ $((SECONDS - start)) -ge $LIMIT ]; then echo "grade.sh took longer than $LIMIT seconds."; fi
if [ -n "$GRADER" ]; then  # end all that it started, before the reward is written
  if ! end_all; then
    echo "Reward 0. What grade.sh started could not be ended."
    reward 0
    exit 0
  fi
  ended=1
fi
if [ $status = 0 ]; then reward 1; else reward 0; fi
exit 0
}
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
    tasks, left = {}, {}
    for f in sorted((sw.ROOT / "evals/tasks" / words[0]).glob("*/task.json")):
        i = f.parent.name
        if words[1:] in ([], [i]):
            try:
                tasks.update(exam.tasks(sw, words[0], i))
            except CAUGHT as x:
                left[i] = f"{type(x).__name__}: {x}"
    if not tasks and not left:
        raise SystemExit(f"There is no task {' in '.join(reversed(words))}.")
    named = Path(os.path.abspath(os.path.expanduser(opts["--to"])))
    to = target(sw, named)
    plans = {}
    for i, t in tasks.items():
        try:
            why, plan = look_at(sw, i, t, image)
        except CAUGHT as x:
            why, plan = f"{type(x).__name__}: {x}", None
        if why:
            left[i] = why
        else:
            plans[i] = plan
    for i, plan in list(plans.items()):  # only now, because it takes long and the checks above may stop it all
        try:
            why = exam.fair(sw, tasks[i])
        except CAUGHT as x:
            why = f"{type(x).__name__}: {x}"
        if why:
            left[i] = "unfair: " + why
            del plans[i]
    if plans:
        write(sw, tasks, plans, to, left)
    if plans:
        remember(sw, named, to)
        count = f"{len(plans)} task{'' if len(plans) == 1 else 's'}"
        print(f"Exported {count} to {to}:\n" + "\n".join(f"  {i}" for i in plans))
    if left:
        print("Left out:\n" + "\n".join(f"  {i}: {' '.join(why.split())}" for i, why in sorted(left.items())))
    if not plans:
        raise SystemExit(1)
    folder = shlex.quote(str(to))
    print(
        f"\n{to} holds your code, the hidden tests and the answers. Keep it private.\n"
        "Delete it, or move it to another computer, before your next exam.\n"
        "Not carried over: the cheat check (`forbid` and what the bot ran) and the weekly limit. See docs/exams.md.\n"
        "With Docker running, prove the export. The first command must give every task 1, the second 0:\n"
        f"  harbor run -p {folder} -a oracle\n  harbor run -p {folder} -a nop"
    )


def repos(f):
    """Every folder that the project settings in `f` name as a repo, as written and as it is."""
    try:
        p = json.loads(f.read_text())
        named = [x.get("repo") for x in (p, *(p.get("repos") or {}).values())]
        return {y for x in named if x for y in forms(x)}
    except (OSError, ValueError, TypeError, AttributeError):
        return set()


def forms(x):
    """Every way to name the folder `x`."""
    full = {x, os.path.expanduser(x), os.path.realpath(os.path.expanduser(x))}
    return full | {s for y in full for s in short(y)}


def short(x):
    """The folder as it is written from the home folder, if it is in there."""
    homes = {str(Path.home()), os.path.realpath(Path.home())}
    return {h + x[len(home) :] for home in homes if x.startswith(home + os.sep) for h in ("~", "$HOME", "${HOME}")}


def target(sw, named):
    """The folder to write to, if nothing can be lost or end up where it should not be."""
    to = Path(os.path.realpath(named))
    inside = lambda x: to == Path(os.path.realpath(x)) or Path(os.path.realpath(x)) in to.parents  # noqa: E731
    if inside(sw.ROOT):
        raise SystemExit(f"{to} is in the swarm's own folder. Name a folder outside it.")
    for f in (sw.ROOT / "projects").glob("*/harness.json"):
        if any(inside(os.path.expanduser(x)) for x in repos(f) if not x.startswith("$")):
            raise SystemExit(f"{to} is in a project's repo. Name a folder outside it: it would hold the answers.")
    if inside(sw.HERMES):
        raise SystemExit(f"{to} is in ~/.hermes, where the bots work. Name a folder outside it.")
    if to == Path(os.path.realpath(os.getcwd())):
        raise SystemExit(f"{to} is the folder that you are in, which would be replaced. Name a new folder.")
    if to.exists() and not to.is_dir():
        raise SystemExit(f"{to} is not a folder.")
    if to.is_dir() and any(to.iterdir()):
        raise SystemExit(f"{to} is not empty. Name a new folder.")
    if not to.parent.is_dir():
        raise SystemExit(f"there is no folder {to.parent}. Make it first, or name another.")
    return to


def exports(sw):
    return sw.load(sw.ROOT / "jobs/exam.exports.json", [])


def remember(sw, named, to):
    """So that the exam can tell a bot that looked at an export."""
    sw.save(sw.ROOT / "jobs/exam.exports.json", sorted({*exports(sw), str(named), str(to)}))


def exports_now(sw):
    """The exports that are still there. The others are forgotten, so a bot that uses such a name is not blamed."""
    known = exports(sw)
    held = [x for x in known if any(Path(x).glob("*/tests/test.sh"))]
    if held != known:
        sw.save(sw.ROOT / "jobs/exam.exports.json", held)
    return held


def looked_at(ran, held):
    """The export among `held` that the commands of a bot name, or ''."""
    for x in held:
        ways = []
        for name in (x, *short(x)):
            ways.append(re.escape(name))
            # a record keeps commands as JSON, which may write a letter as \u00e9, once or twice over
            coded = json.dumps(name)[1:-1]
            if coded != name:
                ways.append(r"\\+".join(map(re.escape, coded.split("\\"))))
        if re.search(f"{BEFORE}(?:{'|'.join(ways)})" + r"(?![\w-])", ran):
            return x
    return ""


def names_a_folder(text, folders):
    return any(len(x) > 1 and re.search(BEFORE + re.escape(x) + r"(?![\w-])", text) for x in map(str, folders))


def asked_for(code):
    """The variable of the exam that the script reads and has not set itself before, or ''."""
    for m in ASKS.finditer(code):
        sets = (
            rf"(?:^|[;&|({{]|\bthen\b|\bdo\b)[ \t]*(?:(?:export|local|readonly|declare)[ \t]+(?:-\w+[ \t]+)*)?{m[1]}=[^;&|\n]*"
            rf"|\bread\b[^;&|<\n]*[ \t]{m[1]}\b[^;&|\n]*|\bfor[ \t]+{m[1]}\b[^;&|\n]*"
        )
        first = re.search(sets, code, re.M)
        if not first or m.start() < first.end():
            return m[1]
    return ""


def wrong_type(t):
    """'' or what in the task is not the kind of value that it has to be."""
    for k in ("minutes", "grade_minutes"):
        v = t.get(k, 1)
        if type(v) not in (int, float) or not 0 < v < math.inf:
            return f'"{k}" is not a number above 0'
    item = t.get("item")
    if not isinstance(item, dict):
        return '"item" is not an object'
    if not all(isinstance(item.get(k), str) for k in ("goal", "proof")):
        return "the item's goal and proof are not both text"
    if not isinstance(item.get("notes") or "", str):
        return "the item's notes are not text"
    if not strings(item.get("area")):
        return "the item's area is not a list of text"
    return ""


def strings(x):
    return isinstance(x, list) and all(isinstance(a, str) for a in x)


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
    why = wrong_type(t)
    if why:
        return why, None
    script = (t["dir"] / "hidden/grade.sh").read_text()
    code = "\n".join(x for x in script.splitlines() if not x.lstrip().startswith("#"))
    asks = asked_for(code)
    if asks:
        return f"grade.sh uses ${asks}, which Harbor does not have", None
    if HOME_USED.search(code):
        return "grade.sh uses $HOME or ~/, which in the container is not your home folder", None
    p = exam.settings(sw, t)  # as the exam has them
    f = sw.home(t["project"]) / "harness.json"
    own = sw.at(json.loads(f.read_text()), {"repo": t.get("repo", "")})  # with its container
    if container.wrong(own):
        return f"The settings of {t['project']} are wrong: {container.wrong(own)}", None
    box = container.setting(own)
    image = image or box.get("image")
    if not image:
        return (
            f"The project {t['project']} names no container image. Pass --image with one that has bash and git, "
            "and what the tests need, such as --image python:3.12."
        ), None
    repo = os.path.expanduser(p["repo"])
    why = leaving_links(repo, t["base"])
    if why:
        return why, None
    # the command for a container is the one that fits an image. Without one, the exam's own
    setup = box.get("setup") or p.get("setup", "")
    if not isinstance(setup, str):
        return "the set-up command is not text", None
    mine = [x for d in (Path.home(), sw.ROOT, sw.HERMES) for x in forms(str(d))]
    here, this = repos(f), forms(p["repo"])
    hidden = t["dir"] / "hidden/files"
    for top, folders, files in os.walk(hidden, followlinks=True):
        if any(x.lower() == ".git" for x in folders + files):
            return "its hidden files hold a .git", None
        for x in sorted(files):
            file = Path(top) / x
            data = file.read_bytes() if file.is_file() else b""
            said = "" if b"\0" in data else data.decode(errors="replace")
            if names_a_folder(said, [*mine, *here]) or HOME_USED.search(said):
                return f"the hidden file {file.relative_to(hidden)} names a folder of this computer", None
    for name, text in (("grade.sh", script), ("the set-up command", setup)):
        if names_a_folder(text, [*mine, *here]):
            return f"{name} names a folder of this computer", None
    also, locked = p.get("also_allowed", []), p.get("protected", [])
    if not strings(also) or not strings(locked):
        return "also_allowed or protected in the settings is not a list of text", None
    if any("\n" in a or "\r" in a for a in [*t["item"]["area"], *also, *locked]):
        return "a path of the area or a protected one holds a line break", None
    area = [a.strip("/") for a in t["item"]["area"] + also]
    protected = [a.strip("/") for a in locked]
    why = fix_breaks(repo, t, protected)
    if why:
        return why, None
    text = instruction(t["item"], area, protected, Path(p["rules"]))
    # only the task's own repo is /app. Longest first, as one folder may hold another
    for x in sorted(here | this, key=len, reverse=True):
        found = BEFORE + re.escape(x) + r"(?![\w-]|\.\w)"
        if x in this:
            text = re.sub(found, "/app", text)
        elif re.search(found, text):
            return "what the agent would read names another repo of the project", None
    if names_a_folder(text, mine) or HOME_USED.search(text):
        return "what the agent would read (goal, proof, area, notes or rules.md) names a folder of this computer", None
    task_toml(sw, t, setup)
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
        said = said.decode(errors="surrogateescape").split("\0")
        changed = list(zip(said[::2], said[1::2]))
        lost = ignored(repo, t["base"], [f for how, f in changed if how == "A"], Path(tmp) / "rules")
    if lost:
        name = os.fsencode(lost[0]).decode(errors="replace")
        return f"the real fix adds a file that the repo's ignore rules name ({name}), and such a file is not kept"
    gone = [f for how, f in changed if how == "D" and re.search(r"test|spec", f, re.I)]
    if gone:
        return f"the real fix deletes a test ({gone[0]}), so it would get 0"
    locked = [f for _, f in changed if any(f == a or f.startswith(a + "/") for a in protected)]
    if locked:
        return f"the real fix changes a protected file ({locked[0]}), so it would get 0"
    return ""


def ignored(repo, base, names, into):
    """Which of the names the ignore rules of the commit `base` name. Asked in a folder that holds only those rules."""
    if not names:
        return []

    def git(cwd, *a, **k):
        r = subprocess.run(
            ["git", "-c", "core.excludesFile=/dev/null", *a], cwd=cwd, capture_output=True, timeout=120, **k
        )
        if r.returncode > 1:
            raise RuntimeError(f"git could not read the ignore rules: {r.stderr.decode(errors='replace')[-200:]}")
        return r.stdout

    git(repo, "init", "-q", str(into))
    for entry in git(repo, "ls-tree", "-r", "-z", base).split(b"\0"):
        meta, _, name = entry.partition(b"\t")
        if meta.startswith(b"100") and name.rpartition(b"/")[2] == b".gitignore":
            to = into / os.fsdecode(name)
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(git(repo, "cat-file", "blob", meta.split()[2].decode()))
    asked = b"".join(b"./" + os.fsencode(x) + b"\0" for x in names)
    return [
        os.fsdecode(x[2:])
        for x in git(into, "check-ignore", "--no-index", "-z", "--stdin", input=asked).split(b"\0")
        if x
    ]


def code_span(x):
    """`x` as code in Markdown, also when it holds backticks."""
    fence = "`" * (max(map(len, re.findall("`+", x)), default=0) + 1)
    pad = " " if x.startswith("`") or x.endswith("`") else ""
    return f"{fence}{pad}{x}{pad}{fence}"


def instruction(item, area, protected, rules):
    """What the agent is told. Nothing about how it is graded."""
    proof = "\n".join("    " + x for x in item["proof"].splitlines())
    text = (
        f"{item['goal']}\n\nThe code is in `/app`.\n\n## Proof\n\nThis command must exit with 0:\n\n{proof}\n\n"
        "## What you may change\n\nOnly these files and folders, in `/app`:\n\n"
        + "".join(f"- {code_span(a)}\n" for a in area)
        + "\nLeave no other new or changed file behind, also none that running a command makes. New files that the repo's "
        "ignore rules name are not kept. Neither is anything in a new folder whose own `.gitignore` holds `*`, such as a "
        "tool's cache. Make links relative. A link with an absolute path is not kept.\n\n"
        "Do not delete a test, and do not give one a new name. A test here is any file with `test` or `spec` in its path, "
        "in any letter case.\n"
    )
    if protected:
        text += "\nDo not change these, also not inside the folders above:\n\n" + "".join(
            f"- {code_span(a)}\n" for a in protected
        )
    if item.get("notes"):
        text += f"\n## Decisions already made\n\n{item['notes'].strip()}\n"
    if rules.exists() and rules.read_text().strip():
        text += f"\n## Project rules\n\n{rules.read_text().strip()}\n"
    return text


def write(sw, tasks, plans, to, left):
    """All tasks or none: they are written next to the folder, which is then moved into place. A task that git is too slow
    for is taken out of `plans` and named in `left`."""
    tmp = None
    try:
        tmp = Path(tempfile.mkdtemp(prefix=f".{to.name}.", dir=to.parent))
        for i, plan in list(plans.items()):
            try:
                write_task(sw, tasks[i], plan, tmp / i)
            except subprocess.TimeoutExpired:
                shutil.rmtree(tmp / i, ignore_errors=True)
                left[i] = "git took too long to pack the repo"
                del plans[i]
        if plans:
            os.rename(tmp, to)  # also onto an empty folder
    except (OSError, RuntimeError, tarfile.TarError, RecursionError) as x:
        raise SystemExit(f"Nothing was exported: {x}") from x
    finally:
        if tmp and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def limit(t):
    """The seconds that grade.sh gets."""
    return math.ceil(t.get("grade_minutes", exam.GRADE_MINUTES) * 60)


def task_toml(sw, t, setup):
    """Harbor's settings of one task. Its name needs the form org/name, in letters, digits, dots, dashes and underscores."""
    i = f"{t['set']}-{t['dir'].name}"  # the set, so that the results of two sets can be told apart
    name = re.sub(r"\.\.+", ".", re.sub(r"[^A-Za-z0-9._-]+", "-", i)).strip("._-")
    if name != i or "-" in t["set"]:  # so that two tasks never get one name
        key = json.dumps([t["set"], t["dir"].name])
        name = f"{name or 'task'}-{hashlib.sha256(key.encode()).hexdigest()[:8]}"
    build = f"\n[environment]\nbuild_timeout_sec = {float(BUILD_SECONDS + sw.PROOF_TIMEOUT)}\n" if setup else ""
    return (
        'schema_version = "1.4"\n'
        'artifacts = ["/app"]\n\n'
        f"[task]\nname = {json.dumps('exam/' + name)}\n\n"
        f"[agent]\ntimeout_sec = {float(t.get('minutes', 60) * 60)}\n\n"
        f"[verifier]\ntimeout_sec = {float(limit(t) + SPARE_SECONDS)}\n"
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
    if r.returncode == 124:
        raise subprocess.TimeoutExpired(cmd, 300)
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
    rest += "RUN bash /swarm/build.sh\nCOPY test.sh grade.sh /tests/\nRUN chown -R 0:0 /tests && chmod -R a+rX,go-w /tests\n"
    # only now, so that the set-up ran with what the image's ENV says. build.sh saved it for grade.sh
    rest += f"ENV LD_LIBRARY_PATH= LD_PRELOAD= LD_AUDIT= BASH_ENV= ENV= PATH={SYSTEM_PATH}\n"
    (tests / "Dockerfile").write_text(dockerfile(plan["image"], rest))
    values = {"GRADER": str(GRADER), "SYSTEM_PATH": SYSTEM_PATH, "RAW": RAW, "LIMIT": str(limit(t))}
    for name in ("area", "protected"):
        values[name.upper()] = " ".join(shlex.quote(a) for a in plan[name])
    for name, script in (("build.sh", BUILD), ("test.sh", TEST)):
        # in one pass, so that a path that holds such a word stays as it is
        (tests / name).write_text(re.sub("@(" + "|".join(values) + ")@", lambda m: values[m[1]], script))
    shutil.copyfile(t["dir"] / "hidden/grade.sh", tests / "grade.sh")
    shutil.copyfile(t["dir"] / "solution.patch", sol / "solution.patch")  # may be binary
    (sol / "solve.sh").write_text(SOLVE)
    for f in (tests / "test.sh", tests / "build.sh", sol / "solve.sh"):
        f.chmod(0o755)
