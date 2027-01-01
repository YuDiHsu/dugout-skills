"""Reading a command text: segments, heredocs, redirections, wrappers, tokens, quoted command lines, folder tracking (`cd`)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .core import base
from .pyview import python_view


TOK_RE = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'|\S+")
STR_RE = re.compile(r"\"((?:[^\"\\\n]|\\.)*)\"|'([^'\n]*)'")
LIST_RE = re.compile(r"\[\s*([\"'])(kubectl|oc|helm|git|rm|aws|mc|gsutil|gcloud|rclone|psql|mysql)\1\s*,([^\]]*)\]")
# first word of a segment that only prints or searches text: its quoted words are not commands
SKIP_FIRST = {
    "rg", "grep", "egrep", "fgrep", "echo", "printf", "cat", "sed", "awk", "head", "tail", "less", "more", "ls",
    "type", "findstr", "write-output", "write-host", "select-string", "get-content", "man", "which", "where",
    "help", "get-help", "get-command", "tldr", "whatis", "apropos",
}


def split_segments(text: str) -> list[str]:
    """Split at ; && || | & and line ends outside quotes (redirections such as 2>&1 stay whole)."""
    return [seg for seg, _ in split_operators(text)]


def split_operators(text: str, whole: bool = False) -> list[tuple[str, str]]:
    """The segments of split_segments, each with the operator that ends it ("" for the last; a line end is ";").
    `whole`: what bash runs to build a word (`$( ... )`, backticks) stays in its segment, for substitutions()."""
    segs: list[tuple[str, str]] = []
    cur: list[str] = []
    quote = ""
    i, n = 0, len(text)

    def flush(operator: str = "") -> None:
        s = "".join(cur).strip()
        if s:
            segs.append((s, operator))
        cur.clear()

    while i < n:
        c = text[i]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                cur.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = ""
        elif whole and c == "\\" and text[i + 1 : i + 2] in ("`", "$", "<", ">"):
            cur.append(text[i : i + 2])
            i += 2
            continue
        elif whole and (c == "`" or (c in "$<>" and text[i + 1 : i + 2] == "(")):
            stop = min((_tick_end(text, i + 1) if c == "`" else _closing(text, i + 2)) + 1, n)
            cur.append(text[i:stop])
            i = stop
            continue
        elif c in "\"'":
            quote = c
            cur.append(c)
        elif c in ";\n":
            flush(";")
        elif c in "&|":
            operator = c
            if text[i + 1 : i + 2] == c:
                operator = c + c
                i += 1
            elif c == "&" and (text[i + 1 : i + 2] == ">" or (i > 0 and text[i - 1] in "<>")):
                cur.append(c)
                i += 1
                continue
            flush(operator)
        else:
            cur.append(c)
        i += 1
    flush()
    return segs


# heredocs: `<<EOF`, `<<-EOF`, `<<'EOF'`, `<<"EOF"`, `<<\\EOF`; `<<<` is a here-string, not a heredoc
HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|(\\?)([A-Za-z_][\w.-]*))")
# tools that only write a heredoc body out as text: their body is data, not commands
TEXT_FEEDERS = ("cat", "tee", "echo", "printf")
# words that run text as code when they appear on a heredoc's line (`| bash`, `&& sh x.sh`, `| xargs`)
HEREDOC_RUNNERS = re.compile(
    r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|cmd|powershell|pwsh|python[\d.]*|py|node|bun|deno|ruby|perl|php|uv|xargs|eval"
    r"|source|ssh|kubectl|oc|helm|psql|pg_restore|mysql|mariadb|sqlcmd|sqlite3|mongosh|clickhouse-client|duckdb)(?![\w.-])",
    re.I,
)
# heredoc feeders whose body is code the classifier reviews as a code cell (SQL, rmtree, storage calls)
CODE_FEEDERS = re.compile(
    r"(?<![\w.-])(?:python[\d.]*|py|node|bun|deno|ruby|perl|php|psql|pg_restore|mysql|mariadb|sqlcmd|sqlite3|mongosh"
    r"|clickhouse-client|duckdb)(?![\w.-])",
    re.I,
)


def _mask_quotes(line: str) -> str:
    """The line with quoted text blanked (same length), except a quoted heredoc delimiter (`<<'EOF'`)."""
    out, i = list(line), 0
    while i < len(line):
        c = line[i]
        if c in "\"'":
            j = line.find(c, i + 1)
            j = len(line) - 1 if j < 0 else j
            if not re.search(r"<<-?[ \t]*$", line[:i]):
                out[i : j + 1] = "_" * (j + 1 - i)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def _text_feeder(seg: str) -> bool:
    toks = tokenize(seg)
    while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0])):
        toks = toks[1:]
    if not toks:
        return False
    tool = base(toks[0])
    return tool in TEXT_FEEDERS or (tool == "git" and "commit" in (t.lower() for t in toks[1:3]))


# Python interpreters that read their program from standard input (`python -`, `uv run --no-project python -`):
# a heredoc body fed to one is Python source the classifier can read as a syntax tree (python_view)
PYTHON_RE = re.compile(r"python[\d.]*|py|pypy[\d.]*")
PYTHON_STDIN_FLAG_RE = re.compile(r"-[uBIEsSOqbd]*")
UV_VALUE_FLAGS = {"--with", "-w", "--python", "-p", "--project", "--directory", "--group", "--extra", "--env-file", "--with-requirements", "--index", "--config-file"}


def _python_stdin(head: str) -> bool:
    """The command words before a `<<` run a Python interpreter on standard input."""
    toks = tokenize(head)
    while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0])):
        toks = toks[1:]
    if len(toks) >= 2 and base(toks[0]) == "uv" and toks[1] == "run":
        toks = toks[2:]
        while toks and toks[0].startswith("-"):
            toks = toks[2:] if toks[0] in UV_VALUE_FLAGS else toks[1:]
    if not toks or not PYTHON_RE.fullmatch(base(toks[0])):
        return False
    return all(PYTHON_STDIN_FLAG_RE.fullmatch(t) for t in toks[1:])


# global flags of this script that take a value (`--root X`); `--no-log` takes none
OWN_VALUE_FLAGS = {"--root", "--adapter", "--log", "--tool", "--language", "--check", "--platform", "--skill-path", "--part", "--managed-skill-dir", "--managed-adapter"}


def own_cli_text(toks: list[str]) -> bool:
    """The segment runs this script's `explain` or `classify`, whose arguments are sample text the script only
    prints a verdict for: `python danger_classify.py --root X explain '<sample command>'`. Any other
    subcommand (`grant` writes the grants file) and any other script keep the normal reading."""
    toks = list(toks)
    while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0])):
        toks = toks[1:]
    if len(toks) >= 2 and base(toks[0]) == "uv" and toks[1] == "run":
        toks = toks[2:]
        while toks and toks[0].startswith("-"):
            toks = toks[2:] if toks[0] in UV_VALUE_FLAGS else toks[1:]
    if not toks or not PYTHON_RE.fullmatch(base(toks[0])):
        return False
    toks = toks[1:]
    while toks and toks[0].startswith("-"):  # `py -3`, `python -u`
        toks = toks[1:]
    if not toks or toks[0].strip("\"'").replace("\\", "/").rsplit("/", 1)[-1] != "danger_classify.py":
        return False
    toks = toks[1:]
    while toks and toks[0].startswith("-"):
        toks = toks[2:] if toks[0] in OWN_VALUE_FLAGS else toks[1:]
    return bool(toks) and toks[0] in ("explain", "classify")


def shell_words(text: str) -> list[tuple[int, int, bool]]:
    """(start, end, is_operator) of the top-level shell words of text: quotes and backslashes keep a word
    whole; `;`, a line end, `&`, `|`, `(` and `)` outside quotes are one-character operators."""
    out: list[tuple[int, int, bool]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r":
            i += 1
        elif c == "\\" and text[i + 1 : i + 2] == "\n":
            i += 2
        elif c in ";\n&|()":
            out.append((i, i + 1, True))
            i += 1
        else:
            start = i
            while i < n and text[i] not in " \t\r;\n&|()":
                if text[i] == "\\":
                    i += 2
                elif text[i] in "'\"":
                    q = text[i]
                    i += 1
                    while i < n and text[i] != q:
                        i += 2 if q == '"' and text[i] == "\\" else 1
                    i += 1
                else:
                    i += 1
            out.append((start, min(i, n), False))
    return out


def _heredocs(text: str) -> tuple[str, list[tuple[str, tuple[list[str], list[str]] | None]]]:
    """split_heredocs with each returned body paired with its python_view (None when the body is not read as
    a Python syntax tree)."""
    lines = text.split("\n")
    kept: list[str] = []
    code: list[tuple[str, tuple[list[str], list[str]] | None]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        masked = _mask_quotes(line)
        if "<<" not in masked:
            continue
        docs: list[tuple[bool, bool, str, str, bool]] = []  # (data, expands, dash, delimiter, python stdin) in order
        segs = split_segments(masked)
        for k, seg in enumerate(segs):
            for m in HEREDOC_RE.finditer(seg):
                data = _text_feeder(seg) and not HEREDOC_RUNNERS.search(" ".join(segs[k + 1 :]) + " " + seg[m.end() :])
                expands = m.group(5) is not None and not m.group(4)  # unquoted: $(...) and `...` in the body run
                docs.append((data, expands, m.group(1), m.group(2) or m.group(3) or m.group(5), _python_stdin(seg[: m.start()])))
        runs_code = CODE_FEEDERS.search(masked) is not None
        # a Python body is parsed only when nothing else on its line runs or feeds code
        only_python = len(docs) == 1 and all(PYTHON_RE.fullmatch(w.lower()) or w.lower() == "uv" for w in (x.group(0) for x in HEREDOC_RUNNERS.finditer(masked)))
        for data, expands, dash, delim, python in docs:
            body: list[str] = []
            while i < len(lines):
                cur = lines[i].rstrip("\r")
                i += 1
                if (cur.lstrip("\t") if dash else cur) == delim:
                    break
                body.append(lines[i - 1])
            joined = "\n".join(body)
            expanding = expands and re.search(r"\$\(|`", joined) is not None
            view = python_view(joined) if python and only_python and not expanding else None
            if view is not None:  # data to the shell: reviewed through its view, not as shell lines
                code.append((joined, view))
            elif not data or expanding:
                kept += body
                if runs_code:
                    code.append((joined, None))
    return "\n".join(kept), code


def split_heredocs(text: str) -> tuple[str, list[str]]:
    """Remove heredoc bodies that only text tools receive (`cat > f <<EOF`, `git commit -F - <<EOF`): they
    are data. A body is kept, as lines read like commands as before, when its line also runs code (`| bash`,
    `psql <<EOF`, `kubectl apply -f - <<EOF`); bodies fed to an interpreter or database client are also
    returned, to be reviewed as code. A body fed to a Python interpreter (`python - <<EOF`, nothing else
    running code on the line) that python_view can read is returned but not kept: its strings are data."""
    kept, bodies = _heredocs(text)
    return kept, [body for body, _ in bodies]


# a redirection word (`2>&1`, `>out`, `&>out`, `<in`, `>>log`, `2>/dev/null`, `<<EOF`); an operator with nothing after
# it (`>`, `2>>`) takes the next word as its target
REDIRECT_WORD_RE = re.compile(r"(?:\d*|&)(?:>>|>&|<&|<<<|<<|>|<)(\S*)")


def without_redirects(raws: list[str]) -> list[str]:
    """The raw words without redirections and their targets: a redirection is not an argument of the command.
    A quoted word is data and stays."""
    out: list[str] = []
    skip = False
    for r in raws:
        if skip:
            skip = False
            continue
        m = None if _quoted(r) else REDIRECT_WORD_RE.fullmatch(r)
        if m:
            skip = not m.group(1)
        else:
            out.append(r)
    return out


# The redirections that only silence a command, as the last words of a segment: each unquoted and after a blank that is
# not escaped. Nothing else is taken from a delete's targets.
QUIET_TAIL_RE = re.compile(r"(?:(?<!\\)[ \t]+(?:[12]?>/dev/null|&>/dev/null|2>&1))+[ \t]*\Z")


def tokenize(s: str, argv: bool = False, keep_empty: bool = False) -> list[str]:
    """The words of s with quotes removed. argv: without redirections and their targets, for the arguments of a command.
    keep_empty: a quoted empty word (`""`) stays as an empty string, which it is as an argument."""
    out = []
    raws = [m.group(0) for m in TOK_RE.finditer(s)]
    for t in without_redirects(raws) if argv else raws:
        raw_t = t
        if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
            t = t[1:-1]
        else:
            t = t.strip("\"'(),;`")
        if t or (keep_empty and argv and raw_t in ("\"\"", "''")):
            out.append(t)
    return out


# JSON keys whose string values are commands or code: other strings in a JSON object or array are data
JSON_COMMAND_KEYS = {"command", "cmd", "commands", "script", "code", "shell", "sql", "statement", "statements", "args", "argv"}


def _json_strings(value: Any) -> list[str]:
    """Every string under a command key: a list of strings (`argv`) also gives its joined command line."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out = [s for v in value for s in _json_strings(v)]
        if value and all(isinstance(v, str) for v in value):
            out.append(" ".join(value))
        return out
    if isinstance(value, dict):
        return [s for v in value.values() for s in _json_strings(v)]
    return []


