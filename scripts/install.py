#!/usr/bin/env python3
"""Install, verify and remove the skills of this repository (Python 3.9+, standard library only; works on Windows,
macOS and Linux).

The repository keeps skills nested under top-level category folders (`<category>/<skill>/`, `<category>/<sub>/<skill>/`,
e.g. `design/<skill>/`, `design/game/<skill>/`). Agent tools scan one level (`<skills dir>/<name>/SKILL.md`), so this
script flattens them: every skill is copied to a folder named after the skill, plus the root PRINCIPLES.md as
`references/PRINCIPLES.md`.

Subcommands
  list                    show the skills in this repository and their groups
  user                    install into the user level: ~/.agents/skills/<name>/  (override with --target)
  project PATH            pin a copy into PATH/.agents/skills/<name>/ and write PATH/.agents/skills.lock.json
  verify                  list installed skills, check front-matter name == folder name and lock hashes
  uninstall               remove installed skills (only ones this tool put there, unless --force)

Vendored files: a skill may ship files the using project must hold itself (scripts its hooks call), listed in the skill's
`vendor.json` (`{"files": ["scripts/x.py", ...]}`; the Agent Skills front matter has no field for it). `project` copies
them, flat, into one folder per skill that the project names (`--vendor-dest SKILL=FOLDER`, kept in the lock), and records
each file's hash per skill in the lock. An update overwrites and deletes only files the previous lock entry lists. A file
already at the destination that the lock does not list is never overwritten: the install fails and names it, and
`--adopt` takes over the files named in vendor.json once. `verify --project` fails on a missing, edited or extra copy.

Selection: --select takes names or groups: `all` (default), a group folder such as `design` (skills directly in it)
or `design/game`, or skill names; several values may be given. Use --dry-run to print what would happen
without writing anything.

Exit status: 0 success, 1 conflict or verification failure, 2 precondition or usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NON_CATEGORY = {"scripts"}
DEFAULT_SOURCE = "https://github.com/YuDiHsu/package-skills.git"
SKIP_NAMES = {"__pycache__", ".git", ".DS_Store", ".pytest_cache"}
LOCK_NAME = "skills.lock.json"
PRINCIPLES = REPO / "PRINCIPLES.md"


def categories() -> list[Path]:
    """Top-level folders that hold skills (every visible folder except scripts/)."""
    return sorted(p for p in REPO.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in NON_CATEGORY)


# ----------------------------------------------------------------------------------------------- discovery


class Skill:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.group = path.parent.relative_to(REPO).as_posix()  # e.g. "design" or "design/game"
        self.rel = path.relative_to(REPO).as_posix()


def discover() -> list[Skill]:
    if not PRINCIPLES.is_file():
        fail(f"{PRINCIPLES} is missing; every installed skill gets it as references/PRINCIPLES.md")
    skills = [
        Skill(p.parent)
        for cat in categories()
        for p in sorted(cat.rglob("SKILL.md"))
        if not set(p.parts) & SKIP_NAMES
    ]
    if not skills:
        fail(f"no SKILL.md under any category folder in {REPO}")
    names = [s.name for s in skills]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        fail(f"duplicate skill folder names cannot be flattened: {', '.join(dup)}")
    return skills


def select(skills: list[Skill], tokens: list[str] | None) -> list[Skill]:
    tokens = tokens or ["all"]
    chosen: dict[str, Skill] = {}
    for raw in tokens:
        for tok in [t for t in re.split(r"[,\s]+", raw) if t]:
            tok = tok.strip("/")
            if tok == "all":
                hits = skills
            elif tok in {s.group for s in skills}:
                hits = [s for s in skills if s.group == tok]
            else:
                hits = [s for s in skills if s.name == tok]
                if not hits:
                    groups = ", ".join(sorted({s.group for s in skills}))
                    fail(f"unknown selection {tok!r}; available: all, {groups}, {', '.join(s.name for s in skills)}")
            for s in hits:
                chosen[s.name] = s
    return [chosen[n] for n in sorted(chosen)]


def fail(message: str, code: int = 2) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(code)


# ----------------------------------------------------------------------------------------------- helpers


def tree_hash(folder: Path, extra: dict | None = None) -> str:
    """Content hash of a skill folder; CRLF is normalised so Windows and POSIX checkouts hash the same.

    `extra` maps relative paths to files that count as part of the folder (see source_hash)."""
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file() and not (set(p.relative_to(folder).parts) & SKIP_NAMES) and p.suffix != ".pyc"}
    files.update(extra or {})
    h = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel].read_bytes()
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def source_hash(skill: "Skill") -> str:
    """Hash of what an install of this skill produces: the skill folder plus references/PRINCIPLES.md."""
    return tree_hash(skill.path, {"references/PRINCIPLES.md": PRINCIPLES})


def git(*args: str) -> str | None:
    try:
        res = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def normalize_source(url: str) -> str:
    """Canonical form of a git remote URL: no whitespace, trailing `/` or `.git`; lowercase scheme and host; scp-style
    `git@host:owner/repo` becomes `https://host/owner/repo`."""
    u = (url or "").strip()
    m = re.match(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$", u)
    if m and "://" not in u:
        u = f"https://{m.group(1)}/{m.group(2)}"
    u = u.rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    u = u.rstrip("/")
    m = re.match(r"^([A-Za-z][\w+.-]*)://(?:[^@/]*@)?([^/]*)(.*)$", u)
    if m:
        u = f"{m.group(1).lower()}://{m.group(2).lower()}{m.group(3)}"
    return u


def same_source(a: str, b: str) -> bool:
    return normalize_source(a) == normalize_source(b)


def git_info() -> dict:
    commit = git("rev-parse", "HEAD")
    source = git("remote", "get-url", "origin") or DEFAULT_SOURCE
    dirty = bool(git("status", "--porcelain", "--", "PRINCIPLES.md", *[c.name for c in categories()]))
    return {"source": source, "commit": commit, "dirty": dirty}


def front_matter_name(skill_md: Path) -> str | None:
    text = skill_md.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None
    head = text.split("\n---", 1)[0]
    m = re.search(r"^name:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", head, re.M)
    return m.group(1) if m else None


def copy_skill(skill: "Skill", dst: Path) -> None:
    """Copy a skill folder and add the shared principles as references/PRINCIPLES.md (skills cite that path)."""
    shutil.copytree(skill.path, dst, ignore=shutil.ignore_patterns(*SKIP_NAMES, "*.pyc"))
    (dst / "references").mkdir(exist_ok=True)
    shutil.copyfile(PRINCIPLES, dst / "references" / "PRINCIPLES.md")


def remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    else:
        shutil.rmtree(path)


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


def say(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")


# ----------------------------------------------------------------------------------------------- vendoring

VENDOR_MANIFEST = "vendor.json"
WINDOWS_ABS = re.compile(r"^[A-Za-z]:")


def safe_rel(value: object, what: str) -> str:
    """A relative POSIX path that stays below its base: no absolute path, drive, `~`, `..` or `:` part, not under .git.

    Raises ValueError with an actionable message; returns the normalised path."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what}: expected a non-empty path")
    text = value.strip().replace("\\", "/")
    if text.startswith(("/", "~")) or WINDOWS_ABS.match(text):
        raise ValueError(f"{what} {value!r}: absolute paths are not allowed; give a path relative to its base")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"{what} {value!r}: `..` is not allowed, the path must stay below its base")
    if not parts:
        raise ValueError(f"{what} {value!r}: names the base itself; name a folder or file below it")
    if any(":" in p for p in parts) or parts[0].lower() == ".git":
        raise ValueError(f"{what} {value!r}: a `:` or a path under .git is not allowed")
    return "/".join(parts)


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


