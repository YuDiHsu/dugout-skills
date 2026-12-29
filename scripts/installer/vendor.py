"""Vendored files: the files a skill's vendor.json lists, which the using project holds itself."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .core import SKIP_NAMES, fail
from .files import file_hash, safe_rel, same_path
from .folders import vendor_folder
from .lock import locked_vendor
from .source import Skill

VENDOR_MANIFEST = "vendor.json"


def read_vendor_manifest(skill_dir: Path) -> dict[str, Path]:
    """The files a skill vendors, as {destination file name: source path}; {} when it has no vendor.json.

    Raises ValueError for a malformed manifest, a path that is unsafe or leaves the skill folder, a missing file or a
    file name used twice (the destination folder is flat)."""
    manifest = skill_dir / VENDOR_MANIFEST
    if not manifest.is_file():
        return {}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{VENDOR_MANIFEST}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or set(data) != {"files"} or not isinstance(data["files"], list) or not data["files"]:
        raise ValueError(f'{VENDOR_MANIFEST}: expected {{"files": ["scripts/x.py", ...]}} with at least one file and no other key')
    base = skill_dir.resolve()
    out: dict[str, Path] = {}
    for raw in data["files"]:
        rel = safe_rel(raw, f"{VENDOR_MANIFEST} file")
        src = skill_dir / rel
        try:
            src.resolve().relative_to(base)
        except ValueError:
            raise ValueError(f"{VENDOR_MANIFEST} file {raw!r} leaves the skill folder") from None
        if not src.is_file():
            raise ValueError(f"{VENDOR_MANIFEST} file {raw!r} does not exist in the skill")
        name = rel.rsplit("/", 1)[-1]
        if rel == "SKILL.md" or name in SKIP_NAMES or name.endswith(".pyc"):
            raise ValueError(f"{VENDOR_MANIFEST} file {raw!r} cannot be vendored")
        if name in out:
            raise ValueError(f"{VENDOR_MANIFEST}: two files are named {name!r}; the destination folder is flat")
        out[name] = src
    return out


def read_vendor_files(skill: "Skill") -> dict[str, Path]:
    try:
        return read_vendor_manifest(skill.path)
    except ValueError as exc:
        fail(f"{skill.rel}: {exc}")
        return {}


def parse_vendor_dest(values: list[str] | None, skills: list["Skill"]) -> dict[str, str]:
    """`--vendor-dest SKILL=FOLDER` (repeatable) to {skill: normalised folder}; exits 2 on a usage error."""
    out: dict[str, str] = {}
    for raw in values or []:
        name, sep, folder = raw.partition("=")
        name = name.strip()
        chosen = next((s for s in skills if s.name == name), None)
        if not sep or chosen is None:
            fail(f"--vendor-dest {raw!r}: expected SKILL=FOLDER with the name of a skill of this repository")
        if not read_vendor_files(chosen):
            fail(f"--vendor-dest: {name} ships no {VENDOR_MANIFEST}, so it has nothing to vendor")
        try:
            out[name] = safe_rel(folder, f"--vendor-dest {name}")
        except ValueError as exc:
            fail(str(exc))
    return out


class VendorPlan:
    """What an install does to one skill's vendored files, decided before anything is written."""

    def __init__(self, dest: str | None, folder: Path | None) -> None:
        self.dest = dest
        self.folder = folder
        self.ops: list[tuple[str, str, Path | None, str]] = []  # (op, file name, source, note)
        self.problems: list[str] = []
        self.files: dict[str, str] = {}  # the lock's record after the install: name -> hash
        self.skipped = ""

    def entry(self) -> dict | None:
        return {"dest": self.dest, "files": dict(sorted(self.files.items()))} if self.files and self.dest else None


