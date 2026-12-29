#!/usr/bin/env python3
"""Tests for check_test_value.py (Python 3.9+, standard library only).

Run:  python test_check_test_value.py
Every rule has crafted test files in a temporary folder, with near-misses that must not be flagged; the near-misses
are the shapes that were wrongly flagged on real test suites. Exit status 0 all passed, 1 a test failed.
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
import textwrap
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_test_value as ctv  # noqa: E402

_ROOTS: List[Path] = []


def _clear_readonly(func, path, _exc):
    """rmtree error handler: git objects are read-only on Windows; clear the bit and retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def rmtree(path) -> None:
    """Remove a temporary folder, read-only git objects included."""
    path = Path(path)
    if path in _ROOTS:
        _ROOTS.remove(path)
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(str(path), onexc=_clear_readonly)
    else:
        shutil.rmtree(str(path), onerror=_clear_readonly)


def new_temp(prefix: str) -> Path:
    """A temporary folder that rmtree() must remove again; tearDownModule fails on one that is left."""
    root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    _ROOTS.append(root)
    return root


def tearDownModule() -> None:
    left = [p for p in _ROOTS if p.exists()]
    for p in left:
        rmtree(p)
    assert not left, f"temporary folders left behind: {left}"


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


def kinds(out: str) -> Set[str]:
    """`name:kind` of every finding line."""
    result = set()
    for line in out.splitlines():
        parts = line.split(": ")
        if len(parts) >= 3 and parts[1] in ctv.KINDS and "::" in parts[0]:
            result.add("%s:%s" % (parts[0].split("::", 1)[1], parts[1]))
    return result


class Case(unittest.TestCase):
    def project(self, files: Dict[str, str]) -> Path:
        root = new_temp("ctv-")
        self.addCleanup(rmtree, root)
        for rel, text in files.items():
            write(root, rel, text)
        return root

    def found(self, test_source: str, extra: Optional[Dict[str, str]] = None, audit: bool = False) -> Set[str]:
        """`name:kind` of every finding in tests/test_x.py written from test_source."""
        root = self.project({"tests/test_x.py": test_source, **(extra or {})})
        code, out, err = run(root, "--list", *(["--audit"] if audit else []))
        self.assertEqual((code, err), (0, ""), out)
        return kinds(out)


REPO = {"db/schema.sql": "CREATE TABLE t (a int);\n", "dags/dag.py": "X = 1\n", "manifests/job.yaml": "kind: Job\n", "pyproject.toml": 'version = "1.0"\n'}
PRODUCT = {
    "product/__init__.py": """
        LIMIT = 5
        NAMES = ["a", "b"]
        EXPORT_SQL = "SELECT 1 WHERE exported_at IS NULL"
        SQL = "a"
        OTHER_SQL = "b"
        COLUMNS = ("a", "b")
        ENABLED = True
        REGISTRY = {}
        PLUGINS = ["a"]
        ACTIONS = ["a", "b"]
        HANDLERS = {"core": 1}
        PASSED_ON = ["a"]

        def register(name):
            HANDLERS[name] = len(HANDLERS)
            ACTIONS.append(name)

        register("plugin_a")
        fill(PASSED_ON)
        TWICE = 1
        TWICE = 2
        try:
            import speedups
            HAS_SPEEDUPS = True
        except ImportError:
            HAS_SPEEDUPS = False
        BUILT = tuple(sorted(NAMES))

        class Color:
            RED = 1

        class _Settings:
            DEBUG = False

        settings = _Settings()
    """,
    "product/config.py": 'KEEPS = frozenset({"a", "b"})\n',
}


class ConstantAssert(Case):
    def test_a_marker_that_is_all_the_test_has_and_the_mistakes(self):
        got = self.found(
            """
            from time import sleep
            import product

            def test_placeholder():
                assert True

            def test_only_runs_code():
                sleep(0)
                product.run()
                assert "reached"

            def test_number_with_a_note_is_all_the_test_has():
                product.run()
                assert 1, "reached the end"

            def test_tuple_is_always_true(x):
                assert (x == 1, "x must be one")

            def test_comparison_was_meant(x):
                assert x.status == 200
                assert "foo", repr(x)

            async def test_mistake_in_a_nested_handler(client):
                async def handler(request):
                    data = await request.post()
                    assert b"123", data["name"]
                resp = await client.post("/", handler)
                assert 200 == resp.status
            """
        )
        self.assertEqual(got, {n + ":constant-assert" for n in (
            "test_placeholder", "test_only_runs_code", "test_number_with_a_note_is_all_the_test_has", "test_tuple_is_always_true",
            "test_comparison_was_meant",
            "test_mistake_in_a_nested_handler",
        )})

    def test_near_misses(self):
        got = self.found(
            """
            import pytest
            import product

            def test_deliberate_failure():
                assert False, "unreachable"

            def test_a_value(x=3):
                assert x

            def test_identity(flag):
                assert flag is True

            def test_message_after_a_condition(x):
                assert x == 1, "x must be one"

            def test_dummy_body_of_a_subject_function():
                def subject():
                    assert True
                wrapped = product.wrap(subject)
                assert wrapped.__name__ == "subject"

            def test_number_with_a_note_in_a_subject_function():
                def subject():
                    assert 1, "kept for the rewriter"
                assert product.rewrite(subject).__name__ == "subject"

            def test_the_assert_statement_itself():
                assert 1
                assert 1, 1
                assert lambda x: x
                try:
                    assert 0, "msg"
                except AssertionError as e:
                    assert e.args[0] == "msg"

            def test_marker_in_except_with_a_fail():
                try:
                    product.run()
                except ValueError:
                    assert True
                else:
                    pytest.fail("no error")

            def test_marker_in_a_branch_that_can_fail(hub):
                if {6, 8} <= hub.readers.keys():
                    assert True
                else:
                    assert False

            def test_marker_after_a_real_assert():
                assert product.run() == 1
                assert True

            def test_marker_after_a_fixture_object_checked(pytester):
                result = pytester.runpytest()
                result.stdout.fnmatch_lines(["*1 passed*"])
                assert True
            """
        )
        self.assertEqual(got, set())


