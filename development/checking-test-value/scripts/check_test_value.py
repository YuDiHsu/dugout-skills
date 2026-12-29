#!/usr/bin/env python3
"""Find tests that cannot fail for a consumer-visible reason (Python 3.9+, standard library only).

An AST scan of test files in two groups. What needs judgment (a name that promises more than the body checks,
duplicates, pinned prose) stays in references/test-value.md.

Blocking rules (the default; a finding fails the check, exit 1, unless the baseline lists it). Each flags only what
can be shown from the files alone:

  constant-assert  a mistake: `assert (cond, "message")` (a non-empty tuple is always true) and `assert "a", detail`
                   (a text with a message: a comparison was meant), anywhere in the test; or a marker (`assert True`,
                   `assert 1`, `assert 1, "note"`, `assert "reached"`) that is all the test has: no other assert, no
                   raise, nothing else that may check. `if ok: assert True` / `else: assert False` can fail and is
                   left alone, and so is a marker in a function the test defines
  echo             a test that calls nothing and whose asserts all compare `MODULE.UPPER_NAME` with a literal, where
                   MODULE is an imported module whose file is in the repository, the name is assigned there exactly
                   once, at top level, from a literal, and the comparison is already true when the two literals are
                   read (`assert mod.LIMIT == 5` next to `LIMIT = 5`). Not flagged: attributes of imported objects and
                   classes (`settings.DEBUG`, `Color.RED`), values computed at import, `str()`/`int()`/`len()` around
                   the value (they run the object's own methods), an empty list, dict or set (something may fill it),
                   a list, dict or set the module calls a method on, assigns into or hands to a function
  source-text      a test that only reads, with an `assert` that searches a literal needle in the text of a repository
                   file with a code or config suffix (.py .sql .yaml .json ...): `"x" in text`, `"x" not in text`,
                   `text.index("x")`/`.find`/`.count`, `re.search("x", text)`/`match`/`findall`, also through
                   `any(... for line in text...)`. The path is built from `__file__` (also through a constant of
                   another file) and git tracks the file; the text comes from open().read(), read_text(), a module
                   constant or a same-file helper. "Only reads" means every call in the test is a builtin, a function
                   of a module that runs no project code (re, json, yaml, pathlib, os.path ...), a same-file helper of
                   that kind, or a string, path, regex or container method on such a value; the test takes no fixture
                   but the plain ones of pytest and its class has no setup. Not flagged: a test that calls anything
                   else (it may have produced or rewritten the file, or it guards the input of the call), a needle
                   that is not a literal, a search outside an `assert`, a result compared with anything but
                   literals, a path relative to the working folder, a file kept for the tests (under tests/,
                   fixtures/, golden/ ...), and a test that also parses the same file

Audit rules (`--audit` prints them after the blocking findings; they never change the exit status and are never
required of the baseline). They are heuristics: on 32 public test suites the first version of `no-assert` flagged
1,055 tests of which at least 716 did check something the scan cannot see (a fixture object that asserts, a
decorator, a returned value compared by a plugin), and at least 21 of 42 `weak-assert` findings were real checks
(a lookup that must find something, a narrowing before the real call). Read them, do not gate on them:

  no-assert        a test with no assert, no `raise`, no `raises`/`warns`/`deprecated_call` block and nothing that may
                   check: a call or decorator named like assert, check, verify, expect, fail, validate, wait ...;
                   `check=True`; a helper of the same file, of a test-side module or of a base class that asserts; a
                   method called on a fixture or on a value that came from one; `with <parameter>:`; a returned value;
                   `@given`. Not flagged: a skipped test, one whose name, docstring or comments say it passes by not
                   failing ("does not raise", "should not crash"), the accepting side of a refuse/accept pair
  weak-assert      every assert of the test is `x is not None`, where x is the direct result of a call that is not a
                   lookup (get, find, search, match, which ...) and is not used afterwards

Output: `path::function: kind: fix hint`, one line per finding (a method is `path::Class::method`).

Baseline (`--baseline FILE`, relative to --root): a JSON list of `{"test": "path::function", "reason": "why this stays",
"kind": "optional"}`. It gates the blocking rules only. A blocking finding that is not in the baseline fails (exit 1);
an entry without a reason fails; an entry whose file or test is gone, or that is no longer flagged, is stale and fails
with the hint to delete it (the baseline only shrinks). An entry of kind `manual` or of an audit kind is a record: it
needs a reason and an existing test, and is never required to be flagged. `path::method` without the class covers that
method name in every class of the file; write `path::Class::method` to name one. Entries for files that were not
scanned in this run (a hook that passes only the changed files) or that could not be parsed are left alone unless the
file is gone. `--list` prints every finding, baselined ones with their reason, and every baseline problem, and exits 0.

Usage: python check_test_value.py [GLOB ...] [--root DIR] [--exclude GLOB] [--baseline FILE] [--audit] [--list] [--no-git]
GLOB is relative to --root (default `tests/**/test_*.py`). Exit status: 0 clean, 1 blocking findings or baseline
problems, 2 usage error (bad option, unreadable baseline, no file matches).
"""

from __future__ import annotations

import argparse
import ast
import glob as globmod
import io
import json
import os
import re
import subprocess
import sys
import tokenize
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

DEFAULT_GLOBS = ["tests/**/test_*.py"]

BLOCKING = ("constant-assert", "echo", "source-text")
AUDIT = ("no-assert", "weak-assert")
KINDS = BLOCKING + AUDIT
MANUAL = "manual"  # a baseline kind for tests a person judged weak that no blocking rule flags: a record, never gated

HINTS = {
    "constant-assert": "an assert on a constant never fails; assert what the code under test returns or does, or delete the line",
    "weak-assert": "only `is not None` is asserted; assert the value (equality, a field, the reason text), not that something came back",
    "no-assert": "nothing is asserted; assert the result or side effect, expect the refusal with `pytest.raises`, or say in the name that it passes by not raising",
    "source-text": "an assert searches the text of a repository file for a literal; parse it (ast, a YAML or JSON loader), run it (the DDL on a real database) or call the code instead",
    "echo": "a module constant is compared with the literal it is assigned from and no code runs; assert the behaviour that uses the value, or baseline it as a deliberate change detector with a reason",
}

# Files a test reads as "source": code and configuration. Documents (.md, .txt, .rst) are left to references/test-value.md.
CODE_SUFFIXES = (
    ".py", ".pyi", ".sql", ".yaml", ".yml", ".toml", ".json", ".jsonc", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".go", ".rs", ".java", ".kt", ".scala", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".sh",
    ".bash", ".ps1", ".bat", ".cmd", ".cfg", ".ini", ".xml", ".tf", ".hcl", ".gradle", ".lua", ".r", ".jl", ".dockerfile",
    ".proto", ".graphql", ".gql", ".css", ".scss", ".html", ".vue", ".svelte",
)
CODE_BASENAMES = ("dockerfile", "makefile", "jenkinsfile", "vagrantfile")

# Audit rules: a call or decorator whose final name contains one of these is taken to check something.
CHECKISH = re.compile(
    r"assert|check|verify|expect|raises|warns|fail|ensure|validate|compare|snapshot|approx|confirm|raise|deprecat|wait|"
    r"match_lines|state_machine|simplefilter|filterwarnings|testmod|^eq_$|^ok_$|^exit$",
    re.I,
)
LOOKUP = re.compile(r"get|find|lookup|search|match|which|fetch|retriev|locate|query|resolve|spec", re.I)
NO_FAIL_INTENT = re.compile(
    r"(?:\bnot\b|\b(?:does|do|did|should|would|must|can|could|is|are|was|wo|ca)n'?t\b|\bnever\b|\bwithout\b|\bno\b)[^.\n]{0,50}?"
    r"\b(?:fail|rais|crash|error|exception|throw|break|blow|explode|quit|exit|hang)|"
    r"\bsmoke\b|\b(?:is|are|be) accepted\b|\bcan be\b|\bworks?\b|\bfor coverage\b",
    re.I,
)
# Fixtures of pytest and common plugins that neither check anything nor change the working folder by themselves.
PLAIN_FIXTURES = {
    "self", "cls", "request", "capsys", "capfd", "capsysbinary", "capfdbinary", "caplog", "recwarn", "monkeypatch", "tmp_path",
    "tmp_path_factory", "tmpdir", "tmpdir_factory", "cache", "pytestconfig", "record_property", "record_xml_attribute",
    "record_testsuite_property", "doctest_namespace", "mocker", "freezer", "event_loop", "anyio_backend",
}
PLAIN_BASES = {"object", "TestCase", "IsolatedAsyncioTestCase"}