def _json_commands(value: Any) -> list[str]:
    """The command strings of a parsed JSON value: only string values under JSON_COMMAND_KEYS."""
    if isinstance(value, dict):
        out: list[str] = []
        for k, v in value.items():
            out += _json_strings(v) if isinstance(k, str) and k.lower() in JSON_COMMAND_KEYS else _json_commands(v)
        return out
    if isinstance(value, list):
        return [s for v in value for s in _json_commands(v)]
    return []


def _json_data(s: str) -> list[str] | None:
    """The command strings inside a quoted string that is a JSON object or array (None: it is not JSON)."""
    t = s.strip()
    if t[:1] not in ("{", "["):
        return None
    for candidate in (t, t.replace('\\"', '"')):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        return _json_commands(value) if isinstance(value, (dict, list)) else None
    return None


def texts_of(seg: str, depth: int = 0) -> list[str]:
    """The segment, every quoted string inside it that has white space, and every ["kubectl", "delete", ...]
    list joined into one command line, so a command inside code or after `bash -c` is read like a plain one.
    A quoted string without white space is a word, not a command line. A quoted JSON object or array is
    data: only its string values under a command key (`command`, `cmd`, `script`, `sql`, `args`, ...) count."""
    out = [seg]
    if depth >= 2:
        return out
    for m in STR_RE.finditer(seg):
        s = m.group(1) if m.group(1) is not None else m.group(2)
        if len(s) <= 3 or not re.search(r"\s", s):
            continue
        commands = _json_data(s)
        if commands is None:
            out += texts_of(s, depth + 1)
        else:
            for c in commands:
                out += texts_of(c, depth + 1)
    for m in LIST_RE.finditer(seg):
        items = [m.group(2)]
        for part in m.group(3).split(","):
            lit = re.fullmatch(r"\s*[rf]?([\"'])(.*)\1\s*", part, re.S)
            items.append(lit.group(2) if lit else "$VALUE")
        out.append(" ".join(items))
    return out


