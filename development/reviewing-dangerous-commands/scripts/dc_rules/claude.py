"""The Claude Code hook: maps the classifier's verdict to a PreToolUse answer, and records what the owner approved.

Part of the reviewer; `claude_hook.py` is the entry point Claude Code starts, `danger_classify.py claude-settings`
prints the settings that register it. What it does, in short (references/claude-code.md has the details):

  PreToolUse on Bash and PowerShell  classify the command in this process. Before an `ask` reaches a prompt somebody
  can answer, the adapter's `owner_dialog` may have a model explain the call (explain.py), through the judge's backend.
    allow  no answer (exit 0, no decision): Claude Code's own permission settings decide; the hook only makes things stricter.
    block  `deny`, the reason names the supported alternative.
    judge  the judge backend of the adapter answers; a refusal becomes `ask`; an error leaves the call unjudged (fail open).
    ask    `ask`: Claude Code's own owner prompt (an allow rule cannot skip it, the agent cannot answer it). Where no prompt
           can be shown (`dontAsk` mode, `bypassPermissions` mode unless the adapter says `ask_in_bypass`, a run that sets
           DANGER_REVIEW_HEADLESS) the call is denied as pending (`deny` with the pending text and a line in the queue
           report) or, with DANGER_REVIEW_HEADLESS=defer in `claude -p`, deferred (`defer`, resumed with `--resume`).
    The hook's own rules add `ask` findings: a command that starts `claude` without this hook or as a nested `-p` session, one
    that names a variable or setting of the review, and one that may change a settings file, the adapter or the reviewer.
  PreSkillShellCommand  the same review for a command a skill injects while it loads; nobody can be asked there, so an `ask`
    is denied as pending.
  PreToolUse on file tools  deny the grants file and the state file, deny writes to the queue file, ask before a file tool
    changes the settings, the adapter or the reviewer's own files (pending deny where no prompt can be shown).
  PostToolUse and PostToolUseFailure  a call the hook asked about that ran was approved by the owner: log it, store the
    grant (adapter `grants.ttl_minutes`), drop its line from the queue report.
  UserPromptSubmit  note that the owner is there: a failure of the review is then asked about once per prompt.

The hook keeps its own wall clock (Watch): before its timeout it writes the most severe answer known by then.
Nothing here lowers a decision of Claude Code itself: deny and ask rules and the modes still apply to what the hook lets through."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple

from . import explain
from .adapter import AdapterError, _copy_defaults, load_adapter
from .classify import adapter_failure, classify, is_repair, owner_dialog, repair_verdict, review_error_key, strip_message_values
from .claude_judge import NESTED_ENV, JudgeError, JudgeTimeout, explain_call, explain_model, judge_call
from .core import ADAPTER_REL, Finding, GRANTS_REL, LOG_REL, QUEUE_GIT_READERS, QUEUE_READERS, RANK, SKILL, base
from .dialog import compose, items_of, load_labels, visible
from .grants import GRANTS_NAME, TIME_FORMAT, store_grants
from .judge import JUDGE_IDS, judge_questions, prefilter_pattern
from .log import append_log, log_entry
from .queue import bound_digest, call_hash, enqueue, queue_path, remove
from .shell import ASSIGN_RE, CD_WORDS, PYTHON_RE, UV_VALUE_FLAGS, WRAPPERS, _heredocs, _tool_name, split_segments, tokenize

HEADLESS_ENV = "DANGER_REVIEW_HEADLESS"
APPROVE_ENV = "DANGER_REVIEW_APPROVE"
STATE_NAME = "danger-review-claude-asked"  # the hook's own record of the calls it asked about; a call may not name it
STATE_REL = f".omp/state/{STATE_NAME}.json"
STATE_KEEP = timedelta(days=1)
SHELL_TOOLS = ("Bash", "PowerShell")
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit", "MultiEdit")
READ_TOOLS = ("Read", "Glob", "Grep")
FILE_TOOLS = EDIT_TOOLS + READ_TOOLS
PRE_MATCHER = "|".join(SHELL_TOOLS + FILE_TOOLS)
SKILL_EVENT = "PreSkillShellCommand"  # a skill's injected command: PreToolUse does not fire for it
# Where the pinned copies of this skill sit. The project's skills lock records, per harness, the skills folder the copy is in
# (`skills.<skill>.targets.<harness id>.dest`, written by the skill repository's install.py from its harness registry; the
# copy is `<dest>/<skill>`); these two are the usual copies for Claude Code and omp, used as well, and alone for a project
# with no lock or a pin that records no targets.
LOCK_REL = ".agents/skills.lock.json"
CLAUDE_HARNESS = "claude"
SKILL_FOLDERS = (f".claude/skills/{SKILL}", f".agents/skills/{SKILL}")
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")
# The oldest Claude Code the generated settings work on: `onFailure` needs 2.1.295, a Bash matcher sees Monitor commands from
# 2.1.314, and PreSkillShellCommand (an older version warns about the unknown event at every start) needs 2.1.332.
MIN_CLAUDE_VERSION = "2.1.332"


def pinned_folders(root: Path) -> dict[str, str]:
    """{harness id: folder relative to the project} of the copies of this skill the project's skills lock records (the
    recorded skills folder plus this skill's name); empty without a lock, without this skill in it, or for an entry with no
    `targets`. A destination that is not a plain path inside the project is left out."""
    try:
        targets = json.loads((root / LOCK_REL).read_text(encoding="utf-8"))["skills"][SKILL]["targets"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    out: dict[str, str] = {}
    for agent, record in targets.items() if isinstance(targets, dict) else ():
        dest = record.get("dest") if isinstance(record, dict) else None
        if not isinstance(dest, str):
            continue
        norm = dest.replace("\\", "/").strip("/")
        if norm and not dest.startswith(("/", "\\", "~")) and not re.match(r"[A-Za-z]:", dest) and ".." not in norm.split("/"):
            out[str(agent)] = f"{norm}/{SKILL}"
    return out


def skill_folders(root: Path) -> list[str]:
    """Every project-relative folder that may hold a copy of this skill: what the lock records, and the two usual ones."""
    return list(dict.fromkeys([*pinned_folders(root).values(), *SKILL_FOLDERS]))


def claude_skill_folder(root: Path) -> str:
    """The folder of the copy Claude Code loads: the lock's destination for the `claude` harness, else the usual one."""
    return pinned_folders(root).get(CLAUDE_HARNESS, SKILL_FOLDERS[0])