TEMPISH = re.compile(r"(?:^|_)(?:tmp|temp|scratch|sandbox|out|output|build|dist|work|cache|artifacts?)(?:_|dir|path|file|\d*$)", re.I)
# Files kept for the tests (inputs, golden files, the tests themselves) are not the product's source.
TEST_DATA = re.compile(r"(?:^|/)(?:tests?|testing|testdata|test_data|fixtures?|golden|snapshots?|__snapshots__)/", re.I)
TEST_SIDE = re.compile(r"test|conftest|support|helper|fixture", re.I)
UPPER = re.compile(r"^_?[A-Z][A-Z0-9_]+$")
STR_METHODS = {
    "lower", "upper", "strip", "lstrip", "rstrip", "split", "rsplit", "splitlines", "replace", "casefold", "encode",
    "decode", "expandtabs", "title", "partition", "rpartition", "removeprefix", "removesuffix", "format", "swapcase",
}
SEQ_BUILTINS = {"str", "list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "bytes"}
TEMP_CALLS = {
    "mkdtemp", "mkstemp", "gettempdir", "TemporaryDirectory", "NamedTemporaryFile", "TemporaryFile",
    "SpooledTemporaryFile", "mktemp", "home", "expanduser",
}
PATH_CTORS = {"Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath"}
SEARCH_ATTRS = {"search", "match", "fullmatch", "findall", "finditer"}
SEARCH_METHODS = {"index", "rindex", "find", "rfind", "count"}
PARSERS = {"safe_load", "safe_load_all", "load", "load_all", "full_load", "unsafe_load", "loads", "parse", "fromstring", "literal_eval", "compile", "XML", "parseString"}
# A test "only reads" when every call in it is one of these: a builtin, a function of a module that runs no project
# code, a same-file helper that only reads, or a string, path, regex or container method on a value built that way.
SAFE_BUILTINS = {
    "str", "repr", "len", "sorted", "list", "tuple", "set", "frozenset", "dict", "bool", "int", "float", "bytes", "any", "all",
    "enumerate", "zip", "range", "isinstance", "print", "min", "max", "sum", "reversed", "iter", "next", "abs", "round", "ord", "chr",
}
SAFE_MODULES = {
    "re", "regex", "json", "yaml", "tomllib", "tomli", "toml", "ast", "pathlib", "glob", "fnmatch", "textwrap", "collections",
    "string", "configparser", "csv", "xml", "posixpath", "ntpath", "difflib", "hashlib", "math", "shlex", "tokenize", "keyword",
    "unicodedata", "base64", "binascii", "html",
}
SAFE_DOTTED = {  # modules of which only these names (or what is below these prefixes) are reads
    "os": ("os.path.", "os.walk", "os.listdir", "os.scandir", "os.fspath", "os.sep", "os.linesep"),
    "io": ("io.StringIO", "io.BytesIO", "io.open"),
    "codecs": ("codecs.open", "codecs.decode", "codecs.encode"),
    "urllib": ("urllib.parse.",),
    "pytest": ("pytest.skip", "pytest.fail", "pytest.xfail", "pytest.param"),
}
SAFE_METHODS = STR_METHODS | SEARCH_METHODS | SEARCH_ATTRS | {
    "startswith", "endswith", "join", "isidentifier", "isdigit", "isalpha", "isalnum", "isupper", "islower", "isspace", "zfill",
    "ljust", "rjust", "center", "sub", "subn", "group", "groups", "groupdict", "start", "end", "span", "read_text", "read_bytes",
    "read", "readline", "readlines", "resolve", "absolute", "joinpath", "glob", "rglob", "iterdir", "exists", "is_file", "is_dir",
    "relative_to", "as_posix", "with_suffix", "with_name", "items", "keys", "values", "get", "copy", "union", "intersection",
    "difference", "issubset", "issuperset", "isdisjoint", "add", "append", "extend", "update", "setdefault", "discard", "sort",
}
SETUP = re.compile(r"^set_?up", re.I)
INERT_PARAM = ast.Constant(value=None)  # stands for the argument of a same-file helper: the caller's arguments are checked there
ECHO_WRAPPERS = {"set": set, "frozenset": frozenset, "tuple": tuple, "list": list, "sorted": sorted}
BOOL_WRAPPERS = {"len", "bool", "set", "frozenset", "sorted", "list", "tuple"}
CWD = "\0"  # prefix of a candidate path that is relative to the working folder: never taken for a repository file
MAX_DEPTH = 14


class Temp(Exception):
    """The path leads into a temporary or fixture-provided folder: never repository source."""


class Finding:
    def __init__(self, path: str, name: str, kind: str, detail: str = "") -> None:
        self.path, self.name, self.kind, self.detail = path, name, kind, detail

    @property
    def ident(self) -> str:
        return "%s::%s" % (self.path, self.name)

    def line(self) -> str:
        hint = HINTS[self.kind] + (" (%s)" % self.detail if self.detail else "")
        return "%s: %s: %s" % (self.ident, self.kind, hint)


# ----------------------------------------------------------------------------------------------------------------
# Repository files


class RepoFiles:
    """The files of the repository a test may call source: tracked by git, or (no git) found by walking the folder."""

    SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".ruff_cache", ".pytest_cache"}

    def __init__(self, root: Path, use_git: bool = True) -> None:
        self.root, self.use_git = root, use_git
        self._files: Optional[Set[str]] = None
        self._lines: List[str] = []
        self._cache: Dict[str, bool] = {}
        self._by_module: Optional[Dict[str, List[str]]] = None

    def _load(self) -> None:
        if self._files is not None:
            return
        files: Optional[List[str]] = None
        if self.use_git:
            try:
                done = subprocess.run(
                    ["git", "-C", str(self.root), "ls-files", "-z"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60
                )
                if done.returncode == 0:
                    files = [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]
            except (OSError, subprocess.SubprocessError):
                files = None
        if files is None:
            files = []
            for base, dirs, names in os.walk(str(self.root)):
                dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
                rel = os.path.relpath(base, str(self.root))
                for n in names:
                    files.append(n if rel == "." else (rel + "/" + n).replace(os.sep, "/"))
        self._lines = [f.replace("\\", "/") for f in files]
        self._files = set(self._lines)

    def has(self, pattern: str) -> bool:
        if pattern in self._cache:
            return self._cache[pattern]
        self._load()
        assert self._files is not None
        if not any(c in pattern for c in "*?["):
            found = pattern in self._files
        else:
            rx = re.compile(_glob_regex(pattern))
            found = any(rx.match(f) for f in self._lines)
        self._cache[pattern] = found
        return found

    def module_file(self, dotted: str) -> Optional[str]:
        """The one repository file that is the module `a.b.c` (`.../a/b/c.py` or `.../a/b/c/__init__.py`), or None
        when no file or more than one file fits."""
        if self._by_module is None:
            self._load()
            index: Dict[str, List[str]] = {}
            for f in self._lines:
                if f.endswith(".py"):
                    stem = f[: -len("/__init__.py")] if f.endswith("/__init__.py") else f[:-3]
                    index.setdefault(stem.rsplit("/", 1)[-1], []).append(f)
            self._by_module = index
        parts = dotted.split(".")
        tail = "/".join(parts)
        hits = [
            f for f in self._by_module.get(parts[-1], [])
            if any(f == tail + end or f.endswith("/" + tail + end) for end in (".py", "/__init__.py"))
        ]
        return hits[0] if len(hits) == 1 else None


def _glob_regex(pattern: str) -> str:
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out) + r"\Z"


# ----------------------------------------------------------------------------------------------------------------
# Scopes and bindings


class Binding:
    """What a name was bound to. kind: assign (expr is the value), for and comp (expr is the iterable), with (expr is the
    context), part (expr is a value the name holds a piece of: an unpacked item, the right side of `+=`), import, fixture,
    unknown."""

    __slots__ = ("expr", "scope", "pos", "kind")

    def __init__(self, expr: Optional[ast.AST], scope: Optional["Scope"], pos: Tuple[int, int], kind: str) -> None:
        self.expr, self.scope, self.pos, self.kind = expr, scope, pos, kind


class Scope:
    def __init__(self, parent: Optional["Scope"], flow: bool, file: Optional[str] = None) -> None:
        self.parent, self.flow = parent, flow
        self.file = file if file is not None or parent is None else parent.file  # the file whose code this scope holds
        self.vars: Dict[str, List[Binding]] = {}

    def add(self, name: str, expr: Optional[ast.AST], scope: Optional["Scope"], pos: Tuple[int, int], kind: str) -> None:
        self.vars.setdefault(name, []).append(Binding(expr, scope, pos, kind))

    def lookup(self, name: str, pos: Tuple[int, int]) -> Optional[List[Binding]]:
        s: Optional[Scope] = self
        while s is not None:
            bs = s.vars.get(name)
            if bs is not None:
                if s.flow:
                    before = [b for b in bs if b.pos < pos]
                    if before:
                        last = max(b.pos for b in before)
                        return [b for b in before if b.pos == last]
                return bs
            s = s.parent
        return None


def pos_of(e: ast.AST) -> Tuple[int, int]:
    return (getattr(e, "lineno", 0), getattr(e, "col_offset", 0))


def end_of(e: ast.AST) -> Tuple[int, int]:
    return (getattr(e, "end_lineno", None) or getattr(e, "lineno", 0), getattr(e, "end_col_offset", None) or getattr(e, "col_offset", 0))


def walk_scope(body: Sequence[ast.AST]) -> Iterator[ast.AST]:
    """Every node of a body without entering nested functions, lambdas and classes (their names are yielded)."""
    stack = list(reversed(list(body)))
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(n))))


def body_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """Every node of a function body, nested functions included, decorators and defaults excluded."""
    for stmt in fn.body:  # type: ignore[attr-defined]
        yield from ast.walk(stmt)


def call_name(node: ast.AST) -> str:
    """The final name a call is made through: `f` for `f(...)`, `m` for `a.b.m(...)`."""
    f = node.func if isinstance(node, ast.Call) else node
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")


def root_name(e: ast.AST) -> str:
    """The leftmost name of `a.b(c).d[0]`."""
    while True:
        if isinstance(e, (ast.Attribute, ast.Subscript, ast.Await, ast.Starred)):
            e = e.value
        elif isinstance(e, ast.Call):
            e = e.func
        else:
            return e.id if isinstance(e, ast.Name) else ""


def literal_items(e: ast.AST) -> Optional[List[ast.AST]]:
    if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
        return list(e.elts)
    return None


def open_mode(call: ast.Call) -> Tuple[Optional[ast.AST], Optional[ast.AST]]:
    """(path expression, mode expression) of `open(p, mode)`, `io.open(p, mode)` or `p.open(mode)`; (None, None) for
    any other call."""
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr == "open" and not (isinstance(f.value, ast.Name) and f.value.id in ("io", "codecs", "os", "builtins")):
        path: Optional[ast.AST] = f.value
        rest = list(call.args)
    elif call_name(call) == "open" and call.args:
        path, rest = call.args[0], list(call.args[1:])
    else:
        return None, None
    return path, rest[0] if rest else next((k.value for k in call.keywords if k.arg == "mode"), None)


def writes(mode: Optional[ast.AST]) -> bool:
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax+")


def bind_target(scope: Scope, target: ast.AST, value: Optional[ast.AST], vscope: Scope, pos: Tuple[int, int], kind: str) -> None:
    """Bind the names of an assignment or loop target; a tuple target is paired with literal tuples when it can be (the
    paired element is then bound as a plain value)."""
    if isinstance(target, ast.Name):
        if value is None:
            scope.add(target.id, None, None, pos, "unknown")
        else:
            scope.add(target.id, value, vscope, pos, kind)
    elif isinstance(target, (ast.Tuple, ast.List)):
        n = len(target.elts)
        rows: Optional[List[List[ast.AST]]] = None
        if value is not None:
            if kind in ("for", "comp"):
                items = literal_items(value)
                if items is not None and all(isinstance(i, (ast.Tuple, ast.List)) and len(i.elts) == n for i in items):
                    rows = [list(i.elts) for i in items]  # type: ignore[attr-defined]
            elif kind == "assign":
                items = literal_items(value) if isinstance(value, (ast.Tuple, ast.List)) else None
                if items is not None and len(items) == n and not any(isinstance(i, ast.Starred) for i in items):
                    rows = [list(items)]
        for idx, t in enumerate(target.elts):
            if rows is None or isinstance(t, ast.Starred):
                inner = t.value if isinstance(t, ast.Starred) else t
                bind_target(scope, inner, value, vscope, pos, "part" if value is not None else "unknown")
            else:
                for row in rows:
                    bind_target(scope, t, row[idx], vscope, pos, "assign")
    elif isinstance(target, ast.Starred):
        bind_target(scope, target.value, value, vscope, pos, "part" if value is not None else "unknown")


