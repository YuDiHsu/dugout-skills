"""Tests for the encoding check in scripts/validate.py (standard library unittest; run: python scripts/test_validate.py)."""
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate  # noqa: E402

VALIDATE = Path(__file__).resolve().parent / "validate.py"

# Source that must be flagged: (source of one statement, expected label).
FLAGGED = [
    ('open("f")', "open(...)"),
    ('open("f", "r")', "open(...)"),
    ('open("f", mode="w")', "open(...)"),
    ('open("f", "w", newline="")', "open(...)"),
    ('open("f", encoding=None)', "open(...)"),
    ('open("f", "r", -1, None)', "open(...)"),
    ('io.open("f")', "open(...)"),
    ('p.read_text()', "read_text()"),
    ('p.read_text(errors="replace")', "read_text()"),
    ('p.read_text(encoding=None)', "read_text()"),
    ('p.write_text("x")', "write_text()"),
    ('p.write_text("x", newline="")', "write_text()"),
    ('p.write_text("x", encoding=None)', "write_text()"),
    ('io.TextIOWrapper(buf)', "TextIOWrapper(...)"),
    ('TextIOWrapper(buf, line_buffering=True)', "TextIOWrapper(...)"),
    ('io.TextIOWrapper(buf, encoding=None)', "TextIOWrapper(...)"),
    ('subprocess.run(cmd, text=True)', "subprocess.run(...)"),
    ('subprocess.run(cmd, capture_output=True, universal_newlines=True)', "subprocess.run(...)"),
    ('subprocess.check_output(cmd, text=True)', "subprocess.check_output(...)"),
    ('subprocess.check_call(cmd, text=True)', "subprocess.check_call(...)"),
    ('subprocess.call(cmd, text=True)', "subprocess.call(...)"),
    ('subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)', "subprocess.Popen(...)"),
    ('subprocess.run(cmd, text=True, encoding=None)', "subprocess.run(...)"),
    ('subprocess.run(cmd, errors="replace")', "subprocess.run(...)"),
    ('subprocess.run(cmd, text=flag)', "subprocess.run(...)"),
]

# Source that is allowed.
ALLOWED = [
    'open("f", "rb")',
    'open("f", mode="wb")',
    'open("f", "r+b")',
    'open("f", encoding="utf-8")',
    'open("f", "w", encoding="utf-8", newline="")',
    'open("f", "r", -1, "utf-8")',
    'io.open("f", "rb")',
    'io.open("f", encoding="utf-8")',
    'p.read_text(encoding="utf-8")',
    'p.read_text("utf-8")',
    'p.write_text("x", encoding="utf-8")',
    'p.write_text("x", "utf-8")',
    'io.TextIOWrapper(buf, encoding="utf-8")',
    'io.TextIOWrapper(buf, "utf-8")',
    'subprocess.run(cmd)',
    'subprocess.run(cmd, capture_output=True)',
    'subprocess.run(cmd, text=False)',
    'subprocess.run(cmd, text=True, encoding="utf-8")',
    'subprocess.run(cmd, universal_newlines=True, encoding="utf-8")',
    'subprocess.run(cmd, encoding="utf-8", errors="replace")',
    'subprocess.check_output(cmd, text=True, encoding="utf-8")',
    'subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, encoding="utf-8")',
    # Not judged: the arguments are not visible, or the call is not one of the checked functions.
    'open("f", mode)',
    'open(*args)',
    'open("f", **options)',
    'p.read_text(**options)',
    'subprocess.run(cmd, text=True, **options)',
    'webbrowser.open("https://example.org")',
    'archive.open("member")',
    'runner.run(cmd, text=True)',
    'json.loads(text)',
]


