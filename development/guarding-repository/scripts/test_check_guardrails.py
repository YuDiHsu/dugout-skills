#!/usr/bin/env python3
"""Tests for check_guardrails.py (Python 3.9+, standard library only).

Run:  python test_check_guardrails.py [-v]
Every test stages changes in a throwaway git repository in a temporary folder; skipped when git is missing.
Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check_guardrails.py"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


@unittest.skipIf(shutil.which("git") is None, "git is not installed")
class GuardrailsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="guardrails-test-")  # its cleanup removes git's read-only objects on Windows too
        self.addCleanup(folder.cleanup)
        self._tmp = folder.name
        self.root = Path(self._tmp).resolve()
        self.git("init", "-q")
        self.write("tests/test_a.py", "def test_one():\n    pass\n\ndef test_two():\n    pass\n")
        self.write("app.py", "x = 1\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=str(self.root), env=GIT_ENV, capture_output=True, text=True, encoding="utf-8", check=True)

    def write(self, rel: str, text: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))

    def stage(self) -> None:
        self.git("add", "-A")

    def run_hook(self, *extra: str):
        return subprocess.run([sys.executable, str(SCRIPT), *extra], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8")

    def assertBlocked(self, r, needle: str) -> None:
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("blocked:", r.stderr)
        self.assertIn(needle, r.stderr)

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--tests-dir", r.stdout)

    def test_clean_change_passes(self) -> None:
        self.write("app.py", "x = 2\n")
        self.write("tests/test_a.py", "def test_one():\n    pass\n\ndef test_two():\n    pass\n\ndef test_three():\n    pass\n")
        self.stage()
        r = self.run_hook()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_nothing_staged_passes(self) -> None:
        self.assertEqual(self.run_hook().returncode, 0)

    def test_new_suppression_blocked(self) -> None:
        self.write("app.py", "import os  # noqa: F401\ny = 1  # type: ignore\n")
        self.stage()
        self.assertBlocked(self.run_hook(), "new suppression: import os  # noqa: F401")

    def test_suppression_only_checked_in_python_files(self) -> None:
        self.write("notes.md", "mention # noqa here\n")
        self.stage()
        self.assertEqual(self.run_hook().returncode, 0)

    def test_custom_suppress_pattern(self) -> None:
        self.write("app.py", "y = 1  # pylint: disable=all\n")
        self.stage()
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertBlocked(self.run_hook("--suppress-pattern", r"#\s*pylint:\s*disable"), "new suppression")

    def test_removed_test_blocked_but_moved_test_allowed(self) -> None:
        self.write("tests/test_a.py", "def test_one():\n    pass\n")
        self.stage()
        self.assertBlocked(self.run_hook(), "removed test test_two")
        self.write("tests/test_a.py", "def test_two():\n    pass\n\ndef test_one():\n    pass\n")
        self.stage()
        self.assertEqual(self.run_hook().returncode, 0)

    def test_deleted_test_file_blocked(self) -> None:
        os.remove(self.root / "tests" / "test_a.py")
        self.stage()
        self.assertBlocked(self.run_hook(), "tests/test_a.py: deleted test file")

    def test_no_file_name_or_neighbour_hides_a_finding(self) -> None:
        for name in ("tests/test_設定.py", "tests/test_b c.py"):
            with self.subTest(name=name):
                self.write(name, "def test_one():\n    pass\n\ndef test_two():\n    pass\n")
                self.git("add", "-A")
                self.git("commit", "-q", "-m", "add")
                self.write(name, "def test_one():\n    pass\n")
                self.stage()
                self.assertBlocked(self.run_hook(), f"{name}: removed test test_two")
                os.remove(self.root / name)
                self.stage()
                self.assertBlocked(self.run_hook(), f"{name}: deleted test file")
                self.git("reset", "-q", "--hard")
                self.write("src/" + name, "import os  # no" + "qa\n")
                self.stage()
                self.assertBlocked(self.run_hook(), f"src/{name}: new suppression")
                self.git("reset", "-q", "--hard")
        self.git("config", "diff.mnemonicPrefix", "true")
        (self.root / "a.txt").write_bytes(b"caf\xe9\n")  # not UTF-8, and first in the diff
        self.write("app.py", "++ x\np = '/home/me/x'\n")
        self.stage()
        self.assertBlocked(self.run_hook(), "app.py: workstation path")

    def test_a_test_file_moved_out_of_the_tests_is_a_deleted_one_whatever_the_settings(self) -> None:
        for renames in ("true", "false"):
            with self.subTest(renames=renames):
                self.git("config", "diff.renames", renames)
                (self.root / "attic").mkdir(exist_ok=True)
                self.git("mv", "tests/test_a.py", "attic/test_a.py.txt")
                self.assertBlocked(self.run_hook(), "tests/test_a.py: deleted test file")
                self.git("reset", "-q", "--hard")
                self.git("mv", "tests/test_a.py", "tests/test_renamed.py")
                self.assertEqual(self.run_hook().returncode, 0)
                self.git("reset", "-q", "--hard")

    def test_custom_tests_dir(self) -> None:
        self.write("spec/test_b.py", "def test_b():\n    pass\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "spec")
        os.remove(self.root / "spec" / "test_b.py")
        self.stage()
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertBlocked(self.run_hook("--tests-dir", "spec/"), "spec/test_b.py: deleted test file")

    def test_workstation_paths_blocked(self) -> None:
        for line in ("p = 'C:\\\\Users\\\\me\\\\x'", "p = '/Users/me/x'", "p = '/home/me/x'"):
            self.write("app.py", line + "\n")
            self.stage()
            self.assertBlocked(self.run_hook(), "workstation path")

    def test_allow_path_and_skip(self) -> None:
        self.write("app.py", "p = '/home/app/data'\n")
        self.stage()
        self.assertBlocked(self.run_hook(), "workstation path")
        self.assertEqual(self.run_hook("--allow-path", r"/home/app\b").returncode, 0)
        self.write("tools/hooks/h.py", "p = '/home/me/x'\n")
        self.write("app.py", "x = 1\n")
        self.stage()
        self.assertEqual(self.run_hook("--skip", "tools/hooks/").returncode, 0)

    def test_usage_error_exits_2(self) -> None:
        self.assertEqual(self.run_hook("--bogus").returncode, 2)


if __name__ == "__main__":
    unittest.main()
