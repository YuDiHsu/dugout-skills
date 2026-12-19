#!/usr/bin/env python3
"""Check that the skills pinned in a project still match their lock file (Python 3.9+, standard library only).

Works offline and without a clone of the skill repository: it recomputes the content hash of every folder under
<project>/.agents/skills/ and compares it with <project>/.agents/skills.lock.json, the file written by the skill
repository's `install.py project`. A lock entry with `targets` (a project that also pins for Claude Code) lists each
copy as {agent: {dest, sha256}}; every recorded copy is checked at its project-relative `dest` (a destination that is
absolute or leaves the project is a failure), and an entry installed for Claude Code only needs no `.agents/skills`
folder. Folders in `.agents/skills/` that no entry lists fail; other folders in `.claude/skills/` are the project's own
skills and are not looked at. Use it as a pre-commit hook so a hand edit of a pinned skill is caught; change a
skill upstream and re-pin instead. Whether the pin is the newest version needs the network and is checked when
skills are updated, not here.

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

SKIP_NAMES = {"__pycache__", ".git", ".DS_Store", ".pytest_cache"}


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


def copies_of(root: Path, skills_dir: Path, name: str, entry: dict, problems: list[str]) -> list[tuple[str, Path, str]]:
    """The copies a lock entry records as (where, folder, sha256): the entry's `targets`, or one copy in skills_dir."""
    targets = entry.get("targets")
    if targets is None:
        return [(str(skills_dir.relative_to(root).as_posix()), skills_dir / name, entry.get("sha256") or "")]
    out: list[tuple[str, Path, str]] = []
    if not isinstance(targets, dict) or not targets:
        problems.append(f"{name}: lock entry has no usable targets")
        return out
    for agent, record in sorted(targets.items()):
        dest = record.get("dest") if isinstance(record, dict) else None
        parts = dest.replace("\\", "/").split("/") if isinstance(dest, str) else [".."]
        if not isinstance(dest, str) or not dest.strip() or dest.startswith(("/", "~")) or ":" in dest or ".." in parts:
            problems.append(f"{name}: lock target {agent!r} has an unsafe destination {dest!r}")
            continue
        out.append((dest, root / dest / name, record.get("sha256") or ""))
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--project", type=Path, default=Path("."), help="project root (default: current folder)")
    p.add_argument("--allow-unlocked", action="store_true", help="do not fail on skill folders missing from the lock")
    a = p.parse_args()

    root = a.project.resolve()
    skills_dir = root / ".agents" / "skills"
    lock_path = root / ".agents" / "skills.lock.json"
    if not lock_path.is_file():
        print(f"error: {lock_path} not found; pin skills with the skill repository's `install.py project`", file=sys.stderr)
        return 2
    try:
        locked = json.loads(lock_path.read_text(encoding="utf-8")).get("skills", {})
    except (OSError, ValueError) as exc:
        print(f"error: cannot read {lock_path}: {exc}", file=sys.stderr)
        return 2

    problems: list[str] = []
    for name, entry in sorted(locked.items()):
        for where, folder, digest in copies_of(root, skills_dir, name, entry, problems):
            if not (folder / "SKILL.md").is_file():
                problems.append(f"{name}: locked but missing from {folder.parent}")
            elif digest and tree_hash(folder) != digest:
                problems.append(f"{name}: content differs from the lock in {where} (hand edit?); change the skill upstream and re-pin")
    if not a.allow_unlocked and skills_dir.is_dir():
        for folder in sorted(skills_dir.iterdir()):
            if (folder / "SKILL.md").is_file() and folder.name not in locked:
                problems.append(f"{folder.name}: present but not in the lock; pin it with install.py project")

    for line in problems:
        print(f"FAIL {line}")
    if problems:
        return 1
    print(f"skills lock ok: {len(locked)} skill(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
