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
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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



def _clear_readonly(func, path, _exc):
    """rmtree error handler: git objects are read-only on Windows; clear the bit and retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def rmtree(path) -> None:
    """Remove a temporary folder, read-only git objects included."""
    if not Path(path).exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(str(path), onexc=_clear_readonly)
    else:
        shutil.rmtree(str(path), onerror=_clear_readonly)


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
        self.addCleanup(rmtree, self._tmp)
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


class SelectionCommandTests(RepoCase):
    """The hook point for a project's own test selection (--select-command)."""

    def setUp(self) -> None:
        super().setUp()
        self.aux = Path(tempfile.mkdtemp(prefix="prepush-select-"))
        self.addCleanup(rmtree, self.aux)
        self.calls = self.aux / "calls.txt"
        for name in ("test_a.py", "test_b.py", "test b.py"):  # the files a selector may name
            write(self.root, f"tests/{name}", "def test_x():\n    pass\n")

    def selector(self, code: str) -> str:
        """A selection command: a python snippet that logs its arguments, then runs `code`."""
        script = self.aux / "sel.py"
        script.write_text(
            "import sys\n"
            f"open({str(self.calls)!r}, 'a', encoding='utf-8').write(' '.join(sys.argv[1:]) + '\\n')\n" + code + "\n",
            encoding="utf-8",
        )
        return f'python "{script}" {{from}} {{to}}'

    def decide(self, head: str, command: str, **kw):
        return pp.decide(self.root, self.base, head, select_command=command, **kw)

    def test_the_answer_becomes_the_test_arguments_and_the_range_is_substituted(self):
        head = self.push("src/app.py")
        path, reason, files, args = self.decide(head, self.selector("print('tests/test_a.py')\nprint('tests/test b.py')"))
        self.assertEqual((path, args), ("selected", ["tests/test_a.py", "tests/test b.py"]))
        self.assertEqual(self.calls.read_text(encoding="utf-8").split(), [self.base, head])

    def test_ALL_means_full_even_when_a_quick_run_would_apply(self):
        head = self.push("src/app.py")
        path, reason, _, args = self.decide(head, self.selector("print('ALL')"), slow_paths=["infra/*"], fast_args=["-q"])
        self.assertEqual((path, args), ("full", []))
        self.assertIn("ALL", reason)

    def test_selection_beats_the_quick_run(self):
        head = self.push("src/app.py")
        path, _, _, args = self.decide(head, self.selector("print('tests/test_a.py')"), slow_paths=["infra/*"], fast_args=["-q"])
        self.assertEqual((path, args), ("selected", ["tests/test_a.py"]))

    def test_an_empty_answer_selects_nothing_and_the_command_does_not_run(self):
        head = self.push("src/app.py")
        path, _, _, args = self.decide(head, self.selector("pass"))
        self.assertEqual((path, args), ("selected", []))
        marker = self.aux / "ran.txt"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pp.main([
                "--root", str(self.root), "--from", self.base, "--to", head, "--select-command", self.selector("pass"),
                "--command", f'python -c "open(r\'{marker}\', \'w\', encoding=\'utf-8\').close()"',
            ])
        self.assertEqual(code, 0)
        self.assertIn("path=selected", out.getvalue())
        self.assertFalse(marker.exists())

    def test_a_failing_slow_or_missing_selector_runs_everything(self):
        head = self.push("src/app.py")
        self.assertEqual(self.decide(head, self.selector("sys.exit(3)"))[0], "full")
        self.assertEqual(self.decide(head, "no-such-selector-xyz")[0], "full")
        path, reason, _, _ = self.decide(head, self.selector("import time\ntime.sleep(5)"), select_timeout=0.5)
        self.assertEqual(path, "full")
        self.assertIn("did not answer", reason)

    def test_the_selector_decides_documentation_changes_too(self):
        # the selector's map can say that a test reads a document; docs globs no longer short-circuit
        head = self.push("README.md")
        path, _, _, args = self.decide(head, self.selector("print('tests/test_a.py')"))
        self.assertEqual((path, args), ("selected", ["tests/test_a.py"]))
        self.assertTrue(self.calls.exists())
        path, _, _, args = self.decide(head, self.selector("pass"))
        self.assertEqual((path, args), ("selected", []))

    def test_a_push_to_a_full_ref_runs_everything_unless_the_content_passed(self):
        head = self.push("src/app.py")
        refs = ["refs/heads/main", "refs/tags/**"]
        selector = self.selector("print('tests/test_a.py')")
        for ref, expected in [("refs/heads/main", "full"), ("refs/tags/v1.0", "full"), ("refs/heads/feature", "selected"), ("", "selected")]:
            path, reason, _, args = self.decide(head, selector, remote_ref=ref, full_refs=refs)
            self.assertEqual(path, expected, ref)
            if path == "full":
                self.assertEqual(args, [])
                self.assertIn(ref, reason)
        tree = pp.tree_of(self.root, head)
        assert tree is not None
        pp.record_passed(tree, self.root)
        self.assertEqual(self.decide(head, selector, remote_ref="refs/heads/main", full_refs=refs)[0], "passed")

    def test_a_full_ref_beats_a_documentation_only_push_and_the_quick_run(self):
        start = self.push("docs/start.md")  # also commits the files the fixture wrote
        head = self.push("README.md")
        refs = ["refs/tags/**"]
        self.assertEqual(pp.decide(self.root, start, head, remote_ref="refs/tags/v1", full_refs=refs)[0], "full")
        self.assertEqual(pp.decide(self.root, start, head, remote_ref="refs/heads/x", full_refs=refs)[0], "none")
        head = self.push("src/app.py")
        got = pp.decide(self.root, start, head, slow_paths=["infra/*"], fast_args=["-q"], remote_ref="refs/tags/v2", full_refs=refs)
        self.assertEqual((got[0], got[3]), ("full", []))
        got = pp.decide(self.root, start, head, slow_paths=["infra/*"], fast_args=["-q"], remote_ref="refs/heads/x", full_refs=refs)
        self.assertEqual((got[0], got[3]), ("fast", ["-q"]))

    def test_passed_content_never_asks_the_selector(self):
        head = self.push("src/app.py")
        tree = pp.tree_of(self.root, head)
        assert tree is not None
        pp.record_passed(tree, self.root)
        self.assertEqual(self.decide(head, self.selector("print('tests/test_a.py')"))[0], "passed")
        self.assertFalse(self.calls.exists())

    def test_output_that_is_not_a_clean_list_of_existing_tests_runs_everything(self):
        head = self.push("src/app.py")
        junk = {
            "warning line": "print('WARNING something')\nprint('tests/test_a.py')",
            "ALL then more": "print('ALL')\nprint('tests/test_a.py')",
            "unknown path": "print('tests/test_nope.py')",
            "option": "print('--co')",
            "not utf-8": "sys.stdout.buffer.write('tests/test_\u6e2c.py\\n'.encode('cp950'))",
        }
        for label, code in junk.items():
            path, reason, _, args = self.decide(head, self.selector(code))
            self.assertEqual((path, args), ("full", []), (label, reason))
        # node ids are accepted when the file exists
        self.assertEqual(self.decide(head, self.selector("print('tests/test_a.py::test_x')"))[3], ["tests/test_a.py::test_x"])

    def test_a_timeout_kills_the_whole_process_tree(self):
        head = self.push("src/app.py")
        code = (
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "time.sleep(60)"
        )
        started = time.time()
        path, reason, _, _ = self.decide(head, self.selector(code), select_timeout=1.0)
        self.assertEqual(path, "full")
        self.assertIn("did not answer", reason)
        self.assertLess(time.time() - started, 20)  # a grandchild holding the pipes must not keep the hook waiting

    def test_the_command_may_be_a_json_argument_list_and_keeps_windows_backslashes(self):
        head = self.push("src/app.py")
        script = self.aux / "sel.py"
        self.selector("print('tests/test_a.py')")
        argv = json.dumps([sys.executable, str(script), "{from}", "{to}"])
        self.assertEqual(self.decide(head, argv)[3], ["tests/test_a.py"])
        with mock.patch.object(pp.os, "name", "nt"):
            parsed = pp.parse_command(r'python "C:\tools dir\select_tests.py" --rev {to}', "A", "B")
            plain = pp.parse_command(r"python tools\select_tests.py --rev {to}", "A", "B")
        self.assertEqual(parsed[1:], [r"C:\tools dir\select_tests.py", "--rev", "B"])
        self.assertEqual(plain[1], r"tools\select_tests.py")
        with self.assertRaises(ValueError):
            pp.parse_command("[1, 2]", "A", "B")

    def test_a_slow_path_change_still_runs_everything(self):
        head = self.push("infra/x.cfg")
        path, _, _, args = self.decide(head, self.selector("print('tests/test_a.py')"), slow_paths=["infra/*"])
        self.assertEqual((path, args), ("full", []))
        self.assertFalse(self.calls.exists())

    def test_an_unknown_range_runs_everything_without_asking(self):
        path, _, files, _ = pp.decide(self.root, "0" * 40, "0" * 40, select_command=self.selector("print('x')"))
        self.assertEqual((path, files), ("full", None))
        self.assertFalse(self.calls.exists())

    def test_the_test_command_receives_the_selected_paths(self):
        head = self.push("src/app.py")
        probe = self.aux / "args.txt"
        cmd = f"python -c \"import sys; open(r'{probe}', 'w', encoding='utf-8').write(' '.join(sys.argv[1:]))\""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pp.main([
                "--root", str(self.root), "--from", self.base, "--to", head, "--command", cmd,
                "--select-command", self.selector("print('tests/test_a.py')\nprint('tests/test_b.py')"),
            ])
        self.assertEqual((code, probe.read_text(encoding="utf-8")), (0, "tests/test_a.py tests/test_b.py"))
        self.assertIn("PREPUSH path=selected", out.getvalue())


