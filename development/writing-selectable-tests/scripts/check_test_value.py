#!/usr/bin/env python3
"""Find tests that cannot fail for a consumer-visible reason (Python 3.9+, standard library only).

An AST scan of test files that flags only what is mechanically certain; everything that needs judgment (a name that
promises more than the body checks, duplicates, pinned prose) stays in references/test-value.md. Rules:

  constant-assert  `assert True`, `assert 1`, `assert "text"`, `assert (cond, "message")` (a tuple is always true)
  weak-assert      every assert of a test is `x is not None` (no other assert, no `raises`, no check-like call; a regex
                   match or `which(...)` compared with `is not None` is the check itself and is not flagged)
  no-assert        a test with no assert, no `raise`, no `raises`/`warns` context and no call that checks (a name
                   containing assert, check, verify, expect, raises, fail ...; `check=True`; a helper of the same file or
                   of a test-side module that asserts; a call of a fixture). Not flagged: a skipped test, one named or
                   documented as passing by not failing (`..._does_not_raise`, "should not crash"), and the accepting side
                   of a refuse/accept pair (it calls what a `raises` block of the same file calls)
  source-text      text read from a repository file with a code or config suffix (.py .sql .yaml .json ...) through
                   open().read(), read_text(), a module constant or a helper that holds it, then used as the right side
                   of `in` / `not in`, or searched with .index/.find/.count/re.search|match|findall. The file must be
                   tracked by git (or exist, with --no-git), so output a test wrote and a temporary folder never count
  echo             a test with no call whose asserts all compare an UPPER_CASE attribute of an imported module with a
                   literal (`assert mod.LIMIT == 5`, `"x" in mod.SQL`) or check that a removed name is absent
                   (`assert not hasattr(mod, "old")`)

Output: `path::function: kind: fix hint`, one line per finding (a method is `path::Class::method`).

Baseline (`--baseline FILE`): a JSON list of `{"test": "path::function", "reason": "why this stays", "kind": "optional"}`.
A finding that is not in the baseline fails (exit 1); an entry without a reason fails; an entry whose file or test is gone,
or that is no longer flagged, is stale and fails with the hint to delete it (the baseline only shrinks). Entries for files
that were not scanned in this run (a hook that passes only the changed files) are left alone unless the file is gone.
`--list` prints every finding, baselined ones with their reason, and every baseline problem, and exits 0.

Usage: python check_test_value.py [GLOB ...] [--root DIR] [--baseline FILE] [--list] [--no-git]
GLOB is relative to --root (default `tests/**/test_*.py`). Exit status: 0 clean, 1 findings or baseline problems,
2 usage error (bad option, unreadable baseline, no file matches).
"""

from __future__ import annotations

import argparse
import ast
import glob as globmod
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple

DEFAULT_GLOBS = ["tests/**/test_*.py"]

KINDS = ("constant-assert", "weak-assert", "no-assert", "source-text", "echo")
MANUAL = "manual"  # a baseline kind for tests a person judged weak that no rule here flags: not checked for being flagged

HINTS = {
    "constant-assert": "an assert on a constant never fails; assert what the code under test returns or does, or delete the line",
    "weak-assert": "only `is not None` is asserted; assert the value (equality, a field, the reason text), not that something came back",
    "no-assert": "nothing is asserted; assert the result or side effect, expect the refusal with `pytest.raises`, or delete the test",
    "source-text": "text of a repository file is searched with in/index/find/re; parse it (ast, a YAML or JSON loader), run it (the DDL on a real database) or call the code instead",
    "echo": "a module constant is compared with a literal and no code runs; assert the behaviour that uses the value, or baseline it as a deliberate change detector with a reason",
}

# Files a test reads as "source": code and configuration. Documents (.md, .txt, .rst) are left to references/test-value.md.
CODE_SUFFIXES = (
    ".py", ".pyi", ".sql", ".yaml", ".yml", ".toml", ".json", ".jsonc", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".go", ".rs", ".java", ".kt", ".scala", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".sh",
    ".bash", ".ps1", ".bat", ".cmd", ".cfg", ".ini", ".xml", ".tf", ".hcl", ".gradle", ".lua", ".r", ".jl", ".dockerfile",
    ".proto", ".graphql", ".gql", ".css", ".scss", ".html", ".vue", ".svelte",
)
CODE_BASENAMES = ("dockerfile", "makefile", "jenkinsfile", "vagrantfile")

