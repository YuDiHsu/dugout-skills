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

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import explain
from .adapter import AdapterError, _copy_defaults, load_adapter
from .classify import adapter_failure, classify, is_repair, owner_dialog, repair_verdict, review_error_key, strip_message_values
from .claude_judge import NESTED_ENV, explain_call, judge_call
from .core import Finding, GRANTS_REL, LOG_REL
from .grants import GRANTS_NAME, TIME_FORMAT
from .hcsend import without_agent_messages
from .harness import (
    HEADLESS_ENV, NOOP, POST_TIMEOUT, PROMPT_TIMEOUT, REPAIR_HINT, SKILL_FOLDERS, Outcome, Watch, already_told, answer,
    append_quietly, approval_hash, broken_answer, command_tail, explain_fields, forget_error, judge_step, launcher_words, log_call,
    merge_findings, names_file, norm, note_prompt, pending_reason, pinned_folders, queue_call, read_state,
    record_yes, review_files, skill_file_patterns, skill_folders, who_of, within, write_state,
)
from .judge import prefilter_pattern
from .log import log_entry
from .queue import call_hash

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
CLAUDE_HARNESS = "claude"
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")
# The oldest Claude Code the generated settings work on: `onFailure` needs 2.1.295, a Bash matcher sees Monitor commands from
# 2.1.314, and PreSkillShellCommand (an older version warns about the unknown event at every start) needs 2.1.332.
MIN_CLAUDE_VERSION = "2.1.332"


def claude_skill_folder(root: Path) -> str:
    """The folder of the copy Claude Code loads: the lock's destination for the `claude` harness, else the usual one."""
    return pinned_folders(root).get(CLAUDE_HARNESS, SKILL_FOLDERS[0])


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
        wanted, fields = explain_fields(explain_call, ad, env, tool, text, dialog, questions, who, lambda now: explain_seconds(ad, now - started), log_path)
        return explain.parts(fields, dialog["labels"]) if wanted else ("", "")
    except Exception:  # noqa: BLE001 - see the docstring
        return "", ""


def owner_answer(mode: str, ad: dict[str, Any], reason: str, finding: Finding, tool: str, text: str, root: Path,
                 env: dict[str, str], who: dict[str, Any], started: float, log_path: Path) -> Outcome:
    """`ask` where the owner can be asked, a pending `deny` where not: for the hook's own asks that are never queued or deferred
    (a file tool, a review that failed). `finding` is what the owner's prompt is made of."""
    if mode != "dialog":
        return answer("deny", pending_reason(ad["owner"], reason, None, "pending"))
    dialog = owner_dialog([finding], tool, text, ad, root, broken=finding.review_error)
    explained = _explained(ad, env, tool, text, dialog, [], who, started, log_path) if dialog and not finding.review_error else ("", "")
    return answer("ask", ask_reason(ad["owner"], reason, dialog, explained=explained))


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


def claude_findings(text: str, ad: dict[str, Any], starter: str = "claude") -> list[dict[str, str]]:
    """`ask` findings for a command that starts a Claude Code session this hook may not see, or that names a variable or
    setting which switches hooks or approvals. They are asks, not blocks: the owner may have a reason, an agent never does.
    `starter` is the command of the harness whose hook asks."""
    shown = strip_message_values(text)
    out: list[dict[str, str]] = []
    nested = None
    for m in CLAUDE_WORD_RE.finditer(shown):
        tail = command_tail(shown, m.end())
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
            "why": f"`{env.group(0)}` switches a hook, an approval or a setting of the review itself; only the owner sets it, in the environment that starts `{starter}`",
        })
    return out


# ------------------------------------------------------------------------------- guards on the review's own files

SETTINGS_PATH_RE = re.compile(r"(?:^|/)\.claude/settings(?:\.local)?\.json$")  # in the project, in a folder below it, in the home folder


def _review_files_re(root: Path, adapter_path: Path, skill_dir: Path) -> re.Pattern[str]:
    """What a command text names when it names a file of the review: a Claude Code settings file (project, user or managed),
    the adapter or the skill folder."""
    return re.compile("|".join([r"\.claude/settings(?:\.local)?\.json", r"managed-settings(?:\.json|\.d)\b", *skill_file_patterns(root, adapter_path, skill_dir)]))