class Outcome(NamedTuple):
    """What the hook prints: a JSON object (or None for no output) and the exit code (0, or 2 with `stderr` as the reason)."""
    output: dict[str, Any] | None = None
    code: int = 0
    stderr: str = ""


NOOP = Outcome()


# ---------------------------------------------------------------------------------------------------------------- output

def answer(decision: str, reason: str) -> Outcome:
    # `hookEventName` stays PreToolUse for PreSkillShellCommand too, as Claude Code documents for a script on both events
    return Outcome({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}})


ASK_TAIL = (
    "If this call is not approved it is pending, not refused: do not route around it with another command or a changed call; "
    "continue independent work, and when none is left, end the turn and list this call as waiting for approval, with the steps "
    "that wait behind it."
)


def ask_reason(owner: str, reason: str, dialog: dict[str, Any] | None = None, notes: tuple[str, ...] = (), explained: tuple[str, str] = ("", "")) -> str:
    """The owner's prompt text; Claude reads it when the prompt is not answered or the call is denied in a `-p` run.
    Its last paragraph is the English reason and what Claude is to do. With `dialog` the owner first reads, above where
    Claude Code folds a long prompt, the gist of the model's explanation and the reviewer's findings; then the judge
    `notes` and the rest of the explanation (Claude Code shows the command itself)."""
    english = f"danger-review: needs {owner}: {reason}. {ASK_TAIL}"
    if dialog is None:
        return english
    gist, rest = explained
    top = "\n".join(part for part in (dialog["title"], gist, dialog["findings"]) if part)
    return "\n\n".join(part for part in (top, *notes, rest, english) if part)


# seconds of the hook's timeout kept for Python to start, the clock's margin, ending a model process, the report and the log
HOOK_MARGIN = 20
POST_TIMEOUT, PROMPT_TIMEOUT = 30, 10  # of the other handlers in the generated settings


def hook_timeout(ad: dict[str, Any]) -> int:
    """The timeout of the PreToolUse hook in the generated settings."""
    return max(120, ad["judge"]["timeout_seconds"] + 30)


def explain_seconds(ad: dict[str, Any], spent: float) -> float | None:
    """The time the explanation may take after `spent` seconds of this hook run: its own limit, or what is left of the
    hook's timeout when that is less; None when too little is left to ask. Without a limit in the adapter it is 15 s
    for `claude-cli`, which starts a process (7.7 to 10.2 s measured), else 8 s."""
    left = hook_timeout(ad) - spent - HOOK_MARGIN
    limit = ad["owner_dialog"]["explain"]["timeout_seconds"] or (15 if ad["judge"]["backend"] == "claude-cli" else 8)
    return min(limit, left) if left >= 2 else None


def _attended(env: dict[str, str]) -> bool:
    """False in the judge's own session and in `claude -p`, where nobody reads a prompt."""
    return env.get(NESTED_ENV) != "1" and env.get("CLAUDE_CODE_SESSION_ATTENDED") != "0" and not env.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")


def _explained(ad: dict[str, Any], env: dict[str, str], tool: str, text: str, dialog: dict[str, Any], questions: list[str],
               who: dict[str, Any], started: float, log_path: Path) -> tuple[str, str]:
    """The model's part of the owner's prompt as (gist, rest): empty when none is wanted or nobody is there to read
    it, else its rows or the line that says it was not available. `questions` are the ids of the judge questions
    answered yes. Display only: no failure here reaches the decision."""
    try:
        if not _attended(env):
            return "", ""
        ask = explain.request(ad, tool, text, dialog["items"])
        if ask is None:
            return "", ""
        if ad["judge"]["backend"] == "off":
            return explain.parts(None, dialog["labels"])
        model = explain_model(ad)
        fields, outcome, asked = None, "timeout", time.monotonic()
        seconds = explain_seconds(ad, asked - started)
        if seconds is not None:
            prompt = ask["prompt"] + "".join(ask["judge"][q] for q in questions)
            try:
                fields = explain.parse(explain_call(ad, ask["system"], prompt, model, seconds, env))
                outcome = "ok" if fields else "error"
            except JudgeTimeout:
                pass
            except JudgeError:
                outcome = "error"
        _append(log_path, explain.entry({**who, "tool": tool}, outcome, model, round((time.monotonic() - asked) * 1000)))
        return explain.parts(fields, dialog["labels"])
    except Exception:  # noqa: BLE001 - see the docstring
        return "", ""


def pending_reason(owner: str, reason: str, qid: int | None, mode: str) -> str:
    where = (
        "" if qid is None
        else f" Queued as #{qid} for the report (`danger_classify.py queue list`); nothing in this session can approve it, "
        f"{owner} is asked when the identical call is run again where they can answer."
    )
    deferred = " The run stops here and can be resumed once the call is approved." if mode == "defer" else ""
    return (
        f"danger-review: needs {owner} (pending, not refused): {reason}.{where}{deferred} The call did not run. "
        "Do not route around it with another command or a changed call. Continue independent work; when none is left, end the turn "
        "and list this call as waiting for approval, with the steps that wait behind it."
    )


def owner_answer(mode: str, ad: dict[str, Any], reason: str, finding: Finding, tool: str, text: str, root: Path,
                 env: dict[str, str], who: dict[str, Any], started: float, log_path: Path) -> Outcome:
    """`ask` where the owner can be asked, a pending `deny` where not: for the hook's own asks that are never queued or deferred
    (a file tool, a review that failed). `finding` is what the owner's prompt is made of."""
    if mode != "dialog":
        return answer("deny", pending_reason(ad["owner"], reason, None, "pending"))
    dialog = owner_dialog([finding], tool, text, ad, root, broken=finding.review_error)
    explained = _explained(ad, env, tool, text, dialog, [], who, started, log_path) if dialog and not finding.review_error else ("", "")
    return answer("ask", ask_reason(ad["owner"], reason, dialog, explained=explained))


REPAIR_HINT = "The review itself is broken: repair it (check-adapter; edit the adapter or the project hook it names)"


def broken_answer(owner: str, error: str) -> Outcome:
    """The same failure of the review again before the owner's next prompt: no second prompt, the call is pending."""
    return answer("deny", (
        f"danger-review: the review itself is broken ({error}); {owner} has been told (pending, not refused). The call did not run "
        f"and was not queued. {REPAIR_HINT}. Do not route around the review with another command or a changed call. If you cannot "
        "repair it, end the turn and list this call as waiting for approval."
    ))


