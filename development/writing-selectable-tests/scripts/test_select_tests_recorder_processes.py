#!/usr/bin/env python3
"""End-to-end tests of the recorder's child processes: traced, untraced, forked, started by xdist, and what counts as
one. Needs pytest and coverage, else skipped.

Run:  python test_select_tests_recorder_processes.py
"""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from select_tests_recorder_testlib import (
    HAVE, HAVE_XDIST, MAP, MINI_MAP, MiniCase, ProjectCase, run_pytest, select, store_of,
)
from test_select_tests import tearDownModule, write  # noqa: F401


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class UntracedTests(ProjectCase):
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


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class ProcessTests(MiniCase):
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

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_a_test_whose_worker_dies_is_stored_as_failed_and_selected_until_it_passes(self):
        root = self.mini({
            "tests/test_dies.py": "import os\n\ndef test_dies():\n    os._exit(3)\n",
            "tests/test_fine.py": "def test_fine():\n    pass\n",
        })
        # the dead worker cannot remove its own work folder: give the run a temporary folder that goes with the test
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"TMPDIR": tmp, "TEMP": tmp, "TMP": tmp}):
            self.assertNotEqual(run_pytest(root, "-n", "2").returncode, 0)
        tests = store_of(root)["tests"]
        self.assertEqual(tests["tests/test_dies.py::test_dies"]["outcome"], "failed")
        self.assertIn("tests/test_dies.py", select(root))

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


@unittest.skipUnless(HAVE and HAVE_XDIST, "needs pytest, coverage and pytest-xdist")
class LostWorkerTests(MiniCase):
    def test_a_passed_test_of_a_worker_that_died_keeps_its_earlier_record(self):
        root = self.recorded({
            "data/a.txt": "1\n", "other.txt": "1\n",
            "tests/test_a.py": "def test_a():\n    assert open('data/a.txt', encoding='utf-8').read()\n",
            "tests/test_z.py": "def test_z():\n    pass\n",
        })
        before = store_of(root)["tests"]["tests/test_a.py::test_a"]
        write(root, "tests/test_z.py", "import os\n\ndef test_z():\n    os._exit(3)\n")
        run_pytest(root, "-n", "1")
        self.assertEqual(store_of(root)["tests"]["tests/test_a.py::test_a"], before)
        write(root, "other.txt", "2\n")
        self.assertEqual(select(root), ["tests/test_z.py"])
        write(root, "data/a.txt", "2\n")
        self.assertEqual(select(root), ["tests/test_a.py", "tests/test_z.py"])


if __name__ == "__main__":
    unittest.main()
