"""Orchestration: the project hook, the scan of one text with every rule, and the decision (`classify`)."""

from __future__ import annotations

import hashlib
import importlib.abc
import importlib.util
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from .adapter import AdapterError, DEFAULTS, _copy_defaults
from .core import CONTEXT, DECISIONS, Finding, MARKER_GUARD_RE, QUEUE_GIT_READERS, QUEUE_READERS, QUEUE_REL, QUEUE_WRITE_COMMAND_RE, RANK, base
from .commands import forges_approval, shell_text
from .data import INLINE_CODE_RE, kafka, qdrant, sql, storage
from .dialog import compose, items_of, load_labels, locate, search_until
from .explain import request
from .fs import LINK_RE, code_rmtree, fs, hides_dots
from .git import GIT_VALUE_FLAGS, git
from .grants import GRANTS_NAME, grantable, live_grants
from .hcsend import answers, calls_of, code_commands, folder_of, forget as forget_terminals, runs_in_shell, same_terminal, typed, without_agent_messages
from .judge import JUDGE_CHARS, JUDGE_IDS, judge_pattern, judge_request, prefilter_pattern
from .kube import helm, kube
from .log import redact
from .pyview import python_view
from .shell import (
    ASSIGN_RE, CD_INSIDE_RE, CD_WORDS, Folders, KEYWORDS, QUIET_TAIL_RE, SKIP_FIRST, WRAPPERS, _heredocs, literal_variables, own_cli_text, plain_quoted, plainly, runs_texts, shell_words,
    split_operators, split_segments, substitutions, surely_moved, texts_of, tokenize, tool_word, until_operator, with_values,
)
from .textargs import is_literal, makes_nothing, without_text_arguments
from .unclear import judge_may_decide, reading
from .unknown import unknown_tool
from .worktrees import forget as forget_worktrees, inside


_HOOKS: dict[str, tuple[int, ModuleType]] = {}


def load_hook(path: Path) -> ModuleType:
    """Import the project hook at path, cached by its resolved path (a changed file is read again). The module
    answers `review(tool, text, **context)` with findings, see classify()."""
    resolved = path.resolve()
    key = resolved.as_posix()
    stamp = resolved.stat().st_mtime_ns
    cached = _HOOKS.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    name = "danger_review_hook_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(name, resolved)
    if spec is None or not isinstance(spec.loader, importlib.abc.InspectLoader):
        raise ImportError(f"cannot load the project hook {resolved}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses and pickle look a module up by name
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    _HOOKS[key] = (stamp, module)
    return module


def hook_findings(ad: dict[str, Any], root: Path, tool: str, text: str, context: dict[str, Any] | None) -> list[Finding]:
    """The project hook's findings: dicts {"decision", "rule", "why", "obj"}; `allow` entries are dropped. A hook
    that fails, or answers in another shape, gives one `ask` finding: the owner decides."""
    try:
        items = list(load_hook(root / ad["hook"]).review(tool, text, **(context or {})))
        out: list[Finding] = []
        for item in items:
            if not isinstance(item, dict):
                raise TypeError(f"review() must return dicts, got {type(item).__name__}")
            decision, rule, why, obj = item.get("decision"), item.get("rule"), item.get("why"), item.get("obj", "")
            if decision not in DECISIONS:
                raise ValueError(f"decision {decision!r} is not one of {', '.join(DECISIONS)}")
            if decision == "allow":
                continue
            if not (isinstance(rule, str) and rule and isinstance(why, str) and isinstance(obj, str)):
                raise TypeError("a finding needs a rule and a why (strings) and, optionally, an obj string")
            broken = item.get("review_error", False)  # the hook says it could not check, not what the call does
            if not isinstance(broken, bool):
                raise TypeError("a finding's review_error must be true or false")
            out.append(Finding(decision, rule, why, obj, review_error=broken))
        return out
    except (Exception, SystemExit) as exc:
        return [Finding("ask", "project-hook-error", f"the project hook failed, the owner decides: {type(exc).__name__}: {exc}", "", review_error=True)]


# what a text the reviewer cannot read raises: the owner decides then
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, re.error)
GIT_ENV_RE = re.compile(r"\bGIT_(?:DIR|WORK_TREE)=", re.I)
LOAD_RE = re.compile(r"\s*%load\s+(.+?)\s*")
# `oc() { command oc "$@"; }`: the name still means the program
SAME_COMMAND_RE = re.compile(r"(kubectl|oc|helm)\s*\(\)\s*\{\s*command\s+\1(?:\.exe)?\s+\"\$@\"")
RM_RE = re.compile(r"\brm\s")
TEMP_FOLDER_RE = re.compile(r"(?<!\S)\"(\$TEMP|\$TMP|\$TMPDIR|\$\{TEMP\}|\$\{TMP\}|\$\{TMPDIR\})\"(?=/(?!\S*\.\.)[^\s/*.])")
TEMP_SET_RE = re.compile(r"\b(?:TEMP|TMP|TMPDIR)=")