# A call whose final name contains one of these is taken to check something.
CHECKISH = re.compile(
    r"assert|check|verify|expect|raises|warns|fail|ensure|validate|compare|snapshot|approx|confirm|raise", re.I
)
TEMPISH = re.compile(r"tmp|temp|scratch|sandbox", re.I)
ROOTISH = re.compile(r"^(root|rootdir|root_dir|repo|repo_root|repo_dir|repo_path|repository_root|project_root|project_dir)$", re.I)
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
SELF_CHECKING = {"search", "match", "fullmatch", "which", "find_spec", "getattr"}  # `f(...) is not None` is the whole check
NO_FAIL_INTENT = re.compile(
    r"(?:\bnot|n't|\bnever|\bwithout|\bno)[ _]+(?:fail|raise|crash|error|exception|throw|break|blow|explode)|"
    r"\bsmoke\b|\bdoes[ _]not[ _]raise\b|\bis[ _]accepted\b|\bare[ _]accepted\b",
    re.I,
)
ECHO_WRAPPERS = {"set", "frozenset", "tuple", "list", "sorted", "len", "dict", "str", "int"}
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
        self._lines: Optional[List[str]] = None
        self._cache: Dict[str, bool] = {}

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
        assert self._files is not None and self._lines is not None
        if not any(c in pattern for c in "*?["):
            found = pattern in self._files
        else:
            rx = re.compile(_glob_regex(pattern))
            found = any(rx.match(f) for f in self._lines)
        self._cache[pattern] = found
        return found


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
    """What a name was bound to: kind is assign, for, comp, with, import, fixture, unknown or unbound."""

    __slots__ = ("expr", "scope", "pos", "kind")

    def __init__(self, expr: Optional[ast.AST], scope: Optional["Scope"], pos: Tuple[int, int], kind: str) -> None:
        self.expr, self.scope, self.pos, self.kind = expr, scope, pos, kind


class Scope:
    def __init__(self, parent: Optional["Scope"], flow: bool) -> None:
        self.parent, self.flow = parent, flow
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


def literal_items(e: ast.AST) -> Optional[List[ast.AST]]:
    if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
        return list(e.elts)
    return None


def bind_target(scope: Scope, target: ast.AST, value: Optional[ast.AST], vscope: Scope, pos: Tuple[int, int], kind: str) -> None:
    """Bind the names of an assignment or loop target; a tuple target is paired with literal tuples when it can be."""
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
            else:
                items = literal_items(value) if isinstance(value, (ast.Tuple, ast.List)) else None
                if items is not None and len(items) == n and not any(isinstance(i, ast.Starred) for i in items):
                    rows = [list(items)]
        for idx, t in enumerate(target.elts):
            if isinstance(t, ast.Starred):
                t = t.value
                if isinstance(t, ast.Name):
                    scope.add(t.id, None, None, pos, "unknown")
                continue
            if rows is None:
                bind_target(scope, t, None, vscope, pos, "unknown")
            else:
                for row in rows:
                    bind_target(scope, t, row[idx], vscope, pos, kind)
    elif isinstance(target, ast.Starred):
        bind_target(scope, target.value, None, vscope, pos, "unknown")


def collect_bindings(scope: Scope, body: Sequence[ast.AST]) -> None:
    for n in walk_scope(body):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                bind_target(scope, t, n.value, scope, end_of(n), "assign")
        elif isinstance(n, ast.AnnAssign):
            if n.value is not None:
                bind_target(scope, n.target, n.value, scope, end_of(n), "assign")
        elif isinstance(n, ast.AugAssign):
            bind_target(scope, n.target, None, scope, end_of(n), "unknown")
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