class Watch:
    """The hook's own wall clock (claude_hook.py starts it). Whatever still runs `MARGIN` seconds before Claude Code would
    give up on the hook, it writes the most severe answer known by then and ends the process: a hang cannot turn into no
    answer. One answer only is ever written, and one that cannot be written ends the process with exit 2, which blocks.
    A regular expression that never returns holds the interpreter and with it this clock; `onFailure: block` covers that."""

    MARGIN = 5

    def __init__(self, write: Callable[[Outcome], None], quit_: Callable[[int], None] = os._exit) -> None:
        self._write, self._quit = write, quit_
        self._lock = threading.Lock()
        self._written = False
        self._started = time.monotonic()
        self.known = NOOP  # what to answer should the time run out
        self.limit(120)  # until the adapter is read

    def limit(self, timeout: float) -> None:
        self.deadline = self._started + timeout - self.MARGIN

    def _emit(self, outcome: Outcome) -> bool:
        self._written = True
        try:
            self._write(outcome)
        except BaseException:  # noqa: BLE001 - whatever failed, the answer did not get out
            self._quit(2)
            return False
        return True

    def answer(self, outcome: Outcome) -> None:
        with self._lock:
            if not self._written:
                self.known = outcome
                self._emit(outcome)

    def expire(self) -> None:
        with self._lock:
            if not self._written and not self._emit(self.known):
                return
            self._quit(self.known.code)

    def start(self) -> None:
        def wait() -> None:
            while time.monotonic() < self.deadline:
                time.sleep(max(0.05, min(0.5, self.deadline - time.monotonic())))
            self.expire()

        threading.Thread(target=wait, name="danger-review-clock", daemon=True).start()


def unfinished(mode: str, owner: str, reason: str) -> Outcome:
    """What the hook answers when its time runs out: the plain prompt where one can be shown, else what that mode does
    with an `ask`."""
    if mode == "dialog":
        return answer("ask", ask_reason(owner, reason))
    return answer("defer" if mode == "defer" else "deny", pending_reason(owner, reason, None, mode))


# --------------------------------------------------------------------------------------------------------- environment

def approved_prefixes(env: dict[str, str]) -> list[str]:
    """Approval hashes (or prefixes of at least 12 hex digits) the owner approved for this run, from DANGER_REVIEW_APPROVE.
    The variable belongs to the process that starts `claude`; a command the agent runs cannot change it."""
    return [t for t in re.split(r"[\s,;]+", env.get(APPROVE_ENV, "").lower()) if len(t) >= 12 and re.fullmatch(r"[0-9a-f]+", t)]


