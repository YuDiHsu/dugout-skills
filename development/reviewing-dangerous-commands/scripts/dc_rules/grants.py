"""The owner's remembered Yes (grants): which findings are grantable, the grants file."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .core import GRANTS_REL, _names_one_object


TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
GRANTS_NAME = "danger-review-grants"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def grantable(rule: str, obj: str) -> bool:
    """An `ask` finding can be granted when its object is one thing: not empty, no variable, glob or placeholder
    (`$`, `*`, `VALUE`), and not a scope or a kind (it starts with `namespace `, `the current namespace`,
    `every namespace` or `the project folder`, holds a `,`, or is one bare word such as `persistentvolume`), so a
    Yes for one apply in a namespace is not a Yes for every write there. `patch deployment/demo-db` (the built-in
    rules lead the object with the verb, see `verb_obj`), `coll_a_001` and the text an adapter rule matched stay
    grantable."""
    return bool(rule) and _names_one_object(obj)


def _grant_entries(root: Path) -> list[dict[str, Any]]:
    try:
        entries = json.loads((root / GRANTS_REL).read_text(encoding="utf-8"))["grants"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _unexpired(entry: dict[str, Any], now: datetime) -> bool:
    try:
        return datetime.strptime(entry["expires"], TIME_FORMAT).replace(tzinfo=timezone.utc) > now
    except (KeyError, TypeError, ValueError):
        return False


def live_grants(root: Path) -> set[tuple[str, str]]:
    """(rule, obj) of every unexpired grant in the project's grants file."""
    now = _now()
    return {(e["rule"], e["obj"]) for e in _grant_entries(root) if isinstance(e.get("rule"), str) and isinstance(e.get("obj"), str) and _unexpired(e, now)}


def store_grants(root: Path, findings: list[Any], ttl: int, who: dict[str, Any]) -> list[str]:
    """Store the owner's Yes for every grantable `ask` finding for ttl minutes (0 = off, stores nothing) and drop
    expired grants. Returns the "rule obj" strings stored."""
    if ttl <= 0:
        return []
    now = _now()
    keep = [e for e in _grant_entries(root) if _unexpired(e, now)]
    stored: list[str] = []
    for f in findings:
        rule, obj = (f.get("rule"), f.get("obj")) if isinstance(f, dict) and f.get("decision") == "ask" else (None, None)
        if not (isinstance(rule, str) and isinstance(obj, str) and grantable(rule, obj)):
            continue
        keep = [e for e in keep if (e.get("rule"), e.get("obj")) != (rule, obj)]
        keep.append({"rule": rule, "obj": obj, "granted_at": now.strftime(TIME_FORMAT), "expires": (now + timedelta(minutes=ttl)).strftime(TIME_FORMAT), **who})
        stored.append(f"{rule} {obj}")
    path = root / GRANTS_REL
    if stored or path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"grants": keep}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return stored
