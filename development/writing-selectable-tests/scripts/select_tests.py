#!/usr/bin/env python3
"""Select the tests a change can affect, from what the tests did when they last ran (Python 3.9+, standard library only).

A recorder (`select_tests_recorder.py`, a pytest plugin, needs `coverage`) traces every test: the repository files
whose lines it executed, that it imported, opened or listed, and every external program it started, in the test
process and in the Python processes the test starts. The result is a store (JSON, git-ignored). This script reads
the store and the files as they are now; it never reads Python source.

Changed files are the files whose content differs from the content recorded for a test (a content hash, not a git
diff, so a store recorded at an older commit stays correct), plus directories whose listing differs (a file added or
removed where a test listed files). A test is selected when:
  - a file it depends on changed, or was deleted, or a directory it listed changed (its own file included);
  - a program it started reads, by the map's `external_reads` or `untraced` rules, something that changed;
  - its last run failed, or its test file has no record (new, or never completed a run).
The answer is `ALL` when there is no store, the environment fingerprint differs (Python and recorder version, the
platform, a file matched by the map's `always_all`, the map itself) or the stamp gate says the last whole-suite pass is
stale and the change touches a file outside the map's `docs_only`.
Output is test FILES (a selected file runs whole), one per line, or `ALL`, or nothing when no test needs to run.

  python select_tests.py --map tests/test-map.json                 files on disk against the store
  python select_tests.py --map tests/test-map.json --staged        the git index (pre-commit)
  python select_tests.py --map tests/test-map.json --rev HEAD      the tree of a commit (pre-push)
  python select_tests.py --map M --stamp git:full-run.json --full-run -- python -m pytest -p select_tests_recorder

Options: --pytest-args (space-joined, `ALL` prints the map's `all_args`), --json, --explain (stderr: why each file),
--group / --skip-group (map groups), and the stamp gate: --stamp FILE (`git:NAME` is NAME in the git common folder, shared
by every worktree of a clone), --max-age-days (default 7), --max-commits (default 50), --full-run -- CMD (runs CMD,
records the stamp when it exits 0 with HEAD unchanged and the working tree clean), --record-full-run STATUS
[--stamp-rev REV] (for a hook that has run the suite itself: records only on a clean working tree whose tree is the
tested commit's). Exit 0 for every answer, 2 for a usage error, a bad map or a failed record.

Selection misses (the soundness measure): `--full-run` with `--map M` asks for the selection of the working tree before the
run, without the stamp gate (the store is rewritten by the run), and after a failed run lists every test file the recorded
run marks failed that the selection would not have chosen: a map or recorder defect (or a flaky test), written to stderr; the
exit status stays the command's. `--map M --failed` prints the test files whose recorded run failed (for a hook that runs the
suite itself, see `guarding-repository`'s `--failed-command`).

Map (JSON; unknown keys are an error; paths and globs relative to --root with `/`; `*` stays in a folder, `**` crosses
folders, a glob without `/` matches at any depth):
  {"version": 1,
   "test_roots": ["tests"],            required: folders that hold tests
   "test_globs": ["test_*.py", "*_test.py"],
   "test_exclude": ["tests/run_all.py"],   files that match test_globs but are runners, not tests (never "unrecorded")
   "exclude": ["vendor/**"],           never recorded or hashed, besides .git, .venv, node_modules, __pycache__ ...
   "always_all": ["uv.lock", "pyproject.toml", "**/conftest.py", "tools/select_tests*.py"],   a change runs everything
   "docs_only": ["**/*.md"],           left out of the default external watch (see below)
   "store": ".select-tests/store.json",   the recorded dependencies (git-ignored), with a hash cache beside it
   "external_reads": {"git": [], "docker": ["Dockerfile", "docker/**"], "*": ["**"]},
        per external (non-Python) program: the repository files it may read. `[]` reads none; a missing program uses
        "*"; without "*" the whole repository except `docs_only`. Files named in its argv always count.
   "untraced": [{"tests": ["tests/spark/**"], "sources": ["src/**/*.py"]}],
        tests that run Python the recorder cannot see (JVM workers, containers, remote): they depend on the sources
   "groups": {"slow": ["tests/integration/**"]}, "all_args": ["tests"],
   "slow_test_seconds": 10}            the recorder names the tests slower than this after a run (absent: off)
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import posixpath
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

RECORDER_VERSION = 5
STORE_VERSION = 1
MAP_KEYS = {
    "version", "test_roots", "test_globs", "test_exclude", "exclude", "always_all", "docs_only", "store", "external_reads",
    "untraced", "groups", "all_args", "slow_test_seconds",
}
DEFAULT_TEST_GLOBS = ["test_*.py", "*_test.py"]
DEFAULT_STORE = ".select-tests/store.json"
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", "site-packages",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".select-tests",
}
PYTHON_NAMES = re.compile(r"^(?:python[\d.]*|pythonw|py|pypy[\d.]*)$")
STAMP_VERSION = 1
STAMP_TIME = "%Y-%m-%dT%H:%M:%SZ"
DEFAULT_MAX_DAYS = 7.0
DEFAULT_MAX_COMMITS = 50


class MapError(Exception):
    """The map file is missing, unreadable or invalid."""


# ---------------------------------------------------------------------------------------------- globs
_GLOB_CACHE: Dict[str, "re.Pattern[str]"] = {}


def glob_regex(pattern: str) -> "re.Pattern[str]":
    """Compile a glob: `*` and `?` stay inside one folder, `**` crosses folders, no `/` means any depth."""
    cached = _GLOB_CACHE.get(pattern)
    if cached is not None:
        return cached
    p = pattern.replace("\\", "/")
    anchored = False
    if p.startswith("/"):
        p, anchored = p[1:], True
    if "/" in p.rstrip("/"):
        anchored = True
    if p.endswith("/"):
        p += "**"
    out: List[str] = []
    i = 0
    while i < len(p):
        c = p[i]
        if c == "*":
            if p.startswith("**", i):
                i += 2
                if p.startswith("/", i):
                    out.append("(?:.*/)?")
                    i += 1
                else:
                    out.append(".*")
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            if j < len(p) and p[j] in "!^":
                j += 1
            if j < len(p) and p[j] == "]":
                j += 1
            while j < len(p) and p[j] != "]":
                j += 1
            if j >= len(p):
                out.append(re.escape(c))
                i += 1
            else:
                body = p[i + 1:j].replace("\\", "\\\\")
                if body[:1] in "!^":
                    body = "^" + body[1:]
                out.append("[" + body + "]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    rx = re.compile(("^" if anchored else "^(?:.*/)?") + "".join(out) + "$")
    _GLOB_CACHE[pattern] = rx
    return rx


def matches(path: str, globs: Iterable[str]) -> bool:
    return any(glob_regex(g).match(path) for g in globs)


def norm_rel(p: str) -> str:
    """Repository-relative path with forward slashes, no `./`; the root itself is ''."""
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p == ".":
        return ""
    n = posixpath.normpath(p)
    return "" if n == "." else n



def program_name(argv0: str) -> str:
    """Lower-case base name of a program, without .exe/.cmd/.bat."""
    base = posixpath.basename(str(argv0).replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


# ------------------------------------------------------------------------------------------------ map
def _str_list(data: dict, key: str, default: Optional[List[str]] = None) -> List[str]:
    v = data.get(key, default if default is not None else [])
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise MapError(f"map key '{key}' must be a list of strings")
    return list(v)


def load_map(path: Path, data: Optional[bytes] = None) -> dict:
    """The map with defaults filled in; raises MapError with a message that says what to fix."""
    try:
        raw = json.loads(data.decode("utf-8-sig") if data is not None else Path(path).read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as e:
        raise MapError(f"the map {path} is not UTF-8: {e}") from None
    except OSError as e:
        raise MapError(f"cannot read the map {path}: {e}") from None
    except ValueError as e:
        raise MapError(f"the map {path} is not valid JSON: {e}") from None
    if not isinstance(raw, dict):
        raise MapError(f"the map {path} must be a JSON object")
    unknown = sorted(set(raw) - MAP_KEYS)
    if unknown:
        raise MapError(
            f"unknown map key(s): {', '.join(unknown)}; allowed: {', '.join(sorted(MAP_KEYS))} "
            "(a map written for the static selector has source_roots, data, dynamic_ok, check_ignore: remove them)"
        )
    if raw.get("version", 1) != 1:
        raise MapError("unsupported map version (this script reads version 1)")
    slow = raw.get("slow_test_seconds")
    if "slow_test_seconds" in raw and (isinstance(slow, bool) or not isinstance(slow, (int, float)) or not 0 < slow < math.inf):
        raise MapError(f"map key 'slow_test_seconds' must be a positive number of seconds (leave it out to switch the notice off), not {json.dumps(slow)}")
    cfg = {
        "test_roots": [norm_rel(r) for r in _str_list(raw, "test_roots")],
        "test_globs": _str_list(raw, "test_globs", DEFAULT_TEST_GLOBS),
        "test_exclude": _str_list(raw, "test_exclude"),
        "exclude": _str_list(raw, "exclude"),
        "always_all": _str_list(raw, "always_all"),
        "docs_only": _str_list(raw, "docs_only"),
        "store": norm_rel(str(raw.get("store", DEFAULT_STORE))) or DEFAULT_STORE,
        "external_reads": {},
        "untraced": [],
        "groups": {},
        "all_args": _str_list(raw, "all_args"),
        "slow_test_seconds": slow,
    }
    if not cfg["test_roots"]:
        raise MapError("map key 'test_roots' is required: the folders that hold tests, for example [\"tests\"]")
    if not cfg["all_args"]:
        cfg["all_args"] = [r or "." for r in cfg["test_roots"]]
    ext = raw.get("external_reads", {})
    if not isinstance(ext, dict) or not all(isinstance(k, str) and isinstance(v, list) and all(isinstance(g, str) for g in v) for k, v in ext.items()):
        raise MapError("map key 'external_reads' must be an object of program name -> list of globs (`[]` reads nothing)")
    cfg["external_reads"] = {program_name(k) if k != "*" else "*": list(v) for k, v in ext.items()}
    untraced = raw.get("untraced", [])
    if not isinstance(untraced, list):
        raise MapError("map key 'untraced' must be a list of {tests, sources} objects")
    for i, rule in enumerate(untraced):
        if not isinstance(rule, dict) or set(rule) - {"tests", "sources", "note"}:
            raise MapError(f"untraced rule {i}: an object with 'tests' and 'sources' globs and an optional 'note' is expected")
        tests, sources = _str_list(rule, "tests"), _str_list(rule, "sources")
        if not tests or not sources:
            raise MapError(f"untraced rule {i}: 'tests' and 'sources' must each list at least one glob")
        cfg["untraced"].append({"tests": tests, "sources": sources, "note": str(rule.get("note", ""))})
    groups = raw.get("groups", {})
    if not isinstance(groups, dict):
        raise MapError("map key 'groups' must be an object of name -> test globs")
    for name, globs in groups.items():
        if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
            raise MapError(f"group '{name}' must be a list of test globs")
        cfg["groups"][name] = list(globs)
    return cfg


# ------------------------------------------------------------------------------------------ file list
def _git(root: Path, *args: str, stdin: Optional[bytes] = None) -> bytes:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args], cwd=str(root), input=stdin, capture_output=True, check=True
    ).stdout


def _split_z(out: bytes) -> List[str]:
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def filter_files(names: Iterable[str], exclude: Sequence[str]) -> List[str]:
    return sorted({
        n for n in names
        if not (SKIP_DIRS & set(n.split("/")[:-1])) and not (exclude and matches(n, exclude))
    })


def list_files(root: Path, exclude: Sequence[str] = ()) -> List[str]:
    """Repository files on disk (tracked and untracked, not ignored, not deleted); a folder walk without git."""
    try:
        out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        names = set(_split_z(out)) - set(_split_z(_git(root, "ls-files", "-z", "--deleted")))
    except (subprocess.CalledProcessError, OSError):
        names = set()
        for folder, dirs, files in os.walk(str(root)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            rel = os.path.relpath(folder, str(root)).replace(os.sep, "/")
            prefix = "" if rel == "." else rel + "/"
            names.update(prefix + f for f in files)
    return filter_files(names, exclude)


_PREFIX: Dict[str, str] = {}


def show_prefix(root: Path) -> str:
    """The folder of root relative to the git top level, with a trailing slash ('' at the top)."""
    key = str(root)
    if key not in _PREFIX:
        _PREFIX[key] = _git(root, "rev-parse", "--show-prefix").decode("utf-8").strip()
    return _PREFIX[key]


def snapshot_names(root: Path, source: str) -> List[str]:
    """Files of the index (source ':') or of a commit tree, relative to root; raises on a git failure."""
    if source == ":":
        return _split_z(_git(root, "ls-files", "-z", "--cached"))
    prefix = show_prefix(root)
    names = _split_z(_git(root, "ls-tree", "-r", "-z", "--name-only", "--full-name", source))
    return [n[len(prefix):] for n in names if n.startswith(prefix)]


def snapshot_blobs(root: Path, source: str, names: Sequence[str]) -> Dict[str, bytes]:
    """Content of files in the index or a commit, read with one `git cat-file --batch`."""
    if not names:
        return {}
    prefix = show_prefix(root)
    head = "" if source == ":" else source
    request = "".join(f"{head}:{prefix}{n}\n" for n in names).encode("utf-8", "surrogateescape")
    out = _git(root, "cat-file", "--batch", stdin=request)
    blobs: Dict[str, bytes] = {}
    pos = 0
    for n in names:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].decode("utf-8", "replace")
        pos = nl + 1
        if header.endswith(" missing") or header.endswith(" ambiguous"):
            continue
        size = int(header.rsplit(" ", 1)[1])
        blobs[n] = out[pos:pos + size]
        pos += size + 1
    return blobs


# ---------------------------------------------------------------------------------- hashes and listings
def atomic_write(path: Path, text: str) -> None:
    """Write a UTF-8 file by replacing it; the temporary name is unique, so two runs at once cannot collide (Windows may refuse a replace for a moment)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{os.urandom(6).hex()}.new")
    tmp.write_bytes(text.encode("utf-8"))
    for attempt in range(20):
        try:
            os.replace(str(tmp), str(path))
            return
        except OSError:  # Windows refuses a replace for a moment while another process replaces the same file
            if attempt == 19 or not tmp.exists():
                if tmp.exists():
                    tmp.unlink()
                raise
            time.sleep(0.05)


