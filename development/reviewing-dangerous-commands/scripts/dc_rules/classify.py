"""Orchestration: the project hook, the scan of one text with every rule, and the decision (`classify`)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shlex
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from .adapter import AdapterError, DEFAULTS, _copy_defaults
from .core import CONTEXT, DECISIONS, Finding, GRANT_COMMAND_RE, MARKER_GUARD_RE, QUEUE_GIT_READERS, QUEUE_READERS, QUEUE_REL, QUEUE_WRITE_COMMAND_RE, RANK, base
from .data import INLINE_CODE_RE, kafka, qdrant, sql, storage
from .dialog import compose, flat, items_of, load_labels, locate, search_until
from .explain import request
from .fs import LINK_RE, code_rmtree, fs, path_finding
from .git import GIT_VALUE_FLAGS, git
from .grants import GRANTS_NAME, call_scopes, covered, end_scopes, grantable, live_grants, live_scopes, scope_phrase
from .judge import JUDGE_IDS, judge_pattern, judge_questions, prefilter_pattern
from .kube import helm, kube
from .pyview import python_view, rmtree_values
from .resolve import Resolver
from .shell import ASSIGN_RE, CD_INSIDE_RE, CD_WORDS, PYTHON_RE, SKIP_FIRST, TOK_RE, WRAPPERS, _cd_folder, _cd_target, _command_start, _heredocs, _tool_name, own_cli_text, split_segments, target_words, texts_of, tokenize, tool_word, until_operator, without_redirects
from .unknown import unknown_tool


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
    if spec is None or spec.loader is None:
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
            scoped = item.get("scope_grant", False)
            if not isinstance(scoped, bool) or (scoped and decision == "block"):
                raise TypeError("a finding's scope_grant must be true or false, and never true for a block")
            out.append(Finding(decision, rule, why, obj, review_error=broken, scope=(rule, obj, True) if scoped and not broken else None))
        return out
    except (Exception, SystemExit) as exc:
        return [Finding("ask", "project-hook-error", f"the project hook failed, the owner decides: {type(exc).__name__}: {exc}", "", review_error=True)]


GIT_ENV_RE = re.compile(r"\bGIT_(?:DIR|WORK_TREE)=", re.I)
LOAD_RE = re.compile(r"\s*%load\s+(.+?)\s*")


def _scan(tool: str, text: str, ad: dict[str, Any], root: Path, split: bool = True, resolver: Resolver | None = None, links: bool = False) -> list[Finding]:
    """The generic findings of one text: `bash` is read as commands, `eval` as a code cell. With split=False
    the whole text is one segment (a call's source from python_view, which may span lines)."""
    findings: list[Finding] = []
    allow_rules = [r for r in ad["rules"] if r["decision"] == "allow"]
    cwd: str | None = str(root)  # the folder relative paths mean now; None once a cd leads somewhere unknown
    pushed: list[str | None] = []
    cd_unseen = False  # a cd the tracking missed (`{ cd x; ...}`, `bash -c "cd x && ..."`): git then runs in an unknown folder
    git_env = False  # GIT_DIR or GIT_WORK_TREE was set on this line: git then works on a repository we cannot name
    moved: set[str] = set()  # branch names an earlier command of this line renamed, copied or moved
    for seg in split_segments(text) if split else ([text.strip()] if text.strip() else []):
        toks0 = tokenize(seg)
        if not toks0:
            continue
        first = base(toks0[0])
        if first == "popd":
            cwd = pushed.pop() if pushed else None
            continue
        if first in CD_WORDS:
            if first == "pushd":
                pushed.append(cwd)
            target = _cd_target(toks0[1:])
            # tokenize drops backticks, so a command substitution is looked for in the segment itself
            cwd = None if "`" in seg or (first == "pushd" and target is None) else _cd_folder(target, cwd)
            continue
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
            for s in texts_of(seg):
                toks = tokenize(s)
                for part in split_segments(s):  # a string may hold several commands: each is read on its own
                    ptoks = tokenize(part, True)
                    if not ptoks or base(ptoks[0]) in SKIP_FIRST:
                        continue
                    for i in range(len(ptoks)):
                        b = tool_word(ptoks, i)
                        if b in ("kubectl", "oc"):
                            seg_findings += kube(b, until_operator(ptoks[i + 1 :]), ad, cwd)
                        elif b == "helm":
                            seg_findings += helm(until_operator(ptoks[i + 1 :]), ad)
                    gtoks = tokenize(part, True, True) if "git" in part.lower() else []
                    for i in range(len(gtoks)):
                        if tool_word(gtoks, i) == "git":
                            seg_findings += git(until_operator(gtoks[i + 1 :]), ad, repo, moved)
                found = fs(toks, ad, root, cwd, target_words(s), links)
                if resolver is not None and s == seg:
                    found = resolver.command(seg, toks, found, cwd)
                seg_findings += found
                seg_findings += sql(s, code, ad)
                seg_findings += storage(s, toks, ad)
                seg_findings += kafka(s, ad)
                seg_findings += qdrant(s, ad)
                if code:
                    seg_findings += code_rmtree(s, ad, root, links)
        if tool == "bash":
            seg_findings += unknown_tool(seg, ad)
        if allow_rules and any(r["rx"].search(seg) for r in allow_rules):
            seg_findings = [f for f in seg_findings if f.decision == "block"]  # an allow rule never lifts a block
        findings += seg_findings
    return findings


def _scan_view(view: tuple[list[str], list[str]], ad: dict[str, Any], root: Path, links: bool) -> list[Finding]:
    """Review a python_view: its commands like bash text, its code calls like a code cell."""
    commands, code = view
    findings = _scan("bash", "\n".join(commands), ad, root, links=links) if commands else []
    for c in code:
        findings += _scan("eval", c, ad, root, split=False, links=links)
    return findings


def _python_deletes(findings: list[Finding], source: str, ad: dict[str, Any], root: Path, relative: bool, notes: list[str]) -> list[Finding]:
    """The findings of a Python source with its `rmtree` paths read from the source itself, when every one is proven
    there (rmtree_values); `relative`: a relative path means the project folder here."""
    ours = [f for f in findings if f.rule.startswith("fs-") and f.why.startswith("rmtree ")]
    if not any(f.rule == "fs-variable" for f in ours) or any(r["decision"] == "allow" and r["rx"].search(source) for r in ad["rules"]):
        return findings
    values, unknown = rmtree_values(source)
    notes += unknown
    if values is None or len(values) != len(re.findall(r"\brmtree\s*\(", source)):
        return findings
    links = LINK_RE.search(source) is not None or ".link(" in source
    found: list[Finding] = []
    for kind, path in values:
        deeper = links or re.search(r"copytree|extractall|unpack_archive|subprocess|os\.system|popen|\bsh\(|tool\.", source) is not None
        if kind == "fresh":
            rest = path[1:]
            if path and (not path.startswith("/") or ".." in rest.split("/") or links or (("/" in rest or not rest) and deeper)):
                notes.append("a path below a fresh temp folder of this cell could lead out of it")
                return findings
            continue
        if not path or re.search(r"[\\$%`]|^[A-Za-z]:|^~|^//", path) or (not relative and not path.startswith("/")):
            return findings
        f = path_finding(path, ad, root, str(root), "rmtree", links)
        if f:
            found.append(f)
        elif links:
            return findings
    return [f for f in findings if f not in ours] + found


def _review(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None, notes: list[str]) -> tuple[list[Finding], str]:
    """(findings, reviewed): the generic findings of text, and the text the adapter's ask and judge rules run
    over: for bash the text without data heredoc bodies and without parsed Python bodies, plus each parsed
    body's view; for an eval cell with a view, the view."""
    if tool == "eval":
        view = None if language == "js" else python_view(text)
        links = LINK_RE.search(text) is not None
        found = _scan("eval", text, ad, root, links=links) if view is None else _scan_view(view, ad, root, links)
        if language != "js":
            found = _python_deletes(found, text, ad, root, True, notes)
        return found, text if view is None else "\n".join([*view[0], *view[1]])
    kept, bodies = _heredocs(text)
    # a PowerShell command (language `powershell`) is not read as a shell script
    resolver = None if language == "powershell" else Resolver(text, kept, ad, root)
    links = LINK_RE.search(text) is not None
    findings = _scan("bash", kept, ad, root, resolver=resolver, links=links)
    if resolver is not None:
        notes += resolver.notes
    reviewed = [kept]
    here = CD_INSIDE_RE.search(kept) is None
    for body, view in bodies:  # `python - <<EOF`, `psql <<EOF`: the body is code
        found = _scan("eval", body, ad, root, links=links) if view is None else _scan_view(view, ad, root, links)
        if not re.search(r"\$|`", body):  # an unquoted delimiter would let the shell expand those
            found = _python_deletes(found, body, ad, root, here, notes)
        findings += found
        if view is not None:
            reviewed += [*view[0], *view[1]]
    return findings, "\n".join(reviewed)


def _rule_scope(rule: str, rx: re.Pattern[str], reviewed: str) -> tuple[str, str, bool] | None:
    """The scope of a project rule that says `scope_grant`: the tool and subcommand of the one command it matches."""
    places: set[str] = set()
    for seg in split_segments(reviewed):
        if not rx.search(seg):
            continue
        raws = without_redirects([m.group(0) for m in TOK_RE.finditer(seg)])
        raws = raws[_command_start(raws) :]
        if not raws or "$" in seg or "`" in seg:
            return None
        words = [base(raws[0].strip("\"'"))]
        launched = words[0] in ("uv", "npx") or PYTHON_RE.fullmatch(words[0]) is not None or words[0] in ("bash", "sh", "node")
        for r in raws[1:]:
            if r.startswith("-"):
                continue
            words.append(r)
            if launched and (r in ("run",) or PYTHON_RE.fullmatch(_tool_name(r))):
                continue
            if launched:
                launched = False  # the script: its subcommand follows
                continue
            break
        places.add(" ".join(words))
    return (rule, places.pop(), True) if len(places) == 1 else None


MESSAGE_SUBCOMMANDS = ("commit", "tag", "notes", "merge", "revert")
GIT_MESSAGE_ALONE_RE = re.compile(r"-[A-Za-z]*m|--message")
GIT_MESSAGE_ATTACHED_RE = re.compile(r"(?:-[A-Za-z]*m|--message=)([\"'].*)", re.S)
GH_MESSAGE_ALONE_RE = re.compile(r"--(?:title|body)")
GH_MESSAGE_ATTACHED_RE = re.compile(r"--(?:title|body)=([\"'].*)", re.S)


def _shell_words(text: str) -> list[tuple[int, int, bool]]:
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


def _plain_quoted(word: str) -> bool:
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


def strip_message_values(text: str) -> str:
    """text with the message values of commands that only record a message emptied (`''`), so a block rule does
    not read a commit message as if it were a command. Covers `git commit|tag|notes|merge|revert` with
    `-m VALUE`, `-mVALUE`, `-am VALUE`, `--message VALUE`, `--message=VALUE` and `gh pr|issue create|edit` with
    `--title`/`--body` (VALUE or `=VALUE`), up to the next `;`, `&&`, `||`, `|` or line end. A value is removed
    only when it is one quoted string the shell does not expand (see `_plain_quoted`): `"$(cat .env)"` runs, so
    it stays; `-F file` reads a file and stays; a heredoc body is not touched."""
    words = _shell_words(text)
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
                if _plain_quoted(raw(k + 1)):
                    spans.append((words[k + 1][0], words[k + 1][1]))
                k += 2
                continue
            m = attached.fullmatch(w)
            if m and _plain_quoted(m.group(1)):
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


def _queue_write(tool: str, text: str, ad: dict[str, Any]) -> bool:
    """True for a text that may write the queue file (the adapter's `queue.file`): a `danger_classify.py queue`
    command other than `queue list`, a code cell or code heredoc that names the file, or a shell command that names
    it and is not a plain reader (`cat`, `grep`, `jq`, `git add|diff|commit` ..., with no redirection into it).
    Reading, staging and searching pass: the file is a report of what waits, it approves nothing."""
    words = re.sub(r"[\"',\[\]()]", " ", re.sub(r"\\\r?\n", " ", text))
    if QUEUE_WRITE_COMMAND_RE.search(words):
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


def analyse(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, notes: list[str] | None = None) -> list[Finding]:
    """The generic and the adapter's findings. `notes` collects what is known about values that stayed unproven."""
    if MARKER_GUARD_RE.match(text):
        return [Finding("block", "approval-marker", "a first line that starts with `danger-review:` (owner-approved, reviewed, context) is added by the danger-review extension; a call may not carry it. Remove that line and run the command again", "")]
    names_grants = GRANTS_NAME in text.lower()
    writes_queue = _queue_write(tool, text, ad)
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
    if writes_queue or _queue_write(tool, text, ad):
        return [QUEUE_BLOCK]
    if names_grants or GRANTS_NAME in text.lower():
        return [Finding("block", "grants-file", "the owner's grants file is written by the danger-review extension only; a command or code may not name, read or change it. Remove it from the call", "")]
    if GRANT_COMMAND_RE.search(re.sub(r"[\"',\[\]()]", " ", re.sub(r"\\\r?\n", " ", text))):
        return [Finding("block", "grants-file", "`danger_classify.py grant` records the owner's Yes and is run by the danger-review extension only. Remove it from the call", "")]
    findings, reviewed = _review(tool, text, ad, root, language, [] if notes is None else notes)
    blocked = strip_message_values(text) if any(r["decision"] == "block" for r in ad["rules"]) else text
    for r in ad["rules"]:
        if r["decision"] == "allow":
            continue
        m = r["rx"].search(blocked if r["decision"] == "block" else reviewed)  # a block rule reads everything, data included, except the message of a commit
        if m:
            scope = _rule_scope(r["id"], r["rx"], reviewed) if r.get("scope_grant") else None
            findings.append(Finding(r["decision"], r["id"], r["why"] + (f". Use: {r['use']}" if r.get("use") else ""), m.group(0).strip()[:200], use=str(r.get("use") or ""), scope=scope))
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
        "findings": list({(f.decision, f.rule, f.why, f.obj): {"decision": f.decision, "rule": f.rule, "why": f.why, "obj": f.obj} for f in shown}.values()),
        "mark": mark,
        "context": context,
        "granted": granted or [],
    }
    # an `ask` that comes only from failures of the review itself: the owner is told once, not once per command
    if result["decision"] == "ask" and shown and all(f.review_error for f in shown):
        result["review_error"] = {"key": review_error_key(shown), "error": "; ".join(dict.fromkeys(f.why for f in shown))[:600]}
    return result