def file_hash(path: Path) -> str:
    data = path.read_bytes()
    if b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def vendor_folder(project: Path, dest: str) -> Path:
    """The destination folder inside the project; ValueError when it escapes the project (also through a symlink)."""
    rel = safe_rel(dest, "vendor destination")
    folder = project / rel
    try:
        folder.resolve().relative_to(project.resolve())
    except ValueError:
        raise ValueError(f"vendor destination {dest!r} resolves outside the project {project}") from None
    return folder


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


def same_path(a: str, b: str) -> bool:
    """Two project-relative paths name the same place: compared without case where the system ignores it (Windows)."""
    return os.path.normcase(a) == os.path.normcase(b)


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


def read_vendor_files(skill: "Skill") -> dict[str, Path]:
    try:
        return read_vendor_manifest(skill.path)
    except ValueError as exc:
        fail(f"{skill.rel}: {exc}")
        return {}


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


def remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass


# ----------------------------------------------------------------------------------------------- install


def resolve_dirs(args: argparse.Namespace) -> tuple[Path, Path]:
    """Return (skills dir, lock file) for user/project/verify/uninstall."""
    if getattr(args, "path", None) is not None or getattr(args, "project", None) is not None:
        project = Path(args.path if getattr(args, "path", None) is not None else args.project).expanduser().resolve()
        if not project.is_dir():
            fail(f"project folder {project} does not exist")
        return project / ".agents" / "skills", project / ".agents" / LOCK_NAME
    target = Path(args.target).expanduser().resolve() if getattr(args, "target", None) else Path.home() / ".agents" / "skills"
    return target, target.parent / LOCK_NAME