def until_operator(args: list[str]) -> list[str]:
    """The arguments of a command word, up to the first shell operator token (`|`, `||`, `&&`, `;`, `&`)."""
    for k, a in enumerate(args):
        if a in ("|", "||", "&&", ";", "&"):
            return args[:k]
    return args


def tool_word(toks: list[str], i: int) -> str:
    """The base name of toks[i] when it can be the command word. A path or an .exe name counts only at the
    start of a text or after wrappers, shells, their flags and VAR=value words (`sudo -u root /usr/bin/oc`);
    as an argument (`cp "$T/oc.exe" x`) it is a file name and gives ""."""
    t = toks[i]
    if not ("/" in t or "\\" in t or t.lower().endswith(".exe")) or _command_start(toks) == i:
        return base(t)
    value = False  # the word before is a flag that may take this word as its value
    for p in toks[:i]:
        if base(p) in COMMAND_PREFIXES or p.lower() in COMMAND_PREFIXES or base(p) in WRAPPERS or base(p) in SHELLS or ASSIGN_RE.fullmatch(p):
            value = False
        elif p.startswith("-") or re.fullmatch(r"/[A-Za-z]", p):
            value = True
        elif value:
            value = False
        else:
            return ""
    return base(t)


COMMAND_PREFIXES = {"sudo", "xargs", "time", "command", "env", "nohup", "exec", "doas", "ssh", "powershell", "pwsh", "cmd", "bash", "sh", "-c", "/c", "&", "call"}