class Echo(Case):
    def test_constants_compared_with_the_literal_they_are_assigned_from(self):
        got = self.found(
            """
            import product
            import product.config as cfg
            from product import config

            def test_number():
                assert product.LIMIT == 5

            def test_reversed_and_set():
                assert {"a", "b"} == set(product.NAMES)

            def test_substring_of_a_constant():
                assert "exported_at IS NULL" in product.EXPORT_SQL

            def test_subset():
                assert {"a"} <= set(config.KEEPS)

            def test_two_in_one_assert():
                assert "a" in product.SQL and "b" in product.OTHER_SQL

            def test_tuple_and_flag():
                assert product.COLUMNS == ("a", "b")
                assert product.ENABLED is True

            def test_module_alias():
                assert "b" in cfg.KEEPS
            """,
            PRODUCT,
        )
        self.assertEqual(got, {n + ":echo" for n in (
            "test_number", "test_reversed_and_set", "test_substring_of_a_constant", "test_subset", "test_two_in_one_assert",
            "test_tuple_and_flag", "test_module_alias",
        )})

    def test_a_relative_import_and_the_place_in_the_hint(self):
        root = self.project({
            "tests/test_x.py": "from . import limits\n\ndef test_limit():\n    assert limits.MAX_ROWS == 10\n",
            "tests/limits.py": "MAX_ROWS = 10\n",
        })
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("tests/test_x.py::test_limit: echo: ", out)
        self.assertIn("(tests/limits.py assigns MAX_ROWS that literal)", out)

    def test_near_misses(self):
        got = self.found(
            """
            import httpx
            import product
            import pytest
            import twice
            from product import Color, settings

            def test_enum_member_of_an_imported_class():
                assert Color.RED == 1

            def test_attribute_of_an_imported_object(monkeypatch):
                assert settings.DEBUG is False

            def test_flag_computed_at_import():
                assert product.HAS_SPEEDUPS is True

            def test_value_built_at_import():
                assert product.BUILT == ("a", "b")

            def test_custom_str_of_a_third_party_value():
                assert httpx.codes.NOT_FOUND == 404
                assert str(httpx.codes.NOT_FOUND) == "404"

            def test_len_runs_the_objects_own_method():
                assert len(product.NAMES) == 2

            def test_str_and_int_wrappers():
                assert str(product.LIMIT) == "5"
                assert int(product.LIMIT) == 5

            def test_something_filled_the_list_at_import():
                assert product.PLUGINS == ["a", "b"]

            def test_registry_stays_empty():
                assert product.REGISTRY == {}

            def test_import_does_not_register_the_debug_plugin():
                assert "debug" not in product.HANDLERS
                assert "debug" not in product.ACTIONS

            def test_list_the_module_appends_to():
                assert set(product.ACTIONS) >= {"a", "b"}

            def test_list_the_module_hands_to_a_function():
                assert "a" in product.PASSED_ON

            def test_name_shadowed_by_a_local():
                product = load_consts()
                assert product.LIMIT == 5

            def test_assigned_twice():
                assert product.TWICE == 2

            def test_module_found_twice_in_the_repository():
                assert twice.LIMIT == 5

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
                assert product.SQL != product.OTHER_SQL

            def test_removed_name_stays_absent():
                assert not hasattr(product, "old_name")

            def test_loop_over_constants():
                for name in product.NAMES:
                    assert name == "a"

            def test_local_upper_name():
                LIMIT = 5
                assert LIMIT == 5

            @pytest.mark.parametrize("n", [1, 2])
            def test_subscript(n):
                assert product.COLUMNS[n - 1] == "a"
            """,
            {**PRODUCT, "a/twice.py": "LIMIT = 5\n", "b/twice.py": "LIMIT = 5\n"},
        )
        self.assertEqual(got, set())

    def test_a_constant_the_test_file_patches_is_not_an_echo(self):
        got = self.found(
            """
            import product

            product.LIMIT = 5

            def test_number():
                assert product.LIMIT == 5

            def test_flag(monkeypatch):
                monkeypatch.setattr(product, "ENABLED", True)
                assert product.ENABLED is True
            """,
            PRODUCT,
        )
        self.assertEqual(got, set())


