"""Runs a project's own commands in a Docker container, if the project names an image for it.

A proof runs code that a bot wrote. Without a container it runs as you, and can read and change all that you can. In one it
sees the item's folder and, read-only, git's own folder of the repo, and it has no network. The folder keeps its full path, so
nothing in it has to change. If a setting here is wrong, nothing runs: it never falls back to running outside."""

import os
import re
import shlex
import shutil
import subprocess
import uuid

IMAGE = re.compile(r"[A-Za-z0-9][\w./:@-]*")  # and so never an option
PART = re.compile(r"(?!\.\.?/|\.\.?$|\.git(/|$))[\w@.+-][\w@.+ -]*(/(?!\.\.?/|\.\.?$)[\w@.+-][\w@.+ -]*)*")
LABEL = "ticketswarm"
KEYS = {"image": str, "setup": str, "own": list, "network": bool}


def setting(p):
    c = p.get("container")
    if c in (None, False, ""):
        return {}
    return {"image": c} if isinstance(c, str) else c


def wrong(p):
    """What is wrong with the setting, or nothing."""
    c = setting(p)
    if c == {} and p.get("container") in (None, False, ""):
        return ""
    if not isinstance(c, dict) or not isinstance(c.get("image"), str) or not IMAGE.fullmatch(c["image"]):
        return "container must name a Docker image"
    for k, v in c.items():
        if k not in KEYS or not isinstance(v, KEYS[k]):
            return f"container has a setting that is unknown or of the wrong kind: {str(k)[:40]}"
    if any(not isinstance(x, str) or not PART.fullmatch(x) for x in c.get("own", [])):
        return "container.own must be a list of folders inside the checkout, such as node_modules"
    return ""


def not_ready(sw, p):
    """(why no command can run now, "docker" if it is only that Docker is off). Asks Docker, so it takes a moment."""
    if not setting(p) and not wrong(p):
        return "", ""
    if wrong(p):
        return wrong(p), ""
    image = setting(p)["image"]
    if sw.sh(["docker", "image", "inspect", image], timeout=60).returncode == 0:
        return "", ""
    if not sw.docker_up():
        return "Docker is not running", "docker"
    return f"the Docker image {image} is not on this computer. Build it or pull it", ""


def own(folder):
    """What the container keeps apart, such as packages for Linux on a Mac."""
    return folder.with_name(folder.name + ".own")


def run(sw, p, cmd, folder, timeout, at=None, network=False):
    """Like `sw.sh` for a command of the project. `at` is the path that the folder gets inside, if it is not its own."""
    if not setting(p) and not wrong(p):
        return sw.sh(cmd, cwd=folder, timeout=timeout)
    no = lambda why: subprocess.CompletedProcess(cmd, 125, "", why)  # noqa: E731
    if wrong(p):
        return no(wrong(p))
    c, at, name = setting(p), at or folder, f"swarm-{uuid.uuid4().hex[:16]}"
    shared = sw.git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    if not shared or not (folder / ".git").is_file():
        return no("this folder is not a worktree")
    # `.git` is read-only too. It says where git's settings are, and those can name programs that run outside
    mounts = [(folder, at, ""), (folder / ".git", at / ".git", ",readonly"), (shared, shared, ",readonly")]
    for x in c.get("own", []):
        inside = folder / x
        if os.path.realpath(inside) != os.path.join(os.path.realpath(folder), x):
            return no(f"{x} leads out of the checkout")
        try:  # or Docker makes them, and then they belong to root
            inside.mkdir(parents=True, exist_ok=True)
            (own(folder) / x).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return no(f"could not make {x} for the container: {e.strerror}")
        mounts.append((own(folder) / x, at / x, ""))
    if any(re.search(r'[,"\n]', f"{a}{b}") for a, b, _ in mounts):
        return no("a folder with a comma or a quote in its path cannot be given to a container")
    args = ["docker", "run", "--rm", "--init", "--pull", "never", "--name", name, "--label", f"{LABEL}={folder}"]
    args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", f"{os.getuid()}:{os.getgid()}"]
    args += [] if network or c.get("network") else ["--network", "none"]
    for a, b, how in mounts:
        args += ["--mount", f"type=bind,source={a},target={b}{how}"]
    args += ["--env", "HOME=/tmp", "--workdir", str(at), "--entrypoint", "sh", c["image"], "-c", cmd]
    done = None
    try:
        done = sw.sh(shlex.join(args), cwd=folder, timeout=timeout)
        return done
    finally:
        if done is None or done.returncode == 124:  # only Docker's client was ended, and not what it had started
            sw.sh(["docker", "rm", "-f", name], timeout=60)


def install(sw, p, folder):
    """The project's own set-up inside the container, which may use the network. Nothing if there is none."""
    cmd = "" if wrong(p) else setting(p).get("setup", "")
    return run(sw, p, cmd, folder, sw.PROOF_TIMEOUT, network=True) if cmd else None


def stop(sw, p, folder):
    """Ends what was left running for this folder by a step that was killed."""
    if setting(p) and not wrong(p):
        found = sw.sh(["docker", "ps", "-aq", "--filter", f"label={LABEL}={folder}"], timeout=20).stdout.split()
        if found:
            sw.sh(["docker", "rm", "-f", *found], timeout=60)


def drop(sw, p, folder):
    """All that was kept for this folder goes, also if the project uses no container any more."""
    stop(sw, p, folder)
    if own(folder).is_symlink():
        own(folder).unlink()
    elif own(folder).exists():
        shutil.rmtree(own(folder))