def hash_bytes(data: bytes) -> str:
    """Content hash used for every recorded file: CRLF counts as LF, so a checkout with other line endings still matches."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


def function_lines(data: bytes) -> Optional[Set[int]]:
    """The lines of Python source that run only when a function is called: every body that starts below its `def`. None when
    the source does not parse."""
    try:
        todo: List[ast.AST] = [ast.parse(data)]
    except (SyntaxError, ValueError, RecursionError):
        return None
    out: Set[int] = set()
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            head = max([node.lineno, *(getattr(n, "end_lineno", 0) or 0 for n in [*ast.walk(node.args), *([node.returns] if node.returns else [])])])
            first = node.body[0].lineno
            if first > head:
                out.update(range(first, (node.end_lineno or first) + 1))
                continue
        todo.extend(ast.iter_child_nodes(node))
    return out


def shape_bytes(data: bytes) -> Optional[str]:
    """Hash of what a Python file gives to code that imports it and calls none of its functions: everything but the function
    bodies. None when it does not parse: compare the whole content then."""
    data = data.replace(b"\r\n", b"\n")
    bodies = function_lines(data)
    if bodies is None:
        return None
    return hashlib.sha256(b"\n".join(line for n, line in enumerate(data.split(b"\n"), 1) if n not in bodies)).hexdigest()[:16]


class Disk:
    """The repository as it is on disk, with a stat-keyed hash cache beside the store."""

    kind = "disk"

    def __init__(self, root: Path, cfg: dict) -> None:
        self.root, self.cfg = root, cfg
        self._files: Optional[List[str]] = None
        self._hash: Dict[str, Optional[str]] = {}
        self.cache_path = root / posixpath.dirname(cfg["store"]) / "hashes.json" if posixpath.dirname(cfg["store"]) else root / "select-tests-hashes.json"
        self._cache: Dict[str, list] = {}
        try:
            loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == 1 and isinstance(loaded.get("files"), dict):
                self._cache = loaded["files"]
        except (OSError, ValueError):
            pass
        self._dirty = False

    def files(self) -> List[str]:
        if self._files is None:
            self._files = list_files(self.root, self.cfg["exclude"])
        return self._files

    def prefetch(self, rels: Iterable[str]) -> None:
        return None

    def hash(self, rel: str) -> Optional[str]:
        if rel in self._hash:
            return self._hash[rel]
        path = self.root / rel
        result: Optional[str]
        try:
            st = path.stat()
            entry = self._cache.get(rel)
            fresh = time.time() - st.st_mtime > 3  # a file edited a moment ago may keep its size and time stamp
            if entry and fresh and entry[0] == st.st_size and entry[1] == st.st_mtime_ns:
                result = entry[2]
            else:
                result = hash_bytes(path.read_bytes())
                if fresh:
                    self._cache[rel] = [st.st_size, st.st_mtime_ns, result]
                    self._dirty = True
        except OSError:
            result = None
        self._hash[rel] = result
        return result

    def shape(self, rel: str) -> Optional[str]:
        try:
            return shape_bytes((self.root / rel).read_bytes())
        except OSError:
            return None

    def close(self) -> None:
        if self._dirty:
            try:
                atomic_write(self.cache_path, json.dumps({"version": 1, "files": self._cache}))
            except OSError:
                pass


class Tree:
    """The git index (source ':') or the tree of a commit, read without touching the disk."""

    def __init__(self, root: Path, cfg: dict, source: str) -> None:
        self.root, self.cfg, self.source = root, cfg, source
        self.kind = "index" if source == ":" else source
        self._files = filter_files(snapshot_names(root, source), cfg["exclude"])
        self._hash: Dict[str, Optional[str]] = {}

    def files(self) -> List[str]:
        return self._files

    def prefetch(self, rels: Iterable[str]) -> None:
        need = [r for r in rels if r not in self._hash]
        blobs = snapshot_blobs(self.root, self.source, need) if need else {}
        missing = []
        for r in need:
            self._hash[r] = hash_bytes(blobs[r]) if r in blobs else None
            if r not in blobs:
                missing.append(r)
        for r in self._ignored(missing):  # a git-ignored file is in no commit: compare it with the disk
            try:
                self._hash[r] = hash_bytes((self.root / r).read_bytes())
            except OSError:
                pass

    def _ignored(self, rels: Sequence[str]) -> List[str]:
        """The paths among `rels` that a .gitignore rule covers and that git does not track."""
        if not rels:
            return []
        done = subprocess.run(
            ["git", "check-ignore", "-z", "--stdin"], cwd=str(self.root), input="\0".join(rels).encode("utf-8", "surrogateescape") + b"\0",
            capture_output=True,
        )
        return _split_z(done.stdout) if done.returncode == 0 else []

    def hash(self, rel: str) -> Optional[str]:
        if rel not in self._hash:
            self.prefetch([rel])
        return self._hash[rel]

    def shape(self, rel: str) -> Optional[str]:
        data = snapshot_blobs(self.root, self.source, [rel]).get(rel)
        return shape_bytes(data) if data is not None else None

    def close(self) -> None:
        return None


class ListingIndex:
    """Immediate children of every folder of a file list, hashed the way the recorder hashes a listing."""

    def __init__(self, files: Iterable[str]) -> None:
        self.children: Dict[str, Set[str]] = {}
        for f in files:
            parts = f.split("/")
            for i in range(len(parts)):
                self.children.setdefault("/".join(parts[:i]), set()).add(parts[i] + ("/" if i < len(parts) - 1 else ""))

    def hash(self, folder: str) -> str:
        return hashlib.sha256("\n".join(sorted(self.children.get(folder, ()))).encode("utf-8", "replace")).hexdigest()[:16]


def watch_files(files: Sequence[str], globs: Optional[Sequence[str]], docs_only: Sequence[str]) -> List[str]:
    """Files a watch covers: its globs, or (globs None) the whole repository except the map's docs_only."""
    if globs is None:
        return [f for f in files if not (docs_only and matches(f, docs_only))]
    return [f for f in files if matches(f, globs)]