class FileInfo:
    def __init__(self, relpath: str, tree: ast.Module, analyzer: "Analyzer") -> None:
        self.relpath, self.tree, self.an = relpath, tree, analyzer
        self.module_scope = Scope(None, flow=False)
        self._refused: Optional[Set[str]] = None
        collect_bindings(self.module_scope, tree.body)
        self.defs: Dict[str, List[ast.AST]] = {}
        self.imports: Dict[str, Tuple[str, int, Optional[str]]] = {}  # bound name -> (module, level, original name)
        self.imported_names: Set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.defs.setdefault(n.name, []).append(n)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    bound = a.asname or a.name.split(".")[0]
                    self.imported_names.add(bound)
                    self.imports[bound] = (a.name if a.asname else a.name.split(".")[0], 0, None)
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    bound = a.asname or a.name
                    self.imported_names.add(bound)
                    self.imports[bound] = (n.module or "", n.level, a.name)

    # -- tests --------------------------------------------------------------------------------------------------

    def tests(self) -> Iterator[Tuple[str, ast.AST]]:
        for n in self.tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"):
                yield n.name, n
            elif isinstance(n, ast.ClassDef):
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test"):
                        yield "%s::%s" % (n.name, m.name), m

    def callees(self, fn: ast.AST) -> Set[str]:
        out: Set[str] = set()
        for n in body_nodes(fn):
            if isinstance(n, ast.Call):
                out.add(n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))
        out.discard("")
        return out

    def refused_callees(self) -> Set[str]:
        """Names called inside a `raises` block anywhere in the file: a test that calls one and asserts nothing is the
        accepting side of a refuse/accept pair, which passes by not raising."""
        if self._refused is None:
            out: Set[str] = set()
            for _, fn in self.tests():
                for n in body_nodes(fn):
                    if isinstance(n, (ast.With, ast.AsyncWith)) and any(
                        isinstance(i.context_expr, ast.Call)
                        and re.search("raises|warns", getattr(i.context_expr.func, "attr", getattr(i.context_expr.func, "id", "")))
                        for i in n.items
                    ):
                        for stmt in n.body:
                            out |= self.callees(ast.Module(body=[stmt], type_ignores=[]))  # type: ignore[arg-type]
            self._refused = out
        return self._refused

    def test_scope(self, fn: ast.AST) -> Scope:
        """The scope of a test: parameters (fixtures, or the literal values of a parametrize), then its own names."""
        scope = Scope(self.module_scope, flow=True)
        params = [a.arg for a in fn.args.args + fn.args.kwonlyargs + getattr(fn.args, "posonlyargs", [])]  # type: ignore[attr-defined]
        values = parametrize_values(fn)
        for p in params:
            if p in ("self", "cls"):
                scope.add(p, None, None, (0, 0), "unknown")
            elif p in values:
                for v in values[p]:
                    scope.add(p, v, self.module_scope, (0, 0), "assign")
            else:
                scope.add(p, None, None, (0, 0), "fixture")
        collect_bindings(scope, fn.body)  # type: ignore[attr-defined]
        return scope


def parametrize_values(fn: ast.AST) -> Dict[str, List[ast.AST]]:
    """name -> literal value expressions of `@pytest.mark.parametrize("a,b", [(1, 2), ...])` decorators."""
    out: Dict[str, List[ast.AST]] = {}
    for d in getattr(fn, "decorator_list", []):
        if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "parametrize" and len(d.args) >= 2):
            continue
        names_node, values_node = d.args[0], d.args[1]
        if isinstance(names_node, ast.Constant) and isinstance(names_node.value, str):
            names = [x.strip() for x in names_node.value.split(",") if x.strip()]
        elif isinstance(names_node, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) for e in names_node.elts):
            names = [str(e.value) for e in names_node.elts]  # type: ignore[attr-defined]
        else:
            continue
        items = literal_items(values_node)
        if items is None:
            continue
        for item in items:
            if isinstance(item, ast.Call) and getattr(item.func, "attr", getattr(item.func, "id", "")) == "param":
                item = ast.Tuple(elts=list(item.args), ctx=ast.Load()) if len(names) > 1 else (item.args[0] if item.args else item)
                ast.copy_location(item, d)
            if len(names) == 1:
                out.setdefault(names[0], []).append(item)
            elif isinstance(item, (ast.Tuple, ast.List)) and len(item.elts) == len(names):
                for nm, v in zip(names, item.elts):
                    out.setdefault(nm, []).append(v)
    return out


# ----------------------------------------------------------------------------------------------------------------
# Analysis


def is_code_path(p: str) -> bool:
    low = p.lower()
    return low.endswith(CODE_SUFFIXES) or low.rsplit("/", 1)[-1] in CODE_BASENAMES


def join_paths(left: Set[str], right: Set[str], sep: bool = True) -> Set[str]:
    out: Set[str] = set()
    for a in left:
        for b in right:
            if b.startswith("/") or (len(b) > 1 and b[1] == ":") or ".." in b.split("/"):
                continue  # absolute or climbing out: not a path inside the repository
            if not sep:
                out.add(a + b)
            elif not a:
                out.add(b)
            elif not b:
                out.add(a)
            else:
                out.add(a.rstrip("/") + "/" + b.lstrip("/"))
    return out