ABS_RE = re.compile(r"^(?:/|[A-Za-z]:/)")
GIT_BASH_DRIVE_RE = re.compile(r"^/([A-Za-z])(?:/|$)")
HOME_FORM_RE = re.compile(r"(?:~|\$home|\$\{home\}|\$env:(?:userprofile|home)|%userprofile%|%homepath%)(?:/(.*))?", re.I | re.S)


def _cd_target(args: list[str]) -> str | None:
    """The folder word of a cd-like command's arguments (flags such as `-P`, `-Path`, `/d` skipped); None for none."""
    rest = [a for a in args if not (a.startswith("-") and len(a) > 1)]
    if len(rest) > 1 and rest[0].lower() == "/d":
        rest = rest[1:]
    return rest[0] if rest else None


def _cd_folder(target: str | None, cwd: str | None) -> str | None:
    """The folder a cd to `target` reaches from `cwd`; None when it cannot be known (`cd -`, variables,
    command substitution, `~user`, a relative target from an unknown folder)."""
    def home(rest: str = "") -> str | None:
        try:
            return os.path.normpath(os.path.join(str(Path.home()), rest))
        except (RuntimeError, KeyError):
            return None

    if target is None:  # a bare `cd` goes home
        return home()
    norm = target.replace("\\", "/")
    m = HOME_FORM_RE.fullmatch(norm)
    if m:
        rest = m.group(1) or ""
        return None if re.search(r"[$%`]", rest) else home(rest)
    if norm == "-" or norm.startswith("~") or re.search(r"[$%`]", norm):
        return None
    if os.name == "nt":
        g = GIT_BASH_DRIVE_RE.match(norm)
        if g:  # Git Bash `/c/x` is `C:/x`
            norm = f"{g.group(1).upper()}:/{norm[g.end():]}"
    if ABS_RE.match(norm):
        return os.path.normpath(norm)
    return None if cwd is None else os.path.normpath(os.path.join(cwd, norm))