def approval_hash(tool: str, text: str, res: dict[str, Any], root: Path) -> str:
    """What the owner approves by hash: the tool, the exact text, the classifier's rules and objects and the content of every file
    the call names. A call sent through another tool, read differently by the classifier or naming a changed file has another hash."""
    parts = [tool, text, sorted(res["rules"]), sorted(res["objects"]), bound_digest(text, root)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def dialog_mode(payload: dict[str, Any], env: dict[str, str], ad: dict[str, Any]) -> str:
    """`dialog` when Claude Code can show the owner a prompt, `pending` when it cannot (the call is denied as pending),
    `defer` when the run asked for deferral (`claude -p`). Claude Code sends a `defer` from an interactive session through
    its normal permission flow, which in `bypassPermissions` mode runs the call: there a deferral is pending instead."""
    if payload.get("hook_event_name") == SKILL_EVENT:
        return "pending"  # Claude Code treats `ask` and `defer` for an injected command as a block without a reason
    mode = payload.get("permission_mode")
    headless = env.get(HEADLESS_ENV, "").strip().lower()
    if headless == "defer":
        return "pending" if mode == "bypassPermissions" else "defer"
    if headless:
        return "pending"
    if mode == "dontAsk" or (mode == "bypassPermissions" and not ad["claude_code"]["ask_in_bypass"]):
        return "pending"
    return "dialog"


def who_of(payload: dict[str, Any]) -> dict[str, Any]:
    agent = payload.get("agent_id")
    kind = payload.get("agent_type")
    return {
        "session": payload.get("session_id") if isinstance(payload.get("session_id"), str) else None,
        "agent": f"{kind if isinstance(kind, str) else 'subagent'}:{agent}" if isinstance(agent, str) and agent else None,
        "tool_call_id": payload.get("tool_use_id") if isinstance(payload.get("tool_use_id"), str) else None,
    }


# ------------------------------------------------------------------------------------------------- guards on `claude`

# `claude` as a command word, with or without a path (`/usr/local/bin/claude`, `C:\x\claude.exe`, `npx @anthropic-ai/claude-code`);
# not the folder `.claude/...`, a folder named claude (`claude/x`) or a file such as `claude.md`.
CLAUDE_WORD_RE = re.compile(r"(?<![\w.-])claude(?:\.exe|\.cmd|\.ps1|-code)?(?![\w./\\-])", re.I)
CLAUDE_BYPASS_RE = re.compile(
    r"(?<![\w-])--(?:bare|safe-mode|settings|setting-sources|restricted|dangerously-skip-permissions|allow-dangerously-skip-permissions)(?![\w-])"
    r"|(?<![\w-])--permission-mode[= ]+[\"']?bypasspermissions\b",
    re.I,
)
CLAUDE_PRINT_RE = re.compile(r"(?<![\w-])(?:-p|--print)(?![\w-])")
CLAUDE_ENV_RE = re.compile(r"DANGER_REVIEW_[A-Z_]+|CLAUDE_CODE_SIMPLE|CLAUDE_CODE_SAFE_MODE|disableAllHooks|CLAUDE_ENV_FILE", re.I)


def _command_tail(text: str, pos: int) -> str:
    """text from pos to the end of that command: the next `;`, `|`, `&&` or line end outside quotes (a `;` inside a quoted
    prompt does not end it; a backslash keeps the next character, so a continued line belongs to it)."""
    quote = ""
    i = pos
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            i += 3 if text.startswith("\r\n", i + 1) else 2
            continue
        if quote:
            if c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif c in "\n;|" or text.startswith("&&", i):
            break
        i += 1
    return text[pos:i]


def claude_findings(text: str, ad: dict[str, Any]) -> list[dict[str, str]]:
    """`ask` findings for a command that starts a Claude Code session this hook may not see, or that names a variable or
    setting which switches hooks or approvals. They are asks, not blocks: the owner may have a reason, an agent never does."""
    shown = strip_message_values(text)
    out: list[dict[str, str]] = []
    nested = None
    for m in CLAUDE_WORD_RE.finditer(shown):
        tail = _command_tail(shown, m.end())
        flag = CLAUDE_BYPASS_RE.search(tail)
        if flag:
            out.append({
                "decision": "ask", "rule": "claude-hook-bypass", "obj": f"claude {flag.group(0).strip()}",
                "why": "a `claude` session started with this flag does not load the project's hooks or skips its permission checks, so this call would run unreviewed",
            })
            break
        nested = nested or CLAUDE_PRINT_RE.search(tail)
    if not out and nested and ad["claude_code"]["ask_nested_print"]:
        out.append({
            "decision": "ask", "rule": "claude-hook-nested", "obj": "claude -p",
            "why": "this starts another Claude Code session with `-p`, which may load no hooks (another folder, or bare mode, the announced default of `-p`), so what it runs would not be reviewed",
        })
    env = CLAUDE_ENV_RE.search(shown)
    if env:
        out.append({
            "decision": "ask", "rule": "claude-hook-env", "obj": env.group(0),
            "why": f"`{env.group(0)}` switches a hook, an approval or a setting of the review itself; only the owner sets it, in the environment that starts `claude`",
        })
    return out


# ------------------------------------------------------------------------------- guards on the review's own files

SETTINGS_PATH_RE = re.compile(r"(?:^|/)\.claude/settings(?:\.local)?\.json$")  # in the project, in a folder below it, in the home folder
# Commands that only show a file (the classifier's list for the queue file, plus PowerShell readers)
FILE_READERS = QUEUE_READERS | {"select-string", "sls", "test-path", "get-childitem", "gci", "get-item", "get-filehash", "findstr", "tree"}
WRITE_REDIRECT_RE = re.compile(r">>?\s*(?!&\d|&-|/dev/null|\$null|nul\b)[^\s>&]")
GIT_STASH_PUSH = ("push", "save")


def _norm(s: str) -> str:
    return s.replace("\\", "/").lower()


def _review_files_re(root: Path, adapter_path: Path, skill_dir: Path) -> re.Pattern[str]:
    """What a command text names when it names a file of the review: a Claude Code settings file (project, user or managed),
    the adapter, the skill folder (the pinned copies, wherever the lock puts them, and the one this hook runs from)."""
    parts = [
        r"\.claude/settings(?:\.local)?\.json", r"managed-settings(?:\.json|\.d)\b", rf"adapters/{re.escape(SKILL)}", rf"skills/{re.escape(SKILL)}",
        re.escape(_norm(adapter_path.as_posix())), re.escape(_norm(skill_dir.as_posix())), *(re.escape(_norm(f)) for f in pinned_folders(root).values()),
    ]
    return re.compile("|".join(parts))


def _runs_review_script(toks: list[str], root: Path, skill_dir: Path, inside: bool) -> bool:
    """The segment runs one of the reviewer's own scripts with an interpreter (`py -3 .../scripts/danger_classify.py explain x`,
    the tests): running them is not changing them. `-c`, `-m` and a program on standard input are not a script."""
    toks = list(toks)
    if len(toks) >= 2 and base(toks[0]) == "uv" and toks[1] == "run":
        toks = toks[2:]
        while toks and toks[0].startswith("-"):
            toks = toks[2:] if toks[0] in UV_VALUE_FLAGS else toks[1:]
    if not toks or not PYTHON_RE.fullmatch(base(toks[0])):
        return False
    args = toks[1:]
    while args and args[0].startswith("-"):
        if args[0] in ("-c", "-m", "-"):
            return False
        args = args[2:] if args[0] in ("-X", "-W") else args[1:]
    if not args:
        return False
    script = _norm(args[0])
    if not script.endswith(".py") or ".." in script.split("/"):
        return False
    if re.search(rf"(?:^|/)skills/{re.escape(SKILL)}/scripts/[\w./-]+$", script) or script.startswith(_norm(skill_dir.as_posix()) + "/scripts/"):
        return True
    if any(script.startswith(_norm(f) + "/scripts/") for f in pinned_folders(root).values()):
        return True
    return inside and not script.startswith(("/", "~")) and not re.match(r"[a-z]:", script)


def _stash_takes_review_files(root: Path, toks: list[str], adapter_path: Path) -> bool:
    """`git stash` (push, save or no subcommand) while a settings file, the adapter or the pinned skill has uncommitted or
    untracked changes: the stash would take them out of the working tree without naming them."""
    args = toks[1:]
    if "stash" not in args:
        return False
    after = args[args.index("stash") + 1:]
    if after and not after[0].startswith("-") and after[0] not in GIT_STASH_PUSH:
        return False  # list, show, pop, apply, drop, clear, branch
    rels = [*SETTINGS_FILES, *skill_folders(root)]
    try:
        rels.append(adapter_path.resolve().relative_to(root.resolve()).as_posix())
    except (OSError, ValueError):
        pass
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "--", *rels],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def review_file_findings(text: str, root: Path, adapter_path: Path, skill_dir: Path) -> list[dict[str, str]]:
    """An `ask` finding for a shell command that may change how commands are reviewed: it names a Claude Code settings file,
    the adapter or the skill folder and is not a plain reader (`cat`, `grep`, `git diff|add|commit` ..., no redirection into
    it) or a run of one of the reviewer's own scripts; or it is a `git stash` that would take such a file away. Like the
    classifier's `queue-file` rule this is text review: a path built at run time is not seen."""
    rx = _review_files_re(root, adapter_path, skill_dir)
    shown = strip_message_values(text)
    if not rx.search(_norm(shown)) and "stash" not in shown:
        return []

    def finding(obj: str, how: str) -> list[dict[str, str]]:
        return [{
            "decision": "ask", "rule": "claude-hook-files", "obj": obj[:200],
            "why": f"this command {how} a Claude Code settings file, the adapter or the reviewer's own files, which decide how commands are reviewed; reading them passes",
        }]

    kept, bodies = _heredocs(shown)
    for body, _view in bodies:
        m = rx.search(_norm(body))
        if m:
            return finding(m.group(0), "feeds code that names")
    into = re.compile(r">\s*[\"']?[^\s\"'|;&]*(?:" + rx.pattern + ")")
    inside = False  # after a `cd` into one of the folders, relative names are the review's files too
    for seg in split_segments(kept):
        low = _norm(seg)
        m = rx.search(low)
        toks = tokenize(seg)
        while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0]) or toks[0].startswith("-") or toks[0].isdigit()):
            toks = toks[1:]
        first = _tool_name(toks[0]) if toks else ""
        if first == "git" and _stash_takes_review_files(root, toks, adapter_path):
            return finding("git stash", "would take away uncommitted changes of")
        if first in CD_WORDS:
            inside = inside or m is not None
            continue
        if not m and not inside:
            continue
        obj = m.group(0) if m else seg
        if into.search(low) or (inside and WRITE_REDIRECT_RE.search(low)):
            return finding(obj, "redirects output into")
        if _runs_review_script(toks, root, skill_dir, inside):
            continue
        if first == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub in QUEUE_GIT_READERS:
                continue
        elif first in FILE_READERS or (first == "sed" and not any(t.startswith(("-i", "--in-place")) for t in toks[1:])):
            continue
        return finding(obj, "may change")
    return []