class SourceText(Case):
    def test_a_literal_searched_in_repository_text_inside_an_assert(self):
        got = self.found(
            """
            import re
            from pathlib import Path

            import pytest

            ROOT = Path(__file__).resolve().parents[1]
            SCHEMA = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")
            WORDS = ("CREATE", "TABLE")

            def _read(rel):
                return (ROOT / rel).read_text(encoding="utf-8")

            def test_open_read():
                text = open(ROOT / "db" / "schema.sql", encoding="utf-8").read()
                assert "CREATE TABLE t" in text

            def test_os_path_and_a_slice():
                import os
                src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dags", "dag.py")).read()
                body = src[src.index("X"):]
                assert "= 1" in body.split(";")[0]

            def test_import_inside_and_an_attribute_of_the_code():
                import product as ctl
                assert f'OBJ = "{ctl.OBJ}"' not in SCHEMA
                assert "CREATE" in SCHEMA

            def test_with_open():
                with open(ROOT / "dags" / "dag.py", encoding="utf-8") as fh:
                    src = fh.read()
                assert "X = 1" in src

            def test_module_constant():
                assert "CREATE" in SCHEMA

            def test_not_in():
                assert "DROP" not in SCHEMA

            def test_order_of_two_offsets():
                src = (ROOT / "dags" / "dag.py").read_text()
                assert src.index("X") < src.index("1")

            def test_count_and_find():
                assert SCHEMA.count("t") == 2 and SCHEMA.find("a") > 0

            def test_regex_module():
                assert re.search(r"CREATE TABLE", SCHEMA)

            def test_regex_compared_with_none():
                assert re.search(r"DROP", SCHEMA, re.DOTALL) is None

            def test_regex_compiled():
                rx = re.compile("a int")
                assert rx.search(SCHEMA)

            def test_number_of_matches():
                assert len(re.findall(r"\\w+", _read("dags/dag.py"))) == 3

            def test_helper_with_a_literal():
                assert "kind: Job" in _read("manifests/job.yaml")

            def test_loop_over_literal_names():
                for name in ("dags/dag.py", "db/schema.sql"):
                    assert "\\t" not in (ROOT / name).read_text()

            def test_loop_over_literal_needles():
                for word in WORDS:
                    assert word in SCHEMA, word

            def test_glob_loop():
                for p in (ROOT / "manifests").glob("*.yaml"):
                    assert "Job" in p.read_text()

            def test_any_line():
                lines = SCHEMA.splitlines()
                assert any("CREATE" in line for line in lines)

            def test_lower_and_strip():
                assert "create" in SCHEMA.lower().strip()

            def test_f_string_path():
                assert "X" in open(f"{ROOT}/dags/dag.py").read()

            @pytest.mark.parametrize("rel,word", [("db/schema.sql", "CREATE"), ("dags/dag.py", "X")])
            def test_pairs(rel, word):
                assert word in (ROOT / rel).read_text()

            class TestInAClass:
                def test_method(self):
                    assert "CREATE" in SCHEMA
            """,
            REPO,
        )
        names = {
            "test_open_read", "test_os_path_and_a_slice", "test_import_inside_and_an_attribute_of_the_code", "test_with_open", "test_module_constant", "test_not_in",
            "test_order_of_two_offsets", "test_count_and_find", "test_regex_module", "test_regex_compared_with_none",
            "test_regex_compiled", "test_number_of_matches", "test_helper_with_a_literal", "test_loop_over_literal_names",
            "test_loop_over_literal_needles", "test_glob_loop", "test_any_line", "test_lower_and_strip", "test_f_string_path",
            "test_pairs", "TestInAClass::test_method",
        }
        self.assertEqual(got, {n + ":source-text" for n in names})

    def test_the_hint_names_the_file_and_the_line(self):
        root = self.project({
            "tests/test_x.py": 'from pathlib import Path\n\ndef test_a():\n    text = Path(__file__).parent.parent.joinpath("db", "schema.sql").read_text()\n    assert "CREATE" in text\n',
            **REPO,
        })
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("tests/test_x.py::test_a: source-text: ", out)
        self.assertIn("(reads db/schema.sql, line 5)", out)

    def test_output_checked_against_a_committed_file_is_behaviour(self):
        got = self.found(
            """
            import re
            from pathlib import Path

            import pytest
            import product
            from product import PYTHONS

            ROOT = Path(__file__).resolve().parent.parent
            CI = (ROOT / "manifests" / "job.yaml").read_text()

            def test_generated_file_is_fresh():
                block = product.render()
                committed = (ROOT / "manifests/job.yaml").read_text(encoding="utf-8")
                assert block in committed, "run `python -m product --write` to regenerate"

            def test_output_fragment_in_a_golden_file():
                golden = (ROOT / "db" / "schema.sql").read_text()
                assert product.render() in golden

            def test_output_lines_are_all_allowed():
                allowed = (ROOT / "db/schema.sql").read_text().splitlines()
                for stmt in product.render().split(";"):
                    assert stmt in allowed

            def test_golden_file_equal():
                assert product.render() == (ROOT / "db/schema.sql").read_text()

            def test_cli_reports_the_version_of_the_project_file(cli_runner):
                result = cli_runner("--version")
                pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
                match = re.search(r'^version\\s*=\\s*"(.+?)"', pyproject, re.MULTILINE)
                assert match.group(1) in result.output

            @pytest.mark.parametrize("version", sorted(PYTHONS))
            def test_every_supported_version_is_in_the_ci_file(version):
                slug = version.replace(".", "")
                assert f"- check-py{slug}" in CI, f"add {version}"

            def test_names_the_code_declares_are_in_the_manifest():
                declared = set(re.findall(r"APP_[A-Z]+", (ROOT / "dags" / "dag.py").read_text()))
                assert declared <= product.env_names()
            """,
            REPO,
        )
        self.assertEqual(got, set())

    def test_a_search_outside_an_assert_or_compared_with_output_is_not_the_check(self):
        got = self.found(
            """
            import subprocess
            import sys
            from pathlib import Path

            import pytest
            import yaml
            import product

            ROOT = Path(__file__).resolve().parent.parent

            def test_offset_taken_from_an_input_file():
                src = (ROOT / "dags/dag.py").read_text()
                pos = src.index("X")
                assert product.render(src, pos) == "foo"

            def test_expected_count_taken_from_the_input():
                src = (ROOT / "dags/dag.py").read_text()
                assert product.render(src).lines == src.count("\\n")

            @pytest.mark.parametrize("path", sorted((ROOT / "dags").glob("*.py")), ids=lambda p: p.name)
            def test_examples_run(path):
                src = path.read_text()
                if "# requires: network" in src:
                    pytest.skip("needs network")
                subprocess.run([sys.executable, str(path)], check=True)

            def test_examples_run_in_a_loop():
                for path in sorted((ROOT / "dags").glob("*.py")):
                    if "# requires: network" in path.read_text():
                        continue
                    subprocess.run([sys.executable, str(path)], check=True)

            def test_statements_filtered_then_run():
                text = (ROOT / "db/schema.sql").read_text()
                stmts = [s for s in text.split(";") if "CREATE" in s]
                assert product.apply(stmts) == 1

            def test_text_filter_before_the_parse():
                for p in (ROOT / "manifests").glob("*.yaml"):
                    text = p.read_text()
                    assert "kind" in text
                    assert yaml.safe_load(text)["kind"] == "Job"

            def test_parsed_yaml_dict():
                doc = yaml.safe_load((ROOT / "manifests" / "job.yaml").read_text())
                assert "kind" in doc

            def test_in_on_the_output_of_the_code():
                text = (ROOT / "db" / "schema.sql").read_text()
                assert "CREATE TABLE t" in product.render(text)

            def test_text_is_the_needle():
                text = (ROOT / "db" / "schema.sql").read_text()
                assert text in product.ALL_SCHEMAS

            def test_text_reassigned_to_parsed():
                text = (ROOT / "db" / "schema.sql").read_text()
                text = product.parse(text)
                assert "a" in text
            """,
            REPO,
        )
        self.assertEqual(got, set())

    def test_a_file_the_test_wrote_or_a_folder_it_moved_into_is_not_repository_source(self):
        got = self.found(
            """
            import os
            import shutil
            import tempfile
            from pathlib import Path

            import product
            from somewhere import GENERATED, PROJECT

            ROOT = Path(__file__).resolve().parent.parent

            def test_chdir_then_read_what_the_code_wrote(tmp_path, monkeypatch):
                monkeypatch.chdir(tmp_path)
                product.init()
                assert 'version = "2"' in Path("pyproject.toml").read_text()

            def test_write_then_read(tmp_path, monkeypatch):
                monkeypatch.chdir(tmp_path)
                Path("manifests/job.yaml").write_text("a: 1")
                product.bump()
                assert "a: 2" in Path("manifests/job.yaml").read_text()

            def test_isolated_filesystem(runner):
                with runner.isolated_filesystem():
                    runner.invoke(product.cli, ["init"])
                    with open("pyproject.toml") as f:
                        assert "version" in f.read()

            def test_a_fixture_this_scan_cannot_read_may_move(pytester):
                assert "version" in Path("pyproject.toml").read_text()

            def test_written_under_the_repository_root_without_moving():
                Path("db/schema.sql").write_text("DROP TABLE t;")
                assert "DROP" in Path("db/schema.sql").read_text()

            def test_written_through_the_root_constant():
                (ROOT / "db" / "schema.sql").write_text("DROP TABLE t;")
                assert "DROP" in (ROOT / "db" / "schema.sql").read_text()

            def test_opened_for_writing_first():
                with open(ROOT / "dags" / "dag.py", "w") as f:
                    f.write("Y = 2")
                assert "Y" in open(ROOT / "dags" / "dag.py").read()

            def test_path_handed_to_the_code_first():
                log = ROOT / "db" / "schema.sql"
                product.migrate(log)
                assert "ALTER TABLE" in log.read_text()

            def test_copy_in_a_temporary_folder(tmp_path):
                target = tmp_path / "pyproject.toml"
                shutil.copy(ROOT / "pyproject.toml", target)
                product.bump(target)
                assert 'version = "2"' in target.read_text()

            def test_copy_in_mkdtemp():
                dst = Path(tempfile.mkdtemp()) / "pyproject.toml"
                shutil.copy(ROOT / "pyproject.toml", dst)
                assert "version" in dst.read_text()

            def test_output_folder_from_the_environment():
                out = Path(os.environ["OUT_DIR"]) / "pyproject.toml"
                assert "version" in out.read_text()

            def test_a_file_the_repository_does_not_have():
                product.report("build/report.html")
                assert "<h1>" in open("build/report.html").read()

            def test_a_fixture_path(repo_copy):
                assert "X" in (repo_copy / "dags" / "dag.py").read_text()

            def test_output_dir_constant(out_dir):
                assert "X" in (out_dir / "dags" / "dag.py").read_text()

            def test_a_document():
                assert "usage" in (ROOT / "README.md").read_text()

            def test_a_file_beside_the_test_with_the_name_of_a_root_file():
                assert "version" in (Path(__file__).parent / "pyproject.toml").read_text()

            def test_an_input_file_kept_for_the_tests():
                assert "kind" in (ROOT / "tests" / "data" / "input.yaml").read_text()

            def test_a_root_this_file_does_not_define():
                assert "version" in (PROJECT / "pyproject.toml").read_text()

            def test_a_root_imported_from_the_code(tmp_path):
                assert "version" in (product.PROJECT_DIR / "pyproject.toml").read_text()
                assert "version" in (GENERATED / "pyproject.toml").read_text()
            """,
            {**REPO, "README.md": "usage\n", "tests/data/input.yaml": "kind: x\n", "tests/pyproject.toml": "version = 0\n"},
        )
        self.assertEqual(got, set())

    def test_a_root_constant_imported_from_another_file_is_followed(self):
        test = """
            from tests.support import ROOT, GENERATED

            def test_root():
                assert "version" in (ROOT / "pyproject.toml").read_text()

            def test_elsewhere():
                assert "version" in (GENERATED / "pyproject.toml").read_text()
        """
        support = "import os\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parent.parent\nGENERATED = Path(os.environ['GEN'])\n"
        self.assertEqual(self.found(test, {**REPO, "tests/support.py": support}), {"test_root:source-text"})

    def test_a_path_relative_to_the_working_folder_is_never_repository_source(self):
        got = self.found(
            """
            import unittest
            from pathlib import Path

            import pytest
            import product
            from helpers import cwd
            from test.support import os_helper

            def test_plain_read():
                assert "version" in Path("pyproject.toml").read_text()

            def test_open():
                assert "version" in open("pyproject.toml").read()

            @pytest.mark.usefixtures("in_scratch_project")
            def test_usefixtures_moves():
                assert "version" in Path("pyproject.toml").read_text()

            class TestClassMark:
                pytestmark = pytest.mark.usefixtures("in_scratch_project")

                def test_reads(self):
                    assert "version" in open("pyproject.toml").read()

            def test_autouse_fixture_of_a_conftest_moves():
                product.init()
                assert "version" in Path("pyproject.toml").read_text()

            def test_temp_cwd_helper():
                with os_helper.temp_cwd():
                    product.init()
                    assert "version" in Path("pyproject.toml").read_text()

            def test_cwd_context(tmp_path):
                with cwd(tmp_path):
                    product.init()
                    assert "version" in open("pyproject.toml").read()

            class TestEnterContext(unittest.TestCase):
                def setUp(self):
                    self.enterContext(product.scratch_dir())

                def test_reads(self):
                    assert "version" in Path("pyproject.toml").read_text()
            """,
            {**REPO, "tests/conftest.py": "import pytest\nfrom support import tmp_cwd\n\n@pytest.fixture(autouse=True)\ndef _isolated(tmp_path):\n    with tmp_cwd(tmp_path):\n        yield\n"},
        )
        self.assertEqual(got, set())

    def test_a_test_that_runs_anything_but_reads_is_not_flagged(self):
        got = self.found(
            """
            import subprocess
            import sys
            from pathlib import Path

            import pytest
            import product

            ROOT = Path(__file__).resolve().parent.parent

            def _generate():
                product.build()
                return (ROOT / "manifests" / "job.yaml").read_text()

            def test_guard_on_the_input_the_code_then_runs():
                src = (ROOT / "dags" / "dag.py").read_text()
                assert "X" in src  # the example still defines X
                assert product.run(src) == "1"

            def test_generator_rewrites_a_tracked_file_at_its_default_path():
                product.build()
                text = (ROOT / "manifests" / "job.yaml").read_text()
                assert "kind: Job" in text

            def test_subprocess_generator_then_read():
                subprocess.run([sys.executable, "-m", "product", "--write"], check=True, cwd=ROOT)
                assert "kind: Job" in (ROOT / "manifests/job.yaml").read_text()

            def test_path_handed_as_str():
                target = ROOT / "pyproject.toml"
                product.migrate(str(target))
                assert 'version = "2"' in target.read_text()

            def test_path_in_an_argument_list():
                target = ROOT / "pyproject.toml"
                subprocess.run(["tool", "--in-place", str(target)], check=True)
                assert 'version = "2"' in target.read_text()

            def test_text_partly_made_by_the_code():
                template = (ROOT / "db" / "schema.sql").read_text()
                stmt = template.replace("t", product.table_name())
                assert "CREATE TABLE" in stmt

            def test_helper_that_runs_the_code():
                assert "kind: Job" in _generate()

            def test_fixture_did_the_work(generated):
                assert "kind: Job" in (ROOT / "manifests" / "job.yaml").read_text()

            @pytest.mark.usefixtures("generated")
            def test_fixture_named_in_a_mark():
                assert "kind: Job" in (ROOT / "manifests" / "job.yaml").read_text()

            def test_function_of_the_code_handed_to_a_builtin():
                lines = sorted((ROOT / "db" / "schema.sql").read_text().splitlines(), key=product.rank)
                assert "CREATE" in lines[0]

            def test_entering_an_object_of_the_code():
                with product.session:
                    assert "CREATE" in (ROOT / "db" / "schema.sql").read_text()

            class TestWithSetup:
                def setup_method(self):
                    product.build()

                def test_reads(self):
                    assert "kind: Job" in (ROOT / "manifests" / "job.yaml").read_text()

            class TestWithABase(product.GeneratedCase):
                def test_reads(self):
                    assert "kind: Job" in (ROOT / "manifests" / "job.yaml").read_text()
            """,
            REPO,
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
        self.assertEqual(kinds(out.getvalue()), {"test_tracked:source-text"})


class Audit(Case):
    def test_audit_rules_are_printed_only_on_request_and_never_fail_the_check(self):
        root = self.project({
            "tests/test_x.py": """
                import product

                def test_runs():
                    product.run(1)

                def test_came_back():
                    assert product.build() is not None
            """,
        })
        self.assertEqual(run(root), (0, "", ""))
        code, out, err = run(root, "--audit")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "audit only, never fails the check: 2 finding(s) to read")
        self.assertEqual(kinds(out), {"test_runs:no-assert", "test_came_back:weak-assert"})
        code, out, err = run(root, "--audit", "--list")
        self.assertEqual(code, 0)
        self.assertIn("0 finding(s), 0 baselined, 0 baseline problem(s) in 1 file(s)", out)

    def test_no_assert(self):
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

                def helper(self):
                    product.go()
            """,
            audit=True,
        )
        self.assertEqual(got, {"test_runs:no-assert", "test_empty:no-assert", "TestBox::test_method:no-assert"})

    def test_no_assert_near_misses_from_real_suites(self):
        got = self.found(
            """
            import contextlib
            import subprocess
            import sys
            import warnings

            import pytest
            from hypothesis import given, strategies as st
            from hypothesis.stateful import RuleBasedStateMachine, run_state_machine_as_test

            import product
            from tests.helpers import run_case, BaseCase
            from tests.base import BaseTestCase
            from elsewhere import Unreadable

            @pytest.fixture
            def test_user():
                return product.user()

            @pytest.fixture()
            def test_client(test_user):
                yield product.client(test_user)

            @pytest.fixture(scope="module")
            def test_db():
                db = product.connect()
                yield db
                db.close()

            def _local_helper(x):
                assert x

            def test_raises():
                with pytest.raises(ValueError):
                    product.refuse()

            def test_deprecated_call():
                with pytest.deprecated_call():
                    product.old()

            def test_warnings_as_errors():
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    product.run()

            @pytest.mark.filterwarnings("error")
            def test_no_warning_emitted():
                product.run()

            def test_stateful():
                run_state_machine_as_test(RuleBasedStateMachine)

            @given(st.text())
            def test_property_does_not_crash(s):
                product.run(s)

            def test_pytester(pytester):
                pytester.makepyfile("def test_x(): pass")
                result = pytester.runpytest()
                result.stdout.fnmatch_lines(["*1 passed*"])

            def test_script_fixture(script):
                result = script.pip("install", "x")
                result.did_create(script.site_packages / "x")

            def test_fixture_method_does_the_check(cli):
                cli.run_ok("--version")

            def test_module_fixture_runs_its_own_tests(tutorial_mod):
                tutorial_mod.test_create_item()

            def test_nursery(nursery):
                nursery.start_soon(product.run)

            def test_fixture_called(benchmark):
                benchmark(product.run)

            def test_qt_signal(qtbot):
                with qtbot.waitSignal(product.signal, timeout=100):
                    product.emit()

            @pytest.mark.parametrize("arg,ctx", [(1, contextlib.nullcontext()), (0, pytest.raises(ZeroDivisionError))])
            def test_parametrized_raises(arg, ctx):
                with ctx:
                    product.divide(1, arg)

            @product.fails_with(ValueError)
            def test_decorator_expects_failure():
                product.parse("bad")

            @pytest.mark.mpl_image_compare(baseline_dir="baseline")
            def test_figure_returned_for_comparison():
                return product.plot([1, 2, 3])

            def test_nose_eq():
                from nose.tools import eq_
                eq_(product.run(), "x")

            def test_exit_code():
                if product.run() != 0:
                    sys.exit(1)

            def test_explicit_raise():
                if product.run() != 1:
                    raise AssertionError("bad")

            def test_check_keyword():
                subprocess.run(["x"], check=True)

            def test_mock(mocker):
                m = mocker.patch("product.send")
                product.run()
                m.assert_called_once_with("x")

            def test_helper_in_file():
                _local_helper(product.run())

            def test_helper_in_a_test_side_module():
                run_case(product.run(), "x")

            class TestInherited(BaseCase):
                def test_pair(self):
                    self.run_pair(product.run(), "x")

            class TestInheritedUnittest(BaseTestCase):
                def test_pair(self):
                    self.run_pair(product.run(), "x")

            class TestBaseThatCannotBeRead(Unreadable):
                def test_pair(self):
                    self.run_pair(product.run(), "x")

            def test_slots_empty_cell():
                '''
                Tests that no `ValueError: Cell is empty` exception is raised when
                closure cells are present.
                '''
                product.build(field=1)

            def test_zero_total():
                # Shouldn't throw zero division error
                product.bar(total=0)

            def test_parse_known_args_doesnt_quit_on_help():
                product.parse_known_args(["-h"])

            def test_run_does_not_raise():
                product.run()

            @pytest.mark.skip(reason="later")
            def test_skipped():
                product.run()

            def test_waits_for_a_module():
                pytest.importorskip("numpy")
                product.run()

            def test_refuses():
                with pytest.raises(ValueError):
                    product.build_config(-1)

            def test_accepts():
                product.build_config(2)
            """,
            extra={
                "tests/helpers.py": "def run_case(a, b):\n    assert a == b\n\nclass BaseCase:\n    def run_pair(self, a, b):\n        assert a == b\n",
                "tests/base.py": "import unittest\n\nclass BaseTestCase(unittest.TestCase):\n    def run_pair(self, a, b):\n        self.assertEqual(a, b)\n",
            },
            audit=True,
        )
        self.assertEqual(got, set())

    def test_a_helper_that_checks_nothing_does_not_count(self):
        got = self.found(
            """
            from lib.tools import go
            from tests.base import Base

            def test_calls_product_that_asserts_inside():
                go()

            class TestInheritedHelperWithoutACheck(Base):
                def test_pair(self):
                    self.prepare(1)
            """,
            extra={"lib/tools.py": "def go():\n    assert 1 + 1 == 2\n", "tests/base.py": "class Base:\n    def prepare(self, a):\n        self.a = a\n"},
            audit=True,
        )
        self.assertEqual(got, {"test_calls_product_that_asserts_inside:no-assert", "TestInheritedHelperWithoutACheck::test_pair:no-assert"})

    def test_benchmarks_are_not_listed(self):
        root = self.project({"benchmarks/test_bench.py": "import product\n\ndef test_create():\n    product.create()\n"})
        code, out, err = run(root, "benchmarks/*.py", "--audit")
        self.assertEqual((code, kinds(out)), (0, set()))

    def test_weak_assert(self):
        got = self.found(
            """
            import product

            def test_sole():
                assert product.build() is not None

            def test_two():
                a = product.build()
                assert a is not None
                assert not (product.other() is None)
            """,
            audit=True,
        )
        self.assertEqual(got, {"test_sole:weak-assert", "test_two:weak-assert"})

    def test_weak_assert_near_misses_from_real_suites(self):
        got = self.found(
            """
            import os
            import re
            import shutil
            import xml.etree.ElementTree as ET

            import pytest
            import product

            def test_regex_match_then_none_check():
                m = re.search(r"version (\\d+)", product.render())
                assert m is not None

            def test_walrus_match():
                assert (m := re.match(r"\\d+", product.render())) is not None

            def test_compiled_pattern():
                pat = re.compile(r"\\d+")
                assert pat.search(product.render()) is not None

            def test_optional_lookup_found():
                assert product.find_user("alice") is not None

            def test_dict_get():
                assert product.render().get("key") is not None

            def test_element_found():
                tree = ET.fromstring(product.render())
                assert tree.find(".//item") is not None

            def test_cookie_stored(client):
                client.open()
                assert client.get_cookie("test") is not None

            def test_env_lookup():
                assert os.environ.get("HOME") is not None

            def test_program_on_the_path():
                assert shutil.which("git") is not None

            def test_narrowing_then_call(pytester):
                config = pytester.parseconfigure()
                cache = config.cache
                assert cache is not None
                cache.set("test/broken", [])

            def test_attribute(dt):
                assert dt.tzinfo is not None

            def test_fixture_value(r):
                assert r is not None

            def test_with_another_assert():
                r = product.build()
                assert r is not None
                assert r.value == 1

            def test_in_one_assert():
                r = product.build()
                assert r is not None and r.value == 1

            def test_with_raises():
                assert product.build() is not None
                with pytest.raises(ValueError):
                    product.refuse()

            def test_must_not_crash():
                '''Must not crash on an empty queue.'''
                assert product.drain() is not None
            """,
            audit=True,
        )
        self.assertEqual(got, set())


class Baseline(Case):
    FILES = {
        "tests/test_a.py": """
            def test_one():
                assert True

            def test_two():
                assert "reached"

            class TestBox:
                def test_method(self):
                    assert 1
        """,
    }

    def project_with(self, baseline, files: Optional[Dict[str, str]] = None) -> Path:
        root = self.project({**self.FILES, **(files or {})})
        (root / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
        return root

    def test_a_finding_outside_the_baseline_fails_with_a_fix_line(self):
        root = self.project(self.FILES)
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_one: constant-assert: ", out)
        self.assertIn("tests/test_a.py::TestBox::test_method: constant-assert: ", out)
        self.assertIn("tests/test_a.py::test_two: constant-assert: ", out)
        self.assertIn("3 new finding(s), 0 baseline problem(s)", out)

    def test_every_finding_in_the_baseline_passes(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "a placeholder kept for the demo"},
            {"test": "tests/test_a.py::test_two", "reason": "a marker", "kind": "constant-assert"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "named with its class"},
        ])
        self.assertEqual(run(root, "--baseline", "baseline.json"), (0, "", ""))

    def test_a_kind_limits_what_an_entry_covers(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "r", "kind": "echo"},
            {"test": "tests/test_a.py::test_two", "reason": "r"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "r"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("test_one: constant-assert", out)
        self.assertIn("tests/test_a.py::test_one: stale baseline entry, the test is no longer flagged", out)  # nothing is an echo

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

    def test_stale_entries_fail_and_say_why(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept"},
            {"test": "tests/test_a.py::TestBox::test_method", "reason": "kept"},
            {"test": "tests/test_a.py::test_two", "reason": "kept"},
            {"test": "tests/test_a.py::TestBox::test_fixed", "reason": "kept"},
            {"test": "tests/test_a.py::test_renamed", "reason": "kept"},
            {"test": "tests/test_a.py::TestBox::test_gone", "reason": "kept"},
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

                def test_fixed(self, r):
                    assert r == 2
        """)
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_a.py::test_two: stale baseline entry, the test is no longer flagged; delete the entry", out)
        self.assertIn("tests/test_a.py::TestBox::test_fixed: stale baseline entry, the test is no longer flagged; delete the entry", out)
        self.assertIn("tests/test_a.py::test_renamed: stale baseline entry, the test no longer exists; delete the entry", out)
        self.assertIn("tests/test_a.py::TestBox::test_gone: stale baseline entry, the test no longer exists; delete the entry", out)
        self.assertIn("tests/test_gone.py::test_x: stale baseline entry, the file is gone; delete the entry", out)
        self.assertNotIn("test_one: stale", out)
        self.assertNotIn("test_method: stale", out)
        self.assertIn("0 new finding(s), 5 baseline problem(s)", out)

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

    def test_entries_of_a_file_this_interpreter_cannot_parse_are_left_alone(self):
        entries = [{"test": "tests/test_a.py::" + n, "reason": "kept"} for n in ("test_one", "test_two", "TestBox::test_method")]
        root = self.project_with(entries + [{"test": "tests/test_new_syntax.py::test_m", "reason": "deliberate"}])
        write(root, "tests/test_new_syntax.py", "def test_m(x):\n    match x ->:\n        assert True\n")
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("test_new_syntax.py not scanned (SyntaxError", err)

    def test_manual_entries_are_never_required_to_be_flagged(self):
        entries = [{"test": "tests/test_a.py::" + n, "reason": "kept"} for n in ("test_one", "test_two", "TestBox::test_method")]
        root = self.project_with(entries + [
            {"test": "tests/test_b.py::test_fine", "reason": "found by hand: a loose assert", "kind": "manual"},
            {"test": "tests/test_b.py::TestK::test_manual", "reason": "judged weak", "kind": "manual"},
            {"test": "tests/test_b.py::test_manual", "reason": "the bare method name", "kind": "manual"},
            {"test": "tests/test_b.py::TestK::test_weak", "reason": "None is the refusal", "kind": "weak-assert"},
        ], {"tests/test_b.py": """
            import mod

            def test_fine():
                assert mod.f() == 1

            class TestK:
                def test_weak(self):
                    assert mod.f() is not None

                def test_manual(self):
                    assert mod.f() == 2
        """})
        self.assertEqual(run(root, "--baseline", "baseline.json"), (0, "", ""))
        code, out, err = run(root, "--baseline", "baseline.json", "--audit")
        self.assertEqual(code, 0)
        self.assertIn("tests/test_b.py::TestK::test_weak: weak-assert: ", out)
        self.assertIn("[baselined: None is the refusal]", out)
        (root / "baseline.json").write_text(json.dumps(entries + [
            {"test": "tests/test_b.py::TestK::test_missing", "reason": "found by hand", "kind": "manual"},
            {"test": "tests/test_b.py::TestK::test_gone", "reason": "was weak", "kind": "no-assert"},
        ]), encoding="utf-8")
        code, out, err = run(root, "--baseline", "baseline.json")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_b.py::TestK::test_missing: stale baseline entry, the test no longer exists", out)
        self.assertIn("tests/test_b.py::TestK::test_gone: stale baseline entry, the test no longer exists", out)
        self.assertEqual(out.count("stale"), 2)

    def test_the_baseline_gates_the_blocking_rules_only(self):
        root = self.project_with(
            [{"test": "tests/test_a.py::" + n, "reason": "kept"} for n in ("test_one", "test_two", "TestBox::test_method")]
            + [{"test": "tests/test_b.py::test_runs", "reason": "an audit finding listed without a kind"}],
            {"tests/test_b.py": "import mod\n\ndef test_runs():\n    mod.f()\n"},
        )
        code, out, err = run(root, "--baseline", "baseline.json", "--audit")
        self.assertEqual(code, 1)
        self.assertIn("tests/test_b.py::test_runs: stale baseline entry, the test is no longer flagged", out)
        self.assertIn("tests/test_b.py::test_runs: no-assert: ", out)

    def test_a_bare_method_name_covers_that_method_in_every_class(self):
        files = {"tests/test_a.py": """
            class TestK:
                def test_marker(self):
                    assert True

            class TestL:
                def test_marker(self):
                    assert True
        """}
        root = self.project(files)
        (root / "bare.json").write_text(json.dumps([{"test": "tests/test_a.py::test_marker", "reason": "both"}]), encoding="utf-8")
        (root / "one.json").write_text(json.dumps([{"test": "tests/test_a.py::TestK::test_marker", "reason": "one"}]), encoding="utf-8")
        self.assertEqual(run(root, "--baseline", "bare.json"), (0, "", ""))
        code, out, err = run(root, "--baseline", "one.json")
        self.assertEqual(code, 1)
        self.assertEqual(kinds(out), {"TestL::test_marker:constant-assert"})

    def test_list_prints_everything_and_exits_zero(self):
        root = self.project_with([
            {"test": "tests/test_a.py::test_one", "reason": "kept on purpose"},
            {"test": "tests/test_a.py::test_old", "reason": "kept"},
        ])
        code, out, err = run(root, "--baseline", "baseline.json", "--list")
        self.assertEqual(code, 0)
        self.assertIn("test_one: constant-assert", out)
        self.assertIn("[baselined: kept on purpose]", out)
        self.assertIn("test_two: constant-assert", out)
        self.assertIn("baseline: tests/test_a.py::test_old: stale", out)
        self.assertIn("3 finding(s), 1 baselined, 1 baseline problem(s) in 1 file(s)", out)

    def test_a_clean_project_exits_zero(self):
        root = self.project({"tests/test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"})
        self.assertEqual(run(root), (0, "", ""))


