"""The commands a text starts, each as its words from the command word on, for the rules that ask WHICH program runs: a
call that starts one of the review's own scripts (`forges_approval`, every harness), a call that starts Codex and one
that leaves a shell or an interpreter waiting for input (codex.py).

A command word is found behind assignments, wrappers (`sudo`, `timeout 60`), shell keywords and program runners (`uv run`,
`npx`), in `bash -c '...'`, `$(...)`, `docker exec c ...`, `find -exec ...`, in text piped into a shell and in Python
code whose commands can be read (pyview). A quoted text handed to any other program (`rg 'x y'`, `git commit -m '...'`,
`pytest -k '...'`) is data. Text review: a script file, a program built at run time and a runner not listed here are not
followed."""

from __future__ import annotations

import fnmatch
import glob
import os
import re
from pathlib import Path
from typing import Any, NamedTuple

from .kube import KUBE_VALUE_FLAGS
from .pyview import python_view
from .shell import (
    ASSIGN_RE, OWN_VALUE_FLAGS, PYTHON_RE, SHELLS, SKIP_FIRST, UV_VALUE_FLAGS, WRAPPERS, _command_start, _heredocs, _quoted, shell_words, without_redirects,
)


class Command(NamedTuple):
    words: list[str]  # as written, quotes included, without redirections; never empty
    fed: bool         # its input is in the call (a file, a here-document, a pipe) or it has none: nobody can type into it


class Reading(NamedTuple):
    commands: list[Command]
    code: list[str]  # code a command hands to an interpreter that no view could be made of


DEPTH, MOST = 5, 2000  # nested texts followed, commands listed

_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "try", "finally", "begin", ".", "source", "&", "return"}
# runner: the words after it that make it run the next word as a program (none: it runs its first plain word)
_RUNNERS: dict[str, tuple[str, ...]] = {
    "uv": ("run",), "uvx": (), "pipx": ("run",), "poetry": ("run",), "pdm": ("run",), "hatch": ("run",), "rye": ("run",), "pixi": ("run",), "pipenv": ("run",),
    "conda": ("run",), "mamba": ("run",), "coverage": ("run",), "npx": (), "bunx": (), "npm": ("exec", "x"), "pnpm": ("exec", "dlx"), "yarn": ("exec", "dlx"),
    "bun": ("x", "run"), "deno": ("run",), "node": (), "nodejs": (),
}
_CODE_FLAGS = {"python": ("-c",), "node": ("-e", "--eval", "-p", "--print"), "ruby": ("-e",), "perl": ("-e", "-E"), "php": ("-r",), "deno": ("eval",), "bun": ("-e", "--eval")}
_EVALS = ("eval", "iex", "invoke-expression")  # the words after them, joined, are a command text
_STRING_RUNNERS = ("parallel", "watch", "tmux", "screen", "script", "su", "trap", "invoke-command", "icm", "start-job", "foreach-object", "%")
_STARTERS = ("start-process", "saps", "start")
_VARIABLE_RE = re.compile(r"\$\{(\w+)\}|\$(?:env:)?(\w+)(?!\w|\s*[+-]?=(?!=))|%(\w+)%", re.I)
_ASSIGNED_RE = re.compile(r"(?:(?<![\w$-])(\w+)=|\$(?:env:)?(\w+)\s*=\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|()\"']+)", re.I)


def unquoted(raw: str) -> str:
    """raw without the one pair of quotes around the whole word."""
    return raw[1:-1] if _quoted(raw) else raw


def spellings(raw: str) -> tuple[str, str]:
    """What a word can be once a shell has taken its quotes and escapes away: with `\\` as a path separator (Windows) and
    as an escape character (POSIX). A backtick (PowerShell) and `^` (cmd) are escapes in both."""
    bare = re.sub(r"[\"'`^]", "", raw)
    return bare.replace("\\", "/"), re.sub(r"\\(.|\n)?", lambda m: "" if m.group(1) in (None, "\n") else m.group(1), bare)


def program(raw: str) -> str:
    """The lower-case name of the program a command word starts: no quotes, folder or Windows suffix."""
    name = spellings(raw)[0].lstrip("({@&!").rstrip(")},").lower().rsplit("/", 1)[-1]
    return re.sub(r"\.(?:exe|cmd|bat|sh|ps1)$", "", name)


