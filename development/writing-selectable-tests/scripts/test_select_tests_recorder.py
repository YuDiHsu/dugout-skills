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
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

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


def run_pytest(root: Path, *args: str, record: bool = True, extra_path: Sequence[str] = ()) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(root / "tools"), *extra_path]), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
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


MINI_INI = "[pytest]\ntestpaths = tests\npythonpath = tools\naddopts = -p select_tests_recorder --select-map tests/test-map.json -p no:cacheprovider\n"
MINI_MAP = {
    "test_roots": ["tests"],
    "always_all": ["pytest.ini", "**/conftest.py", "tools/select_tests*.py"],
    "docs_only": ["**/*.md"],
    "external_reads": {"git": [], "sh": [], "cat": []},
}


def mini(files: Dict[str, str], cfg: Optional[dict] = None) -> Path:
    """A project with only the given files: one recorded run costs about a second."""
    root = new_temp("select-tests-mini-")
    for rel, text in {"pytest.ini": MINI_INI, "pkg/__init__.py": "", **files}.items():
        write(root, rel, text)
    write(root, "tests/test-map.json", json.dumps(cfg or MINI_MAP))
    (root / "tools").mkdir()
    shutil.copyfile(HERE / "select_tests.py", root / "tools" / "select_tests.py")
    shutil.copyfile(RECORDER, root / "tools" / "select_tests_recorder.py")
    return root