class Robustness(Case):
    def test_deep_expressions_do_not_stop_the_scan(self):
        root = self.project({
            "tests/test_deep.py": "def test_deep():\n    s = " + " + ".join(["'a'"] * 1500) + "\n    assert f(s) == 1\n\ndef test_marker():\n    assert True\n",
            "tests/test_chain.py": "def test_chain():\n    q = b" + "".join(".add(%d)" % i for i in range(600)) + "\n    assert q.build() == 1\n\ndef test_marker():\n    assert True\n",
        })
        code, out, err = run(root, "--audit")
        self.assertEqual((code, err), (1, ""), out)
        self.assertEqual(kinds(out), {"test_marker:constant-assert"})
        self.assertIn("2 new finding(s)", out)

    def test_a_file_too_deep_for_the_parser_is_a_warning(self):
        root = self.project({
            "tests/test_deep2.py": "def test_deep_marker():\n    s = " + " + ".join(["'a'"] * 3000) + "\n    assert True\n",
            "tests/test_deep3.py": "X = " + "[" * 150 + "]" * 150 + "\n\ndef test_nested_lists():\n    assert True\n",
            "tests/test_ok.py": "def test_marker():\n    assert True\n",
        })
        code, out, err = run(root)
        self.assertEqual(code, 1)
        got = kinds(out)
        self.assertIn("test_marker:constant-assert", got)
        for name, file in (("test_deep_marker", "test_deep2.py"), ("test_nested_lists", "test_deep3.py")):
            self.assertTrue(name + ":constant-assert" in got or file + " not scanned" in err, (name, out, err))
        self.assertNotIn("Traceback", err)

    def test_a_test_the_scan_gives_up_on_is_a_warning_and_keeps_its_baseline_entry(self):
        root = self.project({"tests/test_a.py": "def test_one():\n    assert True\n\ndef test_two():\n    assert True\n"})
        (root / "b.json").write_text(json.dumps([{"test": "tests/test_a.py::" + n, "reason": "kept"} for n in ("test_one", "test_two")]), encoding="utf-8")
        original = ctv.Analyzer.constant_assert

        def give_up(self, fn, fi, cls, name):
            if name == "test_two":
                raise RecursionError("maximum recursion depth exceeded")
            return original(self, fn, fi, cls, name)

        ctv.Analyzer.constant_assert = give_up
        try:
            code, out, err = run(root, "--baseline", "b.json")
            self.assertEqual((code, out), (0, ""))
            self.assertIn("warning: tests/test_a.py::test_two not analysed", err)
            code, out, err = run(root)
            self.assertEqual(code, 1)
            self.assertEqual(kinds(out), {"test_one:constant-assert"})
        finally:
            ctv.Analyzer.constant_assert = original

    def test_source_encodings_are_read_as_python_reads_them(self):
        root = self.project({})
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_bom.py").write_bytes('def test_\u4e2d\u6587\u540d\u7a31():\r\n    assert "\u8a0a\u606f"\r\n'.encode("utf-8-sig"))
        (tests / "test_cp950.py").write_bytes("# -*- coding: cp950 -*-\ndef test_big5():\n    s = '\u4e2d\u6587'\n    assert True\n".encode("cp950"))
        (tests / "test_latin1.py").write_bytes("# coding: latin-1\ndef test_l1():\n    s = 'caf\xe9'\n    assert True\n".encode("latin-1"))
        (tests / "test_nul.py").write_bytes(b"def test_n():\n    assert True\x00\n")
        (tests / "test_empty.py").write_bytes(b"")
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertEqual(kinds(out), {"test_\u4e2d\u6587\u540d\u7a31:constant-assert", "test_big5:constant-assert", "test_l1:constant-assert"})
        self.assertIn("test_nul.py not scanned", err)
        self.assertEqual(err.count("not scanned"), 1)

    def test_a_comment_in_another_encoding_is_read_for_the_audit(self):
        root = self.project({})
        (root / "tests").mkdir()
        (root / "tests" / "test_c.py").write_bytes("# coding: cp950\nimport product\n\ndef test_zero():\n    # \u4e0d\u8a72\u62cb\u51fa\u4f8b\u5916: should not raise\n    product.bar(0)\n".encode("cp950"))
        self.assertEqual(run(root, "--audit")[:2], (0, "audit only, never fails the check: 0 finding(s) to read\n"))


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
            ('[{"test": "x", "reason": "r"}]', 'needs a "test"'),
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

    def test_explicit_files_globs_and_excludes_are_relative_to_root(self):
        root = self.project({
            "tests/test_a.py": "def test_a():\n    assert True\n",
            "tests/sub/test_b.py": "def test_b():\n    assert True\n",
            "tests/sub dir[1]/test_br.py": "def test_br():\n    assert True\n",
            "other/check_c.py": "def test_c():\n    assert True\n",
        })
        self.assertEqual(kinds(run(root, "tests/test_a.py")[1]), {"test_a:constant-assert"})
        self.assertEqual(kinds(run(root)[1]), {"test_a:constant-assert", "test_b:constant-assert", "test_br:constant-assert"})
        self.assertEqual(kinds(run(root, "other/*.py")[1]), {"test_c:constant-assert"})
        code, out, err = run(root, "tests/sub dir[1]/test_br.py")  # a name with brackets is a file, not a pattern
        self.assertEqual((code, kinds(out)), (1, {"test_br:constant-assert"}))
        self.assertEqual(kinds(run(root, "--exclude", "tests/sub*/**")[1]), {"test_a:constant-assert"})
        self.assertEqual(run(root, "--exclude", "tests/**")[0], 2)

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
        self.assertIn(b"--audit", done.stdout)
        done = subprocess.run([sys.executable, str(HERE / "check_test_value.py"), "--bogus"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
