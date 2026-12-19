"""The approval queue: `ask` calls nobody could answer (no dialog, or no answer in time) wait here for the owner.

The extension adds an entry when a call is blocked as pending, and shows the pending entries to the owner in one
dialog at the next interactive moment; only that dialog (the extension calling `resolve`) approves. An approved
entry is a one-time grant bound to the hash of the exact call (tool, language, text) and to its expiry: the same
call, run again, is allowed only while the classifier still answers `ask` (`consume`); a `block` or any other
answer never passes. Nothing here is reachable by an agent: a call that names the queue file or runs a queue
command other than `queue list` is refused by the classifier (rule `queue-file`)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .grants import TIME_FORMAT
from .log import redact


def _now() -> datetime:
    return datetime.now(timezone.utc)


def call_hash(tool: str, language: str | None, text: str) -> str:
    """The identity of one call: tool, eval language and the exact (stripped) text."""
    return hashlib.sha256(f"{tool}\n{language or ''}\n{text}".encode("utf-8")).hexdigest()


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
        entries = [e for e in data["entries"] if isinstance(e, dict)]
        ids = [e["id"] for e in entries if isinstance(e.get("id"), int)]
        next_id = data["next_id"] if isinstance(data.get("next_id"), int) else 1
        return {"next_id": max([next_id, *[i + 1 for i in ids]]), "entries": entries}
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
    """The entries that wait for the owner (not approved, not expired), oldest first. Reads only."""
    now = now or _now()
    return [e for e in load_queue(path)["entries"] if e.get("status") == "pending" and not _expired(e, now)]


def enqueue(path: Path, expiry_hours: int, who: dict[str, Any], tool: str, language: str | None, text: str,
            reasons: list[str], objects: list[str], now: datetime | None = None) -> dict[str, Any]:
    """Add a pending entry and return it. The same call that already waits or is approved (unexpired) is returned
    as it is, so a call tried again keeps its number. The text is stored redacted (the owner reads it); the hash is
    of the exact text."""
    now = now or _now()
    digest = call_hash(tool, language, text)
    data = load_queue(path)
    for e in data["entries"]:
        if e.get("hash") == digest and e.get("status") in ("pending", "approved") and not _expired(e, now):
            return e
    data["entries"] = [e for e in data["entries"] if not _expired(e, now)]
    entry = {
        "id": data["next_id"],
        "queued_at": now.strftime(TIME_FORMAT),
        "expires": (now + timedelta(hours=expiry_hours)).strftime(TIME_FORMAT),
        "status": "pending",
        **{k: who[k] for k in ("session", "agent", "tool_call_id") if isinstance(who.get(k), str)},
        "tool": tool,
        "language": language,
        "text": redact(text),
        "hash": digest,
        "reasons": [redact(r) for r in reasons],
        "objects": list(objects),
    }
    data["next_id"] += 1
    data["entries"].append(entry)
    save_queue(path, data)
    return entry


def resolve(path: Path, approve: list[int], reject: list[int], now: datetime | None = None) -> dict[str, list[int]]:
    """The owner's answer: approve (pending becomes approved, expiry unchanged) or reject (the entry is dropped)
    the listed ids. An id that is not a live pending entry is reported as missing and changes nothing."""
    now = now or _now()
    data = load_queue(path)
    done: dict[str, list[int]] = {"approved": [], "rejected": [], "missing": []}
    for i in approve + reject:
        entry = next((e for e in data["entries"] if e.get("id") == i and e.get("status") == "pending" and not _expired(e, now)), None)
        if entry is None:
            done["missing"].append(i)
        elif i in approve:
            entry["status"] = "approved"
            entry["approved_at"] = now.strftime(TIME_FORMAT)
            done["approved"].append(i)
        else:
            data["entries"].remove(entry)
            done["rejected"].append(i)
    if done["approved"] or done["rejected"]:
        save_queue(path, data)
    return done


def consume(path: Path, root: Path, ad: dict[str, Any], tool: str, language: str | None, text: str,
            now: datetime | None = None) -> tuple[dict[str, Any] | None, str]:
    """Use the approval of exactly this call, once. Returns (entry, "") when an approved, unexpired entry has this
    call's hash and the classifier, run again now, still answers `ask`; the entry is then deleted. Otherwise
    (None, why) and the entry stays (it may be used when the verdict is `ask` again, or it expires): a `block`,
    a `judge` or an `allow` never consumes an approval."""
    from .classify import classify  # late: classify has no use for the queue

    now = now or _now()
    digest = call_hash(tool, language, text)
    data = load_queue(path)
    entry = next((e for e in data["entries"] if e.get("hash") == digest and e.get("status") == "approved" and not _expired(e, now)), None)
    if entry is None:
        return None, "no approved queued entry for this exact call"
    verdict = classify(tool, text, ad, root, language)["decision"]
    if verdict != "ask":
        return None, f"the classifier now answers {verdict}, not ask: the approval of #{entry['id']} does not apply"
    data["entries"].remove(entry)
    save_queue(path, data)
    return entry, ""
