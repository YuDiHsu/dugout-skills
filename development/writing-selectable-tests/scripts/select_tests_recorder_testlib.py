#!/usr/bin/env python3
"""Shared fixtures of the recorder's end-to-end tests (test_select_tests_recorder*.py; no tests of its own): the
synthetic projects, how they are run and asked, and the base classes that remove them.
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
from typing import Dict, List, Optional, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_select_tests import git, new_temp, rmtree, write  # noqa: E402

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


class ProjectCase(unittest.TestCase):
    def project(self, **kw) -> Path:
        root = project(**kw)
        self.addCleanup(rmtree, root)
        return root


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


class MiniCase(unittest.TestCase):
    """One small project per test."""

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


if __name__ == "__main__":
    print(__doc__)
