#!/usr/bin/env python3
"""Tests for compile_rules.py (Python 3.9+, standard library only).

Run:  python test_compile_rules.py [-v]
Every test builds an AGENTS.md in a temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compile_rules as cr  # noqa: E402

SCRIPT = HERE / "compile_rules.py"
S, E = cr.START, cr.END

AGENTS = f"""# AGENTS.md

Background that is not a hard rule.

{S}
- Do not push to main.
- Ask the user before deleting data.
{E}

More background.
"""


def run(*argv: str):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cr.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CompileRulesTest(unittest.TestCase):
    def test_help_works_when_docstrings_are_stripped(self) -> None:
        done = subprocess.run([sys.executable, "-OO", str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.agents = self.root / "AGENTS.md"
        self.rules = self.root / ".omp" / "RULES.md"

    def write(self, text: str) -> None:
        self.agents.write_bytes(text.encode("utf-8"))

    def build(self, *extra: str):
        return run("build", str(self.agents), *extra)

    def check(self, *extra: str):
        return run("check", str(self.agents), *extra)

    def test_round_trip(self) -> None:
        self.write(AGENTS)
        self.assertEqual(self.build()[0], 0)
        text = self.rules.read_text(encoding="utf-8")
        body = "- Do not push to main.\n- Ask the user before deleting data.\n"
        digest = hashlib.sha256(body.encode()).hexdigest()
        self.assertEqual(text, f"{cr.BANNER_PREFIX}{digest} -->\n{body}")
        self.assertEqual(self.check()[0], 0)
        before = self.rules.read_bytes()
        self.build()
        self.assertEqual(self.rules.read_bytes(), before)

    def test_missing(self) -> None:
        self.write(AGENTS)
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("missing", err)

    def test_stale(self) -> None:
        self.write(AGENTS)
        self.build()
        self.write(AGENTS.replace("main", "master"))
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("stale", err)
        self.build()
        self.assertEqual(self.check()[0], 0)

    def test_hand_edited_body(self) -> None:
        self.write(AGENTS)
        self.build()
        self.rules.write_text(self.rules.read_text(encoding="utf-8") + "- Extra rule.\n", encoding="utf-8")
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("hand-edited", err)

    def test_hand_edited_with_rehashed_banner_still_fails(self) -> None:
        self.write(AGENTS)
        self.build()
        body = "- Weakened rule.\n"
        self.rules.write_text(f"{cr.BANNER_PREFIX}{hashlib.sha256(body.encode()).hexdigest()} -->\n{body}", encoding="utf-8")
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("stale", err)

    def test_banner_removed(self) -> None:
        self.write(AGENTS)
        self.build()
        lines = self.rules.read_text(encoding="utf-8").split("\n")
        self.rules.write_text("\n".join(lines[1:]), encoding="utf-8")
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("banner", err)

    def test_crlf_checkout_of_rules_file_is_current(self) -> None:
        self.write(AGENTS)
        self.build()
        self.rules.write_bytes(self.rules.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.check()[0], 0)

    def test_multiple_blocks_in_order(self) -> None:
        self.write(f"{S}\nfirst\n{E}\ntext\n{S}\nsecond\nthird\n{E}\n")
        self.assertEqual(self.build()[0], 0)
        body = self.rules.read_text(encoding="utf-8").split("\n", 1)[1]
        self.assertEqual(body, "first\n\nsecond\nthird\n")
        self.assertEqual(self.check()[0], 0)

    def test_no_markers(self) -> None:
        self.write("# AGENTS.md\nno markers here\n")
        code, _, err = self.build()
        self.assertEqual(code, 2)
        self.assertIn(S, err)
        self.assertFalse(self.rules.exists())
        self.assertEqual(self.check()[0], 2)

    def test_empty_blocks(self) -> None:
        self.write(f"{S}\n{E}\n")
        self.assertEqual(self.build()[0], 2)

    def test_crlf_input(self) -> None:
        self.write(AGENTS.replace("\n", "\r\n"))
        self.assertEqual(self.build()[0], 0)
        data = self.rules.read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertIn(b"- Do not push to main.\n", data)
        self.assertEqual(self.check()[0], 0)
        # same hash as the LF version of the file
        lf = self.root / "lf"
        lf.mkdir()
        (lf / "AGENTS.md").write_bytes(AGENTS.encode())
        self.assertEqual(run("build", str(lf / "AGENTS.md"))[0], 0)
        self.assertEqual((lf / ".omp" / "RULES.md").read_bytes(), data)

    def test_unterminated_block(self) -> None:
        self.write(f"{S}\nrule\n")
        code, _, err = self.build()
        self.assertEqual(code, 2)
        self.assertIn("never closed", err)
        self.assertEqual(self.check()[0], 2)

    def test_stray_end_and_nested_start(self) -> None:
        self.write(f"rule\n{E}\n")
        self.assertEqual(self.build()[0], 2)
        self.write(f"{S}\na\n{S}\nb\n{E}\n")
        code, _, err = self.build()
        self.assertEqual(code, 2)
        self.assertIn("inside the block", err)

    def test_markers_in_code_fence_are_documentation(self) -> None:
        self.write(f"Syntax:\n\n```md\n{S}\nexample\n{E}\n```\n\n{S}\nreal\n{E}\n")
        self.assertEqual(self.build()[0], 0)
        self.assertEqual(self.rules.read_text(encoding="utf-8").split("\n", 1)[1], "real\n")

    def test_fence_inside_block_is_kept(self) -> None:
        self.write(f"{S}\nRun:\n```\nmake check\n```\n{E}\n")
        self.assertEqual(self.build()[0], 0)
        self.assertIn("```\nmake check\n```\n", self.rules.read_text(encoding="utf-8"))

    def test_size_warning(self) -> None:
        self.write(AGENTS)
        code, _, err = self.build("--max-bytes", "20")
        self.assertEqual(code, 0)
        self.assertIn("--max-bytes 20", err)
        code, _, err = self.check("--max-bytes", "20")
        self.assertEqual(code, 0)
        self.assertIn("warning", err)
        self.assertNotIn("warning", self.check()[2])

    def test_default_output_is_next_to_agents_and_output_flag(self) -> None:
        self.write(AGENTS)
        custom = self.root / "out" / "RULES.md"
        self.assertEqual(self.build("--output", str(custom))[0], 0)
        self.assertTrue(custom.is_file())
        self.assertFalse(self.rules.exists())
        self.assertEqual(self.check("--output", str(custom))[0], 0)

    def test_usage_errors(self) -> None:
        self.assertEqual(run("build", str(self.root / "nope.md"))[0], 2)
        proc = subprocess.run([sys.executable, str(SCRIPT), "check", "--max-bytes", "0"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 2)
        proc = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("hard-rules:start", proc.stdout)

    def test_cli_exit_codes(self) -> None:
        self.write(AGENTS)
        cmd = [sys.executable, str(SCRIPT)]
        self.assertEqual(subprocess.run(cmd + ["check", str(self.agents)], capture_output=True).returncode, 1)
        self.assertEqual(subprocess.run(cmd + ["build", str(self.agents)], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(cmd + ["check", str(self.agents)], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
