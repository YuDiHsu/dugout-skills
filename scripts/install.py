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

Selection: --select takes names or groups: `all` (default), a group folder such as `design` (skills directly in it)
or `design/game`, or skill names; several values may be given. Use --dry-run to print what would happen
without writing anything.

Exit status: 0 success, 1 conflict or verification failure, 2 precondition or usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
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
    path.write_text(json.dumps(lock, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8", newline="\n")


def say(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")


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

    plan = []  # (skill, action)
    conflicts = 0
    for s in skills:
        target = dest_dir / s.name
        src_hash = source_hash(s)
        if target.is_symlink() or target.exists():
            same = not target.is_symlink() and target.is_dir() and tree_hash(target) == src_hash
            if same:
                plan.append((s, "unchanged", src_hash))
            elif args.force:
                plan.append((s, "replace", src_hash))
            else:
                plan.append((s, "conflict", src_hash))
                conflicts += 1
        else:
            plan.append((s, "install", src_hash))

    prefix = "dry-run " if args.dry_run else ""
    for s, action, _ in plan:
        note = "  (differs from the source; use --force to overwrite)" if action == "conflict" else ""
        say(f"{prefix}{action}", f"{s.rel} -> {dest_dir / s.name}{note}")
    if conflicts:
        print(f"{conflicts} skill(s) already exist with different content; nothing was changed for them. Re-run with --force to overwrite.", file=sys.stderr)

    if not args.dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for s, action, _ in plan:
            target = dest_dir / s.name
            if action in ("install", "replace"):
                if action == "replace":
                    remove(target)
                copy_skill(s, target)
        entries = dict(lock.get("skills", {}))
        old_source = lock.get("source")
        if entries and old_source is not None and not same_source(old_source, info["source"]):
            print(f"[lock] warning: taking over {lock_path} from source {old_source}; keeping its entries, which still describe what is installed: {', '.join(sorted(entries))}", file=sys.stderr)
        for s, action, h in plan:
            if action != "conflict":
                entries[s.name] = {"path": s.rel, "commit": info["commit"], "sha256": h}
        installed_any = any(a != "conflict" for _, a, _ in plan)
        if installed_any:
            write_lock(lock_path, {"source": info["source"], "commit": info["commit"], "dirty": info["dirty"], "skills": dict(sorted(entries.items()))})
            say("lock", f"wrote {lock_path}")
    else:
        say("dry-run lock", f"would write {lock_path} (source {info['source']}, commit {info['commit']})")

    if pinned and args.scaffold_adapters:
        scaffold(Path(args.path).expanduser().resolve(), [s for s, a, _ in plan if a != "conflict"], args.dry_run)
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
    print(f"verification passed: {len(found)} skill(s) in {dest_dir}")
    return 0


# ----------------------------------------------------------------------------------------------- uninstall


def cmd_uninstall(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    repo = {s.name: s for s in discover()}
    names = [s.name for s in select(list(repo.values()), args.select)] if args.select is not None else sorted(set(locked) | set(repo))
    removed: list[str] = []
    refused = 0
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
