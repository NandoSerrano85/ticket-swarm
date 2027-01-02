"""Runs a project's own commands in a Docker container, if the project names an image for it.

A proof runs code that a bot wrote. Without a container it runs as you, and can read and change all that you can. In one it
gets a copy of the item's folder and, read-only, git's own folder of the repo, and it has no network. The copy goes away after
each command, so nothing that the command wrote is ever used outside. It has the full path of the folder, so nothing in it has
to change. If something is wrong here, `Stopped` is raised: a command never runs outside instead, and never counts as failed."""

import contextlib
import os
import re
import shlex
import shutil
import sys
import uuid

import security

IMAGE = re.compile(r"[A-Za-z0-9][\w./:@-]*")  # and so never an option
PART = re.compile(r"(?!\.\.?/|\.\.?$|\.git(/|$))[\w@.+-][\w@.+ -]*(/(?!\.\.?/|\.\.?$)[\w@.+-][\w@.+ -]*)*")
LABEL = "ticketswarm"
KEYS = {"image": str, "setup": str, "own": list, "network": bool, "memory": str, "bots": bool, "gate": bool}
PROCESSES = 4096  # for one container. Enough for a large test run, and too few to stop the computer
SPARE = 2 * 2**30  # bytes that stay free on the disk
# Docker's own settings can put these into every container, and there may be a password in them
PROXIES = [f"{x}_PROXY" for x in ("HTTP", "HTTPS", "FTP", "ALL", "NO")]
TRY = "echo > swarm-try && cat swarm-try .git > /dev/null"  # what every command needs
# copies that share the space if the disk can
COPY = ["cp", "-cRp"] if sys.platform == "darwin" else ["cp", "-a", "--reflink=auto"]


class Stopped(Exception):
    """The container could not do its work, so nobody knows whether the command passes. `waits` says what the work waits for:
    "docker" until Docker runs, "container" until the owner has changed something, or nothing if trying again may help.
    `midway` is true if Docker went off while a command ran."""

    def __init__(self, why, waits="", midway=False):
        super().__init__(why)
        self.waits, self.midway = waits, midway


def unset(p):
    c = p.get("container")
    return c is None or c is False or c == ""  # not `in`: 0 is equal to False


def setting(p):
    c = {} if unset(p) else p["container"]
    return {"image": c} if isinstance(c, str) else c


def gated(p):
    """Whether the owner's push gate runs in the container too. A wrong value counts as yes, so that it stops the push."""
    c = setting(p)
    return isinstance(c, dict) and c.get("gate", False) is not False


def wrong(p):
    """What is wrong with the setting, or nothing."""
    c = setting(p)
    if unset(p):
        return ""
    if not isinstance(c, dict) or not isinstance(c.get("image"), str) or not IMAGE.fullmatch(c["image"]):
        return "container must name a Docker image"
    for k, v in c.items():
        if k not in KEYS or not isinstance(v, KEYS[k]):
            return f"container has a setting that is unknown or of the wrong kind: {str(k)[:40]}"
    mine = c.get("own", [])
    if any(not isinstance(x, str) or not PART.fullmatch(x) for x in mine):
        return "container.own must be a list of folders inside the checkout, such as node_modules"
    if any(
        f"{b}/".casefold().startswith(f"{a}/".casefold())
        for k, a in enumerate(mine)
        for n, b in enumerate(mine)
        if k != n
    ):
        return "container.own names a folder twice, or one that lies in another"
    if c.get("setup") and not mine:
        return "container.setup needs container.own, because only the folders named there are kept"
    if "memory" in c and not re.fullmatch(r"[1-9]\d*[mgMG]", c["memory"]):
        return "container.memory must be a size such as 4g"
    return ""