def collect_bindings(scope: Scope, body: Sequence[ast.AST]) -> None:
    for n in walk_scope(body):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                bind_target(scope, t, n.value, scope, end_of(n), "assign")
        elif isinstance(n, ast.AnnAssign):
            if n.value is not None:
                bind_target(scope, n.target, n.value, scope, end_of(n), "assign")
        elif isinstance(n, ast.AugAssign):
            bind_target(scope, n.target, n.value, scope, end_of(n), "part")
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            bind_target(scope, n.target, n.iter, scope, end_of(n.iter), "for")
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for item in n.items:
                if item.optional_vars is not None:
                    bind_target(scope, item.optional_vars, item.context_expr, scope, end_of(item.context_expr), "with")
        elif isinstance(n, ast.NamedExpr):
            bind_target(scope, n.target, n.value, scope, end_of(n), "assign")
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                name = (a.asname or a.name).split(".")[0]
                if name != "*":
                    scope.add(name, None, None, end_of(n), "import")
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.add(n.name, None, None, end_of(n), "unknown")
        elif isinstance(n, ast.ExceptHandler) and n.name:
            scope.add(n.name, None, None, pos_of(n), "unknown")


def comp_scope(e: ast.AST, parent: Scope) -> Scope:
    s = Scope(parent, flow=False)
    for gen in getattr(e, "generators", []):
        bind_target(s, gen.target, gen.iter, s, (0, 0), "comp")
    return s


# ----------------------------------------------------------------------------------------------------------------
# One parsed test file


def is_fixture(fn: ast.AST) -> Optional[ast.AST]:
    """The `fixture` decorator of a function (`@pytest.fixture`, `@fixture(...)`, `@pytest_asyncio.fixture`), or None."""
    for d in getattr(fn, "decorator_list", []):
        if call_name(d) in ("fixture", "yield_fixture"):
            return d
    return None


def param_names(fn: ast.AST) -> List[str]:
    a = fn.args  # type: ignore[attr-defined]
    return [x.arg for x in list(getattr(a, "posonlyargs", [])) + list(a.args) + list(a.kwonlyargs)]


class FileInfo:
    def __init__(self, relpath: str, tree: ast.Module, lines: Sequence[str] = ()) -> None:
        self.relpath, self.tree, self.lines = relpath, tree, lines
        self.module_scope = Scope(None, flow=False, file=relpath)
        self._refused: Optional[Set[str]] = None
        collect_bindings(self.module_scope, tree.body)
        self.defs: Dict[str, List[ast.AST]] = {}
        self.classes: Dict[str, ast.ClassDef] = {}
        self.fixtures: Dict[str, ast.AST] = {}
        self.imports: Dict[str, Tuple[str, int, Optional[str]]] = {}  # bound name -> (module, level, original name)
        self.patched: Set[str] = set()  # attribute names assigned on some object in this file (`mod.LIMIT = 5`)
        self.usefixtures = any(  # a module-level `pytestmark = pytest.mark.usefixtures(...)` gives every test a fixture
            isinstance(n, (ast.Assign, ast.AnnAssign)) and any(call_name(x) == "usefixtures" for x in ast.walk(n)) for n in tree.body
        )
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.defs.setdefault(n.name, []).append(n)
                if is_fixture(n) is not None:
                    self.fixtures[n.name] = n
            elif isinstance(n, ast.ClassDef):
                self.classes.setdefault(n.name, n)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.imports[a.asname or a.name.split(".")[0]] = (a.name if a.asname else a.name.split(".")[0], 0, None)
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    self.imports[a.asname or a.name] = (n.module or "", n.level, a.name)
            elif isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
                self.patched.add(n.attr)
            elif isinstance(n, ast.Call) and call_name(n) in ("setattr", "delattr") and n.args:
                named = next((a.value for a in n.args[:2] if isinstance(a, ast.Constant) and isinstance(a.value, str)), None)
                self.patched.add(named.rsplit(".", 1)[-1] if named else "*")

    # -- tests --------------------------------------------------------------------------------------------------

    def tests(self) -> Iterator[Tuple[str, ast.AST, Optional[ast.ClassDef]]]:
        """(name, function, class) of every test: `test*` functions at top level and in classes; a fixture is not a test."""
        for n in self.tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test") and is_fixture(n) is None:
                yield n.name, n, None
            elif isinstance(n, ast.ClassDef):
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test") and is_fixture(m) is None:
                        yield "%s::%s" % (n.name, m.name), m, n

    def callees(self, nodes: Iterator[ast.AST]) -> Set[str]:
        out = {call_name(n) for n in nodes if isinstance(n, ast.Call)}
        out.discard("")
        return out

    def refused_callees(self) -> Set[str]:
        """Names called inside a `raises` block anywhere in the file: a test that calls one and asserts nothing is the
        accepting side of a refuse/accept pair, which passes by not raising."""
        if self._refused is None:
            out: Set[str] = set()
            for _, fn, _cls in self.tests():
                for n in body_nodes(fn):
                    if isinstance(n, (ast.With, ast.AsyncWith)) and any(
                        isinstance(i.context_expr, ast.Call) and re.search("raises|warns", call_name(i.context_expr)) for i in n.items
                    ):
                        for stmt in n.body:
                            out |= self.callees(ast.walk(stmt))
            self._refused = out
        return self._refused

    def test_scope(self, fn: ast.AST) -> Scope:
        """The scope of a test: parameters (fixtures, or the literal values of a parametrize), then its own names."""
        scope = Scope(self.module_scope, flow=True)
        values, declared = parametrize_values(fn)
        for p in param_names(fn):
            if p in ("self", "cls"):
                scope.add(p, None, None, (0, 0), "unknown")
            elif p in values:
                for v in values[p]:
                    scope.add(p, v, self.module_scope, (0, 0), "assign")
            elif p in declared:
                scope.add(p, None, None, (0, 0), "unknown")
            else:
                scope.add(p, None, None, (0, 0), "fixture")
        collect_bindings(scope, fn.body)  # type: ignore[attr-defined]
        return scope

    def comments(self, fn: ast.AST) -> str:
        """The comments inside a function, one per line (a `#` inside a string is taken for one: good enough here)."""
        first, last = getattr(fn, "lineno", 1), getattr(fn, "end_lineno", None) or getattr(fn, "lineno", 1)
        out = []
        for line in self.lines[first - 1:last]:
            i = line.find("#")
            if i >= 0:
                out.append(line[i + 1:].strip())
        return "\n".join(out)


def parametrize_values(fn: ast.AST) -> Tuple[Dict[str, List[ast.AST]], Set[str]]:
    """(name -> literal value expressions, every name declared) of `@pytest.mark.parametrize("a,b", [(1, 2), ...])`. A name
    is left out of the values when one of its rows cannot be read as a literal row."""
    out: Dict[str, List[ast.AST]] = {}
    declared: Set[str] = set()
    for d in getattr(fn, "decorator_list", []):
        if not (isinstance(d, ast.Call) and call_name(d) == "parametrize" and len(d.args) >= 2):
            continue
        names_node, values_node = d.args[0], d.args[1]
        if isinstance(names_node, ast.Constant) and isinstance(names_node.value, str):
            names = [x.strip() for x in names_node.value.split(",") if x.strip()]
        elif isinstance(names_node, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) for e in names_node.elts):
            names = [str(e.value) for e in names_node.elts]  # type: ignore[attr-defined]
        else:
            continue
        declared |= set(names)
        items = literal_items(values_node)
        if items is None:
            continue
        rows: Dict[str, List[ast.AST]] = {n: [] for n in names}
        ok = True
        for item in items:
            if isinstance(item, ast.Call) and call_name(item) == "param":
                if len(names) > 1:
                    item = ast.copy_location(ast.Tuple(elts=list(item.args), ctx=ast.Load()), d)
                elif item.args:
                    item = item.args[0]
            if len(names) == 1:
                rows[names[0]].append(item)
            elif isinstance(item, (ast.Tuple, ast.List)) and len(item.elts) == len(names):
                for nm, v in zip(names, item.elts):
                    rows[nm].append(v)
            else:
                ok = False
        if ok:
            for nm, vs in rows.items():
                out.setdefault(nm, []).extend(vs)
    return out, declared


# ----------------------------------------------------------------------------------------------------------------
# Paths and literals


def is_code_path(p: str) -> bool:
    low = p.lower()
    return low.endswith(CODE_SUFFIXES) or low.rsplit("/", 1)[-1] in CODE_BASENAMES


def join_paths(left: Set[str], right: Set[str], sep: bool = True) -> Set[str]:
    """Join candidate paths; the result keeps the anchor of the left side (CWD or the unknown root)."""
    out: Set[str] = set()
    for a in left:
        mark = CWD if a.startswith(CWD) else ""
        a = a[len(mark):]
        for b in right:
            b = b[1:] if b.startswith(CWD) else b
            if ".." in b.split("/"):
                continue
            if not sep:
                out.add(mark + (a + b if a else b.lstrip("/")))  # f"{ROOT}/x": the anchor is a folder
            elif b.startswith("/") or (len(b) > 1 and b[1] == ":"):
                continue  # absolute: not a path inside the repository
            elif not a:
                out.add(mark + b)
            elif not b:
                out.add(mark + a)
            else:
                out.add(mark + a.rstrip("/") + "/" + b.lstrip("/"))
    return out


def parents_of(cands: Optional[Set[str]], levels: int = 1) -> Optional[Set[str]]:
    """The folder `levels` above each candidate; a candidate that would leave the repository (or the working folder) is
    dropped, and None is returned when none is left."""
    if cands is None:
        return None
    out: Set[str] = set()
    for c in cands:
        mark = CWD if c.startswith(CWD) else ""
        parts = [x for x in c[len(mark):].split("/") if x]
        if len(parts) >= levels:
            out.add(mark + "/".join(parts[: len(parts) - levels]))
    return out or None


