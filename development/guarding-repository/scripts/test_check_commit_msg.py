#!/usr/bin/env python3
"""Tests for check_commit_msg.py (Python 3.9+, standard library only).

Run:  python test_check_commit_msg.py [-v]
Every test writes a crafted commit message into a temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check_commit_msg.py"


class CommitMsgTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.file = Path(self._tmp.name) / "COMMIT_EDITMSG"

    def run_msg(self, message: str, *extra: str):
        self.file.write_text(message, encoding="utf-8", newline="")
        return subprocess.run([sys.executable, str(SCRIPT), *extra, str(self.file)], capture_output=True, text=True, encoding="utf-8")

    def assertAccepted(self, message: str, *extra: str) -> None:
        r = self.run_msg(message, *extra)
        self.assertEqual(r.returncode, 0, r.stderr)

    def assertRejected(self, message: str, needle: str, *extra: str) -> None:
        r = self.run_msg(message, *extra)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("commit message rejected", r.stderr)
        self.assertIn(needle, r.stderr)

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--max-summary", r.stdout)

    def test_valid_messages_pass(self) -> None:
        self.assertAccepted("feat: add a thing\n")
        self.assertAccepted("fix(parser): handle empty input\n\nBody line one.\nBody line two.\n")
        self.assertAccepted("feat(api)!: drop the old route\n")
        self.assertAccepted("feat: add a thing\r\n\r\nbody\r\n")

    def test_comment_lines_are_ignored(self) -> None:
        self.assertAccepted("# Please enter the message\nfeat: real first line\n")

    def test_auto_messages_pass_unchanged(self) -> None:
        for msg in ("Merge branch 'x' into main\n", 'Revert "feat: x"\n', "fixup! feat: x\n", "squash! feat: x\n", "amend! feat: x\n"):
            self.assertAccepted(msg)

    def test_empty_message(self) -> None:
        self.assertRejected("\n", "empty message")

    def test_not_conventional(self) -> None:
        self.assertRejected("Added a thing\n", "first line must read <type>(<scope>): <summary>")
        self.assertRejected("feature: add a thing\n", "first line must read")
        self.assertRejected("feat:add a thing\n", "first line must read")
        self.assertRejected("feat(Bad Scope): add\n", "first line must read")

    def test_custom_types(self) -> None:
        self.assertRejected("deploy: ship it\n", "first line must read", "--types", "feat,fix")
        self.assertAccepted("deploy: ship it\n", "--types", "feat,deploy")

    def test_summary_length(self) -> None:
        self.assertRejected("feat: " + "a" * 73 + "\n", "73 characters, more than 72")
        self.assertAccepted("feat: " + "a" * 72 + "\n")
        self.assertRejected("feat: abcdefghij\n", "more than 5", "--max-summary", "5")

    def test_trailing_period(self) -> None:
        self.assertRejected("feat: add a thing.\n", "must not end with a period")
        self.assertRejected("feat: \u6e2c\u8a66\u3002\n", "must not end with a period")

    def test_summary_script(self) -> None:
        self.assertRejected("feat: add a thing\n", "must contain cjk characters", "--summary-script", "cjk")
        self.assertAccepted("feat: \u65b0\u589e\u529f\u80fd\n", "--summary-script", "cjk")
        self.assertRejected("feat: \u65b0\u589e\n", "must contain latin characters", "--summary-script", "latin")
        self.assertAccepted("feat: add\n", "--summary-script", "latin")

    def test_body_needs_blank_line(self) -> None:
        self.assertRejected("feat: add a thing\nbody right away\n", "second line must be blank")

    def test_usage_errors_exit_2(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2)
        r = self.run_msg("feat: x\n", "--summary-script", "klingon")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
