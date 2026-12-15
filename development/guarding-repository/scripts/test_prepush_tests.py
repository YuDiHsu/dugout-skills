#!/usr/bin/env python3
"""Tests for prepush_tests.py (Python 3.9+, standard library only).

Run:  python test_prepush_tests.py            (all tests)
      python test_prepush_tests.py -v         (one line per test)
Every test builds a throwaway git repository in a temporary folder and touches nothing else. Exit status 0 all
passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepush_tests as pp  # noqa: E402

SCRIPT = HERE / "prepush_tests.py"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args], cwd=str(root), env=GIT_ENV,
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class RepoCase(unittest.TestCase):
    """A repository with a base commit; push(...) adds a commit that changes the given files."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="prepush-test-")
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self.root = Path(self._tmp).resolve()
        git(self.root, "init", "-q")
        write(self.root, "src/app.py", "x = 1\n")
        write(self.root, "README.md", "# demo\n")
        write(self.root, ".gitignore", "ignored.log\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")
        self.base = git(self.root, "rev-parse", "HEAD")

    def push(self, *files: str) -> str:
        """Commit a change to each file; returns the new head."""
        for f in files:
            write(self.root, f, f"changed {f}\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "change " + ",".join(files))
        return git(self.root, "rev-parse", "HEAD")

    def choose(self, head: str, **kw):
        return pp.choose(self.root, self.base, head, **kw)[0]


class SelectionTests(RepoCase):
    def test_docs_only_runs_nothing(self):
        head = self.push("README.md", "docs/guide/intro.txt")
        self.assertEqual(self.choose(head), "none")

    def test_custom_docs_globs_replace_the_defaults(self):
        head = self.push("notes/a.txt")
        self.assertEqual(self.choose(head), "full")
        self.assertEqual(self.choose(head, docs=["notes/*"]), "none")

    def test_one_code_file_among_docs_is_not_docs_only(self):
        head = self.push("README.md", "src/app.py")
        self.assertEqual(self.choose(head), "full")

    def test_content_that_passed_the_whole_suite_runs_nothing(self):
        head = self.push("src/app.py")
        self.assertEqual(self.choose(head), "full")
        pp.record_passed(git(self.root, "rev-parse", head + "^{tree}"), self.root)
        self.assertEqual(self.choose(head), "passed")

    def test_a_recorded_tree_does_not_cover_other_content(self):
        head = self.push("src/app.py")
        pp.record_passed(git(self.root, "rev-parse", head + "^{tree}"), self.root)
        later = self.push("src/other.py")
        self.assertEqual(pp.choose(self.root, head, later)[0], "full")

    def test_passed_content_is_found_from_a_sub_folder(self):
        head = self.push("src/app.py")
        pp.record_passed(git(self.root, "rev-parse", head + "^{tree}"), self.root / "src")
        self.assertEqual(self.choose(head), "passed")

    def test_fast_when_no_slow_path_changed(self):
        head = self.push("src/app.py")
        self.assertEqual(self.choose(head, slow_paths=["infra/*"], fast_args=["-m", "not slow"]), "fast")

    def test_slow_path_change_runs_everything(self):
        head = self.push("src/app.py", "infra/deploy.cfg")
        self.assertEqual(self.choose(head, slow_paths=["infra/*"], fast_args=["-m", "not slow"]), "full")

    def test_no_fast_args_means_full(self):
        head = self.push("src/app.py")
        self.assertEqual(self.choose(head, slow_paths=["infra/*"]), "full")

    def test_passed_wins_over_fast(self):
        head = self.push("src/app.py")
        pp.record_passed(git(self.root, "rev-parse", head + "^{tree}"), self.root)
        self.assertEqual(self.choose(head, slow_paths=["infra/*"], fast_args=["-q"]), "passed")

    def test_zero_missing_or_unknown_refs_run_everything(self):
        head = self.push("README.md")
        zero = "0" * 40
        for from_ref, to_ref in [(zero, head), (self.base, zero), (None, head), (self.base, None), ("", head),
                                 ("deadbeef" * 5, head), (self.base, "deadbeef" * 5)]:
            path, _, files = pp.choose(self.root, from_ref, to_ref)
            self.assertEqual((path, files), ("full", None), (from_ref, to_ref))

    def test_a_folder_that_is_not_a_repository_runs_everything(self):
        with tempfile.TemporaryDirectory() as d:
            path, _, files = pp.choose(Path(d), self.base, self.base)
            self.assertEqual((path, files), ("full", None))

    def test_missing_git_runs_everything(self):
        head = self.push("README.md")
        old = os.environ["PATH"]
        os.environ["PATH"] = ""
        try:
            self.assertEqual(self.choose(head), "full")
        finally:
            os.environ["PATH"] = old


class RecordTests(RepoCase):
    def test_worktree_tree_sees_untracked_files_not_ignored_ones_and_keeps_the_index(self):
        clean = pp.worktree_tree(self.root)
        self.assertEqual(clean, git(self.root, "rev-parse", "HEAD^{tree}"))
        write(self.root, "ignored.log", "noise\n")
        self.assertEqual(pp.worktree_tree(self.root), clean)
        write(self.root, "new.py", "y = 2\n")
        self.assertNotEqual(pp.worktree_tree(self.root), clean)
        self.assertEqual(git(self.root, "status", "--porcelain"), "?? new.py")

    def test_unchanged_content_is_recorded(self):
        start = pp.worktree_tree(self.root)
        self.assertTrue(pp.record_if_unchanged(start, self.root))
        self.assertIn(start, pp.passed_trees(self.root))

    def test_a_change_during_the_run_is_not_recorded(self):
        start = pp.worktree_tree(self.root)
        write(self.root, "src/app.py", "x = 2\n")  # edited while the suite ran
        self.assertFalse(pp.record_if_unchanged(start, self.root))
        self.assertNotIn(start, pp.passed_trees(self.root))
        self.assertNotIn(pp.worktree_tree(self.root), pp.passed_trees(self.root))

    def test_a_new_file_during_the_run_is_not_recorded(self):
        start = pp.worktree_tree(self.root)
        write(self.root, "extra.py", "z = 3\n")
        self.assertFalse(pp.record_if_unchanged(start, self.root))

    def test_only_the_newest_trees_are_kept_and_a_repeat_moves_to_the_end(self):
        for i in range(5):
            pp.record_passed(f"{i:040d}", self.root, keep=3)
        self.assertEqual(sorted(pp.passed_trees(self.root)), [f"{i:040d}" for i in (2, 3, 4)])
        pp.record_passed(f"{2:040d}", self.root, keep=3)
        pp.record_passed(f"{9:040d}", self.root, keep=3)
        self.assertEqual(sorted(pp.passed_trees(self.root)), [f"{i:040d}" for i in (2, 4, 9)])

    def test_the_default_keeps_fifty(self):
        for i in range(60):
            pp.record_passed(f"{i:040d}", self.root)
        trees = pp.passed_trees(self.root)
        self.assertEqual(len(trees), 50)
        self.assertIn(f"{59:040d}", trees)
        self.assertNotIn(f"{9:040d}", trees)

    def test_the_passed_file_is_in_the_git_directory_not_the_worktree(self):
        pp.record_passed("a" * 40, self.root)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        self.assertTrue((self.root / ".git" / pp.DEFAULT_NAME).exists())

    def test_passed_trees_of_a_non_repository_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(pp.passed_trees(Path(d)), set())


class CommandLineTests(RepoCase):
    def run_cli(self, *args: str, head: str):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pp.main(["--root", str(self.root), "--from", self.base, "--to", head, *args])
        return code, out.getvalue()

    def test_the_path_line_comes_first_and_dry_run_runs_nothing(self):
        head = self.push("src/app.py")
        marker = self.root / "ran.txt"
        cmd = f'python -c "open(r\'{marker}\', \'w\', encoding=\'utf-8\').close()"'
        code, out = self.run_cli("--dry-run", "--command", cmd, head=head)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("PREPUSH path=full"), out)
        self.assertFalse(marker.exists())

    def test_docs_only_runs_no_command(self):
        head = self.push("README.md")
        code, out = self.run_cli("--command", "python -c \"raise SystemExit(7)\"", head=head)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("PREPUSH path=none"), out)

    def test_full_runs_the_command_and_returns_its_status(self):
        head = self.push("src/app.py")
        code, out = self.run_cli("--command", "python -c \"raise SystemExit(7)\"", head=head)
        self.assertEqual(code, 7)
        self.assertTrue(out.startswith("PREPUSH path=full"), out)

    def test_fast_passes_the_fast_arguments_and_full_does_not(self):
        probe = self.root / "args.txt"
        cmd = f"python -c \"import sys; open(r'{probe}', 'w', encoding='utf-8').write(' '.join(sys.argv[1:]))\""
        head = self.push("src/app.py")
        code, _ = self.run_cli("--command", cmd, "--slow-paths", "infra/*", "--fast-args", '-m "not slow"', head=head)
        self.assertEqual((code, probe.read_text(encoding="utf-8")), (0, "-m not slow"))
        self.base = head
        head2 = self.push("infra/x.cfg")
        code, _ = self.run_cli("--command", cmd, "--slow-paths", "infra/*", "--fast-args", '-m "not slow"', head=head2)
        self.assertEqual((code, probe.read_text(encoding="utf-8")), (0, ""))

    def test_a_failed_git_range_runs_the_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pp.main(["--root", str(self.root), "--from", "0" * 40, "--to", "0" * 40, "--dry-run"])
        self.assertEqual(code, 0)
        self.assertTrue(out.getvalue().startswith("PREPUSH path=full"), out.getvalue())

    def test_refs_come_from_the_pre_commit_environment(self):
        head = self.push("README.md")
        env = {**GIT_ENV, "PRE_COMMIT_FROM_REF": self.base, "PRE_COMMIT_TO_REF": head}
        res = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--dry-run"],
                             env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(res.stdout.startswith("PREPUSH path=none"), res.stdout)

    def test_fast_args_without_slow_paths_is_a_usage_error(self):
        res = subprocess.run([sys.executable, str(SCRIPT), "--fast-args", "-q"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 2)

    def test_a_command_that_cannot_start_fails_with_a_message(self):
        head = self.push("src/app.py")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = self.run_cli("--command", "no-such-test-runner-xyz", head=head)
        self.assertEqual(code, 1)
        self.assertIn("--command", err.getvalue())


if __name__ == "__main__":
    unittest.main()
