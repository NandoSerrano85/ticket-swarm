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
        subprocess.run(["sh", "-c", open(os.path.join(home, "spoils")).read()], cwd=out)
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
        shutil.copy(Path(test_swarm.SRC).with_name("inside.py"), self.s.ROOT)  # an installed swarm has it there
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

    def take(self):
        return self.i.take(self.s, self.s.projects()["p"], self.wt)


class Work(Inside):
    def test_it_is_off_unless_a_project_asks(self):
        for c in (None, "app:dev", {"image": "app:dev"}, {"image": "app:dev", "bots": False}):
            self.assertFalse(self.i.on({"container": c}))
        self.assertIn("unknown", self.c.wrong({"container": {"image": "x", "bots": "yes"}}))
        self.assertFalse(self.i.on({"container": {"image": "x", "bots": True, "own": "a"}}))
        self.project(container=None)
        self.item("x")
        self.tick()
        self.assertEqual(self.where, [("builder", str(self.wt))])
        self.assertFalse(self.box.exists() or (self.bin / "calls").exists())
        self.assertNotIn("container", self.cards[0][1])
        self.assertEqual(sorted(x.name for x in (self.d / "profiles").iterdir() if "docker" in x.name), [])

    def test_from_the_builder_to_the_pull_request(self):
        self.begin()
        self.assertEqual(self.where, [("builder-docker", f"{self.box}/desk")])
        self.assertIn("You work in a container with the Docker image app:dev", self.cards[0][1])
        before = self.head()
        self.build()
        self.assertEqual(self.head(), before)  # nothing has reached the real repo yet
        self.finish(0)
        self.tick()
        self.tick()
        self.assertEqual(self.state("x"), "checking", self.st["items"]["p/x"])
        self.assertEqual(self.where[1], ("checker-docker", f"{self.box}/desk"))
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
        self.assertEqual(self.where[1], ("swarm-reviewer-docker", f"{self.box}/desk"))
        self.assertIn(
            f"{self.s.home('p')}/intake/k.md", " ".join(json.loads((self.box / "box.json").read_text())["args"])
        )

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
        args = json.loads((self.box / "box.json").read_text())["args"]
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
        box = json.loads((self.box / "box.json").read_text())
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
            self.assertEqual(
                (e["state"], e["waits"], len(self.cards), e.get("reviews", 0)), ("checking", "docker", 2, 0)
            )
        self.flag("off", False)
        self.tick()
        self.tick()
        self.assertEqual(
            (e["state"], self.where[-1][0], e["reviews"], e["attempt"]), ("checking", "checker-docker", 1, 1)
        )

    def test_docker_ends_just_before_the_first_bot_starts(self):
        self.begin()
        self.st["items"]["p/x"].update(state="approved", attempt=0)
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
        self.i.seat(self.s, self.s.projects()["p"], "checker", self.wt, [])
        self.assertEqual(self.calls("rm")[n + 2 :], [["rm", "-f", "-v", "abc"]])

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
        p, first = self.s.projects()["p"], self.head()
        self.i.seat(self.s, p, "builder", self.wt, [])
        self.bot("echo m > app/x/new.txt; git add -A; git commit -q --amend -m y")
        self.assertEqual(self.take(), "")
        self.assertEqual(self.s.git(self.wt, "log", "--format=%s", "origin/main..HEAD").stdout, "y\n")
        self.i.seat(self.s, p, "builder", self.wt, [])
        self.bot("git reset -q --hard origin/main")  # and back to where nothing is new
        self.assertEqual(
            (self.take(), self.head()), ("", self.s.git(self.wt, "rev-parse", "origin/main").stdout.strip())
        )
        self.assertNotEqual(first, self.head())

    def test_commits_are_taken_once_and_only_from_a_builder(self):
        p = self.begin()
        self.build()
        self.take()
        was = self.head()
        self.build("app/x/2.txt")
        self.assertEqual((self.take(), self.head()), ("", was))
        self.i.seat(self.s, p, "checker", self.wt, [])
        self.build("app/x/3.txt")
        self.assertEqual((self.take(), self.head()), ("", was))

    def test_commits_that_nobody_took_are_not_lost(self):
        p = self.begin()
        self.build()
        was = self.head()
        self.flag("off")
        with self.assertRaises(self.c.Stopped):
            self.take()
        self.flag("off", False)
        self.i.seat(self.s, p, "senior", self.wt, [])
        self.assertNotEqual(self.head(), was)
        self.assertEqual(self.bot("git log -1 --format=%s"), "x\n")

    def test_git_that_a_bot_has_broken(self):
        p = self.begin()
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
            self.i.seat(self.s, p, "builder", self.wt, [])
            self.bot(spoil)
            self.assertIn(want, self.take())
            self.assertEqual(self.head(), was)
        for spoil, want in (
            ("rm commits; ln -s /etc/passwd commits", "not in a file"),
            ("rm commits; mkdir commits", "not in a file"),
            ("echo x > commits", "could not be read"),
            ("rm commits", "the last one is missing"),
        ):
            self.i.seat(self.s, p, "builder", self.wt, [])
            self.build()
            self.flag("spoils", text=spoil)
            self.assertIn(want, self.take(), spoil)
            self.assertEqual(self.head(), was)
            self.s.git(self.wt, "clean", "-fdq")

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
        (self.d / "secret").write_text("private")
        for x in (["add", "-A"], ["commit", "-qm", "m"], ["push", "-q", "origin", "main"]):
            self.s.git(self.repo, *x)
        p = self.begin()
        desk = self.box / "desk"
        self.assertEqual(
            {f.name: f.read_text() for f in desk.iterdir()},
            dict.fromkeys(("AGENTS.md", "CLAUDE.md"), "rules of main\n"),
        )
        (self.wt / "CLAUDE.md").unlink()
        (self.wt / "CLAUDE.md").symlink_to(self.d / "secret")
        self.i.seat(self.s, p, "checker", self.wt, [])
        self.assertEqual((desk / "CLAUDE.md").read_text(), "rules of main\n")
        self.assertFalse(any(f.is_symlink() for f in desk.iterdir()))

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
            f"    - command: \"'{self.s.ROOT}/inside.py' tool\"\n",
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

    def test_a_login_of_its_own(self):
        old, d = self.d / "profiles/builder/auth.json", self.d / "profiles/builder-docker/auth.json"
        self.i.twin(self.s, "builder")
        self.assertFalse(d.is_symlink())
        old.write_text("{}")
        self.i.twin(self.s, "builder")
        self.assertEqual(d.resolve(), old.resolve())
        self.i.twin(self.s, "builder")
        old.unlink()
        self.i.twin(self.s, "builder")
        self.assertFalse(d.is_symlink())

    def test_a_profile_that_is_not_ours(self):
        self.profile("builder-docker")
        with self.assertRaisesRegex(RuntimeError, "not from ticket-swarm"):
            self.i.twin(self.s, "builder")
        self.assertIn("backend: local", (self.d / "profiles/builder-docker/config.yaml").read_text())
        self.profile("checker", more="hooks:\n  pre_tool_call: []\n")
        with self.assertRaisesRegex(RuntimeError, "hooks of its own"):
            self.i.twin(self.s, "checker")

    def ask(self, *args, stdin="", **env):
        """Runs the file as Hermes does."""
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HERMES_KANBAN_WORKSPACE": f"{self.box}/desk",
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
        self.assertIn("no network", self.tool("web_search"))
        self.project(container={**ON, "network": True})
        self.i.seat(self.s, self.s.projects()["p"], "checker", self.wt, [])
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
        args = json.loads((self.box / "box.json").read_text())["args"]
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
        desk = f"{self.box}/desk"
        self.db.execute("alter table tasks add column workspace_path text")
        self.db.execute("update tasks set workspace_path=? where id='t0'", (desk,))
        self.db.execute("insert into tasks(id,workspace_path) values('t8','/elsewhere')")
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
