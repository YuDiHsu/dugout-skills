#!/usr/bin/env python3
"""Tests for scripts/run_checks.py (standard library unittest; temporary folders only)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "run_checks.py"
sys.path.insert(0, str(SCRIPT.parent))
import run_checks as rc  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