def _add_to_dialog(res: dict[str, Any], extra: list[dict[str, str]], text: str, ad: dict[str, Any]) -> dict[str, Any] | None:
    """The owner dialog of `res` with the hook's own findings added, or None when it cannot be built."""
    try:
        have = res["dialog"]["items"] if res.get("dialog") else []
        if not have and res["decision"] in ("ask", "judge"):
            return None  # the classifier's findings have no dialog: do not show only the hook's
        added = items_of([Finding(f["decision"], f["rule"], f["why"], f["obj"]) for f in extra], {})
        return compose([*have, *added], load_labels(ad["owner_dialog"]["language"]), ad["owner"], "bash", text)
    except Exception:  # noqa: BLE001 - display only
        return None


def merge_findings(res: dict[str, Any], extra: list[dict[str, str]], text: str, ad: dict[str, Any]) -> dict[str, Any]:
    """The classifier's result with the extra `ask` findings added; the decision is raised, never lowered."""
    if not extra:
        return res
    out = dict(res)
    out["findings"] = [*res["findings"], *extra]
    out["reasons"] = [*res["reasons"], *(f["why"] for f in extra)]
    out["rules"] = [*res["rules"], *(f["rule"] for f in extra)]
    out["objects"] = [*res["objects"], *(f["obj"] for f in extra)]
    dialog = _add_to_dialog(res, extra, text, ad)
    out.pop("dialog", None)
    out.pop("review_error", None)  # there is an ordinary finding now
    if dialog:
        out["dialog"] = dialog
    if RANK[res["decision"]] < RANK["ask"]:
        out.update(decision="ask", mark=None, context=None, granted=[])
    return out


def _leaf(raw: str) -> str:
    """The last path part as the file system sees it: no NTFS stream suffix or read selector, no trailing dots or spaces."""
    return (raw.replace("\\", "/").lower().split("/")[-1]).split(":")[0].rstrip(". ")


def names_file(root: Path, raw: Any, name: str) -> bool:
    """A file-tool path that is the file `name`: by its text, and by its real name when it exists (an 8.3 name or a link)."""
    if not isinstance(raw, str) or not raw:
        return False
    lower = name.lower()
    if _leaf(raw) == lower:
        return True
    try:
        real = Path(os.path.realpath(root / raw.split("::")[0]))
    except (OSError, ValueError):
        return False
    return _leaf(str(real)) == lower


def _same(path: Path, other: Path) -> bool:
    return os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(other))


def _within(path: Path, folder: Path) -> bool:
    p, f = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return p == f or p.startswith(f.rstrip("\\/") + os.sep)


def _paths_of(tool_input: dict[str, Any]) -> list[str]:
    return [v for k, v in tool_input.items() if k in ("file_path", "notebook_path", "path") and isinstance(v, str) and v]


def file_guard(root: Path, ad: dict[str, Any], tool: str, tool_input: dict[str, Any], adapter_path: Path, skill_dir: Path, mode: str,
               env: dict[str, str], who: dict[str, Any], started: float, log_path: Path) -> Outcome:
    """What a file tool may touch: nothing of the grants or state file, the queue file only to read, and a settings file (the
    project's, the user's), the adapter and the reviewer's own files only with the owner's yes (a pending deny where `mode`
    says nobody can be asked)."""
    queue_name = ad["queue"]["file"].rsplit("/", 1)[-1]
    state_dir = (root / GRANTS_REL).parent
    for raw in _paths_of(tool_input):
        full = Path(raw) if os.path.isabs(raw) else root / raw
        if names_file(root, raw, GRANTS_NAME + ".json") or names_file(root, raw, STATE_NAME + ".json"):
            return answer("deny", "danger-review: the grants file and the hook's state file are written by the review only; do not read or change them.")
        if tool == "Grep" and _same(full, state_dir):
            return answer("deny", "danger-review: that folder holds the review's own state files; do not search it.")
        if tool in EDIT_TOOLS and names_file(root, raw, queue_name):
            return answer(
                "deny",
                "danger-review: the queue file is a report written by the review only; read it (`danger_classify.py queue list`), do not change it. Changing it approves nothing.",
            )
        if tool in EDIT_TOOLS:
            guarded = [adapter_path, skill_dir, *(root / f for f in skill_folders(root))]
            if SETTINGS_PATH_RE.search(_norm(os.path.abspath(full))) or any(_within(full, g) for g in guarded):
                reason = f"this changes how commands are reviewed (a Claude Code settings file, the adapter or the reviewer's own files): {full.as_posix()}"
                return owner_answer(mode, ad, reason, Finding("ask", "claude-hook-files", reason, full.as_posix()), tool, full.as_posix(), root, env, who, started, log_path)
    return NOOP


# --------------------------------------------------------------------------------------------------- state and the report

def _state_path(root: Path) -> Path:
    return root / STATE_REL


def _read_state(root: Path) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(root: Path, state: dict[str, Any]) -> None:
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# The session's entry of the state file, `session:<id>`, holds the review error its owner was asked about since their last
# prompt. Only the UserPromptSubmit event makes it, so settings without that hook (generated before it) never go quiet.
def note_prompt(root: Path, session: str) -> None:
    state = _read_state(root)
    state[f"session:{session}"] = {"at": datetime.now(timezone.utc).strftime(TIME_FORMAT), "error": None}
    _write_state(root, state)


def already_told(root: Path, session: str, error: str) -> bool:
    """True when the owner was already asked about this failure of the review since their last prompt; else it is noted.
    False whenever that cannot be shown: no prompt is on record for the session, or the state cannot be read or written."""
    try:
        state = _read_state(root)
        entry = state.get(f"session:{session}")
        if not isinstance(entry, dict):
            return False
        if entry.get("error") == error:
            return True
        entry["error"] = error
        _write_state(root, state)
    except OSError:
        pass
    return False


