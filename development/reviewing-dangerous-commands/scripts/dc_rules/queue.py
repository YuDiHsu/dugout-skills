"""The pending queue: a report of the `ask` calls nobody answered (no dialog, or no answer in time).

The file holds pending entries only. It is a report for the owner, `queue list` and handoffs; it approves nothing
and nothing here can approve. Approvals live only in the memory of the extension process that queued the call and
showed it to the owner: the extension keeps its own copy of what it queued, offers only that copy in its dialog and
remembers the owner's answer there. So changing this file can add or drop a line of the report, never run a call.

The extension also binds an approval to what the classifier said when the call was queued: its rules, its objects
and the content of every file the call names (`bound_digest`), so a `%load` or a script whose file changed is asked
about again."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .grants import TIME_FORMAT
from .log import redact


def _now() -> datetime:
    return datetime.now(timezone.utc)


def call_hash(tool: str, language: str | None, text: str) -> str:
    """The identity of one call: tool, eval language and the exact (stripped) text, as one JSON list, so no two
    different calls share a hash (a separator inside the language or the text cannot move a boundary)."""
    return hashlib.sha256(json.dumps([tool, language or "", text], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


_WORD_SPLIT = re.compile(r"[\s\"'`,()\[\]{}=;|&<>]+")
_LARGE = 16 * 1024 * 1024


def bound_files(text: str, root: Path) -> dict[str, str]:
    """{word: sha256 of the content} for every word of text that names an existing file, relative to root or
    absolute: the file of `%load x.py`, a script a command runs, a manifest given with `-f`. A file above 16 MB is
    bound by size and change time. A relative path after a `cd` is not followed."""
    out: dict[str, str] = {}
    for word in dict.fromkeys(_WORD_SPLIT.split(text)):
        if not word or len(word) > 400 or word.startswith("~") or set(word) <= {".", "/", "\\"}:
            continue
        try:
            path = Path(word)
            full = path if path.is_absolute() else root / path
            if not full.is_file():
                continue
            size = full.stat().st_size
            if size > _LARGE:
                digest = f"large:{size}:{full.stat().st_mtime_ns}"
            else:
                digest = hashlib.sha256(full.read_bytes()).hexdigest()
        except (OSError, ValueError):
            continue
        out[word.replace("\\", "/")] = digest
    return out


def bound_digest(text: str, root: Path) -> str:
    """One hash over bound_files; equal digests mean the same files with the same content."""
    return hashlib.sha256(json.dumps(sorted(bound_files(text, root).items()), ensure_ascii=False).encode("utf-8")).hexdigest()


def queue_path(root: Path, ad: dict[str, Any]) -> Path:
    return root / ad["queue"]["file"]


def _expired(entry: dict[str, Any], now: datetime) -> bool:
    try:
        return datetime.strptime(entry["expires"], TIME_FORMAT).replace(tzinfo=timezone.utc) <= now
    except (KeyError, TypeError, ValueError):
        return True  # an entry without a readable expiry never lives


def load_queue(path: Path) -> dict[str, Any]:
    """The queue file as {"next_id": int, "entries": [dict]}; a missing or unreadable file is an empty queue."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = [e for e in data["entries"] if isinstance(e, dict) and isinstance(e.get("id"), int) and not isinstance(e.get("id"), bool)]
        next_id = data["next_id"] if isinstance(data.get("next_id"), int) and not isinstance(data.get("next_id"), bool) else 1
        return {"next_id": max([next_id, *[e["id"] + 1 for e in entries]]), "entries": entries}
    except (OSError, ValueError, KeyError, TypeError):
        return {"next_id": 1, "entries": []}


def save_queue(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sweep(path: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    """Drop expired entries from the file and return them (the caller reports them)."""
    now = now or _now()
    data = load_queue(path)
    dropped = [e for e in data["entries"] if _expired(e, now)]
    if dropped:
        data["entries"] = [e for e in data["entries"] if not _expired(e, now)]
        save_queue(path, data)
    return dropped


def pending(path: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    """The unexpired entries, oldest first. Reads only. Every entry is pending: the file has no other state."""
    now = now or _now()
    return [e for e in load_queue(path)["entries"] if not _expired(e, now)]


def enqueue(path: Path, expiry_hours: int, who: dict[str, Any], tool: str, language: str | None, text: str,
            reasons: list[str], rules: list[str], objects: list[str], now: datetime | None = None, digest: str | None = None) -> dict[str, Any]:
    """Add a pending entry and return it. The same call that already waits (unexpired) is returned as it is, so a
    call tried again keeps its number. The text is stored redacted (the owner reads it); the hash is of the exact
    call. `digest` replaces that hash for a harness whose owner approves by it and so binds more than the call
    (the Claude Code hook adds the rules, the objects and the content of the files the call names)."""
    now = now or _now()
    digest = digest or call_hash(tool, language, text)
    data = load_queue(path)
    for e in data["entries"]:
        if e.get("hash") == digest and not _expired(e, now):
            return e
    data["entries"] = [e for e in data["entries"] if not _expired(e, now)]
    entry = {
        "id": data["next_id"],
        "queued_at": now.strftime(TIME_FORMAT),
        "expires": (now + timedelta(hours=expiry_hours)).strftime(TIME_FORMAT),
        **{k: who[k] for k in ("session", "agent", "tool_call_id") if isinstance(who.get(k), str)},
        "tool": tool,
        "language": language,
        "text": redact(text),
        "lines": text.count("\n") + 1,
        "hash": digest,
        "reasons": [redact(r) for r in reasons],
        "rules": list(rules),
        "objects": list(objects),
    }
    data["next_id"] += 1
    data["entries"].append(entry)
    save_queue(path, data)
    return entry


def remove(path: Path, ids: list[int], hashes: list[str]) -> list[dict[str, Any]]:
    """Drop the entries with one of the ids or call hashes (the owner answered the call, or the extension holds its
    approval in memory) and return them. Unknown ids and hashes change nothing."""
    data = load_queue(path)
    gone = [e for e in data["entries"] if e["id"] in ids or e.get("hash") in hashes]
    if gone:
        data["entries"] = [e for e in data["entries"] if e not in gone]
        save_queue(path, data)
    return gone