class Analyzer:
    def __init__(self, root: Path, repo: RepoFiles) -> None:
        self.root, self.repo = root, repo
        self._modules: Dict[str, Optional[FileInfo]] = {}

    # -- paths ---------------------------------------------------------------------------------------------------

    def ev(self, e: ast.AST, scope: Scope, depth: int = 0) -> Optional[Set[str]]:
        """Candidate paths (relative to an unknown anchor, '' is the anchor) an expression may denote, or None."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, ast.Constant):
            if isinstance(e.value, str):
                v = e.value.replace("\\", "/")
                return {"" if v in (".", "./") else (v[2:] if v.startswith("./") else v)}
            return None
        if isinstance(e, ast.JoinedStr):
            acc: Set[str] = {""}
            for part in e.values:
                if isinstance(part, ast.Constant):
                    piece: Optional[Set[str]] = {str(part.value).replace("\\", "/")}
                elif isinstance(part, ast.FormattedValue):
                    piece = self.ev(part.value, scope, depth + 1)
                else:
                    piece = None
                if piece is None:
                    return None
                acc = join_paths(acc, piece, sep=False)
            return acc
        if isinstance(e, ast.Name):
            return self.ev_name(e, scope, depth)
        if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Div, ast.Add)):
            left, right = self.ev(e.left, scope, depth + 1), self.ev(e.right, scope, depth + 1)
            if left is None or right is None:
                return None
            return join_paths(left, right, sep=isinstance(e.op, ast.Div))
        if isinstance(e, ast.Attribute):
            if e.attr == "parent" and self.ev(e.value, scope, depth + 1) == {""}:
                return {""}
            return None
        if isinstance(e, ast.Subscript):
            if isinstance(e.value, ast.Attribute) and e.value.attr == "parents" and self.ev(e.value.value, scope, depth + 1) == {""}:
                return {""}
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
            return {""}
        bs = scope.lookup(e.id, pos_of(e))
        if bs is None:
            if TEMPISH.search(e.id):
                raise Temp()
            return {""}  # an imported or global name that is not defined here: assume the repository root
        out: Set[str] = set()
        for b in bs:
            if b.kind == "import":
                if TEMPISH.search(e.id):
                    raise Temp()
                out.add("")
            elif b.kind == "fixture":
                if not ROOTISH.search(e.id):
                    raise Temp()
                out.add("")
            elif b.kind in ("assign", "for", "comp", "with") and b.expr is not None and b.scope is not None:
                r = self.ev(b.expr, b.scope, depth + 1)
                if r is None:
                    return None
                out |= r
            else:
                return None
        return out

    def ev_call(self, e: ast.Call, scope: Scope, depth: int) -> Optional[Set[str]]:
        f = e.func
        fname = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        if fname in TEMP_CALLS:
            raise Temp()
        recv = f.value if isinstance(f, ast.Attribute) else None
        args = [self.ev(a, scope, depth + 1) for a in e.args]
        if fname in PATH_CTORS:
            acc: Set[str] = {""}
            for a in args:
                if a is None:
                    return None
                acc = join_paths(acc, a)
            return acc
        if fname == "join" and isinstance(recv, (ast.Name, ast.Attribute)) and getattr(recv, "id", getattr(recv, "attr", "")) in ("path", "posixpath", "ntpath"):
            acc = {""}
            for a in args:
                if a is None:
                    return None
                acc = join_paths(acc, a)
            return acc
        if fname in ("getcwd", "cwd"):
            return {""}
        if fname in ("dirname",):
            return {""} if args and args[0] == {""} else None
        if fname in ("abspath", "realpath", "normpath", "fspath", "str") and args:
            return args[0]
        if fname in ("resolve", "absolute", "as_posix") and recv is not None:
            return self.ev(recv, scope, depth + 1)
        if fname == "joinpath" and recv is not None:
            acc = self.ev(recv, scope, depth + 1)
            for a in args:
                if acc is None or a is None:
                    return None
                acc = join_paths(acc, a)
            return acc
        if fname in ("glob", "rglob", "iglob") and e.args:
            pat = args[0]
            if pat is None:
                return None
            if recv is not None and isinstance(recv, ast.Name) and recv.id == "glob":
                return pat
            base = self.ev(recv, scope, depth + 1) if recv is not None else None
            if base is None:
                return None
            if fname == "rglob":
                pat = join_paths({"**"}, pat)
            return join_paths(base, pat)
        if fname in ("sorted", "list", "tuple", "set", "frozenset", "reversed") and args and recv is None:
            return args[0]
        return None

    def repo_source(self, e: ast.AST, scope: Scope) -> Optional[str]:
        """The repository code or config file a path expression names, as a string, or None."""
        try:
            cands = self.ev(e, scope)
        except Temp:
            return None
        if not cands:
            return None
        for c in sorted(cands):
            if c and is_code_path(c) and self.repo.has(c):
                return c
        return None

    # -- taint: text that came from a repository source file --------------------------------------------------

    def handle_src(self, e: ast.AST, scope: Scope, fi: FileInfo, depth: int) -> Optional[str]:
        """The source file an `open(...)` handle (or a name bound to one) reads, or None."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(e, ast.Call):
            f = e.func
            if isinstance(f, ast.Name) and f.id == "open" and e.args:
                path_expr = e.args[0]
            elif isinstance(f, ast.Attribute) and f.attr == "open":
                if isinstance(f.value, ast.Name) and f.value.id in ("io", "codecs") and e.args:
                    path_expr = e.args[0]
                else:
                    path_expr = f.value
            else:
                return None
            mode = e.args[1] if len(e.args) > 1 else next((k.value for k in e.keywords if k.arg == "mode"), None)
            if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax+"):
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
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        if name and name in fi.defs and depth < 4:
            return self.tainted_helper(e, name, scope, fi, depth)
        return None

    def tainted_helper(self, call: ast.Call, name: str, scope: Scope, fi: FileInfo, depth: int) -> Optional[str]:
        for d in fi.defs.get(name, []):
            hs = Scope(fi.module_scope, flow=True)
            params = [a.arg for a in d.args.args]  # type: ignore[attr-defined]
            skip = 1 if params[:1] in (["self"], ["cls"]) and isinstance(call.func, ast.Attribute) else 0
            offset = skip
            bound: Set[str] = set()
            for i, a in enumerate(call.args):
                if isinstance(a, ast.Starred) or i + offset >= len(params):
                    break
                hs.add(params[i + offset], a, scope, (0, 0), "assign")
                bound.add(params[i + offset])
            for k in call.keywords:
                if k.arg in params:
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

    # -- checks ----------------------------------------------------------------------------------------------------

    def source_text(self, fn: ast.AST, fi: FileInfo) -> Optional[Tuple[str, int]]:
        scope = fi.test_scope(fn)
        found: List[Tuple[int, str]] = []

        def visit(node: ast.AST, sc: Scope) -> None:
            if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.DictComp)):
                sc = comp_scope(node, sc)
            if isinstance(node, ast.Compare):
                left = node.left
                for op, right in zip(node.ops, node.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)):
                        src = self.tainted(right, sc, fi)
                        if src:
                            found.append((node.lineno, src))
                    left = right
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attr, recv = node.func.attr, node.func.value
                if attr in SEARCH_METHODS and node.args:
                    src = self.tainted(recv, sc, fi)
                    if src:
                        found.append((node.lineno, src))
                elif attr in SEARCH_ATTRS and node.args:
                    if isinstance(recv, ast.Name) and recv.id == "re":
                        subject = node.args[1:2]
                    else:
                        subject = node.args[:1]
                    for a in subject:
                        src = self.tainted(a, sc, fi)
                        if src:
                            found.append((node.lineno, src))
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    continue
                visit(child, sc)

        parsed: Set[str] = set()

        def find_parsers(node: ast.AST, sc: Scope) -> None:
            if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.DictComp)):
                sc = comp_scope(node, sc)
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
                if name in PARSERS and node.args:
                    src = self.tainted(node.args[0], sc, fi) or self.handle_src(node.args[0], sc, fi, 0)
                    if src:
                        parsed.add(src)
            for child in ast.iter_child_nodes(node):
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    find_parsers(child, sc)

        for stmt in fn.body:  # type: ignore[attr-defined]
            visit(stmt, scope)
            find_parsers(stmt, scope)
        # A test that also parses the same file searches its text as a pre-filter, not as the check.
        found = [x for x in found if x[1] not in parsed]
        if not found:
            return None
        found.sort()
        return found[0][1], found[0][0]

    def own_asserts(self, fn: ast.AST) -> List[ast.Assert]:
        return [n for n in body_nodes(fn) if isinstance(n, ast.Assert)]

    def has_check(self, fn: ast.AST, fi: FileInfo, depth: int = 0, params: Optional[Set[str]] = None, seen: Optional[Set[int]] = None) -> bool:
        """True when the function can fail on a wrong result besides its own asserts: raise, raises/warns, a check-like call,
        check=True, a call of a fixture, or a helper (same file or test-side module) that does one of these."""
        seen = seen if seen is not None else set()
        if id(fn) in seen or depth > 3:
            return False
        seen.add(id(fn))
        if params is None:
            params = {a.arg for a in fn.args.args + fn.args.kwonlyargs} - {"self", "cls"}  # type: ignore[attr-defined]
        for n in body_nodes(fn):
            if isinstance(n, ast.Raise):
                return True
            if isinstance(n, ast.Assert) and depth > 0:
                return True
            if isinstance(n, ast.Call):
                f = n.func
                name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
                if name and CHECKISH.search(name):
                    return True
                if any(k.arg and CHECKISH.search(k.arg) and not (isinstance(k.value, ast.Constant) and k.value.value is False) for k in n.keywords):
                    return True
                if isinstance(f, ast.Name) and f.id in params:
                    return True  # a fixture called like a function: it may check
                if self.call_checks(n, name, fi, depth, seen):
                    return True
        return False

    def call_checks(self, call: ast.Call, name: str, fi: FileInfo, depth: int, seen: Set[int]) -> bool:
        targets: List[Tuple[ast.AST, FileInfo]] = [(d, fi) for d in fi.defs.get(name, [])] if name else []
        f = call.func
        if name and not targets:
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
        for d, owner in targets:
            if self.has_check(d, owner, depth + 1, None, seen):
                return True
        return False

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

    def module(self, rel: str) -> Optional[FileInfo]:
        if rel not in self._modules:
            self._modules[rel] = None
            try:
                text = (self.root / rel).read_text(encoding="utf-8-sig")
                self._modules[rel] = FileInfo(rel, ast.parse(text, filename=rel), self)
            except (OSError, SyntaxError, ValueError):
                pass
        return self._modules[rel]

    def constant_and_weak(self, fn: ast.AST, fi: FileInfo, name: str = "") -> List[str]:
        out: List[str] = []
        asserts = self.own_asserts(fn)
        for a in asserts:
            t = a.test
            if isinstance(t, ast.Constant) and bool(t.value):
                out.append("constant-assert")
                break
            if isinstance(t, ast.Tuple) and t.elts:
                out.append("constant-assert")
                break
        if asserts and all(is_not_none(a.test) for a in asserts) and not self.has_check(fn, fi):
            out.append("weak-assert")
        elif not asserts and not self.has_check(fn, fi) and not skipped(fn) and not no_fail_intent(fn, name) and not fi.callees(fn) & fi.refused_callees():
            out.append("no-assert")
        return out

    def echo(self, fn: ast.AST, fi: FileInfo) -> bool:
        asserts = self.own_asserts(fn)
        if not asserts:
            return False
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs}  # type: ignore[attr-defined]
        imported = fi.imported_names - params
        for n in body_nodes(fn):
            if isinstance(n, ast.Call):
                f = n.func
                if not (isinstance(f, ast.Name) and (f.id in ECHO_WRAPPERS or f.id == "hasattr")):
                    return False
            elif isinstance(n, (ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.Try, ast.Await, ast.Yield)):
                return False
        return all(is_echo(a.test, imported) for a in asserts)