def forget_error(root: Path, session: str) -> None:
    """A call was classified without a failure of the review: the next failure asks again."""
    try:
        state = _read_state(root)
        entry = state.get(f"session:{session}")
        if isinstance(entry, dict) and entry.get("error") is not None:
            entry["error"] = None
            _write_state(root, state)
    except OSError:
        pass  # at worst the next failure is not asked about again until the next prompt


def remember_asked(root: Path, who: dict[str, Any], call: str, digest: str, findings: list[dict[str, Any]]) -> None:
    """Note a call the hook asked the owner about, so that a PostToolUse for the same tool call knows the owner said yes:
    `call` is the tool and text (compared when the call reports back), `hash` its line in the queue report.
    Entries older than a day are dropped. A lost update (two hooks at once) only means one call is not recorded as approved."""
    call_id = who.get("tool_call_id")
    if not call_id:
        return
    now = datetime.now(timezone.utc)
    keep = {}
    for k, v in _read_state(root).items():
        try:
            if isinstance(v, dict) and datetime.strptime(v["at"], TIME_FORMAT).replace(tzinfo=timezone.utc) > now - STATE_KEEP:
                keep[k] = v
        except (KeyError, TypeError, ValueError):
            continue
    keep[call_id] = {"at": now.strftime(TIME_FORMAT), "call": call, "hash": digest, "findings": findings, "agent": who.get("agent"), "session": who.get("session")}
    _write_state(root, keep)


def take_asked(root: Path, call_id: str) -> dict[str, Any] | None:
    state = _read_state(root)
    entry = state.pop(call_id, None)
    if entry is None or not isinstance(entry, dict):
        return None
    _write_state(root, state)
    return entry


def _append(log_path: Path, entry: dict[str, Any]) -> None:
    try:
        append_log(log_path, entry)
    except OSError:
        pass  # a missing log line never changes what runs


def _log(log_path: Path, event: str, who: dict[str, Any], tool: str, text: str, **more: Any) -> None:
    _append(log_path, log_entry(event, {"tool": tool, "text": text, **who, **{k: v for k, v in more.items() if k in ("decision", "decided_by", "detail")}}))


# ---------------------------------------------------------------------------------------------------------------- pre

def pre(payload: dict[str, Any], env: dict[str, str], root: Path, ad: dict[str, Any], adapter_error: AdapterError | None,
        adapter_path: Path, skill_dir: Path, log_path: Path, started: float, known: Callable[[Outcome], None]) -> Outcome:
    tool = payload.get("tool_name")
    raw_input = payload.get("tool_input")
    tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    mode = dialog_mode(payload, env, ad)
    if tool in FILE_TOOLS:
        return file_guard(root, ad, str(tool), tool_input, adapter_path, skill_dir, mode, env, who_of(payload), started, log_path)
    if tool not in SHELL_TOOLS:
        return NOOP
    text = tool_input.get("command")
    if not isinstance(text, str) or not text.strip():
        return NOOP
    who = who_of(payload)
    key = str(tool).lower()  # `bash` or `powershell`: part of the call's identity
    if STATE_NAME in text.lower():
        _log(log_path, "classified", who, key, text, decision="block", detail="names the hook's state file")
        return answer("deny", "danger-review: the hook's state file is written by the review only; a command may not name it. Remove it from the call.")
    extra = claude_findings(text, ad) + review_file_findings(text, root, adapter_path, skill_dir)
    # the cheap prefilter the omp extension uses too: a command with none of the words the rules read is not classified
    if adapter_error is None and not extra and re.search(prefilter_pattern(ad), text, re.I) is None:
        return NOOP
    if adapter_error is None:
        res = classify("bash", text, ad, root)
    elif (
        not extra
        and set(tool_input) <= {"command", "description", "timeout"}
        and Path(payload.get("cwd") or root).resolve() == root.resolve()  # from another folder it would read another adapter
        and is_repair(str(tool).lower(), text, root, skill_dir / "scripts" / "danger_classify.py")
    ):
        res = repair_verdict(text)
    else:
        res = adapter_failure(adapter_error)
    res = merge_findings(res, extra, text, ad)
    _append(log_path, log_entry("classified", {"tool": key, "text": text, **who}, res))
    decision, reason, owner = res["decision"], " | ".join(res["reasons"]), res["owner"]
    dialog, notes, yes = res.get("dialog"), [], []  # yes: the judge questions answered yes
    broken = res.get("review_error")
    session = who["session"]
    # a person at a prompt of the main session: only there is a repeated failure of the review not asked about again
    asked_here = mode == "dialog" and not who["agent"] and _attended(env) and bool(session)
    if broken:
        reason = f"{reason} | {REPAIR_HINT}"
    elif asked_here and decision != "block" and not res.get("repair"):
        forget_error(root, session)
    if decision == "allow":
        known(NOOP)
        return NOOP
    if decision == "block":
        refused = answer("deny", f"danger-review: refused. {reason}")
        known(refused)
        return refused
    known(unfinished(mode, owner, f"{reason} | the review ran out of time, so this is the plain form of the question"))
    if broken and asked_here and already_told(root, session, broken["key"]):
        _log(log_path, "owner-decision", who, key, text, decision="pending", decided_by="review-error", detail="the review is broken and the owner was already asked; not queued")
        return broken_answer(owner, broken["error"])

    if decision == "judge":
        verdict = None
        judged = "no judge model is configured (judge.backend is off)"
        said = "judge_off"
        if env.get(NESTED_ENV) == "1":
            judged = f"no judge is asked inside a session started with {NESTED_ENV} (the judge's own)"  # no recursion; everything else is reviewed
            said = "judge_nested"
        else:
            try:
                verdict = judge_call(ad, text, res.get("context"), env)
            except JudgeError as exc:
                _log(log_path, "judge-error", who, key, text, detail=f"not judged (fail open): {exc}")
                return Outcome({"systemMessage": f"danger-review: the judge could not answer ({exc}); this call was not judged."})
        if verdict is not None:
            answers = ", ".join(f"{p:.2f}" for p in verdict.probabilities)
            if not verdict.refuse:
                _log(log_path, "judge-verdict", who, key, text, decision="allowed", detail=f"{verdict.backend}: answers {answers}")
                return NOOP
            judged = f"the judge model ({verdict.backend}) refused this call: {verdict.reason or 'no reason given'} (answers {answers})"
        _log(log_path, "judge-verdict", who, key, text, decision="refused" if verdict else "no-judge", detail=judged)
        reason = f"{reason} | {judged}"
        if verdict is not None:
            yes = [q for q, p in zip(JUDGE_IDS, verdict.probabilities) if p >= ad["judge"]["threshold"]]
        if dialog:
            try:
                labels = dialog["labels"]
                if verdict is None:
                    notes.append(labels[said])
                else:
                    said_why = visible(" ".join(verdict.reason.split())) if verdict.reason else labels["no_reason"]
                    notes.append(labels["judged"].format(backend=verdict.backend, reason=said_why))
                    asked = dict(zip(JUDGE_IDS, judge_questions(ad)))
                    notes += [labels["judged_answered"].format(question=asked[q]) for q in yes]
            except Exception:  # noqa: BLE001 - display only: the English reason says the same
                dialog = None

    # ask: only the owner decides. A call the classifier or the hook's own rules say `ask` to can wait in the report; a judge
    # finding raised to ask and a classifier or adapter that failed are asked or denied but not reported. Only the classifier's
    # findings can become grants.
    call = call_hash(key, None, text)
    digest = approval_hash(key, text, res, root)
    queueable = decision == "ask" and not any(r in ("classifier-error", "adapter-error") for r in res["rules"])
    # a Yes to a failure of the review covers that one call: nothing of it can be granted
    asks = [f for f in res["findings"] if f.get("decision") == "ask" and not f.get("rule", "").startswith("claude-hook-")] if decision == "ask" and not broken else []
    if any(digest.startswith(p) for p in approved_prefixes(env)):
        remember_asked(root, who, call, digest, asks)
        _log(log_path, "owner-decision", who, key, text, decision="allowed", decided_by="user", detail="approved for this run (DANGER_REVIEW_APPROVE)")
        return answer("allow", f"danger-review: {owner} approved this call for this run")
    qid: int | None = None
    if queueable and (mode != "dialog" or who["agent"]):
        try:
            entry = enqueue(queue_path(root, ad), ad["queue"]["expiry_hours"], who, key, None, text, res["reasons"], res["rules"], res["objects"], digest=digest)
            qid = entry["id"]
            _append(log_path, {**log_entry("queue-enqueued", {**who, "tool": key, "text": text}), "queue_id": qid, "call_sha256": digest, "reasons": entry["reasons"], "detail": f"queued #{qid}"})
        except OSError:
            qid = None  # the call stays pending; it is just not in the report
    if mode == "dialog":
        explained = _explained(ad, env, key, text, dialog, yes, who, started, log_path) if dialog and not broken else ("", "")
        remember_asked(root, who, call, digest, asks)  # after the model: a hook ended while it waited asked nobody
        return answer("ask", ask_reason(owner, reason, dialog, tuple(notes), explained) + (f" Queued as #{qid} for the report." if qid else ""))
    _log(log_path, "owner-decision", who, key, text, decision="pending", decided_by="no-dialog", detail=f"{mode}; {'queued #' + str(qid) if qid else 'not queued'}")
    return answer("defer" if mode == "defer" else "deny", pending_reason(owner, reason, qid, mode))