def lit_value(e: ast.AST, depth: int = 0) -> Any:
    """The value of a literal expression (constants, containers of them, `frozenset(...)`, `+` of two); ValueError when
    the expression is anything else."""
    if depth > 40:
        raise ValueError("too deep")
    if isinstance(e, ast.Constant):
        if e.value is Ellipsis:
            raise ValueError("ellipsis")
        return e.value
    if isinstance(e, ast.UnaryOp) and isinstance(e.op, (ast.USub, ast.UAdd)) and isinstance(e.operand, ast.Constant):
        if not isinstance(e.operand.value, (int, float, complex)) or isinstance(e.operand.value, bool):
            raise ValueError("sign")
        return -e.operand.value if isinstance(e.op, ast.USub) else e.operand.value
    if isinstance(e, ast.Tuple):
        return tuple(lit_value(x, depth + 1) for x in e.elts)
    if isinstance(e, ast.List):
        return [lit_value(x, depth + 1) for x in e.elts]
    if isinstance(e, ast.Set):
        return {lit_value(x, depth + 1) for x in e.elts}
    if isinstance(e, ast.Dict):
        if any(k is None for k in e.keys):
            raise ValueError("unpacking")
        return {lit_value(k, depth + 1): lit_value(v, depth + 1) for k, v in zip(e.keys, e.values)}  # type: ignore[arg-type]
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("set", "frozenset", "tuple", "list") and not e.keywords and len(e.args) <= 1:
        make = {"set": set, "frozenset": frozenset, "tuple": tuple, "list": list}[e.func.id]
        return make(lit_value(e.args[0], depth + 1)) if e.args else make()
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
        a, b = lit_value(e.left, depth + 1), lit_value(e.right, depth + 1)
        if type(a) is type(b) and isinstance(a, (str, bytes, tuple, list)):
            return a + b
    raise ValueError("not a literal")


NOT_LITERAL = object()


def lit_or_none(e: ast.AST) -> Any:
    try:
        return lit_value(e)
    except (ValueError, TypeError):
        return NOT_LITERAL


def static_compare(op: ast.AST, a: Any, b: Any) -> Optional[bool]:
    """The result of `a <op> b` for two literal values, or None when it cannot be told without running code."""
    try:
        if isinstance(op, ast.Eq):
            return bool(a == b)
        if isinstance(op, ast.NotEq):
            return bool(a != b)
        if isinstance(op, ast.In):
            return a in b
        if isinstance(op, ast.NotIn):
            return a not in b
        if isinstance(op, ast.Lt):
            return bool(a < b)
        if isinstance(op, ast.LtE):
            return bool(a <= b)
        if isinstance(op, ast.Gt):
            return bool(a > b)
        if isinstance(op, ast.GtE):
            return bool(a >= b)
        if isinstance(op, (ast.Is, ast.IsNot)):
            singles = (None, True, False)
            if not any(a is s for s in singles) or not any(b is s for s in singles):
                return None
            return (a is b) if isinstance(op, ast.Is) else (a is not b)
    except Exception:  # comparing unlike literals
        return None
    return None


# ----------------------------------------------------------------------------------------------------------------
# Analysis


