#!/usr/bin/env python3
"""Tests for select_tests.py (Python 3.9+, standard library only).

Run:  python test_select_tests.py            (all tests)
      python test_select_tests.py -v         (one line per test)
The selector reads a store of recorded dependencies, so these tests write stores by hand: the recorder itself is tested
end to end in test_select_tests_recorder*.py. Every test builds a throwaway repository in a temporary folder. Git tests skip
when git is missing. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import select_tests as st  # noqa: E402

SCRIPT = HERE / "select_tests.py"
_ROOTS: List[Path] = []  # temporary roots this module created and has not removed yet


GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}

def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args], cwd=str(root), env=GIT_ENV,
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.strip()


def has_git() -> bool:
    try:
        subprocess.run(["git", "--version"], capture_output=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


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
    options = {"onexc": _clear_readonly} if sys.version_info >= (3, 12) else {"onerror": _clear_readonly}
    shutil.rmtree(str(path), **options)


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



MAP = {
    "test_roots": ["tests"],
    "always_all": ["uv.lock", "pytest.ini", "**/conftest.py"],
    "docs_only": ["**/*.md"],
    "groups": {"slow": ["tests/test_slow.py"]},
    "external_reads": {"git": []},
}
FILES: Dict[str, str] = {
    "uv.lock": "# lock\n",
    "pytest.ini": "[pytest]\n",
    "README.md": "# demo\n",
    "lib/a.py": "A = 1\n",
    "lib/b.py": "B = 1\n",
    "conf/x.json": "{}\n",
    "conf/list/one.txt": "1\n",
    "scripts/run.sh": "echo hi\n",
    "tests/test_a.py": "from lib import a\n\ndef test_a():\n    assert a.A\n",
    "tests/test_b.py": "from lib import b\n\ndef test_b():\n    assert b.B\n",
    "tests/test_slow.py": "def test_slow():\n    pass\n",
}
STORE = {
    "tests/test_a.py::test_a": {"file": "tests/test_a.py", "deps": ["lib/a.py", "tests/test_a.py"]},
    "tests/test_b.py::test_b": {"file": "tests/test_b.py", "deps": ["lib/b.py", "conf/x.json", "tests/test_b.py"], "dirs": ["conf/list"]},
    "tests/test_slow.py::test_slow": {"file": "tests/test_slow.py", "deps": ["tests/test_slow.py"]},
}


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def fingerprint(root: Path, cfg: dict) -> dict:
    files = st.list_files(root, cfg["exclude"])
    return {
        "recorder": st.RECORDER_VERSION, "python": st.python_version(), "platform": sys.platform,
        "always": {f: st.hash_bytes((root / f).read_bytes()) for f in st.always_files(files, cfg, "tests/test-map.json")},
    }


def record(root: Path, cfg: dict, tests: Dict[str, dict]) -> None:
    """Write a store as the recorder would have written it for the files as they are now."""
    files = st.list_files(root, cfg["exclude"])
    listing = st.ListingIndex(files)
    out = {}
    for nodeid, spec in tests.items():
        out[nodeid] = {
            "file": spec["file"], "outcome": spec.get("outcome", "passed"), "programs": spec.get("programs", []),
            "deps": [[d, st.hash_bytes((root / d).read_bytes())] for d in spec["deps"]] + [[d, None] for d in spec.get("absent", [])],
            "incomplete": spec.get("incomplete", ""),
            "dirs": [[d, listing.hash(d)] for d in spec.get("dirs", [])],
            "watches": [
                {"globs": w["globs"], "why": w.get("why", "a program"),
                 "hash": st.watch_hash(files, w["globs"], cfg["docs_only"], lambda f: st.hash_bytes((root / f).read_bytes()))}
                for w in spec.get("watches", [])
            ],
        }
    st.write_store(root / cfg["store"], {"version": st.STORE_VERSION, "fingerprint": fingerprint(root, cfg), "tests": out})


def make_project(extra: Optional[Dict[str, str]] = None, cfg: Optional[dict] = None, tests: Optional[Dict[str, dict]] = None,
                 use_git: bool = False) -> Path:
    root = new_temp("select-tests-")
    for rel, text in {**FILES, **(extra or {})}.items():
        write(root, rel, text)
    write(root, "tests/test-map.json", json.dumps(cfg or MAP))
    if use_git:
        write(root, ".gitignore", ".select-tests/\n")
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
    record(root, st.load_map(root / "tests/test-map.json"), STORE if tests is None else tests)
    return root


def run(root: Path, *args: str, stdin: str = "") -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = st.main(["--root", str(root), "--map", "tests/test-map.json", *args])
        except SystemExit as e:  # argparse errors
            code = int(e.code or 0)
    return code, out.getvalue(), err.getvalue()


def picked(root: Path, *args: str) -> List[str]:
    code, out, err = run(root, *args)
    assert code == 0, err
    return out.split()


class ProjectCase(unittest.TestCase):
    def project(self, *a, **kw) -> Path:
        root = make_project(*a, **kw)
        self.addCleanup(rmtree, root)
        return root


@unittest.skipUnless(has_git(), "needs git")
class GitCase(ProjectCase):
    pass


class NoRecordTests(ProjectCase):
    def test_no_store_runs_everything(self):
        root = self.project()
        (root / ".select-tests" / "store.json").unlink()
        self.assertEqual(picked(root), ["ALL"])
        code, out, err = run(root, "--json")
        self.assertIn("no recorded run", json.loads(out)["reason"])

    def test_an_unreadable_or_foreign_store_runs_everything(self):
        root = self.project()
        store = root / ".select-tests" / "store.json"
        for text in ("not json", "[]", json.dumps({"version": 99, "fingerprint": {}, "tests": {}}), json.dumps({"version": 1, "tests": {}})):
            store.write_text(text, encoding="utf-8")
            self.assertEqual(picked(root), ["ALL"], text)

    def test_all_args_are_printed_for_pytest(self):
        root = self.project(cfg={**MAP, "all_args": ["tests", "-q"]})
        (root / ".select-tests" / "store.json").unlink()
        self.assertEqual(run(root, "--pytest-args")[1].strip(), "tests -q")


class SelectionTests(ProjectCase):
    def test_nothing_changed_selects_nothing(self):
        root = self.project()
        code, out, err = run(root, "--json")
        data = json.loads(out)
        self.assertEqual((data["mode"], data["tests"]), ("none", []))

    def test_only_the_tests_that_depend_on_a_changed_file_are_selected(self):
        root = self.project()
        write(root, "lib/a.py", "A = 2\n")
        self.assertEqual(picked(root), ["tests/test_a.py"])
        write(root, "conf/x.json", '{"k": 1}\n')
        self.assertEqual(picked(root), ["tests/test_a.py", "tests/test_b.py"])

    def test_a_deleted_dependency_selects_the_test(self):
        root = self.project()
        (root / "lib" / "b.py").unlink()
        self.assertEqual(picked(root), ["tests/test_b.py"])

    def test_line_endings_alone_do_not_change_a_file(self):
        root = self.project()
        write(root, "lib/a.py", "A = 1\r\n")
        self.assertEqual(picked(root), [])

    def test_a_file_nobody_depends_on_selects_nothing_and_docs_too(self):
        root = self.project()
        write(root, "lib/unused.py", "X = 1\n")
        write(root, "README.md", "changed\n")
        self.assertEqual(picked(root), [])

    def test_a_change_to_the_test_file_selects_it(self):
        root = self.project()
        write(root, "tests/test_b.py", "from lib import b\n\ndef test_b():\n    assert True\n")
        self.assertEqual(picked(root), ["tests/test_b.py"])

    def test_a_file_added_or_removed_in_a_listed_folder_selects_the_test(self):
        root = self.project()
        write(root, "conf/list/two.txt", "2\n")
        self.assertEqual(picked(root), ["tests/test_b.py"])
        (root / "conf" / "list" / "two.txt").unlink()
        self.assertEqual(picked(root), [])
        (root / "conf" / "list" / "one.txt").unlink()
        self.assertEqual(picked(root), ["tests/test_b.py"])
        write(root, "conf/other/x.txt", "x\n")  # a folder nobody listed
        write(root, "conf/list/one.txt", "1\n")
        self.assertEqual(picked(root), [])

    def test_a_failed_test_is_selected_until_it_passes(self):
        root = self.project(tests={**STORE, "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "outcome": "failed"}})
        self.assertEqual(picked(root), ["tests/test_a.py"])

    def test_a_test_file_without_a_record_is_selected_and_a_deleted_one_is_not(self):
        root = self.project(extra={"tests/test_new.py": "def test_n():\n    pass\n"})
        self.assertEqual(picked(root), ["tests/test_new.py"])
        (root / "tests" / "test_new.py").unlink()
        (root / "tests" / "test_slow.py").unlink()  # recorded, now gone: nothing to run
        self.assertEqual(picked(root), [])

    def test_a_runner_listed_in_test_exclude_is_never_an_unrecorded_test(self):
        root = self.project(extra={"tests/test_runner.py": "print('runs the others')\n"}, cfg={**MAP, "test_exclude": ["tests/test_runner.py"]})
        self.assertEqual(picked(root), [])

    def test_a_test_file_that_is_not_python_is_selected_while_it_has_no_record(self):
        cfg = {**MAP, "test_globs": ["test_*.py", "test_*.txt"]}
        root = self.project(extra={"tests/test_doc.txt": ">>> 1 + 1\n2\n"}, cfg=cfg)
        self.assertEqual(picked(root), ["tests/test_doc.txt"])

    def test_a_file_that_was_looked_for_and_did_not_exist_selects_the_test_when_it_appears(self):
        root = self.project(tests={**STORE, "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "absent": ["lib/local.py", "conf/local.json"]}})
        self.assertEqual(picked(root), [])
        write(root, "lib/unrelated.py", "X = 1\n")
        self.assertEqual(picked(root), [])
        write(root, "lib/local.py", "LOCAL = 1\n")
        self.assertEqual(picked(root), ["tests/test_a.py"])

    def test_non_test_python_files_under_the_roots_are_not_tests(self):
        root = self.project(extra={"tests/helpers.py": "X = 1\n", "tests/test_data.json": "{}\n"})
        self.assertEqual(picked(root), [])

    def test_groups_filter_the_selection_but_not_all(self):
        root = self.project()
        write(root, "tests/test_slow.py", "def test_slow():\n    assert 1\n")
        write(root, "lib/a.py", "A = 2\n")
        self.assertEqual(picked(root), ["tests/test_a.py", "tests/test_slow.py"])
        self.assertEqual(picked(root, "--skip-group", "slow"), ["tests/test_a.py"])
        self.assertEqual(picked(root, "--group", "slow"), ["tests/test_slow.py"])
        self.assertEqual(run(root, "--group", "nope")[0], 2)
        write(root, "uv.lock", "# changed\n")
        self.assertEqual(picked(root, "--skip-group", "slow"), ["ALL"])

    def test_output_forms(self):
        root = self.project()
        write(root, "lib/a.py", "A = 2\n")
        write(root, "lib/b.py", "B = 2\n")
        self.assertEqual(run(root, "--pytest-args")[1].split(), ["tests/test_a.py", "tests/test_b.py"])
        data = json.loads(run(root, "--json")[1])
        self.assertEqual(data["mode"], "tests")
        self.assertIn("lib/a.py changed", data["explain"]["tests/test_a.py"])
        code, out, err = run(root, "--explain")
        self.assertIn("run      tests/test_a.py <- tests/test_a.py::test_a: lib/a.py changed", err)


class WatchTests(ProjectCase):
    WATCH = {
        **STORE,
        "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "programs": ["sh"], "watches": [{"globs": ["scripts/**"], "why": "the program sh"}]},
        "tests/test_b.py::test_b": {**STORE["tests/test_b.py::test_b"], "programs": ["docker"], "watches": [{"globs": None, "why": "the program docker"}]},
    }

    def test_a_program_is_watched_over_the_files_the_map_names(self):
        root = self.project(tests=self.WATCH)
        write(root, "lib/unused.py", "X = 1\n")
        self.assertEqual(picked(root), ["tests/test_b.py"])  # the default watch is the whole repository except docs_only
        write(root, "scripts/run.sh", "echo 2\n")
        self.assertEqual(picked(root), ["tests/test_a.py", "tests/test_b.py"])

    def test_the_default_watch_leaves_out_docs_only_files(self):
        root = self.project(tests=self.WATCH)
        write(root, "README.md", "more\n")
        self.assertEqual(picked(root), [])

    def test_a_watch_of_nothing_never_selects(self):
        root = self.project(tests={**STORE, "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "programs": ["git"]}})
        write(root, "scripts/run.sh", "echo 2\n")
        self.assertEqual(picked(root), [])


class EnvironmentTests(ProjectCase):
    def test_a_changed_always_all_file_or_the_map_runs_everything(self):
        root = self.project()
        write(root, "uv.lock", "# changed\n")
        code, out, err = run(root, "--json")
        data = json.loads(out)
        self.assertEqual(data["mode"], "all")
        self.assertIn("uv.lock changed since the recorded run", data["reason"])
        root = self.project()
        write(root, "tests/test-map.json", json.dumps({**MAP, "all_args": ["tests", "-q"]}))
        self.assertEqual(picked(root), ["ALL"])

    def test_an_always_all_file_added_or_removed_runs_everything(self):
        root = self.project()
        (root / "pytest.ini").unlink()
        self.assertEqual(picked(root), ["ALL"])
        root = self.project(cfg={**MAP, "always_all": ["uv.lock", "pytest.ini", "tox.ini"]})
        write(root, "tox.ini", "[tox]\n")
        self.assertEqual(picked(root), ["ALL"])

    def test_another_python_or_recorder_version_runs_everything(self):
        root = self.project()
        store = json.loads((root / ".select-tests" / "store.json").read_text(encoding="utf-8"))
        for key, value in (("python", "2.7"), ("recorder", 999), ("platform", "other-os")):
            changed = json.loads(json.dumps(store))
            changed["fingerprint"][key] = value
            (root / ".select-tests" / "store.json").write_text(json.dumps(changed), encoding="utf-8")
            self.assertEqual(picked(root), ["ALL"], key)


class MapTests(unittest.TestCase):
    def load(self, raw) -> dict:
        root = new_temp("select-tests-")
        self.addCleanup(rmtree, root)
        write(root, "m.json", raw if isinstance(raw, str) else json.dumps(raw))
        return st.load_map(root / "m.json")

    def test_defaults_and_old_keys(self):
        cfg = self.load({"test_roots": ["tests"]})
        self.assertEqual((cfg["store"], cfg["all_args"], cfg["external_reads"]), (".select-tests/store.json", ["tests"], {}))
        for key in ("source_roots", "data", "dynamic_ok", "check_ignore"):
            with self.assertRaises(st.MapError) as ctx:
                self.load({"test_roots": ["tests"], key: []})
            self.assertIn("static selector", str(ctx.exception))

    def test_bad_maps_say_what_to_fix(self):
        bad = [
            "not json", [], {"version": 2, "test_roots": ["t"]}, {},
            {"test_roots": ["t"], "external_reads": {"docker": "Dockerfile"}},
            {"test_roots": ["t"], "external_reads": []},
            {"test_roots": ["t"], "untraced": [{"tests": ["t/**"]}]},
            {"test_roots": ["t"], "untraced": [{"tests": ["t/**"], "sources": ["s/**"], "other": 1}]},
            {"test_roots": ["t"], "untraced": {}},
            {"test_roots": ["t"], "groups": {"g": "t"}},
        ]
        for raw in bad:
            with self.assertRaises(st.MapError, msg=str(raw)):
                self.load(raw)

    def test_program_names_are_normalised(self):
        cfg = self.load({"test_roots": ["t"], "external_reads": {"Docker.EXE": ["Dockerfile"], "*": ["**"]}})
        self.assertEqual(cfg["external_reads"], {"docker": ["Dockerfile"], "*": ["**"]})


@unittest.skipUnless(has_git(), "needs git")
class SnapshotTests(GitCase):
    def test_a_store_recorded_at_an_older_commit_still_selects_by_content(self):
        root = self.project(use_git=True)
        write(root, "lib/b.py", "B = 2\n")
        git(root, "commit", "-q", "-am", "change b")
        write(root, "lib/unused.py", "X = 1\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "more")
        self.assertEqual(picked(root), ["tests/test_b.py"])  # b changed two commits ago, the record is older
        self.assertEqual(picked(root, "--rev", "HEAD"), ["tests/test_b.py"])
        self.assertEqual(picked(root, "--rev", "HEAD~2"), [])  # the commit the store was recorded at

    def test_staged_reads_the_index_not_the_disk(self):
        root = self.project(use_git=True)
        write(root, "lib/a.py", "A = 2\n")
        git(root, "add", "lib/a.py")
        write(root, "lib/a.py", "A = 1\n")  # the disk is back to the recorded content
        self.assertEqual(picked(root, "--staged"), ["tests/test_a.py"])
        self.assertEqual(picked(root), [])

    def test_a_rev_reads_that_tree_even_when_the_disk_differs(self):
        root = self.project(use_git=True)
        write(root, "lib/b.py", "B = 2\n")
        git(root, "commit", "-q", "-am", "b")
        write(root, "lib/b.py", "B = 1\n")
        self.assertEqual(picked(root, "--rev", "HEAD"), ["tests/test_b.py"])
        self.assertEqual(picked(root), [])

    def test_a_staged_new_test_file_and_a_listed_folder_are_seen_in_the_index(self):
        root = self.project(use_git=True)
        write(root, "tests/test_n.py", "def test_n():\n    pass\n")
        write(root, "conf/list/two.txt", "2\n")
        git(root, "add", "-A")
        self.assertEqual(picked(root, "--staged"), ["tests/test_b.py", "tests/test_n.py"])

    def test_a_git_ignored_dependency_is_compared_with_the_disk_in_every_snapshot(self):
        root = self.project(use_git=True)
        write(root, ".gitignore", ".select-tests/\nconf/cache.bin\n")
        git(root, "commit", "-q", "-am", "ignore the cache")
        write(root, "conf/cache.bin", "built\n")
        record(root, st.load_map(root / "tests/test-map.json"), {
            **STORE, "tests/test_a.py::test_a": {**STORE["tests/test_a.py::test_a"], "deps": ["lib/a.py", "tests/test_a.py", "conf/cache.bin"]},
        })
        for args in ((), ("--staged",), ("--rev", "HEAD")):
            self.assertEqual(picked(root, *args), [], args)  # not "deleted": the file is only absent from the commit
        write(root, "conf/cache.bin", "rebuilt\n")
        for args in ((), ("--staged",), ("--rev", "HEAD")):
            self.assertEqual(picked(root, *args), ["tests/test_a.py"], args)
        (root / "conf" / "cache.bin").unlink()
        self.assertEqual(picked(root, "--rev", "HEAD"), ["tests/test_a.py"])

    def test_a_bad_revision_runs_everything(self):
        root = self.project(use_git=True)
        code, out, err = run(root, "--rev", "no-such-rev")
        self.assertEqual((code, out.split()), (0, ["ALL"]))
        code, out, err = run(root, "--rev", "HEAD", "--json")
        self.assertEqual(json.loads(out)["mode"], "none")


class HashCacheTests(ProjectCase):
    def test_the_hash_cache_is_written_for_old_files_and_never_hides_an_edit(self):
        root = self.project()
        for rel in ("lib/a.py", "lib/b.py", "conf/x.json", "tests/test_a.py", "tests/test_b.py", "tests/test_slow.py", "uv.lock", "pytest.ini", "tests/test-map.json"):
            os.utime(root / rel, (1_000_000, 1_000_000))
        self.assertEqual(picked(root), [])
        cache = json.loads((root / ".select-tests" / "hashes.json").read_text(encoding="utf-8"))
        self.assertIn("lib/a.py", cache["files"])
        write(root, "lib/a.py", "A = 2\n")  # same size as before, edited just now: the cache is not trusted for a fresh time stamp
        self.assertEqual(picked(root), ["tests/test_a.py"])


@unittest.skipUnless(has_git(), "needs git")
class StampGateTests(GitCase):
    """A full run without CI: the stamp gate answers ALL when the last recorded whole-suite pass is missing or stale."""

    CHANGE = "lib/a.py"

    def setUp(self) -> None:
        self.root = make_project(use_git=True)
        self.addCleanup(rmtree, self.root)
        self.stamp = self.root / ".git" / "full-run.json"
        self.change()

    def change(self) -> None:
        write(self.root, self.CHANGE, f"A = {datetime.now().microsecond}\n")

    def answer(self, *args: str) -> List[str]:
        code, out, err = run(self.root, "--stamp", str(self.stamp), *args)
        self.assertEqual(code, 0, err)
        return out.split()

    def reason(self, *args: str) -> str:
        code, out, err = run(self.root, "--stamp", str(self.stamp), *args, "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)["reason"]

    def record(self, status: int = 0, *args: str) -> Tuple[int, str, str]:
        return run(self.root, "--stamp", str(self.stamp), "--record-full-run", str(status), *args)

    def age(self, days: float) -> None:
        data = json.loads(self.stamp.read_text(encoding="utf-8"))
        data["utc"] = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(st.STAMP_TIME)
        self.stamp.write_text(json.dumps(data), encoding="utf-8")

    def commit_all(self) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "c", "--allow-empty")

    def test_a_missing_stamp_runs_everything_and_the_gate_is_off_without_the_flag(self):
        self.assertEqual(self.answer(), ["ALL"])
        self.assertIn("no record of a full run", self.reason())
        self.assertEqual(run(self.root)[1].split(), ["tests/test_a.py"])

    def test_a_fresh_stamp_keeps_the_selection(self):
        self.commit_all()
        code, out, err = self.record()
        self.assertEqual(code, 0, err)
        saved = json.loads(self.stamp.read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved), ["commit", "tree", "utc", "version"])
        self.assertEqual(saved["commit"], git(self.root, "rev-parse", "HEAD"))
        self.assertEqual(saved["tree"], git(self.root, "rev-parse", "HEAD^{tree}"))
        write(self.root, "lib/a.py", "A = 77\n")
        self.assertEqual(self.answer(), ["tests/test_a.py"])

    def test_a_stamp_older_than_the_limit_runs_everything(self):
        self.commit_all()
        self.record()
        self.age(8)
        self.change()
        self.assertEqual(self.answer(), ["ALL"])
        self.assertIn("older than 7 days", self.reason())
        self.assertNotEqual(self.answer("--max-age-days", "10"), ["ALL"])
        self.age(2)
        self.assertEqual(self.answer("--max-age-days", "1"), ["ALL"])

    def test_a_stale_stamp_forces_a_full_run_only_for_a_change_outside_docs_only(self):
        write(self.root, "lib/a.py", FILES["lib/a.py"])
        self.commit_all()
        self.record()
        self.age(30)
        write(self.root, "README.md", "# only the docs changed\n")
        self.assertEqual(self.answer(), [])  # stale, but nothing outside docs_only differs from the stamped commit
        self.assertNotIn("ALL", run(self.root, "--stamp", str(self.stamp), "--explain")[2])
        self.assertIn("only docs_only files", json.loads(run(self.root, "--stamp", str(self.stamp), "--json")[1])["warnings"][0])
        write(self.root, "lib/unused.py", "X = 1\n")  # a new file outside docs_only
        self.assertEqual(self.answer(), ["ALL"])
        self.assertIn("first change outside docs_only: lib/unused.py", self.reason())

    def test_the_docs_only_rule_holds_for_a_commit_and_for_the_index(self):
        write(self.root, "lib/a.py", FILES["lib/a.py"])
        self.commit_all()
        self.record()
        self.age(30)
        write(self.root, "README.md", "# docs\n")
        git(self.root, "add", "-A")
        self.assertEqual(self.answer("--staged"), [])
        git(self.root, "commit", "-q", "-m", "docs")
        self.assertEqual(self.answer("--rev", "HEAD"), [])
        write(self.root, "conf/x.json", '{"changed": true}\n')
        git(self.root, "add", "-A")
        self.assertEqual(self.answer("--staged"), ["ALL"])
        git(self.root, "commit", "-q", "-m", "data")
        self.assertEqual(self.answer("--rev", "HEAD"), ["ALL"])
        self.assertEqual(self.answer("--rev", "HEAD~1"), [])

    def test_a_stale_stamp_with_no_record_to_compare_with_runs_everything_even_for_docs(self):
        write(self.root, "README.md", "# docs\n")
        self.assertEqual(self.answer(), ["ALL"])  # the stamp is missing: there is no stamped commit to diff against

    def test_too_many_commits_since_the_stamp_run_everything(self):
        self.commit_all()
        self.record()
        for i in range(3):
            write(self.root, "lib/unused.py", f"X = {i}\n")
            self.commit_all()
        self.assertNotEqual(self.answer("--max-commits", "3"), ["ALL"])
        self.assertEqual(self.answer("--max-commits", "2"), ["ALL"])
        self.assertIn("more than 2 commits ago (3 commits)", self.reason("--max-commits", "2"))

    def test_commits_that_leave_the_tree_unchanged_do_not_count(self):
        self.commit_all()
        self.record()
        for i in range(3):
            git(self.root, "commit", "-q", "--allow-empty", "-m", f"empty {i}")
        self.assertNotEqual(self.answer("--max-commits", "1"), ["ALL"])

    def test_a_stamp_from_a_branch_that_is_not_an_ancestor_runs_everything(self):
        self.commit_all()
        branch = git(self.root, "rev-parse", "--abbrev-ref", "HEAD")
        git(self.root, "checkout", "-q", "-b", "side")
        write(self.root, "lib/unused.py", "X = 5\n")
        self.commit_all()
        self.record()
        git(self.root, "checkout", "-q", branch)
        write(self.root, "lib/unused.py", "X = 6\n")
        self.commit_all()
        self.assertEqual(self.answer(), ["ALL"])
        self.assertIn("is not an ancestor of HEAD", self.reason())

    def test_a_failed_full_run_does_not_refresh_the_stamp(self):
        self.commit_all()
        code, out, err = self.record(1)
        self.assertEqual(code, 1)
        self.assertIn("not refreshed", err)
        self.assertFalse(self.stamp.exists())
        self.record()
        self.age(8)
        before = self.stamp.read_bytes()
        self.assertEqual(self.record(2)[0], 1)
        self.assertEqual(self.stamp.read_bytes(), before)
        self.change()
        self.assertEqual(self.answer(), ["ALL"])
        self.commit_all()
        self.assertEqual(self.record()[0], 0)
        self.assertNotEqual(self.answer(), ["ALL"])

    def test_the_gate_applies_to_an_answer_of_nothing_too(self):
        write(self.root, "lib/a.py", FILES["lib/a.py"])
        self.commit_all()
        self.assertEqual(self.answer(), ["ALL"])
        self.record()
        self.assertEqual(self.answer(), [])
        self.age(9)
        write(self.root, "lib/unused.py", "X = 1\n")  # no test depends on it: the selection is empty, the stamp is stale
        self.assertEqual(self.answer(), ["ALL"])

    def test_a_pass_is_recorded_only_for_a_commit_that_was_tested(self):
        for extra in ((), ("--stamp-rev", "HEAD")):  # lib/a.py differs from HEAD: the tests did not run on a commit
            code, out, err = self.record(0, *extra)
            self.assertEqual(code, 2)
            self.assertIn("not clean", err)
        self.assertFalse(self.stamp.exists())
        self.commit_all()
        write(self.root, "lib/untracked.py", "X = 1\n")  # an untracked file also changes what the tests ran against
        self.assertEqual(self.record()[0], 2)
        self.assertFalse(self.stamp.exists())
        (self.root / "lib" / "untracked.py").unlink()
        git(self.root, "commit", "-q", "--allow-empty", "-m", "later")
        code, out, err = self.record(0, "--stamp-rev", "HEAD~1")  # the clean tree is HEAD's, but HEAD~1 has another commit id and the same tree
        self.assertEqual(code, 0, err)
        write(self.root, "lib/b.py", "B = 2\n")
        git(self.root, "commit", "-q", "-am", "b")
        code, out, err = self.record(0, "--stamp-rev", "HEAD~1")  # HEAD~1 holds other content than the tree that ran
        self.assertEqual(code, 2)
        self.assertIn("not the tree", err)
        self.assertEqual(self.record(0, "--stamp-rev", "HEAD")[0], 0)
        self.assertTrue(self.stamp.exists())

    def test_a_stamp_that_cannot_be_trusted_runs_everything(self):
        self.commit_all()
        self.record()
        good = json.loads(self.stamp.read_text(encoding="utf-8"))
        bad = [
            "not json", json.dumps({**good, "utc": "yesterday"}), json.dumps({**good, "version": 2}),
            json.dumps({**good, "utc": (datetime.now(timezone.utc) + timedelta(days=3)).strftime(st.STAMP_TIME)}),
            json.dumps({**good, "commit": "0" * 40, "tree": "1" * 40}), json.dumps([1]),
        ]
        for text in bad:
            self.stamp.write_text(text, encoding="utf-8")
            self.assertEqual(self.answer(), ["ALL"], text)

    def test_limits_that_would_disable_the_gate_are_refused(self):
        for bad in (("--max-age-days", "nan"), ("--max-age-days", "-1"), ("--max-age-days", "inf"), ("--max-commits", "-1")):
            self.assertEqual(run(self.root, "--stamp", str(self.stamp), *bad)[0], 2, bad)

    def test_a_git_stamp_is_shared_by_every_worktree_of_a_clone(self):
        self.commit_all()
        other = new_temp("select-tests-wt-")
        self.addCleanup(rmtree, other)
        shutil.rmtree(str(other))
        git(self.root, "worktree", "add", "-q", "--detach", str(other))
        code, out, err = run(self.root, "--stamp", "git:full-run.json", "--record-full-run", "0")
        self.assertEqual(code, 0, err)
        common = Path(git(self.root, "rev-parse", "--git-common-dir"))
        common = common if common.is_absolute() else self.root / common
        self.assertTrue((common / "full-run.json").exists())
        self.assertEqual(st.resolve_stamp(other, "git:full-run.json").resolve(), (common / "full-run.json").resolve())
        git(self.root, "worktree", "remove", "--force", str(other))

    def test_full_run_does_not_describe_a_commit_while_an_untracked_file_is_in_the_tree(self):
        self.commit_all()
        write(self.root, "tests/test_untracked.py", "def test_u():\n    pass\n")
        done = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", sys.executable, "-c", "pass")
        self.assertEqual(done[0], 0)
        self.assertFalse(self.stamp.exists())
        self.assertIn("not refreshed", done[2])
        (self.root / "tests" / "test_untracked.py").unlink()
        self.assertEqual(run(self.root, "--stamp", str(self.stamp), "--full-run", "--", sys.executable, "-c", "pass")[0], 0)
        self.assertTrue(self.stamp.exists())

    def test_full_run_is_refused_when_the_command_changes_the_tree(self):
        self.commit_all()
        touch = "open('lib/made_during_the_run.py', 'w', encoding='utf-8').close()"
        done = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", sys.executable, "-c", touch)
        self.assertEqual(done[0], 0)
        self.assertFalse(self.stamp.exists())

    def test_full_run_records_only_a_passed_run_of_an_unchanged_commit(self):
        self.commit_all()
        py = sys.executable
        ok = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", py, "-c", "pass")
        self.assertEqual(ok[0], 0, ok[2])
        self.assertTrue(self.stamp.exists())
        self.stamp.unlink()
        failed = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", py, "-c", "import sys; sys.exit(3)")
        self.assertEqual(failed[0], 3)
        self.assertFalse(self.stamp.exists())
        commits = ("import subprocess; subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@e.invalid', 'commit', '-q', '--allow-empty', '-m', 'moved'], check=True)")
        moved = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", py, "-c", commits)
        self.assertEqual(moved[0], 0)
        self.assertIn("changed", moved[2])
        self.assertFalse(self.stamp.exists())
        write(self.root, "lib/a.py", "A = 12\n")  # a tracked file differs: the pass does not describe a commit
        dirty = run(self.root, "--stamp", str(self.stamp), "--full-run", "--", py, "-c", "pass")
        self.assertEqual(dirty[0], 0)
        self.assertFalse(self.stamp.exists())
        self.assertEqual(run(self.root, "--stamp", str(self.stamp), "--full-run")[0], 2)
        self.assertEqual(run(self.root, "--full-run", "--", py)[0], 2)


class SelectionMissTests(GitCase):
    """After a failed whole-suite run: each failing test file the selection before it would not have chosen is a miss."""

    def setUp(self) -> None:
        self.root = make_project(use_git=True)
        self.addCleanup(rmtree, self.root)
        self.stamp = self.root / ".git" / "full-run.json"
        write(self.root, "lib/a.py", "A = 2\n")  # selection now picks tests/test_a.py only

    def full_run(self, failing: List[str], status: int = 1) -> Tuple[int, str, str]:
        """A whole-suite command that rewrites the store the way a recorded run does, with `failing` marked failed."""
        code = (
            "import json, sys\n"
            "p = '.select-tests/store.json'\n"
            "s = json.load(open(p, encoding='utf-8'))\n"
            f"for node in {failing!r}:\n"
            "    s['tests'][node]['outcome'] = 'failed'\n"
            "json.dump(s, open(p, 'w', encoding='utf-8'))\n"
            f"sys.exit({status})\n"
        )
        return run(self.root, "--stamp", str(self.stamp), "--full-run", "--", sys.executable, "-c", code)

    def test_a_failure_the_selection_would_not_have_chosen_is_reported_and_one_it_chose_is_not(self):
        code, out, err = self.full_run(["tests/test_a.py::test_a", "tests/test_b.py::test_b"])
        self.assertEqual(code, 1)  # the command's own status
        self.assertIn("SELECTION MISS tests/test_b.py", err)
        self.assertNotIn("SELECTION MISS tests/test_a.py", err)
        self.assertIn("1 of 2 failing test file(s)", err)

    def test_the_selection_is_asked_without_the_stamp_gate_so_a_missing_stamp_hides_no_miss(self):
        self.assertFalse(self.stamp.exists())
        code, out, err = self.full_run(["tests/test_b.py::test_b"])
        self.assertIn("SELECTION MISS tests/test_b.py", err)

    def test_when_the_selection_was_all_every_failure_counts_as_chosen(self):
        write(self.root, "pytest.ini", "[pytest]\n# changed\n")  # an always_all file
        code, out, err = self.full_run(["tests/test_b.py::test_b"])
        self.assertEqual(code, 1)
        self.assertNotIn("SELECTION MISS", err)
        self.assertIn("answered ALL", err)

    def test_a_failed_run_with_no_failed_test_in_the_store_says_it_cannot_measure(self):
        code, out, err = self.full_run([], status=4)
        self.assertEqual(code, 4)
        self.assertNotIn("SELECTION MISS", err)
        self.assertIn("no selection miss can be measured", err)

    def test_a_passed_run_prints_no_selection_check(self):
        code, out, err = self.full_run([], status=0)
        self.assertNotIn("selection check", err)
        self.assertNotIn("SELECTION MISS", err)

    def test_failed_lists_the_test_files_whose_recorded_run_failed(self):
        self.assertEqual(picked(self.root, "--failed"), [])
        self.full_run(["tests/test_b.py::test_b", "tests/test_slow.py::test_slow"])
        self.assertEqual(picked(self.root, "--failed"), ["tests/test_b.py", "tests/test_slow.py"])
        self.assertEqual(run(self.root, "--failed", "--stamp", str(self.stamp), "--full-run", "--", sys.executable, "-c", "pass")[0], 2)


class StoreWriteTests(ProjectCase):
    def test_two_writers_at_once_do_not_collide_on_the_temporary_file(self):
        import threading
        from unittest import mock

        root = self.project()
        path = root / ".select-tests" / "store.json"
        errors: List[BaseException] = []

        def work(n: int) -> None:
            try:
                for i in range(15):
                    st.write_store(path, {"version": st.STORE_VERSION, "fingerprint": {}, "tests": {f"t{n}-{i}": {}}})
            except BaseException as e:  # noqa: BLE001 - the test reports whatever a writer hit
                errors.append(e)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], st.STORE_VERSION)
        self.assertEqual([p.name for p in path.parent.iterdir() if p.name.endswith(".new")], [])
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError("another process holds the file")
            return real(src, dst)

        with mock.patch.object(st.os, "replace", flaky), mock.patch.object(st.time, "sleep", lambda s: None):
            st.write_store(path, {"version": st.STORE_VERSION, "fingerprint": {}, "tests": {"kept": {}}})
        self.assertEqual(list(json.loads(path.read_text(encoding="utf-8"))["tests"]), ["kept"])
        self.assertEqual(len(calls), 3)


class CommandLineTests(ProjectCase):
    def test_help_and_exit_codes(self):
        env = {**os.environ, "PYTHONUTF8": "1"}
        help_run = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(help_run.returncode, 0)
        self.assertIn("--stamp", help_run.stdout)
        bad = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(bad.returncode, 2)

    def test_usage_errors(self):
        root = self.project()
        self.assertEqual(run(root, "--staged", "--rev", "HEAD")[0], 2)
        self.assertEqual(run(root, "--stamp-rev", "HEAD")[0], 2)
        self.assertEqual(run(root, "--record-full-run", "0")[0], 2)
        code, out, err = run(root.parent / "nope")
        self.assertEqual(code, 2)
        write(root, "tests/test-map.json", "{")
        code, out, err = run(root)
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_the_selector_runs_as_a_script_from_another_folder(self):
        root = self.project()
        write(root, "lib/a.py", "A = 2\n")
        env = {**os.environ, "PYTHONUTF8": "1"}
        done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(root), "--map", "tests/test-map.json"], capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual((done.returncode, done.stdout.split()), (0, ["tests/test_a.py"]))


if __name__ == "__main__":
    unittest.main()