# constructs that may change the folder, or skip a cd, in a way Folders does not follow
_UNSEEN_CD_RE = re.compile(
    r"(?<![\w./-])(?:if|then|else|for|while|until|case|function|command|builtin|eval|source|exec|trap|alias)(?![\w./-])|(?:^|[;&|(\n])\s*[.!{]\s|\(\)"
)
_TMP_CD_RE = re.compile(r"(?<![\w./\\-])(?:cd|pushd)(?:\s+-\S*)*\s+[\"']?/tmp/+[^\s\"';&|]+[\"']?")
_OR_ELSE_RE = re.compile(r"\s*\|\|\s*(?:exit(?:\s+\d+)?|cd\s+/tmp)[ \t]*(?:[;\n]|&&|$)")
_DELETE_WORD_RE = re.compile(r"(?<![\w.-])(?:rm|rmdir|rd|del|erase|ri|remove-item|find|truncate)(?:\.exe)?(?![\w.-])", re.I)  # what fs() reads


def surely_moved(text: str) -> bool:
    """A delete behind `cd /tmp...` in text runs there: nothing in the text hides another cd, and one to a folder that may be
    missing leads to the delete through `&&` only, or ends the call when it fails."""
    if _UNSEEN_CD_RE.search(text):
        return False
    last = max((m.start() for m in _DELETE_WORD_RE.finditer(text)), default=len(text))
    return all(_OR_ELSE_RE.match(text, m.end()) or not re.search(r"[;\n|]", text[m.end() : last]) for m in _TMP_CD_RE.finditer(text))


def plainly(text: str) -> str:
    """text as bash reads it where that differs from its look: continued lines joined, comments left out, `>|` written `>`
    and `\\-x` written `-x`. It is read in addition to text, so a mistake here never lets anything pass."""
    if not re.search(r"\\\r?\n|#|>\||\\-", text):
        return text
    text = re.sub(r"\\\r?\n", "", text)
    out: list[str] = []
    quote = ""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        starts = not quote and (i == 0 or text[i - 1] in " \t\n;&|()")
        if c == "#" and starts:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if c == "\\" and quote != "'" and i + 1 < n:
            out.append(text[i + 1] if starts and text[i + 1] == "-" else text[i : i + 2])
            i += 2
            continue
        if c in "\"'" and quote in ("", c):
            quote = "" if quote else c
        out.append(c)
        i += 2 if not quote and text[i : i + 2] == ">|" else 1
    return "".join(out)


