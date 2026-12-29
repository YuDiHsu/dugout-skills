"""The command `verify`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import source
from .files import file_hash, folder_key, tree_hash
from .folders import agent_folders, project_of, resolve_dirs
from .lock import bad_skill_name, load_lock, lock_facts, locked_targets, locked_vendor
from .registry import harness_ids, primary_id
from .source import discover, front_matter_name, select, source_hash
from .vendor import read_vendor_manifest


def verify_vendor(project: Path, pinned_copies: dict[str, Path], locked: dict, errors: list[str], warns: list[str]) -> int:
    """Check the vendored copies against the lock and the pinned skill (`pinned_copies`: skill name to one installed
    copy of it). Returns the number of files checked."""
    checked = 0
    for name, entry in sorted(locked.items()):
        pinned = pinned_copies.get(name)
        try:
            shipped = read_vendor_manifest(pinned) if pinned is not None and pinned.is_dir() else {}
        except ValueError as exc:
            errors.append(f"{name}: pinned skill: {exc}")
            continue
        try:
            record = locked_vendor(project, entry)
        except ValueError as exc:
            errors.append(f"{name}: lock vendor entry: {exc}")
            continue
        if record is None:
            if shipped:
                warns.append(f"{name} ships files for the project ({', '.join(sorted(shipped))}) that were not vendored; install with --vendor-dest {name}=<folder> if the project needs them")
            continue
        dest, folder, files = record
        for fname, want in sorted(files.items()):
            shown = f"{dest}/{fname}"
            path = folder / fname
            checked += 1
            if fname not in shipped:
                errors.append(f"{shown}: extra managed file, the pinned {name} no longer ships it; remove it and update the lock (`project --force`, or `uninstall --project --select {name}`)")
            if not path.is_file():
                errors.append(f"{shown}: missing (vendored from {name}); reinstall with `project --force`")
                continue
            if file_hash(path) != want:
                errors.append(f"{shown}: differs from the pinned version (edited after install); never edit a copy: fix {name} upstream and re-pin, or restore it with `project --force`")
            elif fname in shipped and file_hash(shipped[fname]) != want:
                errors.append(f"{shown}: the lock does not match the pinned {name} copy; re-run `project --force`")
        for fname in sorted(set(shipped) - set(files)):
            errors.append(f"{dest}/{fname}: shipped by the pinned {name} but not in the lock; re-run `project --force`")
    return checked


def cmd_verify(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    project = project_of(args)
    errors: list[str] = []
    warns: list[str] = []
    lock = load_lock(lock_path)
    locked = dict(lock.get("skills", {}))
    for name in sorted(n for n in locked if bad_skill_name(n)):  # never joined to a folder: it could name a place outside it
        errors.append(f"lock skill name {name!r} is not a plain folder name (a `/`, `\\`, `..`, `:` or drive); remove that entry from {lock_path} by hand")
        del locked[name]
    copies: dict[str, dict[str, tuple[str, Path, str]]] = {}  # skill -> agent -> (destination text, folder, sha256)
    for name, entry in sorted(locked.items()):
        try:
            copies[name] = locked_targets(project, entry, dest_dir, agent_folders(args))
        except ValueError as exc:
            errors.append(f"{name}: lock target entry: {exc}")
    primary = primary_id()
    # every skills folder to list: the primary harness's folder when it exists, and each folder a lock entry records a copy in
    scan: dict[str, tuple[str, Path]] = {}
    if dest_dir.is_dir():
        scan[folder_key(dest_dir)] = (primary, dest_dir)
    for recs in copies.values():
        for agent, (_, folder, _) in recs.items():
            if folder.is_dir():
                scan.setdefault(folder_key(folder), (agent, folder))
    if not scan:
        print(f"error: skills folder {dest_dir} does not exist", file=sys.stderr)
        for problem in errors:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    repo_skills = {s.name: s for s in discover()} if source.PRINCIPLES.is_file() else {}
    found: dict[str, str] = {}  # skill name -> status, in any scanned folder
    present: set[tuple[str, str]] = set()  # (folder key, skill name)
    for key, (agent, folder) in scan.items():
        for child in sorted(folder.iterdir()):
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            name = front_matter_name(skill_md)
            status = "ok"
            h = tree_hash(child.resolve()) if child.exists() else "-"
            records = [rec for rec in copies.get(child.name, {}).values() if folder_key(rec[1]) == key]
            record = records[0] if records else None
            if agent != primary and not record:
                # another harness's folder (Claude Code's, for one) also holds the project's own skills, whose `name` is optional there
                print(f"{'ok':<14} {child.name:<40} {h[:12]}  unmanaged ({agent})")
                continue
            if name != child.name:
                status = "NAME MISMATCH"
                errors.append(f"{child}: front-matter name {name!r} does not equal the folder name {child.name!r}")
            if record:
                if any(r[2] and r[2] != h for r in records) and not child.is_symlink():
                    status = "MODIFIED"
                    errors.append(f"{child}: content differs from the lock (modified after install); reinstall with --force or restore it")
                if args.against_source and child.name in repo_skills and source_hash(repo_skills[child.name]) != h:
                    warns.append(f"{child}: differs from this repository's current version; update it")
            if status != "ok" or child.name not in found:
                found[child.name] = status
            present.add((key, child.name))
            origin = ("locked" if record else "unmanaged") + (f" ({agent})" if agent != primary else "")
            print(f"{status:<14} {child.name:<40} {h[:12]}  {origin}")
    pinned_copies: dict[str, Path] = {}
    for name, recs in copies.items():
        for _, folder, _ in recs.values():
            if (folder / name / "SKILL.md").is_file():
                pinned_copies[name] = folder / name
                break
    vendored = verify_vendor(lock_path.parent.parent, pinned_copies, locked, errors, warns)
    if not found:
        errors.append(f"no skills found in {', '.join(str(f) for _, f in scan.values())} (expected <name>/SKILL.md folders)")
    for name, recs in copies.items():
        for folder in {folder_key(f): f for _, (_, f, _) in sorted(recs.items())}.values():
            if (folder_key(folder), name) not in present:
                errors.append(f"locked skill {name!r} is missing from {folder}")
    if args.select is not None:
        for s in select(list(repo_skills.values()), args.select):
            if s.name not in found:
                errors.append(f"expected skill {s.name!r} is not installed in {', '.join(str(f) for _, f in scan.values())}")
    recorded = lock.get("harnesses")
    if args.against_source and isinstance(recorded, dict):
        for hid, rec in sorted(recorded.items()):
            if hid in harness_ids() and rec != lock_facts(hid):
                warns.append(f"the lock's facts about harness {hid!r} differ from this repository's registry; re-pin with `project --force`")
    for w in warns:
        print(f"warning: {w}", file=sys.stderr)
    if errors:
        print("verification failed:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    print(f"verification passed: {len(found)} skill(s) in {', '.join(str(f) for _, f in scan.values())}" + (f", {vendored} vendored file(s)" if vendored else ""))
    return 0
