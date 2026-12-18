#!/usr/bin/env python3
"""Tests for check_test_value.py (Python 3.9+, standard library only).

Run:  python test_check_test_value.py
Every rule has crafted test files in a temporary folder, with near-misses that must not be flagged. Exit status 0 all
passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from typing import Dict, List, Set, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_test_value as ctv  # noqa: E402
from test_select_tests import new_temp, rmtree, tearDownModule  # noqa: E402,F401


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(str(p), "w", encoding="utf-8", newline="\n") as f:
        f.write(textwrap.dedent(text).lstrip("\n"))


def run(root: Path, *args: str) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ctv.main(["--root", str(root), "--no-git", *args])
        except SystemExit as e:
            code = int(e.code or 0)
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def project(self, files: Dict[str, str]) -> Path:
        root = new_temp("ctv-")
        self.addCleanup(rmtree, root)
        for rel, text in files.items():
            write(root, rel, text)
        return root

    def found(self, test_source: str, extra: Dict[str, str] = None) -> Set[str]:
        """`name:kind` of every finding in tests/test_x.py written from test_source."""
        root = self.project({"tests/test_x.py": test_source, **(extra or {})})
        code, out, err = run(root, "--list")
        self.assertEqual(code, 0, out + err)
        result = set()
        for line in out.splitlines():
            if "::" in line and ": " in line and not line.startswith("baseline:"):
                ident, kind = line.split(": ")[:2]
                result.add("%s:%s" % (ident.split("::", 1)[1], kind))
        return result


SCHEMA = {"db/schema.sql": "CREATE TABLE t (a int);\n", "dags/dag.py": "X = 1\n", "manifests/job.yaml": "kind: Job\n"}


class ConstantAssert(Case):
    def test_constants_that_are_always_true(self):
        got = self.found(
            """
            def test_a():
                assert True

            def test_b():
                assert 1, "never fails"

            def test_c():
                assert ("x == y", "message")
            """
        )
        self.assertEqual(got, {"test_a:constant-assert", "test_b:constant-assert", "test_c:constant-assert"})

    def test_near_misses(self):
        got = self.found(
            """
            def test_deliberate_failure():
                assert False, "unreachable"

            def test_a_value(x=3):
                assert x

            def test_identity(flag):
                assert flag is True

            def test_message_after_a_condition(x):
                assert x == 1, "x must be one"
            """
        )
        self.assertEqual({g for g in got if g.endswith("constant-assert")}, set())


class WeakAssert(Case):
    def test_only_is_not_none(self):
        got = self.found(
            """
            def test_sole(r):
                assert r is not None

            def test_two(a, b):
                assert a is not None
                assert not (b is None)
            """
        )
        self.assertEqual(got, {"test_sole:weak-assert", "test_two:weak-assert"})

    def test_near_misses(self):
        got = self.found(
            """
            import pytest

            def helper_asserting(r):
                assert r == 1

            def test_with_another_assert(r):
                assert r is not None
                assert r.value == 1

            def test_in_one_assert(r):
                assert r is not None and r.value == 1

            def test_with_raises(f, r):
                assert r is not None
                with pytest.raises(ValueError):
                    f()

            def test_with_a_check_call(r, verify_shape):
                verify_shape(r)
                assert r is not None

            def test_with_a_helper_of_the_file(r):
                helper_asserting(r)
                assert r is not None

            def test_unittest_style(self, r):
                self.assertEqual(r, 1)
                assert r is not None

            def test_a_regex_match_is_the_check(text):
                assert re.search(r"^ok \\d+$", text) is not None

            def test_a_program_on_the_path():
                assert shutil.which("git") is not None
            """
        )
        self.assertEqual(got, set())


class NoAssert(Case):
    def test_a_test_that_only_calls_code(self):
        got = self.found(
            """
            import product

            def test_runs():
                product.run(1)
                x = product.load()

            def test_empty():
                pass

            class TestBox:
                def test_method(self):
                    product.go()
            """
        )
        self.assertEqual(got, {"test_runs:no-assert", "test_empty:no-assert", "TestBox::test_method:no-assert"})

    def test_near_misses(self):
        got = self.found(
            """
            import subprocess
            import pytest
            from tests.support import run_scenario
            import product

            def _run_scenario_in_file(x):
                assert x

            def test_raises(f):
                with pytest.raises(ValueError):
                    product.refuse()

            def test_check_call():
                check_everything(product.run())

            def test_check_keyword():
                subprocess.run(["x"], check=True)

            def test_helper_in_file():
                _run_scenario_in_file(product.run())

            def test_helper_in_support_module():
                run_scenario(product.run)

            def test_fixture_callable(runner):
                runner("a")

            def test_mock(mock):
                product.run(mock)
                mock.assert_called_once()

            def test_explicit_raise():
                if product.run() != 1:
                    raise AssertionError("bad")

            @pytest.mark.skip(reason="later")
            def test_skipped():
                product.run()

            def test_waits():
                pytest.skip("not here")

            def helper_not_a_test():
                product.run()

            def test_run_does_not_raise():
                product.run()

            def test_works_without_streams():
                '''echo should not fail when stdout is None.'''
                product.echo("x")
            """,
            extra={"tests/support.py": "def run_scenario(f):\n    assert f() == 1\n"},
        )
        self.assertEqual(got, set())

    def test_the_accepting_side_of_a_refuse_and_accept_pair_passes_by_not_raising(self):
        got = self.found(
            """
            import pytest
            import product

            def test_refuses():
                with pytest.raises(ValueError):
                    product.build_config(-1)

            def test_accepts():
                product.build_config(2)

            def test_runs_something_else():
                product.other_call(2)
            """
        )
        self.assertEqual(got, {"test_runs_something_else:no-assert"})

    def test_a_helper_of_a_non_test_module_does_not_count(self):
        got = self.found(
            """
            from lib.tools import go

            def test_calls_product_that_asserts_inside():
                go()
            """,
            extra={"lib/tools.py": "def go():\n    assert 1 + 1 == 2\n"},
        )
        self.assertEqual(got, {"test_calls_product_that_asserts_inside:no-assert"})


class SourceText(Case):
    def kinds(self, source: str, extra: Dict[str, str] = None) -> Set[str]:
        return {g for g in self.found(source, {**SCHEMA, **(extra or {})}) if g.endswith("source-text")}

    def test_text_of_repository_files(self):
        got = self.kinds(
            """
            import re
            from pathlib import Path

            ROOT = Path(__file__).resolve().parents[1]
            SCHEMA = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")

            def _read(rel):
                return (ROOT / rel).read_text(encoding="utf-8")

            def test_open_read():
                text = open("db/schema.sql", encoding="utf-8").read()
                assert "CREATE TABLE t" in text

            def test_with_open():
                with open(ROOT / "dags" / "dag.py", encoding="utf-8") as fh:
                    src = fh.read()
                assert "X = 1" in src

            def test_module_constant():
                assert "CREATE" in SCHEMA

            def test_not_in():
                assert "DROP" not in SCHEMA

            def test_index():
                src = (ROOT / "dags" / "dag.py").read_text()
                assert src.index("X") < src.index("1")

            def test_find_count():
                assert SCHEMA.count("t") == 2 and SCHEMA.find("a") > 0

            def test_regex_module():
                assert re.search(r"CREATE TABLE", SCHEMA)

            def test_regex_compiled():
                rx = re.compile("a int")
                assert rx.search(SCHEMA)

            def test_findall_on_a_variable():
                names = re.findall(r"\\w+", _read("dags/dag.py"))
                assert names

            def test_helper_with_a_literal():
                assert "kind: Job" in _read("manifests/job.yaml")

            def test_loop_over_literal_names():
                for name in ("dags/dag.py", "db/schema.sql"):
                    assert "\\t" not in (ROOT / name).read_text()

            def test_glob_loop():
                for p in (ROOT / "manifests").glob("*.yaml"):
                    assert "Job" in p.read_text()

            def test_lines():
                lines = SCHEMA.splitlines()
                assert any("CREATE" in line for line in lines)

            def test_lower_and_strip():
                assert "create" in SCHEMA.lower().strip()
            """
        )
        names = {
            "test_open_read", "test_with_open", "test_module_constant", "test_not_in", "test_index", "test_find_count",
            "test_regex_module", "test_regex_compiled", "test_findall_on_a_variable", "test_helper_with_a_literal",
            "test_loop_over_literal_names", "test_glob_loop", "test_lines", "test_lower_and_strip",
        }
        self.assertEqual(got, {n + ":source-text" for n in names})

    def test_parametrized_file_names(self):
        got = self.kinds(
            """
            from pathlib import Path
            import pytest

            ROOT = Path(__file__).parents[1]

            @pytest.mark.parametrize("rel", ["dags/dag.py", "db/schema.sql"])
            def test_each(rel):
                assert "x" in (ROOT / rel).read_text()

            @pytest.mark.parametrize("rel,word", [("db/schema.sql", "CREATE")])
            def test_pairs(rel, word):
                assert word in (ROOT / rel).read_text()
            """
        )
        self.assertEqual(got, {"test_each:source-text", "test_pairs:source-text"})

    def test_near_misses(self):
        got = self.kinds(
            """
            import json
            import re
            from pathlib import Path

            import product
            import yaml

            ROOT = Path(__file__).resolve().parents[1]

            def test_in_on_a_product_output():
                text = (ROOT / "db" / "schema.sql").read_text()
                assert "CREATE TABLE t" in product.render(text)

            def test_parsed_yaml_dict():
                doc = yaml.safe_load((ROOT / "manifests" / "job.yaml").read_text())
                assert "kind" in doc

            def test_parsed_json_and_a_key_in_it():
                data = json.loads((ROOT / "dags" / "dag.py").read_text())
                assert "x" in data

            def test_prefilter_before_parsing():
                for p in (ROOT / "manifests").glob("*.yaml"):
                    text = p.read_text()
                    if "kind: Job" not in text:
                        continue
                    assert yaml.safe_load(text)["kind"] == "Job"

            def test_output_the_test_made(tmp_path):
                out = tmp_path / "result.json"
                product.run(out)
                assert '"ok"' in out.read_text()

            def test_a_file_the_repository_does_not_have():
                assert "x" in (ROOT / "build" / "report.json").read_text()

            def test_a_document():
                assert "usage" in (ROOT / "README.md").read_text()

            def test_text_is_the_needle():
                text = (ROOT / "db" / "schema.sql").read_text()
                assert text in product.ALL_SCHEMAS

            def test_lines_of_a_product_function():
                rows = product.parse((ROOT / "db" / "schema.sql").read_text())
                assert "a" in rows

            def test_only_executes_the_text(db):
                db.execute((ROOT / "db" / "schema.sql").read_text())
                assert db.tables() == ["t"]

            def test_a_fixture_path(repo_copy):
                assert "x" in (repo_copy / "dags" / "dag.py").read_text()

            def test_text_reassigned_to_parsed():
                text = (ROOT / "db" / "schema.sql").read_text()
                text = product.parse(text)
                assert "a" in text
            """,
            extra={"README.md": "usage\n"},
        )
        self.assertEqual(got, set())

    def test_untracked_files_are_not_repository_source(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        root = self.project({
            "tests/test_x.py": """
                from pathlib import Path
                ROOT = Path(__file__).parents[1]

                def test_tracked():
                    assert "a" in (ROOT / "db" / "schema.sql").read_text()

                def test_untracked_output():
                    assert "a" in (ROOT / "db" / "out.sql").read_text()
            """,
            "db/schema.sql": "a\n",
            "db/out.sql": "a\n",
        })
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", "add", "tests/test_x.py", "db/schema.sql"], check=True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ctv.main(["--root", str(root), "--list"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("test_tracked: source-text", out.getvalue())
        self.assertNotIn("test_untracked_output", out.getvalue())


class Echo(Case):
    def test_constants_pinned_to_literals(self):
        got = self.found(
            """
            import product
            from product import config

            def test_number():
                assert product.LIMIT == 5

            def test_reversed_and_set():
                assert {"a", "b"} == set(product.NAMES)

            def test_substring_of_a_constant():
                assert "exported_at IS NULL" in product.EXPORT_SQL

            def test_subset():
                assert {"a"} <= set(config.KEEPS)

            def test_absent_names():
                assert not hasattr(product, "old_name")
                assert not hasattr(product, "older_name")

            def test_two_in_one_assert():
                assert "a" in product.SQL and "b" in product.OTHER_SQL

            def test_tuple_and_flag():
                assert product.COLUMNS == ("a", "b")
                assert product.ENABLED is True
            """
        )
        self.assertEqual(
            got,
            {n + ":echo" for n in (
                "test_number", "test_reversed_and_set", "test_substring_of_a_constant", "test_subset", "test_absent_names",
                "test_two_in_one_assert", "test_tuple_and_flag",
            )},
        )

    def test_near_misses(self):
        got = self.found(
            """
            import product
            import pytest

            def test_constant_inside_a_behaviour_test():
                assert product.run(2) == 4
                assert product.LIMIT == 5

            def test_value_computed_by_code():
                assert product.make_limit() == 5

            def test_a_fixture_not_a_module(config):
                assert config.LIMIT == 5

            def test_lowercase_attribute():
                assert product.limit == 5

            def test_two_constants_and_no_literal():
                assert product.LOW == product.HIGH

            def test_reload_in_a_test(monkeypatch):
                monkeypatch.setenv("LIMIT", "7")
                assert product.reload().LIMIT == 7

            def test_loop_over_constants():
                for name in product.NAMES:
                    assert name == "a"

            def test_absence_next_to_behaviour():
                assert product.run(1) == 1
                assert not hasattr(product, "old_name")

            def test_local_upper_name():
                LIMIT = 5
                assert LIMIT == 5

            @pytest.mark.parametrize("n", [1, 2])
            def test_parametrized(n):
                assert product.LIMIT_TABLE[n] == n
            """
        )
        self.assertEqual({g for g in got if g.endswith(":echo")}, set())


class Baseline(Case):
    FILES = {
        "tests/test_a.py": """
            def test_one():
                assert True

            def test_two(r):
                assert r is not None

            class TestBox:
                def test_method(self):
                    assert 1
        """,
    }

    def project_with(self, baseline) -> Path:
        root = self.project(self.FILES)
        (root / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
        return root

    def test_a_finding_outside_the_baseline_fails_with_a_fix_line(self):
        root = self.project(self.FILES)
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_one: constant-assert: ", out)
        self.assertIn("tests/test_a.py::TestBox::test_method: constant-assert: ", out)
        self.assertIn("tests/test_a.py::test_two: weak-assert: ", out)

    def test_every_finding_in_the_baseline_passes(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "a placeholder kept for the demo"},
            {"test": "tests/test_a.py::test_two", "reason": "None is the refusal", "kind": "weak-assert"},
            {"test": "tests/test_a.py::test_method", "reason": "the method name alone matches"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 0, out)
        self.assertEqual(out, "")

    def test_a_kind_limits_what_an_entry_covers(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "r", "kind": "echo"},
            {"test": "tests/test_a.py::test_two", "reason": "r"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "r"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("test_one: constant-assert", out)
        self.assertIn("stale baseline entry, is no longer flagged", out)  # the echo entry flags nothing

    def test_an_entry_without_a_reason_fails(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "  "},
            {"test": "tests/test_a.py::test_two"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "kept"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_one: baseline entry has no reason", out)
        self.assertIn("tests/test_a.py::test_two: baseline entry has no reason", out)
        self.assertNotIn("test_method: baseline entry has no reason", out)

    def test_stale_entries_fail_and_say_to_delete_them(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "kept"},
            {"test": "tests/test_a.py::test_two", "reason": "kept"},
            {"test": "tests/test_a.py::test_renamed", "reason": "kept"},
            {"test": "tests/test_gone.py::test_x", "reason": "kept"},
        ])
        write(root, "tests/test_a.py", """
            def test_one():
                assert True

            def test_two(r):
                assert r == 1

            class TestBox:
                def test_method(self):
                    assert 1
        """)
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_two: stale baseline entry, is no longer flagged; delete the entry", out)
        self.assertIn("tests/test_a.py::test_renamed: stale baseline entry, the test no longer exists; delete the entry", out)
        self.assertIn("tests/test_gone.py::test_x: stale baseline entry, the file is gone; delete the entry", out)
        self.assertNotIn("test_one: stale", out)
        self.assertNotIn("test_method: stale", out)

    def test_entries_for_files_that_were_not_scanned_are_left_alone(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept"},
            {"test": "tests/test_b.py::test_other", "reason": "kept"},
        ])
        write(root, "tests/test_b.py", "def test_other(r):\n    assert r == 1\n")
        code, out, err = run(root, "tests/test_b.py", "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_b.py::test_other: stale", out)
        self.assertNotIn("tests/test_a.py", out)

    def test_manual_entries_are_never_required_to_be_flagged(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept"},
            {"test": "tests/test_a.py::test_two", "reason": "kept"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "kept"},
            {"test": "tests/test_a.py::test_one", "reason": "found by hand: a loose assert", "kind": "manual"},
            {"test": "tests/test_a.py::test_missing", "reason": "found by hand", "kind": "manual"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_missing: stale baseline entry, the test no longer exists", out)
        self.assertEqual(out.count("stale"), 1)

    def test_list_prints_everything_and_exits_zero(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept on purpose"},
            {"test": "tests/test_a.py::test_old", "reason": "kept"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json", "--list")
        self.assertEqual(code, 0)
        self.assertIn("test_one: constant-assert", out)
        self.assertIn("[baselined: kept on purpose]", out)
        self.assertIn("test_two: weak-assert", out)
        self.assertIn("baseline: tests/test_a.py::test_old: stale", out)
        self.assertIn("3 finding(s), 1 baselined, 1 baseline problem(s) in 1 file(s)", out)

    def test_a_clean_project_exits_zero(self):
        root = self.project({"tests/test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"})
        code, out, err = run(root)
        self.assertEqual((code, out), (0, ""))


class Usage(Case):
    def test_no_matching_file_is_a_usage_error(self):
        root = self.project({"README.md": "x\n"})
        code, out, err = run(root)
        self.assertEqual(code, 2)
        self.assertIn("no test file matches", err)

    def test_a_baseline_that_is_not_a_list_of_entries_is_a_usage_error(self):
        root = self.project({"tests/test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"})
        for text, needle in (
            ("{", "cannot read the baseline"),
            ('{"test": "x"}', "must be a JSON list"),
            ('[{"reason": "r"}]', 'needs a "test"'),
            ('[{"test": "tests/test_a.py::test_a", "reason": "r", "kind": "nope"}]', "unknown kind"),
        ):
            (root / "b.json").write_text(text, encoding="utf-8")
            code, out, err = run(root, "--baseline", "b.json")
            self.assertEqual(code, 2, text)
            self.assertIn(needle, err)
        code, out, err = run(root, "--baseline", "missing.json")
        self.assertEqual(code, 2)

    def test_bad_options_exit_two(self):
        root = self.project({"tests/test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"})
        self.assertEqual(run(root, "--nope")[0], 2)
        self.assertEqual(run(root / "missing")[0], 2)

    def test_a_file_that_does_not_parse_is_reported_and_skipped(self):
        root = self.project({"tests/test_a.py": "def test_a(:\n", "tests/test_b.py": "def test_b():\n    assert True\n"})
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("test_a.py not scanned", err)
        self.assertIn("tests/test_b.py::test_b: constant-assert", out)

    def test_explicit_files_and_globs_are_relative_to_root(self):
        root = self.project({
            "tests/test_a.py": "def test_a():\n    assert True\n",
            "tests/sub/test_b.py": "def test_b():\n    assert True\n",
            "other/check_c.py": "def test_c():\n    assert True\n",
        })
        self.assertEqual(run(root, "tests/test_a.py")[1].count("constant-assert"), 1)
        out = run(root, "--list")[1]
        self.assertIn("test_a.py", out)
        self.assertIn("test_b.py", out)
        self.assertNotIn("check_c", out)
        self.assertIn("check_c", run(root, "other/*.py", "--list")[1])

    def test_output_is_utf8_and_names_may_be_non_ascii(self):
        root = self.project({"tests/test_a.py": "def test_\u00e9\u4e2d():\n    assert True  # \u4e2d\u6587\n"})
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("test_\u00e9\u4e2d: constant-assert", out)


class Cli(unittest.TestCase):
    def test_help_and_exit_code_of_the_script(self):
        done = subprocess.run([sys.executable, str(HERE / "check_test_value.py"), "--help"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 0)
        self.assertIn(b"--baseline", done.stdout)
        done = subprocess.run([sys.executable, str(HERE / "check_test_value.py"), "--bogus"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
