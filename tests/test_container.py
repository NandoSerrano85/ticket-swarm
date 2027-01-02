"""A project's own commands in a container. Run: python3 -B tests/test_container.py

Docker is fake here. It runs the command in the folder that would be mounted, and writes down what it was asked for and how
each container ended. A file next to it says what goes wrong."""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_review import without_tests  # noqa: E402

FAKE = r"""#!%s
import json, os, subprocess, sys
home, a = os.path.dirname(os.path.abspath(__file__)), sys.argv[1:]
has = lambda name: os.path.exists(os.path.join(home, name))
with open(os.path.join(home, "calls"), "a") as f:
    f.write(json.dumps(a) + "\n")
if has("denied"):
    sys.exit("permission denied while trying to connect to the docker API at unix:///x.sock")
if has("off"):
    sys.exit("failed to connect to the docker API at unix:///x.sock; check if the daemon is running")
if a[0] == "image":
    sys.exit(has("no-image"))
if a[0] == "ps":
    print("abc" if has("left") else "")
if a[0] == "rm" and has("stuck"):
    sys.exit("could not kill it")
if a[0] == "inspect":
    if not has(a[-1]):
        sys.exit("no such object")
    print(open(os.path.join(home, a[-1])).read())
if a[0] == "run":
    def state(x):
        with open(os.path.join(home, a[a.index("--name") + 1]), "w") as f:
            f.write(x)
    if has("no-sh"):
        state("created 127 false")
        print(open(os.path.join(home, "no-sh")).read(), file=sys.stderr)
        sys.exit(127)
    if has("slow"):
        state("created 0 false")
        import time
        time.sleep(30)
    mounts = [dict(x.partition("=")[::2] for x in m.split(",")) for k, m in zip(a, a[1:]) if k == "--mount"]
    at = a[a.index("--workdir") + 1]
    where = next(m["source"] for m in mounts if m["target"] == at)
    for m in (m for m in mounts[3:] if "readonly" not in m):  # folders that the container keeps
        inside = os.path.join(where, os.path.relpath(m["target"], at))
        os.rmdir(inside)
        os.symlink(m["source"], inside)
    if has("not-mine") and "swarm-try" in a[-1]:
        state("exited 1 false")
        sys.exit("cannot create swarm-try: Permission denied")
    env = {"PATH": os.environ["PATH"], "INSIDE": "yes", "AT": at, "BIN": home}
    env["NET"] = "none" if "--network" in a else "yes"
    state("running 0 false")
    code = subprocess.run(["sh", *a[-2:]], cwd=where, env=env).returncode
    if has("dies") and "swarm-try" not in a[-1]:  # Docker went away while it ran
        os.remove(os.path.join(home, "dies"))
        open(os.path.join(home, "off"), "w").close()
        print("Error waiting for container: the client connection is closing", file=sys.stderr)
        sys.exit(125)
    if has("killed"):  # by somebody else, and only once
        os.remove(os.path.join(home, "killed"))
        state("exited 137 false")
        sys.exit(137)
    if has("no-memory"):
        state("exited 137 true")
        sys.exit(137)
    if has("restarts"):  # Docker ended the container, and is back already
        state("exited 137 false")
        sys.exit(125)
    state(f"exited {code} false")
    sys.exit(code)
"""
INSIDE = 'test "$INSIDE" = yes'
OUTSIDE = 'test -z "$INSIDE"'


class Setting(without_tests(test_swarm.Base)):
    def test_what_is_wrong_is_named(self):
        c = self.s.steps.container
        self.assertIn("must name", c.wrong({"container": 0}))  # 0 is equal to False, and it switches nothing off
        for v in (None, False, ""):
            self.assertEqual((c.setting({"container": v}), c.wrong({"container": v})), ({}, ""))
        self.assertEqual((c.setting({}), c.wrong({})), ({}, ""))
        for v in (
            "node:22",
            "ghcr.io/me/app@sha256:ab",
            {"image": "x", "setup": "s", "own": ["a", "web/b", "web/bc"], "network": True, "memory": "4g"},
            {"image": "x", "gate": True},
            {"image": "x", "gate": False},
        ):
            self.assertEqual(c.wrong({"container": v}), "", v)
        for v, want in (
            (True, "must name"),
            ({}, "must name"),
            ([], "must name"),
            ("--privileged", "must name"),
            ("a b", "must name"),
            ({"image": ""}, "must name"),
            ({"image": "x", "netwrok": True}, "unknown"),
            ({"image": "x", "network": "none"}, "unknown"),
            ({"image": "x", "gate": "yes"}, "wrong kind: gate"),
            ({"image": "x", "gate": 1}, "wrong kind: gate"),
            ({"image": "x", "gate": None}, "wrong kind: gate"),
            ({"image": "x", "own": "node_modules"}, "unknown"),
            ({"image": "x", "own": [1]}, "inside"),
            ({"image": "x", "own": ["a", "a/b/c"]}, "lies in another"),
            ({"image": "x", "own": ["A/b", "a"]}, "lies in another"),
            ({"image": "x", "own": ["a", "a"]}, "twice"),
            ({"image": "x", "setup": "npm ci"}, "needs container.own"),
            ({"image": "x", "memory": "lots"}, "a size such as 4g"),
        ):
            self.assertIn(want, c.wrong({"container": v}), v)
        for x in ("..", "../x", "a/..", "a/../b", "/etc", "", ".", ".git", ".git/hooks", "a,b", "a\nb"):
            self.assertIn("inside", c.wrong({"container": {"image": "x", "own": [x]}}), x)


