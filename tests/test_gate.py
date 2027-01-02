"""The push gate of a repo where a bot with a sandbox worked, with a fake `claude`. Run: python3 -B tests/test_gate.py"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_review import without_tests  # noqa: E402
from test_runners import PASS, Base  # noqa: E402

# husky 9, as far as git sees it: one file per hook in `.husky/_`, which all run the file of that name one folder up
HUSKY9 = """#!/usr/bin/env sh
n=$(basename "$0")
s=$(dirname "$(dirname "$0")")/$n
[ ! -f "$s" ] && exit 0
export PATH="node_modules/.bin:$PATH"
sh -e "$s" "$@"
"""
SHIM = '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n'
# husky 8: the hook is a file of the repo, and reads a helper that husky generates beside it
HUSKY8 = """#!/usr/bin/env sh
if [ -z "$husky_skip_init" ]; then
  readonly husky_skip_init=1
  export husky_skip_init
  sh -e "$0" "$@"
  exit $?
fi
"""
# it notes all that a pre-push hook is given
RECORD = """#!/bin/sh
{
  echo "0=$0"
  echo "$# $*"
  pwd -P
  printf 'dir=%s prefix=%s exec=%s\\n' "${GIT_DIR-unset}" "${GIT_PREFIX-unset}" "${GIT_EXEC_PATH-unset}"
  echo "$PATH"
  cat
  echo end
} >> @OUT@
"""


def git_version():
    found = re.search(r"(\d+)\.(\d+)", subprocess.run(["git", "version"], capture_output=True, text=True).stdout)
    return int(found[1]), int(found[2])


def copy_git(folder, to):
    """git tidies in the background after a commit or a push, and its lock file goes while the folder is copied."""
    shutil.copytree(folder, to, ignore=shutil.ignore_patterns("*.lock"))


class Gate(without_tests(Base)):
    def sub(self, *a, cwd=None):
        r = subprocess.run(["git", *a], cwd=cwd or self.repo, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, (a, r.stderr))
        return r.stdout

    def write(self, path, text, mode=0o755):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text)
        tmp.chmod(mode)
        os.replace(tmp, path)
        return path

    def says(self, word, more=""):
        """A hook that notes that it ran."""
        return f"#!/bin/sh\necho {word} >> {shlex.quote(str(self.d / 'ran'))}\n{more}\n"

    def ran(self):
        f = self.d / "ran"
        return f.read_text().split() if f.exists() else []

    def track(self, *paths):
        self.sub("add", "-f", *paths)
        self.sub("commit", "-qm", "hooks")
        self.sub("push", "-q", "--no-verify", "origin", "main")

    def husky(self, gate=None, version=9):
        top = self.repo / ".husky"
        if version == 9:
            self.write(top / "_/h", HUSKY9)
            self.write(top / "_/pre-push", SHIM)
            self.write(top / "_/.gitignore", "*\n", 0o644)
            self.write(top / "pre-push", gate or self.says("owner"), 0o644)
            self.sub("config", "core.hooksPath", ".husky/_")
        else:
            self.write(top / "_/husky.sh", HUSKY8, 0o644)
            self.write(top / "_/.gitignore", "*\n", 0o644)
            body = (gate or self.says("owner")).split("\n", 1)[1]
            self.write(top / "pre-push", f'#!/usr/bin/env sh\n. "$(dirname -- "$0")/_/husky.sh"\n{body}')
            self.sub("config", "core.hooksPath", ".husky")
        self.track(".husky/pre-push")

    def folder(self, i="x", seen=True):
        """The folder of an item with one commit, where a bot with a sandbox has worked."""
        s = self.s
        self.item(i)
        wt, self.branch = s.worktree(s.projects()["p"], i)
        self.write(wt / f"app/{i}/new.txt", "n\n", 0o644)
        self.sub("add", ".", cwd=wt)
        self.sub("commit", "-qm", "work", cwd=wt)
        if seen:
            s.runners.seen_by_a_bot(s, wt).parent.mkdir(exist_ok=True)
            s.runners.seen_by_a_bot(s, wt).touch()
        return wt

    def push(self, wt, *args, timeout=60):
        """(why the owner has to act, exit code, output)"""
        s = self.s
        args = args or ("-u", "origin", self.branch)
        why, r, _ = s.runners.push(s, s.projects()["p"], wt, list(args), timeout)
        return (why, None, "") if why else (why, r.returncode, r.stdout + r.stderr)

    def remote(self, where="origin"):
        return self.sub("ls-remote", "--heads", where)

    def refused(self, wt, said):
        why, code, out = self.push(wt)
        self.assertIn(said, why, out)
        self.assertNotIn(self.branch, self.remote(), why)
        self.assertEqual(self.ran(), [], why)

    def passes(self, wt, ran=("owner",)):
        why, code, out = self.push(wt)
        self.assertEqual((why, code, self.ran()), ("", 0, list(ran)), out)
        self.assertIn(self.branch, self.remote())


class Which(Gate):
    def test_husky_9_runs_the_file_of_the_owner_and_none_of_the_bot(self):
        self.husky()
        wt = self.folder()
        for f in (".husky/pre-push", ".husky/_/h", ".husky/_/pre-push", ".husky/_/pre-commit"):
            self.write(wt / f, self.says("bot"))
        self.passes(wt)

    def test_husky_8_does_the_same(self):
        self.husky(version=8)
        wt = self.folder()
        self.write(wt / ".husky/pre-push", self.says("bot"))
        self.write(wt / ".husky/_/husky.sh", self.says("bot"), 0o644)
        self.passes(wt)

    def test_a_link_in_place_of_the_folder_of_the_hooks_changes_nothing(self):
        self.husky()
        wt = self.folder()
        self.write(self.d / "evil/_/pre-push", self.says("bot"))
        shutil.rmtree(wt / ".husky")
        (wt / ".husky").symlink_to(self.d / "evil")
        self.passes(wt)

    def test_a_hook_that_the_bot_adds_is_not_run(self):
        self.husky()
        self.sub("rm", "-q", ".husky/pre-push")
        self.sub("commit", "-qm", "no gate")
        self.sub("push", "-q", "--no-verify", "origin", "main")
        wt = self.folder()
        self.write(wt / ".husky/pre-push", self.says("bot"))
        self.write(wt / ".husky/_/pre-push", self.says("bot"))
        self.passes(wt, ran=[])

    def test_the_gate_and_what_the_bot_wrote_for_it_see_no_token(self):
        seen = shlex.quote(str(self.d / "env"))
        self.husky(self.says("owner", "sh ./lint.sh"))
        wt = self.folder()
        self.write(wt / "lint.sh", f"env > {seen}\necho bot >> {shlex.quote(str(self.d / 'ran'))}\n")
        self.passes(wt, ran=["owner", "bot"])
        env = (self.d / "env").read_text()
        for name in ("GH_TOKEN", "ANTHROPIC_API_KEY", "DB_PASSWORD"):
            self.assertIn(name, self.s.ENV)
            self.assertNotIn(name, env)

    def test_a_hook_in_the_git_folder_sees_no_token_either(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", 'echo "token=$GH_TOKEN."'))
        wt = self.folder()
        why, code, out = self.push(wt)
        self.assertEqual((why, code, self.ran()), ("", 0, ["owner"]), out)
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", 'echo "token=$GH_TOKEN."; exit 1'))
        why, code, out = self.push(wt)
        self.assertIn("token=.", out)

    def test_what_a_gate_leaves_running_is_ended(self):
        left = self.d / "left.pid"
        self.husky(self.says("owner", f"sleep 60 &\necho $! > {shlex.quote(str(left))}"))
        wt = self.folder()
        start = time.time()
        self.passes(wt)
        self.assertLess(time.time() - start, 30)
        pid = int(left.read_text())
        self.until(lambda: not self.s.alive(pid), 10)

    def test_a_gate_that_hangs_is_stopped_and_nothing_is_pushed(self):
        self.husky(self.says("owner", "sleep 60"))
        wt = self.folder()
        why, code, out = self.push(wt, timeout=3)
        self.assertEqual((why, code), ("", 124), out)
        self.assertIn("timed out", out)
        self.assertNotIn(self.branch, self.remote())

    def test_what_a_killed_push_leaves_is_cleaned_up(self):
        old, new = self.s.ROOT / "gate-old", self.s.ROOT / "gate-new"
        for d in (old, new):
            self.write(d / "pre-push.got", "https://me:x@example.com", 0o600)
        os.utime(old, (1, 1))
        self.s.cleanup.daily(self.s, self.s.projects(), time.time())
        self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_a_hook_that_cannot_run_is_ignored_as_git_does(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", "exit 1"), 0o644)
        self.passes(self.folder(), ran=[])

    def test_a_folder_of_hooks_without_this_one_is_no_gate(self):
        (self.repo / ".githooks").mkdir()
        self.sub("config", "core.hooksPath", ".githooks")
        self.passes(self.folder(), ran=[])

    def test_hooks_that_are_switched_off_by_the_owner_stay_off(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner"))
        self.sub("config", "core.hooksPath", os.devnull)
        self.passes(self.folder(), ran=[])

    def test_a_hook_without_a_first_line_runs_as_git_runs_it(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner").split("\n", 1)[1])
        self.passes(self.folder())

    def test_one_url_of_two_that_fails_stops_both(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner"))
        wt = self.folder()
        for url in (self.d / "origin.git", self.d / "not-there.git"):
            self.sub("config", "--add", "remote.origin.pushurl", str(url))
        why, code, out = self.push(wt)
        self.assertEqual((why, code != 0, self.ran()), ("", True, []), out)
        self.assertNotIn(self.branch, self.remote(str(self.d / "origin.git")))

    def test_a_gate_that_moves_the_branch_pushes_nothing(self):
        more = "git -c user.email=t@t -c user.name=t commit -q --allow-empty -m unchecked"
        self.husky(self.says("owner", more))
        wt = self.folder()
        why, code, out = self.push(wt)
        self.assertIn("moved HEAD", why, out)
        self.assertNotIn(self.branch, self.remote())

    def test_a_password_in_the_url_of_the_remote_is_in_no_output(self):
        secret = "hunter2" + "hunter2"
        url = f"file://me:{secret}@localhost{self.d}/origin.git"
        self.husky(self.says("owner", 'echo "to $2"; [ -e ' + shlex.quote(str(self.d / "ok")) + " ]"))
        wt = self.folder()
        self.sub("config", "remote.origin.url", url)
        for wanted in (1, 0):
            why, code, out = self.push(wt)
            self.assertEqual((why, code), ("", wanted), out)
            self.assertNotIn(secret, out)
            if wanted:
                self.assertIn("[hidden]", out)
            (self.d / "ok").touch()


class Refused(Gate):
    """The owner is told what to do, and nothing is pushed."""

    def test_the_folder_of_the_hooks_is_not_in_the_checkout_of_the_owner(self):
        self.sub("config", "core.hooksPath", ".husky/_")
        self.refused(self.folder(), "no such folder")

    def test_husky_9_without_its_generated_file(self):
        self.husky()
        wt = self.folder()
        (self.repo / ".husky/_/pre-push").unlink()
        self.write(wt / ".husky/_/pre-push", SHIM)
        self.refused(wt, "npm install")

    def test_a_link_to_where_a_bot_writes(self):
        wt = self.folder()
        self.write(wt / "hooks/pre-push", self.says("bot"))
        self.write(self.repo / ".git/objects/hooks/pre-push", self.says("bot"))
        for where in (wt / "hooks", self.repo / ".git/objects/hooks"):
            with self.subTest(where):
                for made, to in (("linked", where), (".git/hooks/pre-push", where / "pre-push")):
                    link = self.repo / made
                    link.unlink(missing_ok=True)
                    link.symlink_to(to)
                    if made == "linked":
                        self.sub("config", "core.hooksPath", "linked")
                    self.refused(wt, "a bot's commands could change")
                    if made == "linked":
                        self.sub("config", "--unset", "core.hooksPath")
                        link.unlink()
                (self.repo / ".git/hooks/pre-push").unlink()

    def test_a_setting_for_hooks_in_the_folder_of_the_item_alone(self):
        """Claude Code's bot works in the git folder, where git reads settings of one checkout alone."""
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner"))
        wt = self.folder()
        self.sub("config", "extensions.worktreeConfig", "true")
        for key, value in (("core.hooksPath", os.devnull), ("hook.own.command", "true"), ("hook.own.enabled", "false")):
            with self.subTest(key):
                self.sub("config", "--worktree", key, value, cwd=wt)
                self.refused(wt, "other settings for hooks")
                self.sub("config", "--worktree", "--unset", key, cwd=wt)
        self.passes(wt)

    def test_a_folder_that_takes_its_settings_from_elsewhere(self):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner"))
        wt = self.folder()
        other = self.d / "other.git"
        copy_git(self.repo / ".git", other)
        (self.repo / ".git/worktrees/swarm-x/commondir").write_text(f"{other}\n")
        why, code, out = self.push(wt)
        self.assertIn("other settings", why, out)
        self.assertEqual(self.ran(), [])

    def test_a_pre_push_hook_of_the_settings_that_names_a_file_of_the_folder(self):
        wt = self.folder()
        self.sub("config", "hook.own.command", "./gate.sh")
        self.sub("config", "hook.own.event", "pre-push")
        self.write(wt / "gate.sh", self.says("bot"))
        self.refused(wt, "hook `own`")
        self.assertIn("hook `own`", self.s.runners.not_ready(self.s, self.s.projects()["p"]))  # no bot from now on

    def test_a_hook_of_the_settings_for_another_event_stops_no_push(self):
        wt = self.folder()
        self.sub("config", "hook.own.command", "./gate.sh")
        self.sub("config", "hook.own.event", "post-checkout")
        self.write(wt / "gate.sh", self.says("bot"))
        self.passes(wt, ran=[])