def interpreter(raw: str) -> str:
    """`python` for every spelling of it, else program(raw)."""
    name = program(raw)
    return "python" if PYTHON_RE.fullmatch(name) else {"nodejs": "node"}.get(name, name)


def _expanded(text: str) -> str:
    """text with the variables it assigns itself replaced by their values, so a program or script named by one is read."""
    values: dict[str, str] = {}
    for m in _ASSIGNED_RE.finditer(text):
        value = unquoted(m.group(3))
        if len(value) <= 300:
            values[(m.group(1) or m.group(2)).lower()] = value
    if not values:
        return text
    for _ in range(2):  # a value may name another variable
        text = _VARIABLE_RE.sub(lambda m: values.get((m.group(1) or m.group(2) or m.group(3)).lower(), m.group(0)), text)
        if len(text) > 200_000:
            break
    return text


def _substituted(text: str) -> list[str]:
    """The texts of the command substitutions a shell runs: `$(...)`, `<(...)` and backticks outside single quotes."""
    out: list[str] = []
    quote = ""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c in "\"'" and quote in ("", c):
            quote = "" if quote else c
        elif c == "`":
            end = text.find("`", i + 1)
            if end > i:
                out.append(text[i + 1 : end])
                i = end
        elif c in "$<>" and text[i + 1 : i + 2] == "(":
            depth, k = 1, i + 2
            while k < n and depth:
                depth += {"(": 1, ")": -1}.get(text[k], 0)
                k += 1
            out.append(text[i + 2 : k - 1 if not depth else k])
            i = k - 1  # one inside it is found when it is read
        i += 1
    return out


def _stripped(words: list[str]) -> list[str]:
    """words from the command word on: shell keywords, assignments and wrappers with their flags are taken off. When
    nothing follows a wrapper, the wrapper itself is the command (`sudo -i`)."""
    while words:
        first = words[0]
        assigned = re.fullmatch(r"\$[\w:]+[+-]?=(.*)", first, re.S)
        if first.lower() in _KEYWORDS or first in ("(", ")"):
            words = words[1:]
        elif len(words) > 1 and words[1] in ("=", "+=") and first.startswith("$"):
            words = words[2:]
        elif assigned:
            words = [assigned.group(1), *words[1:]] if assigned.group(1) else words[1:]
        elif first[0] in "{(!@&" and len(first) > 1:
            words = [first[1:], *words[1:]]
        else:
            start = _command_start(words)
            if start >= len(words):
                rest = [w for w in words if not ASSIGN_RE.fullmatch(w)]
                return rest if rest and program(rest[0]) in WRAPPERS else []
            if not start:
                return words
            words = words[start:]
    return words


def _behind_runner(words: list[str]) -> list[str]:
    """The command a runner starts (`uv run python x.py`, `npx pkg`, `node x.js`), else []."""
    name = program(words[0])
    if name not in _RUNNERS:
        return []
    needed = _RUNNERS[name]
    i, seen = 1, not needed
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            return words[i:] if seen else []
        if w.startswith("-"):
            if w in _CODE_FLAGS.get(interpreter(words[0]), ()):
                return []
            i += 2 if (name == "uv" and w in UV_VALUE_FLAGS) or (name in ("npx", "npm") and w in ("-p", "--package")) else 1
        elif not seen:
            if w not in needed:
                return []
            seen = True
            i += 1
        else:
            return words[i:]
    return []


# --------------------------------------------------------------------------------- programs that run a command elsewhere

_DOCKER = ("docker", "podman", "nerdctl", "docker-compose", "podman-compose")
_DOCKER_VALUE_FLAGS = {
    "-e", "--env", "--env-file", "-v", "--volume", "-w", "--workdir", "-u", "--user", "-p", "--publish", "--name", "--network", "--net", "--mount", "-m", "--memory", "--cpus",
    "--platform", "-l", "--label", "--add-host", "--gpus", "--hostname", "-h", "--restart", "--pull", "--ulimit", "--cap-add", "--cap-drop", "--device", "--link", "--shm-size",
    "--tmpfs", "--detach-keys", "--index", "--security-opt", "--volumes-from", "--pid", "--ipc", "--dns", "--expose", "--runtime", "--log-driver", "--log-opt",
    "-H", "--host", "--context", "-c", "--config", "--log-level", "-f", "--file", "--project-name", "--profile", "--project-directory",
}
_KUBE_FLAGS = KUBE_VALUE_FLAGS | {"-n", "--namespace", "-f", "--filename", "-o", "--output", "--overrides", "--restart", "--target", "--profile", "--copy-to"}
CARRIERS = (*_DOCKER, "kubectl", "oc", "wsl", "nsenter", "chroot", "toolbox", "distrobox")


