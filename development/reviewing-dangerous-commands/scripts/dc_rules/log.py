"""Redaction and the review log."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SECRET_RE = re.compile(
    r"""(?i)((?:password|passwd|pwd|secret|token|credential|api[-_]?key|access[-_]?key)\w*["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s,;&)]+)"""
)
FLAG_SECRET_RE = re.compile(r"(?i)(--?(?:password|passwd|token|secret|api[-_]?key|access-key|secret-key)[ =]+)\S+")
BEARER_RE = re.compile(r"(?i)(bearer\s+)[\w.\-~+/=]+")
URL_CRED_RE = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@")


def redact(text: str) -> str:
    text = SECRET_RE.sub(lambda m: m.group(1) + "***", text)
    text = FLAG_SECRET_RE.sub(lambda m: m.group(1) + "***", text)
    text = URL_CRED_RE.sub(lambda m: m.group(1) + "***@", text)
    return BEARER_RE.sub(lambda m: m.group(1) + "***", text)


def log_entry(event: str, payload: dict[str, Any], result: dict[str, Any] | None = None) -> dict[str, Any]:
    text = str(payload.get("text") or "")
    entry: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": event,
        "tool": payload.get("tool"),
        "tool_call_id": payload.get("tool_call_id"),
        "session": payload.get("session"),
        "agent": payload.get("agent"),
    }
    if result is not None:
        entry.update({k: result[k] for k in ("decision", "rules", "objects", "mark", "granted")})
        entry["judge_expected"] = result["decision"] == "judge"
        entry["reasons"] = [redact(r) for r in result["reasons"]]
    for key in ("decision", "decided_by", "detail"):
        if key in payload and key not in entry:
            entry[key] = redact(str(payload[key])) if key == "detail" else payload[key]
    if text:
        entry["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        entry["command"] = redact(text)[:300]
    return entry


def append_log(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
