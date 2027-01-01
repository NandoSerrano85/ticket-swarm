#!/usr/bin/env python3
"""Lets the bots of a project work in a Docker container, if its `container` setting has `"bots": true`.

Hermes can run a bot's commands and file tools in Docker, but with one setting for all projects, and without what git needs.
So Hermes gets this file in place of `docker` and the swarm decides what the container is: the item's folder, a git folder
that belongs to this bot alone, the objects of the repo, and the files that its card names. Nothing else of this computer.

`<item>.bot` lies next to the item's folder. In it are `git`, the only part that the bot sees; `<name>`, where Hermes itself
looks for the project's instructions, because it follows links there; and `<name>.json`, the container for this card. The
name is new for each card, so a bot that is over cannot start a container again. When a builder is done, its commits are read
in a container once more and come over as one file. Its git folder is never used outside, because a setting or a link in
there could make git run or change something."""

import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import container

WRITERS = ("builder", "senior")  # only their commits are taken
BOTS = (*WRITERS, "checker", "swarm-reviewer")  # the planner and the officer do not run a project's code
TWIN = "-docker"  # each of them gets a copy of its Hermes profile, because this is set for a whole profile
DESK = (".hermes.md", "HERMES.md", "AGENTS.md", "agents.md", "CLAUDE.md", "claude.md", ".cursorrules")
CLOSED = "closed"  # what `<name>.json` is called once its bot is over
WORK = "/workspace"  # Hermes knows no other folder. The item's folder is there, and also at its own path
# The tools of Hermes that stay, because they work in the container or on the bot's own card. One of the others makes cards, and
# a card can start a bot outside
TOOLS = ("terminal", "process", "read_file", "write_file", "patch", "search_files", "todo", "skill_view", "skills_list")
# Hermes opens these itself, outside the container, to show their text. The first three are those of Hermes 0.19.0
OPENED = {
    ".docx",
    ".ipynb",
    ".xlsx",
    ".doc",
    ".docm",
    ".xls",
    ".xlsm",
    ".pptx",
    ".odt",
    ".ods",
    ".rtf",
    ".epub",
    ".pdf",
}
CARD = ("kanban_show", "kanban_complete", "kanban_block", "kanban_heartbeat", "kanban_comment")
WEB = ("web_search", "web_extract")  # these run outside, so they are a network too
# What Hermes may ask of Docker. Anything else gets no answer
PASSES = ("version", "ps", "inspect", "start", "stop", "rm")
DOCKERS = ("/usr/local/bin", "/opt/homebrew/bin", "/Applications/Docker.app/Contents/Resources/bin")


def on(p):
    return not container.wrong(p) and container.setting(p).get("bots") is True


def room(wt):
    return wt.with_name(wt.name + ".bot")


def lacks(sw, p):
    """Why no bot of this project can work in a container, or nothing."""
    repo, main = os.path.expanduser(p["repo"]), f"origin/{p.get('main', 'main')}"
    if submodule(sw, repo, main):
        return "container.bots does not work in a repo with submodules"
    if filtered(sw, repo, main):
        return "container.bots does not work in a repo that uses git LFS or another filter"
    shared = sw.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    if shared and (Path(shared) / "objects/info/alternates").exists():
        return "container.bots does not work in a clone that borrows its objects from another one"
    if sw.git(repo, "config", "--type=bool", "core.sparseCheckout").stdout.strip() == "true":
        return "container.bots does not work in a clone with a sparse checkout"
    if sw.git(repo, "config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$").stdout.strip():
        return "container.bots does not work in a clone that leaves objects out (--filter)"
    for bot in BOTS:
        why = unusable(sw, bot)
        if why:
            return why
    return ""


def submodule(sw, where, commit):
    """With one, `git status` would run git in a folder that the bot can fill with settings of its own."""
    return any(x.startswith("160000 ") for x in sw.git(where, "ls-tree", "-r", commit).stdout.splitlines())


def filtered(sw, where, commit):
    """If your own git settings know the filter, git would run it outside, on files that a bot chose."""
    r = sw.git(where, "grep", "-qE", r"(^|[[:space:]])filter=", commit, "--", ":(glob)**/.gitattributes")
    return r.returncode == 0