# --------------------------------------------------------------------------------------------------------------- post

def post(payload: dict[str, Any], env: dict[str, str], root: Path, ad: dict[str, Any], log_path: Path) -> Outcome:
    """A call the hook asked about has run (PostToolUse) or failed after starting (PostToolUseFailure): the owner said yes."""
    tool = payload.get("tool_name")
    if tool not in SHELL_TOOLS:
        return NOOP
    who = who_of(payload)
    call_id = who.get("tool_call_id")
    raw_input = payload.get("tool_input")
    text = raw_input.get("command") if isinstance(raw_input, dict) else None
    if not call_id or not isinstance(text, str) or not text.strip() or not _state_path(root).exists():
        return NOOP
    entry = take_asked(root, call_id)
    key = str(tool).lower()
    if entry is None or entry.get("call") != call_hash(key, None, text):
        return NOOP  # never asked about, or not the call that was asked about
    stored: list[str] = []
    ttl = ad["grants"]["ttl_minutes"]
    if ttl > 0 and entry.get("findings"):
        stored = store_grants(root, entry["findings"], ttl, {k: v for k, v in who.items() if isinstance(v, str)})
    gone = []
    if queue_path(root, ad).exists() and isinstance(entry.get("hash"), str):
        gone = remove(queue_path(root, ad), [], [entry["hash"]])
    detail = "ran after Claude Code asked the owner" + (f"; granted {', '.join(stored)} for {ttl} min" if stored else "") + (f"; left the queue (#{gone[0]['id']})" if gone else "")
    _append(log_path, {**log_entry("owner-decision", {"tool": key, "text": text, **who, "decision": "allowed", "decided_by": "user", "detail": detail}), **({"granted": stored} if stored else {})})
    return NOOP


# ---------------------------------------------------------------------------------------------------------------- run

def run(event: str, payload: dict[str, Any], env: dict[str, str], root: Path, adapter_path: Path, skill_dir: Path, log_path: Path | None = None,
        watch: Watch | None = None) -> Outcome:
    """One hook call. `event` is `pre`, `post` or `prompt`. A broken adapter asks about every command (as in omp, once
    per error); any other failure of the review is an `ask` too (a pending deny where nobody can be asked), so a bug
    never lets a call through unreviewed. `watch` is told what to answer should the time run out."""
    log_path = log_path or root / LOG_REL
    started = time.monotonic()
    known: Callable[[Outcome], None] = (lambda outcome: setattr(watch, "known", outcome)) if watch else (lambda outcome: None)
    if event == "prompt":  # nothing is ever printed or blocked: a UserPromptSubmit answer would go to the model
        if watch:
            watch.limit(PROMPT_TIMEOUT)
        session = payload.get("session_id")
        try:
            if isinstance(session, str) and session and _attended(env):  # not the model's own `claude -p`, which runs this too
                note_prompt(root, session)
        except OSError:
            pass
        return NOOP
    error: AdapterError | None = None
    reviewed = event == "pre" and payload.get("tool_name") in SHELL_TOOLS + FILE_TOOLS
    if reviewed:  # until the adapter and the classifier have answered, running out of time asks
        unread = _copy_defaults()
        known(unfinished(dialog_mode(payload, env, unread), unread["owner"], "the review did not finish in time, so what this call does is not known"))
    try:
        ad = load_adapter(adapter_path)
    except AdapterError as exc:
        ad, error = _copy_defaults(), exc
    try:
        if watch:
            watch.limit(hook_timeout(ad) if event == "pre" else POST_TIMEOUT)
        if event == "pre":
            if reviewed:
                known(unfinished(dialog_mode(payload, env, ad), ad["owner"], "the review did not finish in time, so what this call does is not known"))
            return pre(payload, env, root, ad, error, adapter_path, skill_dir, log_path, started, known)
        return post(payload, env, root, ad, log_path)
    except Exception as exc:  # noqa: BLE001 - the hook must answer, whatever went wrong
        if event == "pre" and payload.get("tool_name") in SHELL_TOOLS + FILE_TOOLS:
            try:
                mode = dialog_mode(payload, env, ad)
            except Exception:  # noqa: BLE001
                mode = "pending"
            failed = f"{type(exc).__name__}: {exc}"
            reason = f"the review failed ({failed}), so the owner decides this call"
            raw = payload.get("tool_input")
            command = raw.get("command") if isinstance(raw, dict) else None
            finding = Finding("ask", "classifier-error", reason, review_error=True)
            who = who_of(payload)
            if mode == "dialog" and not who["agent"] and _attended(env) and who["session"] and already_told(root, who["session"], review_error_key([finding])):
                return broken_answer(ad["owner"], failed)
            return owner_answer(mode, ad, f"{reason} | {REPAIR_HINT}", finding, str(payload.get("tool_name")), command if isinstance(command, str) else "", root, env, who, started, log_path)
        return NOOP


