"""The Claude Code hook: maps the classifier's verdict to a PreToolUse answer, and records what the owner approved.

Part of the reviewer; `claude_hook.py` is the entry point Claude Code starts, `danger_classify.py claude-settings`
prints the settings that register it. What it does, in short (references/claude-code.md has the details):

  PreToolUse on Bash and PowerShell  classify the command in this process.
    allow  no answer (exit 0, no decision): Claude Code's own permission settings decide; the hook only makes things stricter.
    block  `deny`, the reason names the supported alternative.
    judge  the judge backend of the adapter answers; a refusal becomes `ask`; an error leaves the call unjudged (fail open).
    ask    `ask`: Claude Code's own owner prompt (an allow rule cannot skip it, the agent cannot answer it). Where no prompt
           can be shown (`dontAsk` mode, `bypassPermissions` mode unless the adapter says `ask_in_bypass`, a run that sets
           DANGER_REVIEW_HEADLESS) the call is denied as pending (`deny` with the pending text and a line in the queue
           report) or, with DANGER_REVIEW_HEADLESS=defer in `claude -p`, deferred (`defer`, resumed with `--resume`).
  PreToolUse on file tools  deny the grants file and the state file, deny writes to the queue file, ask before a file tool
    changes the settings, the adapter or the reviewer's own files.
  PostToolUse and PostToolUseFailure  a call the hook asked about that ran was approved by the owner: log it, store the
    grant (adapter `grants.ttl_minutes`), drop its line from the queue report.

Nothing here lowers a decision of Claude Code itself: deny and ask rules and the modes still apply to what the hook lets through."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple

from .adapter import AdapterError, _copy_defaults, load_adapter
from .classify import adapter_failure, classify, strip_message_values
from .claude_judge import JudgeError, judge_call
from .core import ADAPTER_REL, GRANTS_REL, LOG_REL, RANK, SKILL
from .grants import GRANTS_NAME, TIME_FORMAT, store_grants
from .judge import prefilter_pattern
from .log import append_log, log_entry
from .queue import call_hash, enqueue, queue_path, remove

NESTED_ENV = "DANGER_REVIEW_NESTED"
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
SKILL_FOLDERS = (f".claude/skills/{SKILL}", f".agents/skills/{SKILL}")
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")


class Outcome(NamedTuple):
    """What the hook prints: a JSON object (or None for no output) and the exit code (0, or 2 with `stderr` as the reason)."""
    output: dict[str, Any] | None = None
    code: int = 0
    stderr: str = ""


NOOP = Outcome()


# ---------------------------------------------------------------------------------------------------------------- output

def answer(decision: str, reason: str, system: str | None = None) -> Outcome:
    out: dict[str, Any] = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}
    if system:
        out["systemMessage"] = system
    return Outcome(out)


def ask_reason(owner: str, reason: str) -> str:
    """The owner's prompt text; Claude reads it when the prompt is not answered or the call is denied in a `-p` run."""
    return (
        f"danger-review: needs {owner}: {reason}. If this call is not approved it is pending, not refused: do not route around it "
        "with another command or a changed call; continue independent work, and when none is left, end the turn and list this "
        "call as waiting for approval, with the steps that wait behind it."
    )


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


# --------------------------------------------------------------------------------------------------------- environment

def approved_prefixes(env: dict[str, str]) -> list[str]:
    """Call hashes (or prefixes of at least 12 hex digits) the owner approved for this run, from DANGER_REVIEW_APPROVE.
    The variable belongs to the process that starts `claude`; a command the agent runs cannot change it."""
    return [t for t in re.split(r"[\s,;]+", env.get(APPROVE_ENV, "").lower()) if len(t) >= 12 and re.fullmatch(r"[0-9a-f]+", t)]