def unusable(sw, bot):
    """Why a bot's Hermes profile cannot be copied for the container, or nothing. Also if the bot is not installed."""
    old, to = sw.HERMES / "profiles" / bot, sw.HERMES / "profiles" / (bot + TWIN)
    if to.exists() and not (to / ".ticket-swarm").exists():
        return f"container.bots needs the name {to.name}, but you have a Hermes profile with that name"
    if re.search(r"^hooks:", text(old / "config.yaml"), re.M):
        return f"container.bots does not work with a Hermes profile that has hooks of its own, such as {bot}"
    return ""


def prepared(p, wt):
    """What `setup` installed for the container is still there."""
    return not container.setting(p).get("setup") or container.own(wt).exists()


def check(sw, p, wt):
    """What Hermes needs in the image, and what a proof does not."""
    r = container.run(sw, p, "bash -c 'mktemp && git --version'", wt, 60)
    return (
        ""
        if r.returncode == 0
        else "the image needs bash and git, because the bots work in it: " + r.stderr.strip()[-200:]
    )


# ---------- before a bot starts ----------
def clear(sw, p, wt):
    """Before the next card: brings over what nobody has looked at yet. Says what could not be kept, or nothing."""
    why, waits = container.off(sw)
    if why:  # the next bot could not run a single command either
        raise container.Stopped(why, waits)
    return take(sw, p, wt)


def seat(sw, p, bot, wt, read):
    """(profile, folder) for a card whose bot works in a container, after `clear`. `read` are the files that its card names."""
    name = os.urandom(6).hex()
    d, shared = room(wt), sw.git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    container.stop(sw, p, wt)
    container.remove(d)
    d.mkdir(mode=0o700)
    own_git(sw, p, wt, d / "git", Path(shared))
    (d / "git-file").write_text(f"gitdir: {d / 'git'}\n")
    desk(sw, p, wt, d / name)
    sw.save(
        d / f"{name}.json",
        {
            "wt": str(wt),
            "network": bool(container.setting(p).get("network")),
            "args": box(p, wt, Path(shared) / "objects", read),
        },
    )
    if bot in WRITERS:
        (d / "take").write_text("")
    return twin(sw, bot), d / name


def own_git(sw, p, wt, to, shared):
    """A git folder with the history of the real one, which it reads and cannot change. It has no remote and no hooks."""
    form = sw.git(wt, "rev-parse", "--show-object-format").stdout.strip() or "sha1"
    plain = ("-c", "init.defaultRefFormat=files")  # the one that is written below
    r = sw.git(wt, *plain, "init", "-q", "--bare", "--template=", f"--object-format={form}", str(to))
    if r.returncode:
        raise RuntimeError("could not make a git folder for the bot: " + r.stderr.strip()[-200:])
    (to / "objects/info").mkdir(parents=True, exist_ok=True)
    (to / "objects/info/alternates").write_text(f"{shared / 'objects'}\n")
    (to / "info").mkdir(exist_ok=True)
    for f in ("shallow", "info/exclude"):
        if (shared / f).is_file():
            shutil.copyfile(shared / f, to / f)
    head, branch = sw.git(wt, "rev-parse", "HEAD").stdout.strip(), sw.git(wt, "branch", "--show-current").stdout.strip()
    refs = sw.git(wt, "for-each-ref", "--format=%(objectname) %(refname)", "refs/remotes/origin", "refs/tags").stdout
    lines = [x for x in refs.splitlines() if not x.endswith("/HEAD")]
    (to / "packed-refs").write_text(
        "".join(x + "\n" for x in [*lines, *([f"{head} refs/heads/{branch}"] if branch else [])])
    )
    (to / "HEAD").write_text(f"ref: refs/heads/{branch}\n" if branch else f"{head}\n")
    sw.git(to, "config", "core.bare", "false")
    for k in ("user.name", "user.email"):
        v = sw.git(wt, "config", k).stdout.strip()
        if v:
            sw.git(to, "config", k, v)
    r = sw.git(wt, f"--git-dir={to}", f"--work-tree={wt}", "read-tree", "HEAD")
    if r.returncode:
        raise RuntimeError("could not fill the git folder for the bot: " + r.stderr.strip()[-200:])


def raw(sw, wt, *a):
    """What git prints, also if it is not UTF-8."""
    return subprocess.run(["git", *a], cwd=wt, env=sw.ENV, capture_output=True, timeout=300).stdout.decode(
        errors="replace"
    )


