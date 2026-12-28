#!/usr/bin/env python3
"""End-to-end tests of dependencies the recorder can miss when tests share work or files are rewritten: cached results,
wider fixtures, hooks, files the run writes, partial and distributed runs. Needs pytest and coverage, else skipped.

Run:  python test_select_tests_recorder_shared.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest

from select_tests_recorder_testlib import (
    HAVE, HAVE_XDIST, HERE, MINI_INI, MiniCase, many_tests, run_pytest, select, store_of,
)
from test_select_tests import git, has_git, tearDownModule, write  # noqa: F401


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class SharedWorkTests(MiniCase):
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


if __name__ == "__main__":
    unittest.main()
