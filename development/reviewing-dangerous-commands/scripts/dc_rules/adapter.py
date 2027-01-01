"""The project adapter: defaults, validation of the first ```json block of the adapter file, loading."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .core import DECISIONS, DELEGABLE, OWNER_ONLY, QUEUE_REL
from .kube import canon_kind
from .unknown import _command_lists


DEFAULTS: dict[str, Any] = {
    "owner": "the user",
    "kubernetes": {"owned_namespaces": [], "protected": [], "cluster_scoped_kinds": []},
    "git": {"protected_branches": ["main", "master"], "owner_emails": [], "own_branches_only": False},
    "filesystem": {"protected_paths": [], "scratch_paths": []},
    "storage": {"owned_buckets": [], "protected_buckets": []},
    "sql": {"protected_databases": []},
    "kafka": {"owned_topics": [], "protected_topics": []},
    "qdrant": {"owned_collections": [], "protected_collections": []},
    "unknown_tools": {"allow": [], "deny": []},
    "grants": {"ttl_minutes": 0},
    "owner_dialog": {"timeout_minutes": 60, "language": "en", "explain": None},
    "queue": {"file": QUEUE_REL, "expiry_hours": 24},
    "judge": {"backend": "claude-cli", "model": None, "threshold": 0.7, "timeout_seconds": 60, "max_turns": 1},
    "judge_instead_of_ask": [],
    "away": None,
    "claude_code": {"ask_in_bypass": False, "ask_nested_print": True},
    "codex": {"ask_nested_exec": True},
    "hook": None,
    "rules": [],
}
JUDGE_BACKENDS = ("claude-cli", "api", "off")
SECTIONS = ("kubernetes", "git", "filesystem", "storage", "sql", "kafka", "qdrant", "unknown_tools")


class AdapterError(ValueError):
    """The adapter exists but cannot be used; the message says what to fix."""


FENCE_RE = re.compile(r"^```json[ \t]*\r?\n(.*?)^```", re.M | re.S)
PLACEHOLDER_RE = re.compile(r"<[^<>]+>")
NOT_PORTABLE_RE = re.compile(r"\(\?P|\(\?[a-zA-Z]+[:)]|\(\?<[A-Za-z]")


def _copy_defaults() -> dict[str, Any]:
    return json.loads(json.dumps(DEFAULTS))


def _strings(value: Any, where: str, errors: list[str]) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        errors.append(f"{where} must be a list of non-empty strings")
        return []
    return list(value)


def _scratch_paths(value: Any, errors: list[str]) -> list[str]:
    """filesystem.scratch_paths: project-relative folders (`tmp`, `build/scratch`), cleaned to forward slashes
    without a trailing slash; absolute paths, `..`, `.`, and wildcard or variable characters are errors."""
    where = "filesystem.scratch_paths"
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        errors.append(f"{where} must be a list of non-empty strings")
        return []
    out: list[str] = []
    for i, item in enumerate(value):
        norm = item.strip().replace("\\", "/")
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        bad = None
        if norm.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", norm):
            bad = "must be relative to the project root"
        elif ".." in parts:
            bad = "must not contain `..`"
        elif not parts:
            bad = "must name a folder below the project root, not the project root itself"
        elif re.search(r"[*?\[\]$%`]", norm):
            bad = "must be a plain folder path: no wildcards or variables"
        if bad:
            errors.append(f"{where}[{i}] {item!r} {bad}")
        else:
            out.append("/".join(parts))
    return out


def _protected(value: Any, errors: list[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(value, list):
        errors.append("kubernetes.protected must be a list of objects")
        return out
    for i, item in enumerate(value):
        where = f"kubernetes.protected[{i}]"
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k] for k in ("kind", "name", "why")):
            errors.append(f"{where} needs string fields kind, name, why (namespace is optional)")
            continue
        extra = sorted(set(item) - {"kind", "name", "namespace", "why"})
        if extra:
            errors.append(f"{where}: unknown key(s) {', '.join(extra)}")
        out.append({**item, "kind": canon_kind(item["kind"])})
    return out


def _rules(value: Any, errors: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(value, list):
        errors.append("rules must be a list of objects")
        return out
    seen: set[str] = set()
    for i, item in enumerate(value):
        where = f"rules[{i}]"
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k] for k in ("id", "pattern", "decision", "why")):
            errors.append(f"{where} needs string fields id, pattern, decision, why (use is optional)")
            continue
        extra = sorted(set(item) - {"id", "pattern", "decision", "why", "use"})
        if extra:
            errors.append(f"{where}: unknown key(s) {', '.join(extra)}")
        if item["decision"] not in DECISIONS:
            errors.append(f"{where}: decision {item['decision']!r} is not one of {', '.join(DECISIONS)}")
        if item["id"] in seen:
            errors.append(f"{where}: duplicate id {item['id']!r}")
        seen.add(item["id"])
        if NOT_PORTABLE_RE.search(item["pattern"]):
            errors.append(f"{where}: pattern uses inline flags or named groups; the harness runs it as a JavaScript regex (flag i), so keep it portable")
            continue
        try:
            rx = re.compile(item["pattern"], re.IGNORECASE)
        except re.error as exc:
            errors.append(f"{where}: pattern does not compile: {exc}")
            continue
        out.append({**item, "rx": rx})
    return out


def _walk_strings(node: Any, path: str = "") -> list[tuple[str, str]]:
    if isinstance(node, str):
        return [(path, node)]
    if isinstance(node, dict):
        return [x for k, v in node.items() for x in _walk_strings(v, f"{path}.{k}" if path else k)]
    if isinstance(node, list):
        return [x for i, v in enumerate(node) for x in _walk_strings(v, f"{path}[{i}]")]
    return []


def _grants(value: Any, errors: list[str]) -> dict[str, int]:
    out = {"ttl_minutes": 0}
    if not isinstance(value, dict):
        errors.append("grants must be an object such as {\"ttl_minutes\": 10}")
        return out
    extra = sorted(set(value) - set(DEFAULTS["grants"]))
    if extra:
        errors.append(f"grants: unknown key(s) {', '.join(extra)} (known: {', '.join(DEFAULTS['grants'])})")
    if "ttl_minutes" in value:
        ttl = value["ttl_minutes"]
        if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl >= 0:
            out["ttl_minutes"] = ttl
        else:
            errors.append("grants.ttl_minutes must be a whole number of minutes, 0 or more (0 = grants off)")
    return out


def _whole(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


LANGUAGE_RE = re.compile(r"[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*")  # a BCP 47 language tag, loosely
MODEL_RE = re.compile(r"@?[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")


def _explain(value: Any, language: str, errors: list[str]) -> dict[str, Any] | None:
    """owner_dialog.explain: the model that explains a call to the owner. Absent, it is on when the owner's language
    is not `en`; `false` turns it off; an object turns it on and overrides `model` (None: the harness's small role)
    and `timeout_seconds`."""
    if value is False or (value is None and language.lower() == "en"):
        return None
    out: dict[str, Any] = {"model": None, "timeout_seconds": None}  # None: the harness's default
    if value is None:
        return out
    if not isinstance(value, dict):
        errors.append('owner_dialog.explain must be false or an object such as {"model": "tiny", "timeout_seconds": 8}')
        return None
    extra = sorted(set(value) - set(out))
    if extra:
        errors.append(f"owner_dialog.explain: unknown key(s) {', '.join(extra)} (known: {', '.join(out)})")
    if "model" in value:
        if isinstance(value["model"], str) and MODEL_RE.fullmatch(value["model"]):
            out["model"] = value["model"]
        else:
            errors.append("owner_dialog.explain.model must be a model role or provider/id such as tiny or anthropic/claude-haiku-5-5")
    if "timeout_seconds" in value:
        if _whole(value["timeout_seconds"], 1, 30):
            out["timeout_seconds"] = value["timeout_seconds"]
        else:
            errors.append("owner_dialog.explain.timeout_seconds must be a whole number of seconds from 1 to 30")
    return out


def _owner_dialog(value: Any, errors: list[str]) -> dict[str, Any]:
    out = dict(DEFAULTS["owner_dialog"])
    if not isinstance(value, dict):
        errors.append('owner_dialog must be an object such as {"timeout_minutes": 60}')
        return out
    extra = sorted(set(value) - set(out))
    if extra:
        errors.append(f"owner_dialog: unknown key(s) {', '.join(extra)} (known: {', '.join(out)})")
    if "timeout_minutes" in value:
        if _whole(value["timeout_minutes"], 1, 1440):
            out["timeout_minutes"] = value["timeout_minutes"]
        else:
            errors.append("owner_dialog.timeout_minutes must be a whole number of minutes from 1 to 1440; no answer in that time leaves the call pending (blocked, queued), it is never a refusal")
    if "language" in value:
        if isinstance(value["language"], str) and LANGUAGE_RE.fullmatch(value["language"]):
            out["language"] = value["language"]
        else:
            errors.append(f"owner_dialog.language {value['language']!r} must be a BCP 47 language tag such as en, zh-TW or ja")
    out["explain"] = _explain(value.get("explain"), out["language"], errors)
    return out


def _queue(value: Any, errors: list[str]) -> dict[str, Any]:
    """queue.file: a project-relative .json path in the project's git-ignored state folder, never a `..` or absolute
    path; its file name (at least 12 characters) is what a call may not name. queue.expiry_hours: 1 to 720."""
    out = dict(DEFAULTS["queue"])
    if not isinstance(value, dict):
        errors.append('queue must be an object such as {"file": ".omp/state/danger-review-queue.json", "expiry_hours": 24}')
        return out
    extra = sorted(set(value) - set(out))
    if extra:
        errors.append(f"queue: unknown key(s) {', '.join(extra)} (known: {', '.join(out)})")
    if "file" in value:
        raw = value["file"]
        norm = raw.strip().replace("\\", "/") if isinstance(raw, str) else ""
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if not norm or norm.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", norm) or ".." in parts or re.search(r"[*?\[\]$%`]", norm):
            errors.append(f"queue.file {raw!r} must be a plain path inside the project, relative to the project root")
        elif not parts[-1].lower().endswith(".json") or len(parts[-1]) < 12:
            errors.append(f"queue.file {raw!r} must name a .json file with a file name of at least 12 characters (a call may not name it)")
        else:
            out["file"] = "/".join(parts)
    if "expiry_hours" in value:
        if _whole(value["expiry_hours"], 1, 720):
            out["expiry_hours"] = value["expiry_hours"]
        else:
            errors.append("queue.expiry_hours must be a whole number of hours from 1 to 720")
    return out


def _judge(value: Any, errors: list[str]) -> dict[str, Any]:
    """judge: how the Claude Code and Codex hooks ask a judge model about a `judge` verdict (omp uses its own judge role
    and reads only `threshold` here). backend `claude-cli` runs `claude -p` (model default `haiku`), `api` calls the Anthropic
    Messages API and needs `model` named here, `off` sends every judge verdict to the owner."""
    out = dict(DEFAULTS["judge"])
    if not isinstance(value, dict):
        errors.append('judge must be an object such as {"backend": "claude-cli", "model": "haiku"}')
        return out
    extra = sorted(set(value) - set(out))
    if extra:
        errors.append(f"judge: unknown key(s) {', '.join(extra)} (known: {', '.join(out)})")
    if "backend" in value:
        if value["backend"] in JUDGE_BACKENDS:
            out["backend"] = value["backend"]
        else:
            errors.append(f"judge.backend must be one of {', '.join(JUDGE_BACKENDS)}")
    if "model" in value:
        if isinstance(value["model"], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}", value["model"]):
            out["model"] = value["model"]
        else:
            errors.append("judge.model must be a model name or alias such as haiku or a full model id (letters, digits, `.`, `_`, `:`, `-`)")
    if out["backend"] == "api" and not out["model"]:
        errors.append("judge.model must be named when judge.backend is api (never rely on a default model)")
    if "threshold" in value:
        t = value["threshold"]
        if isinstance(t, (int, float)) and not isinstance(t, bool) and 0 < t < 1:
            out["threshold"] = float(t)
        else:
            errors.append("judge.threshold must be a number above 0 and below 1 (a judge answer at or above it refuses the call)")
    if "timeout_seconds" in value:
        if _whole(value["timeout_seconds"], 5, 300):
            out["timeout_seconds"] = value["timeout_seconds"]
        else:
            errors.append("judge.timeout_seconds must be a whole number of seconds from 5 to 300")
    if "max_turns" in value:
        if _whole(value["max_turns"], 1, 5):
            out["max_turns"] = value["max_turns"]
        else:
            errors.append("judge.max_turns must be a whole number from 1 to 5 (only the claude-cli backend uses it)")
    return out


def _delegated(value: Any, errors: list[str]) -> list[str]:
    """judge_instead_of_ask: ids of rules whose `ask` a judge model answers instead of the owner."""
    ids = _strings(value, "judge_instead_of_ask", errors)
    kept = sorted({i for i in ids if i.strip().lower() in OWNER_ONLY})
    if kept:
        errors.append(f"judge_instead_of_ask: {', '.join(kept)} always stays with the owner; remove it from the list")
    return ids


def _away(value: Any, errors: list[str]) -> dict[str, Any] | None:
    """away: how long `/away` lasts, the project rules the judge may decide meanwhile, and the names of test objects."""
    if not isinstance(value, dict):
        errors.append("away must be an object such as {\"hours\": 24, \"test_names\": [\"drill-*\"]}; delete the key to have no away mode")
        return None
    extra = sorted(set(value) - {"hours", "judge", "test_names"})
    if extra:
        errors.append(f"away: unknown key(s) {', '.join(extra)} (known: hours, judge, test_names)")
    hours = value.get("hours", 24)
    if not _whole(hours, 1, 72):
        errors.append("away.hours must be a whole number from 1 to 72")
    ids = _strings(value.get("judge", []), "away.judge", errors)
    kept = sorted({i for i in ids if i.strip().lower() in OWNER_ONLY})
    if kept:
        errors.append(f"away.judge: {', '.join(kept)} cannot be handed over as a whole; remove it from the list (what the judge may decide of the built-in rules is fixed)")
    names = _strings(value.get("test_names", []), "away.test_names", errors)
    for name in names:
        if "[" in name or len(re.sub(r"[*?]", "", name)) < 3:
            errors.append(f"away.test_names entry {name!r} needs at least three characters besides `*` and `?`, and no `[`")
    return {"hours": hours, "judge": ids, "test_names": names}


def unmatched_ids(ad: dict[str, Any]) -> list[str]:
    """The ids of judge_instead_of_ask that name neither a built-in rule nor a project rule: a finding of the project
    hook, which only the hook knows, or a slip of the pen, which hands over nothing."""
    known = DELEGABLE | {r["id"] for r in ad["rules"]}
    return [i for i in ad["judge_instead_of_ask"] if i not in known]


def _switches(value: Any, section: str, errors: list[str]) -> dict[str, Any]:
    """The true-or-false keys of one harness section.
    claude_code.ask_in_bypass: true when the owner's check showed that a hook `ask` still prompts in
    `bypassPermissions` mode; false (default) treats that mode as having no dialog, so an `ask` there is pending.
    claude_code.ask_nested_print: true (default) asks the owner before a command starts `claude -p`, because that
    session may load no hooks (another folder, or bare mode, the announced default of `-p`).
    codex.ask_nested_exec: true (default) asks the owner before a command starts another Codex session (`codex exec`,
    `codex review`, ...), which loads the hooks and rules of the folder it starts in, or none."""
    out = dict(DEFAULTS[section])
    example = json.dumps(out)
    if not isinstance(value, dict):
        errors.append(f"{section} must be an object such as {example}")
        return out
    extra = sorted(set(value) - set(out))
    if extra:
        errors.append(f"{section}: unknown key(s) {', '.join(extra)} (known: {', '.join(out)})")
    for key in out:
        if key in value:
            if isinstance(value[key], bool):
                out[key] = value[key]
            else:
                errors.append(f"{section}.{key} must be true or false")
    return out


def _hook(value: Any, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append("hook must be a non-empty string: the path of the project hook, relative to the project root")
        return None
    norm = value.strip().replace("\\", "/")
    if norm.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", norm) or ".." in norm.split("/"):
        errors.append(f"hook {value!r} must be a path inside the project, relative to the project root")
        return None
    return norm


def validate_adapter(data: Any, source: str = "adapter") -> dict[str, Any]:
    """Merge the adapter's json block over DEFAULTS; raise AdapterError listing every problem."""
    if not isinstance(data, dict):
        raise AdapterError(f"{source}: the json block must be an object")
    errors: list[str] = []
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        errors.append(f"unknown key(s) {', '.join(unknown)} (known: {', '.join(DEFAULTS)})")
    placeholders = [p for p, s in _walk_strings({k: v for k, v in data.items() if k != "rules"}) if PLACEHOLDER_RE.fullmatch(s.strip())]
    if placeholders:
        errors.append(f"unfilled placeholder(s) at {', '.join(placeholders)}")
    out = _copy_defaults()
    if "owner" in data:
        if isinstance(data["owner"], str) and data["owner"].strip():
            out["owner"] = data["owner"].strip()
        else:
            errors.append("owner must be a non-empty string")
    for section in SECTIONS:
        if section not in data:
            continue
        sec = data[section]
        if not isinstance(sec, dict):
            errors.append(f"{section} must be an object")
            continue
        extra = sorted(set(sec) - set(DEFAULTS[section]))
        if extra:
            errors.append(f"{section}: unknown key(s) {', '.join(extra)} (known: {', '.join(DEFAULTS[section])})")
        for key, val in sec.items():
            if key == "protected" and section == "kubernetes":
                out[section][key] = _protected(val, errors)
            elif key == "scratch_paths" and section == "filesystem":
                out[section][key] = _scratch_paths(val, errors)
            elif key == "own_branches_only" and section == "git":
                if isinstance(val, bool):
                    out[section][key] = val
                else:
                    errors.append("git.own_branches_only must be true or false")
            elif key in DEFAULTS[section]:
                out[section][key] = _strings(val, f"{section}.{key}", errors)
    for e in out["git"]["owner_emails"]:
        if not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+", e):
            errors.append(f"git.owner_emails entry {e!r} must be an email address such as me@example.com")
    out["kubernetes"]["cluster_scoped_kinds"] = [canon_kind(k) for k in out["kubernetes"]["cluster_scoped_kinds"]]
    _command_lists(out["unknown_tools"], errors)
    if "grants" in data:
        out["grants"] = _grants(data["grants"], errors)
    if "owner_dialog" in data:
        out["owner_dialog"] = _owner_dialog(data["owner_dialog"], errors)
    if "queue" in data:
        out["queue"] = _queue(data["queue"], errors)
    if "judge" in data:
        out["judge"] = _judge(data["judge"], errors)
    if "judge_instead_of_ask" in data:
        out["judge_instead_of_ask"] = _delegated(data["judge_instead_of_ask"], errors)
    if "away" in data:
        out["away"] = _away(data["away"], errors)
    for section in ("claude_code", "codex"):
        if section in data:
            out[section] = _switches(data[section], section, errors)
    if "hook" in data:
        out["hook"] = _hook(data["hook"], errors)
    if "rules" in data:
        out["rules"] = _rules(data["rules"], errors)
    if errors:
        raise AdapterError(f"{source}: " + "; ".join(errors))
    return out


def parse_adapter(text: str, source: str = "adapter") -> dict[str, Any]:
    m = FENCE_RE.search(text)
    if not m:
        raise AdapterError(f"{source}: no ```json block; copy the block from the skill's assets/adapter-template.md")
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        line = text[: m.start(1)].count("\n") + exc.lineno
        raise AdapterError(f"{source}:{line}: invalid JSON: {exc.msg}") from None
    return validate_adapter(data, source)


def load_adapter(path: Path) -> dict[str, Any]:
    """The adapter at path; generic defaults (nothing owned) when the file does not exist."""
    if not path.is_file():
        return _copy_defaults()
    return parse_adapter(path.read_text(encoding="utf-8"), path.as_posix())