class CheckEncoding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, source: str, name: str = "s.py") -> list:
        path = self.root / name
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return validate.check_encoding(path, self.root)

    def test_each_flagged_call_is_reported_with_path_line_and_call(self):
        for stmt, label in FLAGGED:
            with self.subTest(stmt):
                self.assertEqual(self.check(f"import subprocess\nimport io\n\n{stmt}\n"), [f"s.py:4: {label} without encoding="])

    def test_each_allowed_form_passes(self):
        for stmt in ALLOWED:
            with self.subTest(stmt):
                self.assertEqual(self.check(f"import subprocess\nimport io\n\n{stmt}\n"), [])

    def test_calls_inside_functions_and_nested_expressions_are_found(self):
        problems = self.check(
            """
            from pathlib import Path

            def load(p):
                with open(p) as f:
                    return [line for line in f] + Path(p).read_text().splitlines()
            """
        )
        self.assertEqual(problems, ["s.py:5: open(...) without encoding=", "s.py:6: read_text() without encoding="])

    def test_multiline_call_reports_its_first_line(self):
        problems = self.check(
            """
            import subprocess

            subprocess.run(
                ["git", "status"],
                capture_output=True,
                text=True,
            )
            """
        )
        self.assertEqual(problems, ["s.py:4: subprocess.run(...) without encoding="])

    def test_subprocess_aliases_and_direct_imports(self):
        self.assertEqual(self.check("import subprocess as sp\nsp.run(c, text=True)\n"), ["s.py:2: subprocess.run(...) without encoding="])
        self.assertEqual(self.check("from subprocess import check_output as co\nco(c, text=True)\n"), ["s.py:2: subprocess.check_output(...) without encoding="])
        self.assertEqual(self.check("from subprocess import run\nrun(c, text=True, encoding='utf-8')\n"), [])
        self.assertEqual(self.check("import sp\nsp.run(c, text=True)\n"), [])  # a module that is not subprocess

    def test_file_that_does_not_parse_is_left_to_the_compile_check(self):
        self.assertEqual(self.check("open('f'\n"), [])

    def test_problems_are_sorted_by_line(self):
        problems = self.check("a = open('x')\nb = open('y', 'rb')\nc = open('z')\n")
        self.assertEqual([p.split(":")[1] for p in problems], ["1", "3"])

    def test_tree_scan_skips_cache_folders_and_reports_relative_posix_paths(self):
        (self.root / "scripts" / "__pycache__").mkdir(parents=True)
        (self.root / "scripts" / "__pycache__" / "x.py").write_text("open('f')\n", encoding="utf-8")
        (self.root / "scripts" / "sub").mkdir()
        (self.root / "scripts" / "sub" / "y.py").write_text("open('f')\n", encoding="utf-8")
        self.assertEqual(validate.check_encoding_tree(self.root / "scripts", self.root), ["scripts/sub/y.py:1: open(...) without encoding="])
        self.assertEqual(validate.check_encoding_tree(self.root / "absent", self.root), [])


SKILL_MD = """\
---
name: demo
description: "Does demo things. Use when testing the validator."
---

# Demo

Principles: [PRINCIPLES](references/PRINCIPLES.md) §1.1.

## Project adapter

Read `.agents/adapters/demo/adapter.md` and each AGENTS.md from the project root down to the folders it will change that is not in context yet.

Needs from the adapter: nothing.

Scripts: `scripts/tool.py`.
"""


SOURCES_MD = """\
# Sources

| Claim | Source | Checked |
| :--- | :--- | :--- |
| Demo claim | house convention (PRINCIPLES §1.1) | 2026-12-16 |
"""