def dialog_mode(payload: dict[str, Any], env: dict[str, str], ad: dict[str, Any]) -> str:
    """`dialog` when Claude Code can show the owner a prompt, `pending` when it cannot (the call is denied as pending),
    `defer` when the run asked for deferral (`claude -p`)."""
    headless = env.get(HEADLESS_ENV, "").strip().lower()
    if headless == "defer":
        return "defer"
    if headless:
        return "pending"
    mode = payload.get("permission_mode")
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


# ------------------------------------------------------------------------------------------ guards on `claude` and files

CLAUDE_WORD_RE = re.compile(r"(?<![\w./\\-])claude(?:\.exe|\.cmd|-code)?(?![\w-])", re.I)
CLAUDE_BYPASS_RE = re.compile(
    r"(?<![\w-])--(?:bare|safe-mode|settings|setting-sources|restricted|dangerously-skip-permissions|allow-dangerously-skip-permissions)(?![\w-])"
    r"|(?<![\w-])--permission-mode[= ]+[\"']?bypasspermissions\b",
    re.I,
)
CLAUDE_ENV_RE = re.compile(r"DANGER_REVIEW_[A-Z_]+|CLAUDE_CODE_SIMPLE|CLAUDE_CODE_SAFE_MODE|disableAllHooks|CLAUDE_ENV_FILE", re.I)
BOUNDARY_RE = re.compile(r"[\n;|]|&&")


def claude_findings(text: str) -> list[dict[str, str]]:
    """`ask` findings for a command that starts a Claude Code session without this hook, or that names a variable or setting
    which switches hooks or approvals. They are asks, not blocks: the owner may have a reason, an agent never does."""
    shown = strip_message_values(text)
    out: list[dict[str, str]] = []
    for m in CLAUDE_WORD_RE.finditer(shown):
        tail = BOUNDARY_RE.split(shown[m.end():m.end() + 600], 1)[0]
        flag = CLAUDE_BYPASS_RE.search(tail)
        if flag:
            out.append({
                "decision": "ask", "rule": "claude-hook-bypass", "obj": f"claude {flag.group(0).strip()}",
                "why": "a `claude` session started with this flag does not load the project's hooks or skips its permission checks, so this call would run unreviewed",
            })
            break
    env = CLAUDE_ENV_RE.search(shown)
    if env:
        out.append({
            "decision": "ask", "rule": "claude-hook-env", "obj": env.group(0),
            "why": f"`{env.group(0)}` switches a hook, an approval or a setting of the review itself; only the owner sets it, in the environment that starts `claude`",
        })
    return out


def merge_findings(res: dict[str, Any], extra: list[dict[str, str]]) -> dict[str, Any]:
    """The classifier's result with the extra `ask` findings added; the decision is raised, never lowered."""
    if not extra:
        return res
    out = dict(res)
    out["findings"] = [*res["findings"], *extra]
    out["reasons"] = [*res["reasons"], *(f["why"] for f in extra)]
    out["rules"] = [*res["rules"], *(f["rule"] for f in extra)]
    out["objects"] = [*res["objects"], *(f["obj"] for f in extra)]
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


def file_guard(root: Path, ad: dict[str, Any], tool: str, tool_input: dict[str, Any], adapter_path: Path, skill_dir: Path) -> Outcome:
    """What a file tool may touch: nothing of the grants or state file, the queue file only to read, and the settings, the adapter
    and the reviewer's own files only with the owner's yes."""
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
            guarded = [root / f for f in SETTINGS_FILES] + [adapter_path, skill_dir, *(root / f for f in SKILL_FOLDERS)]
            if any(_within(full, g) for g in guarded):
                return answer(
                    "ask",
                    f"danger-review: needs {ad['owner']}: this changes how commands are reviewed (a Claude Code settings file, the adapter or the reviewer's own files): {full.as_posix()}",
                )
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


