"""The command `uninstall`: every lock record is checked before anything is removed."""

from __future__ import annotations

import argparse
from pathlib import Path

from .core import fail, say
from .files import file_hash, folder_key, remove, remove_empty, tree_hash
from .folders import agent_folders, project_of, resolve_dirs
from .lock import bad_skill_name, load_lock, lock_harnesses, locked_targets, locked_vendor, target_records, write_lock
from .registry import primary_id, wanted_agents
from .source import Skill, discover, select, source_hash


class Removal:
    """What an uninstall does to one skill's copies, decided before any of them is removed."""

    def __init__(self, name: str, recs: dict[str, tuple[str, Path, str]], folders: dict[str, Path], digests: dict[str, str]) -> None:
        self.name = name
        self.recs = recs  # every copy the lock records
        self.folders = folders  # agent -> the skills folder, for the agents asked for
        self.digests = digests  # agent -> the hash the lock records, "" for a skill it does not list
        self.held: dict[str, str] = {}  # folder key -> the agent whose record still needs its files
        self.released: list[str] = []
        self.present: list[str] = []
        self.missing: list[str] = []
        self.final = False  # no recorded copy remains afterwards


def read_records(names: list[str], locked: dict, lock_path: Path, scope: Path | None, dest_dir: Path, defaults: dict[str, Path]) -> tuple[dict[str, tuple[str, Path, dict[str, str]]], dict[str, dict[str, tuple[str, Path, str]]]]:
    """The vendored files and the copies the lock records for each name; exits when one record is not usable."""
    project = lock_path.parent.parent  # the base of vendored files
    vendored: dict[str, tuple[str, Path, dict[str, str]]] = {}
    copies: dict[str, dict[str, tuple[str, Path, str]]] = {}
    for name in names:  # every lock record is checked before anything is removed
        if bad_skill_name(name):
            fail(f"lock skill name {name!r} is not a plain folder name (a `/`, `\\`, `..`, `:` or drive), so it would name a place outside the skills folder. Nothing was removed; remove that entry from {lock_path} by hand and repeat")
        try:
            record = locked_vendor(project, locked.get(name))
        except ValueError as exc:
            fail(f"{name}: lock vendor entry: {exc}. Nothing was removed; repair that record in the lock by hand (`dest` is a folder inside the project, the keys of `files` are plain file names in it) and repeat")
        if record:
            vendored[name] = record
        try:
            copies[name] = locked_targets(scope, locked.get(name), dest_dir, defaults)
        except ValueError as exc:
            fail(f"{name}: lock target entry: {exc}. Nothing was removed; repair that record in the lock by hand (`dest` is a folder inside the project) and repeat")
    return vendored, copies


def plan_removal(name: str, recs: dict[str, tuple[str, Path, str]], in_lock: bool, only: list[str] | None, defaults: dict[str, Path]) -> Removal | None:
    """Plan the removal of one skill; None when there is nothing to remove or forget."""
    if in_lock and recs:
        agents = [a for a in recs if only is None or a in only]
        folders = {a: recs[a][1] for a in agents}
        digests = {a: recs[a][2] for a in agents}
    else:  # not in the lock: the folders of the agents asked for, the primary harness by default
        agents = only if only is not None else [primary_id()]
        folders = {a: defaults[a] for a in agents}
        digests = {a: "" for a in agents}
    # a folder another harness's record still needs keeps its files: only the record of the asked-for harness goes
    held = {folder_key(rec[1]): a for a, rec in recs.items() if a not in agents} if in_lock else {}
    released = [a for a in agents if folder_key(folders[a]) in held]
    present = [a for a in agents if a not in released and ((folders[a] / name).is_symlink() or (folders[a] / name).exists())]
    # a recorded copy that is already gone (deleted by hand) is forgotten with the entry, whichever agents were asked for
    missing = [a for a in recs if in_lock and not ((recs[a][1] / name).is_symlink() or (recs[a][1] / name).exists())]
    if not present and not missing and not released:
        return None
    r = Removal(name, recs, folders, digests)
    r.held, r.released, r.present, r.missing = held, released, present, missing
    r.final = in_lock and bool(recs) and set(recs) <= set(present) | set(missing)  # no recorded copy remains afterwards
    return r