def body_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """Every node of a function body, nested functions included, decorators and defaults excluded."""
    for stmt in fn.body:  # type: ignore[attr-defined]
        yield from ast.walk(stmt)


def is_not_none(t: ast.AST) -> bool:
    """`x is not None` (or `not x is None`) where x is a value of the code under test: a regex match, `which` and the like
    are the check itself, not a weak one."""
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        c = t.operand
        ok = isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.ops[0], ast.Is)
    else:
        c = t
        ok = isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.ops[0], ast.IsNot)
    if not ok or not (isinstance(c.comparators[0], ast.Constant) and c.comparators[0].value is None):  # type: ignore[attr-defined]
        return False
    subject = c.left  # type: ignore[attr-defined]
    if isinstance(subject, ast.Call):
        f = subject.func
        name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
        return name not in SELF_CHECKING
    return True


def no_fail_intent(fn: ast.AST, name: str) -> bool:
    """The test says in its name or docstring that passing means not failing (`..._does_not_raise`, "should not crash")."""
    doc = ast.get_docstring(fn) or ""  # type: ignore[arg-type]
    return bool(NO_FAIL_INTENT.search(name.rsplit("::", 1)[-1].replace("_", " ")) or NO_FAIL_INTENT.search(doc))


def skipped(fn: ast.AST) -> bool:
    """A test that skips or xfails itself checks nothing on purpose."""
    for d in getattr(fn, "decorator_list", []):
        for n in ast.walk(d):
            if isinstance(n, ast.Attribute) and n.attr in ("skip", "xfail", "skipif"):
                return True
    for n in body_nodes(fn):
        if isinstance(n, ast.Call):
            name = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            if name in ("skip", "xfail", "importorskip"):
                return True
    return False