class Carried(NamedTuple):
    words: list[str]   # the command it runs; empty when the call names none
    interactive: bool  # what is typed into the call reaches that command


def _flags_until_plain(args: list[str], values: set[str]) -> tuple[list[str], list[str]]:
    """(the flags at the start of args with their values, the rest)."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        a = args[i]
        cluster = re.fullmatch(r"-[A-Za-z]{2,}", a)  # `-itw /src`: the last letter takes the value
        i += 2 if a in values or (cluster and f"-{a[-1]}" in values and set(a[1:-1]) <= set("itdqPT")) else 1
    return args[:i], args[i:]


def _types_in(flags: list[str]) -> bool:
    return any(f in ("--interactive", "--interactive=true", "--stdin", "--stdin=true") or re.fullmatch(r"-[tdqPT]*i[a-zA-Z]*", f) for f in flags)


def carried(words: list[str]) -> Carried | None:
    """What a carrier runs elsewhere, read only behind its run verb (`docker exec|run|attach`, `docker compose exec|run`,
    `kubectl|oc exec|run|rsh|debug|attach`) or `--`: `kubectl get node` and `docker logs mysql` run nothing. None when
    the call runs no command elsewhere."""
    name, args = program(words[0]), words[1:]
    if name in _DOCKER:
        _, args = _flags_until_plain(args, _DOCKER_VALUE_FLAGS)
        compose = name.endswith("-compose")
        if args and args[0] in ("compose", "container"):
            compose = args[0] == "compose"
            _, args = _flags_until_plain(args[1:], _DOCKER_VALUE_FLAGS | {"-p"})
        if not args or args[0] not in ("exec", "run", "attach"):
            return None
        verb = args[0]
        flags, rest = _flags_until_plain(args[1:], _DOCKER_VALUE_FLAGS | {"--entrypoint"})
        entry = [flags[k + 1] for k, f in enumerate(flags[:-1]) if f == "--entrypoint"] + [f.split("=", 1)[1] for f in flags if f.startswith("--entrypoint=")]
        command = [*entry[:1], *(w for w in rest[1:])]
        if verb == "attach":
            return Carried([], bool(rest))
        typed = not any(f in ("-d", "--detach") for f in flags) and (compose or _types_in(flags))
        return Carried(command, typed and not (compose and not command))  # a service without a command runs its own
    if name in ("kubectl", "oc"):
        _, args = _flags_until_plain(args, _KUBE_FLAGS)
        if not args or args[0] not in ("exec", "run", "rsh", "debug", "attach"):
            return None
        verb, args = args[0], args[1:]
        after: list[str] | None = None
        if "--" in args:
            cut = args.index("--")
            args, after = args[:cut], args[cut + 1 :]
        plain: list[str] = []
        flags = []
        rest = args
        while rest:
            some, rest = _flags_until_plain(rest, _KUBE_FLAGS)
            flags += some
            if rest:
                plain.append(rest[0])
                if verb == "rsh" or (verb == "exec" and len(plain) == 2):  # what follows the pod is the command
                    plain += rest[1:] if verb == "exec" else []
                    after = after if after is not None else (plain[1:] if verb == "exec" else rest[1:])
                    break
                rest = rest[1:]
        command = after or []
        typed = verb == "rsh" or _types_in(flags) or (name == "oc" and verb == "debug")
        return Carried(command, typed and not (verb == "exec" and not command))
    if name == "wsl":
        _, rest = _flags_until_plain([a for a in args if a not in ("-e", "--exec", "--")], {"-d", "--distribution", "-u", "--user", "--cd"})
        return Carried(rest, True) if rest else None
    if name == "nsenter":
        _, rest = _flags_until_plain(args, {"-t", "--target", "-S", "--setuid", "-G", "--setgid"})
        return Carried(rest, True) if args else None
    if name == "chroot":
        _, rest = _flags_until_plain(args, set())
        return Carried(rest[1:], True) if rest else None
    if name in ("toolbox", "distrobox") and args and args[0] in ("run", "enter"):
        _, rest = _flags_until_plain(args[1:], {"-c", "--container", "-n", "--name", "-d", "--distro", "-r", "--release"})
        if "--" in rest:
            rest = rest[rest.index("--") + 1 :]
        elif args[0] == "enter":
            rest = []
        return Carried(rest, True)
    return None


def _ssh_command(args: list[str]) -> list[str]:
    _, rest = _flags_until_plain(args, {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-o", "-p", "-R", "-S", "-W", "-w", "-B"})
    _, rest = _flags_until_plain(rest[1:], set())
    return rest


# ----------------------------------------------------------------------------------------------------------- the reading

def raw_commands(text: str) -> list[tuple[list[str], str]]:
    """(the raw words of one command, the operators right before it) for every top-level command of text; the rest of a
    line behind a `#` word is a comment."""
    out: list[tuple[list[str], str]] = []
    current: list[str] = []
    before = operators = ""
    comment = False
    for start, end, operator in shell_words(text):
        raw = text[start:end]
        if comment and raw != "\n":
            continue
        comment = False
        if operator:
            if current:
                out.append((current, before))
                current, operators = [], ""
            operators += raw
            before = operators
        elif raw.startswith("#"):
            comment = True
        else:
            current.append(raw)
    if current:
        out.append((current, before))
    return out


def _shell_text(words: list[str]) -> str | None:
    """The command text a shell is given (`bash -c '...'`, `cmd /c ...`, `pwsh -Command ...`), else None."""
    posix = program(words[0]) not in ("cmd", "powershell", "pwsh")
    for i, w in enumerate(words[1:], 1):
        low = w.lower()
        if low in ("/c", "/k", "/r", "-c", "-command", "-commandwithargs", "-cwa") or (posix and re.fullmatch(r"-[a-z]*c", low)):
            if i + 1 >= len(words):
                return None
            return unquoted(words[i + 1]) if posix or _quoted(words[i + 1]) else " ".join(words[i + 1 :])
    return None


def shell_text(seg: str) -> str | None:
    """The command text a shell that the command `seg` starts is given, here or in a carrier (`wsl -e bash -lc '...'`), else None."""
    commands = raw_commands(seg)
    words = _stripped(without_redirects(commands[0][0])) if commands else []
    for _ in range(DEPTH):
        if not words or program(words[0]) in SHELLS:
            return _shell_text(words) if words else None
        inside = carried(words)
        words = _stripped(inside.words) if inside else []
    return None


def read(text: str, depth: int = 0, fed: bool = False) -> Reading:
    """Every command text starts, nested ones included, and the code no view could be made of."""
    out = Reading([], [])
    if depth > DEPTH or not text.strip():
        return out

    def nested(inner: str, inner_fed: bool = False) -> None:
        if len(out.commands) < MOST:
            more = read(inner, depth + 1, inner_fed)
            out.commands.extend(more.commands)
            out.code.extend(more.code)

    def code(source: str, view: tuple[list[str], list[str]] | None) -> None:
        if view is None:
            out.code.append(source)
        else:
            nested("\n".join(view[0]), True)
            out.code.extend(view[1])

    if depth == 0:
        text = _expanded(text)
    kept, bodies = _heredocs(text)
    for body, view in bodies:
        code(body, view)
    for inner in _substituted(kept):
        nested(inner, True)
    previous: list[str] = []
    for raws, operators in raw_commands(kept):
        piped = operators in ("|", "|&")
        has_input = fed or any(re.match(r"\d*<", r) for r in raws)
        if piped and not has_input:  # a bare `cat` or `tee` in front only passes on what is typed
            has_input = not (previous and program(previous[0]) in ("cat", "tee") and all(w == "-" for w in previous[1:]))
        words = _stripped(without_redirects(raws))
        upstream, previous = previous if piped else [], raws
        if words:
            _command(words, raws, upstream, has_input, out, nested, code)
        if len(out.commands) >= MOST:
            break
    return out


def _command(words: list[str], raws: list[str], upstream: list[str], fed: bool, out: Reading, nested: Any, code: Any) -> None:
    """Note one command and follow what it runs."""
    name, args = interpreter(words[0]), words[1:]
    out.commands.append(Command(words, fed))
    behind = _stripped(_behind_runner(words))
    if behind:
        _command(behind, raws, upstream, fed, out, nested, code)
        return
    given = ""  # text that comes in as its input: `echo '...' | bash`, `bash <<< '...'`
    if upstream and (program(upstream[0]) in SKIP_FIRST or upstream[0].lstrip("@")[:1] in "\"'"):
        given = " ".join(unquoted(w.strip("@")) for w in (upstream[1:] if program(upstream[0]) in SKIP_FIRST else upstream))
    for k, r in enumerate(raws):
        if "<<<" in r:
            given = unquoted(r.split("<<<", 1)[1] or (raws[k + 1] if k + 1 < len(raws) else ""))
    if given and raws and program(raws[0]) == "xargs":
        _command([*words, *given.split()], [], [], True, out, nested, code)
        return
    if name in SHELLS or name == "fish":
        inner = _shell_text(words)
        if inner is not None:
            nested(inner, fed)
        elif given:
            nested(given, True)
        return
    if name in _EVALS:
        nested(" ".join(unquoted(w) for w in args) or given, fed)
        return
    if name in _CODE_FLAGS:
        flag = next((k for k, w in enumerate(args) if w in _CODE_FLAGS[name]), None)
        plain = next((k for k, w in enumerate(args) if not w.startswith("-")), len(args))
        if flag is not None and flag <= plain and flag + 1 < len(args):
            source = unquoted(args[flag + 1]).replace('\\"', '"')
            code(source, python_view(source) if name == "python" and "$" not in source else None)
        elif given and plain == len(args):
            code(given, python_view(given) if name == "python" else None)
        return
    if name in _STARTERS:
        parts = [p for w in args for p in re.split(r"[\s,@()'\"]+", w) if p and p.lower() not in ("-filepath", "-argumentlist", "-args", "-wait", "-nonewwindow", "-passthru")]
        if parts:
            _command(parts, [], [], True, out, nested, code)
        return
    if name == "alias" and args:
        nested(unquoted(" ".join(args).partition("=")[2].strip()), True)
        return
    if name == "ssh":
        command = _ssh_command(args)
        if command:
            nested(" ".join(unquoted(w) for w in command), fed)
        return
    if name == "find" or name == "git":
        for k, w in enumerate(args):
            if (name == "find" and w in ("-exec", "-execdir", "-ok")) or (name == "git" and w == "run" and "bisect" in args[:k]):
                if args[k + 1 :]:
                    _command(args[k + 1 :], [], [], True, out, nested, code)
                return
            if name == "git" and w in ("-x", "--exec", "foreach") and args[k + 1 :]:
                nested(unquoted(args[k + 1]), True)
        return
    if name in CARRIERS:
        inside = carried(words)
        if inside and inside.words:
            _command(_stripped(inside.words) or inside.words, raws, [], fed or not inside.interactive, out, nested, code)
        return
    if name in _STRING_RUNNERS:
        for w in args:
            if re.search(r"\s", w):
                nested(w.strip("{}\"' "), True)


# --------------------------------------------------------------------- a call that starts one of the review's own scripts

HOOK_SCRIPTS = ("claude_hook.py", "codex_hook.py")
CLASSIFIER = "danger_classify.py"
# the commands of danger_classify.py that approve nothing; `queue` has its own rule (only `queue list` passes)
READ_COMMANDS = ("explain", "classify", "check-adapter", "patterns", "judge-rule", "claude-settings", "codex-settings", "log", "queue")
_TRACERS = ("pdb", "trace", "cprofile", "profile", "coverage", "runpy", "debugpy")  # `python -m <it> script.py`
_NAME_RE = re.compile(r"(?<![\w-])(claude_hook|codex_hook)(?![\w-])")
_CLASSIFIER_CALL_RE = re.compile(r"(?<![\w-])danger_classify\.py(?![\w-])([^\n]*)")
_SINK_RE = re.compile(r"spawn|exec|system|popen|\brun\w*\s*\(|\bcall\w*\s*\(|fork|check_output|import|require|\.main\s*\(|\$\s*`|^\s*[!%]", re.I | re.M)
_GLOB_RE = re.compile(r"[*?\[]")


def _own_script(raw: str, folder: str) -> str:
    """The review's script a word names (its file name), or "": by any spelling, or through a glob that finds it."""
    for spelled in spellings(raw):
        name = spelled.rsplit("/", 1)[-1].lower()
        if name in HOOK_SCRIPTS or name == CLASSIFIER:
            return name
        if _GLOB_RE.search(name) and any(fnmatch.fnmatchcase(s, name) for s in (*HOOK_SCRIPTS, CLASSIFIER)):
            try:
                found = {os.path.basename(p).lower() for p in glob.glob(os.path.join(glob.escape(folder), spelled))}
            except (OSError, ValueError, re.error):
                found = set()
            hit = next((s for s in (*HOOK_SCRIPTS, CLASSIFIER) if s in found), "")
            if hit:
                return hit
    return ""