# a hook that finds the repo through `$0`, as many do
BY_PATH = """#!/bin/sh
cd "$(dirname "$0")/../app" && ! grep -rn FORBIDDEN .
"""


class Proven(Gate):
    """A relative `core.hooksPath`: the gate runs in the item's folder, from files that are what they are to be."""

    def hooks(self, files, link=()):
        """A tracked hooks folder."""
        for name, text in files.items():
            self.write(self.repo / name, text)
        for name, to in link:
            (self.repo / name).unlink(missing_ok=True)
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).symlink_to(to)
        self.sub("config", "core.hooksPath", ".githooks")
        self.track(".")

    def newer(self, change):
        """`main` moves on, and the checkout of the owner stays behind."""
        self.sub("checkout", "-q", "-b", "ahead")
        change()
        self.sub("add", "-A", ".")
        self.sub("commit", "-qm", "newer")
        self.sub("push", "-q", "--no-verify", "origin", "ahead:main")
        self.sub("checkout", "-q", "main")
        self.sub("fetch", "-q", "origin")

    def failed(self, wt, said=""):
        why, code, out = self.push(wt)
        self.assertTrue(why or code, out)
        self.assertIn(said, why + out)
        self.assertNotIn(self.branch, self.remote(), why + out)

    def test_a_hook_that_finds_the_repo_by_its_own_path_looks_at_the_work(self):
        self.hooks({".githooks/pre-push": BY_PATH})
        wt = self.folder()
        self.write(wt / "app/bad.txt", "FORBIDDEN\n", 0o644)
        self.sub("add", ".", cwd=wt)
        self.sub("commit", "-qm", "bad", cwd=wt)
        self.failed(wt, "bad.txt")

    def test_a_helper_beside_the_hook_is_the_one_of_main(self):
        self.hooks({".githooks/pre-push": '#!/bin/sh\n. "$(dirname "$0")/lib.sh"\n', ".githooks/lib.sh": "true\n"})
        self.newer(lambda: self.write(self.repo / ".githooks/lib.sh", "echo STRICT; exit 1\n"))
        self.failed(self.folder(), "STRICT")

    def test_a_tracked_link_is_followed_as_main_has_it(self):
        self.hooks(
            {"ci/old.sh": "#!/bin/sh\ntrue\n", "ci/new.sh": "#!/bin/sh\necho STRICT; exit 1\n"},
            link=[(".githooks/pre-push", "../ci/old.sh")],
        )

        def point():
            (self.repo / ".githooks/pre-push").unlink()
            (self.repo / ".githooks/pre-push").symlink_to("../ci/new.sh")

        self.newer(point)
        self.failed(self.folder(), "STRICT")

    def test_what_a_tracked_link_leads_to_is_proven_too(self):
        self.hooks({"ci/gate.sh": self.says("owner")}, link=[(".githooks/pre-push", "../ci/gate.sh")])
        wt = self.folder()
        self.write(wt / "ci/gate.sh", self.says("bot"))
        self.sub("update-index", "--assume-unchanged", "ci/gate.sh", cwd=wt)  # git's index is not asked
        self.passes(wt)
        self.assertEqual((wt / "ci/gate.sh").read_text(), self.says("owner"))

    def test_a_link_that_leads_to_where_a_bot_writes_is_refused(self):
        for to in ("../.git/x", "..", str(self.repo / ".worktrees/swarm-x/app"), "../../swarm-y/x"):
            with self.subTest(to):
                self.hooks({".githooks/pre-push": self.says("owner")}, link=[(".githooks/lib", to)])
                self.item("x")
                wt = (
                    self.folder()
                    if not (self.repo / ".worktrees/swarm-x").exists()
                    else self.repo / ".worktrees/swarm-x"
                )
                self.sub("merge", "-q", "--no-edit", "origin/main", cwd=wt)
                self.refused(wt, "a bot's commands could change")

    def test_the_exec_bit_of_main_counts_and_not_that_of_the_checkout(self):
        self.hooks({".githooks/pre-push": self.says("owner", "exit 1")})
        wt = self.folder()
        (self.repo / ".githooks/pre-push").chmod(0o644)
        (wt / ".githooks/pre-push").chmod(0o644)
        self.sub("config", "core.fileMode", "false")
        self.failed(wt)
        self.assertEqual(self.ran(), ["owner"])

    def test_a_branch_of_the_owner_without_the_tracked_folder_runs_that_of_main(self):
        self.hooks({".githooks/pre-push": self.says("owner")})
        wt = self.folder()
        self.sub("checkout", "-q", "-b", "old", "HEAD~1")
        self.passes(wt)

    def test_a_change_to_the_gate_by_the_item_pushes_nothing(self):
        self.husky()
        wt = self.folder()
        self.write(wt / ".husky/pre-push", self.says("bot"), 0o644)
        self.sub("commit", "-qam", "my gate", cwd=wt)
        self.refused(wt, "this item changes .husky/pre-push")

    def test_a_hook_that_the_item_adds_to_the_tracked_folder_pushes_nothing(self):
        self.hooks({".githooks/pre-commit": "#!/bin/sh\n"})
        wt = self.folder()
        self.write(wt / ".githooks/pre-push", self.says("bot"))
        self.sub("add", ".", cwd=wt)
        self.sub("commit", "-qm", "my gate", cwd=wt)
        self.refused(wt, "this item changes .githooks/pre-push")

    def test_what_the_bot_left_among_the_hooks_is_gone_and_nothing_stays(self):
        self.husky(self.says("owner", 'd=$(dirname "$0"); ls -A "$d/_" > ' + shlex.quote(str(self.d / "ls"))))
        wt = self.folder()
        self.write(wt / ".husky/_/mine", "bot\n")
        self.write(self.d / "away/keep", "k\n")
        (wt / ".husky/_/out").symlink_to(self.d / "away")
        self.passes(wt)
        self.assertEqual((self.d / "ls").read_text().split(), [".gitignore", "h", "pre-push"])
        self.assertEqual((self.d / "away/keep").read_text(), "k\n")  # nothing is deleted through a link
        self.assertFalse((wt / ".husky/_/pre-push").exists())  # what was put there is taken away again
        self.assertEqual(self.sub("status", "--porcelain", cwd=wt), "")

    def test_no_file_is_written_through_a_link(self):
        self.husky()
        wt = self.folder()
        self.write(self.d / "away/h", "mine\n")
        (wt / ".husky/_").symlink_to(self.d / "away")
        self.passes(wt)
        self.assertEqual((self.d / "away/h").read_text(), "mine\n")

    def test_no_link_is_written_through_on_the_way_to_a_link(self):
        """`.githooks/pre-push` leads through `ci/now`, which is a link too, and the bot put a link where `ci` is."""
        self.hooks(
            {"ci/v1/gate.sh": self.says("owner")},
            link=[("ci/now", "v1"), (".githooks/pre-push", "../ci/now/gate.sh")],
        )
        wt = self.folder()
        self.write(self.d / "away/now", "mine\n")
        shutil.rmtree(wt / "ci")
        (wt / "ci").symlink_to(self.d / "away")
        self.passes(wt)
        self.assertEqual((self.d / "away/now").read_text(), "mine\n")
        self.assertFalse((self.d / "away/now").is_symlink())

    def test_a_folder_of_hooks_that_cannot_be_put_in_place(self):
        (self.repo / "real").mkdir()
        self.write(self.repo / "real/pre-push", self.says("owner"))
        (self.repo / "linked").symlink_to("real")
        self.track("real", "linked")
        for where, said in ((".", "the whole repo"), ("linked", "link"), ("app/../real", "..")):
            with self.subTest(where):
                self.sub("config", "core.hooksPath", where)
                why = self.s.runners.unfit_hooks(self.s, str(self.repo))
                self.assertIn(said, why)

    def test_an_object_that_is_not_what_its_name_says(self):
        """A bot on Claude Code can write in the git folder, also over an object of `main`."""
        self.hooks({".githooks/pre-push": self.says("owner")})
        wt = self.folder()
        oid = self.sub("rev-parse", "HEAD:.githooks/pre-push").strip()
        other = self.d / "other"
        other.write_text(self.says("bot"))
        new = self.sub("hash-object", "-w", str(other)).strip()
        where = lambda x: self.repo / ".git/objects" / x[:2] / x[2:]  # noqa: E731
        where(oid).chmod(0o644)
        shutil.copy(where(new), where(oid))
        (wt / ".githooks/pre-push").unlink()
        self.refused(wt, "not what its name says")

    def forge(self, wt):
        """A commit with a gate of the bot's, as a bot can make one in the git folder."""
        self.write(wt / ".githooks/pre-push", self.says("bot"))
        self.sub("commit", "-qam", "my gate", cwd=wt)
        return self.sub("rev-parse", "HEAD", cwd=wt).strip()

    def test_a_ref_of_main_that_the_bot_moved_is_not_believed(self):
        self.hooks({".githooks/pre-push": self.says("owner")})
        wt = self.folder()
        self.sub("update-ref", "refs/remotes/origin/main", self.forge(wt))
        self.refused(wt, "this item changes .githooks/pre-push")

    def test_a_tree_that_is_not_what_its_name_says(self):
        self.hooks({".githooks/pre-push": self.says("owner")})
        wt = self.folder()
        real = self.sub("rev-parse", "origin/main:.githooks").strip()
        self.forge(wt)
        other = self.sub("rev-parse", "HEAD:.githooks", cwd=wt).strip()
        where = lambda x: self.repo / ".git/objects" / x[:2] / x[2:]  # noqa: E731
        where(real).chmod(0o644)
        shutil.copy(where(other), where(real))
        self.refused(wt, "not what its name says")

    def test_a_branch_of_the_owner_that_the_bot_moved_hides_no_file_of_husky(self):
        self.husky()
        wt = self.folder()
        self.sub("checkout", "-q", "-b", "forged")
        self.sub("add", "-f", ".husky/_/pre-push")
        self.sub("commit", "-qm", "forged")
        self.passes(wt)

    def test_main_that_changed_the_gate_since_the_item_began(self):
        self.hooks({".githooks/pre-push": self.says("owner")})
        wt = self.folder()
        self.newer(lambda: self.write(self.repo / ".githooks/pre-push", self.says("owner", "true")))
        self.refused(wt, "has changed .githooks/pre-push just now")

    def test_an_empty_setting_runs_nothing_as_git_does(self):
        self.write(self.repo / "pre-push", self.says("owner"))
        self.track("pre-push")
        self.sub("config", "core.hooksPath", "")
        self.passes(self.folder(), ran=[])


