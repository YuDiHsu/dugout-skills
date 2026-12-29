"""A Python code cell or heredoc body read as a syntax tree: only command sinks and calls with string literals are reviewed."""

from __future__ import annotations

import ast
import copy
import re


# A code cell, or a heredoc body fed to a Python interpreter, is read as a syntax tree: only command sinks
# (subprocess.run, os.system, ...) and calls that carry string literals are reviewed; a string that is plain
# data (an assignment, str.replace, print, a regex, a commit message) is not. What the view cannot account for
# (a command built at run time, exec or eval, a name handed to a call it does not know when the string in it is not
# certain, a script written and then run) gives None, and the caller reviews the whole text. A doubt always goes
# that way: the view may leave out only what is known to be data.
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
EXCEPTION_RE = re.compile(r"[A-Z]\w*(?:Error|Exception|Exit|Warning)")
# methods that put their arguments into the object they are called on
MUTATORS = frozenset({"append", "appendleft", "extend", "insert", "add", "update", "setdefault"})
# programs that run what they read on standard input
STDIN_RUNNERS = re.compile(r"(?:\S*[/\\])?(?:psql|mysql|sqlite3|trino|bash|sh|zsh|pwsh|powershell|cmd|ssh|wsl|oc|kubectl)(?:\.exe)?(?:\s|$)")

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


def _refs(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _parts(call: ast.Call) -> list[ast.expr]:
    return [*call.args, *(kw.value for kw in call.keywords)]


def _flows(tree: ast.AST) -> list[tuple[set[str], ast.AST]]:
    """(names, value) for the places where a value goes into names: assignments, loops, defaults, what a function
    returns (under its name), what a class body holds (under the class name), list.append and the like."""
    out: list[tuple[set[str], ast.AST]] = []
    stack: list[tuple[ast.AST, tuple[str, ...], tuple[str, ...]]] = [(tree, (), ())]
    while stack:
        n, functions, classes = stack.pop()
        if isinstance(n, ast.Assign):
            out += [(set(_names(t, True)), n.value) for t in n.targets]
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
            out.append((set(_names(n.target, True)), n.value))
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            out.append((set(_names(n.target, True)), n.iter))
        elif isinstance(n, ast.arguments):
            positional = [*getattr(n, "posonlyargs", []), *n.args]
            pairs = [*zip(reversed(positional), reversed(n.defaults)), *zip(n.kwonlyargs, n.kw_defaults)]
            out += [({a.arg}, d) for a, d in pairs if d is not None]
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in MUTATORS:
            out += [(set(_names(n.func.value, True)), v) for v in _parts(n)]
        value = getattr(n, "value", None)
        if value is not None and isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom)):
            out.append(({*functions, *classes}, value))
        elif value is not None and classes and isinstance(n, (ast.Assign, ast.AnnAssign)):
            out.append((set(classes), value))
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions = (*functions, n.name)
        elif isinstance(n, ast.ClassDef):
            classes = (*classes, n.name)
        stack.extend((c, functions, classes) for c in ast.iter_child_nodes(n))
    return out


def _spread(start: set[str], links: dict[str, set[str]]) -> set[str]:
    """start and every name reached from it."""
    reached, todo = set(start), list(start)
    while todo:
        for t in links.get(todo.pop(), ()):
            if t not in reached:
                reached.add(t)
                todo.append(t)
    return reached


class _Fill(ast.NodeTransformer):
    """Put the string a name is known to hold in the place of the name."""

    def __init__(self, known: dict[str, str]) -> None:
        self.known = known

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.Constant(self.known[node.id]) if node.id in self.known else node


class _Without(ast.NodeTransformer):
    """Leave out the calls that are reviewed on their own."""

    def __init__(self, calls: list[ast.Call]) -> None:
        self.calls = {id(c) for c in calls}

    def visit_Call(self, node: ast.Call) -> ast.AST:
        return ast.Name("_") if id(node) in self.calls else self.generic_visit(node)