def _deletes(words: list[str], ad: dict[str, Any], root: Path, folders: Folders, links: bool, written: str, alone: bool = False, sure: bool = True) -> list[Finding]:
    """fs() for a command `written` so, in the folder the shell is in. Outside the project, where a temp folder passes, it
    must be there for certain: else the stricter answer of the folders it may be in. `alone`: makes_nothing(the call),
    `sure`: surely_moved(the call)."""
    raws = [written[a:b] for a, b, operator in shell_words(written) if not operator]
    hidden = next((w for w in raws if not w.startswith("-") and hides_dots(w)), None)
    others = folders.others()
    alone = alone and not others and is_literal(QUIET_TAIL_RE.sub("", written))
    found = fs(words, ad, root, folders.now, links, hidden, alone, sure)
    for folder in others if folders.now and not inside(folders.now, str(root)) else ():
        other = fs(words, ad, root, folder, links, hidden, sure=sure)
        if max((RANK[f.decision] for f in other), default=0) > max((RANK[f.decision] for f in found), default=0):
            found = other
    return found


def _scan(
    tool: str, text: str, ad: dict[str, Any], root: Path, split: bool = True, links: bool = False, start: str | None = None, values: dict[str, list[str]] | None = None,
    alone: bool = False, known: dict[str, list[str]] | None = None, ticks: bool = True,
) -> list[Finding]:
    """The generic findings of one text: `bash` is read as commands, `eval` as a code cell. With split=False
    the whole text is one segment (a call's source from python_view, which may span lines). `start` is the folder the
    call starts in (the project root unless given), `values` the variables of literal_variables, `alone` makes_nothing(text),
    `known` the variables set before it, `ticks` whether a backtick starts a command."""
    findings: list[Finding] = []
    allow_rules = [r for r in ad["rules"] if r["decision"] == "allow"]
    start = start or str(root)
    folders = Folders(start)
    ended = (";", False)  # the operator that ended the segment before, and whether that was a cd
    known = dict(known or {})  # the variables of `values` set so far
    cd_unseen = False  # a cd the tracking missed (`{ cd x; ...}`, `bash -c "cd x && ..."`): git then runs in an unknown folder
    git_env = False  # GIT_DIR or GIT_WORK_TREE was set on this line: git then works on a repository we cannot name
    sure = surely_moved(text)
    temp_set = TEMP_SET_RE.search(text) is not None
    runs: bool | None = None  # something here may run a text it holds; read once, when a text names helm, oc or kubectl
    moved: set[str] = set()  # branch names an earlier command of this line renamed, copied or moved

    def substituted(s: str, folder: str | None) -> list[Finding]:
        """The findings of the commands bash runs to build a word of s: also in front of a tool that only prints."""
        out: list[Finding] = []
        for inner in substitutions(s, ticks):
            inner = inner if folder else "cd -\n" + inner  # the folder is not known
            out += _scan("bash", inner, ad, root, links=links, start=folder, known=known, ticks=ticks)
        return out

    for seg, operator in split_operators(text) if split else ([(text.strip(), "")] if text.strip() else []):
        folders.leave(*ended)
        folders.enter(seg)
        ended = (operator, False)
        toks0 = tokenize(seg)
        if not toks0 or (operator == ";" and SAME_COMMAND_RE.fullmatch(seg)):
            continue
        if tool == "bash":
            findings += [f for f in substituted(seg, folders.now) if f not in findings]
        first = base(toks0[0])
        if first == "popd":
            folders.popd()
            continue
        if first in CD_WORDS:
            folders.cd(seg, [first, *toks0[1:]], operator)
            ended = (operator, True)
            continue
        cwd = folders.now
        name = seg.partition("=")[0]
        if values and name in values and ASSIGN_RE.fullmatch(seg):
            known[name] = values[name]
        if first in SKIP_FIRST or first.startswith(("print(", "#", "//")) or own_cli_text(toks0):
            continue
        seg_findings: list[Finding] = []
        code = tool == "eval" or INLINE_CODE_RE.search(seg) is not None
        cd_unseen = cd_unseen or CD_INSIDE_RE.search(seg) is not None
        git_env = git_env or GIT_ENV_RE.search(seg) is not None
        repo = None if cd_unseen or git_env else cwd
        if first == "git":
            seg_findings += git(tokenize(seg, True, True)[1:], ad, repo, moved)  # quoted text after git (a commit message) is not a command
        else:
            texts = texts_of(seg)
            inner = shell_text(seg) if tool == "bash" and "\n" in seg else None
            if inner and "\n" in inner:  # texts_of reads the strings of one line
                texts += texts_of(inner)
            for s in texts:
                toks = tokenize(s)
                there = folders if s is seg else Folders(cwd)
                part_ended = (";", False)
                deletes: list[Finding] = []
                if s is not seg and tool == "bash" and re.search(r"[$<>]\(|`", s):
                    runs = runs_texts(tool, text) if runs is None else runs
                    seg_findings += substituted(s, cwd) if runs else []
                for k, (part, part_operator) in enumerate(split_operators(s)):  # a string may hold several commands: each is read on its own
                    if s is not seg:
                        there.leave(*part_ended)
                        there.enter(part)
                        part_ended = (part_operator, False)
                    ptoks = tokenize(part, True)
                    if not ptoks or base(ptoks[0]) in SKIP_FIRST:
                        continue
                    if s is not seg and base(ptoks[0]) in CD_WORDS:
                        there.cd(part, [base(ptoks[0]), *ptoks[1:]], part_operator)
                        part_ended = (part_operator, True)
                    elif s is not seg or tool == "bash":
                        if s is not seg and k and not deletes:  # behind a separator in a text: prose, unless something may run it
                            runs = runs_texts(tool, text) if runs is None else runs
                            if not runs:
                                continue
                        words = tokenize(QUIET_TAIL_RE.sub("", part if temp_set else TEMP_FOLDER_RE.sub(r"\1", part)))
                        while words and words[0] in KEYWORDS:
                            words = words[1:]
                        deletes += _deletes(words, ad, root, there, links, part, alone and s is seg, sure)
                    if s is seg and known:
                        ptoks = with_values(ptoks, known)
                    for i in range(len(ptoks)):
                        b = tool_word(ptoks, i)
                        if b not in ("kubectl", "oc", "helm"):
                            continue
                        runs = runs_texts(tool, text) if runs is None else runs
                        prose = not runs and s != seg  # the words of the line itself are no prose
                        if b == "helm":
                            seg_findings += helm(until_operator(ptoks[i + 1 :]), ad, prose)
                        else:
                            seg_findings += kube(b, until_operator(ptoks[i + 1 :]), ad, there.now, prose, part)
                    gtoks = tokenize(part, True, True) if "git" in part.lower() else []
                    for i in range(len(gtoks)):
                        if tool_word(gtoks, i) == "git":
                            seg_findings += git(until_operator(gtoks[i + 1 :]), ad, repo, moved)
                if s is seg and tool == "eval":
                    deletes += _deletes(toks, ad, root, folders, links, s, sure=sure)
                seg_findings += deletes
                seg_findings += sql(s, code, ad)
                seg_findings += storage(s, toks, ad)
                seg_findings += kafka(s, ad, python=not split)
                seg_findings += qdrant(s, ad)
                if code:
                    seg_findings += code_rmtree(s, ad, root, links, start)
        if tool == "bash":
            seg_findings += unknown_tool(seg, ad)
        if allow_rules and any(r["rx"].search(seg) for r in allow_rules):
            seg_findings = [f for f in seg_findings if f.decision == "block"]  # an allow rule never lifts a block
        findings += seg_findings
    return findings