def remember_asked(root: Path, who: dict[str, Any], digest: str, findings: list[dict[str, Any]]) -> None:
    """Note a call the hook asked the owner about, so that a PostToolUse for the same tool call knows the owner said yes.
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
    keep[call_id] = {"at": now.strftime(TIME_FORMAT), "hash": digest, "findings": findings, "agent": who.get("agent"), "session": who.get("session")}
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(keep, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def take_asked(root: Path, call_id: str) -> dict[str, Any] | None:
    state = _read_state(root)
    entry = state.pop(call_id, None)
    if entry is None or not isinstance(entry, dict):
        return None
    path = _state_path(root)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return entry


def _append(log_path: Path, entry: dict[str, Any]) -> None:
    try:
        append_log(log_path, entry)
    except OSError:
        pass  # a missing log line never changes what runs


def _log(log_path: Path, event: str, who: dict[str, Any], text: str, **more: Any) -> None:
    _append(log_path, log_entry(event, {"tool": "bash", "text": text, **who, **{k: v for k, v in more.items() if k in ("decision", "decided_by", "detail")}}))


# ---------------------------------------------------------------------------------------------------------------- pre

def review_text(text: str, ad: dict[str, Any], root: Path, adapter_error: AdapterError | None) -> tuple[dict[str, Any], list[dict[str, str]]]:
    extra = claude_findings(text)
    res = adapter_failure(adapter_error) if adapter_error else classify("bash", text, ad, root)
    return merge_findings(res, extra), extra


def should_review(text: str, ad: dict[str, Any], adapter_error: AdapterError | None) -> bool:
    """The cheap prefilter the omp extension uses too: a command with none of the words the rules read is not classified."""
    if adapter_error is not None or claude_findings(text) or STATE_NAME in text.lower():
        return True
    return re.search(prefilter_pattern(ad), text, re.I) is not None


def pre(payload: dict[str, Any], env: dict[str, str], root: Path, ad: dict[str, Any], adapter_error: AdapterError | None,
        adapter_path: Path, skill_dir: Path, log_path: Path) -> Outcome:
    tool = payload.get("tool_name")
    raw_input = payload.get("tool_input")
    tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    if tool in FILE_TOOLS:
        return file_guard(root, ad, str(tool), tool_input, adapter_path, skill_dir)
    if tool not in SHELL_TOOLS:
        return NOOP
    text = tool_input.get("command")
    if not isinstance(text, str) or not text.strip():
        return NOOP
    who = who_of(payload)
    if STATE_NAME in text.lower():
        _log(log_path, "classified", who, text, decision="block", detail="names the hook's state file")
        return answer("deny", "danger-review: the hook's state file is written by the review only; a command may not name it. Remove it from the call.")
    if not should_review(text, ad, adapter_error):
        return NOOP
    res, extra = review_text(text, ad, root, adapter_error)
    _append(log_path, log_entry("classified", {"tool": "bash", "text": text, **who}, res))
    decision, reason, owner = res["decision"], " | ".join(res["reasons"]), res["owner"]
    if decision == "allow":
        return NOOP
    if decision == "block":
        return answer("deny", f"danger-review: refused. {reason}")

    judged = ""
    if decision == "judge":
        try:
            verdict = judge_call(ad, text, res.get("context"), env)
        except JudgeError as exc:
            _log(log_path, "judge-error", who, text, detail=f"not judged (fail open): {exc}")
            return Outcome({"systemMessage": f"danger-review: the judge could not answer ({exc}); this call was not judged."})
        if verdict is None:
            judged = "no judge model is configured (judge.backend is off)"
        elif verdict.refuse:
            judged = f"the judge model ({verdict.backend}) refused this call: {verdict.reason or 'no reason given'} (answers {', '.join(f'{p:.2f}' for p in verdict.probabilities)})"
        else:
            _log(log_path, "judge-verdict", who, text, decision="allowed", detail=f"{verdict.backend}: answers {', '.join(f'{p:.2f}' for p in verdict.probabilities)}")
            return NOOP
        _log(log_path, "judge-verdict", who, text, decision="refused" if verdict else "no-judge", detail=judged)
        reason = f"{reason} | {judged}"

    # ask: only the owner decides. The call the classifier itself says `ask` to can wait in the report; a judge finding
    # raised to ask, a classifier that failed and the hook's own findings are asked or denied but not reported.
    digest = call_hash("bash", None, text)
    queueable = decision == "ask" and not any(r in ("classifier-error", "adapter-error") for r in res["rules"])
    asks = [f for f in res["findings"] if f.get("decision") == "ask" and not f.get("rule", "").startswith("claude-hook-")] if decision == "ask" else []
    if any(digest.startswith(p) for p in approved_prefixes(env)):
        remember_asked(root, who, digest, asks)
        _log(log_path, "owner-decision", who, text, decision="allowed", decided_by="user", detail="approved for this run (DANGER_REVIEW_APPROVE)")
        return answer("allow", f"danger-review: {owner} approved this call for this run")
    mode = dialog_mode(payload, env, ad)
    qid: int | None = None
    if queueable and (mode != "dialog" or who["agent"]):
        try:
            entry = enqueue(queue_path(root, ad), ad["queue"]["expiry_hours"], who, "bash", None, text, res["reasons"], res["rules"], res["objects"])
            qid = entry["id"]
            _append(log_path, {**log_entry("queue-enqueued", {**who, "tool": "bash", "text": text}), "queue_id": qid, "call_sha256": digest, "reasons": entry["reasons"], "detail": f"queued #{qid}"})
        except OSError:
            qid = None  # the call stays pending; it is just not in the report
    if mode == "dialog":
        remember_asked(root, who, digest, asks)
        return answer("ask", ask_reason(owner, reason) + (f" Queued as #{qid} for the report." if qid else ""))
    _log(log_path, "owner-decision", who, text, decision="pending", decided_by="no-dialog", detail=f"{mode}; {'queued #' + str(qid) if qid else 'not queued'}")
    return answer("defer" if mode == "defer" else "deny", pending_reason(owner, reason, qid, mode))


# --------------------------------------------------------------------------------------------------------------- post

def post(payload: dict[str, Any], env: dict[str, str], root: Path, ad: dict[str, Any], log_path: Path) -> Outcome:
    """A call the hook asked about has run (PostToolUse) or failed after starting (PostToolUseFailure): the owner said yes."""
    if payload.get("tool_name") not in SHELL_TOOLS:
        return NOOP
    who = who_of(payload)
    call_id = who.get("tool_call_id")
    raw_input = payload.get("tool_input")
    text = raw_input.get("command") if isinstance(raw_input, dict) else None
    if not call_id or not isinstance(text, str) or not text.strip() or not _state_path(root).exists():
        return NOOP
    entry = take_asked(root, call_id)
    if entry is None:
        return NOOP
    digest = call_hash("bash", None, text)
    if entry.get("hash") != digest:
        return NOOP  # not the call that was asked about
    stored: list[str] = []
    ttl = ad["grants"]["ttl_minutes"]
    if ttl > 0 and entry.get("findings"):
        stored = store_grants(root, entry["findings"], ttl, {k: v for k, v in who.items() if isinstance(v, str)})
    gone = []
    if queue_path(root, ad).exists():
        gone = remove(queue_path(root, ad), [], [digest])
    detail = "ran after Claude Code asked the owner" + (f"; granted {', '.join(stored)} for {ttl} min" if stored else "") + (f"; left the queue (#{gone[0]['id']})" if gone else "")
    _append(log_path, {**log_entry("owner-decision", {"tool": "bash", "text": text, **who, "decision": "allowed", "decided_by": "user", "detail": detail}), **({"granted": stored} if stored else {})})
    return NOOP


# ---------------------------------------------------------------------------------------------------------------- run

def run(event: str, payload: dict[str, Any], env: dict[str, str], root: Path, adapter_path: Path, skill_dir: Path, log_path: Path | None = None) -> Outcome:
    """One hook call. `event` is `pre` or `post`. A broken adapter asks about every command (as in omp); any other failure of
    the review is an `ask` too, so a bug never lets a call through unreviewed."""
    log_path = log_path or root / LOG_REL
    error: AdapterError | None = None
    try:
        ad = load_adapter(adapter_path)
    except AdapterError as exc:
        ad, error = _copy_defaults(), exc
    try:
        if event == "pre":
            return pre(payload, env, root, ad, error, adapter_path, skill_dir, log_path)
        return post(payload, env, root, ad, log_path)
    except Exception as exc:  # noqa: BLE001 - the hook must answer, whatever went wrong
        if event == "pre" and payload.get("tool_name") in SHELL_TOOLS + FILE_TOOLS:
            return answer("ask", f"danger-review: the review failed ({type(exc).__name__}: {exc}), so {ad['owner']} decides this call")
        return NOOP


# --------------------------------------------------------------------------------------------------- generated settings

DENY_FILES = (GRANTS_REL, STATE_REL)


def launcher_words(platform: str) -> list[str]:
    return ["py", "-3"] if platform == "windows" else ["python3"]


def settings_block(ad: dict[str, Any], platform: str = "posix", skill_rel: str = f".claude/skills/{SKILL}", managed: tuple[str, str] | None = None) -> dict[str, Any]:
    """The `.claude/settings.json` content that registers the hook: PreToolUse (with `onFailure: block`, exec form) on the
    shell and file tools, PostToolUse and PostToolUseFailure on the shell tools, and the permission deny rules for the review's
    own files. `managed` is (absolute skill folder, absolute adapter file) for a managed-settings file, whose hook then runs the
    admin's copy with the admin's adapter."""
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
    out: dict[str, Any] = {
        "hooks": {
            "PreToolUse": [{"matcher": PRE_MATCHER, "hooks": [hook("pre", max(120, ad["judge"]["timeout_seconds"] + 30), onFailure="block", statusMessage="Danger review")]}],
            "PostToolUse": [{"matcher": shell, "hooks": [hook("post", 30)]}],
            "PostToolUseFailure": [{"matcher": shell, "hooks": [hook("post", 30)]}],
        },
        "permissions": {"deny": deny},
    }
    if managed:
        out["allowManagedHooksOnly"] = True
    return out


def settings_text(block: dict[str, Any]) -> str:
    return json.dumps(block, indent=2) + "\n"


def settings_missing(block: dict[str, Any], have: Any) -> list[str]:
    """What of the generated block a settings file lacks: a hook handler (by event, matcher and arguments) or a deny rule."""
    problems: list[str] = []
    if not isinstance(have, dict):
        return ["the file is not a JSON object"]
    hooks = have.get("hooks") if isinstance(have.get("hooks"), dict) else {}
    for event, groups in block["hooks"].items():
        mine = hooks.get(event) if isinstance(hooks.get(event), list) else []
        for group in groups:
            for handler in group["hooks"]:
                found = any(
                    isinstance(g, dict) and g.get("matcher") == group["matcher"]
                    and any(isinstance(h, dict) and all(h.get(k) == v for k, v in handler.items()) for h in (g.get("hooks") or []))
                    for g in mine
                )
                if not found:
                    problems.append(f"hooks.{event}: handler for matcher {group['matcher']!r} ({' '.join(handler['args'])}) is missing or differs")
    deny = (have.get("permissions") or {}).get("deny") if isinstance(have.get("permissions"), dict) else None
    for rule in block["permissions"]["deny"]:
        if not isinstance(deny, list) or rule not in deny:
            problems.append(f"permissions.deny: {rule} is missing")
    if block.get("allowManagedHooksOnly") and have.get("allowManagedHooksOnly") is not True:
        problems.append("allowManagedHooksOnly is not true")
    return problems


def project_adapter(root: Path) -> Path:
    return root / ADAPTER_REL


