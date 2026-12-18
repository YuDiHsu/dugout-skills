#!/usr/bin/env python3
"""End-to-end tests of the recorder and the selector together (Python 3.9+; needs pytest and coverage, else skipped).

Run:  python test_select_tests_recorder.py            (all tests)
A synthetic project with one test file per way a test can depend on a repository file is recorded once with a real
pytest run; each scenario then changes one file, asks the selector and restores the file. Scenarios cover the ways the
recorder must see a dependency: a static import, an import-time constant, importlib with a variable, a Python
subprocess (`-m`, a script path, an explicit env, a nested pytest, code on stdin), a data file, a folder listing, a file
named in an external program's arguments, a program's declared reads, a fixture of a wider scope, parametrize reading a
file at collection, a plugin, and the files that run everything. Also: pytest-xdist, a store recorded at an older commit,
a failed test, a partial run, and a changed environment.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import select_tests as st  # noqa: E402
from test_select_tests import git, has_git, new_temp, rmtree, tearDownModule, write  # noqa: E402,F401

RECORDER = HERE.parent / "assets" / "select_tests_recorder.py"
HAVE = all(importlib.util.find_spec(m) is not None for m in ("pytest", "coverage")) and RECORDER.exists()
HAVE_XDIST = importlib.util.find_spec("xdist") is not None

MAP = {
    "test_roots": ["tests"],
    "always_all": ["uv.lock", "pytest.ini", "**/conftest.py", "tools/select_tests*.py"],
    "docs_only": ["**/*.md"],
    "external_reads": {"git": [], "sh": ["scripts/**"], "docker": ["Dockerfile", "docker/**"]},
}
PYTEST_INI = "[pytest]\ntestpaths = tests\npythonpath = tools\naddopts = -p select_tests_recorder --select-map tests/test-map.json -p no:cacheprovider -p pkg.hook\n"
FILES: Dict[str, str] = {
    "pytest.ini": PYTEST_INI,
    "uv.lock": "# lock\n",
    "README.md": "# project\n",
    "pkg/__init__.py": "",
    "pkg/a.py": "def f():\n    return 1\n",
    "pkg/cli.py": "from pkg import a\n\nif __name__ == '__main__':\n    print(a.f())\n",
    "pkg/dyn.py": "X = 5\n",
    "pkg/hook.py": "LOADED = True\n",
    "pkg/mod_const.py": "CONST = 7\n",
    "pkg/uses_const.py": "from pkg.mod_const import CONST\n\ndef get():\n    return CONST\n",
    "conf/data.json": '{"a": 1}\n',
    "conf/fix.json": '{"f": 1}\n',
    "conf/cases.json": "[1, 2]\n",
    "conf/list/one.txt": "1\n",
    "scripts/run.sh": "echo hi\n",
    "Dockerfile": "FROM scratch\n",
    "docker/extra.txt": "x\n",
    "extra/loaded.py": "V = 1\n",
    "extra/stdin_script.py": "print('stdin')\n",
    "extra2/xmod.py": "print(1)\n",
    "examples/pytest.ini": "[pytest]\n",
    "examples/helper_mod.py": "VALUE = 1\n",
    "examples/conftest.py": "import pytest\nfrom helper_mod import VALUE\n\n@pytest.fixture\ndef one():\n    return VALUE\n",
    "examples/test_demo.py": "def test_demo(one):\n    assert one == 1\n",
    "tests/conftest.py": (
        "import json\nimport pytest\n\n@pytest.fixture(scope='session')\ndef cfg():\n"
        "    with open('conf/fix.json', encoding='utf-8') as fh:\n        return json.load(fh)\n"
    ),
    "tests/test_always.py": "def test_always():\n    assert True\n",
    "tests/test_import.py": "from pkg import a\n\ndef test_import():\n    assert a.f() == 1\n",
    "tests/test_const.py": "from pkg import uses_const\n\ndef test_const():\n    assert uses_const.get() == 7\n",
    "tests/test_dyn.py": (
        "import importlib\n\ndef test_dyn():\n    name = 'pkg.' + 'dyn'\n    assert importlib.import_module(name).X == 5\n"
    ),
    "tests/test_data.py": "import json\n\ndef test_data():\n    assert json.load(open('conf/data.json'))['a'] == 1\n",
    "tests/test_list.py": "import os\n\ndef test_list():\n    assert os.listdir('conf/list') == ['one.txt']\n",
    "tests/test_sub_module.py": (
        "import subprocess, sys\n\ndef test_sub_module():\n"
        "    r = subprocess.run([sys.executable, '-m', 'pkg.cli'], capture_output=True, text=True)\n    assert r.stdout.strip() == '1'\n"
    ),
    "tests/test_sp_alias.py": (
        "import subprocess as sp, sys\n\ndef test_alias():\n    run = sp.run\n"
        "    r = run([sys.executable, 'pkg/cli.py'], capture_output=True, text=True)\n    assert r.stdout.strip() == '1'\n"
    ),
    "tests/test_stdin.py": (
        "import subprocess, sys\nfrom pathlib import Path\n\ndef test_stdin():\n"
        "    code = Path('extra/stdin_script.py').read_text()\n"
        "    r = subprocess.run([sys.executable, '-'], input=code, capture_output=True, text=True)\n    assert r.returncode == 0\n"
    ),
    "tests/test_pythonpath.py": (
        "import os, subprocess, sys\n\ndef test_pythonpath():\n    env = dict(os.environ, PYTHONPATH=os.path.abspath('extra2'))\n"
        "    r = subprocess.run([sys.executable, '-m', 'xmod'], env=env, capture_output=True, text=True)\n    assert r.stdout.strip() == '1'\n"
    ),
    "tests/test_nested.py": (
        "import subprocess, sys\n\ndef test_nested():\n    r = subprocess.run(\n"
        "        [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-c', 'examples/pytest.ini', '--rootdir', 'examples', 'examples'],\n"
        "        capture_output=True, text=True)\n    assert r.returncode == 0, r.stdout\n"
    ),
    "tests/test_find_spec.py": (
        "import importlib.util\n\ndef test_find_spec():\n"
        "    spec = importlib.util.spec_from_file_location('loaded', 'extra/loaded.py')\n"
        "    mod = importlib.util.module_from_spec(spec)\n    spec.loader.exec_module(mod)\n    assert mod.V == 1\n"
    ),
    "tests/test_sh.py": (
        "import subprocess\n\ndef test_sh():\n    try:\n        subprocess.run(['sh', 'scripts/run.sh'], capture_output=True)\n"
        "    except OSError:\n        pass\n"
    ),
    "tests/test_docker.py": (
        "import subprocess\n\ndef test_docker():\n    try:\n        subprocess.run(['docker', 'build', '-f', 'Dockerfile', '-t', 'x'], capture_output=True)\n"
        "    except OSError:\n        pass\n"
    ),
    "tests/test_git.py": (
        "import subprocess\n\ndef test_git():\n    try:\n        subprocess.run(['git', '--version'], capture_output=True)\n"
        "    except OSError:\n        pass\n"
    ),
    "tests/test_stderr.py": (
        "import subprocess, sys\n\ndef test_a_traced_child_keeps_its_output_and_status():\n"
        "    r = subprocess.run([sys.executable, '-c', \"import sys; sys.stderr.write('boom\\\\n'); sys.exit(3)\"], capture_output=True, text=True)\n"
        "    assert (r.returncode, r.stdout, r.stderr) == (3, '', 'boom\\n')\n"
    ),
    "tests/test_fix_one.py": "def test_fix_one(cfg):\n    assert cfg['f'] == 1\n",
    "tests/test_fix_two.py": "def test_fix_two(cfg):\n    assert cfg['f'] == 1\n",
    "tests/test_param.py": (
        "import json\nimport pytest\n\nCASES = json.load(open('conf/cases.json'))\n\n"
        "@pytest.mark.parametrize('c', CASES)\ndef test_param(c):\n    assert c\n"
    ),
}
TESTS = sorted(p for p in FILES if p.startswith("tests/test_"))


def project(files: Optional[Dict[str, str]] = None, cfg: Optional[dict] = None, use_git: bool = False) -> Path:
    root = new_temp("select-tests-e2e-")
    for rel, text in {**FILES, **(files or {})}.items():
        write(root, rel, text)
    write(root, "tests/test-map.json", json.dumps(cfg or MAP))
    tools = root / "tools"
    tools.mkdir()
    shutil.copyfile(HERE / "select_tests.py", tools / "select_tests.py")
    shutil.copyfile(RECORDER, tools / "select_tests_recorder.py")
    if use_git:
        write(root, ".gitignore", ".select-tests/\n__pycache__/\n")
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
    return root


def run_pytest(root: Path, *args: str, record: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(root / "tools")]), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    for name in ("SELECT_TESTS_RECORD", "PYTHONWARNDEFAULTENCODING", "PYTHONWARNINGS"):  # third-party code is not held to our encoding rule
        env.pop(name, None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args], cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8"
    )


def select(root: Path, *args: str) -> List[str]:
    env = {**os.environ, "PYTHONUTF8": "1"}
    done = subprocess.run(
        [sys.executable, str(root / "tools" / "select_tests.py"), "--root", str(root), "--map", "tests/test-map.json", *args],
        capture_output=True, text=True, encoding="utf-8", env=env,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def store_of(root: Path) -> dict:
    return json.loads((root / ".select-tests" / "store.json").read_text(encoding="utf-8"))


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
class RunTests(unittest.TestCase):
    def project(self, **kw) -> Path:
        root = project(**kw)
        self.addCleanup(rmtree, root)
        return root

    def test_a_failed_test_is_selected_until_it_passes_and_a_selected_run_updates_only_its_tests(self):
        root = self.project(files={"tests/test_bad.py": "def test_bad():\n    assert False\n"})
        done = run_pytest(root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual(select(root), ["tests/test_bad.py"])
        write(root, "tests/test_bad.py", "def test_bad():\n    assert True\n")
        self.assertEqual(select(root), ["tests/test_bad.py"])
        before = store_of(root)["tests"]
        self.assertEqual(run_pytest(root, "tests/test_bad.py").returncode, 0)
        after = store_of(root)["tests"]
        self.assertEqual(after["tests/test_bad.py::test_bad"]["outcome"], "passed")
        self.assertEqual({k: v for k, v in after.items() if "test_bad" not in k}, {k: v for k, v in before.items() if "test_bad" not in k})
        self.assertEqual(select(root), [])

    def test_a_run_under_another_fingerprint_starts_a_new_store(self):
        root = self.project()
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "uv.lock", "# another lock\n")
        self.assertEqual(select(root), ["ALL"])
        self.assertEqual(run_pytest(root, "tests/test_always.py").returncode, 0)
        self.assertEqual({r["file"] for r in store_of(root)["tests"].values()}, {"tests/test_always.py"})
        self.assertEqual(select(root), sorted(set(TESTS) - {"tests/test_always.py"}))  # the others have no record yet

    def test_recording_can_be_switched_off_and_the_tests_that_ran_are_selected_again(self):
        root = self.project()
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "pkg/dyn.py", "X = 5  # edited\n")
        self.assertEqual(select(root), ["tests/test_dyn.py"])
        self.assertEqual(run_pytest(root, "--select-record", "off", "tests/test_dyn.py").returncode, 0)
        self.assertEqual(select(root), ["tests/test_dyn.py"])
        self.assertEqual(run_pytest(root, "tests/test_dyn.py").returncode, 0)
        self.assertEqual(select(root), [])

    def test_the_recorder_needs_a_map(self):
        root = self.project()
        write(root, "pytest.ini", "[pytest]\npythonpath = tools\naddopts = -p select_tests_recorder -p no:cacheprovider\n")
        done = run_pytest(root, "tests/test_always.py")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--select-map", done.stdout + done.stderr)

    @unittest.skipUnless(has_git(), "needs git")
    def test_a_store_recorded_at_an_older_commit_stays_correct_after_commits(self):
        root = self.project(use_git=True)
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "pkg/dyn.py", "X = 7\n")
        git(root, "commit", "-q", "-am", "dyn")
        write(root, "conf/data.json", '{"a": 3}\n')
        git(root, "commit", "-q", "-am", "data")
        git(root, "checkout", "-q", "HEAD~2")  # back to the recorded commit: nothing differs from the record
        self.assertEqual(select(root), [])
        git(root, "checkout", "-q", "-")
        self.assertEqual(select(root), ["tests/test_data.py", "tests/test_dyn.py"])
        self.assertEqual(select(root, "--rev", "HEAD"), ["tests/test_data.py", "tests/test_dyn.py"])
        self.assertEqual(select(root, "--rev", "HEAD~1"), ["tests/test_dyn.py"])

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_under_xdist_the_workers_record_and_the_controller_writes_one_store(self):
        root = self.project()
        done = run_pytest(root, "-n", "2")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        tests = store_of(root)["tests"]
        self.assertEqual({r["file"] for r in tests.values()}, set(TESTS))
        self.assertIn("pkg/a.py", {d[0] for d in tests["tests/test_sub_module.py::test_sub_module"]["deps"]})
        write(root, "pkg/dyn.py", "X = 5  # edited\n")
        self.assertEqual(select(root), ["tests/test_dyn.py"])

    def test_a_child_process_that_cannot_be_traced_makes_the_test_depend_on_everything(self):
        root = self.project(files={
            "tests/test_untraced.py": (
                "import subprocess, sys\n\ndef test_untraced():\n"
                "    r = subprocess.run([sys.executable, '-S', '-I', '-c', 'print(1)'], capture_output=True, text=True)\n    assert r.returncode == 0\n"
            ),
        })
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertEqual(select(root), [])
        write(root, "extra/new_thing.py", "X = 1\n")
        got = select(root)
        self.assertIn("tests/test_untraced.py", got)  # an untraced Python process may have read anything
        self.assertNotIn("tests/test_always.py", got)

    def test_untraced_rules_make_listed_tests_depend_on_their_sources(self):
        cfg = {**MAP, "untraced": [{"tests": ["tests/test_always.py"], "sources": ["jvm/**"]}]}
        root = self.project(files={"jvm/job.scala": "object J\n"}, cfg=cfg)
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertEqual(select(root), [])
        write(root, "jvm/job.scala", "object J2\n")
        self.assertEqual(select(root), ["tests/test_always.py"])

    def test_an_untraced_rule_replaces_the_whole_repository_watch_of_an_untraced_process(self):
        untraced = {
            "tests/test_untraced.py": (
                "import subprocess, sys\n\ndef test_untraced():\n"
                "    r = subprocess.run([sys.executable, '-S', '-I', '-c', 'print(1)'], capture_output=True, text=True)\n    assert r.returncode == 0\n"
            ),
            "jvm/job.scala": "object J\n",
        }
        cfg = {**MAP, "untraced": [{"tests": ["tests/test_untraced.py"], "sources": ["jvm/**"]}]}
        root = self.project(files=untraced, cfg=cfg)
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "extra/new_thing.py", "X = 1\n")
        self.assertNotIn("tests/test_untraced.py", select(root))
        write(root, "jvm/job.scala", "object J2\n")
        self.assertEqual(select(root), ["tests/test_untraced.py"])

    def test_a_forked_process_is_not_traced_and_so_the_test_depends_on_everything(self):
        if not hasattr(os, "fork"):
            self.skipTest("no os.fork on this platform")
        root = self.project(files={
            "tests/test_fork.py": (
                "import os\n\ndef test_fork():\n    pid = os.fork()\n    if pid == 0:\n        os._exit(0)\n    os.waitpid(pid, 0)\n"
            ),
        })
        self.assertEqual(run_pytest(root).returncode, 0)
        write(root, "extra/new_thing.py", "X = 1\n")
        self.assertIn("tests/test_fork.py", select(root))


if __name__ == "__main__":
    unittest.main()