class Analyzer:
    def __init__(self, root: Path, repo: RepoFiles) -> None:
        self.root, self.repo = root, repo
        self.modules: Dict[str, Optional[FileInfo]] = {}
        self._consts: Dict[str, Dict[str, Any]] = {}
        self._inert: Dict[int, bool] = {}
        self._helpers: Dict[int, bool] = {}

    # -- files -----------------------------------------------------------------------------------------------------

    def module(self, rel: str) -> Optional[FileInfo]:
        if rel not in self.modules:
            self.modules[rel] = None
            parsed = parse_file(self.root / rel, quiet=True)
            if parsed is not None:
                self.modules[rel] = FileInfo(rel, parsed[0], parsed[1])
        return self.modules[rel]

    def load_import(self, fi: FileInfo, module: str, level: int, orig: Optional[str]) -> Optional[FileInfo]:
        """The parsed test-side file an import names, or None (not found, or not in a test-side path)."""
        base = (self.root / fi.relpath).parent
        names = [module + "." + orig if module else orig] if orig else []
        names.append(module)
        for dotted in names:
            parts = dotted.split(".") if dotted else []
            if level > 0:
                up = base
                for _ in range(level - 1):
                    up = up.parent
                anchors = [up]
            else:
                anchors = [base] + [p for p in base.parents if p == self.root or self.root in p.parents]
            for anchor in anchors:
                p = anchor.joinpath(*parts)
                for c in ((p.with_suffix(".py"),) if parts else ()) + (p / "__init__.py",):
                    try:
                        rel = c.resolve().relative_to(self.root).as_posix()
                    except (ValueError, OSError):
                        continue
                    if c.is_file() and TEST_SIDE.search(rel):
                        return self.module(rel)
        return None

    # -- paths ---------------------------------------------------------------------------------------------------

    def ev(self, e: ast.AST, scope: Scope, depth: int = 0) -> Optional[Set[str]]:
        """Candidate paths an expression may denote, or None. A candidate is relative to the repository root when it was
        built from `__file__` ('' is the root), or, with the CWD prefix, to the working folder."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, ast.Constant):
            if isinstance(e.value, str):
                v = e.value.replace("\\", "/")
                while v.startswith("./"):
                    v = v[2:]
                return {CWD + ("" if v == "." else v)}
            return None
        if isinstance(e, ast.JoinedStr):
            acc: Optional[Set[str]] = None
            for part in e.values:
                if isinstance(part, ast.Constant):
                    piece: Optional[Set[str]] = {CWD + str(part.value).replace("\\", "/")}
                elif isinstance(part, ast.FormattedValue):
                    piece = self.ev(part.value, scope, depth + 1)
                else:
                    piece = None
                if piece is None:
                    return None
                acc = piece if acc is None else join_paths(acc, piece, sep=False)
            return acc
        if isinstance(e, ast.Name):
            return self.ev_name(e, scope, depth)
        if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Div, ast.Add)):
            left, right = self.ev(e.left, scope, depth + 1), self.ev(e.right, scope, depth + 1)
            if left is None or right is None:
                return None
            return join_paths(left, right, sep=isinstance(e.op, ast.Div))
        if isinstance(e, ast.Attribute):
            return parents_of(self.ev(e.value, scope, depth + 1)) if e.attr == "parent" else None
        if isinstance(e, ast.Subscript):
            if isinstance(e.value, ast.Attribute) and e.value.attr == "parents":
                k = e.slice
                if isinstance(k, ast.Constant) and isinstance(k.value, int) and not isinstance(k.value, bool) and k.value >= 0:
                    return parents_of(self.ev(e.value.value, scope, depth + 1), k.value + 1)
                return None
            return self.ev(e.value, scope, depth + 1) if isinstance(e.value, ast.Name) else None
        if isinstance(e, ast.IfExp):
            a, b = self.ev(e.body, scope, depth + 1), self.ev(e.orelse, scope, depth + 1)
            return None if a is None or b is None else a | b
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            out: Set[str] = set()
            for x in e.elts:
                r = self.ev(x, scope, depth + 1)
                if r is None:
                    return None
                out |= r
            return out
        if isinstance(e, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self.ev(e.elt, comp_scope(e, scope), depth + 1)
        if isinstance(e, ast.Call):
            return self.ev_call(e, scope, depth)
        return None

    def ev_name(self, e: ast.Name, scope: Scope, depth: int) -> Optional[Set[str]]:
        if e.id == "__file__":
            return {scope.file} if scope.file else None
        if TEMPISH.search(e.id):
            raise Temp()
        bs = scope.lookup(e.id, pos_of(e))
        if bs is None:
            return None  # a name this file does not define: nothing is known about where it points
        out: Set[str] = set()
        for b in bs:
            if b.kind == "import":
                r = self.ev_import(e.id, scope, depth)
                if r is None:
                    return None
                out |= r
            elif b.kind == "fixture":
                raise Temp()  # a folder a fixture hands over is the test's own, whatever its name
            elif b.kind in ("assign", "for", "comp", "with") and b.expr is not None and b.scope is not None:
                r = self.ev(b.expr, b.scope, depth + 1)
                if r is None:
                    return None
                out |= r
            else:
                return None
        return out

    def imported_from(self, name: str, scope: Scope) -> Optional[FileInfo]:
        """The repository file a `from module import NAME` takes NAME from, when it assigns that name at top level."""
        fi = self.modules.get(scope.file or "")
        if fi is None or name not in fi.imports:
            return None
        module, level, orig = fi.imports[name]
        if orig is None or not module and level == 0:
            return None
        other = self.load_import(fi, module, level, None)
        if other is None and level == 0:
            rel = self.repo.module_file(module)
            other = self.module(rel) if rel else None
        return other if other is not None and orig in other.module_scope.vars else None

    def ev_import(self, name: str, scope: Scope, depth: int) -> Optional[Set[str]]:
        """The paths of a constant imported from another file of the repository (`from support import ROOT`), read
        where it is defined; None when the import cannot be followed."""
        other = self.imported_from(name, scope)
        if other is None:
            return None
        fi = self.modules[scope.file or ""]
        assert fi is not None  # imported_from returns None for a file that is not read
        orig = fi.imports[name][2]
        assert orig is not None  # imported_from returns None without an original name
        return self.ev(ast.Name(id=orig, ctx=ast.Load()), other.module_scope, depth + 1)

    def ev_call(self, e: ast.Call, scope: Scope, depth: int) -> Optional[Set[str]]:
        f = e.func
        fname = call_name(e)
        if fname in TEMP_CALLS:
            raise Temp()
        recv = f.value if isinstance(f, ast.Attribute) else None
        args = [self.ev(a, scope, depth + 1) for a in e.args]

        def joined(first: Optional[Set[str]], rest: List[Optional[Set[str]]]) -> Optional[Set[str]]:
            acc = first
            for a in rest:
                if acc is None or a is None:
                    return None
                acc = join_paths(acc, a)
            return acc

        if fname in PATH_CTORS or (fname == "join" and isinstance(recv, (ast.Name, ast.Attribute)) and call_name(recv) in ("path", "posixpath", "ntpath")):
            return joined(args[0], args[1:]) if args else {CWD}
        if fname in ("getcwd", "cwd"):
            return {CWD}
        if fname == "dirname":
            return parents_of(args[0]) if args else None
        if fname in ("abspath", "realpath", "normpath", "fspath", "str") and args:
            return args[0]
        if fname in ("resolve", "absolute", "as_posix") and recv is not None:
            return self.ev(recv, scope, depth + 1)
        if fname == "joinpath" and recv is not None:
            return joined(self.ev(recv, scope, depth + 1), args)
        if fname in ("glob", "rglob", "iglob") and e.args:
            pat = args[0]
            if pat is None:
                return None
            if isinstance(recv, ast.Name) and recv.id == "glob":
                return pat
            base = self.ev(recv, scope, depth + 1) if recv is not None else None
            if base is None:
                return None
            return join_paths(base, join_paths({"**"}, pat) if fname == "rglob" else pat)
        if fname in ("sorted", "list", "tuple", "set", "frozenset", "reversed") and args and recv is None:
            return args[0]
        return None

    def repo_source(self, e: ast.AST, scope: Scope) -> Optional[str]:
        """The repository code or config file a path expression names, or None. Only a path built from `__file__` counts:
        a path relative to the working folder may mean any folder a fixture, a plugin or the code moved into."""
        try:
            cands = self.ev(e, scope)
        except Temp:
            return None
        for c in sorted(cands or ()):
            if c and not c.startswith(CWD) and is_code_path(c) and not TEST_DATA.search(c) and self.repo.has(c):
                return c
        return None

    # -- taint: text that came from a repository source file --------------------------------------------------

    def handle_src(self, e: ast.AST, scope: Scope, fi: FileInfo, depth: int) -> Optional[str]:
        """The source file an `open(...)` handle (or a name bound to one) reads, or None."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, ast.Call):
            path_expr, mode = open_mode(e)
            if path_expr is None or writes(mode):
                return None
            return self.repo_source(path_expr, scope)
        if isinstance(e, ast.Name):
            for b in scope.lookup(e.id, pos_of(e)) or []:
                if b.kind in ("assign", "with") and b.expr is not None and b.scope is not None:
                    r = self.handle_src(b.expr, b.scope, fi, depth + 1)
                    if r:
                        return r
        return None

    def tainted(self, e: ast.AST, scope: Scope, fi: FileInfo, depth: int = 0) -> Optional[str]:
        """The repository source file whose text this expression holds, or None."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, ast.Name):
            for b in scope.lookup(e.id, pos_of(e)) or []:
                if b.expr is None or b.scope is None:
                    continue
                if b.kind == "assign":
                    r = self.tainted(b.expr, b.scope, fi, depth + 1)
                elif b.kind in ("for", "comp"):
                    r = self.tainted(b.expr, b.scope, fi, depth + 1) or self.handle_src(b.expr, b.scope, fi, depth + 1)
                else:
                    r = None
                if r:
                    return r
            return None
        if isinstance(e, ast.Subscript):
            return self.tainted(e.value, scope, fi, depth + 1)
        if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.Mod)):
            return self.tainted(e.left, scope, fi, depth + 1) or self.tainted(e.right, scope, fi, depth + 1)
        if isinstance(e, ast.IfExp):
            return self.tainted(e.body, scope, fi, depth + 1) or self.tainted(e.orelse, scope, fi, depth + 1)
        if isinstance(e, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self.tainted(e.elt, comp_scope(e, scope), fi, depth + 1)
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            for x in e.elts:
                r = self.tainted(x, scope, fi, depth + 1)
                if r:
                    return r
            return None
        if isinstance(e, ast.Call):
            return self.tainted_call(e, scope, fi, depth)
        return None

    def tainted_call(self, e: ast.Call, scope: Scope, fi: FileInfo, depth: int) -> Optional[str]:
        f = e.func
        if isinstance(f, ast.Attribute):
            if f.attr in ("read_text", "read_bytes"):
                return self.repo_source(f.value, scope)
            if f.attr in ("read", "readlines", "readline"):
                return self.handle_src(f.value, scope, fi, depth + 1)
            if f.attr in STR_METHODS:
                r = self.tainted(f.value, scope, fi, depth + 1)
                if r:
                    return r
            if f.attr == "join" and e.args:
                r = self.tainted(e.args[0], scope, fi, depth + 1)
                if r:
                    return r
        if isinstance(f, ast.Name) and f.id in SEQ_BUILTINS and e.args:
            r = self.tainted(e.args[0], scope, fi, depth + 1) or (
                self.handle_src(e.args[0], scope, fi, depth + 1) if f.id in ("list", "tuple", "iter") else None
            )
            if r:
                return r
        name = call_name(e)
        if name and name in fi.defs and depth < 4:
            return self.tainted_helper(e, name, scope, fi, depth)
        return None

    def tainted_helper(self, call: ast.Call, name: str, scope: Scope, fi: FileInfo, depth: int) -> Optional[str]:
        for d in fi.defs.get(name, []):
            hs = Scope(fi.module_scope, flow=True)
            params = [a.arg for a in d.args.args]  # type: ignore[attr-defined]
            offset = 1 if params[:1] in (["self"], ["cls"]) and isinstance(call.func, ast.Attribute) else 0
            bound: Set[str] = set()
            for i, a in enumerate(call.args):
                if isinstance(a, ast.Starred) or i + offset >= len(params):
                    break
                hs.add(params[i + offset], a, scope, (0, 0), "assign")
                bound.add(params[i + offset])
            for k in call.keywords:
                if k.arg is not None and k.arg in params:
                    hs.add(k.arg, k.value, scope, (0, 0), "assign")
                    bound.add(k.arg)
            defaults = d.args.defaults  # type: ignore[attr-defined]
            for p, dv in zip(params[len(params) - len(defaults):], defaults):
                if p not in bound:
                    hs.add(p, dv, fi.module_scope, (0, 0), "assign")
                    bound.add(p)
            for p in params:
                if p not in bound:
                    hs.add(p, None, None, (0, 0), "unknown")
            collect_bindings(hs, d.body)  # type: ignore[attr-defined]
            for n in walk_scope(d.body):  # type: ignore[attr-defined]
                if isinstance(n, ast.Return) and n.value is not None:
                    r = self.tainted(n.value, hs, fi, depth + 2)
                    if r:
                        return r
        return None

    # -- blocking: source-text ------------------------------------------------------------------------------------

    def needle(self, e: ast.AST, scope: Scope, depth: int = 0) -> bool:
        """True when the expression is a text literal, or resolves to text literals only (a loop over a literal tuple, a
        parametrize value, a module constant, an f-string of those)."""
        if depth > MAX_DEPTH:
            return False
        if isinstance(e, ast.Constant):
            return isinstance(e.value, (str, bytes))
        if isinstance(e, ast.JoinedStr):
            return all(isinstance(p, ast.Constant) or (isinstance(p, ast.FormattedValue) and self.needle(p.value, scope, depth + 1)) for p in e.values)
        if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.Mod)):
            return self.needle(e.left, scope, depth + 1) and self.needle(e.right, scope, depth + 1)
        if isinstance(e, ast.Tuple):
            return bool(e.elts) and all(self.needle(x, scope, depth + 1) for x in e.elts)
        if isinstance(e, ast.Call):
            f = e.func
            if isinstance(f, ast.Attribute) and f.attr == "escape" and isinstance(f.value, ast.Name) and f.value.id == "re" and len(e.args) == 1:
                return self.needle(e.args[0], scope, depth + 1)
            if isinstance(f, ast.Attribute) and f.attr in STR_METHODS and not e.keywords:
                return self.needle(f.value, scope, depth + 1) and all(self.needle(a, scope, depth + 1) for a in e.args)
            return False
        if isinstance(e, ast.Name):
            bs = scope.lookup(e.id, pos_of(e))
            if not bs:
                return False
            for b in bs:
                if b.expr is None or b.scope is None:
                    return False
                if b.kind == "assign":
                    if not self.needle(b.expr, b.scope, depth + 1):
                        return False
                elif b.kind in ("for", "comp"):
                    items = self.sequence(b.expr, b.scope, depth + 1)
                    if not items or not all(self.needle(x, s, depth + 1) for x, s in items):
                        return False
                else:
                    return False
            return True
        return False

    def sequence(self, e: ast.AST, scope: Scope, depth: int) -> Optional[List[Tuple[ast.AST, Scope]]]:
        """The elements of a literal list, tuple or set, also behind a name or sorted()/list()/tuple(); None otherwise."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            return None if any(isinstance(x, ast.Starred) for x in e.elts) else [(x, scope) for x in e.elts]
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("sorted", "list", "tuple", "set", "reversed") and len(e.args) == 1:
            return self.sequence(e.args[0], scope, depth + 1)
        if isinstance(e, ast.Name):
            bs = scope.lookup(e.id, pos_of(e)) or []
            if len(bs) == 1 and bs[0].kind == "assign" and bs[0].expr is not None and bs[0].scope is not None:
                return self.sequence(bs[0].expr, bs[0].scope, depth + 1)
        return None

    def pattern(self, e: ast.AST, scope: Scope) -> bool:
        """A compiled pattern made from a literal: a name bound to `re.compile("...")`, or that call itself."""
        if isinstance(e, ast.Call):
            return call_name(e) == "compile" and bool(e.args) and self.needle(e.args[0], scope)
        if isinstance(e, ast.Name):
            bs = scope.lookup(e.id, pos_of(e)) or []
            return bool(bs) and all(b.kind == "assign" and b.expr is not None and b.scope is not None and self.pattern(b.expr, b.scope) for b in bs)
        return False

    def search_src(self, e: ast.AST, scope: Scope, fi: FileInfo) -> Optional[str]:
        """The source file when the expression searches its text for a literal: `LIT in text`, `text.index(LIT)`,
        `re.search(LIT, text)`, `compiled.search(text)`."""
        if isinstance(e, ast.Compare):
            if len(e.ops) == 1 and isinstance(e.ops[0], (ast.In, ast.NotIn)) and self.needle(e.left, scope):
                return self.tainted(e.comparators[0], scope, fi)
            return None
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute):
            attr, recv = e.func.attr, e.func.value
            if attr in SEARCH_METHODS and e.args and self.needle(e.args[0], scope):
                return self.tainted(recv, scope, fi)
            if attr in SEARCH_ATTRS:
                if isinstance(recv, ast.Name) and recv.id in ("re", "regex"):
                    if len(e.args) >= 2 and self.needle(e.args[0], scope):
                        return self.tainted(e.args[1], scope, fi)
                elif e.args and self.pattern(recv, scope):
                    return self.tainted(e.args[0], scope, fi)
        return None

    def safe_module_name(self, e: ast.AST, scope: Scope, fi: FileInfo) -> Optional[str]:
        """`re.search` for a dotted name whose root is an import of a module that runs no project code; None otherwise."""
        parts: List[str] = []
        base = e
        while isinstance(base, ast.Attribute):
            parts.append(base.attr)
            base = base.value
        if not isinstance(base, ast.Name):
            return None
        bs = scope.lookup(base.id, pos_of(base))
        here = self.modules.get(scope.file or "") or fi
        if not bs or any(b.kind != "import" for b in bs) or base.id not in here.imports:
            return None
        module, level, orig = here.imports[base.id]
        if level:
            return None
        full = ".".join([x for x in (module, orig) if x] + parts[::-1])
        top = full.split(".")[0]
        if top in SAFE_DOTTED:
            return full if any(full == x or (x.endswith(".") and full.startswith(x)) for x in SAFE_DOTTED[top]) else None
        return full if top in SAFE_MODULES else None

    def inert(self, e: ast.AST, scope: Scope, fi: FileInfo, depth: int = 0) -> bool:
        """True when evaluating the expression runs no code of the project: a literal, a name bound to such values, a
        read call (see read_call), and operators, subscripts, attributes and containers of those."""
        if depth > 3 * MAX_DEPTH:
            return False
        key = id(e)
        if key in self._inert:
            return self._inert[key]
        self._inert[key] = False  # while it is being worked out: a value defined through itself is not inert
        result = self._inert[key] = self.inert_value(e, scope, fi, depth)
        return result

    def inert_value(self, e: ast.AST, scope: Scope, fi: FileInfo, depth: int) -> bool:
        if isinstance(e, ast.Constant):
            return True
        if isinstance(e, ast.Name):
            if e.id == "__file__":
                return True
            bs = scope.lookup(e.id, pos_of(e))
            if bs is None:
                return e.id in SAFE_BUILTINS
            for b in bs:
                if b.kind == "import":
                    other = self.imported_from(e.id, scope)
                    if other is None:
                        return False
                    orig = self.modules[scope.file or ""].imports[e.id][2]  # type: ignore[union-attr]
                    if not all(x.expr is not None and x.scope is not None and x.kind in ("assign", "part") and self.inert(x.expr, x.scope, other, depth + 1)
                               for x in other.module_scope.vars[orig or ""]):
                        return False
                elif b.kind in ("assign", "for", "comp", "with", "part") and b.expr is not None and b.scope is not None:
                    if not self.inert(b.expr, b.scope, fi, depth + 1):
                        return False
                else:
                    return False  # a fixture, a function, a name bound in a way this scan does not read
            return True
        if isinstance(e, ast.Attribute):
            return self.safe_module_name(e, scope, fi) is not None or self.inert(e.value, scope, fi, depth + 1)
        if isinstance(e, ast.Call):
            return self.read_call(e, scope, fi, depth + 1)
        if isinstance(e, (ast.Lambda, ast.Await, ast.Yield, ast.YieldFrom)):
            return False
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            scope = comp_scope(e, scope)
        for c in ast.iter_child_nodes(e):
            parts = [c] if isinstance(c, ast.expr) else list(ast.iter_child_nodes(c)) if isinstance(c, ast.comprehension) else []
            if not all(self.inert(x, scope, fi, depth + 1) for x in parts if isinstance(x, ast.expr)):
                return False
        return True

    def read_call(self, n: ast.Call, scope: Scope, fi: FileInfo, depth: int = 0) -> bool:
        """True when the call only reads: a builtin, a function of a module that runs no project code, `open` for reading,
        a same-file helper that only reads, or a string, path, regex or container method on an inert value; and every
        argument is inert too (a function of the project handed to `sorted(key=...)` or `re.sub` would run)."""
        f = n.func
        if call_name(n) == "open":
            path, mode = open_mode(n)
            if path is None or not (mode is None or (isinstance(mode, ast.Constant) and not writes(mode))):
                return False
            if isinstance(f, ast.Attribute):
                ok = self.safe_module_name(f, scope, fi) is not None or self.inert(f.value, scope, fi, depth + 1)
            else:
                ok = scope.lookup("open", pos_of(f)) is None
        elif isinstance(f, ast.Name):
            bs = scope.lookup(f.id, pos_of(f))
            here = self.modules.get(scope.file or "") or fi
            if bs is None:
                ok = f.id in SAFE_BUILTINS
            elif all(b.kind == "import" for b in bs):
                ok = self.safe_module_name(f, scope, fi) is not None
            else:
                ok = f.id in here.defs and all(self.helper_reads_only(d, here, depth) for d in here.defs[f.id])
        elif isinstance(f, ast.Attribute):
            ok = self.safe_module_name(f, scope, fi) is not None or (f.attr in SAFE_METHODS and self.inert(f.value, scope, fi, depth + 1))
        else:
            ok = False
        return ok and all(self.inert(a, scope, fi, depth + 1) for a in list(n.args) + [k.value for k in n.keywords])

    def helper_reads_only(self, d: ast.AST, fi: FileInfo, depth: int) -> bool:
        key = id(d)
        if key not in self._helpers:
            self._helpers[key] = False  # a helper that calls itself is not followed
            if depth <= 3 * MAX_DEPTH and not isinstance(d, ast.AsyncFunctionDef):
                hs = Scope(fi.module_scope, flow=True)
                for p in param_names(d):
                    hs.add(p, INERT_PARAM, hs, (0, 0), "assign")
                collect_bindings(hs, d.body)  # type: ignore[attr-defined]
                self._helpers[key] = self.calls_only_read(d, hs, fi, depth + 1)
        return self._helpers[key]

    def calls_only_read(self, fn: ast.AST, scope: Scope, fi: FileInfo, depth: int) -> bool:
        """True when every call in the body is a read call and nothing is awaited, yielded or defined in it."""
        stack: List[Tuple[ast.AST, Scope]] = [(stmt, scope) for stmt in fn.body]  # type: ignore[attr-defined]
        while stack:
            n, sc = stack.pop()
            if isinstance(n, (ast.Await, ast.Yield, ast.YieldFrom, ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.AsyncFor, ast.AsyncWith)):
                return False
            if isinstance(n, ast.Call) and not self.read_call(n, sc, fi, depth):
                return False
            if isinstance(n, ast.With) and not all(isinstance(i.context_expr, ast.Call) for i in n.items):
                return False  # entering an object of the project runs its code
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                sc = comp_scope(n, sc)
            stack.extend((c, sc) for c in ast.iter_child_nodes(n))
        return True

    def reads_only(self, fn: ast.AST, fi: FileInfo, cls: Optional[ast.ClassDef], scope: Scope) -> bool:
        """True when the test runs nothing but reads: it takes no fixture that could do work for it, its class has no
        setup and no base this scan does not read, and every call in its body is a read call."""
        declared = parametrize_values(fn)[1]
        if fi.usefixtures or any(p not in PLAIN_FIXTURES and p not in declared for p in param_names(fn)):
            return False
        marked = list(getattr(fn, "decorator_list", []))
        if cls is not None:
            if any(call_name(b) not in PLAIN_BASES for b in cls.bases):
                return False
            if any(isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and (SETUP.match(m.name) or is_fixture(m) is not None) for m in cls.body):
                return False
            marked += list(cls.decorator_list) + [m for m in cls.body if isinstance(m, (ast.Assign, ast.AnnAssign))]
        if any(call_name(x) == "usefixtures" for m in marked for x in ast.walk(m)):
            return False
        return self.calls_only_read(fn, scope, fi, 0)

    def assert_searches(self, test: ast.AST, scope: Scope, fi: FileInfo) -> List[str]:
        """The source files an assert condition searches as text, where the search is the condition itself: the whole
        test, a part of and/or/not, an element of any()/all(), or one side of a comparison with literals."""
        found: List[str] = []
        stack: List[Tuple[ast.AST, Scope]] = [(test, scope)]
        while stack:
            e, sc = stack.pop()
            if isinstance(e, ast.BoolOp):
                stack.extend((v, sc) for v in e.values)
            elif isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.Not):
                stack.append((e.operand, sc))
            elif isinstance(e, ast.NamedExpr):
                stack.append((e.value, sc))
            elif isinstance(e, ast.Compare) and not (len(e.ops) == 1 and isinstance(e.ops[0], (ast.In, ast.NotIn))):
                operands = [e.left] + list(e.comparators)
                if all(self.inert(o, sc, fi) for o in operands):
                    stack.extend((o, sc) for o in operands)
            elif isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("any", "all") and len(e.args) == 1 and isinstance(
                e.args[0], (ast.GeneratorExp, ast.ListComp, ast.SetComp)
            ):
                stack.append((e.args[0].elt, comp_scope(e.args[0], sc)))
            elif isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in BOOL_WRAPPERS and len(e.args) == 1 and not e.keywords:
                stack.append((e.args[0], sc))
            else:
                src = self.search_src(e, sc, fi)
                if src:
                    found.append(src)
        return found

    def source_text(self, fn: ast.AST, fi: FileInfo, cls: Optional[ast.ClassDef]) -> Optional[Tuple[str, int]]:
        scope = fi.test_scope(fn)
        found: List[Tuple[int, str]] = []
        for n in walk_scope(fn.body):  # type: ignore[attr-defined]
            if isinstance(n, ast.Assert):
                found.extend((n.lineno, src) for src in self.assert_searches(n.test, scope, fi))
        if not found:
            return None
        # A test that also parses the same file searches its text beside the real check.
        parsed: Set[str] = set()
        for n in walk_scope(fn.body):  # type: ignore[attr-defined]
            if isinstance(n, ast.Call) and call_name(n) in PARSERS and n.args:
                src = self.tainted(n.args[0], scope, fi) or self.handle_src(n.args[0], scope, fi, 0)
                if src:
                    parsed.add(src)
        found = sorted(x for x in found if x[1] not in parsed)
        # A test that runs anything but reads may have produced or changed what it reads, or guards its own input.
        if not found or not self.reads_only(fn, fi, cls, scope):
            return None
        return found[0][1], found[0][0]

    # -- blocking: constant-assert, echo ---------------------------------------------------------------------------

    def constant_assert(self, fn: ast.AST, fi: FileInfo, cls: Optional[ast.ClassDef], name: str) -> Optional[int]:
        """The line of an assert on a constant. Two forms:
        a mistake, wherever it stands: `assert (cond, "message")` and `assert "text", detail` were meant to compare;
        a marker (`assert True`, `assert 1`, `assert 1, "note"`, `assert "reached"`) in the test's own body, when it is all the test has: no
        other assert, no raise and nothing else that may check (`if ok: assert True` / `else: assert False` can fail)."""
        marker: Optional[int] = None
        others = False
        own = {id(n) for n in walk_scope(fn.body) if isinstance(n, ast.Assert)}  # type: ignore[attr-defined]
        for n in body_nodes(fn):
            if not isinstance(n, ast.Assert):
                continue
            t = n.test
            constant = isinstance(t, ast.Constant) and bool(t.value)
            if (isinstance(t, ast.Tuple) and t.elts) or (constant and isinstance(t.value, (str, bytes)) and n.msg is not None):  # type: ignore[attr-defined]
                return n.lineno
            if not constant:
                others = True
            elif id(n) in own and marker is None:
                marker = n.lineno
        if marker is None or others or self.has_check(fn, fi, cls) or self.checked_elsewhere(fn, fi, name):
            return None
        return marker

    def module_consts(self, rel: str) -> Dict[str, Any]:
        """name -> literal value for the names a module assigns exactly once, at top level, from a literal."""
        if rel in self._consts:
            return self._consts[rel]
        out: Dict[str, Any] = {}
        self._consts[rel] = out
        parsed = parse_file(self.root / rel, quiet=True)
        if parsed is None:
            return out
        tree = parsed[0]
        stores: Dict[str, int] = {}
        changed: Set[str] = set()  # names the module calls a method on, assigns into, or hands to a function
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                if isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                    changed.add(n.func.value.id)
                if not (isinstance(n.func, ast.Name) and n.func.id in SAFE_BUILTINS):
                    changed |= {a.id for a in list(n.args) + [k.value for k in n.keywords] if isinstance(a, ast.Name)}
            elif isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)) and isinstance(n.value, ast.Name):
                changed.add(n.value.id)
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                stores[n.id] = stores.get(n.id, 0) + 1
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    if a.name == "*":
                        return out  # a star import may rebind anything
                    bound = (a.asname or a.name).split(".")[0]
                    stores[bound] = stores.get(bound, 0) + 1
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                stores[n.name] = stores.get(n.name, 0) + 1
            elif isinstance(n, ast.Global):
                for g in n.names:
                    stores[g] = stores.get(g, 0) + 2
            elif isinstance(n, ast.Call) and call_name(n) in ("globals", "vars", "setattr", "exec"):
                return out  # the module may assign names in ways this scan cannot follow
        for n in tree.body:
            target = value = None
            if isinstance(n, ast.Assign) and len(n.targets) == 1:
                target, value = n.targets[0], n.value
            elif isinstance(n, ast.AnnAssign):
                target, value = n.target, n.value
            if isinstance(target, ast.Name) and value is not None and stores.get(target.id) == 1:
                v = lit_or_none(value)
                mutable = isinstance(v, (list, dict, set)) or (isinstance(v, tuple) and any(isinstance(x, (list, dict, set)) for x in v))
                if v is not NOT_LITERAL and not (mutable and (not v or target.id in changed)):
                    out[target.id] = v
        return out

    def const_value(self, e: ast.AST, fi: FileInfo, scope: Scope) -> Tuple[Any, str]:
        """(value, where) of `MODULE.UPPER_NAME`, also through set(), sorted() ...; (NOT_LITERAL, '') for anything else."""
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ECHO_WRAPPERS and len(e.args) == 1 and not e.keywords:
            v, where = self.const_value(e.args[0], fi, scope)
            if v is NOT_LITERAL:
                return v, ""
            try:
                return ECHO_WRAPPERS[e.func.id](v), where
            except TypeError:
                return NOT_LITERAL, ""
        parts: List[str] = []
        base = e
        while isinstance(base, ast.Attribute):
            parts.append(base.attr)
            base = base.value
        if not parts or not isinstance(base, ast.Name) or not UPPER.match(parts[0]) or base.id not in fi.imports:
            return NOT_LITERAL, ""
        bs = scope.lookup(base.id, pos_of(base)) or []
        if not bs or any(b.kind != "import" for b in bs):
            return NOT_LITERAL, ""
        name = parts[0]
        if name in fi.patched or "*" in fi.patched:
            return NOT_LITERAL, ""
        module, level, orig = fi.imports[base.id]
        dotted = ".".join([x for x in [module, orig] if x] + parts[:0:-1])
        if level > 0:
            folder = Path(fi.relpath).parent
            for _ in range(level - 1):
                folder = folder.parent
            stem = (folder / dotted.replace(".", "/")).as_posix()
            rel = next((c for c in (stem + ".py", stem + "/__init__.py") if self.repo.has(c)), None)
        else:
            rel = self.repo.module_file(dotted) if dotted else None
        if rel is None:
            return NOT_LITERAL, ""
        consts = self.module_consts(rel)
        if name not in consts:
            return NOT_LITERAL, ""
        return consts[name], "%s assigns %s that literal" % (rel, name)

    def echo_true(self, t: ast.AST, fi: FileInfo, scope: Scope) -> Optional[str]:
        """Where the constant lives when the condition compares a module constant with a literal and is true by reading
        the two literals; None otherwise."""
        if isinstance(t, ast.BoolOp) and isinstance(t.op, ast.And):
            wheres = [self.echo_true(v, fi, scope) for v in t.values]
            return wheres[0] if wheres and all(wheres) else None
        if not (isinstance(t, ast.Compare) and len(t.ops) == 1):
            return None
        left, right = t.left, t.comparators[0]
        lv, lw = self.const_value(left, fi, scope)
        rv, rw = self.const_value(right, fi, scope)
        if (lv is NOT_LITERAL) == (rv is NOT_LITERAL):
            return None  # no constant, or two of them
        if lv is NOT_LITERAL:
            lv = lit_or_none(left)
        else:
            rv = lit_or_none(right)
        if lv is NOT_LITERAL or rv is NOT_LITERAL:
            return None
        return (lw or rw) if static_compare(t.ops[0], lv, rv) is True else None

    def echo(self, fn: ast.AST, fi: FileInfo) -> Optional[str]:
        asserts = [n for n in body_nodes(fn) if isinstance(n, ast.Assert)]
        if not asserts:
            return None
        for n in body_nodes(fn):
            if isinstance(n, ast.Call):
                if not (isinstance(n.func, ast.Name) and n.func.id in ECHO_WRAPPERS):
                    return None
            elif isinstance(n, (ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.Try, ast.Await, ast.Yield, ast.YieldFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return None
        scope = fi.test_scope(fn)
        wheres = [self.echo_true(a.test, fi, scope) for a in asserts]
        return wheres[0] if all(wheres) else None

    # -- audit: no-assert, weak-assert -----------------------------------------------------------------------------

    def has_check(self, fn: ast.AST, fi: FileInfo, cls: Optional[ast.ClassDef] = None, depth: int = 0, seen: Optional[Set[int]] = None) -> bool:
        """True when the function can fail on a wrong result besides its own asserts: raise, raises/warns, a check-like call,
        check=True, a call of a fixture, or a helper (same file, test-side module, base class) that does one of these."""
        seen = seen if seen is not None else set()
        if id(fn) in seen or depth > 3:
            return False
        seen.add(id(fn))
        params = set(param_names(fn)) - {"self", "cls"}
        for n in body_nodes(fn):
            if isinstance(n, ast.Raise):
                return True
            if isinstance(n, ast.Assert) and depth > 0:
                return True
            if isinstance(n, ast.Call):
                name = call_name(n)
                if name and CHECKISH.search(name):
                    return True
                if any(k.arg and CHECKISH.search(k.arg) and not (isinstance(k.value, ast.Constant) and k.value.value is False) for k in n.keywords):
                    return True
                if isinstance(n.func, ast.Name) and n.func.id in params:
                    return True  # a fixture called like a function: it may check
                if self.call_checks(n, name, fi, cls, depth, seen):
                    return True
        return False

    def call_checks(self, call: ast.Call, name: str, fi: FileInfo, cls: Optional[ast.ClassDef], depth: int, seen: Set[int]) -> bool:
        if not name:
            return False
        f = call.func
        targets: List[Tuple[ast.AST, FileInfo]] = [(d, fi) for d in fi.defs.get(name, [])]
        if not targets:
            if isinstance(f, ast.Name) and f.id in fi.imports:
                mod, level, orig = fi.imports[f.id]
                other = self.load_import(fi, mod, level, orig)
                if other is not None:
                    targets = [(d, other) for d in other.defs.get(orig or f.id, [])]
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in fi.imports:
                mod, level, orig = fi.imports[f.value.id]
                other = self.load_import(fi, mod, level, orig)
                if other is not None:
                    targets = [(d, other) for d in other.defs.get(f.attr, [])]
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("self", "cls") and cls is not None:
                inherited = self.inherited(name, cls, fi, 0)
                if inherited is None:
                    return True  # a method of a base class this scan cannot read: it may check
                targets = inherited
        return any(self.has_check(d, owner, None, depth + 1, seen) for d, owner in targets)

    def inherited(self, name: str, cls: ast.ClassDef, fi: FileInfo, depth: int) -> Optional[List[Tuple[ast.AST, FileInfo]]]:
        """The definitions of a method in the base classes, or None when a base cannot be read."""
        out: List[Tuple[ast.AST, FileInfo]] = []
        for b in cls.bases:
            base = call_name(b)
            if base in ("object", ""):
                continue
            owner: Optional[FileInfo] = fi if base in fi.classes else None
            if owner is None and root_name(b) in fi.imports:
                mod, level, orig = fi.imports[root_name(b)]
                owner = self.load_import(fi, mod, level, orig)
            node = owner.classes.get(base) if owner is not None else None
            if owner is None or node is None or depth > 3:
                return None
            found = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name == name]
            if found:
                out.extend((m, owner) for m in found)
            else:
                deeper = self.inherited(name, node, owner, depth + 1)
                if deeper is None:
                    return None
                out.extend(deeper)
        return out

    def checked_elsewhere(self, fn: ast.AST, fi: FileInfo, name: str) -> bool:
        """What a test function alone shows of a check done around it: a decorator, a returned value, a fixture object."""
        for d in getattr(fn, "decorator_list", []):
            for n in ast.walk(d):
                word = n.id if isinstance(n, ast.Name) else (n.attr if isinstance(n, ast.Attribute) else "")
                if word and (CHECKISH.search(word) or word in ("given", "skip", "skipif", "xfail")):
                    return True
        declared = parametrize_values(fn)[1]
        params = set(param_names(fn))
        fixtures = params - PLAIN_FIXTURES - declared
        for n in walk_scope(fn.body):  # type: ignore[attr-defined]
            value = None
            targets: List[ast.AST] = []
            if isinstance(n, ast.Return) and n.value is not None and not (isinstance(n.value, ast.Constant) and n.value.value is None):
                return True  # a plugin compares what the test returns
            if isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    c = item.context_expr
                    if (isinstance(c, ast.Name) and c.id in params) or root_name(c) in fixtures or root_name(c) == "pytest":
                        return True
                    if item.optional_vars is not None and root_name(c) in fixtures:
                        targets.append(item.optional_vars)
                        value = c
            elif isinstance(n, ast.Assign):
                targets.extend(n.targets)
                value = n.value
            elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value is not None:
                targets.append(n.target)
                value = n.value
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                targets.append(n.target)
                value = n.iter
            if value is not None and root_name(value) in fixtures:
                fixtures |= {x.id for t in targets for x in ast.walk(t) if isinstance(x, ast.Name)}
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and root_name(n.func.value) in fixtures:
                return True  # a method of a fixture object, or of what it returned, may assert
            if isinstance(n, ast.Call) and call_name(n) in ("skip", "xfail", "importorskip"):
                return True
        text = "%s\n%s\n%s" % (name.rsplit("::", 1)[-1].replace("_", " "), ast.get_docstring(fn) or "", fi.comments(fn))  # type: ignore[arg-type]
        return bool(NO_FAIL_INTENT.search(text))

    def weak(self, a: ast.Assert, fn: ast.AST, scope: Scope) -> bool:
        """True for `assert x is not None` where x is the direct result of a call that is not a lookup and is not used again."""
        t = a.test
        if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
            c, wanted = t.operand, ast.Is
        else:
            c, wanted = t, ast.IsNot
        if not (isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.ops[0], wanted)):
            return False
        if not (isinstance(c.comparators[0], ast.Constant) and c.comparators[0].value is None):
            return False
        subject = c.left
        if isinstance(subject, ast.Name):
            after = end_of(a)
            if any(isinstance(n, ast.Name) and n.id == subject.id and isinstance(n.ctx, ast.Load) and pos_of(n) > after for n in body_nodes(fn)):
                return False  # a narrowing before the real use
            bs = scope.lookup(subject.id, pos_of(subject)) or []
            calls = [b.expr for b in bs if b.kind == "assign" and isinstance(b.expr, ast.Call)]
            return len(calls) == len(bs) > 0 and not any(LOOKUP.search(call_name(x)) for x in calls)
        return isinstance(subject, ast.Call) and not LOOKUP.search(call_name(subject))

    def audit(self, fn: ast.AST, fi: FileInfo, cls: Optional[ast.ClassDef], name: str) -> Optional[str]:
        asserts = [n for n in body_nodes(fn) if isinstance(n, ast.Assert)]
        if asserts:
            scope = fi.test_scope(fn)
            if not all(self.weak(a, fn, scope) for a in asserts):
                return None
            kind = "weak-assert"
        else:
            kind = "no-assert"
        if self.has_check(fn, fi, cls) or self.checked_elsewhere(fn, fi, name):
            return None
        if kind == "no-assert" and ("bench" in fi.relpath.lower() or fi.callees(body_nodes(fn)) & fi.refused_callees()):
            return None  # a benchmark measures; the accepting side of a refuse/accept pair passes by not raising
        return kind