def watch_hash(files: Sequence[str], globs: Optional[Sequence[str]], docs_only: Sequence[str], hash_of: Callable[[str], Optional[str]]) -> str:
    digest = hashlib.sha256()
    for f in watch_files(files, globs, docs_only):
        digest.update(f"{f}\0{hash_of(f)}\n".encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


def always_files(files: Sequence[str], cfg: dict, map_rel: str) -> List[str]:
    """Files whose change runs everything: the `always_all` globs and the map itself."""
    out = [f for f in files if matches(f, cfg["always_all"])]
    if map_rel and map_rel in files and map_rel not in out:
        out.append(map_rel)
    return sorted(out)


def python_version() -> str:
    return f"{sys.version_info[0]}.{sys.version_info[1]}"


def is_test_file(path: str, cfg: dict) -> bool:
    roots = cfg["test_roots"]
    under = any(r == "" or path == r or path.startswith(r + "/") for r in roots)
    return under and matches(path, cfg["test_globs"]) and not matches(path, cfg["test_exclude"])


# ---------------------------------------------------------------------------------------------- store
def load_store(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != STORE_VERSION or not isinstance(data.get("tests"), dict):
        return None
    if not isinstance(data.get("fingerprint"), dict):
        return None
    return data


def write_store(path: Path, store: dict) -> None:
    atomic_write(path, json.dumps(store, indent=0, separators=(",", ":")))


# ---------------------------------------------------------------------------------------- selection
class Selection:
    def __init__(self) -> None:
        self.mode = "none"  # all | tests | none
        self.reason = ""
        self.tests: List[str] = []
        self.explain: Dict[str, str] = {}
        self.warnings: List[str] = []


def all_reason(cfg: dict, snap, store: Optional[dict], map_rel: str) -> str:
    """Why everything must run ('' when the store is usable and the environment is the recorded one)."""
    if store is None:
        return "no recorded run (no store, or it is unreadable): run the whole suite once with the recorder"
    fp = store["fingerprint"]
    if fp.get("recorder") != RECORDER_VERSION:
        return f"the store was recorded by recorder version {fp.get('recorder')}, this selector reads {RECORDER_VERSION}"
    if fp.get("python") != python_version():
        return f"the store was recorded with Python {fp.get('python')}, this is {python_version()}: run the selector with the interpreter that runs the tests"
    if fp.get("platform") != sys.platform:
        return f"the store was recorded on {fp.get('platform')}, this is {sys.platform}: record again on this platform"
    files = snap.files()
    always = always_files(files, cfg, map_rel)
    snap.prefetch(always)
    recorded = fp.get("always") or {}
    for f in sorted(set(always) | set(recorded)):
        if recorded.get(f) != (snap.hash(f) if f in always else None):
            return f"{f} changed since the recorded run (always_all)"
    return ""


def select(root: Path, cfg: dict, snap, store: Optional[dict], map_rel: str) -> Selection:
    sel = Selection()
    why_all = all_reason(cfg, snap, store, map_rel)
    if why_all:
        sel.mode, sel.reason = "all", why_all
        return sel
    assert store is not None
    files = snap.files()
    fileset = set(files)
    tests = store["tests"]
    need: Set[str] = set()
    for rec in tests.values():
        if rec.get("file") in fileset:
            need.update(d[0] for d in rec.get("deps", ()))
    snap.prefetch(need)
    listing = ListingIndex(files)
    watch_memo: Dict[Tuple[Optional[Tuple[str, ...]]], str] = {}
    shapes: Dict[str, Optional[str]] = {}
    reasons: Dict[str, str] = {}
    for nodeid, rec in sorted(tests.items()):
        f = rec.get("file")
        if f not in fileset or f in reasons:
            continue
        why = ""
        if rec.get("outcome") != "passed":
            why = "failed in the recorded run"
        if not why:
            for path, h, *shape in rec.get("deps", ()):
                if snap.hash(path) != h:
                    if shape and shape[0] is not None:  # imported only: a change inside a function cannot reach this test
                        if path not in shapes:
                            shapes[path] = snap.shape(path)
                        if shapes[path] == shape[0]:
                            continue
                    why = f"{path} changed" if path in fileset else f"{path} was deleted"
                    break
        if not why:
            for folder, h in rec.get("dirs", ()):
                if listing.hash(folder) != h:
                    why = f"the files in {folder or '.'}/ changed (added or removed)"
                    break
        if not why:
            for w in rec.get("watches", ()):
                globs = w.get("globs")
                key = (tuple(globs) if globs is not None else None,)
                if key not in watch_memo:
                    snap.prefetch(watch_files(files, globs, cfg["docs_only"]))
                    watch_memo[key] = watch_hash(files, globs, cfg["docs_only"], snap.hash)
                if watch_memo[key] != w.get("hash"):
                    why = f"a file changed that {w.get('why', 'an external program')} may read"
                    break
        if why:
            reasons[f] = f"{nodeid}: {why}"
    recorded_files = {rec.get("file") for rec in tests.values()}
    for f in files:
        if is_test_file(f, cfg) and f not in recorded_files:
            reasons[f] = "no recorded run of this test file"
    sel.tests = sorted(reasons)
    sel.explain = dict(reasons)
    sel.mode = "tests" if sel.tests else "none"
    sel.reason = f"{len(sel.tests)} test file(s) depend on a change" if sel.tests else "no recorded dependency changed"
    return sel


def filter_groups(sel: Selection, groups: Dict[str, List[str]], keep: Sequence[str], skip: Sequence[str]) -> None:
    for name in list(keep) + list(skip):
        if name not in groups:
            raise MapError(f"unknown group '{name}'; the map defines: {', '.join(sorted(groups)) or '(none)'}")
    if sel.mode == "all":
        if keep or skip:
            sel.warnings.append("the group filters do not narrow ALL: run everything, or pass markers to the runner")
        return
    if sel.mode != "tests":
        return
    tests = sel.tests
    if keep:
        tests = [t for t in tests if any(matches(t, groups[g]) for g in keep)]
    if skip:
        tests = [t for t in tests if not any(matches(t, groups[g]) for g in skip)]
    sel.tests = tests
    sel.explain = {t: sel.explain[t] for t in tests}
    if not tests:
        sel.mode = "none"
        sel.reason += "; none left after the group filter"


# ------------------------------------------------------------------------------------------ stamp gate
def resolve_stamp(root: Path, text: str) -> Path:
    """`git:NAME` is NAME inside the git common folder (shared by every worktree of a clone); else a path against root."""
    if text.startswith("git:"):
        out = _git(root, "rev-parse", "--git-common-dir").decode("utf-8").strip()
        base = Path(out)
        return (base if base.is_absolute() else root / base) / text[4:]
    p = Path(text)
    return p if p.is_absolute() else root / p


def read_stamp(stamp: Path) -> Tuple[datetime, str, str]:
    """(when, commit, tree) of a stamp file; raises when it is missing, not JSON or not the shape this script writes."""
    raw = json.loads(stamp.read_text(encoding="utf-8-sig"))
    when = datetime.strptime(raw["utc"], STAMP_TIME).replace(tzinfo=timezone.utc)
    commit, tree = raw["commit"], raw["tree"]
    if raw.get("version") != STAMP_VERSION or not isinstance(commit, str) or not isinstance(tree, str):
        raise ValueError("shape")
    return when, commit, tree


def stamp_due(root: Path, stamp: Path, max_days: float, max_commits: int, head: str = "HEAD",
              now: Optional[datetime] = None) -> str:
    """Why a full run is due: '' when the stamp records a whole-suite pass that is recent enough, else the reason.

    Stale means: no or unreadable or future-dated stamp, a pass older than `max_days`, a stamped commit that is not an
    ancestor of `head`, or more than `max_commits` commits between them (a head whose tree equals the stamped tree
    needs no commit count: that content already passed).
    """
    try:
        when, commit, tree = read_stamp(stamp)
    except FileNotFoundError:
        return f"no record of a full run ({stamp} is missing)"
    except (OSError, ValueError, KeyError, TypeError):
        return f"the record of the last full run ({stamp}) is unreadable"
    age = ((now or datetime.now(timezone.utc)) - when).total_seconds() / 86400
    if age < -1:
        return f"the record of the last full run ({stamp}) is dated in the future"
    if age > max_days:
        return f"last full run older than {max_days:g} days ({age:.1f} days ago)"
    try:
        if _git(root, "rev-parse", f"{head}^{{tree}}").decode().strip() == tree:
            return ""
        if subprocess.run(["git", "merge-base", "--is-ancestor", commit, head], cwd=str(root), capture_output=True).returncode != 0:
            return f"the commit of the last full run ({commit[:12]}) is not an ancestor of {head}"
        count = int(_git(root, "rev-list", "--count", f"{commit}..{head}").decode().strip())
    except (subprocess.CalledProcessError, OSError, ValueError):
        return "git cannot compare the head with the commit of the last full run"
    if count > max_commits:
        return f"last full run more than {max_commits} commits ago ({count} commits)"
    return ""


def changed_since_stamp(root: Path, stamp: Path, source: Optional[str], cfg: dict) -> Optional[List[str]]:
    """Files outside the map's `docs_only` that differ between the stamped commit and what is being analysed.

    `source` is None for the working tree, ':' for the index, else a revision. None when the stamp names no commit git knows
    (nothing to compare with: the caller keeps the answer ALL).
    """
    try:
        when, commit, _ = read_stamp(stamp)
        if (datetime.now(timezone.utc) - when).total_seconds() < -86400:
            return None
        _git(root, "cat-file", "-e", f"{commit}^{{commit}}")
        base = ["diff", "--name-only", "-z", "--no-renames", "--relative"]
        if source is None:
            names = _split_z(_git(root, *base, commit)) + _split_z(_git(root, "ls-files", "-z", "--others", "--exclude-standard"))
        elif source == ":":
            names = _split_z(_git(root, *base, "--cached", commit))
        else:
            names = _split_z(_git(root, *base, commit, source))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        return None
    docs = cfg["docs_only"]
    return [f for f in filter_files(names, cfg["exclude"]) if not (docs and matches(f, docs))]


def write_stamp(root: Path, stamp: Path, rev: str, now: Optional[datetime] = None) -> str:
    commit = _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}").decode().strip()
    tree = _git(root, "rev-parse", f"{commit}^{{tree}}").decode().strip()
    data = {"version": STAMP_VERSION, "utc": (now or datetime.now(timezone.utc)).strftime(STAMP_TIME), "commit": commit, "tree": tree}
    atomic_write(stamp, json.dumps(data, indent=2) + "\n")
    return commit


def tree_state(root: Path) -> Tuple[str, str]:
    """(HEAD commit, changes as `git status` lists them) for the full-run guard: tracked changes and untracked, not ignored, files."""
    head = _git(root, "rev-parse", "HEAD").decode().strip()
    status = _git(root, "status", "--porcelain", "--untracked-files=all").decode("utf-8", "replace").strip()
    return head, status


def record_full_run(root: Path, stamp: Path, exit_status: int, rev: Optional[str] = None) -> int:
    """Write the stamp after a whole-suite pass the caller ran. 0 recorded, 1 the run failed (stamp untouched), 2 cannot record."""
    if exit_status != 0:
        print(f"select_tests: the full run exited with {exit_status}: the stamp {stamp} is not refreshed", file=sys.stderr)
        return 1
    try:
        if tree_state(root)[1]:
            print("select_tests: the working tree is not clean (changed or untracked files), so the pass does not describe a commit: "
                  "commit or stash first", file=sys.stderr)
            return 2
        if rev is not None and _git(root, "rev-parse", f"{rev}^{{tree}}").decode().strip() != _git(root, "rev-parse", "HEAD^{tree}").decode().strip():
            print(f"select_tests: the tests ran on the working tree, which is not the tree of {rev}: nothing recorded", file=sys.stderr)
            return 2
        commit = write_stamp(root, stamp, rev or "HEAD")
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"select_tests: cannot record the full run: {e}", file=sys.stderr)
        return 2
    print(f"select_tests: recorded the full run of {commit[:12]} in {stamp}")
    return 0


