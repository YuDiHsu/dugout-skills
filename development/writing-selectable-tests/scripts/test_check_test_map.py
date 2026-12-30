#!/usr/bin/env python3
"""Tests for check_test_map.py (Python 3.9+, standard library only).

Run:  python test_check_test_map.py            (all tests)
Stores are written by hand with the helpers of test_select_tests.py, in temporary folders. Exit status 0 all passed, 1 a
test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from typing import Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_test_map as ck  # noqa: E402
from test_select_tests import MAP, STORE, make_project, rmtree, tearDownModule, write  # noqa: E402,F401


def run(root: Path, *args: str) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ck.main(["--root", str(root), "--map", "tests/test-map.json", *args])
        except SystemExit as e:
            code = int(e.code or 0)
    return code, out.getvalue(), err.getvalue()


WIDE = {
    **STORE,
    "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "programs": ["docker"], "watches": [{"globs": None, "why": "the program docker"}]},
}
UNTRACED = {
    **STORE,
    "tests/test_b.py::test_b": {**STORE["tests/test_b.py::test_b"], "watches": [{"globs": None, "why": "an untraced process (a child left no fragment)"}]},
}
CFG = {**MAP, "external_reads": {"git": []}}


class CheckCase(unittest.TestCase):
    def project(self, **kw) -> Path:
        kw.setdefault("cfg", CFG)
        root = make_project(**kw)
        self.addCleanup(rmtree, root)
        return root


class MapChecks(CheckCase):
    def test_a_map_whose_globs_match_files_is_clean(self):
        code, out, err = run(self.project())
        self.assertEqual(code, 0, out)
        self.assertIn("0 finding(s)", out)

    def test_globs_that_match_nothing_are_findings(self):
        cfg = {
            **CFG, "always_all": ["uv.lock", "nothing.lock", "**/conftest.py"], "groups": {"slow": ["tests/nope.py"]},
            "external_reads": {"docker": ["Dockerfile"]},
            "untraced": [{"tests": ["tests/test_a.py"], "sources": ["jvm/**"]}],
        }
        code, out, err = run(self.project(cfg=cfg), "--json")
        self.assertEqual(code, 1)
        texts = [f["text"] for f in json.loads(out)["findings"]]
        for expected in (
            "always_all: 'nothing.lock' matches no file", "groups.slow: 'tests/nope.py' matches no file",
            "external_reads.docker: 'Dockerfile' matches no file", "untraced[0].sources: 'jvm/**' matches no file",
        ):
            self.assertIn(expected, texts)
        self.assertEqual(len(texts), 4)

    def test_slow_test_seconds_is_a_positive_number_or_left_out(self):
        root = self.project()
        for value in (10, 0.5):
            write(root, "tests/test-map.json", json.dumps({**CFG, "slow_test_seconds": value}))
            code, out, err = run(root)
            self.assertEqual(code, 0, out + err)
        for value in (0, -1, "5", True, None, [1], float("inf"), float("nan")):
            with self.subTest(value=value):
                write(root, "tests/test-map.json", json.dumps({**CFG, "slow_test_seconds": value}))
                code, out, err = run(root)
                self.assertEqual(code, 2, out + err)
                self.assertIn("slow_test_seconds", err)

    def test_a_test_root_that_is_not_a_folder_is_a_finding(self):
        root = self.project(cfg={**CFG, "test_roots": ["tests", "missing"]})
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("test_roots: 'missing' is not a folder", out)

    def test_always_all_must_cover_conftest_files_but_the_glob_may_match_none_yet(self):
        root = self.project(cfg={**CFG, "always_all": ["uv.lock"]})
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("always_all does not cover conftest.py files", out)
        self.assertIn('"**/conftest.py"', out)
        code, out, err = run(self.project(cfg={**CFG, "always_all": ["uv.lock", "**/conftest.py"]}))
        self.assertEqual(code, 0, out)  # there is no conftest.py in the project: the guard glob is exempt from "matches nothing"

    def test_a_test_file_with_no_record_is_a_finding_once_there_is_a_store(self):
        root = self.project(extra={"tests/test_new.py": "def test_n():\n    pass\n"})
        code, out, err = run(root)
        self.assertEqual(code, 1)
        self.assertIn("tests/test_new.py has no record in the store", out)
        (root / ".select-tests" / "store.json").unlink()
        self.assertEqual(run(root)[0], 0)  # a fresh clone or CI has no store: nothing to compare with

    def test_a_bad_map_is_a_usage_error(self):
        root = self.project()
        write(root, "tests/test-map.json", json.dumps({"test_roots": ["tests"], "data": []}))
        code, out, err = run(root)
        self.assertEqual(code, 2)
        self.assertIn("static selector", err)


class RatchetTests(CheckCase):
    BASELINE = "tests/wide-baseline.json"

    def baseline(self, root: Path, *more: str) -> Tuple[int, str, str]:
        return run(root, "--opaque-baseline", self.BASELINE, *more)

    def stored(self, root: Path) -> dict:
        return json.loads((root / self.BASELINE).read_text(encoding="utf-8"))

    def no_store(self, **kw) -> Path:
        root = self.project(**kw)
        (root / ".select-tests" / "store.json").unlink()
        return root

    def test_without_a_store_the_map_is_still_checked_and_the_note_says_what_was_skipped(self):
        root = self.no_store()
        code, out, err = run(root)
        self.assertEqual(code, 0, out)
        self.assertIn("no store at .select-tests/store.json: checked the map; skipped which tests make selection wide and which test files have no record", out)
        self.assertIs(json.loads(run(root, "--json")[1])["store"], False)
        bad = self.no_store(cfg={**CFG, "always_all": ["uv.lock", "nothing.lock", "**/conftest.py"]})
        code, out, err = run(bad)
        self.assertEqual(code, 1)
        self.assertIn("always_all: 'nothing.lock' matches no file", out)

    def test_without_a_store_the_baseline_is_loaded_and_what_needs_no_store_is_compared(self):
        recorded = self.project(tests=WIDE)
        self.assertEqual(self.baseline(recorded, "--update-baseline")[0], 0)
        kept = json.dumps(self.stored(recorded))
        root = self.no_store(tests=WIDE)
        write(root, self.BASELINE, kept)
        code, out, err = self.baseline(root)
        self.assertEqual(code, 0, out)
        self.assertIn("checked the map, and the baseline's untraced rules and empty-reads claims against it", out)
        self.assertIn("(the 1 wide pair(s) of the baseline were not compared)", out)
        claim = self.no_store(cfg={**CFG, "external_reads": {"git": [], "docker": []}})
        write(claim, self.BASELINE, kept)
        code, out, err = self.baseline(claim)
        self.assertEqual(code, 1, out)
        self.assertIn("external_reads says docker reads nothing in the repository", out)
        rule = self.no_store(cfg={**CFG, "untraced": [{"tests": ["tests/test_a.py"], "sources": ["lib/**"]}]})
        write(rule, self.BASELINE, kept)
        code, out, err = self.baseline(rule)
        self.assertEqual(code, 1, out)
        self.assertIn("untraced rule ['tests/test_a.py'] -> ['lib/**'] is not in the baseline", out)

    def test_without_a_store_a_missing_or_malformed_baseline_is_still_a_usage_error(self):
        root = self.no_store()
        code, out, err = self.baseline(root)
        self.assertEqual(code, 2)
        self.assertIn("cannot read the baseline", err)
        write(root, self.BASELINE, "[]")
        code, out, err = self.baseline(root)
        self.assertEqual(code, 2)
        self.assertIn("is not a version 3 baseline", err)

    def test_without_a_store_the_baseline_is_not_rewritten(self):
        recorded = self.project(tests=WIDE)
        self.assertEqual(self.baseline(recorded, "--update-baseline")[0], 0)
        kept = (recorded / self.BASELINE).read_bytes()
        (recorded / ".select-tests" / "store.json").unlink()
        code, out, err = self.baseline(recorded, "--update-baseline")
        self.assertEqual(code, 2)
        self.assertIn("--update-baseline needs the store", err)
        self.assertEqual((recorded / self.BASELINE).read_bytes(), kept)  # it would have lost its wide pair

    def test_a_baseline_pair_whose_test_file_is_gone_is_a_note(self):
        entry = {"version": 3, "wide": [{"test": "tests/test_gone.py", "cause": "docker", "count": 1}], "untraced_rules": [], "empty_reads": ["git"]}
        for root in (self.project(), self.no_store()):
            write(root, self.BASELINE, json.dumps(entry))
            code, out, err = self.baseline(root)
            self.assertEqual(code, 0, out)
            self.assertIn("note: the baseline lists 1 test file(s) that no longer exist (tests/test_gone.py)", out)

    def test_programs_the_map_does_not_describe_are_listed(self):
        root = self.project(tests=WIDE)
        code, out, err = run(root)
        self.assertEqual(code, 0)
        self.assertIn("wide  tests/test_a.py (1 test(s)): docker", out)
        data = json.loads(run(root, "--json")[1])
        self.assertEqual(data["wide"], [{"test": "tests/test_a.py", "cause": "docker", "tests": 1}])

    def test_a_described_program_or_a_star_entry_is_not_wide(self):
        for ext in ({"docker": ["Dockerfile"]}, {"*": ["**"]}, {"docker": []}):
            cfg = {**CFG, "external_reads": {**ext}, "always_all": ["uv.lock", "pytest.ini"]}
            files = {"Dockerfile": "FROM scratch\n"}
            root = self.project(tests=WIDE, cfg=cfg, extra=files)
            self.assertEqual(json.loads(run(root, "--json")[1])["wide"], [], ext)

    def test_a_new_wide_test_fails_with_the_fix_and_a_baselined_one_passes(self):
        root = self.project()
        self.assertEqual(self.baseline(root, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(root)["wide"], [])
        self.assertEqual(self.baseline(root)[0], 0)
        root = self.project(tests=WIDE)
        self.assertEqual(self.baseline(root, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(root)["wide"], [{"test": "tests/test_a.py", "cause": "docker", "count": 1}])
        self.assertEqual(self.baseline(root)[0], 0)
        record_untraced = self.project(tests=UNTRACED)
        write(record_untraced, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [], "empty_reads": ["git"]}))
        code, out, err = self.baseline(record_untraced)
        self.assertEqual(code, 1, out)
        self.assertIn("tests/test_b.py has 1 test(s) selected on almost every change because of an untraced process", out)
        self.assertIn("untraced rule", out.replace("`untraced` rule", "untraced rule"))
        self.assertIn("--update-baseline", out)
        write(record_untraced, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [], "empty_reads": ["git"]}))
        code, out, err = run(self.project(tests=WIDE), "--opaque-baseline", self.BASELINE)  # no baseline file in this project
        self.assertEqual(code, 2)
        self.assertIn("--update-baseline", err)

    def test_the_fix_for_a_program_names_the_program(self):
        root = self.project(tests=WIDE)
        write(root, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [], "empty_reads": ["git"]}))
        code, out, err = self.baseline(root)
        self.assertEqual(code, 1)
        self.assertIn('external_reads ({"docker": [globs it may read]}', out)

    def test_removing_a_cause_passes_and_update_baseline_shrinks_the_file(self):
        root = self.project(tests=WIDE)
        self.baseline(root, "--update-baseline")
        self.assertEqual(len(self.stored(root)["wide"]), 1)
        fixed = self.project(cfg={**CFG, "external_reads": {"git": [], "docker": ["Dockerfile"]}}, tests=WIDE, extra={"Dockerfile": "FROM scratch\n"})
        write(fixed, self.BASELINE, json.dumps(self.stored(root)))
        code, out, err = self.baseline(fixed)
        self.assertEqual(code, 0, out)
        self.assertNotIn("no longer apply", out)  # a partial run records fewer tests: no hint to shrink
        self.assertEqual(len(self.stored(fixed)["wide"]), 1)  # only the flag rewrites the file
        self.assertEqual(self.baseline(fixed, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(fixed)["wide"], [])

    def test_growing_the_baseline_takes_the_flag_and_says_so(self):
        root = self.project(tests=WIDE)
        write(root, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [], "empty_reads": ["git"]}))
        self.assertEqual(self.baseline(root)[0], 1)
        code, out, err = self.baseline(root, "--update-baseline")
        self.assertEqual(code, 0, out)
        self.assertIn("1 entry added: review them", out)
        self.assertEqual(self.baseline(root)[0], 0)

    def test_an_untraced_process_counts_per_test_even_when_a_rule_covers_the_file(self):
        cfg = {**CFG, "untraced": [{"tests": ["tests/test_b.py"], "sources": ["lib/**"]}]}
        incomplete = {
            **STORE,
            "tests/test_b.py::test_b": {**STORE["tests/test_b.py::test_b"], "incomplete": "a Python process was not traced",
                                        "watches": [{"globs": ["lib/**"], "why": "untraced rule 0"}]},
        }
        root = self.project(cfg=cfg, tests=incomplete)
        write(root, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [{"tests": ["tests/test_b.py"], "sources": ["lib/**"]}], "empty_reads": ["git"]}))
        code, out, err = self.baseline(root)  # the rule covers the file, yet the untraced process has to be accepted on its own
        self.assertEqual(code, 1, out)
        self.assertIn("tests/test_b.py has 1 test(s) selected on almost every change because of an untraced process, and the baseline allows 0", out)
        self.assertEqual(self.baseline(root, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(root)["wide"], [{"test": "tests/test_b.py", "cause": "untraced process", "count": 1}])
        self.assertEqual(self.baseline(root)[0], 0)
        second = {**incomplete, "tests/test_b.py::test_b2": {**incomplete["tests/test_b.py::test_b"], "incomplete": "-S -I child"}}
        grown = self.project(cfg=cfg, tests=second)
        write(grown, self.BASELINE, json.dumps(self.stored(root)))
        code, out, err = self.baseline(grown)  # one more test in a file that already has an entry
        self.assertEqual(code, 1, out)
        self.assertIn("tests/test_b.py has 2 test(s) selected on almost every change because of an untraced process, and the baseline allows 1", out)
        self.assertEqual(self.baseline(grown, "--update-baseline")[0], 0)
        self.assertEqual(self.baseline(grown)[0], 0)

    def test_a_new_claim_that_a_program_reads_nothing_needs_the_baseline_flag(self):
        root = self.project()
        self.assertEqual(self.baseline(root, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(root)["empty_reads"], ["git"])
        wider = self.project(cfg={**CFG, "external_reads": {"git": [], "docker": []}})
        write(wider, self.BASELINE, json.dumps(self.stored(root)))
        code, out, err = self.baseline(wider)
        self.assertEqual(code, 1)
        self.assertIn("external_reads says docker reads nothing in the repository", out)
        self.assertIn("verify the claim", out)
        self.assertEqual(self.baseline(wider, "--update-baseline")[0], 0)
        self.assertEqual(self.stored(wider)["empty_reads"], ["docker", "git"])
        self.assertEqual(self.baseline(wider)[0], 0)

    def test_a_new_untraced_rule_must_be_accepted_like_a_wide_test(self):
        cfg = {**CFG, "untraced": [{"tests": ["tests/test_a.py"], "sources": ["lib/**"]}]}
        root = self.project(cfg=cfg)
        write(root, self.BASELINE, json.dumps({"version": 3, "wide": [], "untraced_rules": [], "empty_reads": ["git"]}))
        code, out, err = self.baseline(root)
        self.assertEqual(code, 1)
        self.assertIn("untraced rule ['tests/test_a.py'] -> ['lib/**'] is not in the baseline", out)
        self.assertEqual(self.baseline(root, "--update-baseline")[0], 0)
        self.assertEqual(self.baseline(root)[0], 0)

    def test_usage_errors(self):
        root = self.project()
        self.assertEqual(run(root, "--update-baseline")[0], 2)
        write(root, self.BASELINE, "[]")
        self.assertEqual(self.baseline(root)[0], 2)


if __name__ == "__main__":
    unittest.main()
