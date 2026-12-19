#!/usr/bin/env python3
"""Check that the skills pinned in a project still match their lock file (Python 3.9+, standard library only).

Works offline and without a clone of the skill repository: it recomputes the content hash of every copy the lock
records and compares it with <project>/.agents/skills.lock.json, the file written by the skill repository's
`install.py project`. A lock entry with `targets` lists each copy as {harness id: {dest, sha256}}; every recorded copy is
checked at its project-relative `dest` (a destination that is absolute, rooted, a network path or leaves the project,
also through a link, is a failure), and an entry pinned for one harness only needs no folder of another. An entry without
`targets` is the older form: one copy in the folder of the lock's primary harness. That folder, and which folders may be
a link to a shared folder, come from the lock's `harnesses` section (the facts `install.py` copied from its registry).
A lock without that section is an older pin (before v0.6.0): the built-in folder `.agents/skills` is used for it, and the
output says so. In every folder that holds a recorded copy a skill folder that no entry lists fails, so the project's own
skills in another harness's folder are not left unguarded by a broad scanner exclude: pass `--allow-unlocked FOLDER` for
them and keep them out of the scanners' exclude lists (`--list-pinned` prints the folders to exclude). Use it as a
pre-commit hook so a hand edit of a pinned skill is caught; change a skill upstream and re-pin instead. Whether the pin
is the newest version needs the network and is checked when skills are updated, not here. `check_targets.py` in the same
folder also checks the generated instruction files, the size caps and the harness facts.

The hash is the same as install.py's: every file under the skill folder (skipping __pycache__, .git, .DS_Store,
.pytest_cache and *.pyc), sorted by relative POSIX path, CRLF normalised to LF for text files, each fed as
`path NUL bytes NUL` into SHA-256.

Exit status: 0 every locked skill matches, 1 mismatch, missing or unlocked skill, 2 no lock file or usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Set

SKIP_NAMES = {"__pycache__", ".git", ".DS_Store", ".pytest_cache"}
LOCK_REL = ".agents/skills.lock.json"  # where the lock lives in a project; found before any harness fact is known
OLDER_PIN_FOLDER = ".agents/skills"  # built-in fallback, used only for a lock with no `harnesses` section (a pin older than v0.6.0)
OLDER_PIN_NOTE = f"note: the lock has no `harnesses` section (a pin older than v0.6.0); using the built-in folder {OLDER_PIN_FOLDER} for entries without `targets`. Re-pin with install.py project --force to record the harness facts"


class Copy(NamedTuple):
    """One recorded copy of a pinned skill: where it is and the hashes the lock gives for it."""

    name: str
    harness: Optional[str]  # the harness id, when the lock names it
    where: str  # project-relative skills folder, `/` separators
    folder: Path  # the copy
    digest: str  # the hash the target record gives
    source: str  # the hash of the skill the entry records (`sha256` of the entry)


def tree_hash(folder: Path) -> str:
    files = {
        p.relative_to(folder).as_posix(): p
        for p in folder.rglob("*")
        if p.is_file() and not (set(p.relative_to(folder).parts) & SKIP_NAMES) and p.suffix != ".pyc"
    }
    h = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel].read_bytes()
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def plain(text: object) -> Optional[str]:
    """A folder text with `/` separators and no empty or `.` parts, or None when it is empty or not a text."""
    if not isinstance(text, str) or not text.strip():
        return None
    parts = [p for p in text.strip().replace("\\", "/").split("/") if p not in ("", ".")]
    return "/".join(parts) or None


def harness_records(lock: dict) -> Optional[Dict[str, dict]]:
    """The facts the lock records per harness, or None for an older pin that has none."""
    found = lock.get("harnesses")
    if isinstance(found, dict) and found:
        return {k: v for k, v in found.items() if isinstance(v, dict)}
    return None


def project_folder_of(record: dict) -> Optional[str]:
    skills = record.get("skills")
    return plain(skills.get("project")) if isinstance(skills, dict) else None


def primary_of(lock: dict) -> "tuple[Optional[str], Optional[str]]":
    """(harness id, project folder) of the primary harness: the owner of an entry without `targets`. (None, the built-in
    folder) for an older pin, (None, None) when the lock records harnesses but no primary one."""
    records = harness_records(lock)
    if records is None:
        return None, OLDER_PIN_FOLDER
    for hid, record in records.items():
        if record.get("primary") is True:
            return hid, project_folder_of(record)
    return None, None


def link_folders(lock: dict) -> Set[str]:
    """The project folders that may be a link or junction to a shared folder (`skills.link_allowed` in the facts)."""
    records = harness_records(lock)
    if records is None:
        return {OLDER_PIN_FOLDER}
    out: Set[str] = set()
    for record in records.values():
        skills = record.get("skills")
        folder = project_folder_of(record)
        if folder and isinstance(skills, dict) and skills.get("link_allowed") is True:
            out.add(folder)
    return out


def safe_dest(root: Path, dest: object, links: Optional[Set[str]] = None) -> Optional[str]:
    """The project-relative text of a lock destination with `/` separators, or None when it is not a plain folder below
    the project: empty, rooted (`/x`, `\\x`), a network path (`//host/x`, `\\\\host\\x`), a drive or `:`, `~`, `..`, or
    a folder that resolves (a link, a junction) outside the project. A folder in `links` (the folder of a harness whose
    facts say `link_allowed`, `.agents/skills` for omp) is taken as written, as `install.py` does, because a link to a
    shared folder there has always worked."""
    if not isinstance(dest, str) or not dest.strip():
        return None
    text = dest.strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if text.startswith(("/", "~")) or ":" in text or ".." in parts or not parts:
        return None
    text = "/".join(parts)
    if text not in (links or set()):
        try:
            (root / text).resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            return None
    return text


def copies_of(root: Path, name: str, entry: dict, problems: List[str], lock: Optional[dict] = None) -> List[Copy]:
    """The copies a lock entry records: its `targets`, or one copy in the primary harness's folder (an older entry)."""
    lock = lock or {}
    links = link_folders(lock)
    source = str(entry.get("sha256") or "")
    targets = entry.get("targets")
    if targets is None:
        hid, folder = primary_of(lock)
        if folder is None:
            problems.append(f"{name}: the entry has no `targets` and the lock records no primary harness, so the folder of its copy is unknown")
            return []
        return [Copy(name, hid, folder, root / folder / name, source, source)]
    out: List[Copy] = []
    if not isinstance(targets, dict) or not targets:
        problems.append(f"{name}: lock entry has no usable targets")
        return out
    for agent, record in sorted(targets.items()):
        dest = safe_dest(root, record.get("dest") if isinstance(record, dict) else None, links)
        if dest is None:
            problems.append(f"{name}: lock target {agent!r} has an unsafe destination {record.get('dest') if isinstance(record, dict) else record!r}")
            continue
        out.append(Copy(name, agent, dest, root / dest / name, str(record.get("sha256") or ""), source))
    return out


