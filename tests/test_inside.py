"""Bots that work in a container. Run: python3 -B tests/test_inside.py

Docker is fake, as in test_container.py, and so is the bot: `bot` runs a command with the git folder that a bot would see."""

import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm  # noqa: E402
from test_container import FAKE, Fake  # noqa: E402
from test_review import without_tests  # noqa: E402

READS = r"""
if a[0] == "run" and "target=/out" in " ".join(a):  # a builder's commits are read
    out = next(x for x in a if x.endswith("target=/out")).split("source=")[1].split(",")[0]
    wt = a[a.index("--label") + 1].split("=", 1)[1]
    env = {"PATH": os.environ["PATH"], "GIT_DIR": wt + ".bot/git", "GIT_WORK_TREE": wt}
    code = subprocess.run(["sh", "-c", a[-1].replace("/out", out)], cwd=wt, env=env).returncode
    if has("spoils"):
        code = code or subprocess.run(["sh", "-c", open(os.path.join(home, "spoils")).read()], cwd=out).returncode
    with open(os.path.join(home, a[a.index("--name") + 1]), "w") as f:
        f.write(f"exited {code} false")
    sys.exit(code)
if a[0] == "run":
"""
ON = {"image": "app:dev", "bots": True}


class Inside(Fake, without_tests(test_swarm.Base)):
    def setUp(self):
        super().setUp()
        self.fake()
        (self.bin / "docker").write_text((FAKE % sys.executable).replace('\nif a[0] == "run":\n', READS, 1))
        self.i, self.where = self.s.inside, []
        self.s.ROOT.mkdir(parents=True, exist_ok=True)
        for f in Path(test_swarm.SRC).parent.glob("*.py"):  # an installed swarm has them there, and Hermes calls one
            shutil.copy(f, self.s.ROOT)
        make = self.s.make_card

        def note(p, title, body, who, wd, key, runtime="60m"):
            self.where.append((who, str(wd)))
            return make(p, title, body, who, wd, key, runtime)

        self.s.make_card = note
        for b in ("builder", "senior", "checker", "swarm-reviewer"):
            self.profile(b)
        self.wt = self.repo / ".worktrees/swarm-x"
        self.box = self.wt.with_name("swarm-x.bot")
        for x in ("HERMES_KANBAN_WORKSPACE", "HERMES_KANBAN_TASK"):
            self.addCleanup(os.environ.pop, x, None)

    def profile(self, b, more=""):
        d = self.d / "profiles" / b
        d.mkdir(parents=True, exist_ok=True)
        (d / "SOUL.md").write_text(f"# {b}\n")
        (d / "config.yaml").write_text(
            f'model:\n  default: m-{b}\n{more}terminal:\n  backend: local\n  cwd: "."\nskills:\n  auto_load: []\n'
            "platform_toolsets:\n  cli: [file, terminal, web, browser, skills, vision, todo]\n"
        )
        (d / ".env").write_text("SOME_API_KEY=k\n")
        return d

    def project(self, **k):
        h = self.s.load(self.s.home("p") / "harness.json", {})
        self.s.save(self.s.home("p") / "harness.json", {**h, "container": ON, **k})
        (self.s.home("p") / "rules.md").write_text("be kind\n")
        self.st["seal"] = self.s.seal()
        return self.s.projects()["p"]

    def begin(self, item=None, **k):
        """The item up to the point where its builder starts."""
        p = self.project(**k)
        self.item("x", **{"proof": "test -f app/x/new.txt", "refactor": True, "size": "M", **(item or {})})
        for _ in range(3):
            if self.state("x") != "building":
                self.tick()
        self.assertEqual(self.state("x"), "building", self.st["items"]["p/x"])
        return p

    def bot(self, cmd):
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.d),
            "GIT_DIR": f"{self.box}/git",
            "GIT_WORK_TREE": str(self.wt),
        }
        r = subprocess.run(["sh", "-c", cmd], cwd=self.wt, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def build(self, path="app/x/new.txt", more=":"):
        self.bot(f"mkdir -p $(dirname {path}) && echo n > {path} && git add -A && git commit -qm x && {more}")

    def head(self):
        return self.s.git(self.wt, "rev-parse", "HEAD").stdout.strip()

    def seat(self, bot):
        """The next bot's place, as `bot_card` makes it."""
        p = self.s.projects()["p"]
        return self.i.clear(self.s, p, self.wt), self.i.seat(self.s, p, bot, self.wt, [])

    def desk(self):
        return next(self.box.glob("*.json")).with_suffix("")

    def spec(self):
        return json.loads(self.desk().with_suffix(".json").read_text())

    def take(self):
        return self.i.take(self.s, self.s.projects()["p"], self.wt)


class Work(Inside):
    def test_it_is_off_unless_a_project_asks(self):
        for c in (None, "app:dev", {"image": "app:dev"}, {"image": "app:dev", "bots": False}):
            self.assertFalse(self.i.on({"container": c}))
        self.assertIn("unknown", self.c.wrong({"container": {"image": "x", "bots": "yes"}}))
        for c in (
            {"image": "x", "bots": True, "own": "a"},
            {"image": "x", "bots": "yes"},
            {"image": "x", "bot": True},
            5,
        ):
            self.assertTrue(self.i.on({"container": c}), c)  # a mistake holds the bots, and never lets them out
            self.assertTrue(self.c.wrong({"container": c}))
        self.assertFalse(self.i.on({"container": {"image": "x", "memory": "4"}}))
        self.project(container=None)
        self.item("x")
        self.tick()
        self.assertEqual(self.where, [("builder", str(self.wt))])
        self.assertFalse(self.box.exists() or (self.bin / "calls").exists())
        self.assertNotIn("container", self.cards[0][1])
        self.assertEqual(sorted(x.name for x in (self.d / "profiles").iterdir() if "docker" in x.name), [])

    def test_from_the_builder_to_the_pull_request(self):
        self.begin()
        self.assertEqual(self.where, [("builder-docker", str(self.desk()))])
        self.assertIn("You work in a container with the Docker image app:dev", self.cards[0][1])
        before = self.head()
        self.build()
        self.assertEqual(self.head(), before)  # nothing has reached the real repo yet
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual(self.state("x"), "checking", self.st["items"]["p/x"])
        self.assertEqual(self.where[1], ("checker-docker", str(self.desk())))
        after = self.head()
        self.assertNotEqual(after, before)
        self.build("app/x/evil.txt")  # a checker commits nothing
        (self.wt / "app/x/evil.txt").unlink()
        self.finish(1, text="VERDICT: PASS")
        self.tick()
        self.tick()
        self.assertEqual((self.state("x"), self.head()), ("pr", after))

    def test_the_reviewer_works_inside_too(self):
        (self.d / "profiles/swarm-reviewer/.ticket-swarm").write_text("")
        self.begin(code_review=True)
        (self.s.home("p") / "intake").mkdir(exist_ok=True)
        (self.s.home("p") / "intake/k.md").write_text("please")
        self.st["items"]["p/x"]["from"] = "k"
        self.build()
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual(self.where[1], ("swarm-reviewer-docker", str(self.desk())))
        self.assertIn(f"{self.s.home('p')}/intake/k.md", " ".join(self.spec()["args"]))

    def test_a_change_with_screens_is_checked_outside(self):
        self.begin()
        self.build()
        self.finish(0)
        self.tick()
        e = self.st["items"]["p/x"]
        f = self.s.ROOT / "jobs/p-x-verify.json"
        self.s.save(f, {**self.s.load(f, {}), "ui": "3 screens opened"})
        self.tick()
        self.assertEqual((e["state"], self.where[1]), ("checking", ("checker", str(self.wt))))

    def test_what_the_container_sees(self):
        self.begin(container={**ON, "own": ["node_modules"], "memory": "2g"})
        args = self.spec()["args"]
        wt, git = str(self.wt), os.path.realpath(self.repo) + "/.git"
        card, rules = f"{self.s.ROOT}/jobs/swarm-p-x-1-build-1.md", f"{self.s.home('p')}/rules.md"
        self.assertEqual(
            [m for k, m in zip(args, args[1:]) if k == "--mount"],
            [
                f"type=bind,source={wt}.bot/git,target={wt}.bot/git",
                f"type=bind,source={git}/objects,target={git}/objects,readonly",
                f"type=bind,source={wt},target={wt}",
                f"type=bind,source={wt}.bot/git-file,target={wt}/.git,readonly",
                f"type=bind,source={wt}.own/node_modules,target={wt}/node_modules",
                f"type=bind,source={wt},target=/workspace",
                f"type=bind,source={wt}.bot/git-file,target=/workspace/.git,readonly",
                f"type=bind,source={wt}.own/node_modules,target=/workspace/node_modules",
                f"type=bind,source={card},target={card},readonly",
                f"type=bind,source={rules},target={rules},readonly",
            ],
        )
        said = " ".join(args)
        for x in (
            "--cap-drop ALL",
            "no-new-privileges",
            "--network none",
            "--memory 2g",
            "--pull never",
            "--env=HTTP_PROXY=",
        ):
            self.assertIn(x, said)
        self.assertEqual(args[-5:], ["--workdir", "/workspace", "--entrypoint", "sleep", "app:dev"])
        self.assertEqual((self.box / "git-file").read_text(), f"gitdir: {wt}.bot/git\n")
        self.assertEqual(self.box.stat().st_mode & 0o777, 0o700)
        self.assertIn("It has no network, and there is no web search", self.cards[0][1])

    def test_a_network_if_the_project_allows_one(self):
        self.begin(container={**ON, "network": True})
        box = self.spec()
        self.assertNotIn("none", box["args"])
        self.assertTrue(box["network"])
        self.assertIn("It has a network.", self.cards[0][1])

    def test_a_folder_of_its_own_never_leads_out(self):
        p = self.begin()
        (self.wt / "node_modules").symlink_to(self.d)
        with self.assertRaisesRegex(self.c.Stopped, "leads out"):
            self.i.seat(self.s, {**p, "container": {**ON, "own": ["node_modules/a"]}}, "checker", self.wt, [])
        self.assertFalse((self.d / "a").exists())

    def test_the_browser_check_is_not_offered(self):
        p = {**self.project(), "frontend": {"start": "npm start", "paths": ["app"]}}
        say = lambda q, at: self.s.frontend.for_builder(self.s, q, "p", "x", {"area": ["app"]}, at)  # noqa: E731
        self.assertIn("Design brief", say(p, self.repo))
        self.assertNotIn("swarm.py ui", say(p, self.repo))
        self.assertIn("swarm.py ui", say({**p, "container": None}, self.repo))
        self.assertIn("swarm.py ui", say(p, self.d / "exam-work/x/repo"))  # an exam's bots work outside

    def test_what_is_installed_for_the_proofs_is_there_for_the_builder(self):
        box = {**ON, "own": ["lib"], "setup": "touch lib/pkg"}
        self.begin(container=box)
        self.assertTrue((self.wt.with_name("swarm-x.own") / "lib/pkg").exists())
        self.assertIn("bash -c", self.calls()[1][-1])

    def test_a_setup_that_fails_starts_no_bot(self):
        self.project(container={**ON, "own": ["lib"], "setup": "echo no such package; exit 3"})
        self.item("x")
        self.tick()
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e.get("attempt", 0), self.where), ("parked", 0, []))
        self.assertIn("the container's setup failed (exit 3): no such package", e["why"])

    def test_what_was_installed_is_gone(self):
        self.begin(container={**ON, "own": ["lib"], "setup": "touch lib/pkg"})
        (self.wt / "app/a.txt").write_text("half done\n")  # which is no fault of the setup
        own = self.wt.with_name("swarm-x.own")
        shutil.rmtree(own)
        self.st["items"]["p/x"].update(state="approved", attempt=0)
        self.tick()
        self.assertEqual(self.state("x"), "preparing")
        self.tick()
        self.assertEqual(self.state("x"), "building", self.st["items"]["p/x"])
        self.assertTrue((own / "lib/pkg").exists())

    def test_an_image_without_bash_starts_no_bot(self):
        self.project()
        self.item("x")
        self.c.run = lambda *a: subprocess.CompletedProcess([], 127, "", "bash: not found")
        self.tick()
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], self.where), ("parked", []))
        self.assertIn("the image needs bash and git", e["why"])

    def test_docker_ends_just_before_the_next_bot_starts(self):
        (self.d / "profiles/swarm-reviewer/.ticket-swarm").write_text("")
        self.begin(code_review=True)
        self.build()
        self.finish(0)
        self.tick()
        self.tick()
        self.finish(1, text="VERDICT: PASS")
        self.flag("off")
        for _ in range(2):
            self.tick()
            e = self.st["items"]["p/x"]
            self.assertEqual((e["state"], e["idle"], len(self.cards), e.get("reviews", 0)), ("checking", True, 2, 0))
            self.assertIn("Docker is not running", e["why"])
        self.flag("off", False)
        self.tick()
        self.tick()
        self.assertEqual(
            (e["state"], self.where[-1][0], e["reviews"], e["attempt"]), ("checking", "checker-docker", 1, 1)
        )

    def test_what_a_run_cost_is_written_down_once(self):
        """Docker ends after the proof has passed, and before the checker starts. First the scheduler sees it, then not."""
        self.begin()
        self.s.budget.cost = lambda *a: 50
        self.build()
        self.finish(0)
        self.tick()
        e, costs = self.st["items"]["p/x"], self.s.home("p") / "costs.jsonl"
        self.assertEqual(e["state"], "verifying")
        self.flag("off")
        self.tick()
        self.assertEqual((e["state"], e["idle"], costs.exists()), ("verifying", True, False))
        self.c.not_ready = lambda *a: ("", "")
        for _ in range(3):
            self.tick()
            self.assertEqual((e["state"], e["idle"], e["attempt"]), ("verifying", True, 1))
        self.flag("off", False)
        self.tick()
        self.assertEqual((e["state"], e["why"], len(costs.read_text().splitlines())), ("checking", "", 1))

    def test_an_open_pull_request_is_looked_at_while_docker_is_off(self):
        (self.d / "profiles/swarm-reviewer/.ticket-swarm").write_text("")
        self.begin(pr_review=True)
        e = self.st["items"]["p/x"]
        e.update(state="pr", url="https://github.com/o/r/pull/7", head=self.head(), deep="due", polled=0)
        looked = []
        self.s.steps.look_at_pr = lambda *a: looked.append(1) or ("", "", "")
        self.flag("off")
        for k in range(3):
            self.tick(now=self.s.time.time() + 700 * k)
            self.assertEqual((e["state"], e.get("waits"), e["deep"], len(looked)), ("pr", None, "due", k + 1))
            self.assertNotIn("idle", e)
            self.tick(now=self.s.time.time() + 700 * k + 60)  # and not again at once
            self.assertEqual(len(looked), k + 1)
        self.flag("off", False)
        self.tick(now=self.s.time.time() + 2100)
        self.assertEqual((e["state"], self.where[-1][0]), ("checking", "swarm-reviewer-docker"))

    def test_docker_ends_just_before_the_first_bot_starts(self):
        self.begin()
        self.st["items"]["p/x"].update(state="approved", attempt=0)
        (self.box / "take").unlink()  # nothing is left of an earlier builder
        ready = self.c.not_ready
        self.c.not_ready = lambda *a: self.flag("off") or ("", "")  # right after the scheduler has looked
        self.tick()
        self.assertEqual((self.state("x"), len(self.cards)), ("approved", 1))
        self.c.not_ready = ready
        self.flag("off", False)
        self.tick()
        self.assertEqual((self.state("x"), len(self.cards)), ("building", 2))

    def test_an_image_that_goes_missing_while_the_work_is_prepared(self):
        self.project()
        self.item("x")
        self.s.spawn = lambda kind, pr, i: 0  # the step is under way
        self.tick()
        self.flag("no-image")
        self.s.do_prepare("p", "x")
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["waits"]), ("preparing", "container"))
        started = []
        self.s.spawn = lambda kind, pr, i: started.append(kind) or 0
        self.tick()
        self.assertEqual(started, [])
        self.flag("no-image", False)
        self.tick()
        self.assertEqual(started, ["prepare"])

    def test_a_builder_that_asks_something_keeps_its_commits(self):
        for auto in (False, True):  # parked, or back to the planner
            self.begin(auto=auto)
            before = self.head()
            self.build(f"app/x/{auto}.txt")
            self.finish(len(self.cards) - 1, status="blocked", outcome="blocked", text="which colour?")
            self.tick()
            self.assertIn(self.state("x"), ("parked", "replanning"))
            self.assertNotEqual(self.head(), before)

    def test_a_passing_fault_loses_no_commits(self):
        """The container that reads them is killed, or the disk is full. That is not the builder's fault."""
        self.begin(auto=True)
        self.build()
        before, e = self.head(), self.st["items"]["p/x"]
        self.flag("spoils", text="exit 137")
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual((e["state"], e["recheck"], self.head()), ("parked", True, before))
        self.assertTrue((self.box / "take").exists() and (self.box / "git").exists())
        self.flag("spoils", False)
        for _ in range(3):
            self.tick(now=e.get("retry_at", self.s.time.time()) + 1)
        self.assertEqual(self.s.git(self.wt, "log", "-1", "--format=%s").stdout, "x\n")
        self.assertEqual([w for w, _ in self.where], ["builder-docker", "checker-docker"])  # no builder is asked again

    def test_one_kill_is_tried_again_at_once(self):
        self.begin()
        self.build()
        self.flag("spoils", text=f"test -e {self.d}/once || {{ touch {self.d}/once; exit 137; }}")
        self.assertEqual(self.take(), "")
        self.assertEqual(self.s.git(self.wt, "log", "-1", "--format=%s").stdout, "x\n")

    def test_what_was_dropped_is_said_once(self):
        """Also if the step before the next builder took the commits, and if the owner has switched it off since."""
        self.begin()
        self.bot("git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad")
        p = self.project(container=None)
        self.s.do_prepare("p", "x")
        self.assertIn("a submodule", (self.box / "lost").read_text())
        for k, n in (("a", 1), ("b", 0)):
            self.s.bot_card(p, "t", "body", "builder", self.wt, k)
            self.assertEqual(self.cards[-1][1].count("could be kept: a submodule"), n)

    def test_a_fault_that_does_not_pass_ends_too(self):
        self.begin()
        self.build()
        for spoil, want in (("exit 137", "killed"), ("exit 143", "killed")):
            self.flag("spoils", text=spoil)
            for _ in range(2):
                with self.assertRaisesRegex(self.c.Stopped, want):
                    self.take()
            self.assertRegex(self.take(), "could not be read in 3 tries.*" + want)
            self.assertEqual(self.take(), "")
            self.flag("spoils", False)
            self.seat("builder")

    def test_a_full_disk_is_not_the_builders_fault(self):
        p = self.begin()
        self.build()
        real = self.s.sh
        for code, said, raises in (
            (128, "fatal: write error: No space left on device", True),
            (-9, "", True),
            (124, "", True),
            (128, "fatal: error in object", False),
        ):
            self.s.sh = lambda c, *a, **k: (
                subprocess.CompletedProcess(c, code, "", said) if "index-pack" in str(c) else real(c, *a, **k)  # noqa: B023
            )
            if raises:
                with self.assertRaises(self.c.Stopped):
                    self.i.take(self.s, p, self.wt, 60, False)
                self.assertTrue(self.i.unread(self.wt))
            else:
                self.assertIn("error in object", self.i.take(self.s, p, self.wt))

    def test_a_round_of_fixes_says_what_was_wrong(self):
        """The head has not moved, and still the builder did something."""
        self.begin()
        e = self.st["items"]["p/x"]
        e.update(fixing=True, head=self.head(), sha=self.head(), url="https://github.com/o/r/pull/7")
        self.bot("git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad")
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual((e["state"], e["attempt"]), ("building", 2), e)
        self.assertIn("a submodule or another repo was committed", self.cards[-1][1])

    def test_the_step_before_a_builder_takes_what_is_left(self):
        """It may take long, so the scheduler does not do it. And the set-up is not done again for it."""
        for on in (True, False):
            self.begin(container={**ON, "own": ["lib"], "setup": "touch lib/pkg"})
            self.build(f"app/x/{on}.txt", more="echo left > app/x/rest")
            if not on:  # the owner switched it off in the meantime
                self.project(container=None)
            n, e = len(self.calls("run")), self.st["items"]["p/x"]
            e.update(state="approved", attempt=0)
            self.tick()
            self.assertEqual(e["state"], "preparing")
            self.tick()
            self.assertEqual(e["state"], "building")
            self.assertEqual(self.s.git(self.wt, "log", "-1", "--format=%s").stdout, "x\n")
            self.assertEqual([c for c in self.calls("run")[n:] if "touch lib/pkg" in c], [])
            self.assertEqual(self.where[-1][0], "builder-docker" if on else "builder")
            self.st["items"].clear()

    def test_commits_that_could_not_be_taken_keep_the_folder(self):
        p = self.begin()
        self.build()
        e = self.st["items"]["p/x"]
        self.flag("off")
        with self.assertRaises(self.c.Stopped):
            self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertTrue((self.box / "git").exists() and self.wt.exists())
        self.flag("off", False)
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertFalse(self.box.exists() or self.wt.exists())
        self.assertEqual(self.s.git(self.repo, "log", "-1", "--format=%s", "x-s1").stdout, "x\n")

    def test_another_repo_in_the_folder_runs_nothing(self):
        """Its own settings name a program, and git outside would run it if it looked into that repo."""
        p = self.begin()
        out = self.d / "ran"
        (self.wt / "app/a.txt").write_text("edited\n")
        sub = self.wt / "app/x/n"
        sub.mkdir(parents=True)
        (sub / "h").write_text(f"#!/bin/sh\ntouch {out}\n")
        (sub / "h").chmod(0o755)
        for x in (
            ["init", "-q"],
            ["config", "user.email", "a"],
            ["config", "user.name", "a"],
            ["add", "h"],
            ["commit", "-qm", "n"],
        ):
            self.assertEqual(self.s.git(sub, *x).returncode, 0)
        self.s.git(sub, "config", "core.fsmonitor", str(sub / "h"))
        self.s.git(self.wt, "add", "-A", "-N")
        self.s.git(self.wt, "diff", "HEAD")
        self.assertTrue(out.exists())  # this is the danger
        out.unlink()
        self.s.git(self.wt, "reset", "-q")
        for _ in range(2):  # also if the first try was cut off after `git add`
            self.s.git(self.wt, "add", "-A", "-N")
        e = self.st["items"]["p/x"]
        self.s.cleanup.release(self.s, self.st, p, "p", "x", e)
        self.assertFalse(out.exists() or self.wt.exists())
        self.assertIn("+edited", (self.s.ROOT / "jobs/p-x-unfinished.patch").read_text())

    def test_a_run_that_is_stopped_keeps_its_commits(self):
        self.begin()
        self.build()
        before = self.head()
        self.st["items"]["p/x"]["run"]["stop"] = {"times": 9.0, "at": 1}
        self.project(stop_at=3)
        self.s.cleanup.halt = lambda *a: "stopped"
        self.tick()
        self.assertEqual(self.state("x"), "verifying")
        self.assertNotEqual(self.head(), before)

    def test_a_run_that_is_stopped_while_docker_is_off_waits(self):
        self.begin()
        self.build()
        e = self.st["items"]["p/x"]
        e["run"]["stop"] = {"times": 9.0, "at": 1}
        self.project(stop_at=3)
        self.s.cleanup.halt = lambda *a: "stopped"
        self.flag("off")
        self.tick()
        self.assertEqual(
            (e["state"], e["attempt"], bool(e["run"]["stop"]), self.st["digest"]), ("building", 1, True, [])
        )
        self.flag("off", False)
        self.tick()
        self.assertEqual((e["state"], e.get("idle"), self.s.at_work(e)), ("verifying", None, True))

    def test_a_run_that_is_stopped_says_what_was_dropped(self):
        self.begin()
        self.build(more="git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad")
        e = self.st["items"]["p/x"]
        e["run"]["stop"] = {"times": 9.0, "at": 1}
        self.project(stop_at=3)
        self.s.cleanup.halt = lambda *a: "stopped"
        self.tick()
        self.assertEqual((e["state"], e["attempt"]), ("building", 2))  # so it did not do all it had to
        self.assertIn("Not all of its commits could be kept: a submodule", self.cards[-1][1])

    def test_a_run_that_is_stopped_and_cannot_be_read_at_once(self):
        """The next builder gets the commits from the step before it, which has more time."""
        self.begin()
        self.build()
        e = self.st["items"]["p/x"]
        e["run"]["stop"] = {"times": 9.0, "at": 1}
        self.project(stop_at=3)
        self.s.cleanup.halt = lambda *a: "stopped"
        self.flag("spoils", text="exit 137")
        self.tick()
        self.assertEqual((e["state"], self.i.unread(self.wt)), ("preparing", True))
        self.flag("spoils", False)
        self.tick()  # the step ran with the fault, so it is done again later, and nobody is blamed
        for _ in range(3):
            self.tick(now=e.get("retry_at", self.s.time.time()) + 1)
            e = self.st["items"]["p/x"]
        self.assertEqual(self.s.git(self.wt, "log", "-1", "--format=%s").stdout, "x\n", e)

    def test_a_bot_that_ends_while_docker_is_off_waits(self):
        self.begin()
        self.build()
        self.finish(0)
        self.flag("off")
        e = self.st["items"]["p/x"]
        for _ in range(2):
            self.tick()
            self.assertEqual((e["state"], e["idle"], e["why"][:8]), ("building", True, "waiting:"))
        self.flag("off", False)
        self.tick()
        self.assertEqual((e["state"], e.get("idle"), e["why"]), ("verifying", None, ""))

    def test_a_mistake_in_the_setting_lets_no_bot_out(self):
        self.begin()
        self.build()
        self.finish(0)
        self.tick()
        self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual(e["state"], "checking")
        self.project(container={**ON, "memory": "4"})
        self.finish(1, text="VERDICT: FAIL\nno")
        said = " ".join(self.tick() + self.tick())
        self.assertEqual((e["state"], len(self.where)), ("checking", 2))
        self.assertIn("memory must be a size", e["why"])
        self.assertEqual(said.count("memory must be a size"), 1)
        self.project()
        self.tick()
        self.assertEqual((e["state"], e["attempt"], self.where[-1][0]), ("building", 2, "builder-docker"))
        p = {**self.s.projects()["p"], "container": {**ON, "memory": "4"}}
        with self.assertRaisesRegex(self.c.Stopped, "memory"):  # whoever asks for a card
            self.s.bot_card(p, "t", "b", "checker", self.wt, "k")

    def test_the_owner_hears_of_it_in_a_pause_too(self):
        self.begin()
        self.build()
        self.finish(0)
        self.st["hold"]["p"] = self.s.time.time() + 9999
        self.c.not_ready = lambda *a: ("the Docker image app:dev is not on this computer", "container")
        said = " ".join(self.tick() + self.tick())
        self.assertEqual(said.count("is not on this computer"), 1)
        del self.st["hold"]["p"]
        self.assertNotIn("is not on this computer", " ".join(self.tick()))

    def test_a_merge_that_is_done_needs_no_docker(self):
        self.begin()
        e = self.st["items"]["p/x"]
        e.update(state="merging", url="https://github.com/o/r/pull/7", pid=0)
        self.s.save(self.s.ROOT / "jobs/p-x-merge.json", {"ok": True, "why": "", "tail": "", "sha": "a", "url": ""})
        self.flag("off")
        self.tick()
        self.assertEqual(e["state"], "merged")

    def test_it_goes_when_the_item_is_over(self):
        p = self.begin()
        self.flag("left")
        self.project(container=None)
        self.c.drop(self.s, self.s.projects()["p"], self.wt)
        self.assertIn(["rm", "-f", "-v", "abc"], self.calls("rm"))
        self.assertFalse(self.box.exists())
        self.assertTrue(p)

    def test_what_a_bot_left_running_is_ended_first(self):
        self.begin()
        self.build()
        self.flag("left")
        n = len(self.calls("rm"))
        self.take()
        said = self.calls("rm")[n:]
        self.assertEqual(said[0], ["rm", "-f", "-v", "abc"])
        name = next(x[x.index("--name") + 1] for x in self.calls() if "target=/out" in " ".join(x))
        self.assertEqual(said[1:], [["rm", "-f", "-v", name]])
        self.seat("checker")
        self.assertEqual(self.calls("rm")[n + 2 :], [["rm", "-f", "-v", "abc"]])

    def test_a_bot_that_is_over_cannot_start_its_container_again(self):
        self.begin()
        mine = {"HERMES_KANBAN_WORKSPACE": str(self.desk()), "HERMES_KANBAN_TASK": "t0"}
        start = lambda: subprocess.run(  # noqa: E731
            [sys.executable, "-B", str(self.i.__file__), *"run -d --name hermes-1 x".split()],
            env={"PATH": f"{self.bin}:/usr/bin:/bin", **mine},
            capture_output=True,
            text=True,
        )
        self.build()
        self.flag("off")
        with self.assertRaises(self.c.Stopped):
            self.take()
        self.flag("off", False)
        self.assertIn("does not know this card's container", start().stderr)
        self.take()
        self.assertIn("does not know this card's container", start().stderr)
        self.seat("checker")  # and the next one's is not its own
        self.assertIn("does not know this card's container", start().stderr)
        self.s.save(self.s.ROOT / "jobs/p-x-verify.json", {"sha": self.head()})
        self.s.do_publish("p", "x")  # the checker is over too
        self.assertEqual(list(self.box.glob("*.json")), [])
        self.seat("checker")
        self.s.do_prepare("p", "x")
        self.assertEqual(list(self.box.glob("*.json")), [])

    def test_a_profile_that_cannot_be_used_holds_the_project(self):
        self.project()
        self.item("x")
        for spoil in (
            lambda: self.profile("checker", more="hooks:\n  pre_tool_call: []\n"),
            lambda: self.profile("checker") and self.profile("senior-docker"),
        ):
            spoil()
            said = " ".join(self.tick() + self.tick())
            self.assertEqual(self.state("x"), "approved")
            self.assertEqual(said.count("container.bots"), 1, said)
            self.st["seen"].clear()

    def test_an_upgrade_points_it_out(self):
        src = Path(test_swarm.SRC).with_name("upgrade.py").read_text()
        for f in ("container.py", "inside.py"):
            self.assertIn(f'"{f}"', src)

    def test_it_is_sealed(self):
        was = self.s.seal()
        for f in ("swarm.py", "inside.py"):
            (self.s.ROOT / f).write_text("x")
        now = self.s.seal()
        (self.s.ROOT / "inside.py").write_text("y")
        self.assertEqual(len({was, now, self.s.seal()}), 3)