def rules(sw, p, wt):
    """The project's instructions for bots on main, as {path: text}. Also those of its subfolders, as Hermes reads them too."""
    main = f"origin/{p.get('main', 'main')}"
    rows = [x.split("\t", 1) for x in raw(sw, wt, "ls-tree", "-r", "-z", main).split("\0") if x]
    there, out = {name: info.split() for info, name in rows}, {}
    for name in there:
        at, base = posixpath.split(name)
        if not (base in DESK if not at else base in DESK[2:] or (at == ".cursor/rules" and base.endswith(".mdc"))):
            continue
        end = name
        for _ in range(5):  # one of these is often a link to another
            if end in there and there[end][0] == "120000":
                end = posixpath.normpath(
                    posixpath.join(posixpath.dirname(end), raw(sw, wt, "cat-file", "blob", there[end][2]))
                )
        if end in there and there[end][0].startswith("100"):  # and not a link, or something outside the repo
            out[name] = raw(sw, wt, "cat-file", "blob", there[end][2])
    return out


def desk(sw, p, wt, to):
    """The project's instructions as they are on main. Hermes reads them outside the container and would follow a link."""
    to.mkdir()
    # without it Hermes looks further up, and tells the bot about the owner's own checkout
    (to / ".git").write_text("The bot's git folder is in its container.\n")
    for name, said in rules(sw, p, wt).items():
        (to / name).parent.mkdir(parents=True, exist_ok=True)
        (to / name).write_text(said)


def box(p, wt, objects, read):
    """The arguments of `docker run`, up to the image."""
    c, d = container.setting(p), room(wt)
    mounts = [(d / "git", d / "git", ""), (objects, objects, ",readonly")]
    for at in (wt, Path(WORK)):
        mounts += [(wt, at, ""), (d / "git-file", at / ".git", ",readonly")]
        mounts += [(container.own(wt) / x, at / x, "") for x in c.get("own", [])]
    mounts += [(f, f, ",readonly") for f in map(Path, read) if f.is_file()]
    for x in c.get("own", []):
        container.both(wt, container.own(wt), x)
    return container.limits(c, wt, mounts, False) + [
        "--env",
        "HOME=/tmp",
        "--workdir",
        WORK,
        "--entrypoint",
        "sleep",
        c["image"],
    ]


def twin(sw, bot):
    """The bot's Hermes profile with its terminal in Docker. It is written anew each time, so a change to the bot holds here too."""
    old, to = sw.HERMES / "profiles" / bot, sw.HERMES / "profiles" / (bot + TWIN)
    if unusable(sw, bot):
        raise RuntimeError(unusable(sw, bot))
    for d in ("memories", "sessions", "logs", "cron", "scripts"):
        (to / d).mkdir(parents=True, exist_ok=True)
    (to / ".ticket-swarm").touch()
    me = sw.ROOT / "inside.py"
    os.chmod(me, 0o755)
    keys = "".join(x + "\n" for x in text(old / ".env").splitlines() if "HERMES_DOCKER_BINARY" not in x)
    for name, new in (
        ("SOUL.md", text(old / "SOUL.md")),
        ("config.yaml", settings(text(old / "config.yaml"), me)),
        (".env", f"{keys}HERMES_DOCKER_BINARY='{me}'\n"),
    ):
        if text(to / name) != new:  # in one step, because a bot of another project may start from it right now
            (to / (name + ".new")).touch(0o600)
            (to / (name + ".new")).write_text(new)
            os.replace(to / (name + ".new"), to / name)
    # the bot's own login, if it has one, and its lock. Hermes keeps the links when it writes
    for name in ("auth.json", "auth.lock"):
        if (to / name).is_symlink():
            (to / name).unlink()
        if (old / "auth.json").exists():
            (to / name).unlink(missing_ok=True)
            (to / name).symlink_to(old / name)
    return to.name


def text(f):
    return f.read_text() if f.exists() else ""


