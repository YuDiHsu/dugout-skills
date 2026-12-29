"""The commands `user` and `project`: everything is planned and checked before anything is written."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import source
from .core import fail, say
from .files import folder_key, remove, same_folder, tree_hash
from .folders import agent_folders, default_dest, project_of, resolve_dirs, target_folder
from .lock import load_lock, lock_harnesses, lock_registry, locked_targets, locked_vendor, target_records, write_lock
from .registry import facts, harness_ids, primary_id, project_dest, wanted_agents
from .source import Skill, copy_skill, discover, same_source, select, source_hash
from .vendor import VendorPlan, apply_vendor, parse_vendor_dest, plan_vendor


class SkillPlan:
    """What an install does to one skill's copies and vendored files, decided before anything is written."""

    def __init__(self, skill: "Skill", digest: str) -> None:
        self.skill = skill
        self.digest = digest
        self.acts: list[tuple[str, Path, str]] = []  # (agent, skills folder, install|replace|unchanged|conflict|shared)
        self.dests: dict[str, str] = {}  # agent -> the destination text the lock will record, known before anything is copied
        self.vendor: VendorPlan | None = None
        self.problems: list[str] = []

    @property
    def conflict(self) -> bool:
        return bool(self.problems) or any(act == "conflict" for _, _, act in self.acts)


def can_pin(info: dict, required: bool) -> bool:
    """Whether the lock can name the commit it installs from. A problem is an error and stops the command when that is
    `required`, else a warning."""
    problems = []
    if info["commit"] is None:
        problems.append("this repository has no commit yet (or git is missing), so the lock cannot record a commit")
    if info["dirty"]:
        problems.append("the skills in this repository have uncommitted changes, so the lock would not describe what is installed")
    if problems and required:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        print("commit the repository first, or pass --allow-uncommitted to pin anyway (the lock then records commit null/dirty).", file=sys.stderr)
        return False
    for p in problems:
        print(f"warning: {p}", file=sys.stderr)
    return True


def claimed_files(project: Path | None, lock: dict) -> dict[str, str]:
    """The vendored files the lock already gives to a skill."""
    claimed: dict[str, str] = {}  # vendored file (case folded where the system folds it) -> the skill that owns it
    for name, entry in lock.get("skills", {}).items():
        try:
            known = locked_vendor(project, entry) if project is not None else None
        except ValueError:
            continue  # reported for that skill when it is planned
        if known:
            for fname in known[2]:
                claimed[os.path.normcase(f"{known[0]}/{fname}")] = name
    return claimed


def plan_copies(s: Skill, project: Path | None, lock: dict, dest_dir: Path, folders: dict[str, Path], requested: list[str], force: bool) -> SkillPlan:
    """Plan the copies of one skill, one for each harness asked for or already recorded. Writes nothing."""
    sp = SkillPlan(s, source_hash(s))
    entry = lock.get("skills", {}).get(s.name)
    recorded: dict[str, tuple[str, Path, str]] = {}
    try:
        recorded = locked_targets(project, entry, dest_dir, folders, need_digest=False)
    except ValueError as exc:
        fail(f"{s.name}: lock target entry: {exc}")
    planned: set[str] = set()  # folders already planned: harnesses that share one get one copy
    for agent in harness_ids():  # an agent already recorded for this skill is refreshed whatever --agent says
        if agent not in requested and agent not in recorded:
            continue
        folder = folders[agent]
        if agent in recorded and not same_folder(recorded[agent][1], folder):
            if agent in requested:
                sp.problems.append(f"{s.name} has its {agent} copy in {recorded[agent][0]!r}, not {default_dest(agent, folder, project)!r}; run `uninstall --agent {agent}` for it first to move it")
            folder = recorded[agent][1]
        sp.dests[agent] = recorded[agent][0] if agent in recorded else default_dest(agent, folder, project)
        target = folder / s.name
        if folder_key(folder) in planned:
            sp.acts.append((agent, folder, "shared"))
            continue
        planned.add(folder_key(folder))
        if target.is_symlink() or target.exists():
            same = not target.is_symlink() and target.is_dir() and tree_hash(target) == sp.digest
            act = "unchanged" if same else ("replace" if force else "conflict")
        else:
            act = "install"
        sp.acts.append((agent, folder, act))
    return sp