def failed_files(store: Optional[dict]) -> List[str]:
    """Test files with a test that did not pass in the recorded run, sorted (what `select` treats as failed)."""
    if store is None:
        return []
    return sorted({rec["file"] for rec in store["tests"].values() if rec.get("file") and rec.get("outcome") != "passed"})


def selection_before_run(root: Path, map_path: Path) -> Selection:
    """What the selector picks now for the working tree, without the stamp gate: the answer to compare a full run's failures with."""
    cfg = load_map(map_path)
    try:
        map_rel = map_path.resolve().relative_to(root).as_posix()
    except ValueError:
        map_rel = ""
    snap = None
    try:
        snap = Disk(root, cfg)
        return select(root, cfg, snap, load_store(root / cfg["store"]), map_rel)
    except (subprocess.CalledProcessError, OSError) as e:
        sel = Selection()
        sel.mode, sel.reason = "all", f"the files to analyse could not be read ({e})"
        return sel
    finally:
        if snap is not None:
            snap.close()


def selection_miss_report(before: Selection, failed: Sequence[str]) -> List[str]:
    """The lines that say which failing test files the selection `before` the run would not have chosen."""
    if not failed:
        return ["select_tests: selection check: the store records no failed test file (is the recorder on in the full-run command?), so no selection miss can be measured"]
    if before.mode == "all":
        return [f"select_tests: selection check: the selection before the run answered ALL ({before.reason}), so it would have run all {len(failed)} failing test file(s); no miss"]
    chosen = set(before.tests)
    missed = [f for f in failed if f not in chosen]
    if not missed:
        return [f"select_tests: selection check: all {len(failed)} failing test file(s) were in the selection ({len(chosen)} file(s)); no miss"]
    lines = [f"select_tests: SELECTION MISS {f}: failed in the full run, but the selection before it did not choose it" for f in missed]
    lines.append(f"select_tests: {len(missed)} of {len(failed)} failing test file(s) were missed by selection: a map or recorder defect "
                 "(run `--explain` and `check_test_map.py`, declare what the test reads), or a flaky test (run it alone)")
    return lines


