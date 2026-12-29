#!/usr/bin/env python3
"""Tests for scripts/run_checks.py (standard library unittest; temporary folders only)."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "run_checks.py"
DANGER_RUNNER = SCRIPT.parent.parent / "development" / "reviewing-dangerous-commands" / "scripts" / "test_danger_classify.py"
sys.path.insert(0, str(SCRIPT.parent))
import run_checks as rc  # noqa: E402

ci_scope = importlib.import_module("ci_scope")
PASS = "import sys\nsys.exit(0)\n"
FAIL = "import sys\nprint('boom detail')\nsys.exit(1)\n"
# open() without encoding: fails only when the runner turns EncodingWarning into an error (Python 3.10+).
LOCALE_READ = "from pathlib import Path\nPath(__file__).read_text()\n"


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
    )


class RunChecks(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_a_runner_of_nested_tests_is_replaced_by_the_files_it_starts_in_the_recorded_run(self) -> None:
        write(self.root, "cat/skill/scripts/test_runner.py", PASS)  # a runner: it only starts scripts/tests/test_*.py
        write(self.root, "cat/skill/scripts/tests/test_x.py", PASS)
        write(self.root, "cat/skill/scripts/tests/helper.py", PASS)
        write(self.root, "cat/other/scripts/test_plain.py", PASS)
        found = [rc.rel(self.root, p) for p in rc.discover_recorded_tests(self.root)]
        self.assertEqual(found, ["cat/other/scripts/test_plain.py", "cat/skill/scripts/tests/test_x.py"])

    def test_selected_is_one_recorded_step_with_pytest_and_coverage_and_every_file_without_them(self) -> None:
        write(self.root, "scripts/test_a.py", PASS)
        write(self.root, "scripts/test_b.py", PASS)
        with mock.patch.object(rc.importlib.util, "find_spec", return_value=object()):
            steps = rc.build_steps(self.root, ["tests"], selected=True, jobs=2)
        self.assertEqual([s[1] for s in steps], ["selected tests (recorded)"])
        with mock.patch.object(rc.importlib.util, "find_spec", return_value=None):
            steps = rc.build_steps(self.root, ["tests"], selected=True)
        self.assertEqual([s[1] for s in steps], ["test scripts/test_a.py", "test scripts/test_b.py"])
        self.assertEqual([s[1] for s in rc.build_steps(self.root, ["tests"])], ["test scripts/test_a.py", "test scripts/test_b.py"])

    def test_a_missing_linter_is_skipped_unless_it_is_required_and_then_fails(self) -> None:
        with mock.patch.object(rc.importlib.util, "find_spec", return_value=None):
            self.assertEqual(rc.build_steps(self.root, ["lint"]), [])
            steps = rc.build_steps(self.root, ["lint"], require_lint=True)
        self.assertEqual([s[1] for s in steps], ["ruff", "pyright"])
        for _, label, action in steps:
            ok, output = action()
            self.assertFalse(ok)
            self.assertIn(f"{label} is not installed", output)

    def test_help_exits_zero(self) -> None:
        proc = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--only", proc.stdout)

    def test_discovers_tests_at_any_depth_but_not_hidden_or_unrelated_folders(self) -> None:
        write(self.root, "scripts/test_a.py", PASS)
        write(self.root, "cat/sub/skill/scripts/test_b.py", PASS)
        write(self.root, "cat/skill/scripts/helper.py", PASS)  # not a test file
        write(self.root, "cat/skill/assets/test_c.py", PASS)  # not under scripts/
        write(self.root, ".hidden/scripts/test_d.py", FAIL)  # hidden folder
        proc = run(self.root, "--only", "tests", "--list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("scripts/test_a.py", proc.stdout)
        self.assertIn("cat/sub/skill/scripts/test_b.py", proc.stdout)
        for absent in ("helper.py", "test_c.py", "test_d.py"):
            self.assertNotIn(absent, proc.stdout)

    def test_failing_file_fails_the_run_and_is_named(self) -> None:
        write(self.root, "scripts/test_good.py", PASS)
        write(self.root, "x/scripts/test_bad.py", FAIL)
        write(self.root, "y/scripts/test_later.py", PASS)
        proc = run(self.root, "--only", "tests")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAIL test x/scripts/test_bad.py", proc.stdout)
        self.assertIn("boom detail", proc.stdout)  # the failing file's own output is shown
        self.assertIn("FAIL test x/scripts/test_bad.py", proc.stderr)  # and named in the summary
        self.assertIn("ok   test y/scripts/test_later.py", proc.stdout)  # later files still ran

    def test_fail_fast_stops_after_first_failure(self) -> None:
        write(self.root, "a/scripts/test_bad.py", FAIL)
        write(self.root, "b/scripts/test_later.py", PASS)
        proc = run(self.root, "--only", "tests", "--fail-fast")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("test_later", proc.stdout)

    def test_passing_run_exits_zero_and_hides_output(self) -> None:
        write(self.root, "scripts/test_a.py", "print('chatter')\n")
        proc = run(self.root, "--only", "tests")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("chatter", proc.stdout)
        self.assertIn("chatter", run(self.root, "--only", "tests", "-v").stdout)

    def test_syntax_error_fails_compile_stage_with_file_name(self) -> None:
        write(self.root, "skill/scripts/ok.py", PASS)
        write(self.root, "skill/scripts/broken.py", "def f(:\n")
        proc = run(self.root, "--only", "compile")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("broken.py", proc.stdout)

    def test_parallel_jobs_report_in_step_order(self) -> None:
        for name in ("a", "b", "c"):
            write(self.root, f"{name}/scripts/test_{name}.py", PASS)
        proc = run(self.root, "--only", "tests", "--jobs", "3")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("ok   test")]
        self.assertEqual([ln.split()[2] for ln in lines], ["a/scripts/test_a.py", "b/scripts/test_b.py", "c/scripts/test_c.py"])

    @unittest.skipIf(sys.version_info < (3, 10), "EncodingWarning exists from Python 3.10")
    def test_locale_encoding_read_is_an_error(self) -> None:
        write(self.root, "scripts/test_locale.py", LOCALE_READ)
        proc = run(self.root, "--only", "tests")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("EncodingWarning", proc.stdout)

    def test_empty_root_is_a_usage_error(self) -> None:
        proc = run(self.root, "--only", "tests")
        self.assertEqual(proc.returncode, 2)

    def test_slow_steps_start_first_and_the_rest_keep_their_order(self) -> None:
        steps: list[rc.Step] = [("tests", f"test x/scripts/{name}", lambda: (True, "")) for name in ("test_a.py", "test_danger_classify.py", "test_b.py", "test_select_tests_recorder.py")]
        self.assertEqual(rc.start_order(steps), [3, 1, 0, 2])


def test_file(body: str) -> str:
    return f"import sys, unittest\n\n\nclass T(unittest.TestCase):\n{body}\n\nunittest.main()\n"


PASSING = test_file("    def test_one(self):\n        pass\n\n    def test_two(self):\n        pass\n")


class DangerRunner(unittest.TestCase):
    """test_danger_classify.py: one interpreter per test_dc_*.py, several at once."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        write(self.dir, "test_dc_good.py", PASSING)

    def run_runner(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(DANGER_RUNNER), "--dir", str(self.dir), *args],
            capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        )

    def test_passing_files_are_counted_together(self) -> None:
        write(self.dir, "test_dc_wallclock.py", PASSING)  # runs alone, counted with the rest
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Ran 4 tests in 2 file(s)", proc.stdout)

    def test_a_failing_a_crashing_and_an_empty_file_each_fail_the_run(self) -> None:
        for name, body, why in (
            ("test_dc_fails.py", test_file("    def test_x(self):\n        self.fail('boom detail')\n"), "exit status 1"),
            ("test_dc_crashes.py", "import os\nos._exit(3)\n", "exit status 3"),
            ("test_dc_empty.py", "pass\n", "ran no test"),
        ):
            with self.subTest(name):
                write(self.dir, name, body)
                proc = self.run_runner()
                (self.dir / name).unlink()
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn(f"{name}: {why}", proc.stdout)
                self.assertIn("test_dc_good.py: ok, 2 test(s)", proc.stdout)

    def test_each_files_output_is_kept_together(self) -> None:
        body = "    def test_x(self):\n        for i in range(3):\n            print(f'{__file__[-4]} line {i}', flush=True)\n            time.sleep(0.3)\n"
        for name in ("a", "b"):
            write(self.dir, f"test_dc_{name}.py", "import time\n" + test_file(body))
        proc = self.run_runner("--jobs", "2")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for name in ("a", "b"):
            self.assertIn("".join(f"{name} line {i}\n" for i in range(3)), proc.stdout)

    @unittest.skipIf(sys.version_info < (3, 10), "EncodingWarning exists from Python 3.10")
    def test_the_interpreters_warning_options_reach_each_file(self) -> None:
        write(self.dir, "test_dc_locale.py", test_file("    def test_x(self):\n        from pathlib import Path\n        Path(__file__).read_text()\n"))
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONWARNINGS", "PYTHONWARNDEFAULTENCODING")}
        argv = [sys.executable, "-X", "warn_default_encoding", "-W", "error::EncodingWarning", str(DANGER_RUNNER), "--dir", str(self.dir)]
        proc = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("EncodingWarning", proc.stdout)


