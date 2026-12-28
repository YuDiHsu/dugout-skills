#!/usr/bin/env python3
"""End-to-end tests of the recorder across runs: what a later run stores, keeps and drops (failed tests, another
fingerprint, recording off, commits, xdist, last-failed runs). Needs pytest and coverage, else skipped.

Run:  python test_select_tests_recorder_runs.py
"""

from __future__ import annotations

import unittest

from select_tests_recorder_testlib import (
    HAVE, HAVE_XDIST, MINI_INI, TESTS, MiniCase, ProjectCase, run_pytest, select, store_of,
)
from test_select_tests import git, has_git, tearDownModule, write  # noqa: F401


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class RunTests(ProjectCase):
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


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class PartialRunTests(MiniCase):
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

    def test_a_test_that_is_gone_from_a_file_collected_whole_leaves_the_store(self):
        pair = "def test_one():\n    pass\n\ndef test_two():\n    pass\n"
        root = self.recorded({"tests/test_pair.py": pair})
        write(root, "tests/test_pair.py", "def test_one():\n    pass\n")
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertEqual(sorted(store_of(root)["tests"]), ["tests/test_pair.py::test_one"])


if __name__ == "__main__":
    unittest.main()