def report_plans(plans: list[SkillPlan], dry_run: bool) -> int:
    """Print what the plans do and what stops them; returns the number of skills in conflict."""
    conflicts = sum(1 for sp in plans if sp.conflict)
    prefix = "dry-run " if dry_run else ""
    for sp in plans:
        for agent, folder, act in sp.acts:
            shown = f"{sp.skill.rel} -> {folder / sp.skill.name}"
            if sp.problems or act == "conflict":
                note = "  (differs from the source; use --force to overwrite)" if act == "conflict" and not sp.problems else ""
                say(f"{prefix}conflict", f"{shown}{note}")
            elif sp.conflict:
                say(f"{prefix}blocked", f"{shown}  (another copy of this skill is in conflict; nothing changed)")
            else:
                say(f"{prefix}{act}", shown + (f"  ({agent} reads this same copy)" if act == "shared" else ""))
        vp = sp.vendor
        if vp is not None and vp.skipped:
            say(f"{prefix}vendor", vp.skipped)
        if vp is not None and not sp.conflict:  # a skill in conflict does none of them
            for op, name, _src, detail in vp.ops:
                say(f"{prefix}vendor {op}", f"{vp.dest}/{name}" + (f"  ({detail})" if detail else ""))
    for sp in plans:
        for problem in sp.problems:
            print(f"error: {'vendor: ' if sp.vendor is not None and problem in sp.vendor.problems else ''}{problem}", file=sys.stderr)
    if conflicts:
        if any(sp.problems for sp in plans):
            print(f"{conflicts} skill(s) cannot be installed (see the errors above); nothing was changed for them.", file=sys.stderr)
        else:
            print(f"{conflicts} skill(s) already exist with different content; nothing was changed for them. Re-run with --force to overwrite.", file=sys.stderr)
    return conflicts


def apply_plans(plans: list[SkillPlan]) -> None:
    """Write the copies and vendored files of every skill without a conflict."""
    for sp in plans:
        if sp.conflict:
            continue
        for agent, folder, act in sp.acts:
            target = folder / sp.skill.name
            if act in ("install", "replace"):
                folder.mkdir(parents=True, exist_ok=True)
                if act == "replace":
                    remove(target)
                copy_skill(sp.skill, target)
        if sp.vendor is not None and sp.vendor.folder is not None:
            apply_vendor(sp.vendor)


def record_plans(plans: list[SkillPlan], lock: dict, lock_path: Path, info: dict) -> None:
    """Write the lock: its entries, with those of the skills just installed replaced."""
    entries = dict(lock.get("skills", {}))
    old_source = lock.get("source")
    if entries and old_source is not None and not same_source(old_source, info["source"]):
        print(f"[lock] warning: taking over {lock_path} from source {old_source}; keeping its entries, which still describe what is installed: {', '.join(sorted(entries))}", file=sys.stderr)
    for sp in plans:
        if sp.conflict:
            continue
        entries[sp.skill.name] = {"path": sp.skill.rel, "commit": info["commit"], "sha256": sp.digest}
        vendor = sp.vendor.entry() if sp.vendor is not None else None
        if vendor:
            entries[sp.skill.name]["vendor"] = vendor
        copies = {agent: (sp.dests[agent], folder, sp.digest) for agent, folder, _ in sp.acts}
        records = target_records(copies)
        if records:
            entries[sp.skill.name]["targets"] = records
    if any(not sp.conflict for sp in plans):
        entries = dict(sorted(entries.items()))
        write_lock(lock_path, {"source": info["source"], "commit": info["commit"], "dirty": info["dirty"], "registry": lock_registry(), "harnesses": lock_harnesses(entries), "skills": entries})
        say("lock", f"wrote {lock_path}")