def substitutions(text: str, ticks: bool = True) -> list[str]:
    """The commands of every outermost `$( ... )`, `<( ... )`, `>( ... )` and backtick pair of text that bash runs: not in
    single quotes, not behind a backslash, not the arithmetic of `$(( ... ))`. One that stays open reaches to the end. `ticks`: a backtick
    starts a command (in PowerShell it is an escape)."""
    out: list[str] = []
    quote = ""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
        elif quote == "'" or (c in "\"'" and quote in ("", c)):
            quote = c if not quote else "" if c == quote else quote
            i += 1
        elif c == "`" and ticks:
            stop = _tick_end(text, i + 1)
            out.append(text[i + 1 : stop].replace("\\`", "`"))
            i = stop + 1
        elif text[i + 1 : i + 2] == "(" and (c == "$" or (c in "<>" and not quote)):
            stop = _closing(text, i + 2)
            inner = text[i + 2 : stop]
            if c == "$" and inner[:1] == "(" and _closing(inner, 1) == len(inner) - 1:
                out += substitutions(inner[1:-1], ticks)  # arithmetic
            else:
                out.append(inner)
            i = stop + 1
        else:
            i += 1
    return [s for s in out if s.strip()]


def _tick_end(text: str, i: int) -> int:
    """Where the backtick stands that ends a command begun before i, len(text) when there is none."""
    while i < len(text) and text[i] != "`":
        i += 2 if text[i] == "\\" else 1
    return min(i, len(text))


def _closing(text: str, i: int) -> int:
    """Where the `)` stands that closes a group begun before i, len(text) when there is none."""
    depth, quote = 1, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c in "()":
            depth += 1 if c == "(" else -1
            if not depth:
                return i
        i += 1
    return len(text)


class Folders:
    """The folder relative paths are read from along a line. `now` is None once a cd led somewhere unknown. `also` holds
    the folders the shell may be in instead: a `cd` behind `&&` did not run when the command before it failed, one behind
    `||` did. Call `enter` before a segment, `leave` after it."""

    def __init__(self, start: str | None) -> None:
        self.now = start
        self.also: list[str | None] = []
        self._pushed: list[str | None] = []
        self._outside: list[str | None] = []  # the folders around the open `( ... )`
        self._skipped: list[str | None] = []  # the other folder of a cd in this chain that may not have run
        self._before = ";"                    # the operator before the segment
        self._first = start                   # where the chain began: behind `||` its cd may have failed
        self._behind_or = False
        self._closes = 0

    def enter(self, seg: str) -> None:
        signs = [seg[a:b] for a, b, operator in shell_words(seg) if operator] if "(" in seg or ")" in seg else []
        groups = len(seg) - len(seg.lstrip("("))
        inner = signs.count("(") - groups - signs.count(")")  # `$( ... )` that stays open, or below 0 what closes a group
        self._outside += [self.now] * (groups + max(inner, 0))
        self._closes = max(-inner, 0)

    def leave(self, operator: str) -> None:
        for _ in range(self._closes):
            if self._outside:
                self.now = self._outside.pop()
        if operator == "&":  # the whole chain ran beside the line
            self.now = self._first
        if operator != "&&":
            self.also += self._skipped
            self._skipped = []
        if operator not in ("&&", "||", "|"):
            self._first, self._behind_or = self.now, False
        self._behind_or = self._behind_or or operator == "||"
        self._before = operator

    def others(self) -> list[str | None]:
        """Every folder but `now` that the command read next may run in."""
        return [*self.also, *([self._first] if self._behind_or and self._first != self.now else [])]

    def popd(self) -> None:
        self.now = self._pushed.pop() if self._pushed else None

    def cd(self, seg: str, words: list[str], operator: str) -> None:
        """Follow the cd-like command `words`; one that is part of a pipe or runs beside the line moves nothing."""
        pushes = words[0].lower() == "pushd"
        if pushes:
            self._pushed.append(self.now)
        if operator in ("|", "&") or self._before == "|":
            return
        target = _cd_target(words[1:])
        # tokenize drops backticks, so a command substitution is looked for in the segment itself
        there = None if "`" in seg or (pushes and target is None) else _cd_folder(target, self.now)
        if self._before == "||":
            self.also.append(there)  # what follows runs here or there
            return
        if self._before == "&&":
            self._skipped.append(self.now)
        self.also = [f for f in (_cd_folder(target, f) for f in self.also) if f != there]
        self.now = there