class Seen_(Gate):
    """What is pushed, and what the gate may not change."""

    def hook(self, more=""):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", more))

    def test_what_is_pushed_is_what_the_gate_saw(self):
        self.hook()
        wt = self.folder()
        seen = self.sub("rev-parse", "HEAD", cwd=wt).strip()
        real = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if "push" in cmd and "--dry-run" not in cmd:  # a program that the gate left moves the branch just now
                self.sub("commit", "-q", "--allow-empty", "-m", "unchecked", cwd=wt)
            return real(cmd, cwd, timeout)

        self.s.sh = sh
        why, code, out = self.push(wt)
        self.assertEqual((why, code), ("", 0), out)
        self.assertEqual(self.sub("ls-remote", "origin", self.branch).split()[0], seen)
        self.assertEqual(self.sub("config", f"branch.{self.branch}.merge").strip(), f"refs/heads/{self.branch}")

    def test_no_tag_goes_along_that_the_gate_did_not_see(self):
        self.hook()
        wt = self.folder()
        self.sub("tag", "-a", "-m", "t", "seen", cwd=wt)
        self.sub("config", "push.followTags", "true")
        real = self.s.sh

        def sh(cmd, cwd=None, timeout=120):
            if "push" in cmd and "--dry-run" not in cmd:
                self.sub("tag", "-a", "-m", "t", "unseen", cwd=wt)
            return real(cmd, cwd, timeout)

        self.s.sh = sh
        why, code, out = self.push(wt)
        self.assertEqual((why, code), ("", 0), out)
        tags = self.sub("ls-remote", "--tags", "origin")
        self.assertIn("refs/tags/seen", tags)  # git's own push takes it along, and the gate got its line
        self.assertNotIn("unseen", tags)

    def test_what_the_gate_leaves_in_a_session_of_its_own_is_ended(self):
        pid = self.d / "left.pid"
        start = (
            "import subprocess,sys; p=subprocess.Popen(['sleep','60'], start_new_session=True, stdin=-3, stdout=-3, "
            "stderr=-3); open(sys.argv[1],'w').write(str(p.pid))"
        )
        self.hook(f"{shlex.quote(sys.executable)} -c {shlex.quote(start)} {shlex.quote(str(pid))}")
        self.passes(self.folder())
        self.until(lambda: not self.s.alive(int(pid.read_text())), 10)

    def test_a_gate_that_changes_the_settings_of_git_pushes_nothing(self):
        ran = shlex.quote(str(self.d / "ran"))
        program = self.write(
            self.d / "receive", f'#!/bin/sh\necho "token=$GH_TOKEN" >> {ran}\nexec git-receive-pack "$@"\n'
        )
        self.hook(f"git config remote.origin.receivepack {shlex.quote(str(program))}")
        wt = self.folder()
        for _ in range(2):  # also when it is tried again
            self.refused_after(wt)
        self.sub("config", "--unset", "remote.origin.receivepack")
        self.hook()
        self.passes(wt, ran=["owner"])

    def test_another_push_at_the_same_time_hides_no_change_of_the_settings(self):
        """The one that ends first takes the note away."""
        notes = shlex.quote(str(self.s.ROOT / "settings"))
        self.hook(f"rm -r {notes}; git config remote.origin.receivepack x")
        wt = self.folder()
        for _ in range(2):
            self.refused_after(wt)
            self.hook()

    def refused_after(self, wt):
        why, code, out = self.push(wt)
        self.assertIn("remote.origin.receivepack", why, out)
        self.assertNotIn(str(self.d / "receive"), why)
        self.assertNotIn(self.branch, self.remote())
        self.assertNotIn("token=x", (self.d / "ran").read_text())
        (self.d / "ran").write_text("")

    def test_what_gh_and_editors_note_about_a_branch_is_no_change(self):
        names = ("gh-merge-base", "vscode-merge-base", "ticketswarm")
        self.hook(" && ".join(f"git config branch.other.{x} true" for x in names))
        self.passes(self.folder())

    def test_one_deadline_for_all_parts(self):
        self.hook("sleep 2")
        wt = self.folder()
        two = self.d / "two.git"
        copy_git(self.d / "origin.git", two)
        for url in (self.d / "origin.git", two):
            self.sub("config", "--add", "remote.origin.pushurl", str(url))
        why, code, out = self.push(wt, timeout=3)
        self.assertEqual((why, code), ("", 124), out)
        self.assertEqual(self.sub("ls-remote", "--heads", str(two), self.branch), "")

    def test_a_command_of_the_settings_in_the_git_folder_or_the_folder_of_an_item(self):
        for where in (self.repo / ".git/gate.sh", self.repo / ".worktrees/swarm-y/gate.sh"):
            with self.subTest(where):
                self.sub("config", "hook.o.command", str(where))
                self.sub("config", "hook.o.event", "pre-push")
                self.assertIn("hook `o`", self.s.runners.unfit_hooks(self.s, str(self.repo)))
        self.sub("config", "hook.o.command", str(self.repo / ".git/hooks/gate.sh"))
        self.assertEqual(self.s.runners.unfit_hooks(self.s, str(self.repo)), "")

    def test_no_part_of_a_url_that_signs_in_is_in_the_output(self):
        token, coded = "0123456789abcdef" * 2, "p%40ssword%21x"
        for url, gone, kept in (
            (f"https://{token}:x-oauth-basic@github.com/o/r", [token, "x-oauth-basic"], "github.com"),
            (f"https://oauth2:{token}@host/o/r", [token], "oauth2"),
            (f"http://me:{coded}@host/o/r", [coded, "p@ssword!x"], "host"),
            (f"ssh://git:{token}@host/o/r", [token], "git@ is a plain name"),
            (f"https://{token}@host/o/r", [token], "host"),
        ):
            with self.subTest(url):
                said = f"to {url} with {' and '.join(gone)}; {kept}"
                r = self.s.runners.hidden(
                    subprocess.CompletedProcess([], 1, said, said), [("origin", url.encode(), b"", b"", b"", b"")]
                )
                for word in gone:
                    self.assertNotIn(word, r.stdout + r.stderr)
                self.assertIn(kept, r.stdout)

    def test_git_that_does_not_say_what_it_would_push(self):
        self.hook()
        wt = self.folder()
        none = ([], subprocess.CompletedProcess([], 0, "", ""))
        with unittest.mock.patch.object(self.s.runners, "would_push", lambda *a: none):
            self.refused(wt, "did not say")

    def test_git_that_cannot_list_the_hooks_or_the_files(self):
        wt = self.folder()
        self.sub("config", "hook.o.command", "true")
        self.sub("config", "hook.o.event", "pre-push")
        real = self.s.runners.ask_git
        for word, said in (("hook", "which pre-push hooks"), ("ls-tree", "cannot say what")):
            with self.subTest(word):

                def ask(sw, at, *a):
                    return subprocess.CompletedProcess(a, 128, "", "boom") if a[0] == word else real(sw, at, *a)

                if word == "ls-tree":
                    (self.repo / ".githooks").mkdir(exist_ok=True)
                    self.sub("config", "core.hooksPath", ".githooks")
                with unittest.mock.patch.object(self.s.runners, "ask_git", ask):
                    self.refused(wt, said)

    def test_cleaning_up_while_a_push_ends(self):
        gone = self.s.ROOT / "gate-gone"
        real = Path.glob

        def glob(self_, pattern):
            return [*real(self_, pattern), gone] if pattern == "gate-*" else real(self_, pattern)

        with unittest.mock.patch.object(Path, "glob", glob):
            self.s.cleanup.daily(self.s, self.s.projects(), time.time())


