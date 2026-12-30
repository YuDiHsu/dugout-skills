#!/usr/bin/env python3
"""Tests for deletes in the other git worktrees of the project's repository, with real repositories in a temporary folder.

Run:  python test_dc_worktrees.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dc_testlib import DEMO, classify, dc, remove_tree
from dc_rules import fs, hcsend, worktrees


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class WorktreeTests(unittest.TestCase):
    """main (the project), its worktrees wt and main/nested, and strangers next to them: wt-not (a plain folder), other
    (another repository) and swapped (a worktree whose folder another repository took)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="dr-worktrees-")))
        cls.main, cls.wt = cls.base / "main", cls.base / "wt"
        for repo in (cls.main, cls.base / "other"):
            cls.init(repo)
        for folder in (cls.wt, cls.main / "nested", cls.base / "swapped"):
            cls.git(cls.main, "worktree", "add", "-q", "--detach", str(folder))
        remove_tree(cls.base / "swapped")
        cls.init(cls.base / "swapped")
        (cls.base / "wt-not").mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        remove_tree(cls.base)

    @classmethod
    def init(cls, repo: Path) -> None:
        (repo / "sub").mkdir(parents=True)
        (repo / "sub" / "x.txt").write_text("x", encoding="utf-8")
        for project in (repo, repo / "sub"):
            (project / dc.ADAPTER_REL).parent.mkdir(parents=True)
            (project / dc.ADAPTER_REL).write_text("x", encoding="utf-8")
        cls.git(repo, "init", "-q")
        cls.git(repo, "add", ".")
        cls.git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")

    @staticmethod
    def git(repo: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    def setUp(self) -> None:
        # the repositories lie in the temp folder, where every delete passes: the tests look past that rule
        patched = mock.patch.object(fs, "_in_temp", return_value=False)
        patched.start()
        self.addCleanup(patched.stop)
        self.ad = dc.validate_adapter({**DEMO, "filesystem": {"protected_paths": ["data/raw"], "scratch_paths": ["tmp"]}})

    def link(self, at: Path, to: Path) -> None:
        """A folder link: a junction on Windows, which needs no privilege."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
        else:
            at.symlink_to(to, target_is_directory=True)
        self.addCleanup(at.rmdir if os.name == "nt" else at.unlink)

    def found(self, path: object, root: Path | None = None, before: str = "") -> tuple:
        shown = path.as_posix() if isinstance(path, Path) else path
        res = dc.classify("bash", f"{before}rm -rf {shown}", self.ad, root or self.main)
        return res["decision"], res["rules"]

    def test_a_path_inside_another_worktree_is_read_like_one_of_the_project(self) -> None:
        judged, asked = ("judge", ["fs-project-delete"]), ("ask", ["fs-protected"])
        self.assertEqual(self.found(self.wt / "src"), judged)
        self.assertEqual(self.found("../wt/src"), judged)
        self.assertEqual(self.found("src", before="cd ../wt && "), judged)
        self.assertEqual(self.found(self.wt / "src*"), judged)
        self.assertEqual(self.found(self.wt / "tmp" / "x")[0], "allow")
        self.assertEqual(self.found(self.wt / "src" / "__pycache__")[0], "allow")
        self.assertEqual(self.found(self.wt / "data" / "raw" / "x"), asked)
        self.assertEqual(self.found(self.wt / "data"), asked)
        self.assertEqual(self.found(self.wt / ".git"), ("ask", ["fs-git"]))
        self.assertEqual(dc.classify("eval", f"shutil.rmtree({(self.wt / 'src').as_posix()!r})", self.ad, self.main)["decision"], "judge")

    def test_a_worktree_itself_its_parents_and_strangers_stay_with_the_owner(self) -> None:
        for path in (
            self.wt, f"{self.wt.as_posix()}/", f"{self.wt.as_posix()}/.", self.base, f"{self.base.as_posix()}/*", f"{self.base.as_posix()}/w*",
            f"{self.wt.as_posix()}/*", self.base / "wt-not" / "x", self.base / "other" / "sub", self.base / "swapped" / "sub",
            "../wt/../other/sub", "../wt/../wt-not/x", "../wt/src/../../other/sub",
        ):
            with self.subTest(path=str(path)):
                self.assertEqual(self.found(path)[0], "ask")
        self.assertEqual(self.found(".", before="cd ../wt && ")[0], "ask")

    def test_a_whole_worktree_and_the_repository_are_never_handed_to_the_judge(self) -> None:
        ad = {**self.ad, "judge_instead_of_ask": ["fs-outside"]}
        for path, root in (
            (self.wt, self.main), (self.base, self.main), (f"{self.base.as_posix()}/w*", self.main), (self.wt / ".git", self.main),
            (self.main, self.wt), (self.main / ".git", self.wt), (self.main / ".git" / "objects", self.wt), (self.main, self.main / "sub"),
            ("..", self.main), (self.wt / "sub" / ".git", self.main),
        ):
            shown = path.as_posix() if isinstance(path, Path) else path
            res = dc.classify("bash", f"rm -rf {shown}", ad, root, strict_judge=True)
            with self.subTest(path=shown, root=root.name):
                self.assertEqual(res["decision"], "ask", res["rules"])
                self.assertLessEqual(set(res["rules"]), {"fs-project", "fs-git"})
        res = dc.classify("bash", f"rm -rf {(self.base / 'other').as_posix()}", ad, self.main, strict_judge=True)
        self.assertEqual(res["decision"], "judge")  # a stranger next to them is the listed rule's
        with mock.patch.object(Path, "home", return_value=self.base):
            self.assertEqual(dc.classify("bash", "rm -rf ~/wt", ad, self.main, strict_judge=True)["rules"], ["fs-project"])

    def test_a_link_out_of_a_worktree_or_the_project_asks(self) -> None:
        for folder in (self.wt, self.main):
            self.link(folder / "out", self.base / "other")
            with self.subTest(folder=folder.name):
                self.assertEqual(self.found(folder / "out" / "sub"), ("ask", ["fs-outside"]))
                self.assertEqual(self.found(folder / "sub" / "x")[0], "judge")
        self.link(self.wt / "g", self.main / ".git")
        self.assertEqual(self.found(self.wt / "g" / "objects"), ("ask", ["fs-git"]))
        self.link(self.main / "tmp", self.base / "wt-not")  # a scratch folder that is a link
        self.assertEqual(self.found("tmp/x"), ("ask", ["fs-outside"]))

    @unittest.skipUnless(os.name == "nt", "short names are Windows'")
    def test_the_git_folder_under_its_short_name_asks(self) -> None:
        if not (self.main / "GIT~1" / "HEAD").exists():
            self.skipTest("this drive makes no short names")
        for root in (self.wt, self.main):
            self.assertEqual(self.found(self.main / "GIT~1" / "objects", root), ("ask", ["fs-git"]))

    def test_a_folder_registered_by_hand_or_without_the_adapter_is_no_worktree(self) -> None:
        photos, added = self.base / "photos", self.base / "added"
        photos.mkdir()
        self.git(self.main, "worktree", "add", "-q", "--detach", str(added))
        self.assertEqual(self.found(added / "tmp" / "x")[0], "allow")
        (added / ".git").replace(photos / ".git")
        (self.main / ".git" / "worktrees" / "added" / "gitdir").write_text((photos / ".git").as_posix() + "\n", encoding="utf-8")
        listed = subprocess.run(["git", "-C", str(self.main), "worktree", "list"], check=True, capture_output=True, text=True, encoding="utf-8").stdout
        self.assertIn("photos", listed)
        for path in ("album", "tmp/x"):
            self.assertEqual(self.found(photos / path), ("ask", ["fs-outside"]))
        (photos / dc.ADAPTER_REL).mkdir(parents=True)  # a folder of that name is no adapter
        self.assertEqual(self.found(photos / "album"), ("ask", ["fs-outside"]))

    def test_a_glob_that_can_match_a_link_asks(self) -> None:
        for folder in (self.wt, self.main):
            self.link(folder / "sub" / "link", self.base / "other")
            for glob in ("sub/lin?/photos", "sub/l*", "s*/link/photos", "s*/*/photos", "sub/[l]ink/x"):
                with self.subTest(folder=folder.name, glob=glob):
                    self.assertEqual(self.found(f"{folder.as_posix()}/{glob}"), ("ask", ["fs-outside"]))
            for glob in ("sub/x*", "su?/x.txt", "sub/none/*"):
                with self.subTest(folder=folder.name, glob=glob):
                    self.assertEqual(self.found(f"{folder.as_posix()}/{glob}")[0], "judge")
            with mock.patch.object(worktrees.os, "scandir", side_effect=PermissionError):
                self.assertEqual(self.found(f"{folder.as_posix()}/sub/x*")[0], "ask")

    def test_registering_a_folder_as_a_worktree_asks(self) -> None:
        for cmd in (
            "git worktree repair", "git worktree repair ../photos", "git -C /srv/photos worktree repair", "git --no-pager -c x.y=z worktree repair /srv/photos",
            "git --config-env x.y=Z worktree repair", "cd /srv/photos && timeout 5 git worktree repair .", "bash -c 'git worktree repair /srv/photos'",
        ):
            with self.subTest(cmd=cmd):
                res = dc.classify("bash", cmd, self.ad, self.main)
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["git-worktree-repair"]))
        for cmd in ("git worktree list", "git worktree add ../w2", "git worktree move ../w2 ../repair"):
            self.assertEqual(dc.classify("bash", cmd, self.ad, self.main)["decision"], "allow")

    def test_variables_and_links_keep_their_own_rules(self) -> None:
        self.assertEqual(self.found("../wt/$X")[1], ["fs-variable"])
        self.assertEqual(self.found("../wt/tmp/l/../x", before="ln -s / ../wt/tmp/l && "), ("judge", ["fs-link"]))

    def test_from_a_linked_worktree_the_main_tree_is_another_worktree(self) -> None:
        for root in (self.wt, self.main / "nested"):
            with self.subTest(root=root.name):
                self.assertEqual(self.found(self.main / "src", root), ("judge", ["fs-project-delete"]))
                self.assertEqual(self.found(self.main / ".git" / "worktrees", root), ("ask", ["fs-git"]))
                self.assertEqual(self.found(self.main, root)[0], "ask")
        self.assertEqual(self.found(self.main / "nested", self.wt)[0], "ask")  # a worktree inside a worktree
        self.assertEqual(self.found(f"{self.main.as_posix()}/n*", self.wt)[0], "ask")
        self.assertEqual(self.found(self.main / "nested" / "src", self.wt)[0], "judge")

    def test_a_project_in_a_subfolder_owns_only_that_folder_of_a_worktree(self) -> None:
        root = self.main / "sub"
        self.assertEqual(self.found(self.wt / "sub" / "src", root)[0], "judge")
        self.assertEqual(self.found(self.wt / "sub", root), ("ask", ["fs-project"]))
        for path in (self.wt / "elsewhere", self.main / "elsewhere"):
            with self.subTest(path=str(path)):
                self.assertEqual(self.found(path, root), ("ask", ["fs-outside"]))

    def test_a_yes_for_a_worktree_is_none_for_the_project(self) -> None:
        def objects(path: object) -> list:
            return dc.classify("bash", f"rm -rf {path}", self.ad, self.main)["objects"]
        self.assertNotEqual(objects("data/raw"), objects("../wt/data/raw"))

    def test_an_agent_in_a_worktree_works_in_the_project(self) -> None:
        def agent(folder: Path) -> list:
            facts = {"address": "t1", "state": "live", "status": {"app": "omp", "state": "idle"}, "foreground": {"name": "omp", "argv": ["omp"], "cwd": str(folder)}}
            with mock.patch.object(hcsend, "terminal_facts", return_value=json.dumps(facts)):
                return classify("hc send t1 'deploy.sh --env prod'", root=self.main)["rules"]

        self.assertEqual([agent(f) for f in (self.main, self.main / "sub", self.wt, self.wt / "sub")], [[], [], [], []])
        for stranger in ("wt-not", "swapped"):
            self.assertEqual(agent(self.base / stranger), ["no-prod-deploy"], stranger)
        self.assertEqual(agent(self.base / "other"), ["no-prod-deploy"])

    def test_git_that_cannot_answer_leaves_the_owner(self) -> None:
        for answer in (None, (128, "")):
            with mock.patch.object(worktrees, "_git_run", return_value=answer):
                self.assertEqual(self.found(self.wt / "src"), ("ask", ["fs-outside"]))
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.base / "other" / ".git")}):
            self.assertEqual(self.found(self.wt / "src")[0], "ask")
        self.assertEqual(self.found(self.wt / "src", self.base / "wt-not")[0], "ask")  # the project is in no repository

    def test_git_is_asked_only_about_a_path_outside_the_project(self) -> None:
        with mock.patch.object(worktrees, "_git_run", side_effect=AssertionError("git was asked")):
            for path in ("src", self.main / "src", ".git", "$X/y", "/"):
                self.found(path)


if __name__ == "__main__":
    unittest.main()