def review_file_findings(text: str, root: Path, adapter_path: Path, skill_dir: Path) -> list[dict[str, str]]:
    """The `claude-hook-files` ask: a shell command that may change a settings file, the adapter or the reviewer's own files."""
    return review_files(text, root, skill_dir, adapter_path, _review_files_re(root, adapter_path, skill_dir), [*SETTINGS_FILES, *skill_folders(root)],
                        "claude-hook-files", "a Claude Code settings file, the adapter or the reviewer's own files")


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
        if tool == "Grep" and os.path.normcase(os.path.abspath(full)) == os.path.normcase(os.path.abspath(state_dir)):
            return answer("deny", "danger-review: that folder holds the review's own state files; do not search it.")
        if tool in EDIT_TOOLS and names_file(root, raw, queue_name):
            return answer(
                "deny",
                "danger-review: the queue file is a report written by the review only; read it (`danger_classify.py queue list`), do not change it. Changing it approves nothing.",
            )
        if tool in EDIT_TOOLS:
            guarded = [adapter_path, skill_dir, *(root / f for f in skill_folders(root))]
            if SETTINGS_PATH_RE.search(norm(os.path.abspath(full))) or any(within(full, g) for g in guarded):
                reason = f"this changes how commands are reviewed (a Claude Code settings file, the adapter or the reviewer's own files): {full.as_posix()}"
                return owner_answer(mode, ad, reason, Finding("ask", "claude-hook-files", reason, full.as_posix()), tool, full.as_posix(), root, env, who, started, log_path)
    return NOOP


# --------------------------------------------------------------------------------------------------- state and the report

def _state_path(root: Path) -> Path:
    return root / STATE_REL


def remember_asked(root: Path, who: dict[str, Any], call: str, digest: str, findings: list[dict[str, Any]]) -> None:
    """Note a call the hook asked the owner about, so that a PostToolUse for the same tool call knows the owner said yes:
    `call` is the tool and text (compared when the call reports back), `hash` its line in the queue report.
    Entries older than a day are dropped. A lost update (two hooks at once) only means one call is not recorded as approved."""
    call_id = who.get("tool_call_id")
    if not call_id:
        return
    now = datetime.now(timezone.utc)
    keep = {}
    for k, v in read_state(_state_path(root)).items():
        try:
            if isinstance(v, dict) and datetime.strptime(v["at"], TIME_FORMAT).replace(tzinfo=timezone.utc) > now - STATE_KEEP:
                keep[k] = v
        except (KeyError, TypeError, ValueError):
            continue
    keep[call_id] = {"at": now.strftime(TIME_FORMAT), "call": call, "hash": digest, "findings": findings, "agent": who.get("agent"), "session": who.get("session")}
    write_state(_state_path(root), keep)


