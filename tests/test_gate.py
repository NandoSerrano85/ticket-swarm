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
from test_container import Fake  # noqa: E402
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

    def files(self, top):
        """All that a folder holds, but for `.git`."""
        out = {}
        for folder, folders, names in os.walk(top):
            folders[:] = [x for x in folders if x != ".git"]
            for f in (Path(folder, x) for x in [*folders, *names]):
                name = str(f.relative_to(top))
                if name != ".git":
                    out[name] = os.readlink(f) if f.is_symlink() else "" if f.is_dir() else f.read_bytes()
        return out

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
        for f in (".husky/_/h", ".husky/_/pre-push", ".husky/_/pre-commit"):  # what git does not track
            self.write(wt / f, self.says("bot"))
        self.passes(wt)
        self.assertEqual((wt / ".husky/_/h").read_text(), self.says("bot"))  # back as it was
        self.write(wt / ".husky/pre-push", self.says("bot"))
        why = self.push(wt)[0]
        self.assertIn(".husky/pre-push in", why)
        self.assertEqual(self.ran(), ["owner"], why)

    def test_husky_8_does_the_same(self):
        self.husky(version=8)
        wt = self.folder()
        self.write(wt / ".husky/_/husky.sh", self.says("bot"), 0o644)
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

    def refused_still(self, wt, said):
        before = self.ran()
        why, code, out = self.push(wt)
        self.assertIn(said, why, out)
        self.assertEqual((self.ran(), self.branch in self.remote()), (before, False), why)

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

    def test_a_tracked_file_is_compared_and_left_as_it_is(self):
        self.hooks({".githooks/pre-push": self.says("owner"), ".githooks/lib.sh": "true\n"})
        wt = self.folder()
        self.write(wt / ".githooks/lib.sh", "exit 0\n")
        self.sub("update-index", "--assume-unchanged", ".githooks/lib.sh", cwd=wt)  # git's index is not asked
        self.refused(wt, ".githooks/lib.sh in")
        self.assertEqual((wt / ".githooks/lib.sh").read_text(), "exit 0\n")

    def test_a_link_in_the_folder_of_the_hooks_gets_no_bot(self):
        """A small file can run the other one, so a gate needs no link."""
        self.husky()
        wt = self.folder()
        self.write(self.d / "gate.sh", self.says("owner"))
        for to in ("h", str(self.d / "gate.sh"), str(self.d), "../../app"):
            with self.subTest(to):
                link = self.repo / ".husky/_/extra"  # in your checkout, and git does not track it
                link.symlink_to(to)
                why = self.s.runners.unfit_hooks(self.s, str(self.repo))
                self.assertIn(".husky/_/extra is a link", why)
                self.assertIn("small file", why)
                self.refused(wt, ".husky/_/extra is a link")
                link.unlink()

    def test_a_folder_of_hooks_that_cannot_be_read_stops_no_other_project(self):
        self.husky()
        wt = self.folder()
        gone = PermissionError(13, "Permission denied", ".husky/_")
        with unittest.mock.patch.object(self.s.runners, "files_below", side_effect=gone):
            self.assertIn("Permission denied", self.s.runners.unfit_hooks(self.s, str(self.repo)))
            self.refused(wt, "Permission denied")

    def test_a_link_that_main_has_among_the_hooks_gets_no_bot(self):
        self.hooks({".githooks/pre-push": self.says("owner"), "ci/gate.sh": "true\n"})
        wt = self.folder()
        self.assertEqual(self.s.runners.unfit_hooks(self.s, str(self.repo)), "")

        def link():  # one that has come since, and that your checkout does not have
            (self.repo / ".githooks/d").mkdir()
            (self.repo / ".githooks/d/gate").symlink_to("../../ci/gate.sh")

        self.newer(link)
        self.assertFalse((self.repo / ".githooks/d").exists())
        self.assertIn(".githooks/d/gate is a link", self.s.runners.unfit_hooks(self.s, str(self.repo)))
        self.refused(wt, ".githooks/d/gate is a link")

    def test_the_exec_bit_of_main_counts_and_not_that_of_the_checkout(self):
        self.hooks({".githooks/pre-push": self.says("owner", "exit 1")})
        wt = self.folder()
        (self.repo / ".githooks/pre-push").chmod(0o644)
        self.sub("config", "core.fileMode", "false")
        self.failed(wt)
        self.assertEqual(self.ran(), ["owner"])
        (wt / ".githooks/pre-push").chmod(0o644)
        self.refused_still(wt, ".githooks/pre-push in")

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

    def test_what_the_bot_left_among_the_hooks_is_away_for_the_gate_and_back_after_it(self):
        self.husky(self.says("owner", 'd=$(dirname "$0"); ls -A "$d/_" > ' + shlex.quote(str(self.d / "ls"))))
        wt = self.folder()
        self.write(wt / ".husky/_/mine", "bot\n")
        self.write(self.d / "away/keep", "k\n")
        (wt / ".husky/_/out").symlink_to(self.d / "away")
        before = self.files(wt)
        self.passes(wt)
        self.assertEqual((self.d / "ls").read_text().split(), [".gitignore", "h", "pre-push"])
        self.assertEqual((self.d / "away/keep").read_text(), "k\n")
        self.assertEqual(self.files(wt), before)
        self.assertEqual(list(wt.parent.glob("*.aside")), [])

    def test_no_file_is_written_through_a_link(self):
        self.husky()
        wt = self.folder()
        self.write(self.d / "away/h", "mine\n")
        (wt / ".husky/_").symlink_to(self.d / "away")
        self.passes(wt)
        self.assertEqual((self.d / "away/h").read_text(), "mine\n")
        self.assertTrue((wt / ".husky/_").is_symlink())  # back where it was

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
        self.refused(wt, "not what its name says")

    def forge(self, wt):
        """A commit with a gate of the bot's, as a bot can make one in the git folder."""
        self.write(wt / ".githooks/pre-push", self.says("bot"))
        self.sub("commit", "-qam", "my gate", cwd=wt)
        return self.sub("rev-parse", "HEAD", cwd=wt).strip()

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

    def test_a_branch_of_the_owner_that_the_bot_moved_can_only_refuse(self):
        self.husky()
        wt = self.folder()
        self.sub("checkout", "-q", "-b", "forged")
        self.sub("add", "-f", ".husky/_/pre-push")
        self.sub("commit", "-qm", "forged")
        self.refused(wt, "git pull")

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


