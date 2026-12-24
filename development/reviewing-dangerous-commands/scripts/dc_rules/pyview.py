"""A Python code cell or heredoc body read as a syntax tree: only command sinks and calls with string literals are reviewed."""

from __future__ import annotations

import ast
import re


# A code cell, or a heredoc body fed to a Python interpreter, is read as a syntax tree: only command sinks
# (subprocess.run, os.system, ...) and calls that carry string literals are reviewed; a string that is plain
# data (an assignment, str.replace, print, a regex, a commit message) is not. What the view cannot account for
# (a command built at run time, exec or eval, a string-carrying name handed to a call it does not know, a
# script written and then run) gives None, and the caller reviews the whole text as before.
class _NoView(Exception):
    """python_view cannot account for the source: the caller reviews the whole text."""


SINK_NAMES = frozenset({
    *(f"subprocess.{n}" for n in ("run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput")),
    "os.system", "os.popen", "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell", "pty.spawn", "sh", "tool.bash",
})
OS_EXEC_RE = re.compile(r"os\.(exec|spawn)([lv])p?(e?)")
DANGEROUS_CALLS = frozenset({"exec", "eval", "compile", "__import__", "importlib.import_module", "builtins.exec", "builtins.eval", "builtins.compile", "builtins.__import__"})
STAR_MODULES = frozenset({"subprocess", "os", "asyncio", "pty", "runpy", "importlib", "builtins"})
COMMAND_KEYWORDS = ("args", "command", "cmd", "argv")
FILE_WRITES = frozenset({"write_text", "write_bytes", "write", "writelines"})
# calls whose string arguments are data; matched by the final attribute or the builtin name
DATA_CALLS = frozenset({
    "print", "len", "str", "repr", "int", "float", "bool", "list", "dict", "set", "tuple", "sorted", "reversed", "enumerate", "zip",
    "range", "min", "max", "sum", "any", "all", "isinstance", "hasattr", "open", "Path", "PurePath",
    "read_text", "write_text", "read_bytes", "write_bytes", "read", "write", "readlines", "writelines", "exists", "is_file", "is_dir",
    "mkdir", "glob", "rglob", "joinpath", "with_suffix", "relative_to", "resolve",
    "replace", "split", "rsplit", "splitlines", "join", "strip", "lstrip", "rstrip", "startswith", "endswith", "find", "rfind", "index",
    "rindex", "count", "format", "format_map", "lower", "upper", "casefold", "title", "partition", "rpartition", "removeprefix",
    "removesuffix", "encode", "decode", "center", "ljust", "rjust", "zfill", "expandtabs", "translate",
    "search", "match", "fullmatch", "sub", "subn", "findall", "finditer", "compile", "escape",
    "loads", "dumps", "load", "dump", "safe_load", "safe_dump", "safe_load_all",
    "append", "extend", "insert", "add", "get", "setdefault", "items", "keys", "values", "sort", "update", "pop",
    "debug", "info", "warning", "error", "exception", "log",
    "dedent", "indent", "fill", "wrap", "quote", "fnmatch", "fnmatchcase",
    "now", "utcnow", "today", "fromisoformat", "strptime", "strftime", "isoformat", "timestamp", "timedelta", "datetime", "date",
    "timezone", "time", "sleep", "monotonic", "perf_counter", "total_seconds",
    "phase", "output", "env", "draft", "commit", "only",
})

# a call that carries no string literal still reaches the review when its name is one of these (a bucket or a
# path held in a variable is exactly what the rules for them look for)
RISKY_CALL_RE = re.compile(
    r"rmtree|delete_objects?|delete_bucket|remove_objects?|remove_bucket|put_object|upload_file(?:obj)?|copy_object|fput_object"
    r"|create_bucket|make_bucket|delete_topics|alter_configs|create_partitions|delete_records|delete_collection|recreate_collection"
    r"|update_collection_aliases|create_alias|delete_alias|expire_snapshots|remove_orphan_files"
)