def const_attr(e: ast.AST, imported: Set[str]) -> bool:
    """MODULE.UPPER_NAME (also through set(), sorted(), len() ...) where MODULE is an imported name."""
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ECHO_WRAPPERS and len(e.args) == 1 and not e.keywords:
        return const_attr(e.args[0], imported)
    if isinstance(e, ast.Attribute) and UPPER.match(e.attr):
        root = e.value
        while isinstance(root, ast.Attribute):
            root = root.value
        return isinstance(root, ast.Name) and root.id in imported
    return False


def literal(e: ast.AST) -> bool:
    if isinstance(e, ast.Constant):
        return not isinstance(e.value, type(Ellipsis))
    if isinstance(e, ast.UnaryOp) and isinstance(e.op, (ast.USub, ast.UAdd)):
        return isinstance(e.operand, ast.Constant)
    if isinstance(e, (ast.Tuple, ast.List, ast.Set)):
        return all(literal(x) for x in e.elts)
    if isinstance(e, ast.Dict):
        return all(k is not None and literal(k) for k in e.keys) and all(literal(v) for v in e.values)
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("set", "frozenset", "tuple", "list") and len(e.args) == 1:
        return literal(e.args[0])
    return False


def is_echo(t: ast.AST, imported: Set[str]) -> bool:
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        c = t.operand
        return (
            isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "hasattr" and len(c.args) == 2
            and isinstance(c.args[0], ast.Name) and c.args[0].id in imported
            and isinstance(c.args[1], ast.Constant) and isinstance(c.args[1].value, str)
        )
    if isinstance(t, ast.BoolOp):
        return all(is_echo(v, imported) for v in t.values)
    if isinstance(t, ast.Compare) and len(t.ops) == 1:
        left, right, op = t.left, t.comparators[0], t.ops[0]
        if isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
            return (const_attr(left, imported) and literal(right)) or (const_attr(right, imported) and literal(left))
        if isinstance(op, (ast.Is, ast.IsNot)):
            return (const_attr(left, imported) and isinstance(right, ast.Constant)) or (
                const_attr(right, imported) and isinstance(left, ast.Constant)
            )
    return False


