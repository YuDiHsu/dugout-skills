#!/usr/bin/env python3
"""pytest plugin that records what each test depends on, for select_tests.py (Python 3.9+; needs `coverage`).

Load it first and give it the map:   python -m pytest -p select_tests_recorder --select-map tests/test-map.json
(put the folder that holds this file on `pythonpath` in the pytest config; keep it next to select_tests.py).

For every test it records, at file level, in the test process and in every Python process the test starts:
  - the repository .py files with an executed line (coverage.py, one measurement per test);
  - the repository files the test imported (every import statement and importlib.import_module call, so a module
    loaded earlier and cached still counts), including the files those modules import;
  - the repository files it opened for reading and the repository folders it listed (os.listdir, os.scandir,
    os.walk, glob, Path.glob): a file added or removed there selects the test;
  - every program it started with its argument list (subprocess, os.system, os.exec*, os.spawn*, os.posix_spawn,
    pty.spawn): the repository files named in the arguments count as dependencies, and the map's `external_reads`
    and `untraced` rules say what else the program may read.
Collection work (importing the test module, parametrize reading a file) counts for every test of that module; the
setup of a session or module fixture counts for every test that uses it; the import-time work of a module counts for
every test that reaches the module.

Python processes started by a test are traced by a bootstrap: before each test the plugin puts a folder with a
`sitecustomize.py` first on PYTHONPATH (also into an explicit `env=` of subprocess.Popen) and sets the variables that
name the test and the work folder; the child starts coverage and the same audit hook and writes a fragment at exit.
A child that did not write one (killed, `os._exit`, `python -S -I`, an explicit env passed to os.spawnve), a fork
(multiprocessing with the fork start method) or a Python program the test started that left no start marker make the
test `incomplete`: it then depends on the whole repository (outside the map's docs_only) until it is rerun.

The store (map key `store`) is rewritten at the end of the run: tests that ran replace their entries, the others keep
theirs, and a run under another environment fingerprint (Python version, recorder version, the files matched by the
map's `always_all`, the map) starts a new store. Under pytest-xdist the workers write results and the controller
writes the store. `--select-record off` (or SELECT_TESTS_RECORD=off) turns recording off for a run; entries stay as
they were, so the tests that ran are selected again next time.

Not seen: a program other than Python that reads repository files without naming them (declare it in the map),
existence checks (os.stat, Path.exists), network and database state, code in a JVM, container or remote host
(`untraced` rules), a test that depends on the clock, random numbers or the machine. Do not run it together with
pytest-cov: both use coverage.py in the same process.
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
from typing import Dict, Iterable, List, Optional, Set

RECORDER_VERSION = 1
ENV_DIR = "SELECT_TESTS_REC_DIR"
ENV_KEY = "SELECT_TESTS_REC_KEY"
ENV_ROOT = "SELECT_TESTS_REC_ROOT"
ENV_RESULTS = "SELECT_TESTS_REC_RESULTS"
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


def _program(argv0: str) -> str:
    base = os.path.basename(str(argv0).replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


# ------------------------------------------------------------------------------------------- events
class Events:
    """What happened in one scope: files read and written, folders listed, programs started, forks."""

    __slots__ = ("opens", "loads", "writes", "dirs", "spawns", "forks", "exec", "child_files", "markers")

    def __init__(self) -> None:
        self.opens: Set[str] = set()
        self.loads: Set[str] = set()  # Python source read by the import system (a loader), not by the code itself
        self.writes: Set[str] = set()
        self.dirs: Set[str] = set()
        self.spawns: List[dict] = []
        self.forks = 0
        self.exec: Set[str] = set()  # files with an executed line
        self.child_files: Dict[str, str] = {}  # files traced in child processes, with the hash the child saw
        self.markers = 0  # child processes that started under this scope

    def merge(self, other: "Events") -> None:
        self.opens |= other.opens
        self.loads |= other.loads
        self.writes |= other.writes
        self.dirs |= other.dirs
        self.spawns.extend(s for s in other.spawns if s not in self.spawns)
        self.forks += other.forks
        self.exec |= other.exec
        self.child_files.update(other.child_files)
        self.markers += other.markers

    def to_json(self) -> dict:
        return {
            "opens": sorted(self.opens), "loads": sorted(self.loads), "writes": sorted(self.writes), "dirs": sorted(self.dirs),
            "spawns": self.spawns, "forks": self.forks, "exec": sorted(self.exec), "child_files": self.child_files,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Events":
        ev = cls()
        ev.opens, ev.writes, ev.dirs = set(data.get("opens", ())), set(data.get("writes", ())), set(data.get("dirs", ()))
        ev.loads = set(data.get("loads", ()))
        ev.spawns, ev.forks = list(data.get("spawns", ())), int(data.get("forks", 0))
        ev.exec, ev.child_files = set(data.get("exec", ())), dict(data.get("child_files", {}))
        return ev


class Rec:
    """Process-wide recording state (one per Python process)."""

    root: Optional[str] = None  # absolute repository root
    root_n = ""  # normalised for comparison
    stack: List[Events] = []  # scopes that receive every event
    graph: Dict[str, Set[str]] = {}  # importing file -> files it imported
    module_events: Dict[str, Events] = {}  # file -> what its import-time code did
    seen_imports: Set[tuple] = set()
    hooked = False
    boot_dir: Optional[str] = None
    in_test = False


def _hash(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


_HASHES: Dict[str, tuple] = {}


def hash_file(rel: str) -> Optional[str]:
    """Content hash of a repository file, cached by size and time stamp; None when it does not exist."""
    path = os.path.join(Rec.root or "", *rel.split("/"))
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


def _each(add) -> None:
    for ev in Rec.stack:
        add(ev)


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
        if INFRA.intersection(parts) or parts[-1] in ("select_tests_recorder.py", "_st_rec_boot.py", "select_tests.py"):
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
    for ev in Rec.stack:
        (ev.writes if write else (ev.loads if loader else ev.opens)).add(rel)


def _on_list(a: tuple) -> None:
    if _caller_is_machinery():
        return
    rel = rel_of(a[0] if a and a[0] is not None else ".")
    if rel is None:
        return
    for ev in Rec.stack:
        ev.dirs.add(rel)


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
    keep = []
    for part in pattern.replace("\\", "/").split("/"):
        if MAGIC.search(part):
            break
        keep.append(part)
    folder = os.path.join(os.fsdecode(base), *keep) if keep else os.fsdecode(base)
    rel = rel_of(folder if folder else ".")
    if rel is not None:
        for ev in Rec.stack:
            ev.dirs.add(rel)


def _on_path_glob(a: tuple) -> None:
    if _caller_is_machinery():
        return
    rel = rel_of(a[0])
    if rel is not None:
        for ev in Rec.stack:
            ev.dirs.add(rel)


def _spawn(argv: List[str], cwd: Optional[str], internal: bool = False) -> None:
    try:
        folder = os.path.abspath(os.fsdecode(cwd)) if cwd else os.getcwd()
    except Exception:
        folder = ""
    rec = {"argv": argv, "cwd": folder}
    if internal:
        rec["internal"] = True
    for ev in Rec.stack:
        ev.spawns.append(rec)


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


def _on_spawn(a: tuple) -> None:
    _spawn(_strs(a[2]) or [os.fsdecode(a[1])], None)


def _on_startfile(a: tuple) -> None:
    _spawn([os.fsdecode(a[0])], None)


def _on_pty(a: tuple) -> None:
    _spawn(_strs(a[0]), None)


def _on_winproc(a: tuple) -> None:
    _spawn(win_split(a[1]) if a[1] else [str(a[0])], a[2] if len(a) > 2 else None, internal=True)


def _on_fork(a: tuple) -> None:
    for ev in Rec.stack:
        ev.forks += 1


def _on_sqlite(a: tuple) -> None:
    rel = rel_of(a[0])
    if rel:
        for ev in Rec.stack:
            ev.opens.add(rel)


HANDLERS = {
    "open": _on_open, "os.listdir": _on_list, "os.scandir": _on_list, "os.walk": _on_list, "os.fwalk": _on_list,
    "glob.glob": _on_glob, "glob.glob/2": _on_glob, "pathlib.Path.glob": _on_path_glob, "pathlib.Path.rglob": _on_path_glob,
    "subprocess.Popen": _on_popen, "os.system": _on_system, "os.exec": _on_exec, "os.posix_spawn": _on_exec,
    "os.spawn": _on_spawn, "os.startfile": _on_startfile, "os.startfile/2": _on_startfile, "pty.spawn": _on_pty,
    "_winapi.CreateProcess": _on_winproc, "os.fork": _on_fork, "os.forkpty": _on_fork,
    "sqlite3.connect": _on_sqlite, "cpython.run_file": _on_sqlite,
}


def _audit(event: str, args: tuple) -> None:
    if not Rec.stack:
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
    """Run an import; record the edge importer -> imported files and what the loaded module's body did."""
    names: List[str] = []
    if absname:
        names = _prefixes(absname) + [absname + "." + f for f in fromlist if isinstance(f, str) and f != "*"]
    new = bool(names) and any(n not in sys.modules for n in names)
    frame: Optional[Events] = None
    if new:
        frame = Events()
        Rec.stack.append(frame)
    try:
        result = call()
    finally:
        if frame is not None:
            Rec.stack.pop()
    try:
        imported: List[str] = []
        for n in names:
            m = sys.modules.get(n)
            f = getattr(m, "__file__", None) if m is not None else None
            if f and f.endswith(".py"):
                r = rel_of(f)
                if r:
                    imported.append(r)
        if frame is not None and (frame.opens or frame.dirs or frame.spawns or frame.forks):
            for r in imported:
                Rec.module_events.setdefault(r, Events()).merge(frame)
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