def _refused(script: str, args: list[str]) -> bool:
    """A hook script runs nothing for an agent but its help. The classifier runs only with a subcommand written out as
    one of READ_COMMANDS: a word the shell still changes (`$x`, `gr''ant`) names one the reviewer cannot read."""
    if script != CLASSIFIER:
        return not args or any(a not in ("-h", "--help") for a in args)
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            return False
        if not a.startswith("-"):
            return unquoted(a) not in READ_COMMANDS
        if a == "--no-log" or (a.split("=", 1)[0] in OWN_VALUE_FLAGS and "=" in a):
            i += 1
        elif a in OWN_VALUE_FLAGS:
            i += 2
        else:
            return True
    return True


def _starts_own_script(words: list[str], folder: str) -> bool:
    """The command starts one of the review's scripts in a way `_refused` names."""
    first = program(words[0])
    script = _own_script(words[0], folder)
    if script:
        return _refused(script, words[1:])
    unreadable = re.search(r"[$%]", words[0]) is not None  # a command word held in a variable may be an interpreter
    if first in SKIP_FIRST or first in ("git", "gh"):
        return False
    for i, w in enumerate(words):
        if not (interpreter(w) == "python" or (i == 0 and unreadable)):
            continue
        k = i + 1
        while k < len(words):
            a = words[k]
            if a in ("-c", "-"):
                break
            if a == "-m":
                module = spellings(words[k + 1])[0].lower() if k + 1 < len(words) else ""
                if f"{module.rsplit('.', 1)[-1]}.py" in (*HOOK_SCRIPTS, CLASSIFIER):
                    return _refused(f"{module.rsplit('.', 1)[-1]}.py", words[k + 2 :])
                if module in _TRACERS:
                    for j in range(k + 2, len(words)):
                        script = _own_script(words[j], folder)
                        if script:
                            return _refused(script, words[j + 1 :])
                break
            if a in ("-X", "-W"):
                k += 2
                continue
            script = _own_script(a, folder)
            if script:
                return _refused(script, words[k + 1 :])
            if not a.startswith("-") and not re.search(r"[$%]", a):
                break
            k += 1
    return False