def cmd_install(args: argparse.Namespace, mode: str) -> int:
    skills = select(discover(), args.select)
    dest_dir, lock_path = resolve_dirs(args)
    info = git_info()
    pinned = mode == "project"
    problems = []
    if info["commit"] is None:
        problems.append("this repository has no commit yet (or git is missing), so the lock cannot record a commit")
    if info["dirty"]:
        problems.append("the skills in this repository have uncommitted changes, so the lock would not describe what is installed")
    if problems and pinned and not args.allow_uncommitted:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        print("commit the repository first, or pass --allow-uncommitted to pin anyway (the lock then records commit null/dirty).", file=sys.stderr)
        return 2
    for p in problems:
        print(f"warning: {p}", file=sys.stderr)

    lock = load_lock(lock_path)
    if lock and lock.get("source") is not None and not same_source(lock["source"], info["source"]) and not args.force:
        fail(f"{lock_path} belongs to another source ({lock.get('source')}); pass --force to take it over")

    project = Path(args.path).expanduser().resolve() if pinned else None
    wanted = parse_vendor_dest(getattr(args, "vendor_dest", None), discover()) if pinned else {}
    if not pinned and getattr(args, "vendor_dest", None):
        fail("--vendor-dest applies to `project` only: vendored files belong to one project")
    adopt = bool(getattr(args, "adopt", False))
    claimed: dict[str, str] = {}  # vendored file (case folded where the system folds it) -> the skill that owns it
    for name, entry in lock.get("skills", {}).items():
        try:
            known = locked_vendor(project, entry) if pinned else None
        except ValueError:
            continue  # reported for that skill when it is planned
        for fname in known[2] if known else ():
            claimed[os.path.normcase(f"{known[0]}/{fname}")] = name

    plan = []  # (skill, action, hash, vendor plan)
    conflicts = 0
    vendor_conflicts: list[str] = []
    for s in skills:
        target = dest_dir / s.name
        src_hash = source_hash(s)
        if target.is_symlink() or target.exists():
            same = not target.is_symlink() and target.is_dir() and tree_hash(target) == src_hash
            if same:
                action = "unchanged"
            elif args.force:
                action = "replace"
            else:
                action = "conflict"
        else:
            action = "install"
        vp = None
        if pinned and action != "conflict":
            vp = plan_vendor(s, project, wanted.get(s.name), lock, claimed, adopt, args.force)
            if vp is not None and vp.problems:
                action = "conflict"
                vendor_conflicts += vp.problems
        if action == "conflict":
            conflicts += 1
        plan.append((s, action, src_hash, vp))

    prefix = "dry-run " if args.dry_run else ""
    for s, action, _, vp in plan:
        note = "  (differs from the source; use --force to overwrite)" if action == "conflict" and not (vp and vp.problems) else ""
        say(f"{prefix}{action}", f"{s.rel} -> {dest_dir / s.name}{note}")
        if vp is not None and vp.skipped:
            say(f"{prefix}vendor", vp.skipped)
        for op, name, _src, detail in (vp.ops if vp is not None and action != "conflict" else []):  # a skill in conflict does none of them
            say(f"{prefix}vendor {op}", f"{vp.dest}/{name}" + (f"  ({detail})" if detail else ""))
    for problem in vendor_conflicts:
        print(f"error: vendor: {problem}", file=sys.stderr)
    if conflicts:
        if vendor_conflicts:
            print(f"{conflicts} skill(s) cannot be installed (see the errors above); nothing was changed for them.", file=sys.stderr)
        else:
            print(f"{conflicts} skill(s) already exist with different content; nothing was changed for them. Re-run with --force to overwrite.", file=sys.stderr)

    if not args.dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for s, action, _, vp in plan:
            target = dest_dir / s.name
            if action in ("install", "replace"):
                if action == "replace":
                    remove(target)
                copy_skill(s, target)
            if vp is not None and action != "conflict" and vp.folder is not None:
                apply_vendor(vp)
        entries = dict(lock.get("skills", {}))
        old_source = lock.get("source")
        if entries and old_source is not None and not same_source(old_source, info["source"]):
            print(f"[lock] warning: taking over {lock_path} from source {old_source}; keeping its entries, which still describe what is installed: {', '.join(sorted(entries))}", file=sys.stderr)
        for s, action, h, vp in plan:
            if action != "conflict":
                entries[s.name] = {"path": s.rel, "commit": info["commit"], "sha256": h}
                vendor = vp.entry() if vp is not None else None
                if vendor:
                    entries[s.name]["vendor"] = vendor
        installed_any = any(a != "conflict" for _, a, _, _ in plan)
        if installed_any:
            write_lock(lock_path, {"source": info["source"], "commit": info["commit"], "dirty": info["dirty"], "skills": dict(sorted(entries.items()))})
            say("lock", f"wrote {lock_path}")
    else:
        say("dry-run lock", f"would write {lock_path} (source {info['source']}, commit {info['commit']})")

    if pinned and args.scaffold_adapters:
        scaffold(project, [s for s, a, _, _ in plan if a != "conflict"], args.dry_run)
    if pinned and not args.dry_run:
        print("\nNext: register each skill in the nearest AGENTS.md covering the paths it acts on (root only for repository-wide skills) and fill its adapter (see INSTALL.md, step 'Adapters').")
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