def full_run(root: Path, stamp: Path, cmd: Sequence[str], map_path: Optional[Path] = None) -> int:
    """Run the whole-suite command and record the stamp only when it exits 0 with HEAD unchanged and the working tree clean.

    With a map, the selection is asked before the run and a failed run reports the failing test files it would have missed.
    """
    if not cmd:
        print("select_tests: --full-run needs a command after it, for example: --full-run -- python -m pytest", file=sys.stderr)
        return 2
    picked: Optional[Selection] = None
    if map_path is not None:
        try:
            picked = selection_before_run(root, map_path)
        except MapError as e:
            print(f"select_tests: {e}", file=sys.stderr)
            return 2
    try:
        before = tree_state(root)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"select_tests: cannot read the git state: {e}", file=sys.stderr)
        return 2
    try:
        rc = subprocess.run(list(cmd), cwd=str(root)).returncode
    except OSError as e:
        print(f"select_tests: cannot start the full-run command: {e}", file=sys.stderr)
        return 2
    if rc != 0:
        print(f"select_tests: the full run exited with {rc}: the stamp {stamp} is not refreshed", file=sys.stderr)
        if picked is not None and map_path is not None:
            try:
                failed = failed_files(load_store(root / load_map(map_path)["store"]))
            except MapError:
                failed = []
            for line in selection_miss_report(picked, failed):
                print(line, file=sys.stderr)
        return rc
    try:
        after = tree_state(root)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"select_tests: cannot read the git state after the run: {e}", file=sys.stderr)
        return 2
    if before != after or before[1]:
        print("select_tests: HEAD or the working tree changed (or was not clean) during the run, so the pass does not describe "
              "one commit: the stamp is not refreshed", file=sys.stderr)
        return 0
    commit = write_stamp(root, stamp, "HEAD")
    print(f"select_tests: recorded the full run of {commit[:12]} in {stamp}")
    return 0