class Fake:
    def fake(self):
        self.bin = self.d / "bin"
        self.bin.mkdir()
        (self.bin / "docker").write_text(FAKE % sys.executable)
        (self.bin / "docker").chmod(0o755)
        for env in (self.s.ENV, self.s.CLEAN_ENV):
            env["PATH"] = f"{self.bin}:{env['PATH']}"
        self.s.CLEAN_ENV.pop("INSIDE", None)
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("node_modules\n")
        self.c = self.s.steps.container
        self.s.steps.faults.SPARE = self.c.SPARE = 0

    def flag(self, name, on=True, text=""):
        (self.bin / name).write_text(text) if on else (self.bin / name).unlink()

    def calls(self, kind="run"):
        """What Docker was asked for, without the short try before each step."""
        f = self.bin / "calls"
        got = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        return [x for x in got if x[0] == kind and x[-1] != self.c.TRY]


class Run(Fake, without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        self.fake()

    def settings(self, **k):
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, "container": "app:dev", **k})
        self.st["seal"] = self.s.seal()
        return self.s.projects()["p"]

    def make(self, i, **k):
        self.item(i, **k)
        self.s.worktree(self.s.projects()["p"], i)

    def verify(self, proof=INSIDE, path="app/a.txt", **k):
        self.settings(**k)
        if not (self.repo / ".worktrees/swarm-x").exists():
            self.make("x", proof=proof, area=["app"], refactor=True)
            self.commit("x", path, "changed\n")
        self.wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        self.s.do_verify("p", "x")
        self.r = self.s.load(self.s.ROOT / "jobs/p-x-verify.json", {})
        return self.r

    def test_without_the_setting_nothing_asks_docker(self):
        r = self.verify(proof=OUTSIDE, container=None, checks=[OUTSIDE])
        self.assertTrue(r["ok"], r)
        self.assertFalse((self.bin / "calls").exists())

    def test_the_proof_and_the_checks_run_inside(self):
        r = self.verify(checks=[INSIDE])
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.calls()), 2)

    def test_what_the_container_may_see_and_do(self):
        self.verify()
        a, wt = self.calls()[0], str(self.wt)
        git = str(Path(os.path.realpath(self.repo)) / ".git")
        self.assertEqual(
            [m for k, m in zip(a, a[1:]) if k == "--mount"],
            [
                f"type=bind,source={wt}.box,target={wt}",
                f"type=bind,source={wt}/.git,target={wt}/.git,readonly",
                f"type=bind,source={git},target={git},readonly",
            ],
        )
        for k, v in (
            ("--network", "none"),
            ("--cap-drop", "ALL"),
            ("--security-opt", "no-new-privileges"),
            ("--user", f"{os.getuid()}:{os.getgid()}"),
            ("--pull", "never"),
            ("--env", "HOME=/tmp"),
            ("--label", f"ticketswarm={wt}"),
            ("--pids-limit", "4096"),
        ):
            self.assertEqual([b for x, b in zip(a, a[1:]) if x == k], [v], k)
        self.assertIn("--init", a)
        self.assertNotIn("--memory", a)
        self.assertEqual(self.calls("rm")[-1], ["rm", "-f", "-v", a[a.index("--name") + 1]])
        for x in ("HTTP_PROXY", "https_proxy", "NO_PROXY"):  # Docker's settings can bring them along
            self.assertIn(f"--env={x}=", a)
        self.verify(container={"image": "app:dev", "memory": "4g"})
        self.assertIn(["--memory", "4g"], [list(x) for x in zip(self.calls()[-1], self.calls()[-1][1:])])
        self.assertEqual(a[-5:], ["--entrypoint", "sh", "app:dev", "-c", INSIDE])

    def test_the_same_proof_without_the_change_runs_inside_too(self):
        self.settings()
        self.make("x", proof=INSIDE + " && grep -q new app/a.txt", area=["app"])
        self.commit("x", "app/a.txt", "new\n")
        self.commit("x", "app/a.test.txt", "new\n")
        r = self.verify()
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.calls()), 2)

    def test_a_failed_proof_still_fails(self):
        r = self.verify(proof=INSIDE + " && echo oh no && exit 3")
        self.assertEqual((r["ok"], r["why"], r["infra"]), (False, "proof failed (exit 3)", False))
        self.assertIn("oh no", r["tail"])

    def test_a_wrong_setting_never_falls_back_to_running_outside(self):
        for v in (True, {"image": "x", "extra": 1}):
            r = self.verify(proof="touch ../ran", container=v)
            self.assertEqual((r["ok"], r["infra"], r["waits"]), (False, True, "container"))
            self.assertIn("container", r["why"])
            with self.assertRaises(self.c.Stopped):
                self.c.run(self.s, {"container": v}, "touch ../ran", self.wt, 9)
        self.assertFalse((self.wt.parent / "ran").exists())

    def test_a_wrong_setting_starts_nothing_and_is_told(self):
        p = self.settings(container={"image": "x", "extra": 1})
        self.assertIn("container has a setting that is unknown", str(self.s.holds(self.st, "p", p, {}, 0)))
        p = self.settings(container="x")
        self.assertEqual(self.s.holds(self.st, "p", p, {}, 0), [])
        many = {**p, "repos": {"a": {"repo": "/a"}, "b": {"repo": "/b", "container": True}}}
        self.assertIn("must name a Docker image", str(self.s.holds(self.st, "p", many, {}, 0)))

    def test_docker_that_is_off_costs_no_attempt(self):
        self.flag("off")
        r = self.verify()
        self.assertEqual((r["ok"], r["waits"], r["why"]), (False, "docker", "Docker is not running"))
        self.st["items"]["p/x"].update(state="verifying", pid=0, attempt=1)
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["why"]), ("verifying", "waiting for Docker to start"))
        self.assertEqual([k for k, _ in self.s.holds(self.st, "p", self.s.projects()["p"], {}, 0)], ["docker"])
        self.waits_quietly()
        self.flag("off", False)
        self.tick()
        self.tick()
        self.assertEqual((self.st["items"]["p/x"]["state"], self.st["items"]["p/x"]["attempt"]), ("publishing", 1))

    def test_docker_that_stops_in_the_middle(self):
        """Its exit code says nothing about the proof."""
        for proof in ("true", "false", "exit 125"):
            self.flag("dies")
            r = self.verify(proof=proof)
            self.assertEqual((r["ok"], r["waits"], r["why"]), (False, "docker", "Docker is not running"))
            self.flag("off", False)

    def test_docker_that_starts_again_in_the_middle(self):
        self.flag("restarts")
        r = self.verify(proof="true")
        self.assertEqual((r["ok"], r["infra"], r["waits"]), (False, True, ""))
        self.assertIn("the container did not run to its end", r["why"])

    def test_a_proof_cannot_say_that_docker_failed(self):
        r = self.verify(proof="echo 'failed to connect to the docker API' >&2; exit 125")
        self.assertEqual((r["ok"], r["infra"], r["waits"], r["why"]), (False, False, "", "proof failed (exit 125)"))

    def test_docker_that_stops_while_the_change_is_taken_out(self):
        """A failure there would mean that the proof tests the change."""
        self.settings()
        self.make("x", proof='grep -q new app/a.txt || touch "$BIN/dies"', area=["app"])
        self.commit("x", "app/a.txt", "new\n")
        self.commit("x", "app/a.test.txt", "new\n")
        r = self.verify()
        self.assertEqual((r["ok"], r["waits"], len(self.calls())), (False, "docker", 2))
        self.assertEqual((self.wt / "app/a.txt").read_text(), "new\n")
        self.assertEqual(self.s.git(self.wt, "status", "--porcelain").stdout, "")

    def test_a_container_that_cannot_start_blames_nobody(self):
        help = "\nRun 'docker run --help' for more information"
        self.flag("no-sh", text="no such file" + help)
        self.assertTrue(self.verify()["why"].endswith("did not run to its end: no such file"), self.r)
        self.flag(
            "no-sh",
            text="docker: Error response from daemon: exec sh not found, token ghp_" + "a1B2" * 9 + ".\nmore" + help,
        )
        r = self.verify()
        self.assertNotIn("a1B2", r["why"])
        self.assertEqual((r["ok"], r["infra"], r["waits"]), (False, True, ""))
        self.assertIn(
            "the container did not run to its end: docker: Error response from daemon: exec sh not found, token [hidden].",
            r["why"],
        )
        self.assertEqual(r["sha"], self.s.git(self.wt, "rev-parse", "HEAD").stdout.strip())

    def test_docker_that_is_not_there_or_not_allowed(self):
        self.flag("denied")
        r = self.verify()
        self.assertEqual(
            (r["why"], r["waits"], r["infra"]), ("you may not use Docker on this computer", "container", True)
        )
        (self.bin / "docker").unlink()
        for env in (self.s.ENV, self.s.CLEAN_ENV):
            env["PATH"] = ":".join(
                x for x in env["PATH"].split(":") if not os.path.exists(os.path.join(x, "docker")) or x == str(self.bin)
            )
        r = self.verify()
        self.assertEqual((r["why"], r["waits"], r["infra"]), ("Docker is not installed", "container", True))

    def test_nothing_that_a_command_writes_is_ever_used_outside(self):
        """Git, hooks and packages outside could run it."""
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write(".husky\nkept\n")
        self.settings()
        write = (
            "mkdir -p vendor/.git .husky && touch .husky/pre-push vendor/.git/config kept/new && echo bad > app/a.txt"
        )
        self.make(
            "x", proof=f"{INSIDE} && test -f kept/old && test ! -e app/lib/bin && {write}", area=["app"], refactor=True
        )
        self.commit("x", "app/a.txt", "changed\n")
        self.wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        for x in ("kept/old", "app/lib/bin", "app/lib2/bin"):  # git ignores them, or they are in its way
            (self.wt / x).parent.mkdir(parents=True, exist_ok=True)
            (self.wt / x).write_text("")
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("lib\nlib2\n")
        r = self.verify(
            container={"image": "app:dev", "own": ["app/lib"]}, checks=["test ! -e .husky -a -f app/lib2/bin"]
        )
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.wt / "app/a.txt").read_text(), "changed\n")
        for x in ("vendor", ".husky", "kept/new"):
            self.assertFalse((self.wt / x).exists(), x)
        self.assertTrue((self.wt / "app/lib/bin").exists())
        self.assertFalse(self.c.box(self.wt).exists())

    def test_a_copy_that_cannot_be_made_blames_nobody(self):
        self.c.COPY = ["false"]
        r = self.verify()
        self.assertIn("can be named in container.own", r["why"])
        self.assertEqual((r["ok"], r["infra"], r["waits"], self.calls()), (False, True, "", []))
        self.assertIn("could not copy the folder", r["why"])
        self.c.fill = lambda *a: (_ for _ in ()).throw(OSError(28, "No space left"))
        self.assertIn("could not prepare the folders for the container: No space left", self.verify()["why"])
        self.c.SPARE = 2**80
        self.assertIn("too little free disk space", self.verify()["why"])

    def test_a_copy_is_only_made_if_there_is_space(self):
        self.verify()
        for x in ("lib/big", "kept/lib/big"):
            (self.wt / x).parent.mkdir(parents=True)
            (self.wt / x).write_bytes(b"x" * 2**21)
        both, one = self.c.size(self.wt, []), self.c.size(self.wt, ["kept/lib"])
        self.assertTrue(both - one >= 2**21 and one >= 2**21, (both, one))
        real = self.c.shutil.disk_usage
        self.addCleanup(setattr, self.c.shutil, "disk_usage", real)
        self.c.shutil.disk_usage = lambda _: real("/")._replace(free=3 * 2**20)
        with self.assertRaisesRegex(self.c.Stopped, "too little free disk space"):
            self.c.run(self.s, self.settings(), "true", self.wt, 9)
        p = self.settings(container={"image": "app:dev", "own": ["kept/lib"]})
        self.assertEqual(self.c.run(self.s, p, "true", self.wt, 9).returncode, 0)
        with open(self.repo / ".git/info/exclude", "a") as x:
            x.write("lib\n")
        f = self.s.steps.faults
        with self.assertRaisesRegex(RuntimeError, "too little free disk space"):  # here each command copies the copy
            f.copy(self.s, p, self.wt, "HEAD", lambda: 99)
        self.c.shutil.disk_usage = real
        (self.wt / "kept/lib2").mkdir()
        (self.wt / "kept/lib2/a").write_text("")
        with open(self.repo / ".git/info/exclude", "a") as x:
            x.write("kept\n")
        to = f.copy(self.s, p, self.wt, "HEAD", lambda: 99)
        self.assertEqual([(to / x).exists() for x in ("lib/big", "kept/lib2/a", "kept/lib")], [True, True, False])

    def test_an_image_that_is_missing_blames_nobody(self):
        self.flag("no-image")
        r = self.verify()
        self.assertEqual((r["ok"], r["waits"], r["infra"]), (False, "container", True))
        self.assertIn("the Docker image app:dev is not on this computer", r["why"])
        self.assertEqual(self.calls(), [])

    def test_setup_and_folders_of_its_own(self):
        """A Mac and a container need other packages, so the container keeps its own."""
        up = INSIDE + ' && test "$NET" = yes && touch node_modules/made app/lib/made made'
        box = {"image": "app:dev", "own": ["node_modules", "app/lib"], "setup": up}
        proof = 'test "$NET" = none && test -f node_modules/made -a -f app/lib/made -a ! -e made'
        r = self.verify(proof=proof, container=box)
        self.assertTrue(r["ok"], r)
        setup, proof = self.calls()
        self.assertNotIn("--network", setup)
        self.assertIn("--network", proof)
        wt = str(self.wt)
        for a in (setup, proof):
            for x in box["own"]:
                self.assertIn(f"type=bind,source={wt}.own/{x},target={wt}/{x}", a)
                self.assertTrue((Path(wt + ".own") / x / "made").exists())
                self.assertFalse((self.wt / x).exists())
        self.verify(container={**box, "network": True})
        self.assertNotIn("--network", self.calls()[-1])

    def test_a_setup_that_fails(self):
        box = {"image": "app:dev", "own": ["lib"], "setup": "echo no such package; exit 4"}
        r = self.verify(container=box)
        self.assertEqual((r["ok"], r["infra"], len(self.calls())), (False, True, 2))  # it fails without the change too
        self.assertIn("the container's setup failed (exit 4)", r["why"])
        self.assertIn("no such package", r["tail"])
        # and here only with it
        r = self.verify(container={**box, "setup": "! grep changed app/a.txt"})
        self.assertEqual((r["ok"], r["infra"], len(self.calls())), (False, False, 5))
        self.assertIn("the container's setup failed (exit 1)", r["why"])
        self.assertEqual((self.wt / "app/a.txt").read_text(), "changed\n")
        # what it is compared with is where the branch began, and not what main is by now
        self.land("app/a.txt", "changed\n")
        self.s.git(self.wt, "fetch", "-q", "origin")
        self.assertFalse(self.verify(container={**box, "setup": "! grep changed app/a.txt"})["infra"])
        # what the first run left does not make the others fail
        left = "if test -e lib/bad; then exit 1; fi; grep changed app/a.txt && touch lib/bad && exit 1 || true"
        self.assertFalse(self.verify(container={**box, "setup": left})["infra"])
        # a server that did not answer once
        once = 'test -e "$BIN/up" || { touch "$BIN/up"; exit 1; }'
        r = self.verify(container={**box, "setup": once})
        self.assertTrue(r["ok"], r)
        self.flag("dies")
        self.assertEqual(self.verify(container=box)["waits"], "docker")

    def test_a_folder_of_its_own_never_leads_out(self):
        self.verify()
        out = self.d / "out"
        out.mkdir()
        os.symlink(out, self.wt / "lib")
        p = self.settings(container={"image": "app:dev", "own": ["lib/x"]})
        with self.assertRaisesRegex(self.c.Stopped, "lib/x leads out of the checkout"):
            self.c.run(self.s, p, "true", self.wt, 9)
        p = self.settings(container={"image": "app:dev", "own": ["lib"]})  # the link itself is not copied
        os.symlink(out, self.c.own(self.wt))
        self.assertEqual(self.c.run(self.s, p, "touch lib/new", self.wt, 9).returncode, 0)
        self.assertTrue((self.c.own(self.wt) / "lib/new").exists())
        self.assertEqual((list(out.iterdir()), self.c.box(self.wt).exists()), ([], False))

    def test_a_folder_that_docker_could_misread(self):
        p, wt = self.settings(), self.d / "a,b"
        self.s.git(self.repo, "worktree", "add", "-q", "--detach", str(wt))
        with self.assertRaisesRegex(self.c.Stopped, "comma"):
            self.c.run(self.s, p, "true", wt, 9)
        with self.assertRaisesRegex(self.c.Stopped, "not a worktree"):
            self.c.run(self.s, p, "true", self.d, 9)
        self.assertEqual(self.calls(), [])

    def test_a_command_that_runs_too_long_is_ended_inside_too(self):
        """Ending Docker's client does not end the container."""
        self.verify()
        r = self.c.run(self.s, self.settings(), "sleep 30", self.wt, 1)
        name = self.calls()[-1][self.calls()[-1].index("--name") + 1]
        self.assertEqual((r.returncode, self.calls("rm")[-1]), (124, ["rm", "-f", "-v", name]))
        self.assertIn("timed out", r.stderr)

    def test_docker_that_hangs_blames_nobody(self):
        self.verify()
        real = self.s.sh

        def sh(cmd, *a, **k):
            slow = cmd[0] == "docker" and cmd[1] in ("inspect", "version")
            return self.s.subprocess.CompletedProcess(cmd, 124, "", "timed out") if slow else real(cmd, *a, **k)

        self.s.sh = sh
        with self.assertRaises(self.c.Stopped) as x:
            self.c.run(self.s, self.settings(), "sleep 30", self.wt, 1)
        self.assertEqual((str(x.exception), x.exception.waits), ("Docker is not running", "docker"))

    def test_the_set_up_has_a_time_limit(self):
        self.s.PROOF_TIMEOUT = 1
        r = self.verify(container={"image": "app:dev", "own": ["lib"], "setup": "sleep 30"})
        self.assertIn("the container's setup failed (exit 124)", r["why"])

    def test_what_a_killed_step_left_is_ended(self):
        self.verify()
        (self.bin / "calls").unlink()
        self.assertEqual(self.s.git(self.repo, "worktree", "add", "-q", "--detach", f"{self.wt}.faults").returncode, 0)
        self.flag("left")
        self.verify()
        self.assertEqual([x for x in self.calls("rm") if "abc" in x], [["rm", "-f", "-v", "abc"]] * 2)
        for folder, a in zip((f"{self.wt}.faults", self.wt), self.calls("ps")):
            self.assertIn(f"label=ticketswarm={folder}", a)

    def test_a_long_reason_keeps_its_end(self):
        got = self.c.short("docker: Error " + "x" * 900 + " permission denied")
        self.assertTrue(got.startswith("docker: Error") and got.endswith("permission denied") and len(got) <= 300, got)
        self.assertEqual(self.c.short("a b"), "a b")

    def test_a_folder_without_any_rights(self):
        """Tests for "permission denied" leave one behind."""
        self.verify(container={"image": "app:dev", "own": ["lib"], "setup": "true"})
        p, out = self.s.projects()["p"], self.d / "out"
        out.mkdir()
        out.chmod(0o755)
        for x in ("q", "lib/q"):
            r = self.c.run(self.s, p, f"mkdir -p {x}/r/s && ln -s {out} {x}/r/out && chmod 000 {x}/r {x}", self.wt, 9)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(self.c.box(self.wt).exists())
        self.assertEqual(self.c.install(self.s, p, self.wt).returncode, 0)
        self.assertEqual(list((self.c.own(self.wt) / "lib").iterdir()), [])
        self.assertEqual(out.stat().st_mode & 0o777, 0o755)  # a link in the folder is not followed

    def test_what_is_left_and_cannot_be_removed_stops_the_step(self):
        self.verify()
        self.c.box(self.wt).mkdir()

        def remove(path):
            raise OSError(13, "Permission denied")

        self.c.remove = remove
        self.assertIn("could not remove what an earlier container left", self.verify()["why"])
        self.assertTrue(self.r["infra"])
        with self.assertRaisesRegex(self.c.Stopped, "could not empty the folders"):
            self.c.install(
                self.s, {**self.s.projects()["p"], "container": {"image": "x", "own": ["a"], "setup": "b"}}, self.wt
            )

    def test_only_you_can_read_the_copy(self):
        self.assertTrue(self.verify(proof="test $(ls -ld . | cut -c1-10) = drwx------")["ok"], self.r)

    def test_a_container_that_somebody_kills_is_tried_again(self):
        self.verify()
        p = self.s.projects()["p"]
        for code in (0, 3):
            self.flag("killed")
            self.assertEqual(self.c.run(self.s, p, f"exit {code}", self.wt, 9).returncode, code)
        n = len(self.calls())
        self.assertEqual(self.c.run(self.s, p, "exit 137", self.wt, 9).returncode, 137)  # its own doing
        self.assertEqual(len(self.calls()), n + 2)
        self.flag("no-memory")
        r = self.c.run(self.s, p, "true", self.wt, 9)
        self.assertEqual(r.returncode, 137)
        self.assertIn("the container ran out of memory", r.stderr)

    def test_a_kill_does_not_show_that_the_proof_tests_the_change(self):
        self.settings()
        self.make(
            "x", proof='grep -q new app/a.txt || test -e "$BIN/once" || touch "$BIN/killed" "$BIN/once"', area=["app"]
        )
        self.commit("x", "app/a.txt", "new\n")
        self.commit("x", "app/a.test.txt", "new\n")
        r = self.verify()
        self.assertFalse(r["ok"])
        self.assertIn("passes without", r["why"])

    def test_a_container_that_does_not_start_in_time(self):
        self.verify()
        self.flag("slow")
        with self.assertRaisesRegex(self.c.Stopped, "did not run to its end"):
            self.c.run(self.s, self.s.projects()["p"], "true", self.wt, 1)

    def test_a_docker_whose_containers_cannot_write_here(self):
        self.flag("not-mine")
        r = self.verify()
        self.assertEqual((r["ok"], r["infra"], self.calls()), (False, True, []))
        self.assertIn("a container cannot write into the folders that it gets here: cannot create swarm-try", r["why"])

    def test_a_change_that_no_proof_would_see(self):
        r = self.verify(container={"image": "app:dev", "own": ["app/lib", "ap"]}, path="app/lib/a.txt")
        self.assertEqual((r["ok"], r["infra"]), (False, False))
        self.assertIn("a folder that the container keeps for itself: app/lib/a.txt", r["why"])
        self.assertEqual(self.c.hidden({"container": None}, ["a"]), [])
        self.assertEqual(
            self.c.hidden({"container": {"image": "x", "own": ["ap"]}}, ["app/a", "ap/a", "ap"]), ["ap/a", "ap"]
        )
        self.land("lib/a.txt")
        p = self.settings(container={"image": "app:dev", "own": ["lib"]})
        why, waits = self.c.not_ready(self.s, p)
        self.assertEqual(waits, "container")
        self.assertIn("files that git tracks, such as lib/a.txt", why)

    def test_nothing_is_kept_when_the_item_is_over(self):
        self.verify(container={"image": "app:dev", "own": ["node_modules"]})
        own = self.c.own(self.wt)
        self.assertTrue(own.exists())
        (own / "node_modules/go/pkg").mkdir(parents=True)
        (own / "node_modules/go/pkg/a").write_text("")
        for x in ("node_modules/go/pkg", "node_modules/go"):  # as Go does with its packages
            (own / x).chmod(0o500)
        self.s.sh(["git", "worktree", "remove", "--force", str(self.wt)], cwd=self.repo)  # as the merge step does
        e = {**self.st["items"]["p/x"], "state": "set aside", "cards": []}
        p = self.settings(container=None)
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertFalse(own.exists())

    def test_a_container_is_ended_also_if_the_setting_is_gone(self):
        self.verify()
        e = {**self.st["items"]["p/x"], "state": "set aside", "cards": []}
        self.c.box(self.wt).mkdir()  # a step was killed
        self.flag("left")
        self.flag("stuck")
        p = self.settings(container=None)
        with self.assertRaisesRegex(self.c.Stopped, "could not end a container"):
            self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertFalse(self.wt.exists())  # all else is cleaned
        self.assertTrue(self.c.box(self.wt).exists())
        self.flag("stuck", False)
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertIn(["rm", "-f", "-v", "abc"], self.calls("rm"))
        self.assertFalse(self.c.box(self.wt).exists())

    def test_what_is_left_of_the_copy_for_small_faults(self):
        self.verify()
        for left in (self.c.own, self.c.box):
            f = left(self.wt.with_name("swarm-x.faults"))
            f.mkdir()
            self.s.steps.faults.drop(self.s, self.s.projects()["p"], self.wt)
            self.assertFalse(f.exists())

    def test_a_container_with_a_fault_in_it_that_cannot_be_ended_stops_the_step(self):
        self.verify()
        self.c.box(self.wt.with_name("swarm-x.faults")).mkdir()
        self.flag("left")
        self.flag("stuck")
        n = len(self.calls("ps"))
        self.assertIn("could not end a container", self.verify()["why"])
        self.assertEqual((self.r["infra"], len(self.calls("ps"))), (True, n + 1))

    def test_the_copy_for_small_faults_counts_what_the_container_keeps(self):
        self.verify()
        p, f = self.settings(container={"image": "app:dev", "own": ["lib"]}), self.s.steps.faults
        (self.c.own(self.wt) / "lib").mkdir(parents=True)
        (self.c.own(self.wt) / "lib/large").write_bytes(b"x" * 2**21)
        real = f.shutil.disk_usage
        self.addCleanup(setattr, f.shutil, "disk_usage", real)
        f.shutil.disk_usage = lambda _: real("/")._replace(free=2**20)
        with self.assertRaisesRegex(RuntimeError, "too little free disk space"):
            f.copy(self.s, p, self.wt, "HEAD", lambda: 99)

    def test_the_cards_say_where_the_commands_run(self):
        p = self.settings(container={"image": "app:dev", "own": ["lib"]})
        self.make("x")
        it = self.s.items("p")["x"]
        plan = lambda q: self.s.intake.plan_text(q, "p", self.s.home("p"), [])  # noqa: E731
        texts = lambda q: (  # noqa: E731
            self.s.build_body(q, "p", "x", it, self.d, ""),
            self.s.check_card(q, "p", it, "abc", self.d),
            plan(q),
        )
        for t in texts(p):
            self.assertIn("run in the Docker image app:dev, on Linux", t)
            self.assertIn("There is no network, no Docker", t)
            self.assertIn("lib: the container has its own", t)
        for q in ({**p, "container": None}, {**p, "container": True}):
            for t in texts(q):
                self.assertNotIn("Docker", t)
        repos = {"a": {"repo": "/a"}, "b": {"repo": "/b", "container": {"image": "b:1", "network": True}}}
        self.assertIn("checks of b run in the Docker image b:1", plan({**p, "container": None, "repos": repos}))
        self.assertIn("There is a network", plan({**p, "container": None, "repos": repos}))

    def test_the_cards_name_the_push_gate_only_if_it_runs_there(self):
        self.make("x")
        it = self.s.items("p")["x"]
        for gate, named in ((True, True), (False, False)):
            p = self.settings(container={"image": "app:dev", "gate": gate})
            for t in (self.s.build_body(p, "p", "x", it, self.d, ""), self.s.check_card(p, "p", it, "abc", self.d)):
                self.assertEqual("push gate" in t, named, t)
        self.assertEqual(self.c.for_card(p), self.c.for_card(self.settings(container="app:dev")))

    def test_an_exam_runs_outside_and_its_cards_do_not_name_one(self):
        self.settings()
        self.assertIsNone(self.s.exam.settings(self.s, {"project": "p"})["container"])

    def test_a_copy_that_cannot_be_removed_does_not_change_the_result(self):
        self.verify()
        real, seen = self.c.remove, []

        def remove(path):
            if (path / "old").exists() and not seen:  # after the first command
                seen.append(path)
                raise OSError(39, "Directory not empty")
            real(path)

        self.c.remove = remove
        self.assertEqual(self.c.run(self.s, self.settings(), "touch old; exit 3", self.wt, 9).returncode, 3)
        self.assertEqual(self.c.run(self.s, self.settings(), "test ! -e old -a ! -s .git", self.wt, 9).returncode, 0)

    def waits_quietly(self):
        """No step starts while what it needs is not there."""
        real, started = self.s.spawn, []
        self.s.spawn = lambda *a: started.append(a) or real(*a)
        self.tick()
        self.s.spawn = real
        self.assertEqual(started, [])

    def publish(self):
        self.s.do_publish("p", "x")
        return self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})

    def test_finished_work_stays_finished(self):
        """A container that could not do its work at the end costs no new builder."""
        self.verify(auto=True)
        self.st["items"]["p/x"].update(state="publishing", pid=0, attempt=1, sha=self.r["sha"])
        self.flag("no-sh")
        self.publish()
        said = self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["attempt"], e["recheck"]), ("parked", 1, True))
        self.assertIn("I could not test x: the container did not run", " ".join(said))
        e.update(state="publishing")
        self.assertNotIn("I could not test x", " ".join(self.tick()))  # once is enough
        self.flag("no-sh", False)
        self.s.do_verify("p", "x")
        e.update(state="verifying")
        self.tick()
        self.assertFalse(self.st["seen"].get("p-untested"))

    def test_an_image_that_is_missing_holds_the_project_and_not_the_item(self):
        self.flag("no-image")
        self.verify(auto=True)
        self.st["items"]["p/x"].update(state="verifying", pid=0, attempt=1)
        said = [" ".join(self.tick()) for _ in range(3)]
        e = self.st["items"]["p/x"]
        why = "the Docker image app:dev is not on this computer. Build it or pull it"
        self.assertEqual(
            (e["state"], e["waits"], e["why"], e["attempt"]), ("verifying", "container", f"waiting: {why}", 1)
        )
        self.assertEqual([x.count(why) for x in said], [1, 0, 0])
        self.assertIn("nothing new starts there", said[0])
        self.waits_quietly()
        self.assertIn(("container", why), self.s.holds(self.st, "p", self.s.projects()["p"], {}, 0))
        self.flag("no-image", False)
        self.tick()
        self.tick()
        self.assertEqual(
            (e["state"], e["attempt"], self.s.holds(self.st, "p", self.s.projects()["p"], {}, 0)), ("checking", 1, [])
        )

    def test_a_proof_that_stops_docker_does_not_run_for_ever(self):
        self.verify(proof='test -e "$BIN/fine" || touch "$BIN/dies"', auto=True)
        e = self.st["items"]["p/x"]
        e.update(state="verifying", pid=0, attempt=1)
        said = ""
        for _ in range(12):
            said += " ".join(self.tick())
            if (self.bin / "off").exists():
                self.flag("off", False)
        self.assertEqual((e["state"], e["attempt"], e["recheck"], "cut" in e), ("parked", 1, True, False))
        self.assertIn("Docker went off three times while x was tested", said)
        self.assertEqual(len(self.calls()), 3)
        e.update(state="verifying", cut=2)
        self.flag("fine")
        self.s.do_verify("p", "x")
        self.tick()
        self.assertNotIn("cut", e)

    def test_a_check_is_not_left_out_after_docker_went_off(self):
        """The merge was done by the first try, so the second one finds nothing new on main."""
        self.verify(auto=True, checks=["test ! -e other.txt"])
        self.land()
        self.flag("dies")
        self.assertEqual(self.publish()["waits"], "docker")
        self.flag("off", False)
        out = self.publish()
        self.assertFalse(out["ok"])
        self.assertIn("after merging main, a project check failed", out["why"])

    def test_what_a_killed_publish_left_is_ended(self):
        self.verify()
        self.flag("left")
        self.publish()
        self.assertIn(["rm", "-f", "-v", "abc"], self.calls("rm"))

    def test_publish_runs_the_checks_inside_after_a_merge(self):
        self.verify(auto=True, checks=[INSIDE])
        self.land()
        self.assertTrue(self.publish()["ok"])
        self.assertEqual(len(self.calls()), 4)

    def test_a_check_that_failed_runs_again_inside(self):
        once = INSIDE + ' && { test -e "$BIN/up" || { touch "$BIN/up"; exit 1; }; }'
        r = self.verify(checks=[once])
        self.assertTrue(r["ok"], r)
        self.assertIn("failed once and then passed", " ".join(r["hints"]))
        r = self.verify(checks=["test -z yes"])
        self.assertIn("fails on main too", r["why"])
        self.assertEqual(len(self.calls()), 3 + 4)

    def land(self, path="other.txt", text="{}\n"):
        self.s.git(self.repo, "checkout", "-q", "main")
        (self.repo / path).parent.mkdir(exist_ok=True)
        (self.repo / path).write_text(text)
        for cmd in (["add", "."], ["commit", "-qm", "of somebody else"], ["push", "-q", "origin", "main"]):
            self.assertEqual(self.s.git(self.repo, *cmd).returncode, 0)

    def test_a_set_up_that_docker_broke_off_is_made_good_later(self):
        """The merge is done by then, and the packages are still those from before it."""
        box = {"image": "app:dev", "own": ["lib"], "setup": "cp other.txt lib/ || true"}
        self.verify(proof=f"{INSIDE} && test ! -e other.txt -o -e lib/other.txt", container=box)
        self.land()
        self.flag("dies")
        self.assertEqual(self.publish()["waits"], "docker")
        self.flag("off", False)
        self.assertTrue(self.publish()["ok"])

    def test_publish_runs_inside_and_sets_up_again_after_a_merge(self):
        box = {"image": "app:dev", "own": ["lib"], "setup": INSIDE}
        self.verify(container=box)
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls()), 3)  # set-up and proof, and the proof again
        self.land()
        self.s.do_publish("p", "x")
        self.assertEqual(len(self.calls()), 5)
        self.settings(container={**box, "setup": "echo ghp_" + "a1B2" * 9 + "; exit 4"})
        out = self.publish()
        self.assertEqual(out["tail"].strip(), "[hidden]")
        self.assertEqual((out["ok"], out["infra"], out["keep"], len(self.calls())), (False, True, True, 6))
        self.assertIn("the container's setup failed after merging main (exit 4)", out["why"])
        self.flag("off")
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertEqual((out["ok"], out["waits"]), (False, "docker"))
        self.flag("off", False)
        self.flag("no-image")
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertEqual((out["ok"], out["infra"], len(self.calls())), (False, True, 6))

    def test_small_faults_run_inside_at_the_path_of_the_bots_folder(self):
        code = "def f(n):\n    return n > 9\n"
        test = "import sys\nsys.path.insert(0, 'app')\nimport a\nassert a.f(10) and not a.f(9)\n"
        box = {"image": "app:dev", "own": ["node_modules"], "setup": "touch node_modules/lib"}
        self.settings(container=box, faults=5, risky=["app"])
        self.make("x", proof=f"{INSIDE} && test -f node_modules/lib && python3 -B app/test_a.py", area=["app"])
        self.commit("x", "app/a.py", code)
        self.commit("x", "app/test_a.py", test)
        wt, _ = self.s.worktree(self.s.projects()["p"], "x")
        (wt / "node_modules").mkdir()  # those for the bots. There is no space for a copy of them, and none is made
        with open(wt / "node_modules/large", "w") as f:
            f.write("x" * 2**20)
        look, sizes = self.s.steps.faults.look_through, []
        self.s.steps.faults.look_through = lambda *a: sizes.append(look(*a)) or sizes[-1]
        r = self.verify(container=box)
        self.assertEqual([x[0] < 2**20 for x in sizes], [True, True])  # the folder, and what the container keeps
        self.assertEqual(
            {k: r["faults"][k] for k in ("tried", "noticed", "why")}, {"tried": 1, "noticed": 1, "why": ""}
        )
        wt = str(self.wt)
        there = [a for a in self.calls() if f"type=bind,source={wt}.faults.box,target={wt}" in a]
        self.assertEqual(len(there), 3)  # as it is, with the fault, and as it is again
        for a in there:
            self.assertIn(f"type=bind,source={wt}.faults/.git,target={wt}/.git,readonly", a)
            self.assertIn(f"type=bind,source={wt}.faults.own/node_modules,target={wt}/node_modules", a)
        self.assertEqual([x.name for x in self.wt.parent.glob("*.*")], ["swarm-x.own"])

    def test_it_is_sealed(self):
        before = self.s.seal()
        (self.s.ROOT / "container.py").parent.mkdir(exist_ok=True)
        (self.s.ROOT / "container.py").write_text("changed")
        self.assertNotEqual(self.s.seal(), before)


