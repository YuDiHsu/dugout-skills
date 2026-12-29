#!/usr/bin/env python3
"""pytest plugin that records what each test depends on, for select_tests.py (Python 3.9+; needs `coverage`).

Load it first and give it the map:   python -m pytest -p select_tests_recorder --select-map tests/test-map.json
(put the folder that holds this file on `pythonpath` in the pytest config, which needs pytest 8.4 or later: earlier
versions load `-p` plugins before it applies, so put the folder on PYTHONPATH instead; keep it next to select_tests.py).

For every test it records, at file level, in the test process and in every Python process the test starts:
  - the repository .py files with an executed line (coverage.py, one measurement per test);
  - the repository files the test imported (every import statement and importlib.import_module call, so a module
    loaded earlier and cached still counts), including the files those modules import;
  - the repository files it opened for reading (also one that does not exist: creating it selects the test) and the
    repository folders it listed (os.listdir, os.scandir, os.walk, glob, Path.glob) or copied as a whole
    (shutil.copytree, move, make_archive): a file added or removed there selects the test;
  - every program it started with its argument list (subprocess, os.system, os.exec*, os.spawn*, os.posix_spawn,
    pty.spawn): the repository files named in the arguments count as dependencies, and the map's `external_reads`
    and `untraced` rules say what else the program may read.
Collection work (importing the test module, parametrize reading a file) counts for every test of that module; the
setup of a session or module fixture counts for every test that uses it (also one requested with
request.getfixturevalue); work done between tests (conftest hooks at session start, collection and session end)
counts for every test. Every read, listing and program start is also attributed to the repository file whose code did
it, whenever it ran, and counts for every test that reaches that file: a result cached by a helper (lru_cache, a module
singleton) still belongs to the tests that only receive it. A conftest.py is not an origin.

Python processes started by a test are traced by a bootstrap: before each test the plugin puts a folder with a
`sitecustomize.py` first on PYTHONPATH (also into an explicit `env=` of subprocess.Popen) and sets the variables that
name the test and the work folder; the child starts coverage and the same audit hook and writes a fragment at exit.
A child that did not write one (killed, `os._exit`, `python -S -I`, an explicit env passed to os.spawnve), a fork
(multiprocessing with the fork start method) or a Python program the test started that left no start marker make the
test `incomplete`: it then depends on the whole repository (outside the map's docs_only) until it is rerun.
Do not replace the bootstrap by coverage's `patch = subprocess`: that configures one measurement with `parallel` data
and a `coverage combine` afterwards, without the per-test attribution, the audit events and the start marker per child
that selection needs. The bootstrap uses no shell and no `.pth` file, so it also works on Windows and under
pytest-xdist.

The store (map key `store`) is rewritten at the end of the run: tests that ran replace their entries, the others keep
theirs (one leaves only when its file was collected whole and the test is gone), a test whose process died is stored as
failed, and a run under another environment fingerprint (Python version, operating system, recorder version, the files
matched by the map's `always_all`, the map) starts a new store. The hash stored for a file is the one it had when the
run first touched it. Under pytest-xdist the workers write results and the controller writes the store.
`--select-record off` (or SELECT_TESTS_RECORD=off) turns recording off for a run; entries stay as they were, so the
tests that ran are selected again next time.

Not seen: a program other than Python that reads repository files without naming them (declare it in the map),
existence checks (os.stat, Path.exists), files read by native code (pyarrow, other C, C++ or Rust extensions), line
endings, network and database state, code in a JVM, container or remote host (`untraced` rules), a test that depends
on the clock, random numbers or the machine. Do not run it together with pytest-cov: both use coverage.py in the same
process.
"""

from __future__ import annotations

import atexit
import builtins
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

RECORDER_VERSION = 3
ENV_DIR = "SELECT_TESTS_REC_DIR"
ENV_KEY = "SELECT_TESTS_REC_KEY"
ENV_ROOT = "SELECT_TESTS_REC_ROOT"
ENV_RESULTS = "SELECT_TESTS_REC_RESULTS"
ENV_MAP = "SELECT_TESTS_MAP"  # the map file, for a caller that cannot write --select-map=PATH as one word
ENV_SPAWN = "SELECT_TESTS_REC_SPAWN"  # the id of the spawn that started a child: it tells which code the child's work belongs to
IGNORED = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", "site-packages", ".tox", ".nox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".select-tests",
}
PYTHONISH = re.compile(r"^(?:python[\d.]*|pythonw|py|pypy[\d.]*)$")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "cmd", "powershell", "pwsh"}
PY_IN_STRING = re.compile(r"(?i)(?:^|[\s;&|(\"'/\\])(?:python[\d.]*|pythonw|py)(?:\.exe)?(?=$|[\s;&|)\"'])")
MAGIC = re.compile(r"[*?\[]")
QUIET_WARNINGS = (
    "no-data-collected", "module-not-imported", "module-not-measured", "module-not-python", "already-imported",
    "include-ignored", "trace-changed", "dynamic-conflict", "couldnt-parse", "no-sources", "plugin-enabled", "sys-module",
)


PROCESS_TAG = f"{os.getpid()}-{os.urandom(4).hex()}"  # process ids are reused over a long run: a name made from one alone can repeat