def _one_line(text: str, limit: int) -> str:
    line = re.sub(r"\s*[\r\n]+\s*", " ", text)
    return line if len(line) <= limit else line[: limit - 3] + "..."


def _context_line(result: dict[str, Any], notes: list[str]) -> str:
    """The one-line reading of a judge decision that the extension puts before the call for the judge model, with what
    is known about the values the call builds its paths from."""
    known = _one_line(f". Known: {'; '.join(dict.fromkeys(notes))}", 160) if notes else ""
    return _one_line(f"{CONTEXT}{', '.join(result['rules'])}: {'; '.join(result['reasons'])}", 400 - len(known)) + known


def owner_dialog(findings: list[Finding], tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, until: float | None = None, broken: bool = False) -> dict[str, Any] | None:
    """What the owner is shown about these findings (dialog.py), with the request for a model's explanation of them
    (explain.py) when the adapter asks for one, or None when it cannot be built: the plain English reasons are shown
    then. Display only, so no failure here may reach the decision. The triggering lines of a multi-line call are
    searched for until the time.monotonic() `until`; None searches for none. `broken`: the findings are failures of
    the review itself, which the dialog says and no model is asked about."""
    try:
        labels = load_labels(ad["owner_dialog"]["language"])
        shown = sorted(findings, key=lambda f: -RANK[f.decision])
        lines: dict[tuple[str, str, str, str], list[int]] = {}
        if until is not None and "\n" in text:
            try:
                lines = locate(tool, text, shown, lambda source: analyse(tool, source, ad, root, language), re.compile(prefilter_pattern(ad), re.I), until)
            except Exception:  # noqa: BLE001 - no line is named
                lines = {}
        dialog = compose(items_of(shown, lines), labels, ad["owner"], tool, text, broken)
        dialog["judge"] = dict(zip(JUDGE_IDS, judge_questions(ad)))
        ask = None if broken else request(ad, tool, text, dialog["items"])
        if ask:
            dialog["explain"] = ask
        return dialog
    except Exception:  # noqa: BLE001 - see the docstring
        return None