_orig_popen_init = subprocess.Popen.__init__


def _popen_init(self, args, *a, **kw):  # type: ignore[no-untyped-def]
    """Carry the recorder's variables into an explicit env=, so the child's Python is traced too."""
    if Rec.in_test and Rec.boot_dir:
        extra = {k: os.environ[k] for k in (ENV_DIR, ENV_KEY, ENV_ROOT) if k in os.environ}
        env = kw.get("env")
        if len(a) > 9 and a[9] is not None:
            env = a[9]
        if env is not None:
            merged = dict(env)
            merged.update(extra)
            pp = merged.get("PYTHONPATH", "")
            if Rec.boot_dir not in pp.split(os.pathsep):
                merged["PYTHONPATH"] = Rec.boot_dir + (os.pathsep + pp if pp else "")
            if len(a) > 9 and a[9] is not None:
                a = a[:9] + (merged,) + a[10:]
            else:
                kw["env"] = merged
    return _orig_popen_init(self, args, *a, **kw)


def install(root: str) -> None:
    """Install the audit hook and the import wrappers for the repository at `root` (once per process)."""
    Rec.root = os.path.abspath(root)
    Rec.root_n = os.path.normcase(Rec.root)
    if not Rec.hooked:
        Rec.hooked = True
        sys.addaudithook(_audit)
        builtins.__import__ = _import
        importlib.import_module = _import_module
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
    ident = f"{os.getpid()}-{threading.get_ident()}-{id(_child)}"
    try:
        open(os.path.join(folder, ident + ".start"), "wb").close()
    except OSError:
        return
    events = Events()
    Rec.stack.append(events)
    cov = make_coverage()
    if cov is not None:
        cov.start()
    _child.update(folder=folder, ident=ident, events=events, cov=cov)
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
        path = os.path.join(str(_child["folder"]), str(_child["ident"]) + ".json")
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(path + ".tmp", path)
    except Exception:
        pass