def plan_vendor(skill: "Skill", project: Path, wanted: str | None, lock: dict, claimed: dict[str, str], adopt: bool, force: bool) -> VendorPlan | None:
    """Plan the vendored files of one skill; None when it neither ships files nor has any recorded.

    Overwrites and deletes only files the previous lock entry lists; any other file at the destination is a problem."""
    try:
        manifest = read_vendor_manifest(skill.path)
    except ValueError as exc:
        plan = VendorPlan(None, None)
        plan.problems.append(f"{skill.name}: {exc}")
        return plan
    plan = VendorPlan(None, None)
    try:
        prev = locked_vendor(project, lock.get("skills", {}).get(skill.name))
        if not manifest and prev is None:
            return None
        prev_dest, prev_files = (prev[0], prev[2]) if prev else (None, {})
        if prev_dest and wanted and not same_path(wanted, prev_dest):  # the lock's spelling is kept
            raise ValueError(f"{skill.name} is vendored in {prev_dest!r}; run `uninstall --project` for it first to move it to {wanted!r} (files are removed only when unedited)")
        dest = prev_dest or wanted
        folder = vendor_folder(project, dest) if dest else None
    except ValueError as exc:
        plan.problems.append(f"{skill.name}: {exc}")
        return plan
    if not dest or folder is None:
        plan.skipped = f"{skill.name} ships files for the project ({', '.join(sorted(manifest))}) but no folder was given; pass --vendor-dest {skill.name}=<folder> to vendor them"
        return plan
    plan.dest, plan.folder = dest, folder

    for name, src in sorted(manifest.items()):
        target = folder / name
        shown = f"{dest}/{name}"
        new = file_hash(src)
        owner = claimed.get(os.path.normcase(shown))
        if owner and owner != skill.name:
            plan.problems.append(f"{shown} is already vendored by {owner}; two skills cannot ship the same file name into one folder")
            continue
        claimed[os.path.normcase(shown)] = skill.name
        plan.files[name] = new
        if target.is_dir() and not target.is_symlink():
            plan.problems.append(f"{shown} is a folder; the install needs a file there")
        elif not (target.is_symlink() or target.exists()):
            plan.ops.append(("write", name, src, "new" if name not in prev_files else "restored (it was missing)"))
        else:
            current = file_hash(target) if target.is_file() else ""
            if name in prev_files:
                if current == new:
                    plan.ops.append(("unchanged", name, src, ""))
                elif current == prev_files[name] or force:
                    plan.ops.append(("update", name, src, "" if current == prev_files[name] else "local edit overwritten (--force)"))
                else:
                    plan.problems.append(f"{shown} was edited after the last install, so it is not overwritten; move the change into the skill upstream, or re-run with --force to discard it")
            elif adopt:
                plan.ops.append(("adopt", name, src, "identical to the pinned version" if current == new else "DIFFERS from the pinned version and is overwritten"))
            else:
                plan.problems.append(
                    f"{shown} exists but the lock does not list it as installed by this tool, so it is not overwritten. "
                    f"If it is an older hand-made copy of {skill.name}'s file, read the difference and re-run with --adopt to take over the files named in {VENDOR_MANIFEST} "
                    "(each is replaced by the pinned version and managed by the lock from then on); otherwise pick another folder with --vendor-dest"
                )
    for name, old in sorted(prev_files.items()):
        if name in manifest:
            continue
        target = folder / name
        shown = f"{dest}/{name}"
        if not (target.is_symlink() or target.exists()):
            plan.ops.append(("forget", name, None, "already gone"))
        elif target.is_file() and (file_hash(target) == old or force):
            plan.ops.append(("delete", name, None, "no longer shipped"))
        else:
            plan.problems.append(f"{shown} is no longer shipped but was edited after install, so it is not deleted; remove it yourself or re-run with --force")
    return plan


def apply_vendor(plan: VendorPlan) -> None:
    assert plan.folder is not None
    for op, name, src, _ in plan.ops:
        target = plan.folder / name
        if op in ("write", "update", "adopt") and src is not None:
            plan.folder.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                target.unlink()
            shutil.copyfile(src, target)
        elif op == "delete":
            target.unlink()
