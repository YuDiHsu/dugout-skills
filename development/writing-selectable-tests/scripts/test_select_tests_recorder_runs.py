#!/usr/bin/env python3
"""End-to-end tests of the recorder across runs: what a later run stores, keeps and drops (failed tests, another
fingerprint, recording off, commits, xdist, last-failed runs). Needs pytest and coverage, else skipped.

Run:  python test_select_tests_recorder_runs.py
"""

from __future__ import annotations

import json
import unittest
from typing import List

from select_tests_recorder_testlib import (
    HAVE, HAVE_XDIST, MINI_INI, MINI_MAP, TESTS, MiniCase, ProjectCase, run_pytest, select, store_of,
)
from test_select_tests import git, has_git, tearDownModule, write  # noqa: F401

SLOW_MAP = {**MINI_MAP, "slow_test_seconds": 0.3}
SLOW = "import time\n\ndef test_fast():\n    pass\n\ndef test_slow():\n    time.sleep(0.5)\n"


def notice(output: str) -> List[str]:
    return [line for line in output.splitlines() if " slow test" in line]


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

    def test_under_another_fingerprint_only_a_whole_run_starts_a_new_store(self):
        root = self.project()
        self.assertEqual(run_pytest(root).returncode, 0)
        before = store_of(root)
        write(root, "uv.lock", "# another lock\n")
        self.assertEqual(select(root), ["ALL"])
        done = run_pytest(root, "tests/test_always.py")  # from another branch, for instance: the whole record is worth more
        self.assertEqual(done.returncode, 0)
        self.assertIn("not recorded", done.stdout)
        self.assertEqual(store_of(root), before)
        self.assertEqual(run_pytest(root).returncode, 0)
        self.assertNotEqual(store_of(root)["fingerprint"], before["fingerprint"])
        self.assertEqual(select(root), [])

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


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class SlowTestNoticeTests(MiniCase):
    def test_a_test_over_the_limit_is_new_once_and_then_only_counted(self):
        root = self.mini({"tests/test_slow.py": SLOW}, SLOW_MAP)
        done = run_pytest(root)
        self.assertEqual(done.returncode, 0, done.stdout)
        lines = notice(done.stdout)
        self.assertEqual(len(lines), 1, done.stdout)
        self.assertRegex(lines[0], r"^new slow test, over 0\.3 s: \d+\.\d s tests/test_slow\.py::test_slow$")
        self.assertRegex("\n".join(notice(run_pytest(root).stdout)), r"^known slow tests, over 0\.3 s: 1, \d+\.\d s together$")
        write(root, "tests/test_other.py", "import time\n\ndef test_other():\n    time.sleep(0.5)\n    assert False\n")
        done = run_pytest(root)
        self.assertEqual(done.returncode, 1, done.stdout)
        lines = notice(done.stdout)
        self.assertEqual(len(lines), 2, done.stdout)
        self.assertTrue(lines[0].startswith("new slow test,") and lines[0].endswith("tests/test_other.py::test_other"), lines)
        self.assertTrue(lines[1].startswith("known slow tests, over 0.3 s: 1,"), lines)
        self.assertEqual(notice(run_pytest(root, "tests/test_slow.py::test_fast").stdout), [])  # nothing that ran is over it

    def test_the_setup_of_a_shared_fixture_counts_for_the_test_that_paid_it(self):
        shared = (
            "import time\nimport pytest\n\n@pytest.fixture(scope='module')\ndef table():\n    time.sleep(0.5)\n    return 1\n\n"
            "def test_first(table):\n    pass\n\ndef test_second(table):\n    pass\n"
        )
        root = self.mini({"tests/test_shared.py": shared}, SLOW_MAP)
        lines = notice(run_pytest(root).stdout)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].endswith("tests/test_shared.py::test_first"), lines)

    def test_no_notice_without_the_key_or_with_recording_off_and_an_older_store_still_loads(self):
        root = self.mini({"tests/test_slow.py": SLOW})
        self.assertEqual(notice(run_pytest(root).stdout), [])
        path = root / ".select-tests" / "store.json"
        store = store_of(root)
        for record in store["tests"].values():
            del record["seconds"]  # as a store written before the field
        path.write_text(json.dumps(store), encoding="utf-8")
        self.assertEqual(select(root), [])
        write(root, "tests/test-map.json", json.dumps(SLOW_MAP))
        self.assertEqual(notice(run_pytest(root, "--select-record", "off").stdout), [])
        lines = notice(run_pytest(root).stdout)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("new slow test,"), lines)

    @unittest.skipUnless(HAVE_XDIST, "needs pytest-xdist")
    def test_under_xdist_the_notice_is_printed_once_in_ten_lines_slowest_first(self):
        many = "import time\nimport pytest\n\n@pytest.mark.parametrize('i', range(11))\ndef test_many(i):\n    time.sleep(0.5)\n"
        root = self.mini({"tests/test_many.py": many, "tests/test_worst.py": "import time\n\ndef test_worst():\n    time.sleep(1.5)\n"}, SLOW_MAP)
        done = run_pytest(root, "-n", "2")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = notice(done.stdout + done.stderr)
        self.assertEqual(len(lines), 10, done.stdout)
        self.assertTrue(lines[0].endswith("tests/test_worst.py::test_worst"), lines)
        self.assertEqual(sum("test_worst" in line for line in lines), 1, lines)
        self.assertRegex(lines[9], r"^new slow tests, over 0\.3 s: 3 more, \d+\.\d s together$")


if __name__ == "__main__":
    unittest.main()
