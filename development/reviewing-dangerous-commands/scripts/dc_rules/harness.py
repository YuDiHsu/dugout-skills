"""What the hooks of Claude Code (claude.py) and Codex (codex.py) share: the answer a hook gives, its own wall clock, the
judge step, the pending and broken-review texts, the queue report and grants after an owner's yes, the review's state
per session, and the guards on the files that decide how commands are reviewed. Part of the reviewer."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple

from . import explain
from .classify import strip_message_values
from .claude_judge import NESTED_ENV, JudgeError, JudgeTimeout, explain_model
from .core import ADAPTER_REL, Finding, QUEUE_GIT_READERS, QUEUE_READERS, RANK, SKILL, base
from .dialog import compose, items_of, load_labels, visible
from .grants import TIME_FORMAT, store_grants
from .judge import JUDGE_CHARS, JUDGE_IDS
from .log import append_log, log_entry
from .queue import bound_digest, enqueue, queue_path, remove
from .shell import ASSIGN_RE, CD_WORDS, PYTHON_RE, UV_VALUE_FLAGS, WRAPPERS, _heredocs, _tool_name, split_segments, tokenize

HEADLESS_ENV = "DANGER_REVIEW_HEADLESS"
# The project's skills lock records, per harness, the skills folder the copy is in
# (`skills.<skill>.targets.<harness id>.dest`, written by the skill repository's install.py from its harness registry; the
# copy is `<dest>/<skill>`); the usual copies are used as well, and alone for a project with no lock or a pin that records
# no targets.
LOCK_REL = ".agents/skills.lock.json"
SKILL_FOLDERS = (f".claude/skills/{SKILL}", f".agents/skills/{SKILL}")
REPAIR_HINT = "The review itself is broken: repair it (check-adapter; edit the adapter or the project hook it names)"
POST_TIMEOUT, PROMPT_TIMEOUT = 30, 10  # of the other handlers in the generated settings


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


def project_adapter(root: Path) -> Path:
    return root / ADAPTER_REL


def launcher_words(platform: str) -> list[str]:
    return ["py", "-3"] if platform == "windows" else ["python3"]


# ---------------------------------------------------------------------------------------------------------------- output

class Outcome(NamedTuple):
    """What the hook prints: a JSON object (or None for no output) and the exit code (0, or 2 with `stderr` as the reason)."""
    output: dict[str, Any] | None = None
    code: int = 0
    stderr: str = ""


NOOP = Outcome()


def answer(decision: str, reason: str) -> Outcome:
    # `hookEventName` stays PreToolUse for PreSkillShellCommand too, as Claude Code documents for a script on both events
    return Outcome({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}})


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


def broken_answer(owner: str, error: str) -> Outcome:
    """The same failure of the review again before the owner's next prompt: no second prompt, the call is pending."""
    return answer("deny", (
        f"danger-review: the review itself is broken ({error}); {owner} has been told (pending, not refused). The call did not run "
        f"and was not queued. {REPAIR_HINT}. Do not route around the review with another command or a changed call. If you cannot "
        "repair it, end the turn and list this call as waiting for approval."
    ))


class Watch:
    """The hook's own wall clock (the hook script starts it). Whatever still runs `MARGIN` seconds before the harness would
    give up on the hook, it writes the most severe answer known by then and ends the process: a hang cannot turn into no
    answer. One answer only is ever written, and one that cannot be written ends the process with exit 2, which blocks.
    A regular expression that never returns holds the interpreter and with it this clock; `onFailure: block` (Claude Code)
    or the faulthandler timer of codex_hook.py covers that."""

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


def answer_writer() -> Callable[[Outcome], None]:
    """Keep the real standard output aside for the hook's one answer and point descriptor 1 at standard error while the
    review runs, so what the adapter's project hook, or a program it starts, prints cannot spoil the JSON object the
    harness reads. Returns the function that writes an Outcome: its JSON object (ASCII only) to the real standard
    output, its `stderr` text to standard error."""
    sys.stdout.flush()
    answer_fd = os.dup(1)
    os.dup2(2, 1)

    def write(outcome: Outcome) -> None:
        if outcome.output is not None:
            data = (json.dumps(outcome.output) + "\n").encode("utf-8")
            while data:
                data = data[os.write(answer_fd, data):]
        if outcome.stderr:
            os.write(2, (outcome.stderr + "\n").encode("utf-8", "replace"))

    return write