def off(sw):
    """(why Docker does not answer, what to wait for), or nothing if it does."""
    r = sw.sh(["docker", "version", "--format", "{{.Server.Version}}"], timeout=20)
    if r.returncode == 0:
        return "", ""
    if r.returncode == 127:
        return "Docker is not installed", "container"
    if "permission denied" in r.stderr.lower():
        return "you may not use Docker on this computer", "container"
    return "Docker is not running", "docker"


def not_ready(sw, p):
    """(why no command of this project could run now, what to wait for). The scheduler asks this too, and starts no bots then."""
    if wrong(p):
        return wrong(p), "container"
    c = setting(p)
    if not c:
        return "", ""
    if c.get("own"):
        repo = os.path.expanduser(p["repo"])
        there = sw.git(repo, "ls-tree", "-r", "--name-only", f"origin/{p.get('main', 'main')}", "--", *c["own"]).stdout
        if there:
            return (
                f"container.own names a folder with files that git tracks, such as {there.splitlines()[0]}",
                "container",
            )
    lacks = sw.inside.lacks(sw, p) if c.get("bots") else ""
    if lacks:
        return lacks, "container"
    if sw.sh(["docker", "image", "inspect", c["image"]], timeout=20).returncode:
        why, waits = off(sw)
        return (
            why or f"the Docker image {c['image']} is not on this computer. Build it or pull it",
            waits or "container",
        )
    return "", ""


def begin(sw, p, folder):
    """Before the commands of one step: ends what a killed step left, and stops the step if no command could run."""
    if wrong(p):
        raise Stopped(wrong(p), "container")
    try:
        stop(sw, p, folder)
    except OSError as e:
        raise Stopped(f"could not remove what an earlier container left: {e}") from e
    if not setting(p):
        return
    why, waits = not_ready(sw, p)
    if why:
        raise Stopped(why, waits)
    r = once(sw, p, TRY, folder, 60, None, False, empty=True)
    if r.returncode:  # Docker without root does this, for example. Else every proof would fail for it
        raise Stopped(
            f"a container cannot write into the folders that it gets here: {short(' '.join(r.stderr.split()))}"
        )


def hidden(p, files):
    """Changed files that no command in the container would see."""
    mine = {} if wrong(p) else setting(p)
    return [f for f in files if any(f"{f}/".startswith(f"{x}/") for x in mine.get("own", []))]


def own(folder):
    """What the container keeps apart, such as packages for Linux on a Mac."""
    return folder.with_name(folder.name + ".own")


def box(folder):
    """The copy for one command. While it is there, a container may be running."""
    return folder.with_name(folder.name + ".box")


def size(folder, skip):
    """The bytes that a copy could take."""
    n = 0
    for d, folders, files in os.walk(folder):
        at = os.path.relpath(d, folder)
        folders[:] = [x for x in folders if os.path.normpath(os.path.join(at, x)) not in skip]
        for x in files:
            with contextlib.suppress(OSError):
                n += os.lstat(os.path.join(d, x)).st_blocks * 512
    return n


def fill(sw, folder, to, skip):
    """Copies the folder without `.git` and without what the container keeps apart."""
    todo, batch = [""], {}
    while todo:
        at = todo.pop()
        for x in os.listdir(folder / at):
            rel = os.path.join(at, x)
            if rel == ".git" or rel in skip:
                continue
            if (
                any(s.startswith(rel + "/") for s in skip)
                and (folder / rel).is_dir()
                and not (folder / rel).is_symlink()
            ):
                (to / rel).mkdir()
                todo.append(rel)
            else:
                batch.setdefault(to / at, []).append(str(folder / rel))
    for there, some in batch.items():
        for k in range(0, len(some), 200):
            r = sw.sh([*COPY, *some[k : k + 200], str(there)], timeout=1200)
            if r.returncode:
                say = (
                    "could not copy the folder for the container. What it does not need can be named in container.own: "
                )
                raise Stopped(say + r.stderr.strip()[-200:])