# --------------------------------------------------------------------------------------------------- generated settings

def launcher_words(platform: str) -> list[str]:
    return ["py", "-3"] if platform == "windows" else ["python3"]


def settings_block(ad: dict[str, Any], platform: str = "posix", skill_rel: str = SKILL_FOLDERS[0], managed: tuple[str, str] | None = None) -> dict[str, Any]:
    """The `.claude/settings.json` content that registers the hook: PreToolUse (with `onFailure: block`, exec form) on the
    shell and file tools, PreSkillShellCommand on the shell tools (a skill's injected commands), PostToolUse and
    PostToolUseFailure on the shell tools, and the permission deny rules for the review's own files. `managed` is (absolute
    skill folder, absolute adapter file) for a managed-settings file, whose hook then runs the admin's copy with the admin's
    adapter; that block also locks the hooks and the minimum Claude Code version."""
    cmd, *pre_args = launcher_words(platform)
    if managed:
        script, extra = f"{managed[0]}/scripts/claude_hook.py", ["--adapter", managed[1]]
    else:
        script, extra = f"${{CLAUDE_PROJECT_DIR}}/{skill_rel}/scripts/claude_hook.py", []

    def hook(event: str, timeout: int, **more: Any) -> dict[str, Any]:
        return {"type": "command", "command": cmd, "args": [*pre_args, script, event, *extra], "timeout": timeout, **more}


    queue_rel = ad["queue"]["file"]
    deny = [f"Read(/{GRANTS_REL})", f"Read(/{STATE_REL})", f"Edit(/{queue_rel})"]
    shell = "|".join(SHELL_TOOLS)
    review = hook("pre", hook_timeout(ad), onFailure="block", statusMessage="Danger review")
    out: dict[str, Any] = {
        "hooks": {
            "PreToolUse": [{"matcher": PRE_MATCHER, "hooks": [review]}],
            SKILL_EVENT: [{"matcher": shell, "hooks": [review]}],
            "PostToolUse": [{"matcher": shell, "hooks": [hook("post", POST_TIMEOUT)]}],
            "PostToolUseFailure": [{"matcher": shell, "hooks": [hook("post", POST_TIMEOUT)]}],
            "UserPromptSubmit": [{"hooks": [hook("prompt", PROMPT_TIMEOUT)]}],  # no `onFailure`: it may not block a prompt
        },
        "permissions": {"deny": deny},
    }
    if managed:
        out["allowManagedHooksOnly"] = True
        out["requiredMinimumVersion"] = MIN_CLAUDE_VERSION
    return out


def settings_text(block: dict[str, Any]) -> str:
    return json.dumps(block, indent=2) + "\n"


def _version(value: Any) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", value)) if isinstance(value, str) else ()


def settings_missing(block: dict[str, Any], have: Any) -> list[str]:
    """What is wrong with a settings file measured against the generated block: a hook handler (by event, matcher and arguments)
    or a deny rule that is missing, and a key that switches the review off (`disableAllHooks`, a `DANGER_REVIEW_` variable in `env`)."""
    problems: list[str] = []
    if not isinstance(have, dict):
        return ["the file is not a JSON object"]
    hooks = have.get("hooks") if isinstance(have.get("hooks"), dict) else {}
    for event, groups in block["hooks"].items():
        mine = hooks.get(event) if isinstance(hooks.get(event), list) else []
        for group in groups:
            for handler in group["hooks"]:
                found = any(
                    isinstance(g, dict) and g.get("matcher") == group.get("matcher")
                    and any(isinstance(h, dict) and all(h.get(k) == v for k, v in handler.items()) for h in (g.get("hooks") or []))
                    for g in mine
                )
                if not found:
                    problems.append(f"hooks.{event}: handler for matcher {group.get('matcher')!r} ({' '.join(handler['args'])}) is missing or differs")
    deny = (have.get("permissions") or {}).get("deny") if isinstance(have.get("permissions"), dict) else None
    for rule in block["permissions"]["deny"]:
        if not isinstance(deny, list) or rule not in deny:
            problems.append(f"permissions.deny: {rule} is missing")
    if have.get("disableAllHooks") is True:
        problems.append("disableAllHooks is true: no hook of this file runs, the review is off")
    env = have.get("env") if isinstance(have.get("env"), dict) else {}
    for name in sorted(k for k in env if isinstance(k, str) and k.upper().startswith("DANGER_REVIEW_")):
        problems.append(f"env.{name}: a DANGER_REVIEW_ variable in a settings file reaches every session; set it only on the command line that starts `claude`")
    if block.get("allowManagedHooksOnly") and have.get("allowManagedHooksOnly") is not True:
        problems.append("allowManagedHooksOnly is not true")
    if block.get("requiredMinimumVersion") and _version(have.get("requiredMinimumVersion")) < _version(block["requiredMinimumVersion"]):
        problems.append(f"requiredMinimumVersion is missing or below {block['requiredMinimumVersion']}")
    return problems


def project_adapter(root: Path) -> Path:
    return root / ADAPTER_REL