class Blame(Gate):
    """A gate fails: whose fault is it?"""

    def refused_here(self, wt, said):
        self.assertIn(said, self.push_again(wt)[0])

    def push_again(self, wt):
        """As publish pushes, with a second run."""
        return self.s.runners.push(self.s, self.s.projects()["p"], wt, ["-u", "origin", self.branch], 60, True)

    def gate(self, script):
        self.write(self.repo / ".git/hooks/pre-push", self.says("owner", script))

    def pushed(self, wt, timeout=60):
        """(why it is nobody's fault, or nothing if the bot is to fix it, exit code, output)"""
        why, r, failed = self.s.runners.push(
            self.s, self.s.projects()["p"], wt, ["-u", "origin", self.branch], timeout, True
        )
        self.assertTrue(failed, why or r.stdout + r.stderr)
        self.assertNotIn(self.branch, self.remote())
        return why, r.returncode, r.stdout + r.stderr

    def case(self, script, bots, dirty=False):
        self.gate(script)
        wt = self.folder()
        if dirty:
            self.write(wt / "half.txt", "kept\n", 0o644)
        head, before = self.sub("rev-parse", "HEAD", cwd=wt), self.files(wt)
        why, _, out = self.pushed(wt)
        self.assertEqual(why == "", bots, (why, out, self.ran()))
        self.assertEqual(self.sub("rev-parse", "HEAD", cwd=wt), head)
        self.assertEqual(self.sub("branch", "--show-current", cwd=wt).strip(), self.branch)
        self.assertEqual(self.files(wt), before)
        self.assertFalse(self.s.steps.marker(wt).exists())
        return out

    # reads the lines it is given, as a rule for commit messages does
    RANGE = """while read -r ref new there old; do
case $old in *[!0]*) range="$old..$new";; *) range="origin/main..$new";; esac
"""

    def test_a_rule_for_commit_messages(self):
        self.case(
            self.RANGE
            + """! git log --format=%s "$range" | grep -v '^feat: ' || exit 1
done""",
            bots=True,
        )

    def test_a_scan_of_the_range_of_commits(self):
        self.case(
            self.RANGE
            + """! git diff "$range" | grep -q '^+n$' || exit 1
done""",
            bots=True,
        )
        self.assertEqual(self.ran(), ["owner", "owner"])

    def test_a_gate_that_wants_a_clean_tree(self):
        self.case("git diff --quiet HEAD || exit 1\ntest ! -e app/x/new.txt", bots=True)

    def test_a_gate_that_needs_a_token(self):
        self.case('test -n "$GH_TOKEN"', bots=False)

    def test_a_gate_that_needs_a_token_and_writes_a_report(self):
        self.case('echo r > report.xml; echo more >> app/a.txt; test -n "$GH_TOKEN"', bots=False)
        self.assertEqual(self.ran(), ["owner", "owner"])

    def test_a_formatter_that_changes_files_and_fails(self):
        self.case(
            "if test -e app/x/new.txt; then echo formatted > app/x/new.txt; mkdir -p out; : > out/f; exit 1; fi",
            bots=True,
        )

    def test_a_folder_with_work_outside_a_commit_is_left_alone(self):
        self.case("exit 1", bots=True, dirty=True)
        self.assertEqual(self.ran(), ["owner"])

    def test_files_that_git_is_told_not_to_list_are_no_clean_folder(self):
        self.gate("exit 1")
        wt = self.folder()
        self.write(wt / "half.txt", "kept\n", 0o644)
        self.sub("config", "status.showUntrackedFiles", "no")
        self.assertEqual(self.pushed(wt)[:2], ("", 1))
        self.assertEqual(((wt / "half.txt").read_text(), self.ran()), ("kept\n", ["owner"]))

    def test_a_branch_that_cannot_be_taken_back_stays_noted(self):
        lock = self.repo / ".git/worktrees/swarm-x/index.lock"
        self.gate(f"test -e app/x/new.txt || : > {shlex.quote(str(lock))}; exit 1")
        wt = self.folder()
        head = self.sub("rev-parse", "HEAD", cwd=wt)
        fork = self.sub("rev-parse", "origin/main")
        self.refused_here(wt, f"reset --hard {head.strip()}")
        p = self.s.projects()["p"]
        st = {"digest": []}
        for use in (
            lambda: self.s.worktree(p, "x"),  # as before a bot, or a step
            lambda: self.s.cleanup.release(self.s, st, p, "p", "x", {"state": "parked"}),
        ):
            with self.assertRaisesRegex(RuntimeError, "reset --hard"):
                use()
            self.assertEqual(self.sub("rev-parse", "HEAD", cwd=wt), fork)
            self.assertEqual(self.s.steps.marker(wt).read_text(), head)  # an earlier version reads it too
        lock.unlink()
        self.s.worktree(p, "x")
        self.assertEqual(self.sub("rev-parse", "HEAD", cwd=wt), head)
        self.assertFalse(self.s.steps.marker(wt).exists())

    def test_a_note_whose_commit_is_the_one_of_the_branch_goes_as_before(self):
        wt = self.folder()
        self.s.steps.marker(wt).write_text(self.sub("rev-parse", "HEAD", cwd=wt))
        self.write(self.repo / ".git/worktrees/swarm-x/index.lock", "", 0o644)
        self.s.worktree(self.s.projects()["p"], "x")
        self.assertFalse(self.s.steps.marker(wt).exists())

    def test_no_second_run_when_docker_is_off(self):
        with unittest.mock.patch.object(self.s, "docker_off", lambda text: True):
            self.case("exit 1", bots=True)
        self.assertEqual(self.ran(), ["owner"])

    def test_no_second_run_after_a_time_out(self):
        self.gate("sleep 30")
        self.assertEqual(self.pushed(self.folder(), timeout=3)[:2], ("", 124))
        self.assertEqual(self.ran(), ["owner"])

    def test_the_second_run_has_the_same_limit_again(self):
        self.gate("sleep 2; exit 1")
        why, _, out = self.pushed(self.folder(), timeout=3)
        self.assertIn("also without this change", why, out)

    def test_a_second_run_that_hits_the_limit_says_nothing(self):
        self.gate("test -e app/x/new.txt && exit 1; sleep 30")
        self.assertEqual(self.pushed(self.folder(), timeout=3)[:2], ("", 1))

    def test_the_second_run_gets_the_commits_without_the_change(self):
        seen = self.d / "lines"
        self.gate(f"cat >> {shlex.quote(str(seen))}; exit 1")
        wt = self.folder()
        head = self.sub("rev-parse", "HEAD", cwd=wt).strip()
        fork = self.sub("rev-parse", "origin/main").strip()
        self.pushed(wt)
        ref = f"refs/heads/{self.branch}"
        self.assertEqual(
            seen.read_text().splitlines(), [f"{ref} {head} {ref} {'0' * 40}", f"{ref} {fork} {ref} {'0' * 40}"]
        )

    def test_a_second_run_that_cannot_be_made_leaves_the_failure_to_the_bot(self):
        real = self.s.runners.run_gate
        for error in (
            subprocess.TimeoutExpired("git", 60),
            RuntimeError("could not"),
            OSError("no space"),
        ):
            with self.subTest(error):
                calls = []

                def run(*a):
                    calls.append(a)
                    if len(calls) == 2:
                        raise error
                    return real(*a)

                with unittest.mock.patch.object(self.s.runners, "run_gate", run):
                    self.gate("echo FIRST; exit 1")
                    wt = (
                        self.folder()
                        if not calls and not (self.repo / ".worktrees/swarm-x").exists()
                        else self.repo / ".worktrees/swarm-x"
                    )
                    head = self.sub("rev-parse", "HEAD", cwd=wt)
                    why, _, out = self.pushed(wt)
                self.assertEqual((why, len(calls)), ("", 2), out)
                self.assertIn("FIRST", out)
                self.assertEqual(self.sub("rev-parse", "HEAD", cwd=wt), head)

    def test_a_push_killed_in_the_second_run_is_put_right(self):
        self.gate("exit 1")
        wt = self.folder()
        head = self.sub("rev-parse", "HEAD", cwd=wt)
        self.s.steps.marker(wt).write_text(head)
        self.sub("reset", "-q", "--hard", "origin/main", cwd=wt)
        self.assertEqual(self.s.worktree(self.s.projects()["p"], "x")[0], wt)
        self.assertEqual(self.sub("rev-parse", "HEAD", cwd=wt), head)

    def test_what_cannot_be_done_is_for_the_owner_to_look_at(self):
        self.gate("true")
        wt = self.folder()
        for error in (subprocess.TimeoutExpired("git", 60), RuntimeError("could not"), OSError("no space")):
            with self.subTest(error):
                with unittest.mock.patch.object(self.s.runners, "would_push", side_effect=error):
                    self.refused(wt, str(error))

    def test_what_runs_in_the_folder_is_stopped_before_the_gate(self):
        pid = self.d / "pid"
        self.gate(f"! kill -0 $(cat {shlex.quote(str(pid))}) 2>/dev/null")
        wt = self.folder()
        subprocess.run(
            ["/bin/sh", "-c", f"sleep 60 >/dev/null 2>&1 & echo $! > {shlex.quote(str(pid))}"],
            cwd=wt,
            check=True,
            start_new_session=True,
        )
        self.passes(wt)

    def test_what_the_remote_says_to_the_real_push_is_hidden_too(self):
        secret = "hunter2" + "hunter2"
        self.gate("true")
        wt = self.folder()
        self.write(self.d / "origin.git/hooks/pre-receive", f"#!/bin/sh\necho no for {secret}\nexit 1\n")
        self.sub("config", "remote.origin.url", f"file://me:{secret}@localhost{self.d}/origin.git")
        why, code, out = self.push(wt)
        self.assertEqual((why, code), ("", 1), out)
        self.assertIn("no for [hidden]", out)