def _word(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"' if s == "" or re.search(r"\s", s) else s


def _split_lines(source: str) -> list[bytes]:
    return [x.encode("utf-8", "replace") for x in re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+", source)]


def _names(target: ast.AST, roots: bool) -> list[str]:
    """The names an assignment target binds; with roots, the object a subscript or attribute target changes."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for e in target.elts for n in _names(e, roots)]
    if isinstance(target, ast.Starred):
        return _names(target.value, roots)
    if roots and isinstance(target, (ast.Attribute, ast.Subscript)):
        return _names(target.value, roots)
    return []


def _has_str(node: ast.AST) -> bool:
    return any(isinstance(n, ast.JoinedStr) or (isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))) for n in ast.walk(node))


class _View:
    def __init__(self, source: str, tree: ast.Module) -> None:
        self.tree = tree
        self.lines = _split_lines(source)
        self.aliases: dict[str, str] = {}
        self.defs: set[str] = set()
        self.binds: dict[str, int] = {}
        pairs: list[tuple[set[str], ast.AST]] = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    name = a.asname or a.name.split(".")[0]
                    self.aliases[name] = a.name if a.asname else name
                    self._bind(name)
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.name == "*":
                        if (n.module or "").split(".")[0] in STAR_MODULES:
                            raise _NoView
                        continue
                    self.aliases[a.asname or a.name] = f"{n.module or ''}.{a.name}".lstrip(".")
                    self._bind(a.asname or a.name)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defs.add(n.name)
                self._bind(n.name)
                if not isinstance(n, ast.ClassDef):
                    self._bind_args(n.args)
            elif isinstance(n, ast.Lambda):
                self._bind_args(n.args)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    self._bind(*_names(t, False))
                    pairs.append((set(_names(t, True)), n.value))
            elif isinstance(n, ast.AnnAssign):
                self._bind(*_names(n.target, False))
                if n.value is not None:
                    pairs.append((set(_names(n.target, True)), n.value))
            elif isinstance(n, ast.AugAssign):
                self._bind(*_names(n.target, False))
                pairs.append((set(_names(n.target, True)), n.value))
            elif isinstance(n, ast.NamedExpr):
                self._bind(*_names(n.target, False))
                pairs.append((set(_names(n.target, True)), n.value))
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                self._bind(*_names(n.target, False))
                pairs.append((set(_names(n.target, True)), n.iter))
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                self._bind(*_names(n.optional_vars, False))
            elif isinstance(n, ast.ExceptHandler) and n.name:
                self._bind(n.name)
        # a name assigned exactly once, at module level, is a literal when its value is one
        self.once: dict[str, ast.AST] = {}
        for st in tree.body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                name, value = st.targets[0].id, st.value
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value is not None:
                name, value = st.target.id, st.value
            else:
                continue
            if self.binds.get(name) == 1:
                self.once[name] = value
        # stringy names carry a string: a fixpoint over the assignments whose value has a string or a stringy name
        self.stringy: set[str] = set()
        info = [(t, _has_str(v), {x.id for x in ast.walk(v) if isinstance(x, ast.Name)}) for t, v in pairs]
        changed = True
        while changed:
            changed = False
            for targets, has_str, refs in info:
                if not targets <= self.stringy and (has_str or refs & self.stringy):
                    self.stringy |= targets
                    changed = True
        self.commands: list[str] = []
        self.code: list[str] = []
        self.sinks = False
        self.writes = False

    def _bind(self, *names: str) -> None:
        for n in names:
            self.binds[n] = self.binds.get(n, 0) + 1

    def _bind_args(self, a: ast.arguments) -> None:
        for x in [*getattr(a, "posonlyargs", []), *a.args, *a.kwonlyargs, a.vararg, a.kwarg]:
            if x is not None:
                self._bind(x.arg)

    def lit(self, node: ast.AST, depth: int = 0) -> str | None:
        """The string a literal expression gives: a str constant, an f-string or a concatenation of literals, or
        a name assigned once at module level to one; None when it is built at run time."""
        if depth > 20:
            return None
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return node.value
            return node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else None
        if isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    s: str | None = v.value
                elif isinstance(v, ast.FormattedValue):
                    s = self.lit(v.value, depth + 1)
                else:
                    s = None
                if s is None:
                    return None
                parts.append(s)
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.lit(node.left, depth + 1), self.lit(node.right, depth + 1)
            return None if left is None or right is None else left + right
        if isinstance(node, ast.Name) and node.id in self.once:
            return self.lit(self.once[node.id], depth + 1)
        return None

    def words(self, nodes: list[ast.expr]) -> str | None:
        parts = [self.lit(n) for n in nodes]
        return None if not parts or any(p is None for p in parts) else " ".join(_word(str(p)) for p in parts)

    def lit_cmd(self, node: ast.AST, depth: int = 0) -> str | None:
        """A command line from a literal string, or from a list or tuple of literals joined with spaces."""
        if depth > 20:
            return None
        if isinstance(node, (ast.List, ast.Tuple)):
            return self.words(list(node.elts))
        if isinstance(node, ast.Name) and node.id in self.once:
            return self.lit_cmd(self.once[node.id], depth + 1)
        return self.lit(node)

    def qual(self, node: ast.AST) -> str | None:
        """The dotted name a call goes to, with import aliases resolved; None for anything but names."""
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            b = self.qual(node.value)
            return f"{b}.{node.attr}" if b else None
        return None

    def segment(self, node: ast.AST) -> str | None:
        l0, c0, l1, c1 = (getattr(node, k, None) for k in ("lineno", "col_offset", "end_lineno", "end_col_offset"))
        if l0 is None or c0 is None or l1 is None or c1 is None:
            return None
        l0, l1 = l0 - 1, l1 - 1
        if l0 == l1:
            return self.lines[l0][c0:c1].decode("utf-8", "replace")
        return b"".join([self.lines[l0][c0:], *self.lines[l0 + 1 : l1], self.lines[l1][:c1]]).decode("utf-8", "replace")

    def command_of(self, call: ast.Call, qual: str) -> str | None:
        """The command line a sink runs, from literals only; None when it is built at run time."""
        args = call.args
        if any(isinstance(a, ast.Starred) for a in args):
            return None
        if qual == "tool.bash":
            payload = args[0] if args else None
            if isinstance(payload, ast.Dict):
                for k, v in zip(payload.keys, payload.values):
                    if isinstance(k, ast.Constant) and k.value == "command":
                        return self.lit(v)
                return ""  # a call that carries no command
            return next((self.lit(kw.value) for kw in call.keywords if kw.arg == "command"), None)
        m = OS_EXEC_RE.fullmatch(qual)
        if m:
            start = 2 if m.group(1) == "spawn" else 1
            if m.group(2) == "v":
                return self.lit_cmd(args[start]) if len(args) > start else None
            return self.words(args[start : len(args) - 1] if m.group(3) else args[start:])
        if qual == "asyncio.create_subprocess_exec":
            return self.words(args)
        node = args[0] if args else next((kw.value for kw in call.keywords if kw.arg in COMMAND_KEYWORDS), None)
        return None if node is None else self.lit_cmd(node)

    def writes_file(self, call: ast.Call, qual: str | None, final: str | None) -> bool:
        if final in FILE_WRITES:
            return not (qual or "").startswith(("sys.stdout.", "sys.stderr."))
        if final != "open":
            return False
        if qual in ("open", "io.open", "codecs.open", "builtins.open"):
            mode = call.args[1] if len(call.args) > 1 else None
        else:
            mode = call.args[0] if call.args else None
        mode = mode or next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
        if mode is None:
            return False
        return not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)) or any(c in mode.value for c in "wax")

    def call(self, node: ast.Call) -> bool:
        """Handle one call; True when its source is code to review (it carries string literals)."""
        qual = self.qual(node.func)
        final = qual.rsplit(".", 1)[-1] if qual else (node.func.attr if isinstance(node.func, ast.Attribute) else None)
        if qual in DANGEROUS_CALLS or (qual or "").startswith("runpy.") or final == "exec_module":
            raise _NoView
        if qual and ((qual in SINK_NAMES and (qual != "sh" or "sh" not in self.defs)) or OS_EXEC_RE.fullmatch(qual)):
            command = self.command_of(node, qual)
            if command is None:
                raise _NoView
            self.sinks = True
            if command:
                self.commands.append(command)
            return False
        if self.writes_file(node, qual, final):
            self.writes = True
        parts = [*node.args, *(kw.value for kw in node.keywords)]
        if final == "getattr":
            data = len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)
        else:
            data = final in DATA_CALLS or (qual or "").startswith("os.path.")
        if data or final in self.defs:
            return False
        if any(isinstance(x, ast.Name) and x.id in self.stringy for p in parts for x in ast.walk(p)):
            raise _NoView
        return any(_has_str(p) for p in parts) or bool(final and RISKY_CALL_RE.fullmatch(final))

    def run(self) -> tuple[list[str], list[str]]:
        stack: list[tuple[ast.AST, bool]] = [(self.tree, False)]
        while stack:
            node, covered = stack.pop()
            if isinstance(node, ast.Call) and self.call(node) and not covered:
                text = self.segment(node)
                if text is None:
                    raise _NoView
                self.code.append(text)
                covered = True
            stack.extend((c, covered) for c in reversed(list(ast.iter_child_nodes(node))))
        if self.sinks and self.writes:
            raise _NoView  # a script written, then run
        return list(dict.fromkeys(self.commands)), list(dict.fromkeys(self.code))


# What a cell itself shows about the path of each `shutil.rmtree`: a name assigned once, unconditionally at module level,
# before the call, from a literal, `tempfile.mkdtemp()`/`mkstemp()` or a path join of such parts
_OPAQUE_NAMES = frozenset({"exec", "eval", "compile", "globals", "locals", "vars", "setattr", "delattr", "__import__"})
_OPAQUE_ATTRS = frozenset({"chdir", "fchdir", "__dict__", "modules"})


class _Unproven(Exception):
    pass


class _Paths:
    def __init__(self, view: _View) -> None:
        self.view = view
        self.assigned: dict[str, tuple[ast.expr, tuple[int, int]]] = {}  # name -> value, where its statement ends
        for st in view.tree.body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1:
                target, value = st.targets[0], st.value
            elif isinstance(st, ast.AnnAssign) and st.value is not None:
                target, value = st.target, st.value
            else:
                continue
            end = (st.end_lineno or st.lineno, st.end_col_offset or 0)
            if isinstance(target, ast.Name):
                self.assigned[target.id] = (value, end)
            elif isinstance(target, ast.Tuple) and len(target.elts) == 2 and isinstance(target.elts[1], ast.Name) and isinstance(value, ast.Call) and self.qual(value.func) == "tempfile.mkstemp":
                self.assigned[target.elts[1].id] = (ast.Subscript(value=value, slice=ast.Constant(value=1), ctx=ast.Load()), end)

    def qual(self, node: ast.AST) -> str | None:
        """The dotted name, only through names bound once (an import that nothing rebinds)."""
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name) or self.view.binds.get(root.id, 0) > 1:
            return None
        return self.view.qual(node)

    def value(self, node: ast.expr, at: tuple[int, int], depth: int = 0) -> tuple[str, str]:
        """("lit", path) or ("fresh", what follows the temp object)."""
        if depth > 20:
            raise _Unproven("a path is built too deep to follow")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return "lit", node.value
        if isinstance(node, ast.Name):
            found = self.assigned.get(node.id)
            if self.view.binds.get(node.id) != 1 or found is None or found[1] > at:
                raise _Unproven(f"{node.id} is not assigned exactly once, unconditionally, before the delete in this cell")
            return self.value(found[0], at, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
            left, right = self.value(node.left, at, depth + 1), self.value(node.right, at, depth + 1)
            return self.add(left, right) if isinstance(node.op, ast.Add) else self.join(left, right)
        if isinstance(node, ast.JoinedStr):
            out = ("lit", "")
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    if part.format_spec is not None or part.conversion not in (-1, 115):
                        raise _Unproven("a path uses a format the reviewer does not follow")
                    out = self.add(out, self.value(part.value, at, depth + 1))
                else:
                    out = self.add(out, self.value(part, at, depth + 1))
            return out
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Call) and self.qual(node.value.func) == "tempfile.mkstemp" and isinstance(node.slice, ast.Constant) and node.slice.value == 1:
            return self.temporary(node.value)
        if isinstance(node, ast.Call) and not node.keywords or isinstance(node, ast.Call) and self.qual(node.func) == "tempfile.mkdtemp":
            name = self.qual(node.func)
            if name == "tempfile.mkdtemp":
                return self.temporary(node)
            if name in ("str", "os.fspath") and len(node.args) == 1:
                return self.value(node.args[0], at, depth + 1)
            if name in ("os.path.join", "pathlib.Path", "pathlib.PurePath") and node.args:
                out = self.value(node.args[0], at, depth + 1)
                for a in node.args[1:]:
                    out = self.join(out, self.value(a, at, depth + 1))
                return out
        raise _Unproven("a path comes from something the reviewer does not follow")

    def temporary(self, call: ast.Call) -> tuple[str, str]:
        """mkdtemp or mkstemp with only a plain suffix and prefix: a fresh object in the temp folder."""
        given = [*zip(("suffix", "prefix", "dir"), call.args), *((kw.arg, kw.value) for kw in call.keywords)]
        for name, node in given:
            text = node.value if isinstance(node, ast.Constant) else 0
            plain = isinstance(text, str) and not re.search(r"[/\\]", text)
            if not (name in ("suffix", "prefix") and (plain or text is None) or name in ("dir", "text") and text in (None, True, False)):
                raise _Unproven("a temp object is made outside the temp folder, or in a way the reviewer does not follow")
        return "fresh", ""

    @staticmethod
    def add(left: tuple[str, str], right: tuple[str, str]) -> tuple[str, str]:
        if right[0] == "fresh":
            if left != ("lit", ""):
                raise _Unproven("a temp path is used inside a longer path")
            return right
        if left[0] == "fresh" and not left[1] and right[1] and not right[1].startswith("/"):
            raise _Unproven("a path is a neighbour of the temp object, not below it")
        return left[0], left[1] + right[1]

    @staticmethod
    def join(left: tuple[str, str], right: tuple[str, str]) -> tuple[str, str]:
        """os.path.join: an absolute part starts over."""
        if right[0] == "fresh" or re.match(r"[/\\]|[A-Za-z]:", right[1]):
            return right
        base = left[1]
        if left[0] == "fresh" or (base and not base.endswith("/")):
            base = base if base.endswith("/") else base + "/"
        return left[0], base + right[1]


def rmtree_values(source: str) -> tuple[list[tuple[str, str]] | None, list[str]]:
    """The path of every `shutil.rmtree` call of a cell, each ("lit", path) or ("fresh", what follows a fresh temp
    object), or None with what is known when one of them is not proven."""
    try:
        tree = compile(source, "<code>", "exec", ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        paths = _Paths(_View(source, tree))
        calls: list[ast.Call] = []
        refs: list[ast.AST] = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and n.id in _OPAQUE_NAMES or isinstance(n, ast.Attribute) and n.attr in _OPAQUE_ATTRS or type(n).__name__ in ("MatchAs", "MatchStar", "MatchMapping"):
                return None, []
            targets = n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
            for t in targets:  # `tempfile.mkdtemp = ...`
                while isinstance(t, (ast.Attribute, ast.Subscript)):
                    t = t.value
                    if isinstance(t, ast.Name) and t.id in paths.view.aliases:
                        return None, []
            if isinstance(n, (ast.Name, ast.Attribute)) and (paths.view.qual(n) or "").split(".")[-1] == "rmtree":
                refs.append(n)
            if isinstance(n, ast.Call) and paths.qual(n.func) == "shutil.rmtree":
                calls.append(n)
        if not calls or len(refs) != len(calls):
            return None, []
        out = []
        for call in calls:
            node = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "path"), None)
            if node is None:
                return None, []
            out.append(paths.value(node, (call.lineno, call.col_offset)))
        return out, []
    except _Unproven as exc:
        return None, [str(exc)]
    except (SyntaxError, ValueError, RecursionError, MemoryError, IndexError, _NoView):
        return None, []


def python_view(source: str) -> tuple[list[str], list[str]] | None:
    """Read Python source as a syntax tree and return (commands, code): the shell command lines of the command
    sinks (subprocess, os.system, os.popen, os.exec*, os.spawn*, asyncio.create_subprocess_*, pty.spawn, a bare
    `sh(...)`, `tool.bash({...})`) rebuilt from literal arguments, and the source text of every other call that
    carries a string literal. Strings anywhere else (assignments, str.replace, print, regexes, commit messages)
    are data. None when the source cannot be accounted for: it does not parse, a command is built at run time,
    it uses exec or eval, a call the view does not know receives a name that carries a string, or it writes a
    file and runs a command (a script written, then run). Review the whole text then."""
    try:
        tree = compile(source, "<code>", "exec", ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        return _View(source, tree).run()
    except (SyntaxError, ValueError, RecursionError, MemoryError, IndexError, _NoView):
        return None