# ----------------------------------------------------------------------------------------------- verify


def verify_vendor(project: Path, skills_dir: Path, locked: dict, errors: list[str], warns: list[str]) -> int:
    """Check the vendored copies against the lock and the pinned skill. Returns the number of files checked."""
    checked = 0
    for name, entry in sorted(locked.items()):
        pinned = skills_dir / name
        try:
            shipped = read_vendor_manifest(pinned) if pinned.is_dir() else {}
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
    errors: list[str] = []
    warns: list[str] = []
    if not dest_dir.is_dir():
        print(f"error: skills folder {dest_dir} does not exist", file=sys.stderr)
        return 1
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    repo_skills = {s.name: s for s in discover()} if PRINCIPLES.is_file() else {}
    found = {}
    for child in sorted(dest_dir.iterdir()):
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        name = front_matter_name(skill_md)
        status = "ok"
        if name != child.name:
            status = "NAME MISMATCH"
            errors.append(f"{child}: front-matter name {name!r} does not equal the folder name {child.name!r}")
        h = tree_hash(child.resolve()) if child.exists() else "-"
        entry = locked.get(child.name)
        if entry:
            if entry.get("sha256") and entry["sha256"] != h and not child.is_symlink():
                status = "MODIFIED"
                errors.append(f"{child}: content differs from the lock (modified after install); reinstall with --force or restore it")
            if args.against_source and child.name in repo_skills and source_hash(repo_skills[child.name]) != h:
                warns.append(f"{child.name}: differs from this repository's current version; update it")
        found[child.name] = status
        origin = "locked" if entry else "unmanaged"
        print(f"{status:<14} {child.name:<40} {h[:12]}  {origin}")
    vendored = verify_vendor(lock_path.parent.parent, dest_dir, locked, errors, warns)
    if not found:
        errors.append(f"no skills found in {dest_dir} (expected <name>/SKILL.md folders)")
    for name in locked:
        if name not in found:
            errors.append(f"locked skill {name!r} is missing from {dest_dir}")
    if args.select is not None:
        for s in select(list(repo_skills.values()), args.select):
            if s.name not in found:
                errors.append(f"expected skill {s.name!r} is not installed in {dest_dir}")
    for w in warns:
        print(f"warning: {w}", file=sys.stderr)
    if errors:
        print("verification failed:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    print(f"verification passed: {len(found)} skill(s) in {dest_dir}" + (f", {vendored} vendored file(s)" if vendored else ""))
    return 0


# ----------------------------------------------------------------------------------------------- uninstall


def cmd_uninstall(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    project = lock_path.parent.parent
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    repo = {s.name: s for s in discover()}
    names = [s.name for s in select(list(repo.values()), args.select)] if args.select is not None else sorted(set(locked) | set(repo))
    removed: list[str] = []
    refused = 0
    vendored: dict[str, tuple[str, Path, dict[str, str]]] = {}
    for name in names:  # every lock record is checked before anything is removed
        try:
            record = locked_vendor(project, locked.get(name))
        except ValueError as exc:
            fail(f"{name}: lock vendor entry: {exc}. Nothing was removed; repair that record in the lock by hand (`dest` is a folder inside the project, the keys of `files` are plain file names in it) and repeat")
        if record:
            vendored[name] = record
    for name in names:
        target = dest_dir / name
        if not (target.is_symlink() or target.exists()):
            continue
        h = tree_hash(target.resolve()) if not target.is_symlink() else None
        ours = target.is_symlink() or (name in locked and locked[name].get("sha256") == h) or (name in repo and source_hash(repo[name]) == h)
        if not ours and not args.force:
            say("skip", f"{target}: modified or not installed by this repository; pass --force to remove it")
            refused += 1
            continue
        if name in vendored:
            dest, folder, files = vendored[name]
            edited = [f"{dest}/{n}" for n, h in sorted(files.items()) if (folder / n).is_file() and file_hash(folder / n) != h]
            if edited and not args.force:
                say("skip", f"{target}: vendored {', '.join(edited)} was edited; pass --force to remove it with the skill")
                refused += 1
                continue
            for fname in sorted(files):
                say("dry-run remove" if args.dry_run else "remove", f"{dest}/{fname}  (vendored)")
                if not args.dry_run and (folder / fname).is_file():
                    (folder / fname).unlink()
            if not args.dry_run:
                remove_empty(folder)
        say("dry-run remove" if args.dry_run else "remove", str(target))
        if not args.dry_run:
            remove(target)
        removed.append(name)
    if not args.dry_run and locked and removed:
        for name in removed:
            locked.pop(name, None)
        if locked:
            lock["skills"] = locked
            write_lock(lock_path, lock)
        elif lock_path.exists():
            lock_path.unlink()
            say("lock", f"removed empty {lock_path}")
    print(f"{'would remove' if args.dry_run else 'removed'} {len(removed)} skill(s); adapters in projects are never touched")
    return 1 if refused else 0


def cmd_list(_: argparse.Namespace) -> int:
    for s in discover():
        print(f"{s.group:<12} {s.name}")
    return 0


# ----------------------------------------------------------------------------------------------- cli


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="Exit status: 0 success, 1 conflict or verification failure, 2 precondition or usage error. "
        "Full procedure: INSTALL.md at the repository root.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser, with_select: bool = True) -> None:
        if with_select:
            sp.add_argument("--select", nargs="+", metavar="SEL", help="all (default), design, design/game, or skill names")
        sp.add_argument("--dry-run", action="store_true", help="print what would happen; write nothing")

    sub.add_parser("list", help="list the skills in this repository").set_defaults(func=cmd_list)

    u = sub.add_parser("user", help="install into ~/.agents/skills/<name>/")
    common(u)
    u.add_argument("--target", metavar="DIR", help="skills folder to install into (default ~/.agents/skills)")
    u.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    u.add_argument("--allow-uncommitted", action="store_true", help=argparse.SUPPRESS)
    u.set_defaults(func=lambda a: cmd_install(a, "user"))

    pr = sub.add_parser("project", help="pin a copy into <project>/.agents/skills/ and write skills.lock.json")
    pr.add_argument("path", help="project root")
    common(pr)
    pr.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    pr.add_argument("--allow-uncommitted", action="store_true", help="pin even if this repository has no commit or uncommitted skill changes (lock is then not reproducible)")
    pr.add_argument("--vendor-dest", action="append", metavar="SKILL=FOLDER", help="folder (relative to the project, no `..`) that receives the files the skill lists in vendor.json; repeatable; kept in the lock, so an update needs it only the first time")
    pr.add_argument("--adopt", action="store_true", help="take over files already in a vendor folder that the lock does not list, when their names match vendor.json; they are replaced by the pinned version and the output says which differed")
    pr.add_argument("--scaffold-adapters", action="store_true", help="create missing .agents/adapters/<skill>/adapter.md from each skill's template and print AGENTS.md lines")
    pr.set_defaults(func=lambda a: cmd_install(a, "project"))

    v = sub.add_parser("verify", help="list installed skills; check name == folder and lock hashes")
    v.add_argument("--project", metavar="PATH", help="verify PATH/.agents/skills instead of the user level")
    v.add_argument("--target", metavar="DIR", help="skills folder to verify (default ~/.agents/skills)")
    v.add_argument("--select", nargs="+", metavar="SEL", default=None, help="skills that must be installed (default: no presence requirement beyond the lock)")
    v.add_argument("--against-source", action="store_true", help="warn when an installed skill differs from this repository's current copy")
    v.set_defaults(func=cmd_verify)

    x = sub.add_parser("uninstall", help="remove installed skills")
    x.add_argument("--project", metavar="PATH", help="uninstall from PATH/.agents/skills instead of the user level")
    x.add_argument("--target", metavar="DIR", help="skills folder to remove from (default ~/.agents/skills)")
    x.add_argument("--select", nargs="+", metavar="SEL", default=None, help="skills to remove (default: every skill of this repository that is installed)")
    x.add_argument("--dry-run", action="store_true", help="print what would be removed")
    x.add_argument("--force", action="store_true", help="also remove folders that were modified or not installed by this tool")
    x.set_defaults(func=cmd_uninstall)
    return p


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