def take_asked(root: Path, call_id: str) -> dict[str, Any] | None:
    state = read_state(_state_path(root))
    entry = state.pop(call_id, None)
    if entry is None or not isinstance(entry, dict):
        return None
    write_state(_state_path(root), state)
    return entry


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
        log_call(log_path, "classified", who, key, text, decision="block", detail="names the hook's state file")
        return answer("deny", "danger-review: the hook's state file is written by the review only; a command may not name it. Remove it from the call.")

    def own(source: str) -> list[dict[str, str]]:
        return claude_findings(source, ad) + review_file_findings(source, root, adapter_path, skill_dir)

    extra = own(text)
    if extra:
        data = without_agent_messages(text, root)
        extra = own(data) if data != text else extra
    # the cheap prefilter the omp extension uses too: a command with none of the words the rules read is not classified
    if adapter_error is None and not extra and re.search(prefilter_pattern(ad), text, re.I) is None:
        return NOOP
    if adapter_error is None:
        res = classify("bash", text, ad, root, strict_judge=True, other_shell=tool != "Bash")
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
    append_quietly(log_path, log_entry("classified", {"tool": key, "text": text, **who}, res))
    decision, reason, owner = res["decision"], " | ".join(res["reasons"]), res["owner"]
    dialog, notes, yes = res.get("dialog"), [], []  # yes: the judge questions answered yes
    broken = res.get("review_error")
    session = who["session"]
    # a person at a prompt of the main session: only there is a repeated failure of the review not asked about again
    asked_here = mode == "dialog" and not who["agent"] and _attended(env) and bool(session)
    if broken:
        reason = f"{reason} | {REPAIR_HINT}"
    elif asked_here and decision != "block" and not res.get("repair"):
        forget_error(_state_path(root), session)
    if decision == "allow":
        known(NOOP)
        return NOOP
    if decision == "block":
        refused = answer("deny", f"danger-review: refused. {reason}")
        known(refused)
        return refused
    known(unfinished(mode, owner, f"{reason} | the review ran out of time, so this is the plain form of the question"))
    if broken and asked_here and already_told(_state_path(root), session, broken["key"]):
        log_call(log_path, "owner-decision", who, key, text, decision="pending", decided_by="review-error", detail="the review is broken and the owner was already asked; not queued")
        return broken_answer(owner, broken["error"])

    if decision == "judge":
        judged = judge_step(judge_call, ad, res, text, env, key, who, log_path)
        if judged.outcome is not None:
            return judged.outcome
        reason = f"{reason} | {judged.said}"
        dialog, notes, yes = judged.dialog, list(judged.notes), list(judged.yes)
        if res.get("strict"):
            decision = "ask"  # the owner's question it was before the judge: queued and granted as one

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
        log_call(log_path, "owner-decision", who, key, text, decision="allowed", decided_by="user", detail="approved for this run (DANGER_REVIEW_APPROVE)")
        return answer("allow", f"danger-review: {owner} approved this call for this run")
    qid = queue_call(root, ad, who, key, text, res, digest, log_path) if queueable and (mode != "dialog" or who["agent"]) else None
    if mode == "dialog":
        explained = _explained(ad, env, key, text, dialog, yes, who, started, log_path) if dialog and not broken else ("", "")
        remember_asked(root, who, call, digest, asks)  # after the model: a hook ended while it waited asked nobody
        return answer("ask", ask_reason(owner, reason, dialog, tuple(notes), explained) + (f" Queued as #{qid} for the report." if qid else ""))
    log_call(log_path, "owner-decision", who, key, text, decision="pending", decided_by="no-dialog", detail=f"{mode}; {'queued #' + str(qid) if qid else 'not queued'}")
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
    record_yes(root, ad, who, key, text, entry.get("findings") or [], entry.get("hash"), "ran after Claude Code asked the owner", log_path)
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
                note_prompt(_state_path(root), session)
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
            if mode == "dialog" and not who["agent"] and _attended(env) and who["session"] and already_told(_state_path(root), who["session"], review_error_key([finding])):
                return broken_answer(ad["owner"], failed)
            return owner_answer(mode, ad, f"{reason} | {REPAIR_HINT}", finding, str(payload.get("tool_name")), command if isinstance(command, str) else "", root, env, who, started, log_path)
        return NOOP


# --------------------------------------------------------------------------------------------------- generated settings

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
    hooks = have.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    for event, groups in block["hooks"].items():
        mine = hooks.get(event)
        if not isinstance(mine, list):
            mine = []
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
    env = have.get("env")
    if not isinstance(env, dict):
        env = {}
    for name in sorted(k for k in env if isinstance(k, str) and k.upper().startswith("DANGER_REVIEW_")):
        problems.append(f"env.{name}: a DANGER_REVIEW_ variable in a settings file reaches every session; set it only on the command line that starts `claude`")
    if block.get("allowManagedHooksOnly") and have.get("allowManagedHooksOnly") is not True:
        problems.append("allowManagedHooksOnly is not true")
    if block.get("requiredMinimumVersion") and _version(have.get("requiredMinimumVersion")) < _version(block["requiredMinimumVersion"]):
        problems.append(f"requiredMinimumVersion is missing or below {block['requiredMinimumVersion']}")
    return problems