def read_fragments(folder: str) -> Events:
    """Merge the fragments the child processes of one scope wrote into `folder`."""
    total = Events()
    try:
        names = os.listdir(folder)
    except OSError:
        return total
    for n in names:
        if n.endswith(".start"):
            total.markers += 1
        elif n.endswith(".json"):
            try:
                with open(os.path.join(folder, n), encoding="utf-8") as fh:
                    total.merge(Events.from_json(json.load(fh)))
            except (OSError, ValueError):
                total.markers += 0
    unfinished = sum(1 for n in names if n.endswith(".start") and n[:-6] + ".json" not in names)
    if unfinished:
        total.forks += unfinished  # a child that never wrote its fragment: treat like a fork (incomplete)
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


def split_commands(argv: List[str]) -> List[List[str]]:
    """The commands a spawn runs: a shell `-c` string is split on && || ; | and newlines, anything else is one command."""
    import shlex  # noqa: PLC0415

    if not argv:
        return []
    base = _program(argv[0].split()[0].strip("\"'")) if argv[0].split() else ""
    text: Optional[str] = None
    if len(argv) == 1 and " " in argv[0].strip():
        text = argv[0]
    elif base in SHELLS:
        for i, a in enumerate(argv[1:], start=1):
            if a.lower() in ("-c", "/c", "/k", "-command") or re.match(r"^-[a-z]*c$", a):
                text = argv[i + 1] if i + 1 < len(argv) else ""
                break
        if text is None:
            return [argv]
    if text is None:
        return [argv]
    out: List[List[str]] = []
    for part in re.split(r"&&|\|\||;|\||\n|&", text):
        part = part.strip()
        if not part:
            continue
        try:
            words = shlex.split(part, posix=(os.name != "nt"))
        except ValueError:
            words = part.split()
        if words:
            out.append(words)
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
    group.addoption("--select-map", default=None, help="the map file of select_tests.py (relative to the root)")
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
        early_config.pluginmanager.register(_make_plugin(early_config, opt("select_map"), opt("select_root")), "select_tests_recorder_state")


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
                raise pytest.UsageError("select_tests_recorder needs --select-map FILE (the map of select_tests.py)")
            self.map_path = self.map_path if os.path.isabs(self.map_path) else os.path.join(self.root, self.map_path)
            self.work = tempfile.mkdtemp(prefix="st-rec-")
            self.boot = os.path.join(self.work, "boot")
            os.makedirs(self.boot)
            with open(os.path.join(self.boot, "sitecustomize.py"), "w", encoding="utf-8") as fh:
                fh.write(BOOT_SITECUSTOMIZE)
            shutil.copyfile(os.path.abspath(__file__), os.path.join(self.boot, "_st_rec_boot.py"))
            Rec.boot_dir = self.boot
            self.cov = make_coverage()
            if self.cov is None:
                raise pytest.UsageError("select_tests_recorder needs coverage.py: pip install coverage")
            self.is_worker = hasattr(config, "workerinput")
            self.owns_results = False
            self.results_dir = os.environ.get(ENV_RESULTS)
            if not self.is_worker:
                self.results_dir = tempfile.mkdtemp(prefix="st-res-")
                os.environ[ENV_RESULTS] = self.results_dir
                self.owns_results = True
            self.collect: Dict[str, Events] = {}
            self.fixtures: Dict[int, Events] = {}
            self.records: Dict[str, dict] = {}
            self.outcomes: Dict[str, str] = {}
            self.global_roots: Set[str] = set()
            self.test_files: Set[str] = set()
            self.fingerprint = None
            self._scope: List[str] = []
            self._saved_pp: Optional[str] = None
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
            ev = Events()
            Rec.stack.append(ev)
            self._scope.append(key)
            os.environ[ENV_KEY] = key
            return ev

        def _pop(self, ev: Events, key: str) -> None:
            """Leave a scope: add what its child processes wrote to it and to every scope around it."""
            frag = read_fragments(os.path.join(self.work, key))
            ev.merge(frag)
            if ev in Rec.stack:
                Rec.stack.remove(ev)
            for outer in Rec.stack:
                outer.merge(frag)
            self._scope.pop()
            if self._scope:
                os.environ[ENV_KEY] = self._scope[-1]
            else:
                self._deactivate()

        # ---- fingerprint and results
        @hookimpl(tryfirst=True)
        def pytest_sessionstart(self, session):  # type: ignore[no-untyped-def]
            if self.startup_open:  # conftest and plugin loading is over; the controller starts its workers after this
                self.startup_open = False
                self._pop(self.startup, self.startup_key)
            if self.is_worker:
                return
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
                "recorder": RECORDER_VERSION, "python": f"{sys.version_info[0]}.{sys.version_info[1]}",
                "always": {f: self.disk.hash(f) for f in select_tests.always_files(files, self.cfg, map_rel)},
            }

        # ---- collection
        @hookimpl(hookwrapper=True)
        def pytest_make_collect_report(self, collector):  # type: ignore[no-untyped-def]
            key = _key("c_", collector.nodeid)
            ev = self._push(key)
            try:
                yield
            finally:
                self._pop(ev, key)
                self.collect.setdefault(collector.nodeid, Events()).merge(ev)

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
                    self.records[item.nodeid] = self._assemble(item, ev)
                except Exception as exc:  # a recorder fault must not fail the test run
                    sys.stderr.write(f"select_tests_recorder: cannot record {item.nodeid}: {exc!r}\n")

        def _assemble(self, item, test_ev: Events) -> dict:  # type: ignore[no-untyped-def]
            test_rel = self._item_rel(item)
            total = Events()
            total.merge(self.startup)
            for node in item.listchain():
                got = self.collect.get(node.nodeid)
                if got is not None:
                    total.merge(got)
            info = getattr(item, "_fixtureinfo", None)
            used = []
            if info is not None:
                for defs in getattr(info, "name2fixturedefs", {}).values():
                    if defs:
                        used.append(defs[-1])
                for fd in used:
                    got = self.fixtures.get(id(fd))
                    if got is not None:
                        total.merge(got)
            else:
                for got in self.fixtures.values():
                    total.merge(got)
            total.merge(test_ev)
            roots = {test_rel} if test_rel else set()
            if test_rel:
                folder = os.path.dirname(test_rel)
                while True:
                    c = f"{folder}/conftest.py" if folder else "conftest.py"
                    if os.path.isfile(os.path.join(self.root, c)):
                        roots.add(c)
                    if not folder:
                        break
                    folder = os.path.dirname(folder)
            roots |= self.global_roots
            roots |= total.exec
            roots |= {r for r in total.opens | total.loads if r.endswith(".py")}
            roots |= {r for r in total.child_files if r.endswith(".py")}
            reach = _closure(roots)
            for m in reach:
                me = Rec.module_events.get(m)
                if me is not None:
                    total.merge(me)
            facts = spawn_facts(total.spawns)
            paths = (reach | total.exec | total.opens | total.loads | set(total.child_files) | facts["files"]) - total.writes
            deps = []
            for p in sorted(paths):
                h = hash_file(p)
                if h is None:
                    h = total.child_files.get(p)
                if h is not None:
                    deps.append([p, h])
            incomplete = ""
            if total.forks:
                incomplete = "a process was forked or a child process left no fragment"
            elif facts["expected"] > total.markers:
                incomplete = "a Python process the test started was not traced (explicit env, python -S/-I, os.spawnve ...)"
            return {
                "file": test_rel, "deps": deps, "dirs": sorted(total.dirs), "programs": sorted(facts["programs"]),
                "folders": sorted(facts["folders"]), "incomplete": incomplete,
            }

        def pytest_runtest_logreport(self, report):  # type: ignore[no-untyped-def]
            if report.failed:
                self.outcomes[report.nodeid] = "failed"
            else:
                self.outcomes.setdefault(report.nodeid, "passed")

        # ---- the end
        @hookimpl(trylast=True)
        def pytest_sessionfinish(self, session, exitstatus):  # type: ignore[no-untyped-def]
            try:
                if self.is_worker:
                    name = os.environ.get("PYTEST_XDIST_WORKER", "worker")
                    if self.results_dir:
                        path = os.path.join(self.results_dir, name + ".json")
                        with open(path + ".tmp", "w", encoding="utf-8") as fh:
                            json.dump(self.records, fh)
                        os.replace(path + ".tmp", path)
                else:
                    self._write_store()
            except Exception as exc:
                sys.stderr.write(f"select_tests_recorder: cannot write the store: {exc!r}\n")
            finally:
                shutil.rmtree(self.work, ignore_errors=True)
                if self.owns_results and self.results_dir:
                    shutil.rmtree(self.results_dir, ignore_errors=True)
                    os.environ.pop(ENV_RESULTS, None)
                for k in (ENV_DIR, ENV_KEY, ENV_ROOT):
                    os.environ.pop(k, None)

        def _write_store(self) -> None:
            st = self.st
            records = dict(self.records)
            if self.results_dir:
                for n in sorted(os.listdir(self.results_dir)):
                    if n.endswith(".json"):
                        with open(os.path.join(self.results_dir, n), encoding="utf-8") as fh:
                            records.update(json.load(fh))
            files = self.disk.files()
            fileset = set(files)
            lower = {f.lower(): f for f in files}
            listing = st.ListingIndex(files)
            new: Dict[str, dict] = {}
            watch_cache: Dict[tuple, str] = {}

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
                deps = []
                for p, h in rec["deps"]:
                    c = canon(p) or p
                    if self.cfg["exclude"] and st.matches(c, self.cfg["exclude"]):
                        continue
                    deps.append([c, h])
                watches = []
                ext = self.cfg["external_reads"]
                for prog in rec["programs"]:
                    globs = ext.get(prog, ext.get("*"))
                    if globs is not None and not globs:
                        continue
                    watches.append({"globs": globs, "why": f"the program {prog}"})
                for folder in rec["folders"]:
                    watches.append({"globs": [f"{folder}/**" if folder else "**"], "why": f"a program given the folder {folder or '.'}"})
                declared = False
                for n, rule in enumerate(self.cfg["untraced"]):
                    if st.matches(file, rule["tests"]):
                        watches.append({"globs": rule["sources"], "why": f"untraced rule {n}"})
                        declared = True
                if rec["incomplete"] and not declared:  # an untraced rule says where the untraced code lives; without one, anywhere
                    watches.append({"globs": None, "why": f"an untraced process ({rec['incomplete']})"})
                seen = set()
                final_watches = []
                for w in watches:
                    k = tuple(w["globs"]) if w["globs"] is not None else None
                    if k in seen:
                        continue
                    seen.add(k)
                    final_watches.append({"globs": w["globs"], "why": w["why"], "hash": watch(w["globs"])})
                new[nodeid] = {
                    "file": file, "outcome": self.outcomes.get(nodeid, "passed"), "deps": deps,
                    "dirs": [[d, listing.hash(d)] for d in rec["dirs"]], "watches": final_watches, "programs": rec["programs"],
                }
            store_path = Path(self.root) / self.cfg["store"]
            old = st.load_store(store_path)
            tests: Dict[str, dict] = {}
            if old is not None and old["fingerprint"] == self.fingerprint:
                touched = {r["file"] for r in new.values()}
                tests = {k: v for k, v in old["tests"].items() if v.get("file") in fileset and v.get("file") not in touched}
            tests.update(new)
            st.write_store(store_path, {"version": st.STORE_VERSION, "fingerprint": self.fingerprint, "tests": tests})
            self.disk.close()

    return Plugin()