def remove(path):
    """Removes a folder also if a command took away the rights to parts of it, as Go does with its packages."""
    if path.is_symlink():
        return path.unlink()
    if path.exists():
        os.chmod(path, 0o700)
        for d, folders, _ in os.walk(path):
            for x in folders:  # before the walk goes into them
                if not os.path.islink(os.path.join(d, x)):
                    os.chmod(os.path.join(d, x), 0o700)
        shutil.rmtree(path)


def run(sw, p, cmd, folder, timeout, at=None, network=False, mounts=()):
    """Like `sw.sh` for a command of the project. `at` is the path that the folder gets inside, if it is not its own.
    `mounts` are more of them. `timeout` can be a function that says what is left of a limit for several commands."""
    if wrong(p):
        raise Stopped(wrong(p), "container")
    if not setting(p):
        return sw.sh(cmd, cwd=folder, timeout=timeout)
    r = once(sw, p, cmd, folder, timeout, at, network, mounts=mounts)
    if r.returncode in (137, 143):  # killed. If that was somebody else, it does not happen twice
        r = once(sw, p, cmd, folder, timeout, at, network, mounts=mounts)
    return r


def once(sw, p, cmd, folder, timeout, at, network, empty=False, mounts=()):
    """Runs a command in a new container with a new copy of the folder, or with an empty folder."""
    c, at, to, name = setting(p), at or folder, box(folder), f"swarm-{uuid.uuid4().hex[:16]}"
    shared = sw.git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    if not shared or not (folder / ".git").is_file():
        raise Stopped("this folder is not a worktree")
    # `.git` is read-only too, so that git in the container sees the real one
    mounts = [(to, at, ""), (folder / ".git", at / ".git", ",readonly"), (shared, shared, ",readonly"), *mounts]
    mounts += [(own(folder) / x, at / x, "") for x in c.get("own", [])]
    args = ["docker", "run", "--name", name, *limits(c, folder, mounts, network)]
    args += ["--env", "HOME=/tmp", "--workdir", str(at), "--entrypoint", "sh", c["image"], "-c", cmd]
    try:
        try:  # what is mounted has to be there, or Docker makes it, and then it belongs to root
            remove(to)
            to.mkdir(mode=0o700)  # there may be passwords in the copy
            if own(folder).is_symlink():
                own(folder).unlink()
            if not empty:
                if shutil.disk_usage(folder).free - size(folder, c.get("own", [])) < SPARE:
                    raise Stopped("there is too little free disk space for a copy of the folder")
                fill(sw, folder, to, c.get("own", []))
            (to / ".git").touch()
            for x in c.get("own", []):
                both(to, own(folder), x)
        except OSError as e:
            raise Stopped(f"could not prepare the folders for the container: {e.strerror or e}") from e
        left = timeout() if callable(timeout) else timeout  # the copy took some of it
        return ran(sw, name, sw.sh(shlex.join(args), cwd=folder, timeout=left))
    finally:
        sw.sh(["docker", "rm", "-f", "-v", name], timeout=60)  # and the volumes that its image asks for
        with contextlib.suppress(OSError):  # the next command tries again, and says so if it cannot
            remove(to)


def limits(c, folder, mounts, network):
    """The arguments that say what a container sees and may do, for the proofs and for the bots."""
    if any(re.search(r'[,"\n]', f"{a}{b}") for a, b, _ in mounts):
        raise Stopped("a folder with a comma or a quote in its path cannot be given to a container")
    args = ["--init", "--pull", "never", "--label", f"{LABEL}={folder}"]
    args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", f"{os.getuid()}:{os.getgid()}"]
    args += ["--pids-limit", str(PROCESSES), *(["--memory", c["memory"]] if "memory" in c else [])]
    if not network and not c.get("network"):
        args += ["--network", "none", *(f"--env={y}=" for x in PROXIES for y in (x, x.lower()))]
    for a, b, how in mounts:
        args += ["--mount", f"type=bind,source={a},target={b}{how}"]
    return args