def settings(cfg, me):
    """The bot's settings with another terminal, and a hook that asks `tool` about each call."""
    cfg = re.sub(r"^terminal:.*?(?=^\S|\Z)", "", cfg, flags=re.M | re.S)
    cfg = re.sub(
        r"^(platform_toolsets:\s*\n\s+cli: \[)(.*)\]",
        lambda m: m[1] + ", ".join(x for x in re.split(r",\s*", m[2]) if x not in ("vision", "browser")) + "]",
        cfg,
        flags=re.M,
    )
    return (
        cfg.rstrip("\n") + '\nterminal:\n  backend: docker\n  cwd: "."\n  timeout: 600\n'
        "  lifetime_seconds: 7200  # a bot that thinks for long keeps its container\n"
        "  docker_image: ticket-swarm/from-the-project\n"  # inside.py puts the real one there
        "  docker_mount_cwd_to_workspace: true\n  docker_run_as_host_user: true\n  docker_network: false\n"
        "  docker_persist_across_processes: false  # or the next item would get the folder of this one\n"
        f"  container_persistent: false\nhooks_auto_accept: true\nhooks:\n  pre_tool_call:\n    - command: \"'{me}' tool\"\n      timeout: 300\n"
    )


def for_card(sw, p, wt):
    c = container.setting(p)
    net = "It has a network." if c.get("network") else "It has no network, and there is no web search."
    below = [f for f in rules(sw, p, wt) if "/" in f]
    said = f"The project also has instructions for its parts in {', '.join(below[:20])}. Read those of the parts you work on.\n"
    return (
        f"\nYou work in a container with the Docker image {c['image']}. Your commands and your file tools see {wt}, which is also "
        f"{WORK}, and the files that this card names. Nothing else of this computer is there. If you are told of another root "
        f"folder, it is not there either. {net} There is no Docker. Git works as usual, but it has no remote. The browser check "
        "of the swarm cannot be started from there. Read Word, Excel, PDF and notebook files with a command, not with read_file. "
        "Leave scratch files in /tmp, and not in the folder.\n"
    ) + (said if below else "")


# ---------- after a builder has ended ----------
def close(wt):
    """Its bot is over. If the bot has not ended yet, it still cannot start its container again."""
    for f in room(wt).glob("*.json"):
        f.rename(f.with_name(CLOSED))


def take(sw, p, wt):
    """The bot of the last card is over. If it was a builder, this brings its commits into the real repo, once. Says which of
    them could not be kept and why, or nothing. Each step that uses the folder after a bot starts with this."""
    d = room(wt)
    close(wt)
    if not (d / CLOSED).exists():
        return ""
    container.stop(sw, p, wt)
    why = bring(sw, p, wt, d) if (d / "take").exists() else ""
    (d / "take").unlink(missing_ok=True)
    (d / CLOSED).unlink()
    return why


def bring(sw, p, wt, d):
    old = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
    container.remove(d / "out")
    (d / "out").mkdir()
    args = json.loads((d / CLOSED).read_text())["args"]
    name = f"swarm-{os.urandom(8).hex()}"
    out = f"type=bind,source={d / 'out'},target=/out"
    cmd = (
        "h=$(git rev-parse --verify -q 'HEAD^{commit}') || { echo 'it has no commit' >&2; exit 3; }\n"
        f'echo "$h"; new=$(git rev-list -n 1 "$h" ^{old}) || exit 4\n'
        f'test -z "$new" || printf "%s\\n" "$h" ^{old} | git pack-objects -q --revs --thin --stdout > /out/commits'
    )
    run = ["docker", "run", "--name", name, "--mount", out, *args[:-3], "--entrypoint", "sh", args[-1], "-c", cmd]
    try:
        r = container.ran(sw, name, sw.sh(shlex.join(run), cwd=wt, timeout=300))
    finally:
        sw.sh(["docker", "rm", "-f", "-v", name], timeout=60)
    bad = "the commits could not be read: "
    head = re.match(r"[0-9a-f]{40}([0-9a-f]{24})?\n", r.stdout)
    if r.returncode or not head:
        return bad + container.short(r.stderr.strip() or "git does not work in this folder any more")
    head, file = head[0].strip(), d / "out/commits"
    if file.is_symlink() or (file.exists() and not file.is_file()):
        return bad + "they are not in a file"
    if file.exists():
        # it checks each object and its links
        get = ["git", "-C", str(wt), "index-pack", "--stdin", "--fix-thin", "--strict"]
        r = sw.sh(f"{shlex.join(get)} < {shlex.quote(str(file))}", timeout=300)
        if r.returncode:
            return bad + container.short(r.stderr.strip())
    if sw.git(wt, "rev-parse", "-q", "--verify", head + "^{commit}").stdout.strip() != head:
        return bad + "the last one is missing"
    why, later = "", sw.git(wt, "rev-list", "--first-parent", head, f"^{old}").stdout.split()
    for commit in later or [head]:  # the newest one that may be used. This is before git looks at the folder with it
        wrong = (
            "a submodule or another repo was committed"
            if submodule(sw, wt, commit)
            else "a .gitattributes with a filter was committed"
            if filtered(sw, wt, commit)
            else ""
        )
        if not wrong:
            break
        why = f"{wrong}. Take it out again. That commit and those after it were dropped, and their files are still in the folder"
    else:
        return why
    r = sw.git(wt, "reset", "-q", commit)
    return bad + r.stderr.strip()[-200:] if r.returncode else why