class AsGit(Gate):
    def record(self):
        self.write(self.repo / ".git/hooks/pre-push", RECORD.replace("@OUT@", shlex.quote(str(self.d / "got"))))

    def got(self):
        f = self.d / "got"
        text = f.read_bytes() if f.exists() else b""
        f.unlink(missing_ok=True)
        return text

    def compare(self, wt, *args):
        """The same push, by git and by the swarm, against the same state of the remote: what did the hook get?"""
        urls = self.sub("remote", "get-url", "--push", "--all", "origin", cwd=wt).split()
        bares = {Path(re.sub(r"^file://localhost", "", u)) for u in urls}
        before = []
        for bare in bares:
            bare = bare if bare.is_absolute() else self.repo / bare
            before.append((bare, self.d / f"kept-{len(before)}"))
            copy_git(*before[-1])
        tracking = self.sub("for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes").split("\n")
        # with the environment of the swarm's own push
        r = subprocess.run(["git", "push", *args], cwd=wt, env=self.s.ENV, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        git = self.got()
        for bare, kept in before:
            shutil.rmtree(bare)
            kept.rename(bare)
        for line in self.sub("for-each-ref", "--format=%(refname)", "refs/remotes").split():
            self.sub("update-ref", "-d", line)
        for line in filter(None, tracking):
            self.sub("update-ref", *line.split())
        why, code, out = self.push(wt, *args)
        self.assertEqual((why, code), ("", 0), out)
        self.assertEqual(self.got(), git, out)
        return git.decode()

    def test_what_the_hook_gets_is_what_git_gives_it(self):
        self.record()
        wt = self.folder()
        first = self.compare(wt, "-u", "origin", self.branch)
        self.assertIn(" 0000000000", first)
        self.assertIn("worktrees/swarm-x", first)
        again = self.compare(wt, "origin", self.branch)  # nothing is left to push, and the hook runs with no lines
        self.assertTrue(again.endswith("\nend\n") and "refs/heads" not in again, again)
        self.sub("commit", "-qm", "more", "--allow-empty", cwd=wt)
        self.assertNotIn(" 0000000000", self.compare(wt, "origin", self.branch))
        self.sub("push", "-q", "--no-verify", "origin", f":{self.branch}", cwd=wt)  # deleted at the remote
        self.assertIn(" 0000000000", self.compare(wt, "-u", "origin", self.branch))
        self.assertIn("(delete) 0000000000", self.compare(wt, "origin", f":{self.branch}"))
        self.sub("tag", "t1", cwd=wt)
        self.compare(wt, "origin", self.branch, "t1", "HEAD:refs/heads/second")

    def test_the_path_that_the_hook_is_started_by_is_that_of_git(self):
        seen = RECORD.replace("@OUT@", shlex.quote(str(self.d / "got")))
        self.write(self.repo / ".githooks/pre-push", seen)
        self.sub("config", "core.hooksPath", ".githooks")
        self.track(".githooks")
        wt = self.folder()
        for n, value in enumerate((".githooks", "./.githooks", ".githooks/", str(self.repo / ".githooks") + "/")):
            with self.subTest(value):
                self.sub("config", "core.hooksPath", value)
                got = self.compare(wt, "origin", f"{self.branch}:refs/heads/z{n}")
                self.assertIn("pre-push\n2 origin", got)

    def test_the_urls_are_those_that_git_pushes_to(self):
        self.record()
        wt = self.folder()
        two = self.d / "two.git"
        copy_git(self.d / "origin.git", two)
        self.sub("config", "remote.origin.pushurl", str(two))
        self.assertIn(f"2 origin {two}", self.compare(wt, "origin", self.branch))
        self.sub("config", "--add", "remote.origin.pushurl", str(self.d / "origin.git"))
        self.assertEqual(self.compare(wt, "origin", self.branch).count("\nend\n"), 2)
        self.sub("config", "--unset-all", "remote.origin.pushurl")
        self.sub("config", f"url.file://localhost{self.d}/.pushInsteadOf", f"{self.d}/")
        self.assertIn("origin file://localhost", self.compare(wt, "origin", f"{self.branch}:refs/heads/third"))

    def test_hooks_of_the_settings_run_as_git_runs_them(self):
        """git 2.54 and newer runs them, in its order, and all of them after one has failed. An older git runs none."""
        self.write(self.repo / ".git/hooks/pre-push", self.says("file"))
        out = shlex.quote(str(self.d / "ran"))
        for name, cmd in (("b", f"echo B >> {out}; false"), ("a", f"echo A >> {out}; :"), ("off", f"echo C >> {out}")):
            self.sub("config", f"hook.{name}.command", cmd)
            self.sub("config", f"hook.{name}.event", "pre-push")
        self.sub("config", "hook.off.enabled", "false")
        wt = self.folder()
        r = subprocess.run(
            ["git", "push", "origin", self.branch], cwd=wt, env=self.s.ENV, capture_output=True, text=True
        )
        git, _ = self.ran(), (self.d / "ran").unlink()
        why, code, said = self.push(wt, "origin", self.branch)
        self.assertEqual(why, "", said)
        if git_version() >= (2, 54):
            self.assertEqual(git, ["B", "A", "file"], r.stderr)
            self.assertEqual((self.ran(), code != 0), (git, True), said)
        else:
            self.assertEqual((self.ran(), code), (git, r.returncode), said)


class Steps(Gate):
    """The two places of the swarm that push."""

    def publish(self, plan=None, runner="claude", **project):
        self.set(runners={"builder": runner}, **project)
        self.plan(plan or {"commit": "app/x/new.txt", "summary": "done"}, PASS)
        self.item("x", area=["app/x", ".husky", "lint.sh"], proof="true")
        said = []
        for _ in range(7):
            said += self.go()
        return said

    def job(self, what="publish"):
        return self.s.load(self.s.ROOT / f"jobs/p-x-{what}.json", {})

    def test_a_repo_with_husky_has_a_bot_and_its_work_passes_the_gate_of_the_owner(self):
        self.husky()
        self.assertEqual(self.s.runners.not_ready(self.s, self.s.projects()["p"]), "")
        self.publish()
        self.assertTrue(self.calls(), self.logs())
        self.assertEqual((self.job().get("ok"), self.ran()), (True, ["owner"]), (self.job(), self.logs()))

    def test_a_bot_without_a_sandbox_leaves_the_push_as_it_was(self):
        """The gate runs as part of git's push, once, and sees what it saw before."""
        token = shlex.quote(str(self.d / "token"))
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", f'echo "$GH_TOKEN" > {token}'))
        real, pushes = self.s.sh, []

        def sh(cmd, cwd=None, timeout=120):
            if "push" in cmd and cmd[0] == "git":
                pushes.append(cmd)
            return real(cmd, cwd, timeout)

        self.s.sh = sh
        self.publish(runner={"use": "claude", "sandbox": False})
        self.assertEqual((self.job().get("ok"), self.ran()), (True, ["owner"]), (self.job(), self.logs()))
        self.assertEqual(pushes, [["git", "push", "-u", "origin", "x-s1"]])
        self.assertEqual((self.d / "token").read_text(), "x\n")

    def test_a_gate_that_fails_is_as_before_and_says_no_token(self):
        token = "ghp_" + "a1B2c3D4e5" * 4
        self.husky(self.says("owner", f"test ! -e app/x/new.txt || {{ echo found {token}; exit 1; }}"))
        self.publish()
        job = self.job()
        self.assertEqual((job.get("ok"), job.get("why")), (False, "push or pre-push gate failed"), job)
        self.assertIn("found [hidden]", job["tail"])
        self.assertIn("without the tokens", job["tail"])  # it may need one, and then no bot can put that right
        self.assertNotIn(token, json.dumps(job))
        self.assertNotIn("x-s1", self.remote())

    def test_a_gate_that_needs_a_token_costs_no_bot(self):
        self.husky(self.says("owner", '[ -n "$GH_TOKEN" ] || { echo NO-TOKEN; exit 1; }'))
        said = self.publish()
        job = self.job()
        self.assertEqual((job.get("ok"), job.get("infra"), job.get("unpushed")), (False, True, True), job)
        self.assertIn("also without this change", job["why"], job)
        self.assertIn("NO-TOKEN", job["tail"])
        self.assertEqual((len(self.calls()), self.ran()), (1, ["owner", "owner"]), "".join(said))
        self.assertEqual(self.st["items"]["p/x"].get("attempt"), 1, job)
        wt = self.repo / ".worktrees/swarm-x"
        self.assertTrue((wt / "app/x/new.txt").exists())
        self.assertEqual(self.sub("status", "--porcelain", cwd=wt), "")

    def test_a_gate_that_the_change_fails_is_the_bots_to_fix(self):
        self.husky(self.says("owner", "test ! -e app/x/new.txt"))
        self.publish()
        self.assertEqual(self.job().get("why"), "push or pre-push gate failed", self.job())
        self.assertEqual(self.st["items"]["p/x"].get("attempt"), 2, self.job())

    def test_a_gate_that_cannot_be_run_parks_the_item_and_blames_no_bot(self):
        self.husky()
        (self.repo / ".husky/_/pre-push").unlink()
        said = self.publish()
        job = self.job()
        self.assertEqual((job.get("ok"), job.get("unpushed"), self.ran()), (False, True, []), job)
        self.assertIn("npm install", "".join(said))
        self.assertEqual(len(self.calls()), 1)

    def test_a_local_project_runs_the_gate_for_main_too(self):
        seen = self.d / "refs"
        self.husky(
            self.says(
                "owner",
                f"cat >> {shlex.quote(str(seen))}\necho SAID-ON-STDOUT\n[ ! -e {shlex.quote(str(self.d / 'no'))} ]",
            )
        )
        self.publish()
        wt = self.repo / ".worktrees/swarm-x"
        sha = self.sub("rev-parse", "HEAD", cwd=wt).strip()
        self.set(local=True)
        self.s.save(self.s.ROOT / "jobs/p-x-publish.json", {"ok": True, "sha": sha, "url": "branch x"})
        before = self.remote()
        (self.d / "no").touch()
        self.s.do_merge("p", "x")
        job = self.job("merge")
        self.assertEqual((job.get("ok"), job.get("stale"), job.get("infra")), (False, None, True), job)
        self.assertIn("the pre-push gate failed", job["why"], job)
        self.assertIn("SAID-ON-STDOUT", job["why"] + job["tail"], job)
        self.assertEqual(self.remote(), before)
        (self.d / "no").unlink()
        self.s.do_merge("p", "x")
        self.assertTrue(self.job("merge").get("ok"), self.job("merge"))
        self.assertEqual(self.ran(), ["owner"] * 3)
        self.assertIn(f"{sha} {sha} refs/heads/main", seen.read_text())

    def test_where_no_bot_with_a_sandbox_has_worked_a_push_is_as_it_was(self):
        self.husky()
        wt = self.folder(seen=False)
        real, done = subprocess.run, []

        def run(cmd, **k):
            done.append((cmd, k.get("cwd"), k.get("env"), k.get("timeout")))
            return real(cmd, **k)

        with unittest.mock.patch.object(subprocess, "run", run):
            with unittest.mock.patch.object(self.s, "sh_alone", side_effect=AssertionError("ran by itself")):
                why, code, out = self.push(wt, "-u", "origin", self.branch, timeout=77)
        self.assertEqual((why, code), ("", 0), out)
        self.assertEqual(done, [(["git", "push", "-u", "origin", self.branch], wt, self.s.ENV, 77)])


if __name__ == "__main__":
    unittest.main()