def _scan_view(view: tuple[list[str], list[str]], ad: dict[str, Any], root: Path, links: bool, start: str | None) -> list[Finding]:
    """Review a python_view: its commands like bash text, its code calls like a code cell."""
    commands, code = view
    findings = _scan("bash", "\n".join(commands), ad, root, links=links, start=start) if commands else []
    for c in code:
        findings += _scan("eval", c, ad, root, split=False, links=links, start=start)
    return findings


def _elsewhere(texts: list[str], ad: dict[str, Any], root: Path, depth: int) -> list[Finding]:
    """The findings of what the `hc` calls of command texts do in another terminal: a text a shell gets there runs like a
    command typed here, in that terminal's folder and behind what was sent there before. hc is asked only about a text
    that raises something."""
    calls = calls_of(texts) if depth < 4 else []
    findings = answers(calls, "\n".join(texts))
    sent: list[tuple[str, str, bool]] = []
    for command, terminal, always in typed(calls):
        # `cd -`: paths mean nothing until the terminal's folder is known
        alone = _review("bash", "cd -\n" + command, ad, root, None, None, True, depth + 1)[0]  # which shell runs there is not known
        if alone and (always or runs_in_shell(terminal)):
            before = [c for c, name, how in sent if how == always and same_terminal(name, terminal)]
            folder = folder_of(terminal)
            if folder:
                findings += _review("bash", "\n".join([*before, command]), ad, root, None, folder, True, depth + 1)[0]
            if before or not folder:
                findings += alone
        sent.append((command, terminal, always))
    return findings