class Merge(Fake, without_tests(test_swarm.Auto)):
    """Something else landed at the same moment, so the two are tested together."""

    def land_together(self, setup="true", flag=""):
        self.fake()
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(
            self.s.home("p") / "harness.json", {**h, "container": {"image": "app:dev", "own": ["lib"], "setup": setup}}
        )
        self.st["seal"], self.race = self.s.seal(), True
        self.issue(5)
        self.tick()
        self.plan({"gh-5": {"items": ["x"]}}, x={"proof": f"{INSIDE} && test ! -f app/zzz.txt", "issue": "5"})
        self.finish(0)
        self.build()
        land = self.land

        def then(path):
            land(path)
            if flag:
                self.flag(flag)

        self.land = then
        self.finish(self.last(), text="VERDICT: PASS")
        said = []
        for _ in range(8):
            said += self.tick()
        self.assertEqual(self.st["items"]["p/x"]["state"], "merged")
        return " ".join(said), "p/main-broken-x" in self.st["triggers"]

    def test_the_two_together_run_inside(self):
        said, broken = self.land_together()
        self.assertTrue(broken)
        self.assertNotIn("could not test the two together", said)

    def test_what_was_left_is_ended_first(self):
        self.land_together(flag="left")
        self.assertIn(["rm", "-f", "-v", "abc"], self.calls("rm"))

    def test_a_setup_that_fails_does_not_blame_main(self):
        said, broken = self.land_together(setup="test ! -f app/zzz.txt")
        self.assertFalse(broken)
        self.assertIn("could not test the two together: the container's setup failed.", said)

    def test_docker_that_is_off_does_not_blame_main(self):
        said, broken = self.land_together(flag="off")
        self.assertFalse(broken)
        self.assertIn("could not test the two together: Docker is not running.", said)

    def test_docker_that_stops_in_the_middle_does_not_blame_main(self):
        said, broken = self.land_together(flag="dies")
        self.assertFalse(broken)
        self.assertIn("could not test the two together: Docker is not running.", said)


if __name__ == "__main__":
    unittest.main()