def approval_hash(tool: str, text: str, res: dict[str, Any], root: Path) -> str:
    """What the owner approves by hash: the tool, the exact text, the classifier's rules and objects and the content of every file
    the call names (relative to `root`). A call sent through another tool, read differently by the classifier or naming a
    changed file has another hash."""
    parts = [tool, text, sorted(res["rules"]), sorted(res["objects"]), bound_digest(text, root)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------- the state per session

def read_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# The session's entry of the state file, `session:<id>`, holds the review error its owner was asked about since their last
# prompt. Only the UserPromptSubmit event makes it, so settings without that hook (generated before it) never go quiet.
def note_prompt(path: Path, session: str) -> None:
    state = read_state(path)
    state[f"session:{session}"] = {"at": datetime.now(timezone.utc).strftime(TIME_FORMAT), "error": None}
    write_state(path, state)


def already_told(path: Path, session: str, error: str) -> bool:
    """True when the owner was already asked about this failure of the review since their last prompt; else it is noted.
    False whenever that cannot be shown: no prompt is on record for the session, or the state cannot be read or written."""
    try:
        state = read_state(path)
        entry = state.get(f"session:{session}")
        if not isinstance(entry, dict):
            return False
        if entry.get("error") == error:
            return True
        entry["error"] = error
        write_state(path, state)
    except OSError:
        pass
    return False


def forget_error(path: Path, session: str) -> None:
    """A call was classified without a failure of the review: the next failure asks again."""
    try:
        state = read_state(path)
        entry = state.get(f"session:{session}")
        if isinstance(entry, dict) and entry.get("error") is not None:
            entry["error"] = None
            write_state(path, state)
    except OSError:
        pass  # at worst the next failure is not asked about again until the next prompt


# ------------------------------------------------------------------------------------------------------ log and report

def who_of(payload: dict[str, Any]) -> dict[str, Any]:
    agent = payload.get("agent_id")
    kind = payload.get("agent_type")
    return {
        "session": payload.get("session_id") if isinstance(payload.get("session_id"), str) else None,
        "agent": f"{kind if isinstance(kind, str) else 'subagent'}:{agent}" if isinstance(agent, str) and agent else None,
        "tool_call_id": payload.get("tool_use_id") if isinstance(payload.get("tool_use_id"), str) else None,
    }


def append_quietly(log_path: Path, entry: dict[str, Any]) -> None:
    try:
        append_log(log_path, entry)
    except OSError:
        pass  # a missing log line never changes what runs


def log_call(log_path: Path, event: str, who: dict[str, Any], tool: str, text: str, **more: Any) -> None:
    append_quietly(log_path, log_entry(event, {"tool": tool, "text": text, **who, **{k: v for k, v in more.items() if k in ("decision", "decided_by", "detail")}}))


def queue_call(root: Path, ad: dict[str, Any], who: dict[str, Any], key: str, text: str, res: dict[str, Any], digest: str, log_path: Path) -> int | None:
    """Put the call in the queue report; its number, or None when the report cannot be written (the call stays pending)."""
    try:
        entry = enqueue(queue_path(root, ad), ad["queue"]["expiry_hours"], who, key, None, text, res["reasons"], res["rules"], res["objects"], digest=digest)
    except OSError:
        return None
    qid = entry["id"]
    append_quietly(log_path, {**log_entry("queue-enqueued", {**who, "tool": key, "text": text}), "queue_id": qid, "call_sha256": digest, "reasons": entry["reasons"], "detail": f"queued #{qid}"})
    return qid


def record_yes(root: Path, ad: dict[str, Any], who: dict[str, Any], key: str, text: str, findings: list[dict[str, Any]],
               digest: Any, how: str, log_path: Path, shown: dict[str, Any] | None = None) -> None:
    """The owner said yes to a call: store the grant of its grantable findings (adapter `grants.ttl_minutes`), drop it
    from the queue report and log the decision; `how` says how the yes is known. `shown` replaces the log line's hash
    and redacted command when the caller kept only those of the call (`text` is then empty)."""
    stored: list[str] = []
    ttl = ad["grants"]["ttl_minutes"]
    if ttl > 0 and findings:
        stored = store_grants(root, findings, ttl, {k: v for k, v in who.items() if isinstance(v, str)})
    gone = []
    if queue_path(root, ad).exists() and isinstance(digest, str):
        gone = remove(queue_path(root, ad), [], [digest])
    detail = how + (f"; granted {', '.join(stored)} for {ttl} min" if stored else "") + (f"; left the queue (#{gone[0]['id']})" if gone else "")
    append_quietly(log_path, {**log_entry("owner-decision", {"tool": key, "text": text, **who, "decision": "allowed", "decided_by": "user", "detail": detail}), **(shown or {}), **({"granted": stored} if stored else {})})


# ---------------------------------------------------------------------------------------------------------------- judge

class Judged(NamedTuple):
    outcome: Outcome | None  # what to answer now (the judge let it through, or could not answer); None: the owner decides
    said: str                # why the owner is asked, added to the English reason
    dialog: dict[str, Any] | None
    notes: tuple[str, ...]   # the judge's words in the owner's language
    yes: tuple[str, ...]     # the judge questions answered yes


def judge_step(judge_call: Callable[..., Any], ad: dict[str, Any], res: dict[str, Any], text: str, env: dict[str, str],
               key: str, who: dict[str, Any], log_path: Path, missing: str = "") -> Judged:
    """A `judge` verdict: the adapter's judge answers. It lets the call through (also, fail open, when it cannot answer),
    or the owner is asked: a refusal, or no judge (backend off, or inside the judge's own session, so no recursion). A
    `strict` verdict (the judge stands in for the owner) never fails open: a judge that cannot answer leaves the owner's ask.
    `missing` says that the judge's program is not installed: the harness then asks the owner instead of the judge."""
    dialog = res.get("dialog")
    verdict = None
    judged = "no judge model is configured (judge.backend is off)"
    said = "judge_off"
    if missing:
        judged, said = missing, "judge_missing"
    elif env.get(NESTED_ENV) == "1":
        judged = f"no judge is asked inside a session started with {NESTED_ENV} (the judge's own)"
        said = "judge_nested"
    else:
        try:
            if res.get("strict") and len(text) > JUDGE_CHARS:
                raise JudgeError("the call is longer than the judge reads")
            verdict = judge_call(ad, text, res.get("context"), env)
        except JudgeError as exc:
            if not res.get("strict"):
                log_call(log_path, "judge-error", who, key, text, detail=f"not judged (fail open): {exc}")
                return Judged(Outcome({"systemMessage": f"danger-review: the judge could not answer ({exc}); this call was not judged."}), "", None, (), ())
            log_call(log_path, "judge-error", who, key, text, detail=f"not judged, the owner decides: {exc}")
            judged, said = f"the judge model could not answer ({exc}), so the owner decides", "judge_failed"
    yes: list[str] = []
    notes: list[str] = []
    if verdict is not None:
        answers = ", ".join(f"{p:.2f}" for p in verdict.probabilities)
        if not verdict.refuse:
            log_call(log_path, "judge-verdict", who, key, text, decision="allowed", detail=f"{verdict.backend}: answers {answers}")
            return Judged(NOOP, "", None, (), ())
        judged = f"the judge model ({verdict.backend}) refused this call: {verdict.reason or 'no reason given'} (answers {answers})"
    if said != "judge_failed":
        log_call(log_path, "judge-verdict", who, key, text, decision="refused" if verdict else "no-judge", detail=judged)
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
                notes += [labels["judged_answered"].format(question=labels[f"question_{q}"]) for q in yes]
        except Exception:  # noqa: BLE001 - display only: the English reason says the same
            dialog = None
    return Judged(None, judged, dialog, tuple(notes), tuple(yes))


def explain_fields(explain_call: Callable[..., Any], ad: dict[str, Any], env: dict[str, str], tool: str, text: str, dialog: dict[str, Any],
                   questions: list[str], who: dict[str, Any], seconds_left: Callable[[float], float | None], log_path: Path) -> tuple[bool, dict[str, str] | None]:
    """(wanted, fields): whether the adapter asks for a model's explanation of this call, and the model's fields (None
    when there are none: backend off, no time left, timeout, error, an answer that is malformed or in another language).
    `questions` are the ids of the judge questions answered yes; `seconds_left(now)` is the time the call may take, None
    for too little."""
    ask = explain.request(ad, tool, text, dialog["items"])
    if ask is None:
        return False, None
    if ad["judge"]["backend"] == "off":
        return True, None
    model = explain_model(ad)
    fields, outcome, asked = None, "timeout", time.monotonic()
    seconds = seconds_left(asked)
    if seconds is not None:
        prompt = ask["prompt"] + "".join(ask["judge"][q] for q in questions)
        try:
            fields, outcome = explain.accept(explain_call(ad, ask["system"], prompt, model, seconds, env), ad)
        except JudgeTimeout:
            pass
        except JudgeError:
            outcome = "error"
    append_quietly(log_path, explain.entry({**who, "tool": tool}, outcome, model, round((time.monotonic() - asked) * 1000)))
    return True, fields


def has_handler(hooks: Any, event: str, matcher: Any, handler: dict[str, Any]) -> bool:
    """A hooks object (`{event: [{matcher, hooks: [handler]}]}`) holds, for `event` and `matcher`, a handler with every
    key of `handler` as given; other groups, handlers and keys do not matter."""
    mine = hooks.get(event) if isinstance(hooks, dict) else None
    if not isinstance(mine, list):
        mine = []
    return any(
        isinstance(g, dict) and g.get("matcher") == matcher
        and any(isinstance(h, dict) and all(h.get(k) == v for k, v in handler.items()) for h in (g.get("hooks") or []))
        for g in mine
    )


# ------------------------------------------------------------------------------------------------ the hooks' own findings

def command_tail(text: str, pos: int) -> str:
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
        for key in ("strict", "delegated", "judge_request"):  # no judge stands in for the owner here
            out.pop(key, None)
    return out


# ------------------------------------------------------------------------------- guards on the review's own files

# Commands that only show a file (the classifier's list for the queue file, plus PowerShell readers)
FILE_READERS = QUEUE_READERS | {"select-string", "sls", "test-path", "get-childitem", "gci", "get-item", "get-filehash", "findstr", "tree"}
WRITE_REDIRECT_RE = re.compile(r">>?\s*(?!&\d|&-|/dev/null|\$null|nul\b)[^\s>&]")
GIT_STASH_PUSH = ("push", "save")


def norm(s: str) -> str:
    return s.replace("\\", "/").lower()


def skill_file_patterns(root: Path, adapter_path: Path, skill_dir: Path) -> list[str]:
    """What names the adapter or the skill folder (the pinned copies, wherever the lock puts them, and the one the hook
    runs from), as regex parts over a lower-cased, forward-slashed command."""
    return [
        rf"adapters/{re.escape(SKILL)}", rf"skills/{re.escape(SKILL)}",
        re.escape(norm(adapter_path.as_posix())), re.escape(norm(skill_dir.as_posix())), *(re.escape(norm(f)) for f in pinned_folders(root).values()),
    ]


def runs_review_script(toks: list[str], root: Path, skill_dir: Path, inside: bool) -> bool:
    """The segment runs one of the reviewer's own scripts with an interpreter (`py -3 .../scripts/danger_classify.py explain x`,
    the tests): running them is not changing them. `-c`, `-m` and a program on standard input are not a script."""
    toks = list(toks)
    if len(toks) >= 2 and base(toks[0]) == "uv" and toks[1] == "run":
        toks = toks[2:]
        while toks and toks[0].startswith("-"):
            toks = toks[2:] if toks[0] in UV_VALUE_FLAGS else toks[1:]
    if len(toks) > 2 and PYTHON_RE.fullmatch(base(toks[0])) and "-m" in toks[1:3] and toks[toks.index("-m") + 1 :][:1] == ["pytest"]:
        toks = toks[toks.index("-m") + 1 :]
    if toks and base(toks[0]) == "pytest":  # running the reviewer's tests; an option that names its files may write them
        named = [norm(t) for t in toks[1:] if SKILL in norm(t)]
        return bool(named) and all(re.fullmatch(r"[^-=][^=]*/scripts/tests(?:/(?:test_\w+\.py(?:::.*)?)?)?", t) and ".." not in t.split("/") for t in named)
    if not toks or not PYTHON_RE.fullmatch(base(toks[0])):
        return False
    args = toks[1:]
    while args and args[0].startswith("-"):
        if args[0] in ("-c", "-m", "-"):
            return False
        args = args[2:] if args[0] in ("-X", "-W") else args[1:]
    if not args:
        return False
    script = norm(args[0])
    if not script.endswith(".py") or ".." in script.split("/"):
        return False
    if re.search(rf"(?:^|/)skills/{re.escape(SKILL)}/scripts/[\w./-]+$", script) or script.startswith(norm(skill_dir.as_posix()) + "/scripts/"):
        return True
    if any(script.startswith(norm(f) + "/scripts/") for f in pinned_folders(root).values()):
        return True
    return inside and not script.startswith(("/", "~")) and not re.match(r"[a-z]:", script)


def _stash_takes(root: Path, toks: list[str], rels: list[str]) -> bool:
    """`git stash` (push, save or no subcommand) while one of the review's files (`rels`) has uncommitted or untracked
    changes: the stash would take them out of the working tree without naming them."""
    args = toks[1:]
    if "stash" not in args:
        return False
    after = args[args.index("stash") + 1:]
    if after and not after[0].startswith("-") and after[0] not in GIT_STASH_PUSH:
        return False  # list, show, pop, apply, drop, clear, branch
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "--", *rels],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def review_files(text: str, root: Path, skill_dir: Path, adapter_path: Path, rx: re.Pattern[str], rels: list[str], rule: str, what: str,
                 inside: bool = False) -> list[dict[str, str]]:
    """An `ask` finding (`rule`) for a shell command that may change how commands are reviewed: it names one of the files
    `rx` matches (`what` says which) and is not a plain reader (`cat`, `grep`, `git diff|add|commit` ..., no redirection
    into it) or a run of one of the reviewer's own scripts; or it is a `git stash` that would take one of `rels` away.
    `inside`: the command starts in a folder of those files, so relative names are theirs. Like the classifier's
    `queue-file` rule this is text review: a path built at run time is not seen."""
    shown = strip_message_values(text)
    if not inside and not rx.search(norm(shown)) and "stash" not in shown:
        return []

    def finding(obj: str, how: str) -> list[dict[str, str]]:
        return [{
            "decision": "ask", "rule": rule, "obj": obj[:200],
            "why": f"this command {how} {what}, which decide how commands are reviewed; reading them passes",
        }]

    kept, bodies = _heredocs(shown)
    for body, _view in bodies:
        m = rx.search(norm(body))
        if m:
            return finding(m.group(0), "feeds code that names")
    into = re.compile(r">\s*[\"']?[^\s\"'|;&]*(?:" + rx.pattern + ")")
    stash_rels = list(rels)
    try:
        stash_rels.append(adapter_path.resolve().relative_to(root.resolve()).as_posix())
    except (OSError, ValueError):
        pass
    for seg in split_segments(kept):  # after a `cd` into one of the folders (`inside`), relative names are the review's files
        low = norm(seg)
        m = rx.search(low)
        toks = tokenize(seg)
        while toks and (base(toks[0]) in WRAPPERS or ASSIGN_RE.fullmatch(toks[0]) or toks[0].startswith("-") or toks[0].isdigit()):
            toks = toks[1:]
        first = _tool_name(toks[0]) if toks else ""
        if first == "git" and _stash_takes(root, toks, stash_rels):
            return finding("git stash", "would take away uncommitted changes of")
        if first in CD_WORDS:
            inside = inside or m is not None
            continue
        if not m and not inside:
            continue
        obj = m.group(0) if m else seg
        if into.search(low) or (inside and WRITE_REDIRECT_RE.search(low)):
            return finding(obj, "redirects output into")
        if runs_review_script(toks, root, skill_dir, inside):
            continue
        if first == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub in QUEUE_GIT_READERS:
                continue
        elif first in FILE_READERS or (first == "sed" and not any(t.startswith(("-i", "--in-place")) for t in toks[1:])):
            continue
        return finding(obj, "may change")
    return []


def leaf(raw: str) -> str:
    """The last path part as the file system sees it: no NTFS stream suffix or read selector, no trailing dots or spaces."""
    return (raw.replace("\\", "/").lower().split("/")[-1]).split(":")[0].rstrip(". ")


def names_file(root: Path, raw: Any, name: str) -> bool:
    """A file-tool path that is the file `name`: by its text, and by its real name when it exists (an 8.3 name or a link)."""
    if not isinstance(raw, str) or not raw:
        return False
    lower = name.lower()
    if leaf(raw) == lower:
        return True
    try:
        real = Path(os.path.realpath(root / raw.split("::")[0]))
    except (OSError, ValueError):
        return False
    return leaf(str(real)) == lower


def within(path: Path, folder: Path) -> bool:
    p, f = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return p == f or p.startswith(f.rstrip("\\/") + os.sep)
