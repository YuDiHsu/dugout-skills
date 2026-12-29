"""The lock file: reading and writing it, and the one place its records (copies, vendored files, harness facts) are
checked and built."""

from __future__ import annotations

import json
from pathlib import Path

from .core import fail
from .files import safe_rel
from .folders import default_dest, target_folder, user_target_folder, vendor_folder
from .registry import facts, harness_ids, plain_name, primary_id, registry


def load_lock(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        fail(f"{path} is not valid JSON; fix or delete it")
        return {}


def write_lock(path: Path, lock: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(lock, indent=2, ensure_ascii=False, sort_keys=False) + "\n").encode("utf-8"))


def lock_facts(agent: str) -> dict:
    """What the lock records of a harness: its registry entry without the sources (those stay with the registry)."""
    return {k: v for k, v in facts(agent).items() if k != "sources"}


def lock_harnesses(entries: dict, kept: dict | None = None) -> dict:
    """The `harnesses` object of a lock: the facts of every harness some entry records a copy for (the primary one for an
    entry without `targets`), in registry order. `kept` (a lock's existing object) is used instead of the registry for
    the harnesses it already has, so removing a skill never changes what the pin says about the others."""
    used: set[str] = set()
    for entry in entries.values():
        if not isinstance(entry, dict):
            continue
        targets = entry.get("targets")
        used.update(targets if isinstance(targets, dict) else [primary_id()])
    return {a: (kept[a] if kept and a in kept else lock_facts(a)) for a in harness_ids() if a in used}


def lock_registry() -> dict:
    return {"version": registry()["version"], "sha256": registry()["sha256"]}


def locked_vendor(project: Path, entry: object) -> tuple[str, Path, dict[str, str]] | None:
    """The vendor record of one lock entry as (destination, folder, {file name: hash}), or None when the skill has
    none. The one place a lock's vendor record is read: install, verify and uninstall all refuse (ValueError) a
    destination that leaves the project and a file name that is not a plain name (a `/`, `\\`, `..`, drive or
    absolute path), so a lock that was edited by hand or by a bad merge cannot point any of them outside the folder."""
    vendor = entry.get("vendor") if isinstance(entry, dict) else None
    if not vendor:
        return None
    if not isinstance(vendor, dict) or not isinstance(vendor.get("files") or {}, dict):
        raise ValueError('lock vendor entry must be {"dest": folder, "files": {name: sha256}}')
    dest = safe_rel(vendor.get("dest"), "lock vendor destination")
    files: dict[str, str] = {}
    for name, digest in (vendor.get("files") or {}).items():
        if not isinstance(name, str) or "/" in name or "\\" in name or safe_rel(name, "lock vendor file") != name:
            raise ValueError(f"lock vendor file {name!r} is not a plain file name")
        files[name] = str(digest)
    return dest, vendor_folder(project, dest), files


def locked_targets(project: Path | None, entry: object, primary_dir: Path, expected: dict[str, Path] | None = None, need_digest: bool = True) -> dict[str, tuple[str, Path, str]]:
    """The copies a lock entry records, as {agent: (destination text, folder, sha256)}.

    An entry without `targets` is the older form: one copy of the primary harness (omp) in `primary_dir` hashed by the
    entry's `sha256`. Raises ValueError for a malformed record or a destination that leaves the project (project level)
    or is not the folder the command was told to use (user level, `expected`), so a lock edited by hand or by a bad
    merge cannot make install, verify or uninstall touch anything outside it. A target record without a `sha256` is
    refused too (`need_digest`; an install writes the record anew, so it does not need one)."""
    if not isinstance(entry, dict):
        return {}
    raw = entry.get("targets")
    if raw is None:
        primary = primary_id()
        return {primary: (default_dest(primary, primary_dir, project), primary_dir, str(entry.get("sha256") or ""))}
    ids = harness_ids()
    if not isinstance(raw, dict) or not raw:
        raise ValueError('lock "targets" must be {<harness id>: {"dest": folder, "sha256": hash}}')
    out: dict[str, tuple[str, Path, str]] = {}
    for agent, rec in raw.items():
        if agent not in ids or not isinstance(rec, dict):
            raise ValueError(f'lock target {agent!r}: expected a harness of the registry ({", ".join(ids)}) with {{"dest": folder, "sha256": hash}}')
        dest = rec.get("dest")
        if project is not None:
            folder = target_folder(project, agent, dest, "lock target destination")
        else:
            folder = user_target_folder(agent, dest, (expected or {}).get(agent))
        digest = rec.get("sha256")
        if not isinstance(digest, str) or not digest.strip():
            if need_digest:
                raise ValueError(f"lock target {agent!r} has no sha256, so its copy cannot be told from an edited one; reinstall the skill with `--force`, which records it")
            digest = ""
        out[agent] = (str(dest), folder, digest)
    return out


def bad_skill_name(name: object) -> bool:
    """A key of the lock's `skills` that is not one plain folder name (a `/`, `\\`, `..`, `:` or drive): joined to a skills
    folder it would name a place outside it, so verify and uninstall refuse it."""
    return not plain_name(name)


def target_records(copies: dict[str, tuple[str, Path, str]]) -> dict | None:
    """The `targets` object for a lock entry; None when the skill has only the primary harness's copy (the older form, no key)."""
    if set(copies) == {primary_id()}:
        return None
    return {agent: {"dest": dest, "sha256": digest} for agent, (dest, _, digest) in sorted(copies.items())}