def _review(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None, start: str | None, other_shell: bool = False, depth: int = 0) -> tuple[list[Finding], str]:
    """(findings, reviewed): the generic findings of text, and the text the adapter's ask and judge rules run
    over: for bash the text without data heredoc bodies and without parsed Python bodies, plus each parsed
    body's view; for an eval cell with a view, the view."""
    links = LINK_RE.search(text) is not None  # a link made anywhere in the call
    if tool == "eval":
        view = None if language == "js" else python_view(text)
        if view is None:
            return _scan("eval", text, ad, root, links=links, start=start) + _elsewhere(code_commands(text), ad, root, depth), text
        elsewhere = _elsewhere(["\n".join(view[0]), *code_commands("\n".join(view[1]))], ad, root, depth)
        return _scan_view(view, ad, root, links, start) + elsewhere, "\n".join([*view[0], *view[1]])
    kept, bodies = _heredocs(text)
    findings = _elsewhere([text], ad, root, depth)
    reviewed = list(dict.fromkeys((kept, plainly(kept))))
    for read in reviewed:
        found = _scan(
            "bash", read, ad, root, links=links, start=start, values={} if other_shell else literal_variables(read),
            alone=not other_shell and not bodies and RM_RE.search(read) is not None and makes_nothing(read), ticks=not other_shell,
        )
        findings += [f for f in found if f not in findings]
    for body, view in bodies:  # `python - <<EOF`, `psql <<EOF`: the body is code
        if view is None:
            findings += _scan("eval", body, ad, root, links=links, start=start)
        else:
            findings += _scan_view(view, ad, root, links, start)
            reviewed += [*view[0], *view[1]]
    return findings, "\n".join(reviewed)


MESSAGE_SUBCOMMANDS = ("commit", "tag", "notes", "merge", "revert")
GIT_MESSAGE_ALONE_RE = re.compile(r"-[A-Za-z]*m|--message")
GIT_MESSAGE_ATTACHED_RE = re.compile(r"(?:-[A-Za-z]*m|--message=)([\"'].*)", re.S)
GH_MESSAGE_ALONE_RE = re.compile(r"--(?:title|body)")
GH_MESSAGE_ATTACHED_RE = re.compile(r"--(?:title|body)=([\"'].*)", re.S)


def strip_message_values(text: str) -> str:
    """text with the message values of commands that only record a message emptied (`''`), so a block rule does
    not read a commit message as if it were a command. Covers `git commit|tag|notes|merge|revert` with
    `-m VALUE`, `-mVALUE`, `-am VALUE`, `--message VALUE`, `--message=VALUE` and `gh pr|issue create|edit` with
    `--title`/`--body` (VALUE or `=VALUE`), up to the next `;`, `&&`, `||`, `|` or line end. A value is removed
    only when it is one quoted string the shell does not expand (see `plain_quoted`): `"$(cat .env)"` runs, so
    it stays; `-F file` reads a file and stays; a heredoc body is not touched."""
    words = shell_words(text)
    spans: list[tuple[int, int]] = []

    def raw(k: int) -> str:
        return text[words[k][0] : words[k][1]]

    def is_word(k: int) -> bool:
        return k < len(words) and not words[k][2]

    i = 0
    while i < len(words):
        if words[i][2] or base(raw(i)) not in ("git", "gh"):
            i += 1
            continue
        is_git = base(raw(i)) == "git"
        k = i + 1
        if is_git:
            while is_word(k) and raw(k).startswith("-"):
                k += 2 if raw(k) in GIT_VALUE_FLAGS else 1
            hit = is_word(k) and raw(k) in MESSAGE_SUBCOMMANDS
            k += 1
        else:
            hit = is_word(k) and is_word(k + 1) and raw(k) in ("pr", "issue") and raw(k + 1) in ("create", "edit")
            k += 2
        if not hit:
            i += 1
            continue
        alone, attached = (GIT_MESSAGE_ALONE_RE, GIT_MESSAGE_ATTACHED_RE) if is_git else (GH_MESSAGE_ALONE_RE, GH_MESSAGE_ATTACHED_RE)
        while is_word(k):
            w = raw(k)
            if alone.fullmatch(w) and is_word(k + 1):
                if plain_quoted(raw(k + 1)):
                    spans.append((words[k + 1][0], words[k + 1][1]))
                k += 2
                continue
            m = attached.fullmatch(w)
            if m and plain_quoted(m.group(1)):
                spans.append((words[k][0] + m.start(1), words[k][1]))
            k += 1
        i = max(k, i + 1)
    if not spans:
        return text
    out: list[str] = []
    pos = 0
    for s, e in spans:
        out += [text[pos:s], "''"]
        pos = e
    return "".join(out) + text[pos:]