class Git(Inside):
    def test_its_git_folder(self):
        for x in (
            ["tag", "v1"],
            ["config", "user.name", "Ann"],
            ["config", "remote.other.url", "https://u:pass-word@h/r"],
        ):
            self.s.git(self.repo, *x)
        (self.repo / ".git/hooks").mkdir(exist_ok=True)
        (self.repo / ".git/hooks/pre-commit").write_text("#!/bin/sh\nexit 1\n")
        (self.repo / ".git/hooks/pre-commit").chmod(0o755)
        with open(self.repo / ".git/info/exclude", "a") as f:
            f.write("mine\n")
        self.begin()
        (self.wt / "mine").write_text("x")
        self.assertFalse((self.box / "git/hooks").exists())
        self.assertEqual(self.bot("git status --porcelain; git remote; git config user.name"), "Ann\n")
        self.assertNotIn(
            "pass-word",
            "".join(f.read_text() for f in (self.box / "git").rglob("*") if f.is_file() and f.name != "index"),
        )
        self.assertEqual(
            self.bot("git log --format=%s origin/main; git tag; git branch --show-current").split(),
            ["init", "v1", "x-s1"],
        )
        self.build()  # no hook of the repo runs
        self.assertEqual(self.bot("git rev-list --count origin/main..HEAD"), "1\n")
        self.assertEqual(self.take(), "")
        self.assertEqual(self.s.git(self.wt, "status", "--porcelain").stdout, "")
        self.assertEqual(self.s.git(self.wt, "branch", "--show-current").stdout, "x-s1\n")

    def test_what_was_not_committed_is_still_seen(self):
        self.begin()
        self.build(more="echo left > app/a.txt")
        self.finish(0)
        self.tick()
        self.assertEqual((self.wt / "app/a.txt").read_text(), "left\n")
        self.assertIn("uncommitted files", self.s.load(self.s.ROOT / "jobs/p-x-verify.json", {})["why"])

    def test_a_history_that_was_rewritten(self):
        self.begin()
        self.build()
        self.take()
        first = self.head()
        self.seat("builder")
        self.bot("echo m > app/x/new.txt; git add -A; git commit -q --amend -m y")
        self.assertEqual(self.take(), "")
        self.assertEqual(self.s.git(self.wt, "log", "--format=%s", "origin/main..HEAD").stdout, "y\n")
        self.seat("builder")
        self.bot("git reset -q --hard origin/main")  # and back to where nothing is new
        self.assertEqual(
            (self.take(), self.head()), ("", self.s.git(self.wt, "rev-parse", "origin/main").stdout.strip())
        )
        self.assertNotEqual(first, self.head())

    def test_commits_are_taken_once_and_only_from_a_builder(self):
        self.begin()
        self.build()
        self.take()
        was = self.head()
        self.build("app/x/2.txt")
        self.assertEqual((self.take(), self.head()), ("", was))
        self.seat("checker")
        self.build("app/x/3.txt")
        self.assertEqual((self.take(), self.head()), ("", was))

    def test_commits_that_nobody_took_are_not_lost(self):
        self.begin()
        self.build()
        was = self.head()
        self.flag("off")
        with self.assertRaises(self.c.Stopped):
            self.take()
        self.flag("off", False)
        self.seat("senior")
        self.assertNotEqual(self.head(), was)
        self.assertEqual(self.bot("git log -1 --format=%s"), "x\n")

    def test_git_that_a_bot_has_broken(self):
        self.begin()
        was = self.head()
        for spoil, want in (
            ("rm $GIT_DIR/HEAD", "could not be read"),
            ("echo ref: refs/heads/none > $GIT_DIR/HEAD", "it has no commit"),
            (
                "printf 'n\\n' > sub; git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/x/sub; git commit -qm s; rm sub",
                "submodule",
            ),
            (
                "t=$(printf '040000 tree %s\\t.git\\n' $(git rev-parse 'HEAD^{tree}') | git mktree); "
                "git update-ref HEAD $(git commit-tree -m s -p HEAD $t)",
                "hasDotgit",
            ),
        ):
            self.seat("builder")
            self.bot(spoil)
            self.assertIn(want, self.take())
            self.assertEqual(self.head(), was)
        for spoil, want in (
            ("rm commits; ln -s /etc/passwd commits", "not in a file"),
            ("exit 7", "git does not work in this folder any more"),
            ("rm commits; mkdir commits", "not in a file"),
            ("echo x > commits", "could not be read"),
            ("rm commits", "the last one is missing"),
        ):
            self.seat("builder")
            self.build()
            self.flag("spoils", text=spoil)
            self.assertIn(want, self.take(), spoil)
            self.assertEqual(self.head(), was)
            self.s.git(self.wt, "clean", "-fdq")

    def test_the_good_commits_before_a_bad_one_stay(self):
        self.begin()
        for spoil, want in (
            (
                "git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad",
                "a submodule",
            ),
            ("echo '*.bin filter=mine' > app/.gitattributes; git add -A; git commit -qm bad", "with a filter"),
        ):
            self.seat("builder")
            self.build(f"app/x/{want[-4:]}.txt", more=f"{spoil}; git commit -q --allow-empty -m later")
            was = self.head()
            lost = self.seat("senior")[0]
            self.assertIn(want, lost)
            self.assertEqual(self.s.git(self.wt, "log", "--format=%s", f"{was}..HEAD").stdout, "x\n")
        self.bot("rm app/.gitattributes")
        self.build("app/x/new.txt")
        self.assertEqual(self.take(), "")

    def test_commits_that_head_does_not_hold(self):
        """A rebase that was not finished, another branch and the stash. Without a container they stay in the repo."""
        p = self.begin()
        self.build()
        self.build("app/x/two.txt")
        self.bot("git stash list; echo s >> app/x/new.txt; git stash -q; git branch other; git checkout -q other")
        self.build("app/x/three.txt")
        self.bot("git checkout -q --detach x-s1~1")
        want = {k: self.bot(f"git rev-parse {k}").strip() for k in ("x-s1", "other", "stash@{0}", "HEAD")}
        said = self.take()
        self.assertEqual(self.head(), want["HEAD"])
        self.assertRegex(said, f"HEAD was not at the end of the branch.*{want['x-s1']}")
        for x in want.values():
            self.assertEqual(self.s.git(self.repo, "cat-file", "-t", x).stdout, "commit\n")
        for bot in ("checker", "builder"):  # it stays known as long as the item does
            self.s.bot_card(p, "t", "body", bot, self.wt, bot)
            self.assertIn(f"Use them only if they help: {want['other']}, {want['stash@{0}']}.", self.cards[-1][1])
        self.assertEqual(self.take(), "")

    def test_an_end_that_is_fine_says_nothing(self):
        self.begin()
        for more in (
            "git commit -q --amend -m y",
            "git checkout -qb mine; git commit -q --allow-empty -m z",
            "git checkout -q --detach",
        ):
            self.build(f"app/x/{len(more)}", more)
            self.assertEqual(self.seat("builder")[0], "")
            self.assertEqual((self.box / "left").read_text(), "")

    def test_an_error_of_git_is_not_a_no(self):
        for f in (self.i.filtered, self.i.submodule):
            with self.assertRaisesRegex(self.c.Stopped, "git could not"):
                f(self.s, self.repo, "nowhere")
            self.assertFalse(f(self.s, self.repo, "main"))
        p = self.project()
        self.assertIn("git could not", self.i.lacks(self.s, {**p, "main": "nowhere"}))

    def test_only_so_many_commits_are_looked_at(self):
        self.begin()
        self.i.MANY = 3
        self.build(more="git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad")
        self.bot("for k in 1 2 3; do git commit -q --allow-empty -m e; done")
        was = self.head()
        self.assertIn("a submodule", self.take())
        self.assertEqual(self.head(), was)

    def test_what_the_owner_ignores_and_who_commits(self):
        p = self.project()
        (self.d / "mine").write_text("*.mine\n")
        self.s.git(self.repo, "config", "core.excludesFile", str(self.d / "mine"))
        self.item("x")
        self.begin()
        self.assertEqual(self.bot("touch a.mine; git status --short"), "")
        ours = self.s.git(self.repo, "var", "GIT_COMMITTER_IDENT").stdout.rsplit(" ", 2)[0]
        self.assertEqual(self.bot("git var GIT_COMMITTER_IDENT").rsplit(" ", 2)[0], ours)
        self.assertTrue(p)

    def test_the_next_bot_hears_what_was_dropped(self):
        p = self.begin()
        self.build(more="git update-index --add --cacheinfo 160000,$(git rev-parse HEAD),app/sub; git commit -qm bad")
        self.s.bot_card(p, "t", "body", "builder", self.wt, "k")
        self.assertIn("Not all commits of the bot before you could be kept: a submodule", self.cards[-1][1])

    def test_a_builder_whose_commits_cannot_be_read_hears_why(self):
        self.begin()
        self.bot("rm $GIT_DIR/HEAD")
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual(self.st["items"]["p/x"]["attempt"], 2)
        self.assertIn("the commits could not be read", self.cards[-1][1])

    def test_settings_and_links_of_a_bot_do_nothing_outside(self):
        self.begin()
        out = self.d / "out"
        hook = f"printf '#!/bin/sh\\ntouch {out}\\n' > $GIT_DIR/h; chmod 755 $GIT_DIR/h"
        self.build(more=f"{hook}; git config core.fsmonitor $GIT_DIR/h; git config core.hooksPath $GIT_DIR")
        out.unlink(missing_ok=True)
        calls = (self.bin / "docker").read_text()
        (self.bin / "docker").write_text(
            calls.replace(
                '"GIT_WORK_TREE": wt}',
                '"GIT_WORK_TREE": wt, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false"}',
            )
        )
        self.assertEqual(self.take(), "")
        self.s.git(self.wt, "status")
        self.assertFalse(out.exists())

    def test_a_shallow_clone(self):
        self.s.git(self.repo, "commit", "-q", "--allow-empty", "-m", "two")
        self.s.git(self.repo, "push", "-q", "origin", "main")
        self.s.git(self.repo, "fetch", "-q", "--depth", "1", f"file://{self.d}/origin.git", "main")
        (self.repo / ".git/shallow").write_text(self.s.git(self.repo, "rev-parse", "main").stdout)
        self.begin()
        self.assertEqual(self.bot("git log --format=%s"), "two\n")
        self.build()
        self.assertEqual(self.take(), "")

    def test_repos_in_which_it_does_not_work(self):
        p = self.project()
        ready = lambda: self.c.not_ready(self.s, p)  # noqa: E731
        self.assertEqual(ready(), ("", ""))
        (self.repo / ".git/objects/info").mkdir(exist_ok=True)
        f = self.repo / ".git/objects/info/alternates"
        f.write_text("/x\n")
        self.assertIn("borrows its objects", ready()[0])
        f.unlink()
        (self.repo / "app/.gitattributes").write_text("*.bin filter=lfs -text\n")
        self.land()
        self.assertIn("git LFS", ready()[0])
        (self.repo / "app/.gitattributes").write_text("*.bin\tfilter=lfs\n")
        self.land()
        self.assertIn("git LFS", ready()[0])
        (self.repo / "app/.gitattributes").write_text("*.sh text myfilter=x\n")
        self.land()
        self.assertEqual(ready(), ("", ""))
        for key, off, want in (
            ("core.sparseCheckout", "false", "a sparse checkout"),
            ("remote.origin.promisor", None, "leaves objects out"),
            ("extensions.partialClone", None, "leaves objects out"),
        ):
            self.s.git(self.repo, "config", key, "true" if off or "remote" in key else "origin")
            self.assertIn(want, ready()[0], key)
            self.s.git(self.repo, "config", *([key, off] if off else ["--unset", key]))
            self.assertEqual(ready(), ("", ""))
        self.s.git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},sub")
        self.land(add=False)
        self.assertEqual(ready(), ("container.bots does not work in a repo with submodules", "container"))
        self.assertEqual(self.c.not_ready(self.s, {**p, "container": "app:dev"}), ("", ""))

    def land(self, add=True):
        for x in ([["add", "-A"]] if add else []) + [["commit", "-qm", "m"], ["push", "-q", "origin", "main"]]:
            self.assertEqual(self.s.git(self.repo, *x).returncode, 0)


