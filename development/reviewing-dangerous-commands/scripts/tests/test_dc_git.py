#!/usr/bin/env python3
"""Tests for deleting a branch git proves is already merged into a protected branch (real temporary repositories).

Run:  python test_dc_git.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dc_testlib import adapter_with, classify
from dc_rules import git as dc_git


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    run = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always", *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8")
    if run.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {run.stderr}")
    return run.stdout.strip()


def _commit(cwd: Path, name: str) -> None:
    (cwd / name).write_text(name, encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "commit", "-m", name)


@unittest.skipUnless(shutil.which("git"), "git is not on PATH")
class MergedBranchDeleteTests(unittest.TestCase):
    """A real repository with a bare remote. main is protected (DEMO also protects release/*); HEAD is a feature branch."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Path(tempfile.mkdtemp(prefix="dr-git-"))
        cls.remote = cls.base / "remote.git"
        cls.work = cls.base / "work"
        cls.other = cls.base / "other"
        cls.remote.mkdir()
        _git(cls.remote, "init", "--bare")
        _git(cls.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        cls.work.mkdir()
        _git(cls.work, "init")
        _git(cls.work, "checkout", "-B", "main")
        _git(cls.work, "remote", "add", "origin", str(cls.remote))
        _commit(cls.work, "c1")
        for name in ("merged-local", "merged-local2", "merged-remote", "stale"):  # each lands in main and is pushed
            _git(cls.work, "checkout", "-B", name, "main")
            _commit(cls.work, f"{name}.txt")
            _git(cls.work, "checkout", "main")
            _git(cls.work, "merge", "--no-ff", "-m", f"merge {name}", name)
        _git(cls.work, "push", "origin", "main", "merged-remote", "stale")
        _git(cls.work, "remote", "set-head", "origin", "main")
        _git(cls.work, "branch", "-D", "merged-remote")
        _git(cls.work, "checkout", "-B", "unmerged-local", "main")
        _commit(cls.work, "u1")
        _git(cls.work, "checkout", "-B", "inner", "main")
        _commit(cls.work, "i1")
        _git(cls.work, "checkout", "-B", "feat", "main")
        _git(cls.work, "merge", "--no-ff", "-m", "merge inner", "inner")  # inner is on HEAD (feat) only
        _git(cls.work, "push", "origin", "feat")
        # a second clone adds a commit to the remote's `stale` that this repository has not fetched
        _git(cls.base, "clone", str(cls.remote), str(cls.other))
        _git(cls.other, "checkout", "stale")
        _commit(cls.other, "s2")
        _git(cls.other, "push", "origin", "stale")
        cls.ad = adapter_with(git={"protected_branches": ["main", "release/*"]})

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, ignore_errors=True)

    def c(self, cmd: str, ad: dict | None = None) -> dict:
        return classify(cmd, adapter=ad or self.ad, root=self.work)

    def test_a_local_branch_merged_into_a_protected_branch_is_allowed(self) -> None:
        for cmd in ("git branch -D merged-local", "git branch -d --force merged-local", "git branch -D merged-local merged-local2", "git -c core.pager=cat branch -D merged-local"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))

    def test_an_unmerged_local_branch_stays_judged(self) -> None:
        res = self.c("git branch -D unmerged-local")
        self.assertEqual((res["decision"], res["rules"], res["objects"]), ("judge", ["git-branch-delete"], ["unmerged-local"]), res)

    def test_merged_only_into_the_current_branch_is_not_merged(self) -> None:
        self.assertEqual(_git(self.work, "rev-parse", "--abbrev-ref", "HEAD"), "feat")
        res = self.c("git branch -D inner")
        self.assertEqual((res["decision"], res["objects"]), ("judge", ["inner"]), res)

    def test_a_multi_branch_delete_lists_only_the_unmerged_ones(self) -> None:
        res = self.c("git branch -D merged-local unmerged-local inner")
        self.assertEqual((res["decision"], res["objects"]), ("judge", ["unmerged-local,inner"]), res)
        self.assertEqual(len(res["findings"]), 1, res)
        self.assertIn("not provably merged: unmerged-local, inner", res["reasons"][0])

    def test_a_missing_or_protected_local_branch_is_judged(self) -> None:
        for cmd in ("git branch -D no-such-branch", "git branch -D main", "git branch -D", "git branch -r -D origin/stale"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "judge", self.c(cmd))

    def test_a_remote_branch_merged_into_a_protected_branch_is_allowed(self) -> None:
        for cmd in ("git push origin --delete merged-remote", "git push origin :merged-remote", "git push origin --delete refs/heads/merged-remote", "git push -d origin merged-remote"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))

    def test_a_remote_branch_with_an_unfetched_commit_is_judged(self) -> None:
        real_tip = _git(self.work, "ls-remote", "origin", "refs/heads/stale").split()[0]
        self.assertNotEqual(real_tip, _git(self.work, "rev-parse", "origin/stale"), "the fixture's tracking ref is behind the remote")
        for cmd in ("git push origin --delete stale", "git push origin :stale"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"], res["objects"]), ("judge", ["git-delete-branch"], ["stale"]), res)

    def test_remote_branches_not_merged_or_not_there_are_judged(self) -> None:
        for cmd in ("git push origin --delete feat", "git push origin --delete no-such-branch", "git push origin --delete merged-remote feat"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "judge", self.c(cmd))
        res = self.c("git push origin --delete merged-remote stale")
        self.assertEqual(res["objects"], ["stale"], res)

    def test_the_reason_tells_to_fetch_when_the_branch_was_just_merged(self) -> None:
        hint = "fetch the remote first if the branch was just merged"
        res = self.c("git push origin --delete stale")
        self.assertEqual(res["reasons"], [f"git push deletes remote branch stale (not provably merged; {hint})"], res)
        res = self.c("git push origin --delete merged-remote stale")
        self.assertEqual(res["reasons"], [f"git push deletes remote branch merged-remote, stale (not provably merged: stale; {hint})"], res)
        self.assertNotIn(hint, self.c("git branch -D unmerged-local")["reasons"][0])  # a local delete has no remote to fetch

    def test_redirections_and_wrappers_do_not_change_the_merged_proof(self) -> None:
        for cmd in (
            "git push origin --delete merged-remote 2>&1 | tail -1", "timeout 60 git push origin --delete merged-remote 2>&1 | tail -1",
            "nice -n 5 git push origin :merged-remote > log.txt", "env -i git push origin --delete merged-remote 2>/dev/null",
            "timeout 60 git branch -D merged-local 2>&1", "nohup git branch -D merged-local &>log.txt",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))
        for cmd, rule, obj in (
            ("git push origin --delete feat 2>&1 | tail -1", "git-delete-branch", "feat"), ("timeout 60 git push origin --delete feat 2>&1 | tail -1", "git-delete-branch", "feat"),
            ("nice -n 5 git push origin :feat > log.txt", "git-delete-branch", "feat"), ("time git branch -D unmerged-local 2>&1", "git-branch-delete", "unmerged-local"),
        ):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"], res["objects"]), ("judge", [rule], [obj]), res)

    def test_only_a_configured_remote_name_is_asked(self) -> None:
        for cmd in (f"git push {self.remote.as_posix()} --delete merged-remote", "git push nowhere --delete merged-remote", "git push 'ext::sh -c id' --delete merged-remote"):
            with self.subTest(cmd=cmd):
                with mock.patch.object(dc_git, "_git_run", wraps=dc_git._git_run) as run:
                    self.assertEqual(self.c(cmd)["decision"], "judge")
                self.assertFalse([c for c in run.call_args_list if "ls-remote" in c.args[1]], run.call_args_list)

    def test_protected_branch_deletes_stay_blocked(self) -> None:
        for cmd in ("git push origin --delete main", "git push origin :main", "git push origin --delete release/1.0", "git push origin --delete merged-remote main"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("block", ["git-delete-protected"]), res)

    def test_the_repository_folder_is_the_tracked_one(self) -> None:
        self.assertEqual(self.c(f"cd {self.work.as_posix()} && git branch -D merged-local")["decision"], "allow")
        self.assertEqual(classify("git branch -D merged-local", adapter=self.ad, root=self.base)["decision"], "judge")  # not a repository
        self.assertEqual(classify(f"cd {self.other.as_posix()} && git branch -D merged-local", adapter=self.ad, root=self.work)["decision"], "judge")  # other has no such branch

    def test_an_unknown_folder_keeps_the_judge(self) -> None:
        for cmd in ("cd $X && git branch -D merged-local", "cd $X && git push origin --delete merged-remote", "cd - && git branch -D merged-local",
                    "git -C ../other branch -D merged-local", "git --git-dir=x branch -D merged-local", "{ cd ../other; git branch -D merged-local; }",
                    'bash -c "cd ../other && git branch -D merged-local"'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "judge", self.c(cmd))

    def test_git_that_cannot_answer_keeps_the_judge(self) -> None:
        cmds = ("git branch -D merged-local", "git push origin --delete merged-remote")
        for outcome in (None, (128, ""), (0, "")):
            with self.subTest(outcome=outcome), mock.patch.object(dc_git, "_git_run", return_value=outcome):
                for cmd in cmds:
                    self.assertEqual(self.c(cmd)["decision"], "judge", cmd)
        real = dc_git._git_run  # the listing works, only the ancestry question fails
        with mock.patch.object(dc_git, "_git_run", side_effect=lambda cwd, args, timeout: None if args[0] == "merge-base" else real(cwd, args, timeout)):
            for cmd in cmds:
                self.assertEqual(self.c(cmd)["decision"], "judge", cmd)

    def test_git_missing_or_slow_never_raises(self) -> None:
        with mock.patch.object(subprocess, "Popen", side_effect=FileNotFoundError("git")):
            self.assertIsNone(dc_git._git_run(str(self.work), ["status"], 1))
            self.assertEqual(self.c("git branch -D merged-local")["decision"], "judge")

        class Slow:
            killed = False

            def wait(self, timeout: float | None = None) -> int:
                if not self.killed:
                    raise subprocess.TimeoutExpired("git", timeout or 0)
                return -9

            def kill(self) -> None:
                self.killed = True

        with mock.patch.object(subprocess, "Popen", side_effect=lambda *a, **k: Slow()):
            self.assertIsNone(dc_git._git_run(str(self.work), ["status"], 1))
            self.assertEqual(self.c("git push origin --delete merged-remote")["decision"], "judge", self.c("git push origin --delete merged-remote"))

    def test_the_probe_stops_asking_once_its_time_is_spent(self) -> None:
        probe = dc_git._GitProbe(str(self.work))
        probe.left = 0
        self.assertIsNone(probe.run(["status"]))
        self.assertIsNone(probe.refs())




def _commit_as(cwd: Path, name: str, email: str) -> None:
    (cwd / name).write_text(name, encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "-c", "user.name=x", "commit", "-m", name, "--author", f"x <{email}>")


@unittest.skipUnless(shutil.which("git"), "git is not on PATH")
class GitFolderAndOwnBranchTests(unittest.TestCase):
    """`git -C <path>` names the repository; `git.own_branches_only` also needs every commit of the branch to be the owner's."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Path(tempfile.mkdtemp(prefix="dr-gitc-"))
        cls.remote = cls.base / "remote.git"
        cls.work = cls.base / "work"
        cls.remote.mkdir()
        _git(cls.remote, "init", "--bare")
        _git(cls.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        cls.work.mkdir()
        _git(cls.work, "init")
        _git(cls.work, "checkout", "-B", "main")
        _git(cls.work, "config", "user.email", "other@example.com")  # repository config is never the owner identity
        _git(cls.work, "remote", "add", "origin", str(cls.remote))
        _commit_as(cls.work, "c1", "me@example.com")
        for name, email in (("mine", "me@example.com"), ("theirs", "other@example.com"), ("mine-remote", "me@example.com"), ("theirs-remote", "other@example.com")):
            _git(cls.work, "checkout", "-B", name, "main")
            _commit_as(cls.work, f"{name}.txt", email)
            if name.startswith("mine"):
                _commit_as(cls.work, f"{name}2.txt", email)
            _git(cls.work, "checkout", "main")
            _git(cls.work, "merge", "--no-ff", "-m", f"merge {name}", name)  # the merge commit is mine either way
        # a branch whose second commit is someone else's, fast-forwarded into main
        _git(cls.work, "checkout", "-B", "mixed", "main")
        _commit_as(cls.work, "m1", "me@example.com")
        _commit_as(cls.work, "m2", "other@example.com")
        _git(cls.work, "checkout", "main")
        _git(cls.work, "merge", "--ff-only", "mixed")
        _git(cls.work, "checkout", "-B", "noemail", "main")  # a commit with an empty author email, merged
        (cls.work / "n1").write_text("n", encoding="utf-8")
        _git(cls.work, "add", "n1")
        env = {**os.environ, "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "me@example.com"}
        subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "n1"], cwd=cls.work, env=env, check=True, capture_output=True)
        _git(cls.work, "checkout", "main")
        _git(cls.work, "merge", "--no-ff", "-m", "merge noemail", "noemail")
        _git(cls.work, "push", "origin", "main", "mine-remote", "theirs-remote")
        _git(cls.work, "remote", "set-head", "origin", "main")
        for b in ("mine-remote", "theirs-remote"):
            _git(cls.work, "branch", "-D", b)
        _git(cls.work, "checkout", "-B", "unmerged", "main")
        _commit_as(cls.work, "u1", "me@example.com")
        cls.ad = adapter_with(git={"protected_branches": ["main"]})
        cls.own = adapter_with(git={"protected_branches": ["main"], "own_branches_only": True, "owner_emails": ["ME@example.com"]})
        cls.no_owner = adapter_with(git={"protected_branches": ["main"], "own_branches_only": True})
        cls.w = cls.work.as_posix()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, ignore_errors=True)

    def c(self, cmd: str, ad: dict | None = None, root: Path | None = None) -> dict:
        return classify(cmd, adapter=ad or self.ad, root=root or self.base)

    def test_dash_c_reaches_a_merged_local_and_remote_branch(self) -> None:
        for cmd in (f"git -C {self.w} branch -D mine", "git -C work branch -D theirs", f"git -C {self.w} -C . branch -D mine",
                    f"git -C {self.w} push origin --delete mine-remote", "git -C work push origin :theirs-remote", f"git -C {self.base.as_posix()} -C work branch -D mine"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))

    def test_dash_c_keeps_the_judge_for_unmerged_or_unknown_folders(self) -> None:
        for cmd in (f"git -C {self.w} branch -D unmerged", f"git -C {self.w} push origin --delete unmerged", "git -C work/nope branch -D mine",
                    "git -C $X branch -D mine", f"git --git-dir={self.w}/.git branch -D mine", f"git --work-tree={self.w} branch -D mine"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "judge", self.c(cmd))

    def test_another_authors_merged_branch_is_judged_with_the_reason(self) -> None:
        for cmd in (f"git -C {self.w} branch -D theirs", f"git -C {self.w} push origin --delete theirs-remote"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd, self.own)
                self.assertEqual(res["decision"], "judge", res)
                self.assertIn("author other@example.com is not you", res["reasons"][0])
                self.assertIn("theirs", res["reasons"][0])

    def test_a_branch_with_one_foreign_commit_is_judged_even_when_fast_forwarded(self) -> None:
        res = self.c(f"git -C {self.w} branch -D mixed", self.own)
        self.assertEqual((res["decision"], res["objects"]), ("judge", ["mixed"]), res)
        self.assertIn("author other@example.com is not you", res["reasons"][0])
        self.assertEqual(self.c(f"git -C {self.w} branch -D mixed")["decision"], "allow")

    def test_own_branches_are_allowed_and_unmerged_ones_say_not_merged(self) -> None:
        for cmd in (f"git -C {self.w} branch -D mine", f"git -C {self.w} push origin --delete mine-remote"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd, self.own)["decision"], "allow", self.c(cmd, self.own))
        res = self.c(f"git -C {self.w} branch -D mine unmerged", self.own)
        self.assertEqual(res["objects"], ["unmerged"], res)
        self.assertIn("not provably merged: unmerged", res["reasons"][0])

    def test_an_empty_owner_list_keeps_the_judge_and_repository_config_is_ignored(self) -> None:
        res = self.c(f"git -C {self.w} branch -D mine", self.no_owner)
        self.assertEqual(res["decision"], "judge", res)
        self.assertIn("git.owner_emails is empty", res["reasons"][0])
        # the repository says other@example.com is the user: that makes "theirs" no more the owner's
        self.assertEqual(self.c(f"git -C {self.w} branch -D theirs", self.own)["decision"], "judge")

    def test_an_empty_author_email_is_never_the_owner(self) -> None:
        res = self.c(f"git -C {self.w} branch -D noemail", self.own)
        self.assertEqual(res["decision"], "judge", res)
        self.assertIn("author (empty) is not you", res["reasons"][0])
        self.assertEqual(self.c(f"git -C {self.w} branch -D noemail")["decision"], "allow")

    def test_an_empty_dash_c_value_is_a_no_op(self) -> None:
        for cmd in (f'cd {self.w} && git -C "" branch -D mine', f"cd {self.w} && git -C '' branch -D mine"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))
        self.assertEqual(self.c(f'cd {self.w} && git -C "" branch -D unmerged')["decision"], "judge")

    def test_writing_a_protected_ref_is_judged(self) -> None:
        for cmd in (f"git -C {self.w} update-ref refs/remotes/origin/main HEAD", f"git -C {self.w} update-ref refs/heads/main HEAD",
                    f"git -C {self.w} fetch origin x:refs/remotes/origin/main", f"git -C {self.w} fetch origin +x:refs/heads/main"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual(res["decision"], "judge", res)
        self.assertEqual(self.c(f"git -C {self.w} fetch origin")["decision"], "allow")
        self.assertEqual(self.c(f"git -C {self.w} update-ref refs/heads/feature HEAD")["decision"], "allow")

    def test_git_dir_in_the_environment_makes_the_folder_unknown(self) -> None:
        for cmd in (f"cd {self.w} && GIT_DIR=x git branch -D mine", f"cd {self.w} && export GIT_DIR=x && git branch -D mine",
                    f"cd {self.w} && env GIT_WORK_TREE=x git branch -D mine"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "judge", self.c(cmd))

    def test_a_rename_before_the_delete_keeps_the_judge(self) -> None:
        for cmd in (f"cd {self.w} && git branch -m unmerged mine && git branch -D mine", f"cd {self.w} && git branch -M unmerged mine; git branch -D mine"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual(res["decision"], "judge", res)
                self.assertIn("renamed or moved earlier", res["reasons"][0])
        self.assertEqual(self.c(f"cd {self.w} && git branch -m unmerged other && git branch -D mine")["decision"], "allow")

    def test_own_branches_only_must_be_a_boolean(self) -> None:
        with self.assertRaises(Exception):
            adapter_with(git={"protected_branches": ["main"], "own_branches_only": "yes"})
        with self.assertRaises(Exception):
            adapter_with(git={"protected_branches": ["main"], "owner_emails": ["not an email"]})


if __name__ == "__main__":
    unittest.main()