# ------------------------------------------------------------------------------------------------ CLI
def quote_args(args: Sequence[str]) -> str:
    return subprocess.list2cmdline(list(args)) if os.name == "nt" else shlex.join(list(args))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="The text at the head of select_tests.py is the full reference.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--map", type=Path, help="map file (JSON), relative to --root or absolute")
    ap.add_argument("--root", type=Path, default=Path("."), help="repository folder (default: current folder)")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--staged", action="store_true", help="analyse the git index (pre-commit)")
    src.add_argument("--rev", metavar="REV", help="analyse the tree of this commit (pre-push: the pushed commit)")
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--pytest-args", action="store_true", help="print the arguments for pytest, space-joined")
    fmt.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--explain", action="store_true", help="write the reasons to stderr")
    ap.add_argument("--group", action="append", default=[], metavar="NAME", help="keep only tests of this map group; repeatable")
    ap.add_argument("--skip-group", action="append", default=[], metavar="NAME", help="drop tests of this map group; repeatable")
    ap.add_argument("--stamp", metavar="FILE", help="stamp gate: answer ALL when the last whole-suite pass recorded in FILE is missing or stale (`git:NAME` is shared by all worktrees)")
    ap.add_argument("--max-age-days", type=float, default=DEFAULT_MAX_DAYS, metavar="N", help=f"stamp gate: ALL when the last full pass is older than N days (default {DEFAULT_MAX_DAYS:g})")
    ap.add_argument("--max-commits", type=int, default=DEFAULT_MAX_COMMITS, metavar="N", help=f"stamp gate: ALL when more than N commits followed the last full pass (default {DEFAULT_MAX_COMMITS})")
    ap.add_argument("--record-full-run", type=int, metavar="EXIT_STATUS", help="record a whole-suite pass in --stamp when EXIT_STATUS is 0; a failed run leaves the stamp alone (exit 1)")
    ap.add_argument("--stamp-rev", metavar="REV", help="with --record-full-run: the commit that was tested (default HEAD, which needs clean tracked files)")
    ap.add_argument("--full-run", action="store_true", help="run the command after `--` as the whole-suite command and record --stamp when it exits 0 with HEAD and the tracked files unchanged; with --map, a failed run reports the failing test files the selection before it would not have chosen (selection misses)")
    ap.add_argument("--failed", action="store_true", help="print the test files whose recorded run failed, one per line (needs --map)")
    return ap