def _program(argv0: str) -> str:
    base = os.path.basename(str(argv0).replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


# ------------------------------------------------------------------------------------------- events
class Events:
    """What happened in one scope: files read and written, folders listed, programs started, forks."""

    __slots__ = ("opens", "loads", "writes", "dirs", "trees", "absent", "spawns", "forks", "exec", "child_files", "markers")

    def __init__(self) -> None:
        self.opens: Set[str] = set()
        self.loads: Set[str] = set()  # Python source read by the import system (a loader), not by the code itself
        self.writes: Set[str] = set()
        self.dirs: Set[str] = set()  # folders listed
        self.trees: Set[str] = set()  # folders copied, moved or archived as a whole (every file below counts)
        self.absent: Set[str] = set()  # files an import looked for and did not find
        self.spawns: List[dict] = []  # each with a unique id, so two identical commands count twice
        self.forks = 0
        self.exec: Set[str] = set()  # files with an executed line
        self.child_files: Dict[str, str] = {}  # files traced in child processes, with the hash the child saw
        self.markers: Set[str] = set()  # child processes that started under this scope (one name each)

    def merge(self, other: "Events", writes: bool = True) -> None:
        self.opens |= other.opens
        self.loads |= other.loads
        if writes:
            self.writes |= other.writes
        self.dirs |= other.dirs
        self.trees |= other.trees
        self.absent |= other.absent
        have = {s["id"] for s in self.spawns}
        self.spawns.extend(s for s in other.spawns if s["id"] not in have)
        self.forks += other.forks
        self.exec |= other.exec
        self.child_files.update(other.child_files)
        self.markers |= other.markers

    def to_json(self) -> dict:
        return {
            "opens": sorted(self.opens), "loads": sorted(self.loads), "writes": sorted(self.writes), "dirs": sorted(self.dirs),
            "trees": sorted(self.trees), "absent": sorted(self.absent), "spawns": self.spawns, "forks": self.forks,
            "exec": sorted(self.exec), "child_files": self.child_files,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Events":
        ev = cls()
        ev.opens, ev.writes, ev.dirs = set(data.get("opens", ())), set(data.get("writes", ())), set(data.get("dirs", ()))
        ev.loads, ev.trees, ev.absent = set(data.get("loads", ())), set(data.get("trees", ())), set(data.get("absent", ()))
        ev.spawns, ev.forks = list(data.get("spawns", ())), int(data.get("forks", 0))
        ev.exec, ev.child_files = set(data.get("exec", ())), dict(data.get("child_files", {}))
        return ev


class Rec:
    """Process-wide recording state (one per Python process)."""

    root: Optional[str] = None  # absolute repository root
    root_n = ""  # normalised for comparison
    stack: List[Events] = []  # scopes that receive every event
    graph: Dict[str, Set[str]] = {}  # importing file -> files it imported
    file_events: Dict[str, Events] = {}  # repository file -> what its code did, whenever it ran (a cached result stays attributed)
    first: Dict[str, str] = {}  # repository file -> the hash it had when the run first touched it
    seen_imports: Set[tuple] = set()
    hooked = False
    boot_dir: Optional[str] = None
    in_test = False
    muted = 0  # while above zero the recorder's own work is not recorded
    idle: Optional["Events"] = None  # the between-tests scope, once the session runs
    spawn_n = 0
    next_spawn: Optional[str] = None  # the id subprocess.Popen gave the child it is about to start
    controller_env: Optional[Dict[str, str]] = None  # an xdist controller sets no environment of its own; its repository code's children get this one
    written: Set[str] = set()  # repository files a test of this run wrote (in this process or a child)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


_HASHES: Dict[str, tuple] = {}


def hash_file(rel: str) -> Optional[str]:
    """Content hash of a repository file, cached by size and time stamp; None when it does not exist. Not recorded."""
    path = os.path.join(Rec.root or "", *rel.split("/"))
    Rec.muted += 1
    try:
        try:
            st = os.stat(path)
        except OSError:
            return None
        sig = (st.st_size, st.st_mtime_ns)
        cached = _HASHES.get(rel)
        if cached and cached[0] == sig:
            return cached[1]
        try:
            with open(path, "rb") as fh:
                digest = _hash(fh.read())
        except OSError:
            return None
        _HASHES[rel] = (sig, digest)
        return digest
    finally:
        Rec.muted -= 1


def note_first(rel: str) -> None:
    """Remember the content a file had when the run first touched it: a file rewritten during the run is selected afterwards."""
    if rel not in Rec.first:
        h = hash_file(rel)
        if h is not None:
            Rec.first[rel] = h


def rel_of(p: object) -> Optional[str]:
    """Repository-relative path (forward slashes, '' for the root) or None when outside it or in an ignored folder."""
    if p is None or isinstance(p, int) or Rec.root is None:
        return None
    try:
        s = os.fsdecode(p)  # type: ignore[arg-type]
    except Exception:
        return None
    if not s:
        return None
    a = os.path.abspath(s)
    r = _under(a)
    if r is None:
        try:
            r = _under(os.path.realpath(a))
        except OSError:
            r = None
    return r


def _under(a: str) -> Optional[str]:
    root = Rec.root or ""
    n = os.path.normcase(a)
    if not n.startswith(Rec.root_n) or (len(n) > len(Rec.root_n) and n[len(Rec.root_n)] not in (os.sep, "/")):
        return None
    rel = a[len(root):].replace(os.sep, "/").strip("/")
    if rel and IGNORED.intersection(rel.split("/")):
        return None
    return rel


_ORIGIN: Dict[str, Optional[str]] = {}


def _origins() -> List[str]:
    """Every repository .py file with a frame on the call stack, innermost first: each of them did the work, directly or by calling."""
    out: List[str] = []
    try:
        f = sys._getframe(1)
    except ValueError:
        return out
    while f is not None:
        name = f.f_code.co_filename
        if name in _ORIGIN:
            rel = _ORIGIN[name]
        else:
            rel = rel_of(name) if name.endswith(".py") and not name.startswith("<") else None
            # the recorder's own code; and conftest.py, whose fixtures already count for the tests that use them (every test
            # below a conftest reaches it, so attributing its reads to the file would make each of them depend on all of them)
            if rel is not None and rel.rsplit("/", 1)[-1] in ("select_tests_recorder.py", "_st_rec_boot.py", "conftest.py"):
                rel = None
            _ORIGIN[name] = rel
        if rel is not None and rel not in out:
            out.append(rel)
        f = f.f_back
    return out


_REPO_FILE: Dict[str, bool] = {}


def _in_repo_code() -> bool:
    """True when repository code (a test, a conftest, a helper) is on the call stack, not only the test runner or a plugin."""
    try:
        f = sys._getframe(1)
    except ValueError:
        return False
    while f is not None:
        name = f.f_code.co_filename
        ok = _REPO_FILE.get(name)
        if ok is None:
            rel = rel_of(name) if name.endswith(".py") and not name.startswith("<") else None
            ok = rel is not None and rel.rsplit("/", 1)[-1] not in ("select_tests_recorder.py", "_st_rec_boot.py")
            _REPO_FILE[name] = ok
        if ok:
            return True
        f = f.f_back
    return False


def _scopes() -> List[Events]:
    """The scopes that receive an event: all of them, except that the between-tests scope only takes what repository code did
    (the runner and its plugins start programs and list folders of their own between tests)."""
    if Rec.idle is not None and Rec.idle in Rec.stack and not _in_repo_code():
        return [ev for ev in Rec.stack if ev is not Rec.idle]
    return Rec.stack


def _record(add, any_caller: bool = False, to_files: bool = True) -> None:
    """Apply `add(events)` to every open scope and to the events of each repository file on the call stack.

    A read of a repository file counts whoever made it (`any_caller`): a plugin outside the repository that reads a file between
    tests changes what the tests do. Listings and programs started by the runner and its plugins do not (they have their own).
    """
    for ev in (Rec.stack if any_caller else _scopes()):
        add(ev)
    if to_files:  # a write is the writing test's own: it must never take a read away from another test that reaches the same code
        for origin in _origins():
            add(Rec.file_events.setdefault(origin, Events()))


# ----------------------------------------------------------------------------------------- audit hook
_STDLIB = os.path.dirname(os.__file__)
INFRA = {"_pytest", "coverage", "pluggy", "xdist", "execnet"}  # test runner and recorder code: its listings are not the test's


def _caller_is_machinery() -> bool:
    """A listing made by the import system or by pytest itself (not by the test) is not the test's dependency."""
    try:
        f = sys._getframe(3)  # the code that called os.listdir or os.scandir (frames 0-2 are this hook)
    except ValueError:
        return False
    while f is not None:
        name = f.f_code.co_filename
        if name.startswith("<frozen"):
            if "importlib" in name:
                return True
            f = f.f_back
            continue
        parts = name.replace("\\", "/").split("/")
        if (INFRA.intersection(parts) and rel_of(name) is None) or parts[-1] in ("select_tests_recorder.py", "_st_rec_boot.py", "select_tests.py"):
            return True
        if name.startswith(_STDLIB) and "site-packages" not in parts:
            f = f.f_back  # a stdlib helper (pathlib, glob, os, fnmatch): look at who called it
            continue
        return False
    return False


def _on_open(a: tuple) -> None:
    path, mode = a[0], a[1] if len(a) > 1 else None
    flags = a[2] if len(a) > 2 else None
    rel = rel_of(path)
    if not rel or rel.endswith(".pyc"):
        return
    write = False
    if isinstance(mode, str):
        write = any(c in mode for c in "wax+")
    elif isinstance(flags, int):
        write = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
    loader = False
    if not write and rel.endswith(".py"):
        try:
            loader = sys._getframe(2).f_code.co_filename.startswith("<frozen importlib")
        except ValueError:
            pass
    if not write:
        note_first(rel)
    if loader:
        for ev in Rec.stack:
            ev.loads.add(rel)
    elif write:
        Rec.written.add(rel)
        _record(lambda ev: ev.writes.add(rel), True, False)
    else:
        _record(lambda ev: ev.opens.add(rel), True)


def _on_list(a: tuple) -> None:
    if _caller_is_machinery():
        return
    rel = rel_of(a[0] if a and a[0] is not None else ".")
    if rel is None:
        return
    _record(lambda ev: ev.dirs.add(rel))


def _on_glob(a: tuple) -> None:
    if _caller_is_machinery():
        return
    pattern = a[0]
    try:
        pattern = os.fsdecode(pattern)
    except Exception:
        return
    base = a[2] if len(a) > 2 and a[2] else "."
    if not MAGIC.search(pattern):
        return
    rel = rel_of(glob_folder(pattern, os.fsdecode(base)))
    if rel is not None:
        _record(lambda ev: ev.dirs.add(rel))


def glob_folder(pattern: str, base: str = ".") -> str:
    """The folder a glob pattern lists first: the part before its first wildcard. An absolute pattern names that folder
    itself (joining it to the base made `./repo/tests` of `/repo/tests/*.py`, and `C:repo` of `C:/repo/*.py`)."""
    norm = pattern.replace("\\", "/")
    keep = []
    for part in norm.split("/"):
        if MAGIC.search(part):
            break
        keep.append(part)
    prefix = "/".join(keep)
    if norm.startswith("/") or re.match(r"^[A-Za-z]:/", norm):
        return prefix if prefix and not prefix.endswith(":") else prefix + "/"  # the root or the drive itself
    return os.path.join(base, prefix) if prefix else (base or ".")


def _on_path_glob(a: tuple) -> None:
    if _caller_is_machinery():
        return
    rel = rel_of(a[0])
    if rel is not None:
        _record(lambda ev: ev.dirs.add(rel))


def _on_tree(a: tuple) -> None:
    """shutil.copytree, move and make_archive read a whole folder (or one file): every file below it counts."""
    src = a[0] if a and a[0] is not None else None
    if src is None:
        return
    rel = rel_of(src)
    if rel is None:
        return
    if os.path.isdir(os.fsdecode(src)):
        _record(lambda ev: ev.trees.add(rel))
    else:
        note_first(rel)
        _record(lambda ev: ev.opens.add(rel), True)


def _on_archive(a: tuple) -> None:  # shutil.make_archive(base_name, format, root_dir, base_dir)
    root_dir = a[2] if len(a) > 2 and a[2] else "."
    _on_tree((root_dir,))


def _on_unpack(a: tuple) -> None:  # shutil.unpack_archive(filename, extract_dir, format)
    rel = rel_of(a[0]) if a else None
    if rel:
        note_first(rel)
        _record(lambda ev: ev.opens.add(rel), True)


def _spawn(argv: List[str], cwd: Optional[str], internal: bool = False) -> None:
    try:
        folder = os.path.abspath(os.fsdecode(cwd)) if cwd else os.getcwd()
    except Exception:
        folder = ""
    rid = None if internal else Rec.next_spawn
    Rec.next_spawn = None
    if rid is None:
        Rec.spawn_n += 1
        rid = f"{PROCESS_TAG}:{Rec.spawn_n}"
    rec = {"id": rid, "argv": argv, "cwd": folder}
    if internal:
        rec["internal"] = True
    origins = _origins()
    if origins:
        rec["origins"] = origins
    for ev in _scopes():
        ev.spawns.append(rec)
    for origin in origins:
        Rec.file_events.setdefault(origin, Events()).spawns.append(rec)


def _strs(items: object) -> List[str]:
    out: List[str] = []
    try:
        for x in items:  # type: ignore[union-attr]
            try:
                out.append(os.fsdecode(x))
            except Exception:
                out.append(str(x))
    except TypeError:
        out = [str(items)]
    return out


def win_split(cmdline: str) -> List[str]:
    """Split a Windows command line into arguments with the rules of CommandLineToArgvW (what the C runtime does)."""
    args: List[str] = []
    cur: List[str] = []
    quoted = has = False
    i, n = 0, len(cmdline)
    while i < n:
        c = cmdline[i]
        if c == "\\":
            j = i
            while j < n and cmdline[j] == "\\":
                j += 1
            slashes = j - i
            has = True
            if j < n and cmdline[j] == '"':
                cur.append("\\" * (slashes // 2))
                if slashes % 2:
                    cur.append('"')
                    i = j + 1
                else:
                    i = j
            else:
                cur.append("\\" * slashes)
                i = j
            continue
        if c == '"':
            has = True
            if quoted and i + 1 < n and cmdline[i + 1] == '"':
                cur.append('"')
                i += 2
                continue
            quoted = not quoted
            i += 1
            continue
        if c in " \t" and not quoted:
            if has:
                args.append("".join(cur))
                cur, has = [], False
            i += 1
            continue
        cur.append(c)
        has = True
        i += 1
    if has:
        args.append("".join(cur))
    return args


def _on_popen(a: tuple) -> None:
    executable, args, cwd = a[0], a[1], a[2] if len(a) > 2 else None
    if isinstance(args, (str, bytes, os.PathLike)):
        text = os.fsdecode(args)
        argv = win_split(text) if os.name == "nt" else [text]  # on Windows Popen has joined the list into one command line
    else:
        argv = _strs(args or [])
    if not argv and executable:
        argv = [os.fsdecode(executable)]
    if argv:
        _spawn(argv, cwd)


def _on_system(a: tuple) -> None:
    _spawn([os.fsdecode(a[0])], None)


def _on_exec(a: tuple) -> None:
    _spawn(_strs(a[1]) or [os.fsdecode(a[0])], None)


def _on_posix_spawn(a: tuple) -> None:
    # where the C library allows it (Linux, glibc 2.34+, Python 3.13+; always with close_fds=False), Popen starts its child with
    # os.posix_spawn: the same process raises two events, and the Popen one carries the id the child is attributed to
    _spawn(_strs(a[1]) or [os.fsdecode(a[0])], None, internal=bool(getattr(_in_popen, "depth", 0)))


def _on_spawn(a: tuple) -> None:
    _spawn(_strs(a[2]) or [os.fsdecode(a[1])], None)


def _on_startfile(a: tuple) -> None:
    _spawn([os.fsdecode(a[0])], None)


def _on_pty(a: tuple) -> None:
    _spawn(_strs(a[0]), None)


def _on_winproc(a: tuple) -> None:
    _spawn(win_split(a[1]) if a[1] else [str(a[0])], a[2] if len(a) > 2 else None, internal=True)


def _on_fork(a: tuple) -> None:
    def add(ev: Events) -> None:
        ev.forks += 1

    _record(add)


def _on_sqlite(a: tuple) -> None:
    name = os.fsdecode(a[0]) if isinstance(a[0], (str, bytes, os.PathLike)) else ""
    if not name or name == ":memory:" or name.startswith("file:"):  # an in-memory or URI database (coverage's own) is no file
        return
    rel = rel_of(a[0])
    if rel:
        note_first(rel)
        _record(lambda ev: ev.opens.add(rel), True)


HANDLERS = {
    "open": _on_open, "os.listdir": _on_list, "os.scandir": _on_list, "os.walk": _on_list, "os.fwalk": _on_list,
    "glob.glob": _on_glob, "glob.glob/2": _on_glob, "pathlib.Path.glob": _on_path_glob, "pathlib.Path.rglob": _on_path_glob,
    "subprocess.Popen": _on_popen, "os.system": _on_system, "os.exec": _on_exec, "os.posix_spawn": _on_posix_spawn,
    "os.spawn": _on_spawn, "os.startfile": _on_startfile, "os.startfile/2": _on_startfile, "pty.spawn": _on_pty,
    "_winapi.CreateProcess": _on_winproc, "os.fork": _on_fork, "os.forkpty": _on_fork,
    "sqlite3.connect": _on_sqlite, "cpython.run_file": _on_sqlite,
    "shutil.copytree": _on_tree, "shutil.copyfile": _on_tree, "shutil.move": _on_tree, "shutil.make_archive": _on_archive,
    "shutil.unpack_archive": _on_unpack,
}


def _audit(event: str, args: tuple) -> None:
    if not Rec.stack or Rec.muted:
        return
    handler = HANDLERS.get(event)
    if handler is None:
        return
    try:
        handler(args)
    except Exception:
        pass


# ---------------------------------------------------------------------------------------------- imports
_orig_import = builtins.__import__
_orig_import_module = importlib.import_module


def _prefixes(name: str) -> List[str]:
    parts = name.split(".")
    return [".".join(parts[: i + 1]) for i in range(len(parts))]


def _traced(call, importer_file: object, absname: Optional[str], fromlist: Iterable[str]):
    """Run an import; record the edge importer -> imported files and the files a failed import looked for."""
    names: List[str] = []
    if absname:
        names = _prefixes(absname) + [absname + "." + f for f in fromlist if isinstance(f, str) and f != "*"]
    try:
        result = call()
    except ImportError as exc:
        _missing_import(getattr(exc, "name", None) or absname)
        raise
    if absname and fromlist:  # `from app import local_settings`: `app` imports, the name is no attribute and no submodule (a file added later)
        members = getattr(result, "__dict__", {})
        for n in fromlist:
            if isinstance(n, str) and n != "*" and n not in members and f"{absname}.{n}" not in sys.modules:
                _missing_import(f"{absname}.{n}")
    try:
        imported: List[str] = []
        for n in names:
            m = sys.modules.get(n)
            f = getattr(m, "__file__", None) if m is not None else None
            if f and f.endswith(".py"):
                r = rel_of(f)
                if r:
                    imported.append(r)
                    note_first(r)
        importer = rel_of(importer_file) if isinstance(importer_file, str) and importer_file.endswith(".py") else None
        if importer:
            key = (importer, absname, tuple(fromlist) if fromlist else ())
            if key not in Rec.seen_imports:
                Rec.seen_imports.add(key)
                edges = Rec.graph.setdefault(importer, set())
                edges.update(r for r in imported if r != importer)
    except Exception:
        pass
    return result


def _missing_import(name: Optional[str]) -> None:
    """A module that was not found: the files it would have been loaded from, if one is added later, select the test."""
    if not name:
        return
    rels = name.replace(".", "/")
    found: Set[str] = set()
    parent = sys.modules.get(name.rpartition(".")[0]) if "." in name else None
    leaf = name.rpartition(".")[2]
    for entry in (list(getattr(parent, "__path__", ())) if parent is not None else []):  # the folders of the package it would join
        for cand in (f"{leaf}.py", f"{leaf}/__init__.py"):
            path = os.path.join(str(entry), *cand.split("/"))
            r = rel_of(path)
            if r and not os.path.exists(path):
                found.add(r)
    for entry in list(sys.path):
        base = os.getcwd() if entry == "" else entry
        for cand in (f"{rels}.py", f"{rels}/__init__.py"):
            path = os.path.join(base, *cand.split("/"))
            r = rel_of(path)
            if r and not os.path.exists(path):
                found.add(r)
    if found:
        _record(lambda ev: ev.absent.update(found))


def _import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002 - mirrors builtins.__import__
    if Rec.root is None or not Rec.stack:
        return _orig_import(name, globals, locals, fromlist, level)
    absname = name
    if level:
        try:
            pkg = (globals or {}).get("__package__") or (globals or {}).get("__name__", "").rpartition(".")[0]
            base = pkg.rsplit(".", level - 1)[0] if level > 1 else pkg
            absname = f"{base}.{name}" if name else base
        except Exception:
            absname = None
    file = (globals or {}).get("__file__") if globals is not None else None
    return _traced(lambda: _orig_import(name, globals, locals, fromlist, level), file, absname, fromlist or ())


def _import_module(name, package=None):
    if Rec.root is None or not Rec.stack:
        return _orig_import_module(name, package)
    absname: Optional[str] = name
    if name.startswith("."):
        try:
            absname = importlib.util.resolve_name(name, package)  # type: ignore[attr-defined]
        except Exception:
            absname = None
    try:
        file = sys._getframe(1).f_globals.get("__file__")
    except ValueError:
        file = None
    return _traced(lambda: _orig_import_module(name, package), file, absname, ())


_orig_copy2 = shutil.copy2


def _copy2(src, dst, *, follow_symlinks=True):  # type: ignore[no-untyped-def]
    """shutil.copy2 may copy with the operating system's call (no open event): record the source here."""
    if Rec.stack and not Rec.muted:
        try:
            rel = rel_of(src)
            if rel:
                note_first(rel)
                _record(lambda ev: ev.opens.add(rel), True)
        except Exception:
            pass
    return _orig_copy2(src, dst, follow_symlinks=follow_symlinks)


_orig_popen_init = subprocess.Popen.__init__
_in_popen = threading.local()  # how many Popen constructors run in this thread


def _popen_init(self, args, *a: Any, **kw: Any):  # type: ignore[no-untyped-def]
    """Carry the recorder's variables into the child's environment, so its Python is traced and its work is attributed to this spawn."""
    if Rec.boot_dir and Rec.stack and not Rec.muted:
        Rec.spawn_n += 1
        rid = f"{PROCESS_TAG}:{Rec.spawn_n}"
        Rec.next_spawn = rid
        extra = {k: os.environ[k] for k in (ENV_DIR, ENV_KEY, ENV_ROOT) if k in os.environ}
        if not extra and Rec.controller_env is not None and _in_repo_code():  # xdist controller: not the workers execnet starts
            extra = dict(Rec.controller_env)
        traced = bool(extra)
        extra[ENV_SPAWN] = rid
        env = kw.get("env")
        if len(a) > 9 and a[9] is not None:
            env = a[9]
        merged = dict(os.environ if env is None else env)
        merged.update(extra)
        if env is not None or traced:
            pp = merged.get("PYTHONPATH", "")
            if traced and Rec.boot_dir not in pp.split(os.pathsep):
                merged["PYTHONPATH"] = Rec.boot_dir + (os.pathsep + pp if pp else "")
        if len(a) > 9 and a[9] is not None:
            a = a[:9] + (merged,) + a[10:]
        else:
            kw["env"] = merged
    _in_popen.depth = getattr(_in_popen, "depth", 0) + 1
    try:
        return _orig_popen_init(self, args, *a, **kw)
    finally:
        _in_popen.depth -= 1


def install(root: str) -> None:
    """Install the audit hook and the import wrappers for the repository at `root` (once per process)."""
    Rec.root = os.path.abspath(root)
    Rec.root_n = os.path.normcase(Rec.root)
    if not Rec.hooked:
        Rec.hooked = True
        sys.addaudithook(_audit)
        builtins.__import__ = _import
        importlib.import_module = _import_module
        shutil.copy2 = _copy2  # type: ignore[assignment]
        subprocess.Popen.__init__ = _popen_init  # type: ignore[assignment,method-assign]


def repo_modules() -> Set[str]:
    """Repository .py files loaded in this process."""
    out: Set[str] = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if isinstance(f, str) and f.endswith(".py"):
            r = rel_of(f)
            if r:
                out.add(r)
    return out


def make_coverage():
    """A coverage.py measurement of the repository files, in memory; None when coverage is not installed."""
    try:
        import coverage  # noqa: PLC0415
    except ImportError:
        return None
    omit = [f"*{os.sep}{d}{os.sep}*" for d in sorted(IGNORED)]
    cov = coverage.Coverage(data_file=None, config_file=False, include=[os.path.join(Rec.root or "", "*")], omit=omit)
    try:  # a process that runs no repository code is normal here; coverage's warnings must not reach the test's stderr
        cov.set_option("run:disable_warnings", list(QUIET_WARNINGS))
    except Exception:
        pass
    return cov


def harvest(cov, restart: bool = True) -> Set[str]:
    """Stop the measurement, return the repository files with an executed line, clear it and (by default) start again."""
    out: Set[str] = set()
    if cov is None:
        return out
    try:
        cov.stop()
        data = cov.get_data()
        for f in data.measured_files():
            if data.lines(f):
                r = rel_of(f)
                if r:
                    out.add(r)
                    note_first(r)
        cov.erase()
    finally:
        if restart:
            cov.start()
    return out


# --------------------------------------------------------------------------------- child bootstrap
BOOT_SITECUSTOMIZE = '''\
# Written by select_tests_recorder.py: traces a Python process started by a test, then loads the next sitecustomize.
import os as _os, sys as _sys
try:
    import _st_rec_boot as _b
    _b.child_start()
except Exception:
    pass
try:
    import importlib.machinery as _m
    _here = _os.path.normcase(_os.path.abspath(_os.path.dirname(__file__)))
    for _p in _sys.path:
        if _os.path.normcase(_os.path.abspath(_p or ".")) == _here:
            continue
        _spec = _m.PathFinder.find_spec("sitecustomize", [_p])
        if _spec is not None and _spec.loader is not None:
            _mod = type(_sys)("sitecustomize_next")
            _mod.__file__ = _spec.origin
            exec(compile(_spec.loader.get_data(_spec.origin), _spec.origin, "exec"), _mod.__dict__)
            break
except Exception:
    pass
'''

_child: Dict[str, object] = {}


def child_start() -> None:
    """Called by the bootstrap's sitecustomize in a process started by a test."""
    work, key, root = os.environ.get(ENV_DIR), os.environ.get(ENV_KEY), os.environ.get(ENV_ROOT)
    if not work or not key or not root or _child:
        return
    folder = os.path.join(work, key)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return
    install(root)
    ident = f"{PROCESS_TAG}-{threading.get_ident()}"
    parent = os.environ.get(ENV_SPAWN, "")
    try:
        with open(os.path.join(folder, ident + ".start"), "w", encoding="utf-8") as fh:
            fh.write(parent)
    except OSError:
        return
    events = Events()
    Rec.stack.append(events)
    cov = make_coverage()
    if cov is not None:
        cov.start()
    _child.update(folder=folder, ident=ident, events=events, cov=cov, parent=parent)
    atexit.register(_child_finish)


def _child_finish() -> None:
    events: Events = _child["events"]  # type: ignore[assignment]
    cov = _child["cov"]
    try:
        files = harvest(cov, restart=False) if cov is not None else set()
        events.exec |= files
        files |= repo_modules() | {r for r in events.opens if r.endswith(".py")}
        children = {}
        for r in files - events.writes:
            h = hash_file(r)
            if h is not None:
                children[r] = h
        events.child_files = children
        Rec.stack.remove(events)
        data = events.to_json()
        data["coverage"] = cov is not None
        data["parent"] = _child["parent"]
        path = os.path.join(str(_child["folder"]), str(_child["ident"]) + ".json")
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(path + ".tmp", path)
    except Exception:
        pass


def read_fragments_by_parent(folder: str) -> Dict[str, Events]:
    """What the child processes of one scope wrote into `folder`, by the id of the spawn that started each ('' when unknown)."""
    parts: Dict[str, Events] = {}
    Rec.muted += 1
    try:
        try:
            names = os.listdir(folder)
        except OSError:
            return parts
        for n in names:
            if n.endswith(".start"):
                try:
                    with open(os.path.join(folder, n), encoding="utf-8") as fh:
                        parent = fh.read().strip()
                except OSError:
                    parent = ""
                part = parts.setdefault(parent, Events())
                part.markers.add(n)
                if n[:-6] + ".json" not in names:
                    part.forks += 1  # a child that never wrote its fragment: treat like a fork (incomplete)
            elif n.endswith(".json"):
                try:
                    with open(os.path.join(folder, n), encoding="utf-8") as fh:
                        data = json.load(fh)
                    parts.setdefault(str(data.get("parent", "")), Events()).merge(Events.from_json(data))
                except (OSError, ValueError, AttributeError):
                    pass
    finally:
        Rec.muted -= 1
    return parts


def read_fragments(folder: str) -> Events:
    """Merge the fragments the child processes of one scope wrote into `folder`."""
    total = Events()
    for part in read_fragments_by_parent(folder).values():
        total.merge(part)
    return total


# ------------------------------------------------------------------------------------ spawn analysis
def expects_python(argv: List[str]) -> int:
    """How many Python processes this command line is expected to start (each should leave a start marker)."""
    if not argv:
        return 0
    first = argv[0]
    tokens = first.split() if (len(argv) == 1 and " " in first.strip()) else [first]
    base = _program(tokens[0].strip("\"'"))
    if PYTHONISH.match(base):
        return 1
    if base in SHELLS or len(argv) == 1:
        return 1 if PY_IN_STRING.search(" ".join(argv)) else 0
    return 1 if any(PYTHONISH.match(_program(t)) for t in argv[1:3]) else 0


WINDOWS_SHELLS = {"cmd", "powershell", "pwsh"}
POWERSHELLS = {"powershell", "pwsh"}
PS_WORD = re.compile(r'"([^"]*)"|\'([^\']*)\'|([^\s;|&(){},=`<>]+)')  # a quoted string or a bare word of a PowerShell script


def ps_words(script: str, nested: bool = True) -> List[str]:
    """The words of a PowerShell script that may name a file: bare words and quoted strings (and the words inside a
    quoted string that holds several, as in "& './build.ps1' -Out dist")."""
    out: List[str] = []
    for m in PS_WORD.finditer(script):
        word = next(g for g in m.groups() if g is not None)
        if word:
            out.append(word)
            if nested and m.group(3) is None and re.search(r"\s", word):
                out.extend(ps_words(word, nested=False))
    return out


def shell_parts(text: str, posix: bool) -> List[str]:
    """The commands of a shell line: it is cut at && || ; | & and newlines that stand outside quotes. Single quotes are
    quotes for a POSIX shell only; `\\"` inside double quotes, and for a POSIX shell a backslash outside quotes, hide the
    next character; the `&` of a redirection (`2>&1`, `&>`) cuts nothing."""
    parts: List[str] = []
    cur: List[str] = []
    quote = ""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if quote:
            if c == "\\" and quote == '"' and text[i + 1:i + 2] == '"':
                cur.append(text[i:i + 2])
                i += 2
                continue
            if c == quote:
                quote = ""
            cur.append(c)
        elif c == '"' or (c == "'" and posix):
            quote = c
            cur.append(c)
        elif c == "\\" and posix and i + 1 < n:
            cur.append(text[i:i + 2])
            i += 2
            continue
        elif text.startswith(("&&", "||"), i):
            parts.append("".join(cur))
            cur = []
            i += 2
            continue
        elif c == "&" and (text[i - 1:i] == ">" or text[i + 1:i + 2] == ">"):
            cur.append(c)
        elif c in ";|&\n":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return [x.strip() for x in parts if x.strip()]


def _is_command_switch(word: str) -> bool:
    return word.lower() in ("-c", "/c", "/k", "-command") or bool(re.match(r"^-[a-z]*c$", word))


def split_commands(argv: List[str]) -> List[List[str]]:
    """The commands a spawn runs: a shell `-c` string is split on && || ; | & and newlines outside quotes, anything else
    is one command. A command of that line that is itself a shell with a script (`bash -c '...'`, `env X=1 sh -c '...'`)
    is split in turn.

    The arguments that follow a POSIX shell's `-c` string are the script's own arguments: they come back as one more
    command that starts with the shell, so the files they name count. For `cmd /c` everything after the switch is the
    command line.

    A PowerShell `-Command` script is one command, the program `pwsh` (or `powershell`), followed by the words of the
    script so that the files it names count. In a line of another shell only the command that starts PowerShell is
    taken that way: what stands before and after it (`pwsh -Command "..." && git --version`) are commands of their own. Its statements are not commands: `$ErrorActionPreference = 'Stop'`,
    `ForEach-Object`, `if` and `exit` are the language, and what the script may read is declared for `pwsh` in the map.
    """
    import shlex  # noqa: PLC0415

    if not argv:
        return []
    if len(argv) > 1:
        base = _program(argv[0])  # the program as given: its path may hold a space (C:/Program Files/PowerShell/7/pwsh.exe)
    else:
        base = _program(argv[0].split()[0].strip("\"'")) if argv[0].split() else ""
    text: Optional[str] = None
    extra: List[str] = []
    if len(argv) == 1 and " " in argv[0].strip():
        text = argv[0]
    elif base in SHELLS:
        for i, a in enumerate(argv[1:], start=1):
            if _is_command_switch(a):
                if base in POWERSHELLS:
                    return [[argv[0]] + [w.replace("\\", "/") for w in ps_words(" ".join(argv[i + 1:]))]]
                if base in WINDOWS_SHELLS:
                    text = " ".join(argv[i + 1:])
                else:
                    text = argv[i + 1] if i + 1 < len(argv) else ""
                    extra = argv[i + 2:]
                break
        if text is None:
            return [argv]
    if text is None:
        return [argv]
    out: List[List[str]] = []
    windows = os.name == "nt" or base in WINDOWS_SHELLS
    posix_line = base not in WINDOWS_SHELLS if len(argv) > 1 else os.name != "nt"  # one string goes to the default shell
    for part in shell_parts(text, posix_line):
        try:
            toks = shlex.split(part) if posix_line else win_split(part)  # by the rules of the shell that reads the line
        except ValueError:
            toks = part.split()
        nested = next((k for k, t in enumerate(toks) if _program(t) in SHELLS and any(_is_command_switch(x) for x in toks[k + 1:])), None)
        if nested is not None:  # a shell with a script of its own: `pwsh -Command "..."`, `bash -c '...'`, `env X=1 sh -c '...'`
            if nested > 0:
                out.append(toks[:nested])
            elif _program(toks[0]) not in POWERSHELLS:
                out.append([toks[0]])
            out.extend(split_commands(toks[nested:]))
            continue
        try:
            words = shlex.split(part, posix=not windows)
        except ValueError:
            words = part.split()
        if words:
            if base in WINDOWS_SHELLS:
                words = [w.replace("\\", "/") for w in words]  # a Windows path names the same file wherever the check runs
            out.append(words)
    if extra:
        out.append([argv[0]] + extra)
    return out or [argv]


def spawn_facts(spawns: List[dict]) -> dict:
    """Programs started (not Python), repository files named in their arguments, folders they were given, python count."""
    programs: Set[str] = set()
    files: Set[str] = set()
    folders: Set[str] = set()
    expected = 0
    use = [s for s in spawns if not s.get("internal")] or spawns
    for s in use:
        argv = s["argv"]
        expected += expects_python(argv)
        for cmd in split_commands(argv):
            name = _program(cmd[0])
            if not PYTHONISH.match(name):
                programs.add(name)
            for tok in cmd:
                for cand in (tok, tok.split("=", 1)[-1]):
                    cand = cand.strip("\"'")
                    if not cand or cand.startswith("-") and not os.path.sep in cand:
                        continue
                    path = cand if os.path.isabs(cand) else os.path.join(s.get("cwd") or Rec.root or "", cand)
                    rel = rel_of(path)
                    if rel is None:
                        continue
                    if os.path.isfile(path):
                        files.add(rel)
                    elif os.path.isdir(path):
                        folders.add(rel)
    return {"programs": programs, "files": files, "folders": folders, "expected": expected}


# --------------------------------------------------------------------------------------- the plugin
def _key(prefix: str, text: str) -> str:
    return prefix + hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]


def _closure(roots: Iterable[str]) -> Set[str]:
    seen: Set[str] = set()
    todo = list(roots)
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        todo.extend(Rec.graph.get(f, ()))
    return seen


try:
    import pytest as _pytest_module

    _hookimpl = _pytest_module.hookimpl
except ImportError:  # the child bootstrap imports this file without pytest
    _hookimpl = None


def pytest_addoption(parser):  # type: ignore[no-untyped-def]
    group = parser.getgroup("select-tests")
    group.addoption(
        "--select-map", default=None,
        help="the map file of select_tests.py, relative to the root. Write an absolute path as one word (--select-map=PATH) or "
        "set SELECT_TESTS_MAP: pytest takes a separate existing path for a test path when it chooses its rootdir",
    )
    group.addoption("--select-root", default=None, help="repository root the map's paths start at (default: the pytest rootdir)")
    group.addoption("--select-record", default=None, choices=("on", "off"), help="record dependencies (default on)")


if _hookimpl is not None:

    @_hookimpl(tryfirst=True)
    def pytest_load_initial_conftests(early_config, parser, args):  # type: ignore[no-untyped-def]
        """Start recording before the conftest files are imported, so their work counts for every test."""
        ns = getattr(early_config, "known_args_namespace", None)

        def opt(name):  # type: ignore[no-untyped-def]
            return getattr(ns, name, None)

        if (opt("select_record") or os.environ.get("SELECT_TESTS_RECORD", "on")) == "off":
            return
        map_option = opt("select_map") or os.environ.get(ENV_MAP)
        early_config.pluginmanager.register(_make_plugin(early_config, map_option, opt("select_root")), "select_tests_recorder_state")


def moved_rootdir(config, root_option) -> Optional[str]:  # type: ignore[no-untyped-def]
    """The absolute map path that was given as its own argument (`--select-map PATH`), lies outside the folder pytest was
    started in, and left pytest without a configuration file: pytest counted the path among the test paths when it
    chose the rootdir, so the rootdir is not the project's and its configuration (pythonpath, addopts) was not read.
    None when nothing of the kind happened: a map inside the invocation folder leaves the rootdir where it was, also in
    a project with no configuration file or only a setup.py."""
    ns = getattr(config, "known_args_namespace", None)
    if root_option or getattr(ns, "rootdir", None) or getattr(config, "inipath", None) is not None:
        return None
    try:
        import shlex  # noqa: PLC0415

        words = list(config.invocation_params.args) + shlex.split(os.environ.get("PYTEST_ADDOPTS", ""), posix=os.name != "nt")
    except Exception:
        return None
    for i, word in enumerate(words[:-1]):
        value = str(words[i + 1]).strip("\"'")
        if word == "--select-map" and os.path.isabs(value) and os.path.exists(value):
            try:
                here = os.path.normcase(os.path.abspath(str(config.invocation_params.dir)))
                inside = os.path.commonpath([here, os.path.normcase(os.path.abspath(value))]) == here
            except ValueError:  # another drive
                inside = False
            return None if inside else value
    return None


def _make_plugin(config, map_option, root_option):  # type: ignore[no-untyped-def]
    import pytest  # noqa: PLC0415

    hookimpl = pytest.hookimpl

    class Plugin:
        def __init__(self) -> None:
            self.config = config
            root = root_option or str(config.rootpath)
            self.root = os.path.abspath(root)
            install(self.root)
            self.map_path = map_option
            if not self.map_path:
                raise pytest.UsageError(f"select_tests_recorder needs --select-map=FILE or {ENV_MAP} (the map of select_tests.py)")
            moved = moved_rootdir(config, root_option)
            if moved:
                raise pytest.UsageError(
                    f"select_tests_recorder: --select-map was given the absolute path {moved}, outside the folder pytest was started in, "
                    f"as a separate argument and pytest found no configuration file. pytest takes an existing path for a test path when it chooses its rootdir, so the rootdir is now "
                    f"{config.rootpath} and the project's pytest configuration was not read. Write it as one word (--select-map={moved}), "
                    f"set {ENV_MAP}, or pass --rootdir."
                )
            self.map_path = self.map_path if os.path.isabs(self.map_path) else os.path.join(self.root, self.map_path)
            self.work = tempfile.mkdtemp(prefix="st-rec-")
            self.boot = os.path.join(self.work, "boot")
            os.makedirs(self.boot)
            with open(os.path.join(self.boot, "sitecustomize.py"), "w", encoding="utf-8") as fh:
                fh.write(BOOT_SITECUSTOMIZE)
            shutil.copyfile(os.path.abspath(__file__), os.path.join(self.boot, "_st_rec_boot.py"))
            Rec.boot_dir = self.boot
            cov = make_coverage()
            if cov is None:
                raise pytest.UsageError("select_tests_recorder needs coverage.py: pip install coverage")
            self.cov = cov
            self.is_worker = False  # decided at session start: xdist sets config.workerinput after the conftest files are loaded
            self.owns_results = False
            self.results_dir: Optional[str] = None
            self.collect: Dict[str, Events] = {}
            self.fixtures: Dict[int, Events] = {}
            self.dynamic: Dict[str, list] = {}
            self.modules: Dict[str, tuple] = {}
            self.xdist_controller = False
            self.partials: Dict[str, tuple] = {}
            self.outcomes: Dict[str, str] = {}
            self.seen: Set[str] = set()  # every test id collected, before -k, -m and --deselect took some out
            self.global_roots: Set[str] = set()
            self.test_files: Set[str] = set()
            self.fingerprint = None
            self._scope: List[str] = []
            self._saved_pp: Optional[str] = None
            self.idle = Events()  # work done outside every test, collection and fixture: counts for every test
            self.idle_key = _key("i_", "between")
            self.idle_on = False
            self.startup_key = _key("s_", "startup")
            self.startup = self._push(self.startup_key)
            self.startup_open = True

        # ---- scopes
        def _activate(self) -> None:
            self._saved_pp = os.environ.get("PYTHONPATH")
            os.environ[ENV_DIR], os.environ[ENV_ROOT] = self.work, self.root
            os.environ["PYTHONPATH"] = self.boot + (os.pathsep + self._saved_pp if self._saved_pp else "")

        def _deactivate(self) -> None:
            for k in (ENV_DIR, ENV_KEY, ENV_ROOT):
                os.environ.pop(k, None)
            if self._saved_pp is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = self._saved_pp

        def _push(self, key: str) -> Events:
            if not self._scope:
                self._activate()
            if self.idle_on:  # a narrower scope is open: the between-tests scope waits
                Rec.stack.remove(self.idle)
                self.idle_on = False
            ev = Events()
            Rec.stack.append(ev)
            self._scope.append(key)
            os.environ[ENV_KEY] = key
            return ev

        def _pop(self, ev: Events, key: str) -> None:
            """Leave a scope: add what its child processes wrote to it and to every scope around it."""
            parts = read_fragments_by_parent(os.path.join(self.work, key))
            frag = Events()
            for part in parts.values():
                frag.merge(part)
            ev.merge(frag)
            Rec.written |= frag.writes
            if ev in Rec.stack:
                Rec.stack.remove(ev)
            for outer in Rec.stack:
                outer.merge(frag)
            # what a child did stays attributed to the code that started it (a cached result of that code counts for every test
            # that reaches it); a child of unknown parentage goes to every code that started a process in this scope
            direct = {s["id"]: s for s in ev.spawns if s["id"].startswith(PROCESS_TAG + ":")}
            for parent, part in parts.items():
                rec = direct.get(parent)
                if rec is not None and rec.get("origins"):
                    origins = set(rec["origins"])
                else:
                    origins = {o for s in direct.values() for o in s.get("origins", ())}
                for origin in origins:  # no writes: another test that reaches this code must keep its reads of what the child wrote
                    Rec.file_events.setdefault(origin, Events()).merge(part, writes=False)
            self._scope.pop()
            if self._scope:
                os.environ[ENV_KEY] = self._scope[-1]
                if self._scope[-1] == self.idle_key and not self.idle_on:
                    Rec.stack.append(self.idle)
                    self.idle_on = True
            else:
                self._deactivate()

        def _open_idle(self) -> None:
            if not self._scope:
                self._activate()
            self._scope.append(self.idle_key)
            os.environ[ENV_KEY] = self.idle_key
            Rec.stack.append(self.idle)
            self.idle_on = True
            Rec.idle = self.idle

        def _close_idle(self) -> None:
            if self.idle_on:
                self.idle.merge(read_fragments(os.path.join(self.work, self.idle_key)))
                Rec.stack.remove(self.idle)
                self.idle_on = False
            Rec.idle = None

        # ---- fingerprint and results
        @hookimpl(tryfirst=True)
        def pytest_sessionstart(self, session):  # type: ignore[no-untyped-def]
            if self.startup_open:  # conftest and plugin loading is over; the controller starts its workers after this
                self.startup_open = False
                self._pop(self.startup, self.startup_key)
            self.is_worker = hasattr(self.config, "workerinput")
            if self.is_worker:
                self.results_dir = os.environ.get(ENV_RESULTS)
            else:
                self.results_dir = tempfile.mkdtemp(prefix="st-res-")
                os.environ[ENV_RESULTS] = self.results_dir
                self.owns_results = True
            if self.is_worker or not config.pluginmanager.has_plugin("dsession"):
                self._open_idle()
            else:  # an xdist controller runs no test and its workers must not inherit a traced environment, but what its hooks read counts
                self.xdist_controller = True
                Rec.stack.append(self.idle)
                self.idle_on = True
                Rec.idle = self.idle
                Rec.controller_env = {ENV_DIR: self.work, ENV_KEY: self.idle_key, ENV_ROOT: self.root}
            if self.is_worker:
                return
            Rec.muted += 1
            try:
                here = os.path.dirname(os.path.abspath(__file__))
                if here not in sys.path:
                    sys.path.insert(0, here)
                import select_tests  # noqa: PLC0415

                self.st = select_tests
                self.cfg = select_tests.load_map(Path(self.map_path))
                self.disk = select_tests.Disk(Path(self.root), self.cfg)
                files = self.disk.files()
                map_rel = os.path.relpath(self.map_path, self.root).replace(os.sep, "/")
                self.fingerprint = {
                    "recorder": RECORDER_VERSION, "python": f"{sys.version_info[0]}.{sys.version_info[1]}", "platform": sys.platform,
                    "always": {f: self.disk.hash(f) for f in select_tests.always_files(files, self.cfg, map_rel)},
                }
            finally:
                Rec.muted -= 1

        # ---- collection
        @hookimpl(hookwrapper=True)
        def pytest_make_collect_report(self, collector):  # type: ignore[no-untyped-def]
            key = _key("c_", collector.nodeid)
            ev = self._push(key)
            failed = False
            try:
                outcome = yield
                try:
                    failed = bool(outcome.get_result().failed)
                except BaseException:  # the collector raised: the module is broken until it collects again
                    failed = True
            finally:
                self._pop(ev, key)
                self.collect.setdefault(collector.nodeid, Events()).merge(ev)
                if isinstance(collector, pytest.Module):  # a module that collects no test (importorskip, an error) still has dependencies
                    self.modules[collector.nodeid] = (self._item_rel(collector), [n.nodeid for n in collector.listchain()], failed)

        @hookimpl(tryfirst=True, hookwrapper=True)
        def pytest_collection_modifyitems(self, session, config, items):  # type: ignore[no-untyped-def]
            self.seen.update(i.nodeid for i in items)
            yield

        def pytest_deselected(self, items):  # type: ignore[no-untyped-def]
            self.seen.update(i.nodeid for i in items)

        def pytest_collection_finish(self, session):  # type: ignore[no-untyped-def]
            tests = set()
            for item in session.items:
                r = self._item_rel(item)
                if r:
                    tests.add(r)
            self.test_files = tests
            loaded = repo_modules()
            targets = set()
            for outs in Rec.graph.values():
                targets |= outs
            conftests = {f for f in loaded if f.endswith("conftest.py")}
            # plugins: loaded by the test runner, not by repository code
            self.global_roots = {f for f in loaded if f not in targets and f not in tests and f not in conftests}

        def _item_rel(self, item) -> Optional[str]:  # type: ignore[no-untyped-def]
            path = getattr(item, "path", None) or getattr(item, "fspath", None)
            return rel_of(str(path)) if path is not None else None

        def _nodeid_file(self, nodeid: str) -> Optional[str]:
            return rel_of(os.path.join(str(self.config.rootpath), nodeid.split("::")[0]))

        # ---- fixtures of a wider scope than function
        @hookimpl(hookwrapper=True)
        def pytest_fixture_setup(self, fixturedef, request):  # type: ignore[no-untyped-def]
            if getattr(fixturedef, "scope", "function") == "function" or not Rec.in_test:
                yield
                return
            key = _key("f_", f"{fixturedef.baseid}::{fixturedef.argname}:{id(fixturedef)}")
            before = harvest(self.cov)  # what the test executed so far goes to the test, the fixture starts clean
            for outer in Rec.stack:
                outer.exec |= before
            ev = self._push(key)
            try:
                yield
            finally:
                got = harvest(self.cov)
                ev.exec |= got
                self._pop(ev, key)
                self.fixtures.setdefault(id(fixturedef), Events()).merge(ev)
                for outer in Rec.stack:
                    outer.exec |= got

        # ---- one test
        @hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):  # type: ignore[no-untyped-def]
            yield
            defs = getattr(getattr(item, "_request", None), "_fixture_defs", None)  # pytest drops the request at teardown
            if isinstance(defs, dict):
                self.dynamic[item.nodeid] = list(defs.values())

        @hookimpl(hookwrapper=True)
        def pytest_runtest_protocol(self, item, nextitem):  # type: ignore[no-untyped-def]
            key = _key("t_", item.nodeid)
            ev = self._push(key)
            Rec.in_test = True
            self.cov.start()
            try:
                yield
            finally:
                ev.exec |= harvest(self.cov, restart=False)
                Rec.in_test = False
                self._pop(ev, key)
                try:
                    self.partials[item.nodeid] = (self._item_rel(item), self._gather(item, ev))
                except Exception as exc:  # a recorder fault must not fail the test run
                    sys.stderr.write(f"select_tests_recorder: cannot record {item.nodeid}: {exc!r}\n")

        def _gather(self, item, test_ev: Events) -> Events:  # type: ignore[no-untyped-def]
            """What ran for this test in its own scopes: startup, its collectors, the fixtures it used, the test."""
            total = Events()
            total.merge(self.startup)
            for node in item.listchain():
                got = self.collect.get(node.nodeid)
                if got is not None:
                    total.merge(got)
            used = []
            info = getattr(item, "_fixtureinfo", None)
            if info is not None:
                for defs in getattr(info, "name2fixturedefs", {}).values():
                    if defs:
                        used.append(defs[-1])
                used.extend(self.dynamic.pop(item.nodeid, ()))  # fixtures requested by request.getfixturevalue() during the test
                for fd in used:
                    got = self.fixtures.get(id(fd))
                    if got is not None:
                        total.merge(got)
            else:
                for got in self.fixtures.values():
                    total.merge(got)
            total.merge(test_ev)
            return total

        def _assemble(self, test_rel: Optional[str], total: Events) -> dict:
            """The record of one test: its own scopes, the between-tests work, and what the code it reaches ever did."""
            total.merge(self.idle)
            base = {test_rel} if test_rel else set()
            if test_rel:
                folder = os.path.dirname(test_rel)
                while True:
                    c = f"{folder}/conftest.py" if folder else "conftest.py"
                    if os.path.isfile(os.path.join(self.root, c)):
                        base.add(c)
                    if not folder:
                        break
                    folder = os.path.dirname(folder)
            base |= self.global_roots
            merged: Set[str] = set()
            while True:  # the events of every file the test reaches, and the files those events reach in turn
                roots = set(base) | total.exec | {r for r in total.opens | total.loads | set(total.child_files) if r.endswith(".py")}
                reach = _closure(roots)
                fresh = reach - merged
                if not fresh:
                    break
                merged |= fresh
                for m in fresh:
                    got = Rec.file_events.get(m)
                    if got is not None:
                        total.merge(got)
            facts = spawn_facts(total.spawns)
            attempted = total.opens | total.absent
            paths = (reach | total.exec | total.opens | total.loads | set(total.child_files) | facts["files"] | total.absent) - total.writes
            deps = []
            for p in sorted(paths):
                h = hash_file(p)
                first = Rec.first.get(p)
                if first is not None and first != h:
                    deps.append([p, first, h])  # rewritten during the run: the test saw the first content; the store picks one
                    continue
                if h is None:
                    h = total.child_files.get(p)
                if h is None and p not in attempted:
                    continue
                deps.append([p, h])  # a null hash means the file was looked for and did not exist
            incomplete = ""
            if total.forks:
                incomplete = "a process was forked or a child process left no fragment"
            elif facts["expected"] > len(total.markers):
                incomplete = "a Python process the test started was not traced (explicit env, python -S/-I, os.spawnve ...)"
            return {
                "file": test_rel, "deps": deps, "dirs": sorted(total.dirs), "programs": sorted(facts["programs"]),
                "folders": sorted(facts["folders"] | total.trees), "incomplete": incomplete,
            }

        def pytest_runtest_logreport(self, report):  # type: ignore[no-untyped-def]
            if report.failed:
                self.outcomes[report.nodeid] = "failed"
            else:
                self.outcomes.setdefault(report.nodeid, "passed")

        # ---- the end
        @hookimpl(trylast=True)
        def pytest_sessionfinish(self, session, exitstatus):  # type: ignore[no-untyped-def]
            Rec.muted += 1
            try:
                self._close_idle()
                records: Dict[str, dict] = {}
                for nodeid, (test_rel, total) in self.partials.items():
                    try:
                        records[nodeid] = self._assemble(test_rel, total)
                    except Exception as exc:
                        sys.stderr.write(f"select_tests_recorder: cannot record {nodeid}: {exc!r}\n")
                files_with_items = {self._nodeid_file(n) for n in self.seen} | {rel for rel, _ in self.partials.values()}
                lf = bool(getattr(self.config.option, "lf", False))  # --lf answers an empty report for the files it skips: they were not imported
                for nodeid, (rel, chain, failed) in self.modules.items():
                    if rel and rel not in files_with_items and not lf:  # collected, no item: its collection decides, so it needs a record
                        total = Events()
                        total.merge(self.startup)
                        for node in chain:
                            total.merge(self.collect.get(node, Events()))
                        try:
                            records[nodeid] = self._assemble(rel, total)
                            records[nodeid]["outcome"] = "failed" if failed else "passed"
                            records[nodeid]["module"] = True
                        except Exception as exc:
                            sys.stderr.write(f"select_tests_recorder: cannot record {nodeid}: {exc!r}\n")
                controller_record = None
                if self.xdist_controller:
                    first = Events()
                    first.merge(self.startup)
                    controller_record = self._assemble(None, first)
                if self.is_worker:
                    name = os.environ.get("PYTEST_XDIST_WORKER", "worker")
                    if self.results_dir:
                        path = os.path.join(self.results_dir, f"{name}-{os.getpid()}.json")
                        with open(path + ".tmp", "w", encoding="utf-8") as fh:
                            json.dump({"records": records, "seen": sorted(self.seen), "written": sorted(Rec.written)}, fh)
                        os.replace(path + ".tmp", path)
                elif not getattr(self.config.option, "collectonly", False):
                    self._write_store(records, controller_record)
            except Exception as exc:
                sys.stderr.write(f"select_tests_recorder: cannot write the store: {exc!r}\n")
            finally:
                Rec.muted -= 1
                shutil.rmtree(self.work, ignore_errors=True)
                if self.owns_results and self.results_dir:
                    shutil.rmtree(self.results_dir, ignore_errors=True)
                    os.environ.pop(ENV_RESULTS, None)
                for k in (ENV_DIR, ENV_KEY, ENV_ROOT):
                    os.environ.pop(k, None)

        def _partial_files(self) -> Set[str]:
            """Files named on the command line with `::` (a test or a class): only part of them was collected."""
            out: Set[str] = set()
            base = str(self.config.invocation_params.dir)
            for arg in self.config.args:
                if "::" in str(arg):
                    r = rel_of(os.path.join(base, str(arg).split("::")[0]))
                    if r:
                        out.add(r)
            return out

        def _write_store(self, local: Dict[str, dict], controller_record: Optional[dict] = None) -> None:
            st = self.st
            records = dict(local)
            seen = set(self.seen)
            written = set(Rec.written)
            if self.results_dir:
                for n in sorted(os.listdir(self.results_dir)):
                    if n.endswith(".json"):
                        with open(os.path.join(self.results_dir, n), encoding="utf-8") as fh:
                            data = json.load(fh)
                        records.update(data["records"])
                        seen.update(data.get("seen", ()))
                        written.update(data.get("written", ()))
            if controller_record is not None:  # what the xdist controller read at start-up and between tests belongs to every test
                for rec in records.values():
                    have = {d[0] for d in rec["deps"]}
                    rec["deps"] = rec["deps"] + [d for d in controller_record["deps"] if d[0] not in have]
                    for key in ("dirs", "programs", "folders"):
                        rec[key] = sorted(set(rec[key]) | set(controller_record[key]))
                    rec["incomplete"] = rec["incomplete"] or controller_record["incomplete"]
            for nodeid, outcome in self.outcomes.items():  # a test whose process died has a report but no record
                if nodeid not in records:
                    f = self._nodeid_file(nodeid)
                    if f:
                        cause = "" if outcome == "failed" else "the process ended before the recorder wrote the record of this test"
                        records[nodeid] = {"file": f, "deps": [], "dirs": [], "programs": [], "folders": [], "incomplete": cause}
            file_cause: Dict[str, str] = {}  # the tests of a file share what its code did: where they ran must not change the answer
            for rec in records.values():
                if rec.get("file") and rec.get("incomplete"):
                    file_cause.setdefault(rec["file"], rec["incomplete"])
            for rec in records.values():
                if not rec.get("incomplete") and rec.get("file") in file_cause:
                    rec["incomplete"] = file_cause[rec["file"]]
            files = self.disk.files()
            fileset = set(files)
            lower = {f.lower(): f for f in files}
            listing = st.ListingIndex(files)
            new: Dict[str, dict] = {}
            watch_cache: Dict[Optional[tuple], str] = {}

            def watch(globs):  # type: ignore[no-untyped-def]
                key = tuple(globs) if globs is not None else None
                if key not in watch_cache:
                    watch_cache[key] = st.watch_hash(files, globs, self.cfg["docs_only"], self.disk.hash)
                return watch_cache[key]

            def canon(p: str) -> Optional[str]:
                if p in fileset:
                    return p
                got = lower.get(p.lower())
                return got

            for nodeid, rec in records.items():
                file = rec.get("file")
                if not file:
                    continue
                file = canon(file) or file
                if rec.get("module") and not st.is_test_file(file, self.cfg):  # a package or helper module with no test is no test file
                    continue
                deps = []
                for entry in rec["deps"]:
                    p, h = entry[0], entry[1]
                    c = canon(p) or p
                    if self.cfg["exclude"] and st.matches(c, self.cfg["exclude"]):
                        continue
                    if len(entry) > 2 and c not in fileset and c in written:  # a generated file the run itself rewrote: the next run starts from what this one left
                        h = entry[2]
                    deps.append([c, h])
                watches = []
                ext = self.cfg["external_reads"]
                for prog in rec["programs"]:
                    globs = ext.get(prog, ext.get("*"))
                    if globs is not None and not globs:
                        continue
                    watches.append({"globs": globs, "why": f"the program {prog}"})
                for folder in rec["folders"]:
                    watches.append({"globs": [f"{folder}/**" if folder else "**"], "why": f"a program or copy given the folder {folder or '.'}"})
                declared = False
                for n, rule in enumerate(self.cfg["untraced"]):
                    if st.matches(file, rule["tests"]):
                        watches.append({"globs": rule["sources"], "why": f"untraced rule {n}"})
                        declared = True
                if rec["incomplete"] and not declared:  # an untraced rule says where the untraced code lives; without one, anywhere
                    watches.append({"globs": None, "why": f"an untraced process ({rec['incomplete']})"})
                seen_globs = set()
                final_watches = []
                for w in watches:
                    k = tuple(w["globs"]) if w["globs"] is not None else None
                    if k in seen_globs:
                        continue
                    seen_globs.add(k)
                    final_watches.append({"globs": w["globs"], "why": w["why"], "hash": watch(w["globs"])})
                new[nodeid] = {
                    "file": file, "outcome": rec.get("outcome") or self.outcomes.get(nodeid, "passed"), "deps": deps,
                    "dirs": [[d, listing.hash(d)] for d in rec["dirs"]], "watches": final_watches, "programs": rec["programs"],
                    "incomplete": rec["incomplete"],
                }
            store_path = Path(self.root) / self.cfg["store"]
            old = st.load_store(store_path)
            tests: Dict[str, dict] = {}
            if old is not None and old["fingerprint"] == self.fingerprint:
                collected = {self._nodeid_file(n) for n in seen}
                partial = self._partial_files()
                if getattr(self.config.option, "lf", False):  # --lf filters at collection and reports nothing deselected
                    partial = partial | collected
                for k, v in old["tests"].items():
                    f = v.get("file")
                    if f not in fileset or k in new:
                        continue
                    if f in collected and f not in partial and k not in seen:
                        continue  # its file was collected whole and the test is gone
                    tests[k] = v  # it did not run this time: keep what was recorded
            tests.update(new)
            st.write_store(store_path, {"version": st.STORE_VERSION, "fingerprint": self.fingerprint, "tests": tests})
            self.disk.close()

    return Plugin()