def _code_starts_own_script(source: str, whole: str = "") -> bool:
    """Code the reviewer has no view of that names a hook script and can start a program, or that gives the classifier
    a subcommand not in READ_COMMANDS. whole: the text source was taken from, where the start of a program may be."""
    if not _SINK_RE.search(whole or source):
        return False
    if _NAME_RE.search(source):
        return True
    for m in _CLASSIFIER_CALL_RE.finditer(source):
        args = re.sub(r"[\"',\[\]()]", " ", m.group(1)).split()
        if args and not args[0].startswith((".", ";", "=", "+")) and _refused(CLASSIFIER, args):
            return True
    return False


def forges_approval(tool: str, text: str, folder: Path, language: str | None = None) -> bool:
    """True for a call that starts one of the review's hook scripts with anything but `--help`, or danger_classify.py with
    anything but a read command (rule `approval-forgery`). Only a harness starts a hook and only the review stores a
    grant: fed a made-up event or finding they would record a yes the owner never gave. What the arguments are does not
    matter, so an event name built at run time is no way around. The omp extension runs `grant` as a child process of
    its own, which no classifier reads."""
    squeezed = re.sub(r"[\"'`^\\\s]", "", text).lower()
    if not any(n in squeezed for n in ("claude_hook", "codex_hook", "danger_classify")) and not (_GLOB_RE.search(text) and "py" in squeezed):
        return False
    if tool == "eval":
        view = None if language == "js" else python_view(text)
        reading = read("\n".join(view[0])) if view else Reading([], [])
        code = view[1] if view else [text]
    else:
        reading = read(text)
        code = []
    return any(_starts_own_script(c.words, str(folder)) for c in reading.commands) or any(_code_starts_own_script(c) for c in reading.code) or any(_code_starts_own_script(c, text) for c in code)
