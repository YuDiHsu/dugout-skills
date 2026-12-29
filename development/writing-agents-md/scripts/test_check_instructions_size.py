#!/usr/bin/env python3
"""Tests for check_instructions_size.py (Python 3.9+, standard library only).

Run:  python test_check_instructions_size.py [-v]
Every test builds its instruction files in a temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_instructions_size as cis  # noqa: E402

SCRIPT = HERE / "check_instructions_size.py"


def lines(n: int, word: str = "rule") -> str:
    return "".join(f"- {word} {i}\n" for i in range(n))


class SizeCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def put(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_check(self, *argv: str):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cis.main([*argv, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_help_works_when_docstrings_are_stripped(self) -> None:
        done = subprocess.run([sys.executable, "-OO", str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_exactly_at_the_default_cap_passes_one_over_fails(self) -> None:
        self.put("AGENTS.md", lines(200))
        self.assertEqual(self.run_check()[0], 0)
        self.put("AGENTS.md", lines(201))
        code, out, err = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("OVER AGENTS.md: lines 201/200", out)
        self.assertIn("Growing the file", err)

    def test_last_line_without_newline_counts(self) -> None:
        self.put("AGENTS.md", lines(2) + "last line")
        self.assertEqual(self.run_check("--max-lines", "2")[0], 1)
        self.assertEqual(self.run_check("--max-lines", "3")[0], 0)

    def test_byte_cap_counts_utf8_bytes_not_characters(self) -> None:
        self.put("AGENTS.md", "é" * 60 + "\n")  # 60 characters, 121 bytes
        self.assertEqual(self.run_check("--max-bytes", "100")[0], 1)
        self.assertEqual(self.run_check("--max-bytes", "121")[0], 0)

    def test_chain_cap_fails_when_every_file_alone_is_fine(self) -> None:
        self.put("AGENTS.md", lines(150))
        self.put("svc/AGENTS.md", lines(100))
        self.assertEqual(self.run_check()[0], 0)
        code, out, _ = self.run_check("--chain-max-lines", "200")
        self.assertEqual(code, 1)
        self.assertIn("OVER   chain of 2 file(s): lines 250/200", out)
        self.assertIn("AGENTS.md, svc/AGENTS.md", out)

    def test_chain_does_not_include_a_sibling_folder(self) -> None:
        self.put("AGENTS.md", lines(50))
        self.put("a/AGENTS.md", lines(120))
        self.put("b/AGENTS.md", lines(120))
        self.assertEqual(self.run_check("--chain-max-lines", "200")[0], 0)

    def test_chain_cap_applies_to_a_single_file(self) -> None:
        self.put("AGENTS.md", lines(30))
        code, out, _ = self.run_check("--chain-max-bytes", "50")
        self.assertEqual(code, 1)
        self.assertIn("OVER   chain of 1 file(s)", out)

    def test_imported_file_counts_in_the_chain(self) -> None:
        self.put("docs/git.md", lines(150))
        self.put("AGENTS.md", "# Rules\nGit: @docs/git.md\n")
        self.assertEqual(self.run_check()[0], 0)
        code, out, _ = self.run_check("--chain-max-lines", "100")
        self.assertEqual(code, 1)
        self.assertIn("docs/git.md", out)

    def test_import_inside_code_fence_or_span_or_missing_file_is_ignored(self) -> None:
        self.put("docs/big.md", lines(150))
        self.put(
            "AGENTS.md",
            "Write `@docs/big.md` to import.\n```\n@docs/big.md\n```\nMail a@docs.example or @docs/missing.md\n",
        )
        code, out, _ = self.run_check("--chain-max-lines", "100")
        self.assertEqual(code, 0, out)
        self.assertNotIn("chain of", out)

    def test_import_cycle_terminates(self) -> None:
        self.put("a.md", "see @b.md\n")
        self.put("b.md", "see @a.md\n")
        self.put("AGENTS.md", "see @a.md\n")
        code, out, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("chain of 3 file(s)", out)

    def test_folder_search_finds_nested_files_and_skips_dependency_folders(self) -> None:
        self.put("AGENTS.md", lines(3))
        self.put("pkg/AGENTS.md", lines(3))
        self.put("node_modules/dep/AGENTS.md", lines(900))
        code, out, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("pkg/AGENTS.md", out)
        self.assertNotIn("node_modules", out)

    def test_explicit_files_are_checked_as_given(self) -> None:
        big = self.put("CLAUDE.md", lines(300))
        self.put("AGENTS.md", lines(3))
        code, out, _ = self.run_check(str(big))
        self.assertEqual(code, 1)
        self.assertIn("OVER CLAUDE.md", out)

    def test_no_instruction_file_is_a_usage_error(self) -> None:
        code, _, err = self.run_check()
        self.assertEqual(code, 2)
        self.assertIn("no AGENTS.md found", err)

    def test_file_outside_root_is_a_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            path = Path(other) / "AGENTS.md"
            path.write_bytes(b"x\n")
            self.put("AGENTS.md", "x\n")
            code, _, err = self.run_check(str(path))
        self.assertEqual(code, 2)
        self.assertIn("outside --root", err)

    def test_nonpositive_cap_is_rejected(self) -> None:
        self.put("AGENTS.md", "x\n")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            cis.main(["--max-lines", "0", "--root", str(self.root)])
        self.assertEqual(ctx.exception.code, 2)

    def test_command_line_exit_status(self) -> None:
        self.put("AGENTS.md", lines(5))
        ok = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root)], capture_output=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--max-lines", "2"], capture_output=True)
        self.assertEqual(bad.returncode, 1)
        helped = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True)
        self.assertEqual(helped.returncode, 0)

    # ---- caps and import rules from the lock's harness facts

    def record(self, **harnesses: dict) -> None:
        self.put(".agents/skills.lock.json", json.dumps({"harnesses": harnesses, "skills": {}}))

    @staticmethod
    def facts(generate: str, max_lines=None, max_bytes=None, syntax: str = "@{path}", depth: int = 4) -> dict:
        return {"instructions": {"generate": generate, "import": {"syntax": syntax, "max_depth": depth}}, "always_loaded": {"file": "X.md", "max_lines": max_lines, "max_bytes": max_bytes}}

    def test_the_cap_is_the_smallest_one_of_the_recorded_import_only_harnesses(self) -> None:
        self.record(a=self.facts("import-only", max_lines=120), b=self.facts("import-only", max_lines=80, max_bytes=2000), c=self.facts("none", max_lines=10))
        self.put("AGENTS.md", lines(80))
        code, out, _ = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("a 120 lines, b 80 lines, b 2000 bytes", out)
        self.put("AGENTS.md", lines(81))
        code, out, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("lines 81/80", out)
        self.assertEqual(self.run_check("--max-lines", "100")[0], 0)  # an explicit option wins

    def test_a_pin_for_a_harness_that_reads_agents_md_itself_keeps_the_default_cap(self) -> None:
        self.record(omp=self.facts("none", max_bytes=4000))  # the shape of a default (omp only) pin
        self.put("AGENTS.md", lines(500))
        code, out, _ = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("OVER AGENTS.md: lines 500/200", out)
        self.put("AGENTS.md", lines(200))
        self.assertEqual(self.run_check()[0], 0)
        self.record(omp=self.facts("none", max_lines=10))  # its own cap is for its own always-loaded file, not AGENTS.md
        self.assertEqual(self.run_check()[0], 0)

    def test_a_recorded_cap_above_the_default_does_not_raise_it(self) -> None:
        self.record(big=self.facts("import-only", max_lines=900))
        self.put("AGENTS.md", lines(201))
        code, out, _ = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("lines 201/200", out)

    def test_facts_that_cannot_be_used_as_written_are_a_usage_error_not_a_silent_default(self) -> None:
        self.put("AGENTS.md", lines(500))
        good = self.facts("import-only", max_lines=200)
        cases = {
            "a registry record without harnesses": {"registry": {"version": 1, "sha256": "0" * 64}, "skills": {}},
            "harnesses that is empty": {"harnesses": {}, "skills": {}},
            "facts that are a number": {"harnesses": {"claude": 1}, "skills": {}},
            "a cap that is true": {"harnesses": {"claude": self.facts("import-only", max_lines=True)}, "skills": {}},
            "a cap that is text": {"harnesses": {"claude": self.facts("import-only", max_lines="200")}, "skills": {}},
            "a syntax with a line break": {"harnesses": {"claude": self.facts("import-only", syntax="x\n@{path}")}, "skills": {}},
            "a depth of zero": {"harnesses": {"claude": self.facts("import-only", depth=0)}, "skills": {}},
        }
        for label, lock in cases.items():
            self.put(".agents/skills.lock.json", json.dumps(lock))
            code, out, err = self.run_check()
            self.assertEqual(code, 2, label + out)
            self.assertIn("re-pin with install.py project --force", err, label)
        self.record(claude=good)
        self.assertEqual(self.run_check()[0], 1)

    def test_a_null_import_is_accepted_only_where_nothing_is_generated(self) -> None:
        self.put("AGENTS.md", lines(5))
        for generate, expected in (("none", 0), ("import-only", 2)):
            record = self.facts(generate)
            record["instructions"]["import"] = None
            self.record(codex=record)
            code, out, err = self.run_check()
            self.assertEqual(code, expected, f"{generate}: {out}{err}")
            if expected:
                self.assertIn("instructions.import", err)

    def test_a_lock_without_harness_facts_and_no_lock_use_the_built_in_figures_and_say_so(self) -> None:
        self.put("AGENTS.md", lines(201))
        code, out, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("lines 201/200", out)
        self.assertIn("a pin older than v0.6.0", out)
        self.put(".agents/skills.lock.json", json.dumps({"skills": {}}))
        code, out, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("a pin older than v0.6.0", out)

    def test_the_import_syntax_and_the_hop_limit_are_the_recorded_ones(self) -> None:
        self.record(fake=self.facts("import-only", syntax="&{path}", depth=1))
        self.put("docs/a.md", "&b.md\n")
        self.put("docs/b.md", lines(150))
        self.put("docs/c.md", lines(150))
        self.put("AGENTS.md", "&docs/a.md and @docs/c.md\n")
        code, out, _ = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("chain of 2 file(s)", out)  # AGENTS.md and a.md: b.md is a second hop, c.md uses another syntax
        self.record(fake=self.facts("import-only", syntax="&{path}", depth=2))
        self.assertIn("chain of 3 file(s)", self.run_check()[1])

    def test_a_lock_that_cannot_be_read_is_a_usage_error(self) -> None:
        self.put("AGENTS.md", "x\n")
        self.put(".agents/skills.lock.json", "{ not json")
        code, _, err = self.run_check()
        self.assertEqual(code, 2)
        self.assertIn("skills.lock.json", err)


if __name__ == "__main__":
    unittest.main()