class Hermes(Inside):
    """What Hermes itself does outside the container."""

    def test_it_reads_the_instructions_from_main(self):
        (self.repo / "CLAUDE.md").write_text("rules of main\n")
        (self.repo / "AGENTS.md").symlink_to("CLAUDE.md")
        (self.repo / ".cursorrules").symlink_to("../secret")
        (self.repo / ".hermes.md").symlink_to("HERMES.md")  # one that ends nowhere
        (self.repo / "HERMES.md").symlink_to(".hermes.md")
        (self.repo / "app/AGENTS.md").symlink_to("../AGENTS.md")  # a link to a link
        (self.repo / "app/HERMES.md").write_text("Hermes reads this one only at the top")
        (self.repo / "app/CLAUDE.md").write_bytes(b"caf\xe9\n")
        (self.repo / ".cursor/rules").mkdir(parents=True)
        (self.repo / ".cursor/rules/a.mdc").write_text("cursor\n")
        (self.d / "secret").write_text("private")
        for x in (["add", "-A"], ["commit", "-qm", "m"], ["push", "-q", "origin", "main"]):
            self.s.git(self.repo, *x)
        self.begin()
        files = lambda: {str(f.relative_to(self.desk())): f.read_text() for f in self.desk().rglob("*") if f.is_file()}  # noqa: E731
        want = {
            **dict.fromkeys(("AGENTS.md", "CLAUDE.md", "app/AGENTS.md"), "rules of main\n"),
            "app/CLAUDE.md": "caf\ufffd\n",  # Latin-1, which is no UTF-8
            ".cursor/rules/a.mdc": "cursor\n",
            ".git": "The bot's git folder is in its container.\n",  # where Hermes stops looking further up
        }
        self.assertEqual(files(), want)
        self.assertRegex(self.cards[0][1], r"instructions for its parts in .*\bapp/AGENTS\.md.*Read those")
        (self.wt / "CLAUDE.md").unlink()
        (self.wt / "CLAUDE.md").symlink_to(self.d / "secret")
        self.seat("checker")
        self.assertEqual(files(), want)
        self.assertFalse(any(f.is_symlink() for f in self.desk().rglob("*")))

    def test_the_copy_of_a_profile(self):
        self.assertEqual(self.i.twin(self.s, "builder"), "builder-docker")
        old, d = self.d / "profiles/builder", self.d / "profiles/builder-docker"
        cfg = (d / "config.yaml").read_text()
        self.assertEqual(cfg.count("\nterminal:"), 1)
        for x in (
            "  default: m-builder\n",
            "  backend: docker\n",
            "  docker_persist_across_processes: false",
            "  docker_mount_cwd_to_workspace: true\n",
            "  cli: [file, terminal, web, skills, todo]\n",
            "\nhooks_auto_accept: true\n",
            f'    - command: "{sys.executable} {self.s.ROOT}/inside.py tool"\n',
        ):
            self.assertIn(x, cfg)
        self.assertEqual((d / "SOUL.md").read_text(), "# builder\n")
        self.assertEqual((d / ".env").read_text(), f"SOME_API_KEY=k\nHERMES_DOCKER_BINARY='{self.s.ROOT}/inside.py'\n")
        self.assertEqual((d / ".env").stat().st_mode & 0o777, 0o600)
        (old / "SOUL.md").write_text("# better\n")
        (old / "config.yaml").write_text("model:\n  default: new\n")
        os.chmod(self.s.ROOT / "inside.py", 0o644)
        self.i.twin(self.s, "builder")
        self.assertTrue(os.access(self.s.ROOT / "inside.py", os.X_OK))
        self.assertEqual((d / "SOUL.md").read_text(), "# better\n")
        self.assertIn("default: new", (d / "config.yaml").read_text())
        self.assertIn("backend: local", self.profile("builder").joinpath("config.yaml").read_text())

    def test_no_bot_starts_if_its_tool_calls_cannot_be_checked(self):
        self.begin()
        (self.s.ROOT / "container.py").write_text("raise SystemExit('broken')")
        with self.assertRaisesRegex(self.c.Stopped, "check of a bot's tool calls does not run: .*broken"):
            self.seat("checker")

    def test_a_place_that_closes_while_its_container_starts(self):
        self.begin()
        f = self.bin / "docker"
        f.write_text(
            f'#!/bin/sh\necho "$@" >> {self.d}/said\ntest $1 = run && mv {self.desk()}.json {self.box}/closed; exit 0\n'
        )
        r = self.ask(*"run -d --name hermes-1 x".split(), HERMES_KANBAN_WORKSPACE=str(self.desk()))
        self.assertIn("has ended this card", r.stderr)
        self.assertEqual((self.d / "said").read_text().splitlines()[-1], "rm -f -v hermes-1")

    def test_a_login_of_its_own(self):
        old, d = self.d / "profiles/builder/auth.json", self.d / "profiles/builder-docker/auth.json"
        self.i.twin(self.s, "builder")
        self.assertFalse(d.is_symlink())
        old.write_text("{}")
        self.i.twin(self.s, "builder")
        self.assertEqual(d.resolve(), old.resolve())
        # and its lock, or the two could renew the login at the same moment
        self.assertEqual(os.readlink(d.with_name("auth.lock")), str(old.with_name("auth.lock")))
        was = os.lstat(d).st_ino
        self.i.twin(self.s, "builder")
        self.assertEqual(os.lstat(d).st_ino, was)  # not taken away for a moment
        old.unlink()
        self.i.twin(self.s, "builder")
        self.assertFalse(d.is_symlink())

    def test_a_profile_that_is_not_ours(self):
        self.profile("builder-docker")
        with self.assertRaisesRegex(RuntimeError, "you have a Hermes profile with that name"):
            self.i.twin(self.s, "builder")
        self.assertIn("backend: local", (self.d / "profiles/builder-docker/config.yaml").read_text())
        self.profile("checker", more="hooks:\n  pre_tool_call: []\n")
        with self.assertRaisesRegex(RuntimeError, "hooks of its own"):
            self.i.twin(self.s, "checker")

    def ask(self, *args, stdin="", **env):
        """Runs the file as Hermes does."""
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HERMES_KANBAN_WORKSPACE": str(next(self.box.glob("*.json"), Path("/nowhere/x.json")).with_suffix("")),
            "HERMES_KANBAN_TASK": "t1",
            **env,
        }
        f = Path(test_swarm.SRC).with_name("inside.py")
        self.assertTrue(os.access(f, os.X_OK))
        return subprocess.run(
            [sys.executable, "-B", str(f), *args], input=stdin, env=env, capture_output=True, text=True
        )

    def tool(self, name, given=None, **env):
        r = self.ask("tool", stdin=json.dumps({"tool_name": name, "tool_input": given or {}}), **env)
        return json.loads(r.stdout)["message"] if r.stdout else ""

    def test_which_tools_it_may_use(self):
        self.begin()
        for x in ("terminal", "read_file", "skill_view", "kanban_show", "kanban_complete", "kanban_block"):
            self.assertEqual(self.tool(x), "", x)
        for x in (
            "kanban_create",
            "kanban_attach_url",
            "skill_manage",
            "vision_analyze",
            "execute_code",
            "browser_navigate",
            "",
        ):
            self.assertIn("do not have this tool", self.tool(x), x)
        self.assertEqual(self.tool("kanban_comment", {"task_id": "t1"}), "")
        for x in ({"task_id": "t2"}, {"task_id": "t1", "board": "other"}, {"board": "other"}):
            self.assertIn("only your own card", self.tool("kanban_comment", x))
        for x in ("/home/me/a.docx", "a.ipynb", "b/A.XLSX", "c.docx/", "d.pdf", " e.ipynb ", "x/./y.docx/."):
            self.assertIn("outside the container", self.tool("read_file", {"path": x}), x)
        (self.d / "a.docx").write_text("x")
        (self.d / "link.txt").symlink_to("a.docx")
        self.assertIn("outside the container", self.tool("read_file", {"path": str(self.d / "link.txt")}))
        for x in ("x.docx/y/..", "L/../b.ipynb/x/..", "../a.txt"):
            self.assertIn("without `..`", self.tool("read_file", {"path": x}), x)
        for x in ("a.txt", "/workspace/docx", "a.docx.md", "a..b.txt"):
            self.assertEqual(self.tool("read_file", {"path": x}), "", x)
        for x in ({"artifacts": ["/etc/passwd"]}, {"metadata": {"artifacts": ["/etc/passwd"]}}):
            self.assertIn("no files can be handed over", self.tool("kanban_complete", {"summary": "s", **x}))
        self.assertEqual(self.tool("kanban_complete", {"summary": "s", "metadata": {"files": 1}}), "")
        self.assertIn("no network", self.tool("web_search"))
        self.project(container={**ON, "network": True})
        self.seat("checker")
        self.assertEqual(self.tool("web_search"), "")

    def test_a_call_that_cannot_be_judged_is_refused(self):
        self.begin()
        self.assertIn("could not check", self.ask("tool", stdin="{").stdout)
        self.assertIn("could not check", self.ask("tool", stdin="[]").stdout)
        self.assertIn("could not check", self.tool("web_search", HERMES_KANBAN_WORKSPACE="/nowhere/x"))
        r = json.loads(self.ask("tool", stdin="{").stdout)
        self.assertEqual(r["action"], "block")

    def test_the_container_is_the_one_of_the_swarm(self):
        self.begin()
        self.flag("left")
        given = "run -d --init --name hermes-1 --label hermes-agent=1 --label other=2 --privileged -v /:/host img sleep infinity"
        n = len((self.bin / "calls").read_text().splitlines())
        self.ask(*given.split())
        got = [json.loads(x) for x in (self.bin / "calls").read_text().splitlines()[n:]]
        self.assertEqual(got[0], ["ps", "-aq", "--filter", f"label=ticketswarm={self.wt}"])
        self.assertEqual(got[1], ["rm", "-f", "-v", "abc"])
        args = self.spec()["args"]
        self.assertEqual(got[2], ["run", "-d", "--name", "hermes-1", "--label", "hermes-agent=1", *args, "infinity"])

    def test_the_other_commands(self):
        self.begin()
        last = lambda: json.loads((self.bin / "calls").read_text().splitlines()[-1])  # noqa: E731
        self.ask(*shlex.split("exec -i -e KEY=secret --env B=2 abc bash -c 'echo -e x'"))
        self.assertEqual(last(), ["exec", "-i", "abc", "bash", "-c", "echo -e x"])
        self.ask(*"exec abc grep -e x f".split())
        self.assertEqual(last(), ["exec", "abc", "grep", "-e", "x", "f"])
        self.ask("stop", "-t", "10", "abc")
        self.assertEqual(last(), ["stop", "-t", "10", "abc"])
        was = (self.bin / "calls").read_text()
        r = self.ask("run", "--rm", "--cpus", "0.5", "img", "sleep", "0")
        self.assertEqual(r.returncode, 0)
        for x in ("create x", "cp a:/b c", "image inspect x", "run x", ""):
            self.assertNotEqual(self.ask(*x.split()).returncode, 0, x)
        r = self.ask(*"run -d --name a x".split(), HERMES_KANBAN_WORKSPACE="/nowhere/x")
        self.assertIn("does not know this card's container", r.stderr)
        self.assertEqual((self.bin / "calls").read_text(), was)

    def test_what_a_bot_has_used(self):
        p = self.begin()
        desk = f"{self.box}/a-card-before-this-one"  # each card has a folder of its own
        self.db.execute("alter table tasks add column workspace_path text")
        self.db.execute("update tasks set workspace_path=? where id='t0'", (desk,))
        self.db.execute("insert into tasks(id,workspace_path) values('t8','/elsewhere')")
        self.db.execute("insert into tasks(id,workspace_path) values('t9',?)", (f"{self.box}2/x",))
        for bot, rows in (
            ("builder", [("a", str(self.wt), None, 1)]),
            ("builder-docker", [("b", None, None, 10), ("c", None, "b", 100), ("d", None, None, 1000)]),
        ):
            con = sqlite3.connect(self.d / "profiles" / bot / "state.db")
            con.execute("create table sessions(id,cwd,parent_session_id,input_tokens)")
            con.execute("create table messages(session_id,role,content)")
            con.executemany("insert into sessions values(?,?,?,?)", rows)
            con.executemany(
                "insert into messages values(?,?,?)",
                [
                    ("b", "user", "work kanban task t0"),
                    ("d", "user", "work kanban task t8"),
                    ("d", "assistant", "work kanban task t0"),
                    ("d", "user", "work kanban task t9"),
                ],
            )
            con.commit()
            con.close()
        self.assertEqual(self.s.reports.of_item(self.s, p, "x", "builder"), {"sessions": 3, "input_tokens": 111})
        self.assertEqual(self.s.budget.spent(self.s, p, "x", "builder"), 111)
        self.assertEqual(self.s.reports.used(self.s, "p", "x")["builder"]["input_tokens"], 111)
        (self.d / "profiles/builder/state.db").write_text("no database, and longer than a header of one " * 9)
        self.assertNotIn("builder", self.s.reports.used(self.s, "p", "x"))
        self.assertIsNone(self.s.budget.spent(self.s, p, "x", "builder"))


if __name__ == "__main__":
    unittest.main()