def read_lock(root: Path) -> "tuple[Optional[dict], Optional[str]]":
    """(the lock, None) or (None, the reason it cannot be used) for the project at `root`."""
    lock_path = root / LOCK_REL
    if not lock_path.is_file():
        return None, f"{lock_path} not found; pin skills with the skill repository's `install.py project`"
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot read {lock_path}: {exc}"
    if not isinstance(lock, dict) or not isinstance(lock.get("skills", {}), dict):
        return None, f"{lock_path} is not a skills lock (expected an object with `skills`)"
    return lock, None


def check_copies(root: Path, lock: dict, problems: List[str], allow_unlocked: Optional[Set[str]] = None, hashes: bool = True) -> Dict[str, Set[str]]:
    """Check every recorded copy against its record and look for skill folders the lock does not list. Adds one line per
    problem to `problems`; returns the skills folder -> names pinned in it. `allow_unlocked`: None checks every folder, an
    empty set none, otherwise only the folders not in it. `hashes` False only collects the folders."""
    primary_folder = primary_of(lock)[1]
    pinned: Dict[str, Set[str]] = {primary_folder: set()} if primary_folder else {}
    for name, entry in sorted(lock.get("skills", {}).items()):
        for copy in copies_of(root, name, entry if isinstance(entry, dict) else {}, problems, lock):
            pinned.setdefault(copy.where, set()).add(name)
            if not hashes:
                continue
            if not (copy.folder / "SKILL.md").is_file():
                problems.append(f"{name}: locked but missing from {copy.folder.parent}")
            elif copy.digest and tree_hash(copy.folder) != copy.digest:
                problems.append(f"{name}: content differs from the lock in {copy.where} (hand edit?); change the skill upstream and re-pin")
    if not hashes:
        return pinned
    for where, names in sorted(pinned.items()):
        skills_dir = root / where
        if (allow_unlocked is not None and (not allow_unlocked or where in allow_unlocked)) or not skills_dir.is_dir():
            continue
        for folder in sorted(skills_dir.iterdir()):
            if (folder / "SKILL.md").is_file() and folder.name not in names:
                problems.append(f"{where}/{folder.name}: present but not in the lock; pin it with install.py project, or if it is the project's own skill pass --allow-unlocked {where} (its files are then not excluded from the scanners)")
    return pinned


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--project", type=Path, default=Path("."), help="project root (default: current folder)")
    p.add_argument("--allow-unlocked", nargs="*", metavar="FOLDER", default=None,
                   help="do not fail on skill folders missing from the lock: in every skills folder, or only in the given project-relative FOLDERs (for example .claude/skills, where the project keeps skills of its own)")
    p.add_argument("--list-pinned", action="store_true", help="print the project-relative folder of every pinned copy, one per line (for the exclude lists of the secret and guardrail scanners), and exit")
    a = p.parse_args()

    root = a.project.resolve()
    lock, error = read_lock(root)
    if lock is None:
        print(f"error: {error}", file=sys.stderr)
        return 2

    problems: List[str] = []
    allowed = None if a.allow_unlocked is None else {x.strip().replace("\\", "/").strip("/") for x in a.allow_unlocked}
    pinned = check_copies(root, lock, problems, allowed, hashes=not a.list_pinned)
    older = harness_records(lock) is None
    if a.list_pinned:
        if older:
            print(OLDER_PIN_NOTE, file=sys.stderr)
        for where, names in sorted(pinned.items()):
            for name in sorted(names):
                print(f"{where}/{name}")
        return 1 if problems else 0
    if older:
        print(OLDER_PIN_NOTE)
    for line in problems:
        print(f"FAIL {line}")
    if problems:
        return 1
    print(f"skills lock ok: {len(lock.get('skills', {}))} skill(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
