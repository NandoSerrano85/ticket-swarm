"""A project's own commands in a container. Run: python3 -B tests/test_container.py

Docker is fake here. It runs the command in the folder that would be mounted, and writes down what it was asked for."""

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
if has("off"):
    sys.exit("failed to connect to the docker API at unix:///x.sock; check if the daemon is running")
if a[0] == "image":
    sys.exit(has("no-image"))
if a[0] == "ps":
    print("abc" if has("left") else "")
if a[0] == "run":
    mounts = [dict(x.partition("=")[::2] for x in m.split(",")) for k, m in zip(a, a[1:]) if k == "--mount"]
    at = a[a.index("--workdir") + 1]
    where = next(m["source"] for m in mounts if m["target"] == at)
    env = {"PATH": os.environ["PATH"], "INSIDE": "yes", "AT": at}
    sys.exit(subprocess.run(["sh", *a[-2:]], cwd=where, env=env).returncode)
"""
INSIDE = 'test "$INSIDE" = yes'
OUTSIDE = 'test -z "$INSIDE"'


class Setting(without_tests(test_swarm.Base)):
    def test_what_is_wrong_is_named(self):
        c = self.s.steps.container
        for v in (None, False, ""):
            self.assertEqual((c.setting({"container": v}), c.wrong({"container": v})), ({}, ""))
        self.assertEqual((c.setting({}), c.wrong({})), ({}, ""))
        for v in (
            "node:22",
            "ghcr.io/me/app@sha256:ab",
            {"image": "x", "setup": "s", "own": ["a", "web/b"], "network": True},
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
            ({"image": "x", "own": "node_modules"}, "unknown"),
            ({"image": "x", "own": [1]}, "inside"),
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

    def flag(self, name, on=True):
        (self.bin / name).write_text("") if on else (self.bin / name).unlink()

    def calls(self, kind="run"):
        f = self.bin / "calls"
        got = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        return [x for x in got if x[0] == kind]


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
                f"type=bind,source={wt},target={wt}",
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
        ):
            self.assertEqual([b for x, b in zip(a, a[1:]) if x == k], [v], k)
        self.assertIn("--rm", a)
        self.assertIn("--init", a)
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
            self.assertEqual((r["ok"], r["infra"], r["waits"]), (False, True, ""))
            self.assertIn("container", r["why"])
            self.assertEqual(self.c.run(self.s, {"container": v}, "touch ../ran", self.wt, 9).returncode, 125)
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
        self.flag("off", False)
        self.tick()
        self.tick()
        self.assertEqual((self.st["items"]["p/x"]["state"], self.st["items"]["p/x"]["attempt"]), ("publishing", 1))

    def test_docker_that_stops_in_the_middle(self):
        real = self.c.run

        def run(*a, **k):
            self.flag("off")
            return real(*a, **k)

        self.c.run = run
        self.assertEqual(self.verify()["waits"], "docker")

    def test_an_image_that_is_missing_blames_nobody(self):
        self.flag("no-image")
        r = self.verify()
        self.assertEqual((r["ok"], r["waits"], r["infra"]), (False, "", True))
        self.assertIn("the Docker image app:dev is not on this computer", r["why"])
        self.assertEqual(self.calls(), [])

    def test_setup_and_folders_of_its_own(self):
        """A Mac and a container need other packages, so the container keeps its own."""
        box = {"image": "app:dev", "own": ["node_modules", "app/lib"], "setup": INSIDE + " && echo up > made"}
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("made\n")
        r = self.verify(proof="test -f made", container=box)
        self.assertTrue(r["ok"], r)
        setup, proof = self.calls()
        self.assertNotIn("--network", setup)
        self.assertIn("--network", proof)
        wt = str(self.wt)
        for a in (setup, proof):
            for x in box["own"]:
                self.assertIn(f"type=bind,source={wt}.own/{x},target={wt}/{x}", a)
                self.assertTrue((self.wt / x).is_dir() and (Path(wt + ".own") / x).is_dir())
        self.verify(container={**box, "network": True})
        self.assertNotIn("--network", self.calls()[-1])

    def test_a_setup_that_fails(self):
        box = {"image": "app:dev", "setup": "echo no such package; exit 4"}
        r = self.verify(container=box)
        self.assertEqual((r["ok"], r["infra"]), (False, True))  # the change touched no list of packages
        self.assertIn("the container's setup failed (exit 4)", r["why"])
        self.assertIn("no such package", r["tail"])
        self.commit("x", "app/package.json", "{}\n")
        self.assertEqual((self.verify(container=box)["ok"], self.r["infra"]), (False, False))

    def test_a_folder_of_its_own_never_leads_out(self):
        self.verify()
        out = self.d / "out"
        out.mkdir()
        os.symlink(out, self.wt / "lib")
        p = self.settings(container={"image": "app:dev", "own": ["lib/x"]})
        r = self.c.run(self.s, p, "true", self.wt, 9)
        self.assertEqual((r.returncode, r.stderr, list(out.iterdir())), (125, "lib/x leads out of the checkout", []))

    def test_a_folder_that_docker_could_misread(self):
        p, wt = self.settings(), self.d / "a,b"
        self.s.git(self.repo, "worktree", "add", "-q", "--detach", str(wt))
        r = self.c.run(self.s, p, "true", wt, 9)
        self.assertEqual((r.returncode, self.calls()), (125, []))
        self.assertIn("comma", r.stderr)
        self.assertEqual(self.c.run(self.s, p, "true", self.d, 9).stderr, "this folder is not a worktree")

    def test_a_command_that_runs_too_long_is_ended_inside_too(self):
        """Ending Docker's client does not end the container."""
        self.verify()
        r = self.c.run(self.s, self.settings(), "sleep 30", self.wt, 1)
        name = self.calls()[-1][self.calls()[-1].index("--name") + 1]
        self.assertEqual((r.returncode, self.calls("rm")), (124, [["rm", "-f", name]]))

    def test_what_a_killed_step_left_is_ended(self):
        self.verify()
        (self.bin / "calls").unlink()
        self.assertEqual(self.s.git(self.repo, "worktree", "add", "-q", "--detach", f"{self.wt}.faults").returncode, 0)
        self.flag("left")
        self.verify()
        self.assertEqual(self.calls("rm"), [["rm", "-f", "abc"]] * 2)
        for folder, a in zip((f"{self.wt}.faults", self.wt), self.calls("ps")):
            self.assertIn(f"label=ticketswarm={folder}", a)

    def test_nothing_is_kept_when_the_item_is_over(self):
        self.verify(container={"image": "app:dev", "own": ["node_modules"]})
        own = self.c.own(self.wt)
        self.assertTrue(own.exists())
        self.s.sh(["git", "worktree", "remove", "--force", str(self.wt)], cwd=self.repo)  # as the merge step does
        e = {**self.st["items"]["p/x"], "state": "set aside", "cards": []}
        p = self.settings(container=None)
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertFalse(own.exists())

    def test_publish_runs_inside_and_sets_up_again_for_new_packages(self):
        box = {"image": "app:dev", "setup": INSIDE}
        self.verify(container=box)
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls()), 3)  # set-up and proof, and the proof again
        self.s.git(self.repo, "checkout", "-q", "main")
        (self.repo / "package.json").write_text("{}\n")
        for cmd in (["add", "."], ["commit", "-qm", "x"], ["push", "-q", "origin", "main"]):
            self.assertEqual(self.s.git(self.repo, *cmd).returncode, 0)
        self.s.do_publish("p", "x")
        self.assertEqual(len(self.calls()), 5)
        self.flag("off")
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertEqual((out["ok"], out["waits"]), (False, "docker"))
        self.flag("off", False)
        self.flag("no-image")
        self.s.do_publish("p", "x")
        out = self.s.load(self.s.ROOT / "jobs/p-x-publish.json", {})
        self.assertEqual((out["ok"], out["infra"], len(self.calls())), (False, True, 5))

    def test_small_faults_run_inside_at_the_path_of_the_bots_folder(self):
        code = "def f(n):\n    return n > 9\n"
        test = "import sys\nsys.path.insert(0, 'app')\nimport a\nassert a.f(10) and not a.f(9)\n"
        self.s.steps.faults.SPARE = 0
        box = {"image": "app:dev", "own": ["node_modules"], "setup": "touch $PWD.own/node_modules/lib"}
        self.settings(container=box, faults=5, risky=["app"])
        self.make("x", proof=f"{INSIDE} && test -f $PWD.own/node_modules/lib && python3 -B app/test_a.py", area=["app"])
        self.commit("x", "app/a.py", code)
        self.commit("x", "app/test_a.py", test)
        r = self.verify(container=box)
        self.assertEqual(
            {k: r["faults"][k] for k in ("tried", "noticed", "why")}, {"tried": 1, "noticed": 1, "why": ""}
        )
        wt = str(self.wt)
        there = [a for a in self.calls() if f"type=bind,source={wt}.faults,target={wt}" in a]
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
        self.s.save(self.s.home("p") / "harness.json", {**h, "container": {"image": "app:dev", "setup": setup}})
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

    def test_a_setup_that_fails_does_not_blame_main(self):
        said, broken = self.land_together(setup="test ! -f app/zzz.txt")
        self.assertFalse(broken)
        self.assertIn("could not test the two together: the container's setup failed.", said)

    def test_docker_that_is_off_does_not_blame_main(self):
        said, broken = self.land_together(flag="off")
        self.assertFalse(broken)
        self.assertIn("could not test the two together: Docker is not running.", said)


if __name__ == "__main__":
    unittest.main()