class _View:
    def __init__(self, source: str, tree: ast.Module) -> None:
        self.tree = tree
        self.lines = _split_lines(source)
        self.aliases: dict[str, str] = {}
        self.defs: set[str] = set()
        self.binds: dict[str, int] = {}
        params: set[str] = set()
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
            elif isinstance(n, ast.arguments):
                for x in [*getattr(n, "posonlyargs", []), *n.args, *n.kwonlyargs, n.vararg, n.kwarg]:
                    if x is not None:
                        self._bind(x.arg)
                        params.add(x.arg)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    self._bind(*_names(t, False))
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.For, ast.AsyncFor, ast.comprehension)):
                self._bind(*_names(n.target, False))
            elif type(n).__name__ in ("MatchAs", "MatchStar", "MatchMapping"):  # not in ast before Python 3.10
                self._bind(*filter(None, (getattr(n, "name", None), getattr(n, "rest", None))))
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
        flows = _flows(tree)
        links: dict[str, set[str]] = {}
        for targets, value in flows:
            for r in _refs(value):
                links.setdefault(r, set()).update(targets)
        # stringy names carry a string: directly, or through another name
        self.stringy = _spread({t for targets, value in flows if _has_str(value) for t in targets}, links)
        self.passing = self._passing(_spread(params, links))
        self.commands: list[str] = []
        self.code: list[str] = []
        self.sinks = False
        self.writes = False
        # names that hold a string for certain: assigned once, at module level, to a plain one-line string
        self.known: dict[str, str] = {}
        for name, value in self.once.items():
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.isprintable():
                self.known[name] = value.value
        self.filled = False

    def _bind(self, *names: str) -> None:
        for n in names:
            self.binds[n] = self.binds.get(n, 0) + 1

    def _passing(self, given: set[str]) -> set[str]:
        """The functions and classes of this source that hand an argument (a name in given) to a call the view does not
        know: a string given to them is reviewed where they are called."""
        passing: set[str] = set()
        callers: dict[str, set[str]] = {}  # function of this source -> the functions that hand it an argument
        stack: list[tuple[ast.AST, tuple[str, ...]]] = [(self.tree, ())]
        while stack:
            n, owners = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                owners = (*owners, n.name)
            elif isinstance(n, ast.Call) and owners and any(_refs(p) & given for p in _parts(n)):
                qual, final = self.target(n, aliases=True)
                if final in self.defs:
                    callers.setdefault(str(final), set()).update(owners)
                elif not self.is_data(n, qual, final) and not EXCEPTION_RE.fullmatch(final or ""):
                    passing.update(owners)
            stack.extend((c, owners) for c in ast.iter_child_nodes(n))
        return _spread(passing, callers)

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

    def qual(self, node: ast.AST, aliases: bool = False, depth: int = 0) -> str | None:
        """The dotted name a call goes to, with import aliases resolved, and with aliases also a name assigned once to
        a name (`run = subprocess.run`); None for anything but names."""
        if depth > 20:
            return None
        if isinstance(node, ast.Name):
            other = self.once.get(node.id) if aliases else None
            if isinstance(other, (ast.Name, ast.Attribute)):
                return self.qual(other, aliases, depth + 1)
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            b = self.qual(node.value, aliases, depth + 1)
            return f"{b}.{node.attr}" if b else None
        return None

    def target(self, call: ast.Call, aliases: bool = False) -> tuple[str | None, str | None]:
        """(dotted name, last name) of what a call goes to."""
        qual = self.qual(call.func, aliases)
        return qual, qual.rsplit(".", 1)[-1] if qual else (call.func.attr if isinstance(call.func, ast.Attribute) else None)

    def is_sink(self, qual: str | None) -> bool:
        return bool(qual) and ((qual in SINK_NAMES and (qual != "sh" or "sh" not in self.defs)) or OS_EXEC_RE.fullmatch(qual or "") is not None)

    def is_data(self, call: ast.Call, qual: str | None, final: str | None) -> bool:
        """True for a call whose string arguments are data."""
        if final == "getattr":
            return len(call.args) > 1 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str)
        return final in DATA_CALLS or (qual or "").startswith("os.path.")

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
        """Handle one call; True when its source is code to review (it carries strings)."""
        qual, final = self.target(node)
        if qual in DANGEROUS_CALLS or (qual or "").startswith("runpy.") or final == "exec_module":
            raise _NoView
        parts = _parts(node)
        if self.is_sink(qual):
            command = self.command_of(node, str(qual))
            if command is None:
                raise _NoView
            self.sinks = True
            if command:
                self.commands.append(command)
            fed = [kw.value for kw in node.keywords if kw.arg == "input"]
            if not STDIN_RUNNERS.match(command) or not any(_has_str(v) or _refs(v) & self.stringy for v in fed):
                return False
            parts = fed  # `subprocess.run(["psql"], input=...)` runs its input
        elif self.is_sink(self.qual(node.func, aliases=True)):
            raise _NoView  # `run = subprocess.run`
        else:
            if self.writes_file(node, qual, final):
                self.writes = True
            # `log = cur.execute`: a data name this source binds to something else
            rebound = isinstance(node.func, ast.Name) and self.binds.get(node.func.id, 0) > (node.func.id in self.aliases)
            if final not in self.passing and (final in self.defs or (not rebound and self.is_data(node, qual, final))):
                return False
        carriers = {n for p in parts for n in _refs(p)} & self.stringy
        if not carriers <= self.known.keys():
            raise _NoView
        self.filled = self.filled or bool(carriers)
        return bool(carriers) or any(_has_str(p) for p in parts) or RISKY_CALL_RE.fullmatch(final or "") is not None

    def run(self) -> tuple[list[str], list[str]]:
        calls: list[ast.Call] = []
        stack: list[tuple[ast.AST, bool]] = [(self.tree, False)]
        while stack:
            node, covered = stack.pop()
            if isinstance(node, ast.Call) and self.call(node) and not covered:
                text = self.segment(node)
                if text is None:
                    raise _NoView
                self.code.append(text)
                calls.append(node)
                covered = True
            stack.extend((c, covered) for c in reversed(list(ast.iter_child_nodes(node))))
        if self.writes and (self.sinks or self.filled):
            raise _NoView  # a script written, then run, or a file written whose name may go to a call
        if self.filled:
            self.code += self.rest(calls)
        return list(dict.fromkeys(self.commands)), list(dict.fromkeys(self.code))

    def rest(self, calls: list[ast.Call]) -> list[str]:
        """For source where a name stands for a string in a reviewed call: those calls with the strings put in, and
        every other statement, one entry each. Together they hold all of the source but its comments, so the view
        is only finer than the whole text, never blinder."""
        joined: list[str] = []  # `with Producer(c) as p: p.produce(t, x)`: a rule may need both halves of the line
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)):
                s = n.value if isinstance(n.value, str) else n.value.decode("utf-8", "replace")
                if s.strip() and not s.isprintable():
                    raise _NoView  # a line break or a tab in a string would be written as an escape
            body = getattr(n, "body", None)
            if isinstance(n, ast.stmt) and isinstance(body, list) and body[0].lineno == n.lineno:
                joined.append(self.segment(n) or "")
        fill = _Fill(self.known)
        out = [ast.unparse(fill.visit(copy.deepcopy(c))) for c in calls]
        lines = ast.unparse(_Without(calls).visit(self.tree)).splitlines()
        return out + [f"_({s.strip()})" for s in [*joined, *lines] if s.strip()]  # `_(`: `type = ...` is not the command `type`


def python_view(source: str) -> tuple[list[str], list[str]] | None:
    """Read Python source as a syntax tree and return (commands, code): the shell command lines of the command
    sinks (subprocess, os.system, os.popen, os.exec*, os.spawn*, asyncio.create_subprocess_*, pty.spawn, a bare
    `sh(...)`, `tool.bash({...})`) rebuilt from literal arguments, and the source text of every other call that
    carries a string literal; a function defined here counts as such a call when it hands its arguments to one.
    Strings anywhere else (assignments, str.replace, print, regexes, commit messages) are data. When a name that
    holds one certain string goes to such a call, code also has the call with the string put in and every other
    statement (_View.rest). None when the source cannot be accounted for: it does not parse, a command is built at
    run time, it uses exec or eval, a call the view does not know receives a name that carries any other string, or
    it writes a file and also runs a command or hands a name to a call. Review the whole text then."""
    try:
        tree = compile(source, "<code>", "exec", ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        return _View(source, tree).run()
    except (SyntaxError, ValueError, RecursionError, MemoryError, IndexError, _NoView):
        return None