def _command_words(text: str) -> str:
    """text with quotes, commas, brackets and line continuations removed, so `["python", "x.py", "queue", "add"]` in
    code reads like the command line it starts."""
    return re.sub(r"[\"',\[\]()]", " ", re.sub(r"\\\r?\n", " ", text))


FORGERY_BLOCK = Finding(
    "block", "approval-forgery",
    "only the harness starts the review's hook scripts and only the review stores a grant; a call may start a hook script only with `--help`, and danger_classify.py only with a read command written out (check-adapter, explain, queue list, claude-settings, codex-settings, ...). An event or a grant made by a call approves nothing. Remove it from the call",
    "",
)


def _queue_write(tool: str, text: str, ad: dict[str, Any]) -> bool:
    """True for a text that may write the queue file (the adapter's `queue.file`): a `danger_classify.py queue`
    command other than `queue list`, a code cell or code heredoc that names the file, or a shell command that names
    it and is not a plain reader (`cat`, `grep`, `jq`, `git add|diff|commit` ..., with no redirection into it).
    Reading, staging and searching pass: the file is a report of what waits, it approves nothing."""
    if QUEUE_WRITE_COMMAND_RE.search(_command_words(text)):
        return True
    queue = ad.get("queue") if isinstance(ad, dict) else None
    name = (queue["file"] if isinstance(queue, dict) and isinstance(queue.get("file"), str) else QUEUE_REL).rsplit("/", 1)[-1].lower()
    if name not in text.lower():
        return False
    if tool != "bash":
        return True  # code that names the file may write it; `queue list` or a shell reader shows it
    kept, bodies = _heredocs(text)
    if any(name in body.lower() for body, _view in bodies):
        return True
    into = re.compile(r">\s*[\"']?[^\s\"'|;&]*" + re.escape(name))
    for seg in split_segments(kept):
        low = seg.lower()
        if name not in low:
            continue
        toks = tokenize(seg)
        if own_cli_text(toks):
            continue  # a sample text handed to explain or classify
        if into.search(low):
            return True
        while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0]) or toks[0].startswith("-") or toks[0].isdigit()):
            toks = toks[1:]
        first = base(toks[0]) if toks else ""
        if first == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub not in QUEUE_GIT_READERS:
                return True
        elif first not in QUEUE_READERS:
            return True
    return False


QUEUE_BLOCK = Finding(
    "block", "queue-file",
    "the queue file is a report written by the danger-review extension only; it may be read (`danger_classify.py queue list`, cat, grep), but a command that may write it, and every queue command but `queue list`, is refused. Changing it approves nothing: approvals live in the extension's memory",
    "",
)


def start_folders(root: Path, cwd: Path | None) -> list[str]:
    """The folders a relative path may be read from when a call starts in cwd: the real folder (written below `root` when
    it is inside the project, however either was spelled), and for a link inside the project the folder it is written as."""
    if cwd is None:
        return [str(root)]
    full = os.path.abspath(cwd)
    real, real_root = os.path.realpath(cwd), os.path.realpath(root)
    below = _below(real, real_root)
    out = [real if below is None else os.path.normpath(os.path.join(root, below))]
    written = _below(full, os.path.abspath(root))
    if written is not None:
        out.append(os.path.normpath(os.path.join(root, written)))
    return list({os.path.normcase(f): f for f in out}.values())


def _below(folder: str, root: str) -> str | None:
    f, r = os.path.normcase(folder), os.path.normcase(root)
    return "." if f == r else folder[len(r.rstrip("\\/")) + 1 :] if f.startswith(r.rstrip("\\/") + os.sep) else None


def from_folder(text: str, root: Path, cwd: Path | None) -> str:
    """text behind a `cd` to the folder the call starts in, when that is not the project root: what the adapter's rules,
    the project hook and the prefilter read, so a rule about a folder sees a call made there. The generic rules get the
    folder itself (`start_folders`) and depend on no quoting."""
    if cwd is None:
        return text
    folder = Path(start_folders(root, cwd)[0])
    if os.path.normcase(folder) == os.path.normcase(os.path.normpath(root)):
        return text
    try:
        shown = folder.relative_to(os.path.normpath(root)).as_posix()
    except ValueError:
        shown = folder.as_posix()
    return f"cd {shlex.quote(shown)}\n{text}"


