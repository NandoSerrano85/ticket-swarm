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
KEYS = {"image": str, "setup": str, "own": list, "network": bool, "memory": str}
PROCESSES = 4096  # for one container. Enough for a large test run, and too few to stop the computer
# copies that share the space if the disk can
COPY = ["cp", "-cRp"] if sys.platform == "darwin" else ["cp", "-a", "--reflink=auto"]


class Stopped(Exception):
    """The container could not do its work, so nobody knows whether the command passes. `waits` is "docker" if it is only that
    Docker is off."""

    def __init__(self, why, waits=""):
        super().__init__(why)
        self.waits = waits


def unset(p):
    c = p.get("container")
    return c is None or c is False or c == ""  # not `in`: 0 is equal to False


def setting(p):
    c = {} if unset(p) else p["container"]
    return {"image": c} if isinstance(c, str) else c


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
    """(why Docker does not answer, "docker" if it only has to be started), or nothing if it does."""
    if sw.docker_up():
        return "", ""
    r = sw.sh(["docker", "version"], timeout=20)
    if r.returncode == 127:
        return "Docker is not installed", ""
    if "permission denied" in r.stderr.lower():
        return "you may not use Docker on this computer", ""
    return "Docker is not running", "docker"


def begin(sw, p, folder):
    """Before the commands of one step: ends what a killed step left, and stops the step if no command could run."""
    if wrong(p):
        raise Stopped(wrong(p))
    stop(sw, p, folder)
    if not setting(p):
        return
    image = setting(p)["image"]
    if sw.sh(["docker", "image", "inspect", image], timeout=60).returncode:
        why, waits = off(sw)
        raise Stopped(why or f"the Docker image {image} is not on this computer. Build it or pull it", waits)


def own(folder):
    """What the container keeps apart, such as packages for Linux on a Mac."""
    return folder.with_name(folder.name + ".own")


def box(folder):
    """The copy for one command. While it is there, a container may be running."""
    return folder.with_name(folder.name + ".box")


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
                raise Stopped("could not copy the folder for the container: " + r.stderr.strip()[-200:])


def remove(path):
    """Removes a folder also if a command made parts of it read-only, as Go does with its packages."""
    if path.is_symlink():
        return path.unlink()
    if path.exists():
        for d, _, _ in os.walk(path):  # from the top, so each folder can be read when its turn comes
            os.chmod(d, 0o700)
        shutil.rmtree(path)


def run(sw, p, cmd, folder, timeout, at=None, network=False):
    """Like `sw.sh` for a command of the project. `at` is the path that the folder gets inside, if it is not its own."""
    if wrong(p):
        raise Stopped(wrong(p))
    if not setting(p):
        return sw.sh(cmd, cwd=folder, timeout=timeout)
    c, at, to, name = setting(p), at or folder, box(folder), f"swarm-{uuid.uuid4().hex[:16]}"
    shared = sw.git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    if not shared or not (folder / ".git").is_file():
        raise Stopped("this folder is not a worktree")
    # `.git` is read-only too, so that git in the container sees the real one
    mounts = [(to, at, ""), (folder / ".git", at / ".git", ",readonly"), (shared, shared, ",readonly")]
    mounts += [(own(folder) / x, at / x, "") for x in c.get("own", [])]
    if any(re.search(r'[,"\n]', f"{a}{b}") for a, b, _ in mounts):
        raise Stopped("a folder with a comma or a quote in its path cannot be given to a container")
    args = ["docker", "run", "--init", "--pull", "never", "--name", name, "--label", f"{LABEL}={folder}"]
    args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", f"{os.getuid()}:{os.getgid()}"]
    args += ["--pids-limit", str(PROCESSES), *(["--memory", c["memory"]] if "memory" in c else [])]
    args += [] if network or c.get("network") else ["--network", "none"]
    for a, b, how in mounts:
        args += ["--mount", f"type=bind,source={a},target={b}{how}"]
    args += ["--env", "HOME=/tmp", "--workdir", str(at), "--entrypoint", "sh", c["image"], "-c", cmd]
    try:
        try:  # what is mounted has to be there, or Docker makes it, and then it belongs to root
            remove(to)
            to.mkdir()
            if own(folder).is_symlink():
                own(folder).unlink()
            fill(sw, folder, to, c.get("own", []))
            (to / ".git").touch()
            for x in c.get("own", []):
                if os.path.realpath(to / x) != os.path.join(os.path.realpath(to), x):
                    raise Stopped(f"{x} leads out of the checkout")
                for d in (to / x, own(folder) / x):
                    d.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise Stopped(f"could not prepare the folders for the container: {e.strerror or e}") from e
        return ran(sw, name, sw.sh(shlex.join(args), cwd=folder, timeout=timeout))
    finally:
        sw.sh(["docker", "rm", "-f", name], timeout=60)
        with contextlib.suppress(OSError):  # the next command tries again, and says so if it cannot
            remove(to)


def ran(sw, name, done):
    """The result, if Docker says that the command really ran and ended like this. No text and no exit code of the client can
    tell that alone: a proof may print or return anything."""
    look = sw.sh(["docker", "inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", name], timeout=20)
    status, _, code = look.stdout.strip().partition(" ")
    late = done.returncode == 124 and status in ("running", "exited")  # the client was ended at the time limit
    if late or (status == "exited" and code == str(done.returncode)):
        return done
    why, waits = off(sw)
    said = security.redact(" ".join(done.stderr.strip().splitlines()[-1:]))[:200]
    raise Stopped(why or f"the container did not run to its end: {said or 'Docker gave no reason'}", waits)


def for_card(*projects):
    """What a bot has to know about it, because what passes in its own folder may fail in the container."""
    lines = []
    for p in projects:
        c = {} if wrong(p) else setting(p)
        if c:
            net = "a network" if c.get("network") else "no network"
            mine = f" {', '.join(c['own'])}: the container has its own." if c.get("own") else ""
            repo = f" of {p['repo_name']}" if p.get("repo_name") else ""
            lines.append(
                f"\nThe proof and the project's checks{repo} run in the Docker image {c['image']}, on Linux. Each one gets a new copy "
                f"of the folder, so it finds nothing that an earlier one left. There is {net}, no Docker, and none of the "
                f"environment variables that you see. Git can be read there, and not written.{mine} A command that needs more "
                "than that fails there, also if it passes for you.\n"
            )
    return "".join(dict.fromkeys(lines))


def install(sw, p, folder):
    """The project's own set-up inside the container, which may use the network. Nothing if there is none."""
    cmd = "" if wrong(p) else setting(p).get("setup", "")
    return run(sw, p, cmd, folder, sw.PROOF_TIMEOUT, network=True) if cmd else None


def stop(sw, p, folder):
    """Ends what was left running for this folder by a step that was killed, also if the project uses no container any more."""
    if not setting(p) and not box(folder).exists():
        return
    found = sw.sh(["docker", "ps", "-aq", "--filter", f"label={LABEL}={folder}"], timeout=20)
    if found.stdout.split():
        found = sw.sh(["docker", "rm", "-f", *found.stdout.split()], timeout=60)
    if found.returncode and sw.docker_up():  # if Docker is off, nothing runs
        raise Stopped("could not end a container that was left: " + found.stderr.strip()[-200:])
    remove(box(folder))


def drop(sw, p, folder):
    """All that was kept for this folder goes."""
    try:
        stop(sw, p, folder)
    finally:
        remove(own(folder))