# ---------- in place of `docker`, for Hermes ----------
def docker():
    places = os.environ.get("PATH", "").split(os.pathsep) + list(DOCKERS)
    return shutil.which("docker", path=os.pathsep.join(places))


def spec():
    """What the swarm wrote down for the card of this bot."""
    desk = Path(os.environ["HERMES_KANBAN_WORKSPACE"])
    return json.loads(desk.with_name(desk.name + ".json").read_text())


def refused(call):
    """Why a bot in a container may not use this tool, or nothing."""
    name, given = call.get("tool_name"), call.get("tool_input") or {}
    if name in CARD:
        mine = given.get("task_id") in (None, "", os.environ["HERMES_KANBAN_TASK"]) and not given.get("board")
        if "artifacts" in given or "artifacts" in (given.get("metadata") or {}):  # Hermes may send them to a chat
            return "no files can be handed over. Say in the summary what you did"
        return "" if mine else "only your own card"
    if name == "read_file":
        path = str(given.get("path") or "")
        if {Path(x).suffix.lower() for x in (path, os.path.realpath(path))} & OPENED:
            return "this tool would open such a file outside the container. Read it with a command in the terminal"
    if name in WEB and not spec()["network"]:
        return "this project gives its bots no network"
    return "" if name in (*TOOLS, *WEB) else "bots that work in a container do not have this tool"


def tool():
    """Hermes asks this before each tool call. What cannot be answered is refused."""
    try:
        why = refused(json.load(sys.stdin))
    except Exception as e:
        why = f"ticket-swarm could not check this call: {e!r}"
    if why:
        print(json.dumps({"action": "block", "message": f"Refused by ticket-swarm: {why}."}))


def main(args):
    """Hermes starts a container with settings of its own. From those only the name and the labels are used."""
    if args == ["tool"]:
        return tool()
    real, kind = docker(), args[0] if args else ""
    if not real:
        sys.exit("docker was not found")
    if kind == "exec":  # without the variables that Hermes may want to hand on
        k, keep = 1, ["exec"]
        while k < len(args) and args[k].startswith("-"):
            if args[k] in ("-e", "--env"):
                k += 2
                continue
            keep.append(args[k])
            k += 1
        os.execv(real, [real, *keep, *args[k:]])
    if kind in PASSES:
        os.execv(real, [real, *args])
    if kind == "run" and "--rm" in args:  # a try whether limits work. They are set here
        return
    if kind != "run" or "-d" not in args:
        sys.exit(f"ticket-swarm does not pass on `docker {kind}`")
    try:
        card = spec()
        name = args[args.index("--name") + 1]
    except (KeyError, OSError, ValueError, IndexError) as e:
        sys.exit(f"ticket-swarm does not know this card's container: {e!r}")
    labels = [x for a, b in zip(args, args[1:]) if a == "--label" and b.startswith("hermes-") for x in (a, b)]
    label = f"label={container.LABEL}={card['wt']}"  # one for each item, so an earlier one of this card goes
    old = subprocess.run([real, "ps", "-aq", "--filter", label], capture_output=True, text=True).stdout.split()
    if old:
        subprocess.run([real, "rm", "-f", "-v", *old], capture_output=True)
    os.execv(real, [real, "run", "-d", "--name", name, *labels, *card["args"], "infinity"])


if __name__ == "__main__":
    main(sys.argv[1:])