class Swapped(Gate):
    """What is not tracked comes from the owner's checkout for as long as the gate runs, and all is as it was after."""

    def hooks(self, files, link=()):
        for name, text in files.items():
            self.write(self.repo / name, text)
        for name, to in link:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).symlink_to(to)
        self.sub("config", "core.hooksPath", ".githooks")
        self.track(".")

    def test_your_file_where_main_has_a_folder(self):
        self.hooks({".githooks/pre-push": self.says("owner"), ".githooks/d/in": "x\n"})
        wt = self.folder()
        before = self.files(wt)
        shutil.rmtree(self.repo / ".githooks/d")
        self.write(self.repo / ".githooks/d", "yours\n", 0o644)
        self.refused(wt, "as main has it")
        self.assertEqual(self.files(wt), before)

    def test_what_somebody_else_put_back_meanwhile_is_not_pushed(self):
        """`swarm ui` of the owner takes the folder with `worktree`, which puts it back while a push uses it."""
        self.husky()
        wt = self.folder()
        self.write(wt / ".husky/_/mine", "bot\n", 0o644)
        before = self.files(wt)
        r = self.s.runners
        swap, run = r.swap_in, r.run_gate

        def early(*a):  # before the swarm looks whether there is a hook
            swap(*a)
            r.put_back(self.s, wt)

        save = self.s.save

        def first(path, data):  # before the swarm has changed anything that the note says it will
            save(path, data)
            if path.parent.name == "moved" and "undone" not in data:
                r.put_back(self.s, wt)

        def during(*a):
            r.put_back(self.s, wt)
            return run(*a)

        def halfway(*a):  # the other one has not dropped the note yet
            with unittest.mock.patch.object(Path, "unlink", lambda *a, **k: None):
                r.put_back(self.s, wt)
            return run(*a)

        patches = ((r, "swap_in", early), (self.s, "save", first), (r, "run_gate", during), (r, "run_gate", halfway))
        for where, name, patch in patches:
            with self.subTest(patch.__name__), unittest.mock.patch.object(where, name, patch):
                why, code, out = self.push(wt)
                self.assertIn("put", why, out)
                self.assertNotIn(self.branch, self.remote(), why)
                self.assertEqual(self.files(wt), before)
                self.assertEqual(list(wt.parent.glob("*.aside")), [])

    def test_tracked_files_of_the_gate_are_not_touched(self):
        """A gate that asks git for a clean tree without a refresh must not see new file times."""
        self.hooks({".githooks/pre-push": "#!/bin/sh\ngit diff-index --quiet HEAD || exit 1\n" + self.says("owner")})
        wt = self.folder()
        time.sleep(1.1)
        self.sub("update-index", "--refresh", cwd=wt)
        self.passes(wt)

    def test_a_folder_on_the_way_that_became_a_link(self):
        self.hooks({".githooks/pre-push": self.says("owner"), ".githooks/d/in": "x\n"})
        wt = self.folder()
        (wt / ".githooks/d").rename(wt / "app/d")
        (wt / ".githooks/d").symlink_to("../app/d")
        self.refused(wt, ".githooks/d/in in")

    def test_a_folder_where_a_file_has_to_be(self):
        self.husky()
        wt = self.folder()
        self.write(wt / ".husky/_/h/deep", "bot\n", 0o644)
        before = self.files(wt)
        self.passes(wt)
        self.assertEqual(self.files(wt), before)

    def test_a_hook_that_main_took_away_and_your_checkout_still_has(self):
        self.husky(self.says("owner", "exit 1"))
        self.sub("checkout", "-q", "-b", "ahead")
        self.sub("rm", "-q", ".husky/pre-push")
        self.sub("commit", "-qm", "no gate")
        self.sub("push", "-q", "--no-verify", "origin", "ahead:main")
        self.sub("checkout", "-q", "main")
        self.sub("fetch", "-q", "origin")
        self.refused(self.folder(), "git pull")

    def test_line_ends_of_windows_are_the_same_content(self):
        self.write(self.repo / ".gitattributes", "*.sh eol=crlf\n", 0o644)
        self.hooks({".githooks/pre-push": self.says("owner"), ".githooks/lib.sh": "true\n"})
        wt = self.folder()
        (wt / ".githooks/lib.sh").unlink()
        self.sub("checkout", "-q", ".githooks/lib.sh", cwd=wt)
        before = self.files(wt)
        self.assertEqual(before[".githooks/lib.sh"], b"true\r\n")
        self.passes(wt)
        self.assertEqual(self.files(wt), before)

    def test_a_file_that_goes_through_a_filter(self):
        self.sub("config", "filter.up.smudge", "tr a-z A-Z")
        self.sub("config", "filter.up.clean", "tr A-Z a-z")
        self.write(self.repo / ".gitattributes", "*.txt filter=up\n", 0o644)
        self.hooks({".githooks/pre-push": self.says("owner"), ".githooks/x.txt": "abc\n"})
        wt = self.folder()
        self.assertEqual((wt / ".githooks/x.txt").read_text(), "ABC\n")
        self.refused(wt, "filter")

    def test_a_folder_that_is_spelled_otherwise_than_the_setting_says(self):
        """On a disk that does not mind case, such a setting finds the folder all the same."""
        self.husky()
        real = os.listdir

        def listdir(path="."):
            return [x.replace(".husky", ".Husky") for x in real(path)]

        with unittest.mock.patch.object(os, "listdir", listdir):
            self.assertIn("spelled", self.s.runners.unfit_hooks(self.s, str(self.repo)))
            self.refused(self.folder(), "spelled")

    def test_a_crash_at_any_step_ends_well(self):
        """The machine stops: after the n-th operation on the disk no other one is done, not even to tidy up."""
        self.husky()
        (self.repo / "more").mkdir()
        wt = self.folder()
        self.write(wt / ".husky/_/mine", "bot\n", 0o644)
        self.write(wt / ".husky/_/h", "bots\n", 0o644)
        self.write(wt / ".husky/own/deep", "bot\n", 0o644)
        before = self.files(wt)
        project = self.s.projects()["p"]
        names = [(os, x) for x in ("mkdir", "rename", "replace", "symlink", "unlink", "rmdir")] + [(shutil, "copyfile")]

        class Dead(BaseException):
            pass

        def run(limit, work):
            done = []

            def stops(real):
                def step(*a, **k):
                    if len(done) >= limit:
                        raise Dead
                    done.append(1)
                    return real(*a, **k)

                return step

            patches = [unittest.mock.patch.object(m, x, stops(getattr(m, x))) for m, x in names]
            for p in patches:
                p.start()
            try:
                work()
                return False
            except Dead:
                return True
            finally:
                for p in reversed(patches):
                    p.stop()

        def gate():
            with self.s.runners.in_place(self.s, project, wt, ".husky/_"):
                self.assertEqual((wt / ".husky/_/pre-push").read_text(), SHIM)

        restore = lambda: self.s.steps.restore(self.s, wt)  # noqa: E731
        for limit in range(200):
            with self.subTest(limit):
                crashed = run(limit, gate)
                if crashed:
                    run(limit // 2, restore)  # stopped again while it is put right
                    restore()
                self.assertEqual(self.files(wt), before)
                self.assertEqual(list(wt.parent.glob("*.aside")), [])
            if not crashed:
                break
        self.assertGreater(limit, 8)
        self.assertLess(limit, 199)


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

    def test_a_gate_that_reads_commits_is_the_bots_to_fix(self):
        self.husky(self.says("owner", 'read -r a new b c; ! git log --format=%s "origin/main..$new" | grep -q .'))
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


# a hook that says where it runs: Docker is fake, and sets `INSIDE` in a container
WHERE = 'echo "where=${INSIDE:-outside}" >> @OUT@'


class Boxed(Fake, without_tests(Steps)):
    """`"gate": true` in `container`: the gate runs in a container, like a check. Docker is fake, as in test_container.py."""

    def setUp(self):
        super().setUp()
        Fake.fake(self)  # `fake` is the folder of the fake `claude` here
        self.box()

    def box(self, **k):
        self.set(container={"image": "app:dev", "gate": True, **k})

    def where(self, more=""):
        """A hook that notes that it ran, and where."""
        return self.says("owner", WHERE.replace("@OUT@", shlex.quote(str(self.d / "where"))) + "\n" + more)

    def places(self):
        f = self.d / "where"
        return [x.split("=")[1] for x in f.read_text().split()] if f.exists() else []

    def hook(self, more=""):
        return self.write(self.repo / ".git/hooks/pre-push", self.where(more))

    def nothing_pushed(self):
        self.assertNotIn(self.branch, self.remote())

    def mounts(self, call):
        return [x for k, x in zip(call, call[1:]) if k == "--mount"]

    def usual(self, wt):
        """What every command in a container gets."""
        git = os.path.realpath(self.repo / ".git")
        return [
            f"type=bind,source={wt}.box,target={wt}",
            f"type=bind,source={wt}/.git,target={wt}/.git,readonly",
            f"type=bind,source={git},target={git},readonly",
        ]

    def test_the_gate_runs_in_a_container_and_the_push_runs_no_hook(self):
        self.husky(self.where())
        for seen, i in ((True, "x"), (False, "y")):  # also where no bot with a sandbox has worked
            with self.subTest(seen=seen):
                wt = self.folder(i, seen=seen)
                why, code, out = self.push(wt)
                self.assertEqual((why, code), ("", 0), out)
                self.assertIn(self.branch, self.remote())
        self.assertEqual((self.ran(), self.places()), (["owner"] * 2, ["yes"] * 2))
        self.assertEqual(len(self.calls()), 2)
        a = self.calls()[-1]
        self.assertEqual(self.mounts(a), self.usual(wt))
        self.assertEqual([b for x, b in zip(a, a[1:]) if x == "--network"], ["none"])
        self.assertEqual(a[-5:-2], ["--entrypoint", "sh", "app:dev"])

    def test_without_the_gate_setting_all_is_as_before(self):
        self.hook()
        real = subprocess.run
        for gate, i in (({}, "a"), ({"gate": False}, "b")):
            with self.subTest(gate):
                self.set(container={"image": "app:dev", **gate})
                wt, done = self.folder(i, seen=False), []

                def run(cmd, **k):
                    done.append(cmd)
                    return real(cmd, **k)

                with unittest.mock.patch.object(subprocess, "run", run):
                    why, code, out = self.push(wt)
                self.assertEqual((why, code), ("", 0), out)
                self.assertEqual(done, [["git", "push", "-u", "origin", self.branch]])
        self.assertEqual(self.push(self.folder("c"))[:2], ("", 0))  # where a bot worked, the gate is outside
        self.assertEqual(self.places(), ["outside"] * 3)
        self.assertFalse((self.bin / "calls").exists())

    def test_the_files_of_the_gate_are_yours_also_in_the_copy(self):
        self.husky(self.where())
        wt = self.folder()
        for f in (".husky/_/h", ".husky/_/pre-push"):
            self.write(wt / f, self.says("bot"))
        self.passes(wt)
        self.assertEqual(self.places(), ["yes"])
        self.write(wt / ".husky/pre-push", self.says("bot"))
        self.assertIn(".husky/pre-push in", self.push(wt)[0])

    def test_what_the_gate_writes_stays_in_the_copy(self):
        self.husky(self.where("echo x > wrote.txt; echo x >> app/a.txt"))
        wt = self.folder()
        before = self.files(wt)
        self.passes(wt)
        self.assertEqual(self.files(wt), before)

    def test_the_gate_gets_the_arguments_the_lines_and_the_variables_of_git(self):
        got = self.d / "got"
        record = RECORD.replace("@OUT@", shlex.quote(str(got)))
        self.write(self.repo / ".git/hooks/pre-push", record)
        wt = self.folder()
        subprocess.run(["git", "push", "--dry-run", "origin", self.branch], cwd=wt, env=self.s.ENV, capture_output=True)
        git = got.read_text().splitlines()
        got.unlink()
        self.assertEqual(self.push(wt)[:2], ("", 0))
        inside = got.read_text().splitlines()
        inside = [x.replace(f"{wt}.box", str(wt)) for x in inside]  # Docker mounts the copy at the path of the folder
        self.assertEqual(inside[:3], git[:3])  # how it is called, its arguments and its folder
        self.assertEqual(inside[3].split(" exec=")[0], git[3].split(" exec=")[0])  # GIT_DIR and GIT_PREFIX
        self.assertEqual(inside[5:], git[5:])  # the lines
        script = self.calls()[-1][-1]
        self.assertNotRegex(script, r"\bPATH=|GIT_EXEC_PATH")  # the image has its own
        for m in self.mounts(self.calls()[-1]):
            self.assertFalse(m.startswith(f"type=bind,source={self.s.ROOT}"), m)

    def test_a_url_loses_its_sign_in_part(self):
        secret = "hunter2" + "hunter2"
        seen = self.d / "args"
        self.hook(f'echo "$1 $2" >> {shlex.quote(str(seen))}')
        wt = self.folder()
        url = f"file://me:{secret}@localhost{self.d}/origin.git"
        self.sub("config", "remote.origin.url", url)
        self.assertEqual(self.push(wt)[:2], ("", 0))
        self.assertEqual(seen.read_text().split(), ["origin", f"file://localhost{self.d}/origin.git"])
        self.assertNotIn(secret, self.calls()[-1][-1])

    def test_a_hook_by_a_whole_path_elsewhere_is_mounted_alone_and_read_only(self):
        away = self.write(self.d / "away/pre-push", self.where())
        self.sub("config", "core.hooksPath", str(away.parent))
        wt = self.folder()
        self.passes(wt)
        self.assertEqual(self.places(), ["yes"])
        self.assertEqual(
            self.mounts(self.calls()[-1]), [*self.usual(wt), f"type=bind,source={away},target={away},readonly"]
        )

    def test_a_hook_in_the_git_folder_that_links_out_of_it_is_mounted_too(self):
        away = self.write(self.d / "away/gate.sh", self.where())
        (self.repo / ".git/hooks/pre-push").symlink_to(away)
        wt = self.folder()
        self.passes(wt)
        self.assertEqual(
            self.mounts(self.calls()[-1]), [*self.usual(wt), f"type=bind,source={away},target={away},readonly"]
        )

    def test_a_hook_that_docker_could_misread_is_for_you(self):
        away = self.write(self.d / "a,b/pre-push", self.where())
        self.sub("config", "core.hooksPath", str(away.parent))
        why, _, _ = self.push(self.folder())
        self.assertIn("cannot be given to a container", why)
        self.assertIn("So nothing is pushed", why)
        self.nothing_pushed()
        self.assertEqual((self.ran(), self.calls()), ([], []))

    def test_a_container_that_cannot_do_its_work_pushes_nothing_and_runs_nothing_outside(self):
        self.hook()
        wt = self.folder()
        for flag, waits, said in (
            ("off", "docker", "Docker is not running"),
            ("no-image", "container", "is not on this computer"),
            ("no-sh", "", "did not run to its end"),
        ):
            with self.subTest(flag):
                self.flag(flag, text="no such file")
                with self.assertRaises(self.c.Stopped) as x:
                    self.push(wt)
                self.assertEqual(x.exception.waits, waits)
                self.assertIn(said, str(x.exception))
                self.flag(flag, False)
        for gate in ("yes", 0, None):
            with self.subTest(gate=gate):
                self.box(gate=gate)
                with self.assertRaises(self.c.Stopped) as x:
                    self.push(wt)
                self.assertIn("gate", str(x.exception))
        self.assertEqual(self.ran(), [])
        self.nothing_pushed()

    def test_a_gate_that_fails_runs_once_more_without_the_change_also_in_a_container(self):
        self.hook("echo NEEDS-MORE; command -v no-such-program")
        wt = self.folder()
        why, r, failed = self.s.runners.push(self.s, self.s.projects()["p"], wt, ["origin", self.branch], 60, True)
        self.assertTrue(failed)
        self.assertIn("also without this change", why)
        self.assertIn("It ran in the container", why)
        self.assertNotIn("token", why + r.stderr)
        self.assertIn("by itself, in the container", r.stderr)
        self.assertEqual((self.places(), len(self.calls())), (["yes"] * 2, 2))
        self.nothing_pushed()

    def test_a_gate_that_the_change_fails_is_the_bots(self):
        self.hook("test ! -e app/x/new.txt")
        wt = self.folder()
        why, r, failed = self.s.runners.push(self.s, self.s.projects()["p"], wt, ["origin", self.branch], 60, True)
        self.assertEqual((why, failed, r.returncode), ("", True, 1))
        self.assertIn("in the container", r.stderr)
        self.nothing_pushed()

    def kill_the_gate(self):
        """Somebody kills its container, once: not the short try before it."""
        real = self.c.begin
        self.c.begin = lambda *a: (real(*a), self.flag("killed"))

    def test_a_gate_that_is_killed_runs_once_more(self):
        self.hook()
        self.kill_the_gate()
        self.passes(self.folder(), ran=("owner", "owner"))

    def test_one_time_limit_holds_for_both_runs_of_a_killed_gate(self):
        self.hook("sleep 3")
        wt = self.folder()
        self.kill_the_gate()
        why, code, out = self.push(wt, timeout=5)
        self.assertEqual((why, code), ("", 124), out)
        self.nothing_pushed()

    def test_publish_waits_for_docker_and_loses_no_attempt(self):
        self.husky(self.where())
        self.box()
        self.publish()
        wt = self.repo / ".worktrees/swarm-x"
        self.assertEqual((self.job().get("ok"), self.places()), (True, ["yes"]), (self.job(), self.logs()))
        real = self.c.begin
        for flag, waits in (("off", "docker"), ("no-sh", "")):
            with self.subTest(flag):
                (self.d / "where").unlink(missing_ok=True)
                before = self.remote()

                def begin(*a, flag=flag):  # Docker goes away after the proof, before the gate
                    self.c.begin = lambda *b: (self.flag(flag, text="no such file"), real(*b))

                self.c.begin = lambda *a: (begin(), real(*a))
                self.sub("commit", "-qm", "more", "--allow-empty", cwd=wt)
                sha = self.sub("rev-parse", "HEAD", cwd=wt).strip()
                self.s.save(self.s.ROOT / "jobs/p-x-verify.json", {"ok": True, "sha": sha})
                self.s.do_publish("p", "x")
                self.c.begin = real
                job = self.job()
                self.assertEqual((job["ok"], job["infra"], job["keep"], job["waits"]), (False, True, True, waits), job)
                self.assertEqual((self.places(), self.remote()), ([], before))
                self.flag(flag, False)

    def local(self):
        """A project with no GitHub, whose item is to be merged."""
        self.husky(self.where())
        self.box()
        self.publish()
        wt = self.repo / ".worktrees/swarm-x"
        self.set(local=True, auto=True)
        sha = self.sub("rev-parse", "HEAD", cwd=wt).strip()
        self.s.save(self.s.ROOT / "jobs/p-x-publish.json", {"ok": True, "sha": sha, "url": "branch x"})
        (self.d / "where").unlink()
        spawned = []
        self.s.spawn = lambda *a: spawned.append(a) or 0
        self.st["items"]["p/x"].update(state="merging", pid=0)
        return spawned

    def test_the_push_to_main_waits_for_docker_and_goes_on_by_itself(self):
        spawned = self.local()
        before = self.remote()
        self.flag("off")
        self.s.do_merge("p", "x")
        job = self.job("merge")
        self.assertEqual((job["ok"], job["waits"], job["unpushed"]), (False, "docker", True), job)
        self.assertEqual((self.places(), self.remote()), ([], before))
        with unittest.mock.patch.object(self.s, "docker_up", lambda: False):
            self.tick()
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["why"]), ("merging", "waiting for Docker to start"))
        self.flag("off", False)
        self.tick()
        self.assertIn(("merge", "p", "x"), spawned)
        self.assertEqual(e["state"], "merging")
        self.s.do_merge("p", "x")
        self.assertTrue(self.job("merge").get("ok"), self.job("merge"))
        self.assertEqual(self.places(), ["yes"])

    def test_a_container_that_cannot_start_at_the_push_to_main_costs_no_builder(self):
        self.local()
        before = self.remote()
        self.flag("no-sh", text="no such file")
        self.s.do_merge("p", "x")
        said = " ".join(self.tick())
        e = self.st["items"]["p/x"]
        self.assertEqual((e["state"], e["recheck"], e["attempt"]), ("parked", True, 1), e)
        self.assertIn("x is not pushed: the container did not run", said)
        self.assertEqual(self.remote(), before)


if __name__ == "__main__":
    unittest.main()