def classify(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None = None, hook_context: dict[str, Any] | None = None, session: str | None = None) -> dict[str, Any]:
    """Classify one bash command or code cell. language is the code cell's language (`js` is not read as Python).
    The result holds decision, reasons, rules, objects, owner and
      findings  every finding as {decision, rule, why, obj}
      mark      "reviewed" (allowed, but the judge rule would still match: the extension marks the call so the
                judge is not asked) or "owner-approved" (an unexpired grant covers every ask), else null
      context   for a judge decision, the line that tells the judge model how the classifier read the call
      granted   the "rule obj" grants and the "scope rule: ..." scope grants that applied
      scopes    only with `session` (the omp main session, with a dialog): the scopes the findings lie in
      scope_offer  whether the dialog may offer to approve those scopes for a while
      revoked   with `session`: the scope grants this call ends, since it changes the cluster or account later calls go to
      dialog    only for ask and judge: what the owner dialog shows (dialog.py); absent when it cannot be built
    A project hook (adapter key `hook`) adds findings; it can raise a decision, never lower it."""
    revoked = end_scopes(root, session, text) if session else []
    result = _classify(tool, text, ad, root, language, hook_context, session)
    if revoked:
        result["revoked"] = revoked
    return result


def _classify(tool: str, text: str, ad: dict[str, Any], root: Path, language: str | None, hook_context: dict[str, Any] | None, session: str | None) -> dict[str, Any]:
    owner = ad.get("owner", DEFAULTS["owner"]) if isinstance(ad, dict) else DEFAULTS["owner"]
    started = time.monotonic()
    notes: list[str] = []
    try:
        findings = analyse(tool, text, ad, root, language, notes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, re.error) as exc:
        # fail closed: a text the reviewer cannot read goes to the owner
        failed = [Finding("ask", "classifier-error", f"classifier error, the owner decides: {type(exc).__name__}: {exc}", review_error=True)]
        result = _result(failed, owner)
        dialog = owner_dialog(failed, tool, text, ad, root, language, broken=True)
        if dialog:
            result["dialog"] = dialog
        return result
    fast = time.monotonic() - started < 1.0  # a slow reading (git probes) is not repeated to find lines
    if ad.get("hook") and not any(f.decision == "block" for f in findings):
        findings += hook_findings(ad, root, tool, text, hook_context)
    result = _result(findings, owner)
    decision = result["decision"]
    ttl = ad.get("grants", {}).get("ttl_minutes", 0)
    scopes: list[dict[str, Any]] = []
    offer = False
    if decision == "ask" and ttl > 0:
        asks = [f for f in findings if f.decision == "ask"]
        live = live_grants(root)
        exact = {id(f) for f in asks if grantable(f.rule, f.obj) and (f.rule, f.obj) in live}
        if len(exact) == len(asks):
            return _result(findings, owner, "allow", "owner-approved", None, [f"{f.rule} {f.obj}" for f in asks])
        if session and "review_error" not in result:
            scopes, offer = call_scopes(findings, text, tool)
            granted = live_scopes(root, session)
            used = [i for i in scopes if covered(i, granted)]
            # every finding that is not an exact grant must lie in a granted scope: one outside asks
            rest = [f for f in findings if f.decision != "allow" and id(f) not in exact]
            each = [call_scopes([f], text, tool) for f in rest]
            if used and all(every and covered(items[0], granted) for items, every in each):
                names = [f"{f.rule} {f.obj}" for f in asks if id(f) in exact] + [f"scope {i['rule']}: {scope_phrase(i)}" for i in used]
                return _result(findings, owner, "allow", "owner-approved", None, names)
    if scopes:
        result["scopes"], result["scope_offer"] = scopes, offer
    if decision == "judge":
        result["context"] = _context_line(result, notes)
    elif decision == "allow" and re.search(judge_pattern(ad), text, re.I):
        result["mark"] = "reviewed"
    if decision in ("ask", "judge"):
        dialog = owner_dialog(findings, tool, text, ad, root, language, search_until(started) if fast else None, "review_error" in result)
        if dialog:
            if offer:
                try:
                    labels = dialog["labels"]
                    dialog["scope"] = {"row": "\n".join(labels["scope_row"].format(scope=flat(scope_phrase(i), 200)) for i in scopes), "answer": labels["yes_scope"].format(minutes=ttl)}
                except Exception:  # noqa: BLE001 - no scope answer is offered then
                    pass
            result["dialog"] = dialog
    return result


def adapter_failure(exc: AdapterError) -> dict[str, Any]:
    return _result([Finding("ask", "adapter-error", f"adapter invalid, every reviewed call goes to the owner: {exc}", review_error=True)], DEFAULTS["owner"])