def refuses(r: Removal, repo: dict[str, Skill], record: tuple[str, Path, dict[str, str]] | None, force: bool) -> bool:
    """Say which copy or vendored file (`record`) is not ours to remove; True when there is one."""
    refuse = False
    for a in r.present:
        target = r.folders[a] / r.name
        h = tree_hash(target.resolve()) if not target.is_symlink() else None
        ours = target.is_symlink() or (bool(r.digests[a]) and r.digests[a] == h) or (r.name in repo and source_hash(repo[r.name]) == h)
        if not ours and not force:
            say("skip", f"{target}: modified or not installed by this repository; pass --force to remove it")
            refuse = True
    if not refuse and r.final and record:
        dest, folder, files = record
        edited = [f"{dest}/{n}" for n, h in sorted(files.items()) if (folder / n).is_file() and file_hash(folder / n) != h]
        if edited and not force:
            copy = r.recs[(r.present or r.missing)[0]][1] / r.name  # every copy may have been deleted by hand
            say("skip", f"{copy}: vendored {', '.join(edited)} was edited; pass --force to remove it with the skill")
            refuse = True
    return refuse


def apply_removal(r: Removal, record: tuple[str, Path, dict[str, str]] | None, dry_run: bool) -> None:
    """Remove the vendored files (`record`) with the last copy, then the copies."""
    if r.final and record:
        dest, folder, files = record
        for fname in sorted(files):
            say("dry-run remove" if dry_run else "remove", f"{dest}/{fname}  (vendored)")
            if not dry_run and (folder / fname).is_file():
                (folder / fname).unlink()
        if not dry_run:
            remove_empty(folder)
    for a in r.missing:
        say("dry-run forget" if dry_run else "forget", f"{r.recs[a][1] / r.name}  (already gone)")
    for a in r.released:
        if a not in r.missing:
            say("dry-run release" if dry_run else "release", f"{r.folders[a] / r.name}  ({a} is no longer recorded; the files stay for {r.held[folder_key(r.folders[a])]})")
    for target in {folder_key(r.folders[a]): r.folders[a] / r.name for a in r.present}.values():  # a shared folder is removed once
        say("dry-run remove" if dry_run else "remove", str(target))
        if not dry_run:
            remove(target)


def update_lock(lock: dict, lock_path: Path, copies: dict[str, dict[str, tuple[str, Path, str]]], removed: dict[str, set[str]]) -> None:
    """Drop what was removed from the lock, and the lock itself when nothing is left in it."""
    locked = lock.get("skills", {})
    for name, gone in removed.items():
        if name not in locked:
            continue
        remaining = {a: rec for a, rec in copies[name].items() if a not in gone}
        if not remaining:
            locked.pop(name, None)
            continue
        records = target_records(remaining)
        if records:
            locked[name]["targets"] = records
        else:
            locked[name].pop("targets", None)
    if locked:
        lock["skills"] = locked
        if isinstance(lock.get("harnesses"), dict):  # a pin made with the registry keeps the facts it recorded, minus harnesses no copy is left for
            lock["harnesses"] = lock_harnesses(locked, lock["harnesses"])
        write_lock(lock_path, lock)
    elif lock_path.exists():
        lock_path.unlink()
        say("lock", f"removed empty {lock_path}")


def cmd_uninstall(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    scope = project_of(args)
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    repo = {s.name: s for s in discover()}
    names = [s.name for s in select(list(repo.values()), args.select)] if args.select is not None else sorted(set(locked) | set(repo))
    only = wanted_agents(args.agent) if getattr(args, "agent", None) else None  # None: every copy the lock records
    defaults = agent_folders(args)  # where a skill the lock does not list would be
    removed: dict[str, set[str]] = {}  # skill -> the agents whose copy was removed
    refused = 0
    vendored, copies = read_records(names, locked, lock_path, scope, dest_dir, defaults)
    for name in names:
        r = plan_removal(name, copies[name], name in locked, only, defaults)
        if r is None:
            continue
        if refuses(r, repo, vendored.get(name), args.force):
            refused += 1
            continue
        apply_removal(r, vendored.get(name), args.dry_run)
        removed[name] = set(r.present) | set(r.missing) | set(r.released)
    if not args.dry_run and locked and removed:
        update_lock(lock, lock_path, copies, removed)
    print(f"{'would remove' if args.dry_run else 'removed'} {len(removed)} skill(s); adapters in projects are never touched")
    return 1 if refused else 0