def render(sel: Selection, cfg: dict, as_json: bool, pytest_args: bool, elapsed: float) -> str:
    if as_json:
        return json.dumps(
            {"mode": sel.mode, "reason": sel.reason, "tests": sel.tests, "explain": sel.explain,
             "warnings": sel.warnings, "seconds": round(elapsed, 3)},
            indent=2, ensure_ascii=False,
        )
    if sel.mode == "all":
        return quote_args(cfg["all_args"]) if pytest_args else "ALL"
    if not sel.tests:
        return ""
    return quote_args(sel.tests) if pytest_args else "\n".join(sel.tests)


def _utf8(stream: object) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:  # the whole-suite command of --full-run follows the first `--`
        cut = argv.index("--")
        argv, command = argv[:cut], argv[cut + 1:]
    args = ap.parse_args(argv)
    _utf8(sys.stdout)
    _utf8(sys.stderr)
    started = time.perf_counter()
    root = args.root.resolve()
    if not root.is_dir():
        ap.error(f"--root {args.root} is not a folder")
    if not math.isfinite(args.max_age_days) or args.max_age_days < 0 or args.max_commits < 0:
        ap.error("--max-age-days and --max-commits must be finite and not negative")
    stamp: Optional[Path] = None
    if args.stamp is not None:
        try:
            stamp = resolve_stamp(root, args.stamp)
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"select_tests: cannot resolve --stamp {args.stamp}: {e}", file=sys.stderr)
            return 2
    if command and not args.full_run:
        ap.error("arguments after `--` belong to --full-run")
    if args.record_full_run is not None or args.full_run:
        if stamp is None:
            ap.error("--record-full-run and --full-run need --stamp FILE")
        if args.full_run:
            if args.failed:
                ap.error("--failed does not go with --full-run")
            return full_run(root, stamp, command, None if args.map is None else (args.map if args.map.is_absolute() else root / args.map))
        assert args.record_full_run is not None  # --full-run returned above
        return record_full_run(root, stamp, args.record_full_run, args.stamp_rev)
    if args.stamp_rev:
        ap.error("--stamp-rev goes with --record-full-run")
    if args.map is None:
        ap.error("--map is required")
    map_path = args.map if args.map.is_absolute() else root / args.map
    try:
        map_rel = map_path.resolve().relative_to(root).as_posix()
    except ValueError:
        map_rel = ""
    try:
        cfg = load_map(map_path)
        for g in args.group + args.skip_group:
            if g not in cfg["groups"]:
                raise MapError(f"unknown group '{g}'; the map defines: {', '.join(sorted(cfg['groups'])) or '(none)'}")
    except MapError as e:
        print(f"select_tests: {e}", file=sys.stderr)
        return 2
    if args.failed:
        failed = failed_files(load_store(root / cfg["store"]))
        if failed:
            print("\n".join(failed))
        return 0
    sel = Selection()
    snap = None
    try:
        snap = Tree(root, cfg, ":" if args.staged else args.rev) if (args.staged or args.rev) else Disk(root, cfg)
        sel = select(root, cfg, snap, load_store(root / cfg["store"]), map_rel)
        if sel.mode != "all":
            filter_groups(sel, cfg["groups"], args.group, args.skip_group)
    except (subprocess.CalledProcessError, OSError) as e:
        detail = (e.stderr or b"").decode("utf-8", "replace").strip() if isinstance(e, subprocess.CalledProcessError) else str(e)
        sel = Selection()
        sel.mode, sel.reason = "all", f"git could not read the tree to analyse ({detail or 'error'})"
    finally:
        if snap is not None:
            snap.close()
    if stamp is not None and sel.mode != "all":
        due = stamp_due(root, stamp, args.max_age_days, args.max_commits, args.rev or "HEAD")
        if due:
            outside = changed_since_stamp(root, stamp, ":" if args.staged else args.rev, cfg)
            if outside is None or outside:
                more = f"; first change outside docs_only: {outside[0]}" if outside else ""
                sel.mode, sel.reason, sel.tests, sel.explain = "all", due + more, [], {}
            else:
                sel.warnings.append(f"{due}; the change since then touches only docs_only files, so no full run is forced")
    elapsed = time.perf_counter() - started
    text = render(sel, cfg, args.json, args.pytest_args, elapsed)
    if text:
        print(text)
    if args.explain:
        print(f"select_tests: {sel.mode.upper()}: {sel.reason} ({elapsed:.2f}s)", file=sys.stderr)
        for t in sel.tests:
            print(f"  run      {t} <- {sel.explain[t]}", file=sys.stderr)
        for w in sel.warnings:
            print(f"  warning  {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