# the rules that read all of a call, a message to an agent included
GUARDS = frozenset(("approval-forgery", "approval-marker", "grants-file", "queue-file"))


def analyse(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, cwd: Path | None = None, other_shell: bool = False) -> list[Finding]:
    if MARKER_GUARD_RE.match(text):
        return [Finding("block", "approval-marker", "a first line that starts with `danger-review:` (owner-approved, reviewed, context) is added by the danger-review extension; a call may not carry it. Remove that line and run the command again", "")]
    names_grants = GRANTS_NAME in text.lower()
    writes_queue = _queue_write(tool, text, ad)
    folders = start_folders(root, cwd)
    forges = forges_approval(tool, text, Path(folders[0]), language)
    if tool == "eval":
        m = LOAD_RE.fullmatch(text)
        if m:  # `%load file` runs the file: review its code
            p = Path(m.group(1).strip("\"'"))
            full = p if p.is_absolute() else root / p
            try:
                if full.stat().st_size > 1_000_000:
                    raise OSError("larger than 1 MB")
                text = full.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                return [Finding("ask", "eval-load-unreadable", f"%load of {p.as_posix()}, which the reviewer cannot read ({type(exc).__name__})", p.as_posix())]
    if forges or (tool == "eval" and forges_approval(tool, text, Path(folders[0]), language)):  # also in the file a `%load` runs
        return [FORGERY_BLOCK]
    if writes_queue or _queue_write(tool, text, ad):
        return [QUEUE_BLOCK]
    if names_grants or GRANTS_NAME in text.lower():
        return [Finding("block", "grants-file", "the owner's grants file is written by the danger-review extension only; a command or code may not name, read or change it. Remove it from the call", "")]
    if tool == "bash" and not other_shell:
        text = without_text_arguments(text)
    findings, reviewed = _review(tool, text, ad, root, language, folders[0], other_shell)
    for other in folders[1:]:
        findings += _review(tool, text, ad, root, language, other, other_shell)[0]
    blocked = strip_message_values(text) if any(r["decision"] == "block" for r in ad["rules"]) else text
    for r in ad["rules"]:
        if r["decision"] == "allow":
            continue
        read = blocked if r["decision"] == "block" else reviewed
        m = r["rx"].search(read) or (r["rx"].search(from_folder(read, root, cwd)) if cwd else None)  # a block rule reads everything, data included, except the message of a commit
        if m:
            findings.append(Finding(r["decision"], r["id"], r["why"] + (f". Use: {r['use']}" if r.get("use") else ""), m.group(0).strip()[:200], use=str(r.get("use") or "")))
    return findings


def review_error_key(findings: list[Finding]) -> str:
    """What makes two failures of the review the same one: the rules and the error texts, without white space
    differences, addresses and long numbers."""
    return json.dumps(sorted({(f.rule, re.sub(r"0x[0-9a-f]+|\d{4,}", "#", " ".join(f.why.split()), flags=re.I)) for f in findings}), ensure_ascii=False)


def is_repair(tool: str, text: str, cwd: Path, script: Path) -> bool:
    """True for a call that is nothing but one of this classifier's own read-only commands (check-adapter, explain,
    queue list, log), which stay possible while the adapter is broken. `script` is this classifier, `cwd` the folder
    the shell runs in. Whatever a shell could read as a second command, a substitution or a redirection, another file
    or another option makes it an ordinary call."""
    line = text.strip()
    if tool != "bash" or not line.isascii() or any(c in line for c in "\n\r\\$`"):
        return False
    quoted = ""
    for c in line:
        if quoted:
            quoted = "" if c == quoted else quoted
        elif c in "\"'":
            quoted = c
        elif c in ";&|<>(){}":
            return False
    try:
        words = shlex.split(line)
    except ValueError:
        return False
    for launcher in (["python"], ["python3"], ["py", "-3"], ["uv", "run", "--no-project", "python"]):
        if words[: len(launcher)] == launcher and len(words) > len(launcher) + 1:
            path, args = words[len(launcher)], words[len(launcher) + 1 :]
            break
    else:
        return False
    try:
        if (cwd / path).resolve() != script.resolve():
            return False
    except (OSError, ValueError):
        return False
    # explain takes its text as one quoted word: a further word could be an option that names another adapter, whose hook runs
    return args in (["check-adapter"], ["log"], ["queue", "list"], ["queue", "list", "--json"]) or (len(args) == 2 and args[0] == "explain" and not args[1].startswith("-"))


