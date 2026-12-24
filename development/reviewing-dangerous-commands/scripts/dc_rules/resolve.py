"""What one shell call itself shows about the variables and the folder of a delete (`fs-variable`, `fs-after-cd`).

A variable is known only when this call assigns it once, before the use, unconditionally, in the same shell, from a
literal, other known variables or `mktemp`; a known path goes through the ordinary path rules, and a fresh `mktemp`
object, or a path below it that a failed `mktemp` cannot turn into a path at the root, is allowed. Everything that is
not proven stays exactly as the ordinary rules read it: this module answers with their findings unchanged.
Part of the classifier in danger_classify.py."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .core import Finding, RANK
from .fs import LINK_RE, fs, path_finding
from .shell import CD_WORDS, _cd_folder, split_segments, target_words, tokenize


class _Give(Exception):
    """The script cannot be read as a whole: nothing about it is known."""


class _Unknown(Exception):
    """One value is not proven; the message says why, for the judge."""


class Word:
    __slots__ = ("raw", "parts", "backslash")

    def __init__(self, raw: str, parts: list[tuple[str, Any, bool]], backslash: bool) -> None:
        self.raw, self.parts, self.backslash = raw, parts, backslash  # parts: (lit|var|sub|other, value, quoted)

    def text(self) -> str | None:
        """The word when nothing in it expands, else None."""
        return "".join(p[1] for p in self.parts) if all(p[0] == "lit" for p in self.parts) else None

    def expands(self) -> bool:
        return any(p[0] != "lit" for p in self.parts)


class Cmd:
    __slots__ = ("index", "assigns", "words", "redirs", "depth", "stmt", "op", "piped", "background", "negated", "sub")

    def __init__(self, depth: int, stmt: int, op: str | None, sub: bool) -> None:
        self.index = -1
        self.assigns: list[tuple[str, Word, bool, str]] = []  # name, value, appended, raw word
        self.words: list[Word] = []
        self.redirs: list[tuple[str, Word]] = []
        self.depth, self.stmt, self.op, self.sub = depth, stmt, op, sub
        self.piped = self.background = self.negated = False

    def name(self) -> str:
        return self.words[0].text() or "" if self.words else ""


# ------------------------------------------------------------------------------------------------------------- lexing

NAME_RE = re.compile(r"[A-Za-z_]\w*")
ASSIGN_WORD_RE = re.compile(r"([A-Za-z_]\w*)(\+?)=")
OPERATORS = ("&&", "||", ";;&", ";;", ";&", "|&", "&>>", "&>", "<<<", "<<-", "<<", ">>", ">&", "<&", ">|", "<>", ";", "&", "|", "(", ")", "<", ">", "\n")
REDIRECTS = frozenset(("&>>", "&>", "<<<", "<<-", "<<", ">>", ">&", "<&", ">|", "<>", "<", ">"))
META = " \t\r\n;&|()<>"


def _closing(text: str, i: int, open_: str, close: str) -> int:
    """The index of the bracket that closes the one before text[i], quotes and nesting respected."""
    depth, n = 1, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c in "\"'`":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" and c != "'" else 1
            if j >= n:
                raise _Give
            i = j + 1
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if not depth:
                return i
        i += 1
    raise _Give


def _dollar(text: str, i: int, quoted: bool) -> tuple[tuple[str, Any, bool], int]:
    """The part that starts at the `$` at text[i], and where it ends."""
    nxt = text[i + 1 : i + 2]
    if nxt == "(":
        if text[i + 2 : i + 3] == "(":
            end = _closing(text, i + 2, "(", ")")
            if re.search(r"<<=|>>=|(?<![<>=!])=(?!=)|\+\+|--", text[i + 3 : end]):
                raise _Give  # arithmetic that assigns
            return ("other", text[i : end + 1], quoted), end + 1
        end = _closing(text, i + 2, "(", ")")
        return ("sub", text[i + 2 : end], quoted), end + 1
    if nxt == "[":
        raise _Give
    if nxt == "{":
        end = _closing(text, i + 2, "{", "}")
        body = text[i + 2 : end]
        m = re.fullmatch(r"([A-Za-z_]\w*)(?:(:\?|\?|:-|-)(.*))?", body, re.S)
        if m:
            return ("var", (m.group(1), m.group(2) or "", m.group(3) or ""), quoted), end + 1
        if re.match(r"[A-Za-z_]\w*(?:\[[^\]]*\])?:?=|[A-Za-z_]\w*\[[^\]]*=", body):
            raise _Give  # `${T:=x}` and `${a[T=1]}` assign
        return ("other", text[i : end + 1], quoted), end + 1
    if not quoted and nxt == "'":
        j = i + 2
        while j < len(text) and text[j] != "'":
            j += 2 if text[j] == "\\" else 1
        if j >= len(text):
            raise _Give
        return ("other", text[i : j + 1], quoted), j + 1
    m = NAME_RE.match(text, i + 1)
    if m:
        return ("var", (m.group(), "", ""), quoted), m.end()
    if nxt and (nxt.isdigit() or nxt in "@*#?$!-"):
        return ("other", text[i : i + 2], quoted), i + 2
    return ("lit", "$", quoted), i + 1


def _backtick(text: str, i: int, quoted: bool) -> tuple[tuple[str, Any, bool], int]:
    j = i + 1
    while j < len(text) and text[j] != "`":
        j += 2 if text[j] == "\\" else 1
    if j >= len(text):
        raise _Give
    return ("sub", text[i + 1 : j], quoted), j + 1


def _word(text: str, i: int) -> tuple[Word, int]:
    start, n = i, len(text)
    parts: list[tuple[str, Any, bool]] = []
    backslash = False

    def lit(value: str, quoted: bool) -> None:
        if parts and parts[-1][0] == "lit" and parts[-1][2] == quoted:
            parts[-1] = ("lit", parts[-1][1] + value, quoted)
        else:
            parts.append(("lit", value, quoted))

    while i < n and text[i] not in META:
        c = text[i]
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise _Give
            lit(text[i + 1 : j], True)
            i = j + 1
        elif c == '"':
            i += 1
            lit("", True)
            while i < n and text[i] != '"':
                d = text[i]
                if d == "\\" and text[i + 1 : i + 2] in ('"', "\\", "$", "`", "\n"):
                    backslash = backslash or text[i + 1] == "\\"
                    lit(text[i + 1].replace("\n", ""), True)
                    i += 2
                elif d == "$":
                    part, i = _dollar(text, i, True)
                    parts.append(part)
                elif d == "`":
                    part, i = _backtick(text, i, True)
                    parts.append(part)
                else:
                    backslash = backslash or d == "\\"
                    lit(d, True)
                    i += 1
            if i >= n:
                raise _Give
            i += 1
        elif c == "\\":
            if text[i + 1 : i + 2] == "\n":
                i += 2
                continue
            backslash = True
            lit(text[i + 1 : i + 2], True)
            i += 2
        elif c == "$":
            part, i = _dollar(text, i, False)
            parts.append(part)
        elif c == "`":
            part, i = _backtick(text, i, False)
            parts.append(part)
        else:
            lit(c, False)
            i += 1
    return Word(text[start:i], parts, backslash), i


def _lex(text: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """The tokens ("w", Word) and ("op", text), and the bodies of unquoted heredocs (the shell expands them)."""
    out: list[tuple[str, Any]] = []
    pending: list[tuple[str, bool, bool]] = []  # delimiter, `<<-`, quoted
    expanded: list[str] = []
    want: str | None = None  # the heredoc operator that waits for its delimiter
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r":
            i += 1
        elif c == "\\" and text[i + 1 : i + 2] == "\n":
            i += 2
        elif c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "<>" and text[i + 1 : i + 2] == "(":
            raise _Give  # process substitution
        else:
            op = next((o for o in OPERATORS if text.startswith(o, i)), None)
            if op is None:
                word, i = _word(text, i)
                if word.raw.isdigit() and text[i : i + 1] in ("<", ">"):
                    continue  # the descriptor of a redirection
                if word.raw.endswith("=") and text[i : i + 1] == "(":
                    raise _Give  # an array
                out.append(("w", word))
                if want:
                    pending.append(("".join(p[1] for p in word.parts if p[0] == "lit"), want == "<<-", any(p[2] for p in word.parts)))
                    want = None
                continue
            i += len(op)
            out.append(("op", op))
            if op in ("<<", "<<-"):
                want = op
            elif op == "\n" and pending:
                for delim, dash, quoted in pending:
                    body: list[str] = []
                    while i < n:
                        j = text.find("\n", i)
                        line = text[i:] if j < 0 else text[i:j]
                        i = n if j < 0 else j + 1
                        line = line.rstrip("\r")
                        if (line.lstrip("\t") if dash else line) == delim:
                            break
                        body.append(line)
                    if not quoted:
                        expanded.append("\n".join(body))
                pending = []
    return out, expanded


def _words_of(text: str) -> tuple[str, ...]:
    """The raw words of one segment, without redirections and leading grouping: how a segment is matched to a command."""
    try:
        tokens, _ = _lex(text)
    except (_Give, RecursionError):
        return ()
    out: list[str] = []
    skip = False
    for kind, value in tokens:
        if kind == "op":
            skip = value in REDIRECTS
        elif skip:
            skip = False
        elif out or value.raw not in ("{", "!", "then", "do", "else"):
            out.append(value.raw)
    return tuple(out)


# ------------------------------------------------------------------------------------------------------------ parsing

def _parse(text: str, out: list[Cmd], poisoned: set[str], sub: bool = False, level: int = 0) -> None:
    """Append the simple commands of text to out, in order, each followed by those inside its substitutions."""
    if level > 6:
        raise _Give
    tokens, expanded = _lex(text)
    for body in expanded:
        if re.search(r"\$\(\(|\$\{[A-Za-z_]\w*:?=", body):
            raise _Give
    depth = stmt = 0
    op: str | None = None
    first_of_stmt = 0  # index in out of the statement's first command
    cur = Cmd(depth, stmt, op, sub)
    negated = False

    def flush() -> None:
        nonlocal cur, negated
        if cur.words or cur.assigns or cur.redirs:
            cur.negated = negated
            cur.piped = cur.piped or cur.op in ("|", "|&")
            out.append(cur)
            inner = [p[1] for w in [*cur.words, *[a[1] for a in cur.assigns], *[r[1] for r in cur.redirs]] for p in w.parts if p[0] == "sub"]
            inner += [p[1][2] for w in cur.words for p in w.parts if p[0] == "var" and ("$(" in p[1][2] or "`" in p[1][2])]
            for s in inner:
                _parse(s, out, poisoned, True, level + 1)
            negated = False
        cur = Cmd(depth, stmt, op, sub)

    i, n = 0, len(tokens)
    while i < n:
        kind, value = tokens[i]
        i += 1
        if kind == "w":
            raw = value.raw
            if not cur.words and not cur.assigns and not cur.redirs:
                if raw in ("if", "while", "until", "{"):
                    depth += 1
                    cur.depth = depth
                    continue
                if raw in ("fi", "done", "}"):
                    depth -= 1
                    cur.depth = depth
                    if depth < 0:
                        raise _Give
                    continue
                if raw in ("then", "elif", "else", "do", "time"):
                    continue
                if raw == "!":
                    negated = True
                    continue
                if raw in ("case", "esac", "select", "function", "coproc"):
                    raise _Give
                if raw == "for":
                    if i >= n or tokens[i][0] != "w" or not NAME_RE.fullmatch(tokens[i][1].raw):
                        raise _Give
                    poisoned.add(tokens[i][1].raw)
                    depth += 1
                    cur.depth = depth
                    i += 1
                    while i < n and tokens[i][0] == "w":
                        for p in tokens[i][1].parts:
                            if p[0] == "sub":
                                _parse(p[1], out, poisoned, True, level + 1)
                        i += 1
                    continue
                if raw == "[[":
                    cur.words.append(value)
                    while i < n:
                        kind2, value2 = tokens[i]
                        i += 1
                        if kind2 == "w":
                            cur.words.append(value2)
                            if value2.raw == "]]":
                                break
                    continue
            m = ASSIGN_WORD_RE.match(raw)
            if m and not cur.words and value.parts and value.parts[0][0] == "lit" and not value.parts[0][2] and value.parts[0][1].startswith(m.group()):
                head = value.parts[0][1][len(m.group()) :]
                parts = ([("lit", head, False)] if head else []) + value.parts[1:]
                cur.assigns.append((m.group(1), Word(raw[len(m.group()) :], parts, value.backslash), bool(m.group(2)), raw))
            else:
                cur.words.append(value)
        elif value in REDIRECTS:
            if i < n and tokens[i][0] == "w":
                cur.redirs.append((value, tokens[i][1]))
                i += 1
        elif value == "\n" and not (cur.words or cur.assigns or cur.redirs) and op in ("&&", "||", "|", "|&"):
            continue  # the line goes on
        elif value in ("&&", "||", "|", "|&"):
            if value in ("|", "|&"):
                if cur.words or cur.assigns or cur.redirs:
                    cur.piped = True
                elif out:
                    out[-1].piped = True
            flush()
            op = value
            cur.op = op
        elif value in (";", "\n", "&"):
            flush()
            if value == "&":
                for c in out[first_of_stmt:]:
                    c.background = True
            stmt += 1
            op = None
            first_of_stmt = len(out)
            cur = Cmd(depth, stmt, op, sub)
        elif value == "(":
            if cur.words or cur.assigns:
                raise _Give  # a function definition
            if i < n and tokens[i] == ("op", "("):
                raise _Give  # arithmetic
            depth += 1
            cur.depth = depth
        elif value == ")":
            flush()
            depth -= 1
            cur.depth = depth
            if depth < 0:
                raise _Give
        else:
            raise _Give  # `;;` and friends
    flush()


# ----------------------------------------------------------------------------------------------------------- meaning

# builtins that change variables, names or the shell in ways this module does not follow
OPAQUE = frozenset(("eval", "source", ".", "trap", "alias", "unalias", "shopt", "enable", "hash", "let", "declare", "typeset", "local", "readonly", "fc"))
# variables that change how the rest of the call is read
SENSITIVE = frozenset(("IFS", "PATH", "BASH_ENV", "ENV", "CDPATH", "LD_PRELOAD", "SHELLOPTS", "BASHOPTS", "GLOBIGNORE"))
PREFIX_WORDS = ("command", "builtin", "nohup")
TEMP_VARS = ("TMPDIR", "TEMP", "TMP")
# first parts below an empty temp variable that would name something real at the file-system root
SYSTEM_DIRS = frozenset((
    "bin", "boot", "cygdrive", "dev", "etc", "home", "lib", "lib32", "lib64", "libx32", "media", "mnt", "opt", "proc", "root", "run", "sbin",
    "srv", "sys", "tmp", "usr", "var", "users", "windows", "program files", "program files (x86)", "programdata", "library", "system",
    "applications", "volumes", "private",
))
# commands that cannot put a link into a temp folder: only between these may a delete go below its first level
LINKLESS = frozenset((
    "", "mktemp", "set", "echo", "printf", "cat", "ls", "mkdir", "touch", "cd", "test", "[", "[[", "true", "false", "sleep", "rm", "rmdir",
    "grep", "head", "tail", "wc", "pwd", "sort", "date", "exit", "return", "export",
))
MOUNT_RE = re.compile(r"(?<![\w.-])(?:mount|bindfs|sshfs)(?![\w.-])", re.I)
GLOB_CHARS = re.compile(r"[*?\[]")


class Value:
    __slots__ = ("kind", "text", "root", "guarded")

    def __init__(self, kind: str, text: str, root: Cmd | None = None, guarded: bool = False) -> None:
        self.kind, self.text, self.root, self.guarded = kind, text, root, guarded  # kind: lit | fresh | temp; text: the value, or what follows the object


class Script:
    def __init__(self, text: str) -> None:
        every: list[Cmd] = []
        self.poisoned: set[str] = set()
        _parse(text, every, self.poisoned)
        self.every = every
        self.main = [c for c in every if not c.sub]
        for i, c in enumerate(self.main):
            c.index = i
        self.assigns: dict[str, list[tuple[Cmd, Word]]] = {}
        for c in every:
            self._read(c)
        self.links = LINK_RE.search(text) is not None
        self.mounts = MOUNT_RE.search(text) is not None
        self.linkless = not self.links and all(c.name() in LINKLESS and not (c.words and c.words[0].expands()) for c in every)

    def _write(self, name: str) -> None:
        if name in SENSITIVE:
            raise _Give
        self.poisoned.add(name)

    def _read(self, c: Cmd) -> None:
        for name, value, appended, _raw in c.assigns:
            if name in SENSITIVE:
                raise _Give
            if c.words or appended or c.sub or c.depth or c.piped or c.background or c.negated:
                self.poisoned.add(name)
            else:
                self.assigns.setdefault(name, []).append((c, value))
        words = c.words
        while words and words[0].text() in PREFIX_WORDS:
            words = [w for w in words[1:]]
            while words and words[0].raw.startswith("-"):
                words = words[1:]
        if not words:
            return
        head = words[0]
        if head.expands() and not any(p[0] == "lit" and "/" in p[1] for p in head.parts):
            raise _Give  # the command word could be any builtin
        tool, args = head.text() or "", words[1:]
        if tool in OPAQUE:
            raise _Give
        if tool == "[[" and any(w.raw in ("-eq", "-ne", "-lt", "-le", "-gt", "-ge") for w in args) and any("=" in w.raw or "++" in w.raw or "--" in w.raw for w in args):
            raise _Give  # arithmetic inside `[[ ]]` can assign
        if tool == "export":
            for w in args:
                if w.raw.startswith("-"):
                    continue
                m = ASSIGN_WORD_RE.match(w.raw)
                if m:
                    self._write(m.group(1))
                elif w.expands():
                    raise _Give
        elif tool in ("unset", "read", "mapfile", "readarray", "getopts"):
            for w in args:
                text = w.text()
                if text is None:
                    raise _Give
                if NAME_RE.fullmatch(text):
                    self._write(text)
        elif tool == "printf":
            for k, w in enumerate(args):
                if w.raw.startswith("-v"):
                    name = w.raw[2:] or (args[k + 1].text() if k + 1 < len(args) else None)
                    if not name or not NAME_RE.fullmatch(name):
                        raise _Give
                    self._write(name)
        elif tool == "set":
            for w in args:
                if w.raw == "--":
                    break
                if not re.fullmatch(r"[-+][euxo]+|pipefail|errexit|nounset|xtrace", w.raw):
                    raise _Give
        elif tool == "wait" and any(w.raw.startswith("-") and "p" in w.raw for w in args):
            raise _Give

    # ------------------------------------------------------------------------------------------------ order and failure

    def first_of_statement(self, c: Cmd) -> bool:
        return c.op is None

    def chained(self, a: Cmd, use: Cmd) -> bool:
        """`use` runs only after `a` succeeded: one `&&` chain, with no `||` in front of `a`."""
        if a.stmt != use.stmt or a.negated or a.piped:
            return False
        if any(c.stmt == a.stmt and c.op == "||" for c in self.main[: a.index + 1]):
            return False
        return all(c.op == "&&" for c in self.main[a.index + 1 : use.index + 1])

    def sole(self, c: Cmd) -> bool:
        return sum(1 for x in self.main if x.stmt == c.stmt) == 1

    def errexit(self, before: Cmd) -> bool:
        on = False
        for c in self.main[: before.index]:
            if c.name() != "set":
                continue
            flags = [w.raw for w in c.words[1:]]
            option = {flags[k + 1] for k, f in enumerate(flags[:-1]) if re.fullmatch(r"-[euxo]*o", f)}
            unset = {flags[k + 1] for k, f in enumerate(flags[:-1]) if re.fullmatch(r"\+[euxo]*o", f)}
            if any(re.fullmatch(r"\+[euxo]*e[euxo]*", f) for f in flags) or "errexit" in unset:
                on = False
            elif (any(re.fullmatch(r"-[euxo]*e[euxo]*", f) for f in flags) or "errexit" in option) and not c.depth and not c.piped and not c.background and self.sole(c):
                on = True
        return on

    def stops_on_failure(self, a: Cmd) -> bool:
        """A failure of `a` ends the script: `|| exit`, or errexit in force."""
        if a.depth or a.piped or a.background or a.negated:
            return False
        nxt = self.main[a.index + 1] if a.index + 1 < len(self.main) else None
        if a.op is None and nxt is not None and nxt.stmt == a.stmt and nxt.op == "||" and not nxt.depth and nxt.name() in ("exit", "return"):
            return True
        return self.sole(a) and self.errexit(a)

    def guards(self, a: Cmd, use: Cmd) -> bool:
        """`use` cannot run when the command substitution of assignment `a` failed."""
        if sum(1 for _n, w, _a, _r in a.assigns for p in w.parts if p[0] == "sub") != 1:
            return False
        return self.chained(a, use) or self.stops_on_failure(a)

    # ------------------------------------------------------------------------------------------------ values

    def variable(self, name: str, op: str, arg: str, use: Cmd, seen: frozenset[str] = frozenset()) -> Value:
        if name in self.poisoned:
            raise _Unknown(f"{name} is changed by a command that may not run, or runs in another shell")
        found = self.assigns.get(name, [])
        if not found:
            if name in TEMP_VARS and (op in ("", ":?", "?") or (op == ":-" and arg == "/tmp")):
                return Value("temp", "")
            raise _Unknown(f"{name} is not assigned in this call")
        if len(found) > 1:
            raise _Unknown(f"{name} is assigned more than once in this call")
        a, word = found[0]
        if name in seen or a.index >= use.index or not (a.op is None or self.chained(a, use)):
            raise _Unknown(f"{name} is not certainly assigned before this use")
        value = self.value(word, a, seen | {name})
        if op in (":?", "?"):
            if value.kind == "fresh" and not value.text:
                return Value("fresh", "", value.root, True)
            if value.kind == "lit" and not value.text:
                raise _Unknown(f"{name} is empty")
        elif op in (":-", "-"):
            if value.kind != "lit" or re.search(r"[$`\\~]", arg):
                raise _Unknown(f"{name} has a default the reviewer does not follow")
            return value if value.text else Value("lit", arg)
        return value

    def value(self, word: Word, at: Cmd, seen: frozenset[str] = frozenset()) -> Value:
        """What the word expands to in command `at`."""
        if word.backslash:
            raise _Unknown("a value holds a backslash")
        parts = [p for p in word.parts if p[:2] != ("lit", "")]
        if len(parts) == 1 and parts[0][0] == "sub":
            return self.mktemp(parts[0][1], at, seen)
        out = Value("lit", "")
        for kind, part, quoted in word.parts:
            if kind == "lit":
                if not quoted and (part.startswith("~") and not out.text and out.kind == "lit" or "{" in part):
                    raise _Unknown("a value uses `~` or braces")
                out.text += part
            elif kind == "var":
                value = self.variable(*part, at, seen)
                if value.kind == "lit":
                    if value.text.startswith("//"):
                        raise _Unknown(f"{part[0]} looks like a network path")
                    out.text += value.text
                elif out.kind == "lit" and not out.text:
                    out = Value(value.kind, value.text, value.root, value.guarded)
                else:
                    raise _Unknown(f"{part[0]} is used inside a longer path")
            else:
                raise _Unknown("a value is built from a substitution or an expansion the reviewer does not follow")
        return out

    def mktemp(self, inner: str, at: Cmd, seen: frozenset[str]) -> Value:
        """A fresh object in a temp folder, from `$(mktemp ...)`."""
        cannot = _Unknown("a value is the output of a command")
        cmds: list[Cmd] = []
        _parse(inner, cmds, set(), True)
        if len(cmds) != 1 or cmds[0].assigns or not cmds[0].words or cmds[0].words[0].raw != "mktemp":
            raise cannot
        if any((op, w.raw) != (">", "/dev/null") or "2>/dev/null" not in inner for op, w in cmds[0].redirs):
            raise cannot
        args = cmds[0].words[1:]
        in_tmp = False  # the template is a name in the temp folder, not in the current one
        folder: Word | None = None
        template: Word | None = None
        k = 0
        while k < len(args):
            raw = args[k].raw
            if raw in ("--directory", "--quiet") or re.fullmatch(r"-[dq]+", raw):
                pass
            elif re.fullmatch(r"-[dq]*t", raw) or raw == "--tmpdir":
                in_tmp = True
            elif re.fullmatch(r"-[dq]*p", raw) and k + 1 < len(args):
                k += 1
                folder = args[k]
            elif raw.startswith("--tmpdir="):
                tail = raw[len("--tmpdir=") :]
                folder = _lex(tail)[0][0][1] if tail else None
                in_tmp = True
            elif raw.startswith("-") or template is not None:
                raise cannot
            else:
                template = args[k]
            k += 1
        if folder is not None and not self.in_temp(self.value(folder, at, seen), strict=False):
            raise cannot
        if template is not None:
            value = self.value(template, at, seen)
            text = value.text
            if re.search(r"\s", text) or GLOB_CHARS.search(text) or ".." in text.split("/") or "XXX" not in text:
                raise cannot
            if "/" in text or value.kind != "lit":
                if not self.in_temp(value, strict=True):
                    raise cannot
            elif not in_tmp and folder is None:
                raise cannot  # relative to the current folder
        return Value("fresh", "", at)

    def in_temp(self, value: Value, strict: bool) -> bool:
        if value.kind == "temp":
            return value.text.startswith("/") or (not strict and not value.text)
        if value.kind != "lit" or ".." in value.text.split("/"):
            return False
        for root in ("/tmp", tempfile.gettempdir().replace("\\", "/")):
            if value.text.startswith(root + "/") or (not strict and value.text.rstrip("/") == root):
                return True
        return False


class Resolver:
    """The reading of one bash text. `command(segment, findings)` gives the findings of the segment's delete: the
    ordinary ones unchanged unless the script proves what the variables and the folder are. `notes` collects what is
    known about the values that stayed unproven, for the judge."""

    def __init__(self, text: str, kept: str, ad: dict[str, Any], root: Path) -> None:
        self.ad, self.root = ad, root
        self.notes: list[str] = []
        self.segments: dict[tuple[str, ...], int] | None = None
        self.kept = kept
        self.script: Script | None = None
        if "$" in text or re.search(r"(?<![\w.-])cd(?![\w.-])", text):
            try:
                self.script = Script(text)
            except (_Give, _Unknown, RecursionError, IndexError):
                pass

    def command(self, seg: str, toks: list[str], today: list[Finding], cwd: str | None) -> list[Finding]:
        script = self.script
        if script is None:
            return today
        key = _words_of(seg)
        cmds = [c for c in script.main if tuple([a[3] for a in c.assigns] + [w.raw for w in c.words]) == key]
        if not cmds or cmds[0].name() not in ("rm", "find"):
            return today
        if any(p[0] in ("sub", "other") for c in cmds for _op, w in c.redirs for p in w.parts):
            return today  # a substitution in a redirection runs a command of its own
        if self.segments is None:
            self.segments = {}
            for s in split_segments(self.kept):
                words = _words_of(s)
                self.segments[words] = self.segments.get(words, 0) + 1
        if self.segments.get(key) != len(cmds):
            return today  # the same words also run elsewhere, such as in a heredoc fed to a shell
        results = []
        for c in cmds:
            results.append(self._delete(c, toks, target_words(seg), today, cwd))
        first = results[0]
        same = [(f.decision, f.rule, f.why, f.obj) for f in first]
        return first if all([(f.decision, f.rule, f.why, f.obj) for f in r] == same for r in results[1:]) else today

    def _targets(self, c: Cmd) -> list[Word]:
        words = c.words[1:]
        if c.name() == "find":
            end = next((k for k, w in enumerate(words) if w.raw.startswith("-")), len(words))
            return words[:end] or [Word(".", [("lit", ".", False)], False)]
        out: list[Word] = []
        options = True
        for w in words:
            if options and w.raw == "--":
                options = False
            elif not (options and w.raw.startswith("-")):
                out.append(w)
        return out

    def _delete(self, c: Cmd, toks: list[str], words: list[str | None], today: list[Finding], cwd: str | None) -> list[Finding]:
        assert self.script is not None
        targets = self._targets(c)
        folders = self._folders(c)
        expands = any(w.expands() for w in targets)
        if not expands:
            if folders is None:
                return today
            if cwd is not None and all(isinstance(f, str) for f in folders):
                if len(folders) == 1:
                    return today
                old = fs(toks, self.ad, self.root, str(self.root), words, self.script.links if self.script else False)
                worst = max((RANK[f.decision] for f in today), default=0)
                return today + [f for f in old if RANK[f.decision] > worst]
        if not any(f.rule in ("fs-variable", "fs-after-cd") for f in today):
            return today
        if c.name() == "find" and any(w.raw in ("-L", "-follow") or w.raw.startswith("-exec") for w in c.words[1:]):
            return today
        label = "find -delete" if c.name() == "find" else "rm recursive delete"
        out: dict[tuple[str, str, str, str], Finding] = {}
        try:
            for w in targets:
                for f in self._target(w, c, folders, label):
                    out.setdefault((f.decision, f.rule, f.why, f.obj), f)
        except (_Unknown, _Give, RecursionError, IndexError) as exc:
            self._note(str(exc))
            return today
        found = list(out.values())
        if any(f.decision == "judge" for f in found):
            for w in targets:
                for kind, part, _quoted in w.parts:
                    if kind == "var":
                        value = self.script.variable(*part, c)  # proven above
                        self._note(f"{part[0]} is {value.text} in this call" if value.kind == "lit" else f"{part[0]} names a temp object of this call")
        return found

    def _note(self, note: str) -> None:
        if note and note not in self.notes:
            self.notes.append(note)

    def _folders(self, use: Cmd) -> list[str | Value] | None:
        """The folders `use` may run in: paths, or a fresh temp object. None: the ordinary tracking stands."""
        script = self.script
        assert script is not None
        old = str(self.root)
        cds = [c for c in script.main if c.name() in CD_WORDS or c.name() in ("popd", "pushd")]
        if not cds:
            return [old]
        cd = cds[0]
        if len(cds) != 1 or cd.name() != "cd":
            return None
        if cd.index > use.index:
            return [old]
        if cd.depth or cd.piped or cd.background or cd.negated:
            return None
        words = [w for w in cd.words[1:] if w.raw not in ("-P", "-L", "--")]
        if len(words) != 1:
            return None
        word = words[0]
        new: str | Value
        needs_old = False
        if not word.expands():
            found = _cd_folder((tokenize(word.raw) or [None])[0], old)
            if found is None:
                return None
            new = found
        else:
            try:
                value = script.value(word, cd)
            except (_Unknown, _Give) as exc:
                self._note(str(exc))
                return None
            unquoted = any(p[0] == "var" and not p[2] for p in word.parts)
            if value.kind == "lit":
                if not value.text or (unquoted and (re.search(r"\s", value.text) or GLOB_CHARS.search(value.text))) or value.text.startswith(("~", "-")) or "\\" in value.text:
                    return None
                found = _cd_folder(value.text, old)
                if found is None:
                    return None
                new = found
            elif value.kind == "fresh":
                assert value.root is not None
                if not (value.guarded or script.guards(value.root, cd)):
                    if unquoted:
                        self._note("a failed mktemp would make this `cd` go to the home folder")
                        return None
                    needs_old = True  # `cd ""` stays where it was
                new = value
            else:
                return None
        sure = script.chained(cd, use) or script.stops_on_failure(cd)
        return [new] if sure and not needs_old else [old, new]

    def _target(self, word: Word, c: Cmd, folders: list[str | Value] | None, label: str) -> list[Finding]:
        script = self.script
        assert script is not None
        if not word.expands():
            text = (tokenize(word.raw) or [""])[0] if word.backslash else str(word.text())
            relative = not re.match(r"(?:[/\\~]|[A-Za-z]:)", text)
            if relative and folders is None:
                raise _Unknown("the folder of this delete is not known")
            out = []
            for folder in (folders if relative and folders else [str(self.root)]):
                if isinstance(folder, str):
                    f = path_finding(text, self.ad, self.root, folder, label, script.links)
                    if f:
                        out.append(f)
                elif not re.fullmatch(r"[\w./*?+@=,:-]+", text):
                    raise _Unknown("a target below a temp folder is not a plain path")
                else:
                    assert folder.root is not None
                    below = text[2:] if text.startswith("./") else text
                    self._fresh(Value("fresh", folder.text + "/" + below, folder.root), word, c)
            return out
        if word.backslash:
            raise _Unknown("a target holds a backslash")
        if any(p[0] == "lit" and not p[2] and ("{" in p[1] or "}" in p[1]) for p in word.parts):
            raise _Unknown("a target uses braces")
        value = script.value(word, c)
        for kind, part, quoted in word.parts:
            if kind == "var" and not quoted:
                inner = script.variable(*part, c)
                if inner.kind == "lit" and (re.search(r"\s", inner.text) or GLOB_CHARS.search(inner.text)):
                    raise _Unknown(f"{part[0]} is used unquoted and its value splits or expands")
        names = ", ".join(dict.fromkeys(p[1][0] for p in word.parts if p[0] == "var"))
        if value.kind == "fresh":
            self._fresh(value, word, c)
            return []
        if value.kind == "temp":
            self._temp(value)
            return []
        path = re.sub(r"//+", "/", value.text)
        if not path or value.text.startswith("//") and word.raw.lstrip('"').startswith("/") or re.search(r"[\\$%`]|^[A-Za-z]:|^~", path):
            raise _Unknown(f"{names} names a path the reviewer does not follow")
        out = []
        relative = not path.startswith("/")
        if relative and (folders is None or not all(isinstance(f, str) for f in folders)):
            raise _Unknown("the folder of this delete is not known")
        for folder in (folders if relative and folders else [str(self.root)]):
            assert isinstance(folder, str)
            f = path_finding(path, self.ad, self.root, folder, label, script.links)
            if f:
                f.why = f"{f.why} (this call sets {names})"
                out.append(f)
            elif script.links:
                raise _Unknown("the call creates a link")
        return out

    def _below(self, rest: str) -> None:
        """A path below a folder must stay below it."""
        for part in rest.split("/"):
            if part == ".." or (part.startswith(".") and GLOB_CHARS.search(part)):
                raise _Unknown("a target can lead out of the folder it starts in")

    def _fresh(self, value: Value, word: Word, c: Cmd) -> None:
        """Allow a delete of a fresh mktemp object or below it, else say why not."""
        script = self.script
        assert script is not None and value.root is not None
        guarded = value.guarded or script.guards(value.root, c)
        if script.mounts:
            raise _Unknown("the call mounts a file system")
        if not value.text:
            if c.name() == "find" and not guarded and any(p[0] == "var" and not p[2] for p in word.parts):
                raise _Unknown("a failed mktemp would make `find` delete the current folder")
            return
        if not value.text.startswith("/"):
            raise _Unknown("a target is a neighbour of the temp object, not below it")
        rest = value.text[1:]
        self._below(rest)
        if not guarded:
            raise _Unknown("a variable is assigned from mktemp in this call, but a failed mktemp does not stop the call before this delete (`&&`, `set -e` or `${NAME:?}` would)")
        if script.links or ((not rest or "/" in rest) and not script.linkless):
            raise _Unknown("a link made in this call could lead the delete out of the temp folder")

    def _temp(self, value: Value) -> None:
        """Allow a path strictly below the inherited temp folder, else say why not."""
        script = self.script
        assert script is not None
        rest = value.text[1:] if value.text.startswith("/") else ""
        head = rest.split("/")[0]
        drive = os.name == "nt" and len(head) == 1 and head.isalpha()  # Git Bash: `/c` is a drive
        if not head or GLOB_CHARS.search(head) or head in (".", "..") or head.lower() in SYSTEM_DIRS or drive:
            raise _Unknown("a target is the inherited temp folder itself, or does not start below it with a plain name")
        self._below(rest)
        if script.mounts or script.links or ("/" in rest and not script.linkless):
            raise _Unknown("a link made in this call could lead the delete out of the temp folder")