# ----------------------------------------------------------------------------------------------------------------
# Scan, baseline, CLI


def parse_file(path: Path) -> Optional[ast.Module]:
    try:
        return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    except (SyntaxError, ValueError, UnicodeDecodeError) as e:
        print("warning: %s not scanned (%s)" % (path, e), file=sys.stderr)
        return None


def scan(root: Path, files: Sequence[str], use_git: bool = True) -> List[Finding]:
    repo = RepoFiles(root, use_git)
    an = Analyzer(root, repo)
    out: List[Finding] = []
    for rel in files:
        tree = parse_file(root / rel)
        if tree is None:
            continue
        fi = FileInfo(rel, tree, an)
        an._modules[rel] = fi
        for name, fn in fi.tests():
            kinds = an.constant_and_weak(fn, fi, name)
            for k in kinds:
                out.append(Finding(rel, name, k))
            src = an.source_text(fn, fi)
            if src:
                out.append(Finding(rel, name, "source-text", "reads %s, line %d" % src))
            if an.echo(fn, fi):
                out.append(Finding(rel, name, "echo"))
    return out


def expand(root: Path, patterns: Sequence[str]) -> List[str]:
    found: Set[str] = set()
    for pat in patterns:
        p = pat.replace("\\", "/")
        full = p if os.path.isabs(p) else os.path.join(globmod.escape(str(root)), p)
        for m in globmod.glob(full, recursive=True):
            if os.path.isfile(m):
                try:
                    found.add(Path(m).resolve().relative_to(root).as_posix())
                except ValueError:
                    print("warning: %s is outside --root and is skipped" % m, file=sys.stderr)
    return sorted(found)