def repair_verdict(text: str) -> dict[str, Any]:
    """The verdict of a repair command while the adapter is broken: it runs, and says it was one (`repair`)."""
    ad = _copy_defaults()
    result = _result([], ad["owner"], mark="reviewed" if re.search(judge_pattern(ad), text, re.I) else None)
    result["repair"] = True
    return result


def _result(findings: list[Finding], owner: str, decision: str | None = None, mark: str | None = None, context: str | None = None, granted: list[str] | None = None) -> dict[str, Any]:
    shown = sorted(findings, key=lambda f: -RANK[f.decision])
    result = {
        "decision": decision or max((f.decision for f in findings), key=RANK.__getitem__, default="allow"),
        "reasons": list(dict.fromkeys(f.why for f in shown)),
        "rules": list(dict.fromkeys(f.rule for f in shown)),
        "objects": list(dict.fromkeys(f.obj for f in shown if f.obj)),
        "owner": owner,
        "findings": list({
            (f.decision, f.rule, f.why, f.obj, f.subject): {"decision": f.decision, "rule": f.rule, "why": f.why, "obj": f.obj, **({"subject": f.subject} if f.subject else {})}
            for f in shown
        }.values()),
        "mark": mark,
        "context": context,
        "granted": granted or [],
    }
    # an `ask` that comes only from failures of the review itself: the owner is told once, not once per command
    if result["decision"] == "ask" and shown and all(f.review_error for f in shown):
        result["review_error"] = {"key": review_error_key(shown), "error": "; ".join(dict.fromkeys(f.why for f in shown))[:600]}
    return result


def _context_line(result: dict[str, Any]) -> str:
    """The one-line reading of a judge decision that the extension puts before the call for the judge model."""
    line = f"{CONTEXT}{', '.join(result['rules'])}: {'; '.join(result['reasons'])}"
    line = re.sub(r"\s*[\r\n]+\s*", " ", line)
    return line if len(line) <= 400 else line[:397] + "..."


def owner_dialog(findings: list[Finding], tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, until: float | None = None, broken: bool = False, cwd: Path | None = None, read: str | None = None) -> dict[str, Any] | None:
    """What the owner is shown about these findings (dialog.py), with the request for a model's explanation of them
    (explain.py) when the adapter asks for one, or None when it cannot be built: the plain English reasons are shown
    then. Display only, so no failure here may reach the decision. The triggering lines of a multi-line call are
    searched for until the time.monotonic() `until`; None searches for none. `broken`: the findings are failures of
    the review itself, which the dialog says and no model is asked about. `read` is the text the findings come from when
    that is not `text` itself: the same lines with a message to an agent emptied."""
    try:
        labels = load_labels(ad["owner_dialog"]["language"])
        shown = sorted(findings, key=lambda f: -RANK[f.decision])
        lines: dict[tuple[str, str, str, str], list[int]] = {}
        if until is not None and "\n" in text:
            try:
                lines = locate(tool, text if read is None else read, shown, lambda source: analyse(tool, source, ad, root, language, cwd), re.compile(prefilter_pattern(ad), re.I), until)
            except Exception:  # noqa: BLE001 - no line is named
                lines = {}
        dialog = compose(items_of(shown, lines), labels, ad["owner"], tool, text, broken)
        dialog["judge"] = {qid: labels[f"question_{qid}"] for qid in JUDGE_IDS}
        ask = None if broken else request(ad, tool, text, dialog["items"])
        if ask:
            dialog["explain"] = ask
        return dialog
    except Exception:  # noqa: BLE001 - see the docstring
        return None


def _delegate(result: dict[str, Any], findings: list[Finding], tool: str, text: str, ad: dict[str, Any], language: str | None) -> None:
    """Turn an `ask` into a strict `judge` verdict when the adapter hands every finding that asks to the judge (its keys
    `judge_instead_of_ask` and `judge_unclear`, unclear.py):
    the harness then asks the judge and runs the call only on its answer. The verdict stays `ask` when the review failed
    anywhere, and for a call the judge could not read as it is: a `%load` cell (its text is not the code), one longer than
    a judge reads, one with something to redact (what is redacted may run), and one that says `danger-review` anywhere,
    which the judge could take for the reviewer's words."""
    asking = [f for f in findings if f.decision == "ask"]
    if any(f.review_error for f in findings) or not all(judge_may_decide(f, ad, tool, text) for f in asking):
        return
    if len(text) > JUDGE_CHARS or (tool == "eval" and text.lstrip().startswith("%load")):
        return
    if redact(text) != text or "danger-review" in text.lower():
        return
    context = _context_line({**result, "reasons": list(dict.fromkeys(reading(f, ad, tool, text) for f in sorted(findings, key=lambda f: -RANK[f.decision])))})
    state = f"{'//' if language == 'js' else '#'} {redact(context)}\n{text}"
    result.update(decision="judge", strict=True, delegated=sorted({f.rule for f in asking}), context=context, judge_request=judge_request(ad, state))