# ----------------------------------------------------------------------------------------------------------------
# Scan, baseline, CLI


def parse_file(path: Path, quiet: bool = False) -> Optional[Tuple[ast.Module, List[str]]]:
    """(tree, lines) of a Python file read as bytes, so a UTF-8 BOM and a PEP 263 coding line are honoured; None with a
    warning when the file cannot be read or parsed by this interpreter."""
    try:
        raw = path.read_bytes()
        tree = ast.parse(raw, filename=str(path))
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError) as e:
        if not quiet:
            print("warning: %s not scanned (%s: %s)" % (path, type(e).__name__, e), file=sys.stderr)
        return None
    try:
        encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
        lines = raw.decode(encoding, "replace").splitlines()
    except (SyntaxError, LookupError):
        lines = []
    return tree, lines


class Scan:
    def __init__(self) -> None:
        self.findings: List[Finding] = []
        self.scanned: Set[str] = set()  # files that were parsed
        self.skipped: Set[Tuple[str, str]] = set()  # (file, test) the scan gave up on
        self.names: Dict[str, Set[str]] = {}  # file -> test names (`function`, `Class::method`)


def scan(root: Path, files: Sequence[str], use_git: bool = True, audit: bool = False) -> Scan:
    an = Analyzer(root, RepoFiles(root, use_git))
    out = Scan()
    for rel in files:
        parsed = parse_file(root / rel)
        if parsed is None:
            continue
        fi = FileInfo(rel, parsed[0], parsed[1])
        an.modules[rel] = fi
        out.scanned.add(rel)
        names = out.names.setdefault(rel, set())
        for name, fn, cls in fi.tests():
            names.add(name)
            try:
                line = an.constant_assert(fn, fi, cls, name)
                if line is not None:
                    out.findings.append(Finding(rel, name, "constant-assert", "line %d" % line))
                src = an.source_text(fn, fi, cls)
                if src:
                    out.findings.append(Finding(rel, name, "source-text", "reads %s, line %d" % src))
                where = an.echo(fn, fi)
                if where:
                    out.findings.append(Finding(rel, name, "echo", where))
                kind = an.audit(fn, fi, cls, name) if audit else None
                if kind:
                    out.findings.append(Finding(rel, name, kind))
            except RecursionError:
                out.skipped.add((rel, name))
                print("warning: %s::%s not analysed (an expression is nested too deeply)" % (rel, name), file=sys.stderr)
    return out