def both(to, mine, x):
    """What is mounted has to be there on both sides, or Docker makes it, and then it belongs to root."""
    if os.path.realpath(to / x) != os.path.join(os.path.realpath(to), x):
        raise Stopped(f"{x} leads out of the checkout")
    for d in (to / x, mine / x):
        d.mkdir(parents=True, exist_ok=True)


def short(text):
    """What Docker says first and last. The reason is often at the end of a long line."""
    text = security.redact(text)
    return text if len(text) <= 300 else f"{text[:100]} ... {text[-190:]}"


def ran(sw, name, done):
    """The result, if Docker says that the command really ran and ended like this. No text and no exit code of the client can
    tell that alone: a proof may print or return anything."""
    ask = "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}"
    look = sw.sh(["docker", "inspect", "--format", ask, name], timeout=20)
    status, code, memory = (look.stdout.split() + [""] * 3)[:3]
    late = done.returncode == 124 and status in ("running", "exited")  # the client was ended at the time limit
    if late or (status == "exited" and code == str(done.returncode)):
        done.stderr += "\nthe container ran out of memory" if memory == "true" else ""
        return done
    why, waits = off(sw)
    lines = done.stderr.strip().splitlines()
    said = [x for x in lines if x.startswith("docker: ")] or [x for x in lines if x.strip() and "--help" not in x][-1:]
    said = short(" ".join(said)) or "Docker gave no reason"
    raise Stopped(why or f"the container did not run to its end: {said}", waits, midway=bool(why))


def for_card(*projects):
    """What a bot has to know about it, because what passes in its own folder may fail in the container."""
    lines = []
    for p in projects:
        c = {} if wrong(p) else setting(p)
        if c:
            net = "a network" if c.get("network") else "no network"
            mine = f" {', '.join(c['own'])}: the container has its own, and keeps it." if c.get("own") else ""
            repo = f" of {p['repo_name']}" if p.get("repo_name") else ""
            what = (
                "The proof, the project's checks and the push gate"
                if gated(p)
                else "The proof and the project's checks"
            )
            lines.append(
                f"\n{what}{repo} run in the Docker image {c['image']}, on Linux. Each one gets a new copy "
                f"of the folder, so it does not find what an earlier one wrote. There is {net}, no Docker, and none of the "
                f"environment variables that you see. Git can be read there, and not written.{mine} A command that needs more "
                "than that fails there, also if it passes for you.\n"
            )
    return "".join(dict.fromkeys(lines))


def install(sw, p, folder):
    """The project's own set-up inside the container, which may use the network. Nothing if there is none. It starts with empty
    folders, or a package that an earlier version of the change had asked for would still be there."""
    cmd = "" if wrong(p) else setting(p).get("setup", "")
    if not cmd:
        return None
    try:
        remove(own(folder))
    except OSError as e:
        raise Stopped(f"could not empty the folders that the container keeps: {e}") from e
    return run(sw, p, cmd, folder, sw.PROOF_TIMEOUT, network=True)


def stop(sw, p, folder):
    """Ends what was left running for this folder by a step that was killed, also if the project uses no container any more."""
    if not setting(p) and not box(folder).exists() and not sw.inside.room(folder).exists():
        return
    found = sw.sh(["docker", "ps", "-aq", "--filter", f"label={LABEL}={folder}"], timeout=20)
    if found.stdout.split():
        found = sw.sh(["docker", "rm", "-f", "-v", *found.stdout.split()], timeout=60)
    if found.returncode and sw.docker_up():  # if Docker is off, nothing runs
        raise Stopped("could not end a container that was left: " + found.stderr.strip()[-200:])
    remove(box(folder))


def drop(sw, p, folder):
    """All that was kept for this folder goes."""
    try:
        stop(sw, p, folder)
    finally:
        remove(own(folder))
        remove(sw.inside.room(folder))