class SelectionMissTests(RepoCase):
    """A failed full run names each failing test file the selection, asked before the run, would not have chosen."""

    selector = SelectionCommandTests.selector

    def setUp(self) -> None:
        super().setUp()
        self.aux = Path(tempfile.mkdtemp(prefix="prepush-miss-"))
        self.addCleanup(rmtree, self.aux)
        self.calls = self.aux / "calls.txt"
        for name in ("test_a.py", "test_b.py"):
            write(self.root, f"tests/{name}", "def test_x():\n    pass\n")
        self.answer = self.aux / "answer.txt"
        self.answer.write_text("tests/test_a.py\n", encoding="utf-8")
        failed = self.aux / "failed.py"
        failed.write_text("print('tests/test_a.py')\nprint('tests/test_b.py')\n", encoding="utf-8")
        self.failed_cmd = f'python "{failed}"'
        self.head = self.push("src/app.py")

    def run_full(self, run_code: str, select_code: str = "", failed: str = "", full_ref: bool = True) -> tuple:
        """Push to a full ref; the test command runs `run_code` (it may change what the selector would answer)."""
        select = self.selector(select_code or f"print(open({str(self.answer)!r}, encoding='utf-8').read().strip())")
        test_cmd = self.aux / "run_tests.py"
        test_cmd.write_text(run_code, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pp.main([
                "--root", str(self.root), "--from", self.base, "--to", self.head, *(["--remote-ref", "refs/heads/main", "--full-refs", "refs/heads/main"] if full_ref else []),
                "--command", f'python "{test_cmd}"', "--select-command", select, "--failed-command", failed or self.failed_cmd,
            ])
        return code, out.getvalue(), err.getvalue()

    def test_a_failure_the_selection_did_not_choose_is_a_miss_even_when_the_run_changed_the_answer(self):
        rewrite = f"open({str(self.answer)!r}, 'w', encoding='utf-8').write('tests/test_a.py\\ntests/test_b.py\\n')\nraise SystemExit(3)\n"
        code, out, err = self.run_full(rewrite)
        self.assertEqual(code, 3)  # the report never changes the status
        self.assertIn("PREPUSH path=full", out)
        self.assertIn("PREPUSH selection-miss tests/test_b.py", err)
        self.assertNotIn("selection-miss tests/test_a.py", err)
        self.assertIn("1 of 2 failing test file(s)", err)

    def test_nothing_is_reported_for_a_passed_run_or_a_selection_of_everything(self):
        code, out, err = self.run_full("pass\n")
        self.assertEqual((code, err), (0, ""))
        code, out, err = self.run_full("raise SystemExit(1)\n", select_code="print('ALL')")
        self.assertEqual(code, 1)
        self.assertNotIn("selection-miss tests", err)
        self.assertIn("answered ALL", err)

    def test_a_failed_command_that_gives_no_list_says_it_cannot_measure(self):
        code, out, err = self.run_full("raise SystemExit(1)\n", failed='python -c "raise SystemExit(5)"')
        self.assertEqual(code, 1)
        self.assertIn("cannot measure", err)

    def selection_calls(self) -> int:
        return len(self.calls.read_text(encoding="utf-8").splitlines()) if self.calls.exists() else 0

    def test_with_uncommitted_or_untracked_files_nothing_is_compared_because_the_run_and_the_selection_see_other_files(self):
        write(self.root, "src/app.py", "x = 'edited, not committed'\n")  # the run would test this, the selection reads the pushed commit
        code, out, err = self.run_full("raise SystemExit(1)\n")
        self.assertEqual(code, 1)
        self.assertIn("cannot measure, the working tree is not the pushed commit", err)
        self.assertNotIn("selection-miss tests/", err)
        git(self.root, "checkout", "-q", "--", "src/app.py")
        write(self.root, "tests/test_new.py", "def test_x():\n    pass\n")
        code, out, err = self.run_full("raise SystemExit(1)\n")
        self.assertIn("cannot measure", err)
        self.assertEqual(self.selection_calls(), 0)  # nothing to compare with, so the selection is not asked

    def test_the_selection_is_asked_once_whether_the_push_decision_asked_it_or_not(self):
        code, out, err = self.run_full("raise SystemExit(1)\n")  # forced by the full ref: the decision did not ask
        self.assertIn("PREPUSH selection-miss tests/test_b.py", err)
        self.assertEqual(self.selection_calls(), 1)
        self.calls.unlink()
        code, out, err = self.run_full("raise SystemExit(1)\n", select_code="print('ALL')", full_ref=False)  # full because the selection said ALL
        self.assertIn("PREPUSH path=full", out)
        self.assertIn("answered ALL", err)
        self.assertEqual(self.selection_calls(), 1)  # the answer is reused: an ALL or a timeout is not waited out twice

    def test_failed_command_needs_a_selection_command(self):
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
            pp.main(["--root", str(self.root), "--from", self.base, "--to", self.head, "--failed-command", self.failed_cmd])
        self.assertEqual(stop.exception.code, 2)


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

    def test_after_full_pass_runs_only_after_a_passed_full_run_and_never_blocks_the_push(self):
        marker = self.root / "after.txt"
        after = f"python -c \"import sys; open(r'{marker}', 'w', encoding='utf-8').write(' '.join(sys.argv[1:]))\" {{to}}"
        head = self.push("src/app.py")
        code, out = self.run_cli("--command", "python -c \"pass\"", "--after-full-pass", after, head=head)
        self.assertEqual(code, 0)
        self.assertEqual(marker.read_text(encoding="utf-8"), head)
        marker.unlink()
        code, out = self.run_cli("--command", "python -c \"raise SystemExit(5)\"", "--after-full-pass", after, head=head)
        self.assertEqual((code, marker.exists()), (5, False))  # the suite failed: nothing is recorded
        code, out = self.run_cli("--command", "python -c \"pass\"", "--after-full-pass", "no-such-recorder-xyz", head=head)
        self.assertEqual(code, 0)  # a record that cannot be written does not block the push
        docs = self.push("README.md")
        self.base = head
        code, out = self.run_cli("--command", "python -c \"pass\"", "--after-full-pass", after, head=docs)
        self.assertEqual((code, marker.exists()), (0, False))  # no full run, no record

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
