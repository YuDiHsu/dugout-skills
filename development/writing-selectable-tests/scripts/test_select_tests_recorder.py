#!/usr/bin/env python3
"""End-to-end tests of the recorder and the selector together (Python 3.9+; needs pytest and coverage, else skipped).

Run:  python test_select_tests_recorder.py            (this file)
A synthetic project with one test file per way a test can depend on a repository file is recorded once with a real
pytest run; each scenario then changes one file, asks the selector and restores the file. Scenarios cover the ways the
recorder must see a dependency: a static import, an import-time constant, importlib with a variable, a Python
subprocess (`-m`, a script path, an explicit env, a nested pytest, code on stdin), a data file, a folder listing, a file
named in an external program's arguments, a program's declared reads, a fixture of a wider scope, parametrize reading a
file at collection, a plugin, and the files that run everything. Also here: what a test looked for and did not find or
copied, where the map comes from, and what a spawned command line names. The fixtures are in
select_tests_recorder_testlib.py; stored records across runs are tested in test_select_tests_recorder_runs.py, child
processes in test_select_tests_recorder_processes.py, shared work in test_select_tests_recorder_shared.py.
"""

from __future__ import annotations

import importlib.abc
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set

from select_tests_recorder_testlib import (
    HAVE, HAVE_XDIST, HERE, MAP, MINI_INI, MINI_MAP, RECORDER, TESTS, MiniCase, mini, project, run_pytest, select, store_of,
)
from test_select_tests import new_temp, rmtree, tearDownModule, write  # noqa: F401


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class ScenarioTests(unittest.TestCase):
    """One recorded run of the whole synthetic project; each test changes a file and restores it."""

    root: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = project()
        cls.addClassCleanup(rmtree, cls.root)
        done = run_pytest(cls.root)
        assert done.returncode == 0, done.stdout + done.stderr

    def changed(self, changes: Dict[str, Optional[str]]) -> Set[str]:
        """Apply changes (text, or None to delete), select, restore the files; the set of test files, or {'ALL'}."""
        saved: Dict[str, Optional[bytes]] = {}
        try:
            for rel, text in changes.items():
                path = self.root / rel
                saved[rel] = path.read_bytes() if path.exists() else None
                if text is None:
                    path.unlink()
                else:
                    write(self.root, rel, text)
            return set(select(self.root))
        finally:
            for rel, data in saved.items():
                path = self.root / rel
                if data is None:
                    if path.exists():
                        path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)

    def test_the_recorded_run_selects_nothing(self):
        self.assertEqual(select(self.root), [])

    def test_every_test_was_recorded_with_its_files(self):
        tests = store_of(self.root)["tests"]
        self.assertEqual({r["file"] for r in tests.values()}, set(TESTS))
        deps = {k: {d[0] for d in v["deps"]} for k, v in tests.items()}
        self.assertIn("pkg/a.py", deps["tests/test_import.py::test_import"])
        self.assertNotIn("conf/data.json", deps["tests/test_import.py::test_import"])
        self.assertIn("pkg/a.py", deps["tests/test_sub_module.py::test_sub_module"])  # traced in the child process

    def test_a_static_import(self):
        got = self.changed({"pkg/a.py": "def f():\n    return 2\n"})
        self.assertTrue({"tests/test_import.py", "tests/test_sub_module.py", "tests/test_sp_alias.py"} <= got, got)
        self.assertFalse(got & {"tests/test_data.py", "tests/test_list.py", "tests/test_always.py", "tests/test_docker.py", "tests/test_dyn.py"}, got)

    def test_a_constant_that_only_runs_at_import_time(self):
        self.assertEqual(self.changed({"pkg/mod_const.py": "CONST = 8\n"}), {"tests/test_const.py"})

    def test_a_python_subprocess_started_with_dash_m_and_with_a_script_path(self):
        self.assertEqual(self.changed({"pkg/cli.py": "from pkg import a\nprint(a.f())\n"}), {"tests/test_sub_module.py", "tests/test_sp_alias.py"})

    def test_importlib_with_a_variable_name(self):
        self.assertEqual(self.changed({"pkg/dyn.py": "X = 6\n"}), {"tests/test_dyn.py"})

    def test_a_data_file_that_was_opened(self):
        self.assertEqual(self.changed({"conf/data.json": '{"a": 2}\n'}), {"tests/test_data.py"})

    def test_a_file_added_to_or_removed_from_a_listed_folder(self):
        self.assertEqual(self.changed({"conf/list/two.txt": "2\n"}), {"tests/test_list.py"})
        self.assertEqual(self.changed({"conf/list/one.txt": None}), {"tests/test_list.py"})
        self.assertEqual(self.changed({"conf/unlisted/new.txt": "x\n"}), set())

    def test_a_file_named_in_the_arguments_of_an_external_program(self):
        self.assertEqual(self.changed({"scripts/run.sh": "echo changed\n"}), {"tests/test_sh.py"})

    def test_the_files_a_declared_program_may_read(self):
        self.assertEqual(self.changed({"docker/extra.txt": "y\n"}), {"tests/test_docker.py"})
        self.assertEqual(self.changed({"Dockerfile": "FROM busybox\n"}), {"tests/test_docker.py"})
        self.assertFalse(self.changed({"pkg/a.py": "def f():\n    return 3\n"}) & {"tests/test_docker.py", "tests/test_git.py"})

    def test_a_program_that_declares_it_reads_nothing_is_never_selected_for_a_file(self):
        self.assertNotIn("tests/test_git.py", self.changed({"extra/new_thing.py": "X = 1\n", "docker/extra.txt": "z\n"}))

    def test_a_program_that_is_not_declared_watches_the_repository_except_docs(self):
        cfg = {**MAP, "external_reads": {"git": []}}
        root = project(cfg=cfg)
        self.addCleanup(rmtree, root)
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "extra/new_thing.py", "X = 1\n")
        self.assertEqual(set(select(root)), {"tests/test_sh.py", "tests/test_docker.py"})
        write(root, "README.md", "docs\n")
        os.unlink(root / "extra" / "new_thing.py")
        self.assertEqual(select(root), [])

    def test_a_file_loaded_by_path_with_importlib_util(self):
        self.assertEqual(self.changed({"extra/loaded.py": "V = 2\n"}), {"tests/test_find_spec.py"})

    def test_code_given_to_python_on_standard_input(self):
        self.assertEqual(self.changed({"extra/stdin_script.py": "print('changed')\n"}), {"tests/test_stdin.py"})

    def test_a_python_subprocess_with_an_explicit_env(self):
        self.assertEqual(self.changed({"extra2/xmod.py": "print(1)  # edited\n"}), {"tests/test_pythonpath.py"})

    def test_a_nested_pytest_run_and_its_conftest(self):
        self.assertEqual(self.changed({"examples/test_demo.py": "def test_demo(one):\n    assert one\n"}), {"tests/test_nested.py"})
        self.assertEqual(self.changed({"examples/helper_mod.py": "VALUE = 1  # edited\n"}), {"tests/test_nested.py"})
        self.assertEqual(self.changed({"examples/conftest.py": "import pytest\nfrom helper_mod import VALUE\n\n@pytest.fixture\ndef one():\n    return VALUE\n# edited\n"}), {"ALL"})

    def test_a_session_fixture_counts_for_every_test_that_uses_it(self):
        self.assertEqual(self.changed({"conf/fix.json": '{"f": 2}\n'}), {"tests/test_fix_one.py", "tests/test_fix_two.py"})

    def test_parametrize_reading_a_file_at_collection(self):
        self.assertEqual(self.changed({"conf/cases.json": "[1, 2, 3]\n"}), {"tests/test_param.py"})

    def test_a_plugin_loaded_by_the_test_runner_counts_for_every_test(self):
        self.assertEqual(self.changed({"pkg/hook.py": "LOADED = False\n"}), set(TESTS))

    def test_the_files_the_map_names_run_everything(self):
        for rel in ("tests/conftest.py", "uv.lock", "pytest.ini", "tools/select_tests_recorder.py", "tools/select_tests.py", "tests/test-map.json"):
            got = self.changed({rel: (self.root / rel).read_text(encoding="utf-8") + ("\n\n" if rel.endswith(".json") else "\n# edited\n")})
            self.assertEqual(got, {"ALL"}, rel)

    def test_a_changed_test_file_and_a_new_one(self):
        self.assertEqual(self.changed({"tests/test_always.py": "def test_always():\n    assert 1\n"}), {"tests/test_always.py"})
        self.assertEqual(self.changed({"tests/test_new.py": "def test_new():\n    pass\n"}), {"tests/test_new.py"})

    def test_a_deleted_dependency(self):
        self.assertEqual(self.changed({"pkg/dyn.py": None}), {"tests/test_dyn.py"})

    def test_a_document_selects_nothing(self):
        self.assertEqual(self.changed({"README.md": "# changed\n"}), set())


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class LookupTests(MiniCase):
    # -- what a test looked for and did not find, and what it copied
    def test_a_file_that_was_looked_for_and_did_not_exist_selects_the_test_when_it_is_created(self):
        root = self.recorded({
            "tests/test_open.py": (
                "def test_open():\n    try:\n        open('local.json', encoding='utf-8')\n    except FileNotFoundError:\n        pass\n"
            ),
            "tests/test_import.py": (
                "def test_import():\n    try:\n        import local_settings  # noqa: F401\n    except ImportError:\n        pass\n"
            ),
            "tests/test_other.py": "def test_other():\n    pass\n",
        })
        self.assertEqual(self.selected_after(root, "local.json", "{}\n"), ["tests/test_open.py"])
        self.assertEqual(self.selected_after(root, "local_settings.py", "X = 1\n"), ["tests/test_import.py"])
        self.assertEqual(self.selected_after(root, "unrelated.json", "{}\n"), [])

    def test_a_submodule_that_a_from_import_did_not_find_selects_the_test_when_it_is_created(self):
        root = self.recorded({
            "app/__init__.py": "",
            "app/mod.py": "try:\n    from . import local2\nexcept ImportError:\n    local2 = None\n",
            "tests/test_absolute.py": "def test_absolute():\n    try:\n        from app import local_settings  # noqa: F401\n    except ImportError:\n        pass\n",
            "tests/test_relative.py": "def test_relative():\n    from app import mod  # noqa: F401\n",
        })
        self.assertEqual(self.selected_after(root, "app/local_settings.py", "X = 1\n"), ["tests/test_absolute.py"])
        self.assertEqual(self.selected_after(root, "app/local2/__init__.py", "X = 1\n"), ["tests/test_relative.py"])

    def test_a_plugin_outside_the_repository_that_reads_a_file_between_tests_counts(self):
        plugins = new_temp("select-tests-plugin-")
        self.addCleanup(rmtree, plugins)
        write(plugins, "extplug.py", "def pytest_collection_modifyitems(items):\n    open('quarantine.txt', encoding='utf-8').read()\n")
        ini = MINI_INI.replace("-p select_tests_recorder", "-p extplug -p select_tests_recorder")
        root = self.mini({
            "pytest.ini": ini, "quarantine.txt": "q\n",
            "tests/test_a.py": "def test_a():\n    pass\n", "tests/test_b.py": "def test_b():\n    pass\n",
        })
        done = run_pytest(root, extra_path=[str(plugins)])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.selected_after(root, "quarantine.txt", "changed\n"), ["tests/test_a.py", "tests/test_b.py"])

    def test_a_module_that_collects_no_test_still_has_a_record_and_its_dependencies(self):
        root = self.recorded({
            "tests/test_skipped.py": "import pytest\n\npytest.importorskip('no_such_package_xyz')\n\ndef test_x():\n    pass\n",
            "tests/test_other.py": "def test_other():\n    pass\n",
        })
        self.assertIn("tests/test_skipped.py", {r["file"] for r in store_of(root)["tests"].values()})
        self.assertEqual(select(root), [])
        out = subprocess.run(
            [sys.executable, str(HERE / "check_test_map.py"), "--root", str(root), "--map", "tests/test-map.json"], capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertEqual(self.selected_after(root, "no_such_package_xyz.py", "X = 1\n"), ["tests/test_skipped.py"])

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_what_the_xdist_controller_reads_at_start_up_counts_for_every_test(self):
        root = self.recorded({
            "tests/conftest.py": (
                "def pytest_configure(config):\n    if not hasattr(config, 'workerinput'):\n        open('session.txt', encoding='utf-8').read()\n\n"
                "def pytest_configure_node(node):\n    open('node.txt', encoding='utf-8').read()\n"
            ),
            "session.txt": "s\n", "node.txt": "n\n",
            "tests/test_a.py": "def test_a():\n    pass\n", "tests/test_b.py": "def test_b():\n    pass\n",
        }, None, "-n", "2")
        for rel in ("session.txt", "node.txt"):
            self.assertEqual(self.selected_after(root, rel, "changed\n"), ["tests/test_a.py", "tests/test_b.py"], rel)

    def test_a_folder_or_file_copied_with_shutil_counts_as_read(self):
        root = self.recorded({
            "fixtures/proj/a.txt": "A\n", "fixtures/one.txt": "1\n", "fixtures/moved.txt": "m\n",
            "tests/test_tree.py": (
                "import shutil\n\ndef test_tree(tmp_path):\n    shutil.copytree('fixtures/proj', tmp_path / 'p')\n"
                "    assert (tmp_path / 'p' / 'a.txt').exists()\n"
            ),
            "tests/test_copy2.py": (
                "import shutil\n\ndef test_copy2(tmp_path):\n    shutil.copy2('fixtures/one.txt', tmp_path / 'x.txt')\n"
                "    assert (tmp_path / 'x.txt').exists()\n"
            ),
        })
        self.assertEqual(self.selected_after(root, "fixtures/proj/a.txt", "changed\n"), ["tests/test_tree.py"])
        self.assertEqual(self.selected_after(root, "fixtures/proj/new.txt", "new\n"), ["tests/test_tree.py"])
        self.assertEqual(self.selected_after(root, "fixtures/one.txt", "changed\n"), ["tests/test_copy2.py"])

    def test_a_folder_named_like_a_test_runner_package_inside_the_repository_is_still_listed(self):
        root = self.recorded({
            "app/coverage/__init__.py": "", "app/coverage/first.py": "X = 1\n",
            "tests/test_regions.py": "import os\n\ndef test_regions():\n    assert 'first.py' in os.listdir('app/coverage')\n",
        })
        self.assertEqual(self.selected_after(root, "app/coverage/second.py", "Y = 1\n"), ["tests/test_regions.py"])


ONE_TEST = {"pkg/a.py": "def f():\n    return 1\n", "tests/test_one.py": "from pkg import a\n\ndef test_one():\n    assert a.f() == 1\n"}


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class OptionTests(unittest.TestCase):
    """Where the map comes from, and what an absolute glob records (one small project each)."""

    def project(self, files: Dict[str, str], ini: str = MINI_INI) -> Path:
        root = mini({**files, "pytest.ini": ini})
        self.addCleanup(rmtree, root)
        return root

    def outside_map(self) -> Path:
        folder = new_temp("select-tests-map-")
        self.addCleanup(rmtree, folder)
        write(folder, "shared-map.json", json.dumps({**MINI_MAP, "store": ".select-tests/shared-store.json"}))
        return folder / "shared-map.json"

    def test_an_absolute_glob_records_the_folder_it_lists_and_nothing_else(self):
        root = self.project({
            "data/one.txt": "1\n",
            "tests/test_glob.py": (
                "import glob, os\n\nROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n\n"
                "def test_lists():\n    assert len(glob.glob(os.path.join(ROOT, 'data', '*.txt'))) == 1\n"
            ),
        })
        done = run_pytest(root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        listed = {d[0] if isinstance(d, list) else d for d in store_of(root)["tests"]["tests/test_glob.py::test_lists"]["dirs"]}
        self.assertEqual(listed, {"data"})  # the absolute pattern used to add a folder made by joining it to the working folder
        write(root, "data/two.txt", "2\n")
        self.assertEqual(select(root), ["tests/test_glob.py"])

    def test_an_absolute_map_as_a_separate_argument_fails_with_the_way_out(self):
        root = self.project(ONE_TEST)
        outside = self.outside_map()
        done = run_pytest(root, "-p", "select_tests_recorder", "--select-map", str(outside))
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        self.assertIn("as a separate argument", done.stderr)
        self.assertIn(f"--select-map={outside}", done.stderr)
        self.assertIn("SELECT_TESTS_MAP", done.stderr)
        self.assertFalse((root / ".select-tests").exists())

    def test_an_absolute_map_inside_the_invocation_folder_works_without_a_configuration_file(self):
        base = ("-p", "select_tests_recorder", "-p", "no:cacheprovider")
        for extra in ({}, {"setup.py": "from setuptools import setup\nsetup()\n"}):  # no pytest configuration at all, or only a setup.py
            root = self.project({**ONE_TEST, **extra})
            (root / "pytest.ini").unlink()
            done = run_pytest(root, *base, "--select-map", str(root / "tests" / "test-map.json"))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(store_of(root)["tests"]["tests/test_one.py::test_one"]["file"], "tests/test_one.py")
            write(root, "pkg/a.py", "def f():\n    return 1  # changed\n")
            self.assertEqual(select(root), ["tests/test_one.py"])
            outside = self.outside_map()
            done = run_pytest(root, *base, "--select-map", str(outside))
            self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
            self.assertIn("outside the folder pytest was started in", done.stderr)

    def test_an_absolute_map_as_one_word_or_from_the_environment_keeps_the_rootdir(self):
        outside = self.outside_map()
        root = self.project(ONE_TEST)
        done = run_pytest(root, f"--select-map={outside}")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("tests/test_one.py::test_one", json.loads((root / ".select-tests" / "shared-store.json").read_text(encoding="utf-8"))["tests"])
        root = self.project(ONE_TEST, ini=MINI_INI.replace(" --select-map tests/test-map.json", ""))
        self.assertNotIn("--select-map", (root / "pytest.ini").read_text(encoding="utf-8"))
        os.environ["SELECT_TESTS_MAP"] = str(outside)
        self.addCleanup(os.environ.pop, "SELECT_TESTS_MAP", None)
        done = run_pytest(root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        record = json.loads((root / ".select-tests" / "shared-store.json").read_text(encoding="utf-8"))["tests"]["tests/test_one.py::test_one"]
        self.assertEqual(record["file"], "tests/test_one.py")  # paths start at the project, not at the folder of the map
        os.environ.pop("SELECT_TESTS_MAP")
        done = run_pytest(root)
        self.assertEqual(done.returncode, 4)
        self.assertIn("needs --select-map=FILE or SELECT_TESTS_MAP", done.stderr)


class SpawnFactsTests(unittest.TestCase):
    """What a spawned command line names, without running a project (the recorder is loaded as a module)."""

    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("select_tests_recorder_under_test", RECORDER)
        assert spec is not None and spec.loader is not None
        cls.rec = importlib.util.module_from_spec(spec)
        assert isinstance(spec.loader, importlib.abc.InspectLoader)
        spec.loader.exec_module(cls.rec)

    def setUp(self) -> None:
        self.root = new_temp("select-tests-facts-")
        self.addCleanup(rmtree, self.root)
        write(self.root, "data/a.txt", "a\n")
        self.rec.Rec.root, self.rec.Rec.root_n = str(self.root), os.path.normcase(str(self.root))
        self.addCleanup(setattr, self.rec.Rec, "root", None)

    def facts(self, argv: List[str]) -> dict:
        return self.rec.spawn_facts([{"id": "1", "argv": argv, "cwd": str(self.root)}])

    def test_the_arguments_after_a_windows_shell_switch_are_the_command_line(self):
        got = self.facts(["cmd", "/c", "type", "data\\a.txt"])
        self.assertEqual(got["programs"], {"type"})
        self.assertEqual(got["files"], {"data/a.txt"})

    def test_a_powershell_command_script_is_one_program_and_its_words_are_scanned_for_paths(self):
        script = "$ErrorActionPreference = 'Stop'; Get-ChildItem data | ForEach-Object { $_.Name }; if ($LASTEXITCODE) { exit 1 }; Get-Content data\\a.txt"
        for argv in (
            ["pwsh", "-NoProfile", "-Command", script],
            ["powershell.exe", "-NoLogo", "-Command", script],
            ["pwsh", "-c", script],
            ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "-Command", "Get-Content", "data\\a.txt;", "exit", "0"],
        ):
            got = self.facts(argv)
            self.assertEqual(len(got["programs"]), 1, argv)
            self.assertIn(next(iter(got["programs"])), ("pwsh", "powershell"))  # not $erroractionpreference, foreach-object, if, exit
            self.assertEqual(got["files"], {"data/a.txt"}, argv)
        self.assertEqual(self.facts(["pwsh", "-Command", script])["folders"], {"data"})
        quoted = self.facts(["pwsh", "-Command", "& \"Get-Content 'data/a.txt'\"; exit 0"])
        self.assertEqual((quoted["programs"], quoted["files"]), ({"pwsh"}, {"data/a.txt"}))

    def test_powershell_started_through_another_shell_or_as_one_command_line_is_still_one_program(self):
        inner = "pwsh -NoProfile -Command \"Get-Content 'data/a.txt'; exit 0\""
        self.assertEqual(self.facts(["cmd", "/c", inner])["programs"], {"pwsh"})
        self.assertEqual(self.facts(["cmd", "/c", inner])["files"], {"data/a.txt"})
        self.assertEqual(self.facts([inner])["programs"], {"pwsh"})  # shell=True hands over one string
        got = self.facts(["sh", "-c", inner])
        self.assertEqual((got["programs"], got["files"]), ({"pwsh"}, {"data/a.txt"}))
        self.assertEqual(self.facts(["pwsh", "-File", "data/a.txt"])["programs"], {"pwsh"})  # a script file was never split
        self.assertEqual(self.facts(["pwsh", "-Command", "python tool.py; exit 0"])["expected"], 1)  # Python in the script is still expected

    def test_programs_before_and_after_powershell_in_a_line_of_another_shell_stay_recorded(self):
        chain = self.facts(["cmd", "/c", 'pwsh -NoProfile -Command "Get-Content data/a.txt; exit 0" && git --version'])
        self.assertEqual((chain["programs"], chain["files"]), ({"pwsh", "git"}, {"data/a.txt"}))  # git was lost in the script words
        posix = self.facts(["sh", "-c", "pwsh -Command \"Get-Content 'data/a.txt'; exit 0\"; terraform validate"])
        self.assertEqual((posix["programs"], posix["files"]), ({"pwsh", "terraform"}, {"data/a.txt"}))
        one = self.facts(['pwsh -NoProfile -Command "Get-Item data | Out-Null" && docker build .'])
        self.assertEqual(one["programs"], {"pwsh", "docker"})
        before = self.facts(["cmd", "/c", 'git --version && pwsh -Command "exit 0" || docker ps'])
        self.assertEqual(before["programs"], {"git", "pwsh", "docker"})

    def test_a_shell_line_is_cut_at_its_operators_outside_quotes_only(self):
        parts = self.rec.shell_parts
        self.assertEqual(parts('a "x; y" && b | c; d & e\nf', True), ['a "x; y"', "b", "c", "d", "e", "f"])
        self.assertEqual(parts("a 'x && y' || b", True), ["a 'x && y'", "b"])
        self.assertEqual(parts("a 'x && y' || b", False), ["a 'x", "y'", "b"])  # cmd knows no single quotes
        self.assertEqual(parts('a "say \\"x; y\\"" ; b', True), ['a "say \\"x; y\\""', "b"])
        self.assertEqual(parts("find . -exec rm {} \\; ; b 2>&1", True), ["find . -exec rm {} \\;", "b 2>&1"])
        got = self.facts(["sh", "-c", "git commit -m 'one; two' && bash -c 'docker ps; kubectl get pods'"])
        self.assertEqual(got["programs"], {"git", "bash", "docker", "kubectl"})  # the message is no program, the inner script is split
        self.assertEqual(self.facts(["sh", "-c", "env X=1 sh -c 'make all; make test'"])["programs"], {"env", "make"})

    def test_the_folder_of_a_glob_pattern_is_the_part_before_its_first_wildcard(self):
        folder = self.rec.glob_folder
        data = str(self.root / "data")
        for pattern in (os.path.join(data, "*.txt"), data.replace("\\", "/") + "/**/*.txt", os.path.join(data, "a?.txt")):
            got = folder(pattern, ".")
            self.assertTrue(os.path.isabs(got), got)  # an absolute pattern was joined to the base and named a folder that does not exist
            self.assertEqual(self.rec.rel_of(got), "data", pattern)
        self.assertEqual(self.rec.rel_of(folder(os.path.join(str(self.root), "*.txt"), "elsewhere")), "")
        self.assertEqual(folder("/repo/tests/*.py"), "/repo/tests")
        self.assertEqual(folder("C:\\repo\\tests\\**\\*.py"), "C:/repo/tests")
        self.assertEqual((folder("/*.py"), folder("C:/*.py")), ("/", "C:/"))
        self.assertEqual(folder("data/*.txt", str(self.root)), os.path.join(str(self.root), "data"))
        self.assertEqual((folder("*.txt", "sub"), folder("*.txt")), ("sub", "."))

    def test_the_arguments_after_a_posix_shell_script_string_are_scanned_too(self):
        got = self.facts(["sh", "-c", 'cat "$1"', "sh", "data/a.txt"])
        self.assertIn("cat", got["programs"])
        self.assertEqual(got["files"], {"data/a.txt"})

    def test_the_name_of_a_process_is_unique_even_when_the_operating_system_reuses_its_id(self):
        tags = set()
        for _ in range(3):
            done = subprocess.run(
                [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(RECORDER.parent)!r}); import select_tests_recorder as r; print(r.PROCESS_TAG)"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            tags.add(done.stdout.strip().split("-", 1)[1])  # the part after the process id
        self.assertEqual(len(tags), 3)  # a process id alone repeats over a long run and made two children one

    def test_two_identical_commands_count_twice(self):
        spawn = {"argv": ["python", "-c", "pass"], "cwd": str(self.root)}
        got = self.rec.spawn_facts([{**spawn, "id": "1"}, {**spawn, "id": "2"}])
        self.assertEqual(got["expected"], 2)
        ev = self.rec.Events()
        ev.spawns.update({"1": {**spawn, "id": "1"}})
        other = self.rec.Events()
        other.spawns.update({"1": {**spawn, "id": "1"}, "2": {**spawn, "id": "2"}})
        ev.merge(other)
        self.assertEqual(self.rec.spawn_facts(list(ev.spawns.values()))["expected"], 2)  # the same spawn seen in two scopes is one spawn


if __name__ == "__main__":
    unittest.main()