def print_instruction_hints(requested: list[str]) -> None:
    """Say how a harness that does not read AGENTS.md as it is gets its instruction file."""
    for agent in requested:
        h = facts(agent)
        if h["instructions"]["generate"] == "import-only":
            name, file, md = h["name"], h["instructions"]["file"], h["instructions"]["agents_md"]
            since = f" (from version {md['since']})" if md["since"] else ""
            reads = f"{name} reads AGENTS.md itself{since} only while no {file} exists" if md["native"] else f"{name} does not read AGENTS.md"
            print(f"\n{reads}. To keep AGENTS.md the one source, generate import-only {file} files with the writing-agents-md skill (`compile_claude_md.py build --harness {agent}`; INSTALL.md, section 7).")


def cmd_install(args: argparse.Namespace, mode: str) -> int:
    skills = select(discover(), args.select)
    dest_dir, lock_path = resolve_dirs(args)
    info = source.git_info()
    pinned = mode == "project"
    if not can_pin(info, pinned and not args.allow_uncommitted):
        return 2

    lock = load_lock(lock_path)
    if lock and lock.get("source") is not None and not same_source(lock["source"], info["source"]) and not args.force:
        fail(f"{lock_path} belongs to another source ({lock.get('source')}); pass --force to take it over")

    project = project_of(args) if pinned else None
    wanted = parse_vendor_dest(getattr(args, "vendor_dest", None), discover()) if pinned else {}
    if not pinned and getattr(args, "vendor_dest", None):
        fail("--vendor-dest applies to `project` only: vendored files belong to one project")
    adopt = bool(getattr(args, "adopt", False))
    requested = wanted_agents(getattr(args, "agent", None))
    folders = agent_folders(args)
    if project is not None:  # every folder this command will write is checked before anything is planned or written
        for agent in requested:
            try:
                target_folder(project, agent, project_dest(agent), f"{agent} skills folder")
            except ValueError as exc:
                fail(f"{exc}; nothing was written. Replace the link with a real folder inside the project, or install with --agent {primary_id()}")
    claimed = claimed_files(project, lock)

    plans: list[SkillPlan] = []
    for s in skills:
        sp = plan_copies(s, project, lock, dest_dir, folders, requested, args.force)
        if project is not None and not sp.conflict:
            sp.vendor = plan_vendor(s, project, wanted.get(s.name), lock, claimed, adopt, args.force)
            if sp.vendor is not None:
                sp.problems += sp.vendor.problems
        plans.append(sp)

    conflicts = report_plans(plans, args.dry_run)

    if not args.dry_run:
        apply_plans(plans)
        record_plans(plans, lock, lock_path, info)
    else:
        say("dry-run lock", f"would write {lock_path} (source {info['source']}, commit {info['commit']})")

    if project is not None and args.scaffold_adapters:
        scaffold(project, [sp.skill for sp in plans if not sp.conflict], args.dry_run)
    if pinned and not args.dry_run:
        print("\nNext: register each skill in the nearest AGENTS.md covering the paths it acts on (root only for repository-wide skills) and fill its adapter (see INSTALL.md, step 'Adapters').")
    if not args.dry_run:
        print_instruction_hints(requested)
    return 1 if conflicts else 0


def scaffold(project: Path, skills: list[Skill], dry: bool) -> None:
    lines = []
    for s in skills:
        template = s.path / "assets" / "adapter-template.md"
        adapter = project / ".agents" / "adapters" / s.name / "adapter.md"
        if adapter.exists():
            say("adapter", f"{adapter} exists; left alone")
        elif template.is_file():
            say("dry-run adapter" if dry else "adapter", f"{'would create' if dry else 'created'} {adapter} from the template")
            if not dry:
                adapter.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(template, adapter)
        lines.append(f"- `{s.name}`: <project-specific trigger>. Adapter: `.agents/adapters/{s.name}/adapter.md`.")
    if lines:
        print("\nEntries to add, each to the nearest AGENTS.md covering the paths the skill acts on (PRINCIPLES §3.1):\n" + "\n".join(lines))