class CiScope(unittest.TestCase):
    def test_a_pull_request_that_changes_only_markdown_skips_windows_alone(self) -> None:
        changed = ["README.md", "a/b.md"]
        self.assertFalse(ci_scope.decide("pull_request", "windows-latest", "3.13", changed)[0])
        self.assertTrue(ci_scope.decide("pull_request", "ubuntu-latest", "3.13", changed)[0])
        self.assertTrue(ci_scope.decide("pull_request", "ubuntu-24.04", "3.9", changed)[0])

    def test_any_other_file_an_empty_list_or_no_list_runs_windows(self) -> None:
        for changed in (["README.md", "x.py"], ["notes.md.txt"], [], None):
            with self.subTest(changed=changed):
                self.assertTrue(ci_scope.decide("pull_request", "windows-latest", "3.13", changed)[0])

    def test_a_push_runs_only_ubuntu_latest_and_a_manual_run_everything(self) -> None:
        jobs = [("ubuntu-latest", "3.13"), ("windows-latest", "3.13"), ("ubuntu-24.04", "3.9")]
        self.assertEqual([ci_scope.decide("push", r, v, None)[0] for r, v in jobs], [True, False, False])
        self.assertEqual([ci_scope.decide("workflow_dispatch", r, v, None)[0] for r, v in jobs], [True, True, True])

    def test_changed_files_are_those_of_the_merge_commit_and_unknown_when_git_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(ci_scope.changed_files(tmp))  # not a repository

            def git(*args: str) -> None:
                ci_scope.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args, cwd=tmp)

            git("init", "-q", "-b", "main")
            write(Path(tmp), "code.py", "x = 1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            self.assertIsNone(ci_scope.changed_files(tmp))  # not a merge commit: the base is unknown
            git("checkout", "-qb", "topic")
            git("mv", "code.py", "code.md")  # a rename away from .py still lists the .py
            git("commit", "-qm", "rename")
            git("checkout", "-q", "main")
            git("merge", "-q", "--no-ff", "-m", "merge", "topic")
            self.assertEqual(sorted(ci_scope.changed_files(tmp)), ["code.md", "code.py"])


if __name__ == "__main__":
    unittest.main()