def classify(
    tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, hook_context: dict[str, Any] | None = None, cwd: Path | None = None, strict_judge: bool = False,
    other_shell: bool = False,
) -> dict[str, Any]:
    """Classify one bash command or code cell. language is the code cell's language (`js` is not read as Python).
    The result holds decision, reasons, rules, objects, owner and
      findings  every finding as {decision, rule, why, obj}
      mark      "reviewed" (allowed, but the judge rule would still match: the extension marks the call so the
                judge is not asked) or "owner-approved" (an unexpired grant covers every ask), else null
      context   for a judge decision, the line that tells the judge model how the classifier read the call
      granted   the "rule obj" grants that applied
      strict    only with `strict_judge` (the caller asks the judge itself and never runs the call without its answer): true
                when the judge decides instead of the owner (adapter keys `judge_instead_of_ask`, `judge_unclear`), with `delegated`, the
                rules that asked, and `judge_request`, what the omp extension asks; the findings still say `ask`
      dialog    only for ask and judge: what the owner dialog shows (dialog.py); absent when it cannot be built
    A project hook (adapter key `hook`) adds findings; it can raise a decision, never lower it.
    `cwd` is the folder the call starts in when the harness says it (relative paths are read from there); a project hook
    then gets the text behind a `cd` to it. `other_shell`: PowerShell or cmd may run the text, so nothing is allowed for
    what only bash reads as text (textargs.py) or as a variable.
    When something is found, the message of a `hc send` to a coding agent is emptied and the rest reviewed again
    (hcsend.py): hc is asked who receives it only then."""
    owner = ad.get("owner", DEFAULTS["owner"]) if isinstance(ad, dict) else DEFAULTS["owner"]
    started = time.monotonic()
    forget_worktrees()
    forget_terminals()

    def with_hook(source: str, found: list[Finding]) -> list[Finding]:
        if not ad.get("hook") or any(f.decision == "block" for f in found):
            return found
        if tool == "bash" and not other_shell:
            source = without_text_arguments(source)
        return found + hook_findings(ad, root, tool, from_folder(source, root, cwd) if tool == "bash" else source, hook_context)

    read = text
    try:
        findings = analyse(tool, text, ad, root, language, cwd, other_shell)
        fast = time.monotonic() - started < 1.0  # a slow reading (git probes) is not repeated to find lines
        findings = with_hook(text, findings)
        if findings and tool == "bash" and not any(f.rule in GUARDS for f in findings):
            read = without_agent_messages(text, root)
            if read != text:
                findings = with_hook(read, analyse(tool, read, ad, root, language, cwd, other_shell))
    except UNREADABLE as exc:
        # fail closed: a text the reviewer cannot read goes to the owner
        failed = [Finding("ask", "classifier-error", f"classifier error, the owner decides: {type(exc).__name__}: {exc}", review_error=True)]
        result = _result(failed, owner)
        dialog = owner_dialog(failed, tool, text, ad, root, language, broken=True)
        if dialog:
            result["dialog"] = dialog
        return result
    result = _result(findings, owner)
    decision = result["decision"]
    ttl = ad.get("grants", {}).get("ttl_minutes", 0)
    if decision == "ask" and ttl > 0:
        asks = [f for f in findings if f.decision == "ask"]
        live = live_grants(root)
        if all(grantable(f.rule, f.obj) and (f.rule, f.obj) in live for f in asks):
            return _result(findings, owner, "allow", "owner-approved", None, [f"{f.rule} {f.obj}" for f in asks])
    if decision == "ask" and strict_judge:
        _delegate(result, findings, tool, text, ad, language)
    elif decision == "judge":
        result["context"] = _context_line(result)
    elif decision == "allow" and re.search(judge_pattern(ad), text, re.I):
        result["mark"] = "reviewed"
    if decision in ("ask", "judge"):
        dialog = owner_dialog(findings, tool, text, ad, root, language, search_until(started) if fast else None, "review_error" in result, cwd, read)
        if dialog:
            result["dialog"] = dialog
    return result


def adapter_failure(exc: AdapterError) -> dict[str, Any]:
    return _result([Finding("ask", "adapter-error", f"adapter invalid, every reviewed call goes to the owner: {exc}", review_error=True)], DEFAULTS["owner"])