class ValidateEndToEnd(unittest.TestCase):
    """Run validate.py on a throw-away repository so the check is wired into the skill and repository scans."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "PRINCIPLES.md").write_text("# P\n\n## 1. One\n\n1. a\n2. b\n", encoding="utf-8")
        skill = self.root / "cat" / "demo"
        (skill / "scripts").mkdir(parents=True)
        (skill / "assets").mkdir()
        (skill / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
        (skill / "assets" / "adapter-template.md").write_text("# Adapter\n", encoding="utf-8")
        (skill / "references").mkdir()
        (skill / "references" / "sources.md").write_text(SOURCES_MD, encoding="utf-8")
        shutil.copyfile(self.root / "PRINCIPLES.md", skill / "references" / "PRINCIPLES.md")
        self.skill = skill
        (self.root / "scripts").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_validate(self, *extra):
        return subprocess.run(
            [sys.executable, str(VALIDATE), *extra, "--root", str(self.root), "--no-run-scripts", "--denylist", str(self.root / "none.txt"), "--deny", "zzz-nothing"],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_clean_repository_passes(self):
        (self.skill / "scripts" / "tool.py").write_text('open("f", encoding="utf-8")\nopen("g", "rb")\n', encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_missing_or_old_principles_copy_fails_until_it_is_synced(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        copy = self.skill / "references" / "PRINCIPLES.md"
        for break_it in (copy.unlink, lambda: copy.write_text("# old\n", encoding="utf-8")):
            break_it()
            r = self.run_validate()
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("--sync-principles", r.stderr)
            self.assertEqual(self.run_validate("--sync-principles").returncode, 0)
            r = self.run_validate()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_task_evals_inside_a_skill_fail_because_every_installer_would_copy_them(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "evals" / "tasks" / "one").mkdir(parents=True)
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("scripts/task-evals/", r.stderr)

    def test_missing_sources_file_fails_validation(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "references" / "sources.md").unlink()
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cat/demo: missing references/sources.md", r.stderr)

    def test_malformed_sources_row_fails_validation(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "references" / "sources.md").write_text(SOURCES_MD + "| Bad row | the vendor docs | someday |\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cat/demo: references/sources.md: line 6: Source has neither a URL", r.stderr)
        self.assertIn("line 6: Checked must be YYYY-MM-DD or `unverified`", r.stderr)

    def test_skill_md_that_links_sources_fails_validation(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "SKILL.md").write_text(SKILL_MD + "\nSources: [list](references/sources.md).\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("SKILL.md must not mention sources.md", r.stderr)

    def test_skill_script_without_encoding_fails_validation(self):
        (self.skill / "scripts" / "tool.py").write_text('import pathlib\n\nx = pathlib.Path("f").read_text()\n', encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cat/demo/scripts/tool.py:3: read_text() without encoding=", r.stderr)

    def test_skill_test_file_and_asset_are_checked_too(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "scripts" / "test_tool.py").write_text("import subprocess\nsubprocess.run(['x'], text=True)\n", encoding="utf-8")
        (self.skill / "assets" / "hook.py").write_text("open('f', 'w')\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("cat/demo/scripts/test_tool.py:2: subprocess.run(...) without encoding=", r.stderr)
        self.assertIn("cat/demo/assets/hook.py:1: open(...) without encoding=", r.stderr)

    def test_readme_guide_must_link_every_skill_once_and_no_missing_one(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        readme = self.root / "README.md"
        readme.write_text("| [`demo`](cat/demo/SKILL.md) | x |\n", encoding="utf-8")
        self.assertEqual(self.run_validate().returncode, 0)
        readme.write_text("| [`demo`](cat/demo/SKILL.md) | x |\n| [`gone`](cat/gone/SKILL.md) | y |\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("README.md: skill guide links cat/gone/SKILL.md, which does not exist", r.stderr)
        readme.write_text("no table\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("README.md: skill guide lacks cat/demo", r.stderr)
        readme.write_text("[a](cat/demo/SKILL.md) [b](cat/demo/SKILL.md)\n", encoding="utf-8")
        r = self.run_validate()
        self.assertIn("README.md: skill guide links cat/demo/SKILL.md more than once", r.stderr)

    def test_getting_started_must_cover_exactly_the_questionnaire_questions(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        q = self.root / "development" / "starting-agent-ready-project" / "references" / "questionnaire.md"
        q.parent.mkdir(parents=True)
        q.write_text("| # | Question |\n| :-- | :--- |\n| 1 | a |\n| 2 | b |\n", encoding="utf-8")
        guide = self.root / "GETTING-STARTED.md"
        both = "## 繁體中文\n#### Q1 x\n#### Q2 y\n\n## English\n#### Q1 x\n#### Q2 y\n"
        guide.write_text(both, encoding="utf-8")
        self.assertEqual(self.run_validate().returncode, 0)
        guide.write_text(both.replace("#### Q2 y\n\n## English", "\n## English"), encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("(繁體中文): lacks a '#### Q2' section", r.stderr)
        guide.write_text(both + "#### Q3 z\n", encoding="utf-8")
        r = self.run_validate()
        self.assertIn("(English): '#### Q3' has no question 3", r.stderr)

    def test_repository_script_without_encoding_fails_validation(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.root / "scripts" / "helper.py").write_text("open('f')\n", encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("scripts/helper.py:1: open(...) without encoding=", r.stderr)

    def test_vendor_manifest_must_list_existing_safe_files(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        manifest = self.skill / "vendor.json"
        manifest.write_text('{"files": ["scripts/tool.py"]}\n', encoding="utf-8")
        self.assertEqual(self.run_validate().returncode, 0)
        for bad, message in (
            ('{"files": ["../x.py"]}', "`..` is not allowed"),
            ('{"files": ["/abs/x.py"]}', "absolute paths are not allowed"),
            ('{"files": ["scripts/missing.py"]}', "does not exist in the skill"),
            ('{"files": []}', "at least one file"),
            ('{"files": ["scripts/tool.py"], "dest": "x"}', "no other key"),
            ("not json", "not valid JSON"),
        ):
            manifest.write_text(bad, encoding="utf-8")
            r = self.run_validate()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn(message, r.stderr)

    def test_two_skills_cannot_vendor_the_same_file_name(self):
        (self.skill / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (self.skill / "vendor.json").write_text('{"files": ["scripts/tool.py"]}\n', encoding="utf-8")
        other = self.root / "cat" / "other"
        (other / "scripts").mkdir(parents=True)
        (other / "assets").mkdir()
        (other / "references").mkdir()
        (other / "SKILL.md").write_text(SKILL_MD.replace("demo", "other"), encoding="utf-8")
        (other / "assets" / "adapter-template.md").write_text("# Adapter\n", encoding="utf-8")
        (other / "references" / "sources.md").write_text(SOURCES_MD, encoding="utf-8")
        (other / "scripts" / "tool.py").write_text("pass\n", encoding="utf-8")
        (other / "vendor.json").write_text('{"files": ["scripts/tool.py"]}\n', encoding="utf-8")
        r = self.run_validate()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("'tool.py' is also vendored by cat/", r.stderr)


class RegistryCheck(unittest.TestCase):
    def test_the_registry_next_to_install_py_is_validated_and_a_broken_one_is_reported(self):
        self.assertEqual(validate.check_registry_file(), [])
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "harnesses.json"
            for text, message in (("not json", "not valid JSON"), ('{"version": 1, "harnesses": {}}', "non-empty object")):
                bad.write_text(text, encoding="utf-8")
                with mock.patch.object(validate.source, "REGISTRY", bad):
                    found = validate.check_registry_file()
                self.assertTrue(any(message in p for p in found), found)
            with mock.patch.object(validate.source, "REGISTRY", Path(tmp) / "missing.json"):
                self.assertIn("is missing", validate.check_registry_file()[0])


if __name__ == "__main__":
    unittest.main()