class Entry:
    def __init__(self, test: str, reason: str, kind: Optional[str]) -> None:
        self.test, self.reason, self.kind = test.replace("\\", "/"), reason, kind
        self.path, _, self.name = self.test.partition("::")

    def matches(self, f: Finding) -> bool:
        if f.path != self.path:
            return False
        if f.name != self.name and f.name.rsplit("::", 1)[-1] != self.name:
            return False
        return self.kind is None or self.kind == f.kind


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


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(
        description="Flag tests that cannot fail for a consumer-visible reason (constant asserts, only `is not None`, no assert, "
        "source text, constant echoes). Output: path::function: kind: fix hint.",
        epilog="Exit status: 0 clean, 1 findings or baseline problems, 2 usage error. Rules and baseline format: see the module docstring.",
    )
    ap.add_argument("globs", nargs="*", help="test files or globs relative to --root (default: %s)" % " ".join(DEFAULT_GLOBS))
    ap.add_argument("--root", default=".", help="repository root (default: the current folder)")
    ap.add_argument("--baseline", help="relative to --root; JSON list of {\"test\": \"path::function\", \"reason\": \"...\", \"kind\": optional}")
    ap.add_argument("--list", action="store_true", help="print every finding and baseline problem and exit 0")
    ap.add_argument("--no-git", action="store_true", help="find repository files by walking the folder instead of `git ls-files`")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print("error: --root %s is not a folder" % args.root, file=sys.stderr)
        return 2
    files = expand(root, args.globs or DEFAULT_GLOBS)
    if not files:
        print("error: no test file matches %s under %s" % (" ".join(args.globs or DEFAULT_GLOBS), root), file=sys.stderr)
        return 2
    try:
        entries = load_baseline(root / args.baseline) if args.baseline else []
    except SystemExit as e:
        print(e.code, file=sys.stderr)
        return 2

    findings = scan(root, files, use_git=not args.no_git)
    scanned = set(files)
    problems: List[str] = []
    for e in entries:
        if not e.reason.strip():
            problems.append("%s: baseline entry has no reason; write why this test stays" % e.test)
        if not (root / e.path).is_file():
            problems.append("%s: stale baseline entry, the file is gone; delete the entry" % e.test)
        elif e.path in scanned and e.kind == MANUAL:
            if e.name not in _test_names(root / e.path):
                problems.append("%s: stale baseline entry, the test no longer exists; delete the entry" % e.test)
        elif e.path in scanned and not any(e.matches(f) for f in findings):
            exists = any(
                f.path == e.path and (f.name == e.name or f.name.rsplit("::", 1)[-1] == e.name) for f in findings
            ) or e.name in _test_names(root / e.path)
            why = "is no longer flagged" if exists else "the test no longer exists"
            problems.append("%s: stale baseline entry, %s; delete the entry (the baseline only shrinks)" % (e.test, why))

    if args.list:
        for f in findings:
            hit = next((e for e in entries if e.matches(f)), None)
            print(f.line() + ("  [baselined: %s]" % hit.reason if hit else ""))
        for p in problems:
            print("baseline: " + p)
        print("%d finding(s), %d baselined, %d baseline problem(s) in %d file(s)" % (
            len(findings), sum(1 for f in findings if any(e.matches(f) for e in entries)), len(problems), len(files)))
        return 0

    new = [f for f in findings if not any(e.matches(f) for e in entries)]
    for f in new:
        print(f.line())
    for p in problems:
        print("baseline: " + p)
    if new or problems:
        print("%d new finding(s), %d baseline problem(s). Fix the test, or add {\"test\": \"path::function\", \"reason\": \"...\"} "
              "to the baseline when the weak form is a deliberate choice." % (len(new), len(problems)))
        return 1
    return 0


def _test_names(path: Path) -> Set[str]:
    tree = parse_file(path)
    if tree is None:
        return set()
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


if __name__ == "__main__":
    sys.exit(main())