# words that run the word after them; their flags and VAR=value words are skipped
WRAPPERS = ("sudo", "doas", "env", "nohup", "time", "command", "exec", "nice", "xargs", "call", "timeout", "stdbuf")
# the flags of a wrapper that take the next word as their value (`nice -n 10`, `sudo -u root`, `stdbuf -o L`)
WRAPPER_FLAG_VALUES = {
    "sudo": {"-u", "-g", "--user", "--group"},
    "doas": {"-u"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "xargs": {"-n", "-I", "-L", "-P", "-d", "-E", "-s", "-a"},
}
SHELLS = ("bash", "sh", "zsh", "dash", "ksh", "cmd", "powershell", "pwsh")
CD_WORDS = ("cd", "pushd", "set-location", "sl", "chdir")
CD_INSIDE_RE = re.compile(r"(?<![\w./\\-])(?:cd|pushd|popd|set-location|sl|chdir)(?![\w./\\-])", re.I)
ASSIGN_RE = re.compile(r"\w+=.*", re.S)
LIST_WORD_RE = re.compile(r"[^\s\"'`;&|()<>#=$%*?\[\]\\^{}]+")


def _quoted(raw: str) -> bool:
    return len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'"


# words of the shell that stand before a command, not a tool of their own
KEYWORDS = ("do", "then", "else", "elif", "if", "while", "until", "!", "{")
_LITERAL_RE = re.compile(r"([A-Za-z_]\w*)=(?:\"([\w./:=,@ -]*\w)\"|'([\w./:=,@ -]*\w)'|([\w./:=,@-]+))")
# with one of these a name may get another value in a way that does not show it
_RENAMES_RE = re.compile(
    r"(?<![\w-])(?:(?:eval|source|IFS|alias|trap|read|mapfile|readarray|getopts|declare|typeset|local|unset)(?!\w)|printf\s+[\"']?-)|(?:^|[;&|\n])\s*\.\s"
)


# names the shell itself gives a value
_SHELL_NAMES = ("_", "UID", "EUID", "PPID", "RANDOM", "SRANDOM", "LINENO", "SECONDS", "SHLVL", "OPTIND", "OPTARG", "REPLY", "PWD", "OLDPWD", "HISTCMD")


def _only_read_plainly(name: str, text: str) -> bool:
    """Every mention of $name is a word of the line itself that bash replaces: in single quotes, behind a backslash, or in a
    text that another shell runs, it means something else."""
    use = rf"\$(?:{name}|\{{{name}\}})"
    word = re.compile(rf"(?:-n=?|--namespace=)?(?:{use}|\"{use}\")")
    seen = sum(word.fullmatch(text[a:b]) is not None for a, b, operator in shell_words(text) if not operator)
    return seen == len(re.findall(rf"\$\{{?[!#]?{name}(?!\w)", text))


def literal_variables(text: str) -> dict[str, list[str]]:
    """The words of each variable that a bash text sets once, as a command of its own before any compound command, to a
    literal, and names nowhere else but to read it (`n="-n demo"; oc $n get pods`)."""
    if "=" not in text or "$" not in text or "<<" in text or _RENAMES_RE.search(text):
        return {}
    out: dict[str, list[str]] = {}
    before = ";"
    for seg, operator in split_operators(text):
        if UNSURE_RE.search(seg) or seg.split(None, 1)[0] in (*KEYWORDS, "for", "case", "select", "function"):
            break
        m = _LITERAL_RE.fullmatch(seg)
        if m and before == ";" and operator in (";", "&&"):
            named = re.findall(rf"(?<![\w$\\-])(?<!\$\{{){m.group(1)}(?!\w)", text)
            if len(named) == 1 and m.group(1) not in _SHELL_NAMES and _only_read_plainly(m.group(1), text):
                out[m.group(1)] = (m.group(2) or m.group(3) or m.group(4) or "").split()
        before = operator
    return out


def with_values(words: list[str], known: dict[str, list[str]]) -> list[str]:
    """words with the known variables put in: a word that is one becomes its words, inside a longer word only a single one."""
    out: list[str] = []
    for w in words:
        whole = re.fullmatch(r"\$(?:(\w+)|\{(\w+)\})", w)
        if whole and (whole.group(1) or whole.group(2)) in known:
            out += known[whole.group(1) or whole.group(2)]
            continue
        for m in re.finditer(r"\$(?:(\w+)|\{(\w+)\})", w):
            value = known.get(m.group(1) or m.group(2))
            if value is not None and len(value) == 1:
                w = w.replace(m.group(0), value[0])
        out.append(w)
    return out


def plain_quoted(word: str) -> bool:
    """True for a word that is exactly one quoted string whose content shell does not expand: single-quoted, or
    double-quoted with no `$` and no backtick (so also no `\\$`). `"x"$(cat .env)` and `'a'b` are not."""
    if len(word) < 2 or word[-1] != word[0] or word[0] not in "'\"":
        return False
    inner = word[1:-1]
    if word[0] == "'":
        return "'" not in inner
    if "$" in inner or "`" in inner:
        return False
    i = 0
    while i < len(inner):
        if inner[i] == "\\":
            i += 2
            if i > len(inner):  # the backslash escapes the closing quote
                return False
        elif inner[i] == '"':
            return False
        else:
            i += 1
    return True


# What a shell may read otherwise than shell_words does (comments, substitutions, here-documents, functions, escaped
# quotes, PowerShell's quotes and here-strings): with any of it, where a quoted text starts and ends is not certain.
UNSURE_RE = re.compile(r"[`#<(){}\u2018-\u201e]|\$['\"]|[\\@]['\"]|--%")
# the programs, with the first words of their arguments, that never run a text they are given: they send, print or search it.
# None writes it into a file of its caller's choice (`sd`, `tee`): a later command, or a git hook, could run that file.
# Tools of a harness (`mcp__...`) only by their whole name: another one may be a remote shell
_TEXT_COMMAND_RE = re.compile(
    r"(?:jq|git (?:commit|add|status|diff|log|show)|gh (?:issue|pr) (?:create|edit|comment)"
    r"|echo|printf|cat|head|tail|ls|rg|grep|egrep|fgrep|findstr|which|date|true|cd|pushd"
    r"|mcp__context7_resolve_library_id|mcp__context7_query_docs|mcp__codegraph_explore|web_search)(?:\s|$)"
)
_ESCAPED_BACKTICK_RE = re.compile(r"(?<!\\)\\`(?!\")")  # text in bash; before a closing quote PowerShell reads it in another way
_NO_FILE_RE = re.compile(r"(?<!\S)\d?>(?:&\d|>?\s*/dev/null)(?=[\s;|]|$)")  # redirections that write no file


def runs_texts(tool: str, text: str) -> bool:
    """False only when every command of this line is one that surely runs no text it holds, written out by its plain name.
    Code (tool `eval`) that is not read as Python may always run its texts."""
    if tool == "eval":
        return True
    rest = list(text)
    for start, end, operator in shell_words(text):
        if not operator and plain_quoted(_ESCAPED_BACKTICK_RE.sub("_", text[start:end])):
            rest[start:end] = "_" * (end - start)
    bare = _NO_FILE_RE.sub("", "".join(rest))
    if ">" in bare or UNSURE_RE.search(bare):
        return True
    commands: list[list[str]] = [[]]
    for start, end, operator in shell_words(bare):
        if operator:
            commands.append([])
        else:
            commands[-1].append(bare[start:end])
    return not all(_TEXT_COMMAND_RE.match(" ".join(c)) for c in commands if c)


def _tool_name(raw: str) -> str:
    """Base name of a command word: lowercase, no quotes, path, `$(` or .exe/.sh/.cmd/.bat suffix."""
    t = raw[1:-1] if _quoted(raw) else raw.lstrip("$(")
    return re.sub(r"\.(?:sh|cmd|bat)$", "", base(t))


def _command_start(raws: list[str]) -> int:
    """The index of the command word in raws after the wrappers with their flags and operands (`timeout 60`,
    `nice -n 5`, `env -i`, `nohup`, `time`, `stdbuf -oL`) and the VAR=value words; len(raws) when there is none."""
    wrapper = None
    duration = False  # `timeout` takes one operand after its flags
    i = 0
    while i < len(raws):
        r = raws[i]
        name = None if _quoted(r) else _tool_name(r)
        if name in WRAPPERS:
            wrapper, duration = name, name == "timeout"
        elif ASSIGN_RE.fullmatch(r):
            pass
        elif wrapper and r.startswith("-"):
            if r in WRAPPER_FLAG_VALUES.get(wrapper, ()):
                i += 1
        elif duration:
            duration = False
        else:
            break
        i += 1
    return i


def _value_flag(raw: str) -> bool:
    """A flag that may take the next word as its value (`--run-id`, `-n`), not `-`, `--` or `--x=y`."""
    return raw.startswith("-") and raw not in ("-", "--") and "=" not in raw