def expand(root: Path, patterns: Sequence[str], exclude: Sequence[str] = ()) -> List[str]:
    found: Set[str] = set()

    def add(m: str) -> None:
        try:
            found.add(Path(m).resolve().relative_to(root).as_posix())
        except ValueError:
            print("warning: %s is outside --root and is skipped" % m, file=sys.stderr)

    for pat in patterns:
        p = pat.replace("\\", "/")
        direct = p if os.path.isabs(p) else os.path.join(str(root), p)
        if os.path.isfile(direct):  # an existing file is taken as it is: its name may hold `[`, `*` or `?`
            add(direct)
            continue
        full = p if os.path.isabs(p) else os.path.join(globmod.escape(str(root)), p)
        for m in globmod.glob(full, recursive=True):
            if os.path.isfile(m):
                add(m)
    skip = [re.compile(_glob_regex(x.replace("\\", "/"))) for x in exclude]
    return sorted(f for f in found if not any(rx.match(f) for rx in skip))


def name_matches(entry_name: str, test_name: str) -> bool:
    """`Class::method` names one test; a bare name also covers the method of that name in every class of the file."""
    return entry_name == test_name or ("::" not in entry_name and test_name.rsplit("::", 1)[-1] == entry_name)


class Entry:
    def __init__(self, test: str, reason: str, kind: Optional[str]) -> None:
        self.test, self.reason, self.kind = test.replace("\\", "/"), reason, kind
        self.path, _, self.name = self.test.partition("::")
        self.record = kind == MANUAL or kind in AUDIT  # kept for the reader, never required to be flagged

    def matches(self, f: Finding) -> bool:
        if f.path != self.path or not name_matches(self.name, f.name):
            return False
        return f.kind in BLOCKING if self.kind is None else self.kind == f.kind