def many_tests(count: int, body: str) -> str:
    return "".join(f"def test_{i}():\n    {body}\n\n" for i in range(count))


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class GapTests(unittest.TestCase):
    """Dependencies a recorder can miss when tests share work, run partly, or run in other processes (one project each)."""

    def mini(self, files: Dict[str, str], cfg: Optional[dict] = None) -> Path:
        root = mini(files, cfg)
        self.addCleanup(rmtree, root)
        return root

    def recorded(self, files: Dict[str, str], cfg: Optional[dict] = None, *args: str) -> Path:
        root = self.mini(files, cfg)
        done = run_pytest(root, *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return root

    def selected_after(self, root: Path, rel: str, text: str) -> List[str]:
        path = root / rel
        saved = path.read_bytes() if path.exists() else None
        try:
            write(root, rel, text)
            return select(root)
        finally:
            if saved is None:
                path.unlink()
            else:
                path.write_bytes(saved)

    # -- tests that share work
    def test_a_result_cached_by_a_helper_still_counts_for_every_test_that_reaches_the_helper(self):
        helper = (
            "import functools, json\n_CFG = None\n\n@functools.lru_cache(maxsize=None)\ndef load():\n"
            "    with open('data/cfg.json', encoding='utf-8') as fh:\n        return json.load(fh)\n\n"
            "def singleton():\n    global _CFG\n    if _CFG is None:\n        with open('data/single.json', encoding='utf-8') as fh:\n"
            "            _CFG = json.load(fh)\n    return _CFG\n"
        )
        root = self.recorded({
            "pkg/helper.py": helper, "data/cfg.json": '{"a": 1}\n', "data/single.json": '{"s": 1}\n',
            "tests/test_a.py": "from pkg import helper\n\ndef test_a():\n    assert helper.load()['a'] == 1\n    assert helper.singleton()['s'] == 1\n",
            "tests/test_b.py": "from pkg import helper\n\ndef test_b():\n    assert helper.load()['a'] == 1\n    assert helper.singleton()['s'] == 1\n",
            "tests/test_c.py": "def test_c():\n    pass\n",
        })
        self.assertEqual(self.selected_after(root, "data/cfg.json", '{"a": 2}\n'), ["tests/test_a.py", "tests/test_b.py"])
        self.assertEqual(self.selected_after(root, "data/single.json", '{"s": 2}\n'), ["tests/test_a.py", "tests/test_b.py"])

    def test_a_cached_python_subprocess_result_counts_for_the_tests_that_reach_the_caller(self):
        helper = (
            "import functools, subprocess, sys\n\n@functools.lru_cache(maxsize=None)\ndef answer():\n"
            "    return subprocess.run([sys.executable, 'pkg/worker.py'], capture_output=True, text=True).stdout.strip()\n"
        )
        root = self.recorded({
            "pkg/helper.py": helper, "pkg/worker.py": "print(1)\n",
            "tests/test_a.py": "from pkg import helper\n\ndef test_a():\n    assert helper.answer() == '1'\n",
            "tests/test_b.py": "from pkg import helper\n\ndef test_b():\n    assert helper.answer() == '1'\n",
        })
        self.assertEqual(self.selected_after(root, "pkg/worker.py", "print(1)  # edited\n"), ["tests/test_a.py", "tests/test_b.py"])

    def test_a_child_is_attributed_to_the_code_that_started_it_and_not_to_its_neighbours(self):
        root = self.recorded({
            "pkg/helper.py": "import subprocess, sys\n\ndef run_worker():\n    subprocess.run([sys.executable, 'pkg/worker.py'], check=True)\n",
            "pkg/helper2.py": (
                "import subprocess\n\ndef version():\n    try:\n        subprocess.run(['git', '--version'], capture_output=True)\n"
                "    except OSError:\n        pass\n"
            ),
            "pkg/worker.py": "print(1)\n",
            "tests/test_a.py": "from pkg import helper, helper2\n\ndef test_a():\n    helper.run_worker()\n    helper2.version()\n",
            "tests/test_b.py": "from pkg import helper2\n\ndef test_b():\n    helper2.version()\n",
        })
        tests = store_of(root)["tests"]
        self.assertEqual([k for k, v in tests.items() if v["incomplete"]], [])
        self.assertEqual(self.selected_after(root, "pkg/worker.py", "print(1)  # edited\n"), ["tests/test_a.py"])

    def test_a_result_cached_through_a_callback_counts_for_every_test_that_reaches_the_cache(self):
        files = {
            "pkg/cache.py": "_C = {}\n\ndef get(key, loader):\n    if key not in _C:\n        _C[key] = loader()\n    return _C[key]\n",
            "data/cfg.json": '{"a": 1}\n',
        }
        for name in ("a", "b"):
            files[f"tests/test_{name}.py"] = (
                f"from pkg import cache\n\ndef test_{name}():\n    cache.get('cfg', lambda: open('data/cfg.json', encoding='utf-8').read())\n"
            )
        root = self.recorded(files)
        self.assertEqual(self.selected_after(root, "data/cfg.json", '{"a": 2}\n'), ["tests/test_a.py", "tests/test_b.py"])

    def test_a_file_the_run_generates_and_rewrites_does_not_select_its_readers_forever(self):
        if not has_git():
            self.skipTest("needs git")
        files = {
            "build/gen.txt": "0\n",
            "tests/test_a_reads.py": "def test_reads():\n    open('build/gen.txt', encoding='utf-8').read()\n",
            "tests/test_b_writes.py": (
                "import time\n\ndef test_writes():\n    open('build/gen.txt', 'w', encoding='utf-8').write(str(time.time_ns()))\n"
            ),
            "tests/test_c_reads.py": "def test_reads_again():\n    open('build/gen.txt', encoding='utf-8').read()\n",
            ".gitignore": "build/\n.select-tests/\n__pycache__/\n",
        }
        root = self.mini(files)
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        for _ in range(2):
            self.assertEqual(run_pytest(root).returncode, 0)
            self.assertEqual(select(root), [])  # the generated file is an output of the run, not an input that changed

    def test_a_file_tracked_by_git_that_a_test_rewrites_is_still_selected_afterwards(self):
        if not has_git():
            self.skipTest("needs git")
        root = self.mini({
            "pkg/lib.py": "V = 1\n",
            "tests/test_a_lib.py": "from pkg import lib\n\ndef test_lib():\n    assert lib.V == 1\n",
            "tests/test_z_rewrites.py": "def test_rewrite():\n    open('pkg/lib.py', 'w', encoding='utf-8').write('V = 2\\n')\n",
            ".gitignore": ".select-tests/\n__pycache__/\n",
        })
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertIn("tests/test_a_lib.py", select(root))

    def test_a_dependency_rewritten_later_in_the_run_is_selected_afterwards(self):
        root = self.mini({
            "pkg/lib.py": "V = 1\n",
            "tests/test_a_lib.py": "from pkg import lib\n\ndef test_lib():\n    assert lib.V == 1\n",
            "tests/test_z_rewrites.py": "def test_rewrite():\n    open('pkg/lib.py', 'w', encoding='utf-8').write('V = 2\\n')\n",
        })
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertIn("tests/test_a_lib.py", select(root))  # it saw V = 1; the file is V = 2 now

    def test_work_done_between_tests_by_a_conftest_hook_counts_for_every_test(self):
        root = self.recorded({
            "tests/conftest.py": (
                "def pytest_sessionstart(session):\n    open('session.txt', encoding='utf-8').read()\n\n"
                "def pytest_collection_modifyitems(items):\n    open('quarantine.txt', encoding='utf-8').read()\n\n"
                "def pytest_sessionfinish(session):\n    open('finish.txt', encoding='utf-8').read()\n"
            ),
            "session.txt": "s\n", "quarantine.txt": "q\n", "finish.txt": "f\n",
            "tests/test_a.py": "def test_a():\n    pass\n", "tests/test_b.py": "def test_b():\n    pass\n",
        })
        for rel in ("session.txt", "quarantine.txt", "finish.txt"):
            self.assertEqual(self.selected_after(root, rel, "changed\n"), ["tests/test_a.py", "tests/test_b.py"], rel)

    def test_a_session_fixture_requested_by_name_at_run_time_counts_for_every_test_that_gets_it(self):
        root = self.recorded({
            "tests/conftest.py": (
                "import json, pytest\n\n@pytest.fixture(scope='session')\ndef dyn():\n"
                "    with open('conf/dyn.json', encoding='utf-8') as fh:\n        return json.load(fh)\n"
            ),
            "conf/dyn.json": '{"d": 1}\n',
            "tests/test_one.py": "def test_one(request):\n    assert request.getfixturevalue('dyn')['d'] == 1\n",
            "tests/test_two.py": "def test_two(request):\n    assert request.getfixturevalue('dyn')['d'] == 1\n",
            "tests/test_three.py": "def test_three():\n    pass\n",
        })
        self.assertEqual(self.selected_after(root, "conf/dyn.json", '{"d": 2}\n'), ["tests/test_one.py", "tests/test_two.py"])

    # -- runs that cover part of the suite, and tests whose process dies
    def test_a_partial_run_keeps_the_records_of_the_tests_that_did_not_run(self):
        pair = "from pkg import a, b\n\ndef test_one():\n    assert a.A\n\ndef test_two():\n    assert b.B\n"
        root = self.recorded({"pkg/a.py": "A = 1\n", "pkg/b.py": "B = 1\n", "tests/test_pair.py": pair})
        for args in (("tests/test_pair.py::test_one",), ("-k", "test_one"), ("--deselect", "tests/test_pair.py::test_two"), ("-x", "tests/test_pair.py")):
            self.assertEqual(run_pytest(root, *args).returncode, 0, args)
            self.assertIn("tests/test_pair.py::test_two", store_of(root)["tests"], args)
            self.assertEqual(self.selected_after(root, "pkg/b.py", "B = 2\n"), ["tests/test_pair.py"], args)

    def test_a_last_failed_run_keeps_the_records_of_the_tests_it_did_not_collect(self):
        pair = "from pkg import a, b\n\ndef test_one():\n    assert a.A == 1\n\ndef test_two():\n    assert b.B\n"
        root = self.recorded({
            "pytest.ini": MINI_INI.replace(" -p no:cacheprovider", ""), "pkg/a.py": "A = 1\n", "pkg/b.py": "B = 1\n", "tests/test_pair.py": pair,
        })
        write(root, "pkg/a.py", "A = 2\n")
        self.assertEqual(run_pytest(root).returncode, 1)
        write(root, "pkg/a.py", "A = 1\n")
        done = run_pytest(root, "--lf")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("tests/test_pair.py::test_two", store_of(root)["tests"])  # --lf collects only the failed test and reports no deselection
        self.assertEqual(self.selected_after(root, "pkg/b.py", "B = 2\n"), ["tests/test_pair.py"])

    def test_a_last_failed_run_writes_no_record_for_the_files_it_skipped(self):
        root = self.recorded({
            "pytest.ini": MINI_INI.replace(" -p no:cacheprovider", ""), "pkg/a.py": "A = 1\n",
            "tests/test_pair.py": "from pkg import a\n\ndef test_one():\n    assert a.A == 1\n",
        })
        write(root, "pkg/a.py", "A = 2\n")
        self.assertEqual(run_pytest(root).returncode, 1)
        write(root, "pkg/a.py", "A = 1\n")
        write(root, "tests/test_new.py", "def test_new():\n    assert False\n")  # never run
        self.assertEqual(run_pytest(root, "--lf", "tests/test_pair.py", "tests/test_new.py").returncode, 0)  # --lf runs only the failed test
        self.assertNotIn("tests/test_new.py", {r["file"] for r in store_of(root)["tests"].values()})
        self.assertIn("tests/test_new.py", select(root))

    def test_a_write_never_takes_a_read_away_from_another_test(self):
        data = '{"limit": 1}\n'
        same_file = (
            "def test_roundtrip():\n    text = open('data/cfg.json', encoding='utf-8').read()\n"
            "    open('data/cfg.json', 'w', encoding='utf-8').write(text)\n\n"
            "def test_limit():\n    assert open('data/cfg.json', encoding='utf-8').read()\n"
        )
        root = self.recorded({"data/cfg.json": data, "tests/test_cfg.py": same_file})
        self.assertEqual(self.selected_after(root, "data/cfg.json", '{"limit": 2}\n'), ["tests/test_cfg.py"])
        helpers = "def save(path, text):\n    open(path, 'w', encoding='utf-8').write(text)\n\ndef load(path):\n    return open(path, encoding='utf-8').read()\n"
        root = self.recorded({
            "data/cfg.json": data, "pkg/helpers.py": helpers,
            "tests/test_a_writer.py": "from pkg import helpers\n\ndef test_writer():\n    helpers.save('data/cfg.json', helpers.load('data/cfg.json'))\n",
            "tests/test_b_reader.py": "from pkg import helpers\n\ndef test_reader():\n    assert helpers.load('data/cfg.json')\n",
        })
        got = self.selected_after(root, "data/cfg.json", '{"limit": 2}\n')
        self.assertIn("tests/test_b_reader.py", got)

    def test_a_child_started_by_popen_counts_once_however_popen_starts_it(self):
        # Popen starts its child with os.posix_spawn where the C library allows it (always with close_fds=False): two audit events
        body = (
            "import subprocess, sys\n\ndef test_default():\n    subprocess.run([sys.executable, '-c', 'pass'], check=True)\n\n"
            "def test_without_closing_descriptors():\n    subprocess.run([sys.executable, '-c', 'pass'], close_fds=False, check=True)\n\n"
            "def test_with_a_shell_string():\n    subprocess.run(f'\"{sys.executable}\" -c pass', shell=True, check=True)\n"
        )
        root = self.recorded({"tests/test_p.py": body})
        tests = store_of(root)["tests"]
        self.assertEqual(len(tests), 3)
        self.assertEqual({k: v["incomplete"] for k, v in tests.items() if v["incomplete"]}, {})

    def test_a_write_by_a_child_never_takes_a_read_away_from_other_tests_that_reach_its_starter(self):
        tool = (
            "import json\nd = json.load(open('data/cfg.json', encoding='utf-8'))\n"
            "with open('data/cfg.json', 'w', encoding='utf-8', newline='\\n') as fh:\n    fh.write(json.dumps(d) + '\\n')\n"
        )
        data = '{"limit": 1}\n'
        root = self.recorded({  # the starter is the test file itself
            "data/cfg.json": data, "tool_rw.py": tool,
            "tests/test_cfg.py": (
                "import json, subprocess, sys\n\ndef test_limit():\n    assert json.load(open('data/cfg.json', encoding='utf-8'))['limit'] == 1\n\n"
                "def test_roundtrip():\n    subprocess.run([sys.executable, 'tool_rw.py'], check=True)\n"
            ),
        })
        self.assertEqual(self.selected_after(root, "data/cfg.json", '{"limit": 2}\n'), ["tests/test_cfg.py"])
        root = self.recorded({  # the starter is a helper module imported by a reader
            "data/cfg.json": data, "tool_rw.py": tool,
            "helpers.py": (
                "import json, subprocess, sys\n\ndef load():\n    return json.load(open('data/cfg.json', encoding='utf-8'))\n\n"
                "def normalize():\n    subprocess.run([sys.executable, 'tool_rw.py'], check=True)\n"
            ),
            "tests/test_r.py": "import helpers\n\ndef test_limit():\n    assert helpers.load()['limit'] == 1\n",
            "tests/test_w.py": "import helpers\n\ndef test_norm():\n    helpers.normalize()\n",
        })
        self.assertIn("tests/test_r.py", self.selected_after(root, "data/cfg.json", '{"limit": 2}\n'))

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_the_tests_of_a_file_share_an_incomplete_process_wherever_they_ran(self):
        body = "".join(f"def test_{i}():\n    pass\n\n" for i in range(7)) + (
            "import subprocess, sys\n\ndef test_untraced():\n    subprocess.run([sys.executable, '-S', '-I', '-c', 'pass'], check=True)\n"
        )
        for args in (("-n", "3"), ()):
            root = self.recorded({"tests/test_u.py": body}, None, *args)
            tests = store_of(root)["tests"]
            self.assertEqual(len(tests), 8)
            self.assertTrue(all(v["incomplete"] for v in tests.values()), args)  # not only the worker that started the process

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_a_python_child_of_the_xdist_controller_is_traced(self):
        root = self.recorded({
            "gen.py": "print(1)\n", "unrelated.py": "X = 0\n",
            "tests/conftest.py": "import subprocess, sys\n\ndef pytest_sessionstart(session):\n    subprocess.run([sys.executable, 'gen.py'], check=True)\n",
            "tests/test_a.py": "def test_a():\n    pass\n", "tests/test_b.py": "def test_b():\n    pass\n",
        }, None, "-n", "2")
        self.assertEqual(self.selected_after(root, "unrelated.py", "X = 1\n"), [])
        self.assertEqual(self.selected_after(root, "gen.py", "print(2)\n"), ["tests/test_a.py", "tests/test_b.py"])

    def test_an_ignored_file_changed_by_another_process_during_the_run_selects_its_readers(self):
        if not has_git():
            self.skipTest("needs git")
        root = self.mini({
            "local.json": '{"a": 1}\n', ".gitignore": "local.json\n.select-tests/\n__pycache__/\nflags/\n",
            "tests/test_1_cfg.py": (
                "import os, time\n\ndef test_cfg():\n    open('local.json', encoding='utf-8').read()\n"
                "    os.makedirs('flags', exist_ok=True)\n    open('flags/ready', 'w', encoding='utf-8').close()\n"
                "    for _ in range(300):\n        if os.path.exists('flags/go'):\n            break\n        time.sleep(0.1)\n"
            ),
        })
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(root / "tools")]), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        for name in ("SELECT_TESTS_RECORD", "PYTHONWARNDEFAULTENCODING", "PYTHONWARNINGS"):
            env.pop(name, None)
        proc = subprocess.Popen([sys.executable, "-m", "pytest", "-q"], cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for _ in range(300):
                if (root / "flags" / "ready").exists():
                    break
                time.sleep(0.1)
            write(root, "local.json", '{"a": 2}\n')  # an editor, a sync client: not a test of the run
            (root / "flags" / "go").write_text("", encoding="utf-8")
            out = proc.communicate(timeout=120)[0]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 0, out)
        self.assertEqual(select(root), ["tests/test_1_cfg.py"])

    def test_a_module_that_is_no_test_file_gets_no_module_record(self):
        ini = MINI_INI.replace("testpaths = tests", "testpaths = tests\npython_files = *.py")
        root = self.recorded({"pytest.ini": ini, "tests/util.py": "X = 1\n", "tests/test_real.py": "def test_real():\n    pass\n"})
        self.assertEqual({r["file"] for r in store_of(root)["tests"].values()}, {"tests/test_real.py"})
        out = subprocess.run(
            [sys.executable, str(HERE / "check_test_map.py"), "--root", str(root), "--map", "tests/test-map.json"], capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_a_test_that_is_gone_from_a_file_collected_whole_leaves_the_store(self):
        pair = "def test_one():\n    pass\n\ndef test_two():\n    pass\n"
        root = self.recorded({"tests/test_pair.py": pair})
        write(root, "tests/test_pair.py", "def test_one():\n    pass\n")
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertEqual(sorted(store_of(root)["tests"]), ["tests/test_pair.py::test_one"])

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_under_xdist_every_test_of_a_file_is_stored_whatever_the_distribution(self):
        files = {}
        for k in range(4):
            files[f"pkg/m{k}.py"] = f"V = {k}\n"
            files[f"tests/test_m{k}.py"] = f"from pkg import m{k}\n\n" + many_tests(6, f"assert m{k}.V == {k}")
        root = self.recorded(files, None, "-n", "4")
        self.assertEqual(len(store_of(root)["tests"]), 24)
        for k in range(4):
            self.assertEqual(self.selected_after(root, f"pkg/m{k}.py", f"V = {k}  # edited\n"), [f"tests/test_m{k}.py"])
        for dist in ("loadfile", "loadscope", "load"):
            self.assertEqual(run_pytest(root, "-n", "4", "--dist", dist).returncode, 0)
            self.assertEqual(len(store_of(root)["tests"]), 24, dist)

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_a_test_whose_worker_dies_is_stored_as_failed_and_selected_until_it_passes(self):
        root = self.mini({
            "tests/test_dies.py": "import os\n\ndef test_dies():\n    os._exit(3)\n",
            "tests/test_fine.py": "def test_fine():\n    pass\n",
        })
        self.assertNotEqual(run_pytest(root, "-n", "2").returncode, 0)
        tests = store_of(root)["tests"]
        self.assertEqual(tests["tests/test_dies.py::test_dies"]["outcome"], "failed")
        self.assertIn("tests/test_dies.py", select(root))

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

    # -- processes
    def test_the_same_traced_command_twice_does_not_hide_a_process_that_was_not_traced(self):
        root = self.recorded({
            "tests/test_spawns.py": (
                "import subprocess, sys\n\ndef test_spawns():\n    for _ in range(2):\n"
                "        subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
                "    subprocess.run([sys.executable, '-S', '-I', '-c', 'pass'], check=True)\n"
            ),
            "tests/test_other.py": "def test_other():\n    pass\n",
        })
        self.assertIn("tests/test_spawns.py", self.selected_after(root, "hidden/x.py", "X = 1\n"))
        self.assertNotIn("tests/test_other.py", select(root))
        self.assertTrue(store_of(root)["tests"]["tests/test_spawns.py::test_spawns"]["incomplete"])

    def test_the_incomplete_cause_is_stored_per_test_even_when_an_untraced_rule_covers_the_file(self):
        cfg = {**MINI_MAP, "untraced": [{"tests": ["tests/test_spawns.py"], "sources": ["jvm/**"]}]}
        root = self.recorded({
            "jvm/job.scala": "object J\n",
            "tests/test_spawns.py": "import subprocess, sys\n\ndef test_spawns():\n    subprocess.run([sys.executable, '-S', '-I', '-c', 'pass'], check=True)\n",
        }, cfg)
        self.assertTrue(store_of(root)["tests"]["tests/test_spawns.py::test_spawns"]["incomplete"])
        self.assertEqual(self.selected_after(root, "hidden/x.py", "X = 1\n"), [])  # the rule says where the code lives

    def test_a_file_named_after_a_shell_command_switch_is_a_dependency(self):
        root = self.recorded({
            "data/a.txt": "a\n",
            "tests/test_shell.py": (
                "import subprocess\n\ndef test_shell():\n    try:\n        subprocess.run(['sh', '-c', 'cat \"$1\"', 'sh', 'data/a.txt'], capture_output=True)\n"
                "    except OSError:\n        pass\n"
            ),
        })
        self.assertEqual(self.selected_after(root, "data/a.txt", "changed\n"), ["tests/test_shell.py"])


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
        ev.spawns.append({**spawn, "id": "1"})
        other = self.rec.Events()
        other.spawns.extend([{**spawn, "id": "1"}, {**spawn, "id": "2"}])
        ev.merge(other)
        self.assertEqual([s["id"] for s in ev.spawns], ["1", "2"])  # the same spawn seen in two scopes is one spawn


if __name__ == "__main__":
    unittest.main()