def load_baseline(path: Path) -> List[Entry]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise SystemExit("error: cannot read the baseline %s: %s" % (path, e))
    if not isinstance(raw, list):
        raise SystemExit("error: the baseline %s must be a JSON list of {\"test\": ..., \"reason\": ...}" % path)
    out: List[Entry] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("test"), str) or "::" not in item["test"]:
            raise SystemExit("error: baseline entry %d needs a \"test\" of the form path::function" % i)
        kind = item.get("kind")
        if kind is not None and kind not in KINDS + (MANUAL,):
            raise SystemExit("error: baseline entry %s has the unknown kind %r (kinds: %s, %s)" % (item["test"], kind, ", ".join(KINDS), MANUAL))
        reason = item.get("reason")
        out.append(Entry(item["test"], reason if isinstance(reason, str) else "", kind))
    return out


def baseline_problems(root: Path, entries: Sequence[Entry], result: Scan) -> List[str]:
    problems: List[str] = []
    blocking = [f for f in result.findings if f.kind in BLOCKING]
    for e in entries:
        if not e.reason.strip():
            problems.append("%s: baseline entry has no reason; write why this test stays" % e.test)
        if not (root / e.path).is_file():
            problems.append("%s: stale baseline entry, the file is gone; delete the entry" % e.test)
            continue
        if e.path not in result.scanned:
            continue  # not part of this run, or not parseable by this interpreter: nothing can be said
        exists = any(name_matches(e.name, n) for n in result.names.get(e.path, ()))
        if not exists:
            problems.append("%s: stale baseline entry, the test no longer exists; delete the entry (the baseline only shrinks)" % e.test)
        elif not e.record and not any(e.matches(f) for f in blocking) and not any(p == e.path and name_matches(e.name, n) for p, n in result.skipped):
            problems.append("%s: stale baseline entry, the test is no longer flagged; delete the entry (the baseline only shrinks)" % e.test)
    return problems


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(
        description="Flag tests that cannot fail for a consumer-visible reason. Blocking rules: constant-assert, echo, source-text. "
        "Audit rules (--audit, never fail the check): no-assert, weak-assert. Output: path::function: kind: fix hint.",
        epilog="Exit status: 0 clean, 1 blocking findings or baseline problems, 2 usage error. Rules and baseline format: see the module docstring.",
    )
    ap.add_argument("globs", nargs="*", help="test files or globs relative to --root (default: %s)" % " ".join(DEFAULT_GLOBS))
    ap.add_argument("--root", default=".", help="repository root (default: the current folder)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="leave out matching files (repeatable), for example test files that are data for other tests")
    ap.add_argument("--baseline", help="relative to --root; JSON list of {\"test\": \"path::function\", \"reason\": \"...\", \"kind\": optional}")
    ap.add_argument("--audit", action="store_true", help="also print the audit rules (no-assert, weak-assert); they never change the exit status")
    ap.add_argument("--list", action="store_true", help="print every finding and baseline problem and exit 0")
    ap.add_argument("--no-git", action="store_true", help="find repository files by walking the folder instead of `git ls-files`")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print("error: --root %s is not a folder" % args.root, file=sys.stderr)
        return 2
    files = expand(root, args.globs or DEFAULT_GLOBS, args.exclude)
    if not files:
        print("error: no test file matches %s under %s" % (" ".join(args.globs or DEFAULT_GLOBS), root), file=sys.stderr)
        return 2
    try:
        entries = load_baseline(root / args.baseline) if args.baseline else []
    except SystemExit as e:
        print(e.code, file=sys.stderr)
        return 2

    result = scan(root, files, use_git=not args.no_git, audit=args.audit)
    blocking = [f for f in result.findings if f.kind in BLOCKING]
    audit = [f for f in result.findings if f.kind in AUDIT]
    problems = baseline_problems(root, entries, result)

    def note(f: Finding) -> str:
        hit = next((e for e in entries if e.matches(f)), None)
        return "  [baselined: %s]" % hit.reason if hit else ""

    def print_audit() -> None:
        if args.audit:
            print("audit only, never fails the check: %d finding(s) to read" % len(audit))
            for f in audit:
                print(f.line() + note(f))

    if args.list:
        for f in blocking:
            print(f.line() + note(f))
        for p in problems:
            print("baseline: " + p)
        print_audit()
        print("%d finding(s), %d baselined, %d baseline problem(s) in %d file(s)" % (
            len(blocking), sum(1 for f in blocking if any(e.matches(f) for e in entries)), len(problems), len(files)))
        return 0

    new = [f for f in blocking if not any(e.matches(f) for e in entries)]
    for f in new:
        print(f.line())
    for p in problems:
        print("baseline: " + p)
    print_audit()
    if new or problems:
        print("%d new finding(s), %d baseline problem(s). Fix the test, or add {\"test\": \"path::function\", \"reason\": \"...\"} "
              "to the baseline when the weak form is a deliberate choice." % (len(new), len(problems)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
