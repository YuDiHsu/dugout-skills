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

Agents: `--agent omp|claude|both` (install and uninstall; default omp, so nothing changes for existing users) chooses
which harness folders receive a copy. omp is the shared `.agents/skills` folder; claude is `.claude/skills` in a project
or ~/.claude/skills at user level (override with --claude-target), the only folders Claude Code scans. Every copy of a
skill is identical. The one lock (`.agents/skills.lock.json`, next to the omp folder at user level) records each copy
under `skills.<name>.targets.<agent>` as `dest` and `sha256`; an entry installed for omp only has no `targets` key,
exactly as before. A recorded target is refreshed by every later install of that skill, `verify` checks every recorded
copy, and `uninstall` removes every recorded copy (or one agent's with --agent) when it is unedited.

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
AGENTS = ("omp", "claude")
PROJECT_DEST = {"omp": ".agents/skills", "claude": ".claude/skills"}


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


def project_folder(project: Path, dest: object, what: str) -> Path:
    """A folder inside the project; ValueError when it escapes the project (also through a symlink)."""
    rel = safe_rel(dest, what)
    folder = project / rel
    try:
        folder.resolve().relative_to(project.resolve())
    except ValueError:
        raise ValueError(f"{what} {dest!r} resolves outside the project {project}") from None
    return folder


def vendor_folder(project: Path, dest: str) -> Path:
    """The vendor destination folder inside the project."""
    return project_folder(project, dest, "vendor destination")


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


def project_of(args: argparse.Namespace) -> Path | None:
    """The project root when the command works on a project (`project PATH`, `--project PATH`), else None (user level)."""
    given = getattr(args, "path", None)
    if given is None:
        given = getattr(args, "project", None)
    if given is None:
        return None
    project = Path(given).expanduser().resolve()
    if not project.is_dir():
        fail(f"project folder {project} does not exist")
    return project


def resolve_dirs(args: argparse.Namespace) -> tuple[Path, Path]:
    """Return (omp skills dir, lock file) for user/project/verify/uninstall."""
    project = project_of(args)
    if project is not None:
        return project / ".agents" / "skills", project / ".agents" / LOCK_NAME
    target = Path(args.target).expanduser().resolve() if getattr(args, "target", None) else Path.home() / ".agents" / "skills"
    return target, target.parent / LOCK_NAME


def claude_dir(args: argparse.Namespace) -> Path:
    """The Claude Code skills folder: <project>/.claude/skills, or ~/.claude/skills (or --claude-target) at user level."""
    project = project_of(args)
    if project is not None:
        return project / ".claude" / "skills"
    given = getattr(args, "claude_target", None)
    return Path(given).expanduser().resolve() if given else Path.home() / ".claude" / "skills"


def wanted_agents(choice: str | None) -> list[str]:
    """`--agent` value to the agents it names; omp when it is not given."""
    return {"claude": ["claude"], "both": ["omp", "claude"]}.get(choice or "omp", ["omp"])


def user_dest(folder: Path) -> str:
    """How the user-level lock names a skills folder: `~/...` below the home folder, else the absolute path."""
    try:
        return "~/" + folder.resolve().relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return folder.resolve().as_posix()


def default_dest(agent: str, folder: Path, project: Path | None) -> str:
    """The lock text of a folder this command chose itself. In a project it is the fixed text of the agent, written
    without looking at the disk, so a skills folder that is a junction or link to a shared folder (a v0.4.0 layout) is
    named the way it always was."""
    return PROJECT_DEST[agent] if project is not None else user_dest(folder)


def lexical(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def target_folder(project: Path, agent: str, dest: object, what: str) -> Path:
    """The folder of a project-level target. The omp default `.agents/skills` is taken as written (a link to a shared
    folder there has always worked); every other destination, the Claude Code folder included, must stay inside the
    project once links are resolved (ValueError)."""
    if agent == "omp" and isinstance(dest, str) and same_path(safe_rel(dest, what), PROJECT_DEST["omp"]):
        return project / ".agents" / "skills"
    return project_folder(project, dest, what)


def user_target_folder(agent: str, dest: object, expected: Path | None) -> Path:
    """The folder of a user-level target: written as `~/...` or an absolute local path, never relative, rooted without
    a drive, a `~user` form or a network path, and equal to the folder this command was told to use (the default or the
    given --target / --claude-target). ValueError otherwise."""
    if not isinstance(dest, str) or not dest.strip():
        raise ValueError(f"lock target {agent!r}: expected a non-empty destination")
    text = dest.strip()
    if text.replace("\\", "/").startswith("//"):
        raise ValueError(f"lock target {agent!r} destination {dest!r} is a network path")
    if text.startswith("~"):
        if not text.replace("\\", "/").startswith("~/"):
            raise ValueError(f"lock target {agent!r} destination {dest!r}: only `~/...` is accepted, not another user's folder")
        folder = Path(text).expanduser()
    else:
        folder = Path(text)
    if not folder.is_absolute() or ".." in folder.parts:
        raise ValueError(f"lock target {agent!r} destination {dest!r} must be `~/...` or an absolute local path without `..`")
    if expected is not None and lexical(folder) != lexical(expected):
        raise ValueError(
            f"lock target {agent!r} destination {dest!r} is not the folder this command uses ({expected}); "
            "pass --target / --claude-target with the folder the skills were installed to, or edit the lock by hand"
        )
    return folder


def locked_targets(project: Path | None, entry: object, omp_dir: Path, expected: dict[str, Path] | None = None) -> dict[str, tuple[str, Path, str]]:
    """The copies a lock entry records, as {agent: (destination text, folder, sha256)}.

    An entry without `targets` is the older form: one omp copy in `omp_dir` hashed by the entry's `sha256`. Raises
    ValueError for a malformed record or a destination that leaves the project (project level) or is not the folder the
    command was told to use (user level, `expected`), so a lock edited by hand or by a bad merge cannot make install,
    verify or uninstall touch anything outside it."""
    if not isinstance(entry, dict):
        return {}
    raw = entry.get("targets")
    if raw is None:
        return {"omp": (default_dest("omp", omp_dir, project), omp_dir, str(entry.get("sha256") or ""))}
    if not isinstance(raw, dict) or not raw:
        raise ValueError('lock "targets" must be {"omp"|"claude": {"dest": folder, "sha256": hash}}')
    out: dict[str, tuple[str, Path, str]] = {}
    for agent, rec in raw.items():
        if agent not in AGENTS or not isinstance(rec, dict):
            raise ValueError(f'lock target {agent!r}: expected "omp" or "claude" with {{"dest": folder, "sha256": hash}}')
        dest = rec.get("dest")
        if project is not None:
            folder = target_folder(project, agent, dest, "lock target destination")
        else:
            folder = user_target_folder(agent, dest, (expected or {}).get(agent))
        out[agent] = (str(dest), folder, str(rec.get("sha256") or ""))
    return out


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def target_records(copies: dict[str, tuple[str, Path, str]]) -> dict | None:
    """The `targets` object for a lock entry; None when the skill has only the omp copy (the older form, no key)."""
    if set(copies) == {"omp"}:
        return None
    return {agent: {"dest": dest, "sha256": digest} for agent, (dest, _, digest) in sorted(copies.items())}


class SkillPlan:
    """What an install does to one skill's copies and vendored files, decided before anything is written."""

    def __init__(self, skill: "Skill", digest: str) -> None:
        self.skill = skill
        self.digest = digest
        self.acts: list[tuple[str, Path, str]] = []  # (agent, skills folder, install|replace|unchanged|conflict)
        self.dests: dict[str, str] = {}  # agent -> the destination text the lock will record, known before anything is copied
        self.vendor: VendorPlan | None = None
        self.problems: list[str] = []

    @property
    def conflict(self) -> bool:
        return bool(self.problems) or any(act == "conflict" for _, _, act in self.acts)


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

    project = project_of(args) if pinned else None
    wanted = parse_vendor_dest(getattr(args, "vendor_dest", None), discover()) if pinned else {}
    if not pinned and getattr(args, "vendor_dest", None):
        fail("--vendor-dest applies to `project` only: vendored files belong to one project")
    adopt = bool(getattr(args, "adopt", False))
    requested = wanted_agents(getattr(args, "agent", None))
    folders = {"omp": dest_dir, "claude": claude_dir(args)}
    if project is not None:  # every folder this command will write is checked before anything is planned or written
        for agent in requested:
            try:
                target_folder(project, agent, PROJECT_DEST[agent], f"{agent} skills folder")
            except ValueError as exc:
                fail(f"{exc}; nothing was written. Replace the link with a real folder inside the project, or install with --agent omp")
    claimed: dict[str, str] = {}  # vendored file (case folded where the system folds it) -> the skill that owns it
    for name, entry in lock.get("skills", {}).items():
        try:
            known = locked_vendor(project, entry) if pinned else None
        except ValueError:
            continue  # reported for that skill when it is planned
        for fname in known[2] if known else ():
            claimed[os.path.normcase(f"{known[0]}/{fname}")] = name

    plans: list[SkillPlan] = []
    for s in skills:
        sp = SkillPlan(s, source_hash(s))
        entry = lock.get("skills", {}).get(s.name)
        recorded: dict[str, tuple[str, Path, str]] = {}
        try:
            recorded = locked_targets(project, entry, dest_dir, folders)
        except ValueError as exc:
            fail(f"{s.name}: lock target entry: {exc}")
        for agent in AGENTS:  # an agent already recorded for this skill is refreshed whatever --agent says
            if agent not in requested and agent not in recorded:
                continue
            folder = folders[agent]
            if agent in recorded and not same_folder(recorded[agent][1], folder):
                if agent in requested:
                    sp.problems.append(f"{s.name} has its {agent} copy in {recorded[agent][0]!r}, not {default_dest(agent, folder, project)!r}; run `uninstall --agent {agent}` for it first to move it")
                folder = recorded[agent][1]
            sp.dests[agent] = recorded[agent][0] if agent in recorded else default_dest(agent, folder, project)
            target = folder / s.name
            if target.is_symlink() or target.exists():
                same = not target.is_symlink() and target.is_dir() and tree_hash(target) == sp.digest
                act = "unchanged" if same else ("replace" if args.force else "conflict")
            else:
                act = "install"
            sp.acts.append((agent, folder, act))
        if pinned and not sp.conflict:
            sp.vendor = plan_vendor(s, project, wanted.get(s.name), lock, claimed, adopt, args.force)
            if sp.vendor is not None:
                sp.problems += sp.vendor.problems
        plans.append(sp)

    conflicts = sum(1 for sp in plans if sp.conflict)
    prefix = "dry-run " if args.dry_run else ""
    for sp in plans:
        for agent, folder, act in sp.acts:
            shown = f"{sp.skill.rel} -> {folder / sp.skill.name}"
            if sp.problems or act == "conflict":
                note = "  (differs from the source; use --force to overwrite)" if act == "conflict" and not sp.problems else ""
                say(f"{prefix}conflict", f"{shown}{note}")
            elif sp.conflict:
                say(f"{prefix}blocked", f"{shown}  (another copy of this skill is in conflict; nothing changed)")
            else:
                say(f"{prefix}{act}", shown)
        vp = sp.vendor
        if vp is not None and vp.skipped:
            say(f"{prefix}vendor", vp.skipped)
        for op, name, _src, detail in (vp.ops if vp is not None and not sp.conflict else []):  # a skill in conflict does none of them
            say(f"{prefix}vendor {op}", f"{vp.dest}/{name}" + (f"  ({detail})" if detail else ""))
    for sp in plans:
        for problem in sp.problems:
            print(f"error: {'vendor: ' if sp.vendor is not None and problem in sp.vendor.problems else ''}{problem}", file=sys.stderr)
    if conflicts:
        if any(sp.problems for sp in plans):
            print(f"{conflicts} skill(s) cannot be installed (see the errors above); nothing was changed for them.", file=sys.stderr)
        else:
            print(f"{conflicts} skill(s) already exist with different content; nothing was changed for them. Re-run with --force to overwrite.", file=sys.stderr)

    if not args.dry_run:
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
            write_lock(lock_path, {"source": info["source"], "commit": info["commit"], "dirty": info["dirty"], "skills": dict(sorted(entries.items()))})
            say("lock", f"wrote {lock_path}")
    else:
        say("dry-run lock", f"would write {lock_path} (source {info['source']}, commit {info['commit']})")

    if pinned and args.scaffold_adapters:
        scaffold(project, [sp.skill for sp in plans if not sp.conflict], args.dry_run)
    if pinned and not args.dry_run:
        print("\nNext: register each skill in the nearest AGENTS.md covering the paths it acts on (root only for repository-wide skills) and fill its adapter (see INSTALL.md, step 'Adapters').")
    if "claude" in requested and not args.dry_run:
        print("\nClaude Code scans only .claude/skills. It reads AGENTS.md itself (v2.1.277 or later) as long as no CLAUDE.md exists; to keep AGENTS.md the one source once a CLAUDE.md appears, or on older versions, generate import-only CLAUDE.md files with the writing-agents-md skill (INSTALL.md, 'Claude Code').")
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


def folder_key(folder: Path) -> str:
    return os.path.normcase(str(folder.resolve()))


def cmd_verify(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    project = project_of(args)
    errors: list[str] = []
    warns: list[str] = []
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    copies: dict[str, dict[str, tuple[str, Path, str]]] = {}  # skill -> agent -> (destination text, folder, sha256)
    for name, entry in sorted(locked.items()):
        try:
            copies[name] = locked_targets(project, entry, dest_dir, {"omp": dest_dir, "claude": claude_dir(args)})
        except ValueError as exc:
            errors.append(f"{name}: lock target entry: {exc}")
    # every skills folder to list: the omp folder when it exists, and each folder a lock entry records a copy in
    scan: dict[str, tuple[str, Path]] = {}
    if dest_dir.is_dir():
        scan[folder_key(dest_dir)] = ("omp", dest_dir)
    for recs in copies.values():
        for agent, (_, folder, _) in recs.items():
            if folder.is_dir():
                scan.setdefault(folder_key(folder), (agent, folder))
    if not scan:
        print(f"error: skills folder {dest_dir} does not exist", file=sys.stderr)
        return 1
    repo_skills = {s.name: s for s in discover()} if PRINCIPLES.is_file() else {}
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
            record = next((rec for a, rec in copies.get(child.name, {}).items() if folder_key(rec[1]) == key), None)
            if agent != "omp" and not record:
                # a Claude Code folder also holds the project's own skills, whose `name` is optional there
                print(f"{'ok':<14} {child.name:<40} {h[:12]}  unmanaged ({agent})")
                continue
            if name != child.name:
                status = "NAME MISMATCH"
                errors.append(f"{child}: front-matter name {name!r} does not equal the folder name {child.name!r}")
            if record:
                if record[2] and record[2] != h and not child.is_symlink():
                    status = "MODIFIED"
                    errors.append(f"{child}: content differs from the lock (modified after install); reinstall with --force or restore it")
                if args.against_source and child.name in repo_skills and source_hash(repo_skills[child.name]) != h:
                    warns.append(f"{child}: differs from this repository's current version; update it")
            if status != "ok" or child.name not in found:
                found[child.name] = status
            present.add((key, child.name))
            origin = ("locked" if record else "unmanaged") + (f" ({agent})" if agent != "omp" else "")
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
        for _, (_, folder, _) in sorted(recs.items()):
            if (folder_key(folder), name) not in present:
                errors.append(f"locked skill {name!r} is missing from {folder}")
    if args.select is not None:
        for s in select(list(repo_skills.values()), args.select):
            if s.name not in found:
                errors.append(f"expected skill {s.name!r} is not installed in {', '.join(str(f) for _, f in scan.values())}")
    for w in warns:
        print(f"warning: {w}", file=sys.stderr)
    if errors:
        print("verification failed:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    print(f"verification passed: {len(found)} skill(s) in {', '.join(str(f) for _, f in scan.values())}" + (f", {vendored} vendored file(s)" if vendored else ""))
    return 0


# ----------------------------------------------------------------------------------------------- uninstall


def cmd_uninstall(args: argparse.Namespace) -> int:
    dest_dir, lock_path = resolve_dirs(args)
    project = lock_path.parent.parent  # the base of vendored files
    scope = project_of(args)
    lock = load_lock(lock_path)
    locked = lock.get("skills", {})
    repo = {s.name: s for s in discover()}
    names = [s.name for s in select(list(repo.values()), args.select)] if args.select is not None else sorted(set(locked) | set(repo))
    only = wanted_agents(args.agent) if getattr(args, "agent", None) else None  # None: every copy the lock records
    defaults = {"omp": dest_dir, "claude": claude_dir(args)}  # where a skill the lock does not list would be
    removed: dict[str, set[str]] = {}  # skill -> the agents whose copy was removed
    refused = 0
    vendored: dict[str, tuple[str, Path, dict[str, str]]] = {}
    copies: dict[str, dict[str, tuple[str, Path, str]]] = {}
    for name in names:  # every lock record is checked before anything is removed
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
    for name in names:
        recs = copies[name]
        if name in locked and recs:
            agents = [a for a in recs if only is None or a in only]
            folders = {a: recs[a][1] for a in agents}
            digests = {a: recs[a][2] for a in agents}
        else:  # not in the lock: the folders of the agents asked for, omp by default
            agents = only if only is not None else ["omp"]
            folders = {a: defaults[a] for a in agents}
            digests = {a: "" for a in agents}
        present = [a for a in agents if (folders[a] / name).is_symlink() or (folders[a] / name).exists()]
        # a recorded copy that is already gone (deleted by hand) is forgotten with the entry, whichever agents were asked for
        missing = [a for a in recs if name in locked and not ((recs[a][1] / name).is_symlink() or (recs[a][1] / name).exists())]
        if not present and not missing:
            continue
        refuse = False
        for a in present:
            target = folders[a] / name
            h = tree_hash(target.resolve()) if not target.is_symlink() else None
            ours = target.is_symlink() or (bool(digests[a]) and digests[a] == h) or (name in repo and source_hash(repo[name]) == h)
            if not ours and not args.force:
                say("skip", f"{target}: modified or not installed by this repository; pass --force to remove it")
                refuse = True
        final = name in locked and bool(recs) and set(recs) <= set(present) | set(missing)  # no recorded copy remains afterwards
        if not refuse and final and name in vendored:
            dest, folder, files = vendored[name]
            edited = [f"{dest}/{n}" for n, h in sorted(files.items()) if (folder / n).is_file() and file_hash(folder / n) != h]
            if edited and not args.force:
                say("skip", f"{folders[present[0]] / name}: vendored {', '.join(edited)} was edited; pass --force to remove it with the skill")
                refuse = True
        if refuse:
            refused += 1
            continue
        if final and name in vendored:
            dest, folder, files = vendored[name]
            for fname in sorted(files):
                say("dry-run remove" if args.dry_run else "remove", f"{dest}/{fname}  (vendored)")
                if not args.dry_run and (folder / fname).is_file():
                    (folder / fname).unlink()
            if not args.dry_run:
                remove_empty(folder)
        for a in missing:
            say("dry-run forget" if args.dry_run else "forget", f"{recs[a][1] / name}  (already gone)")
        for a in present:
            target = folders[a] / name
            say("dry-run remove" if args.dry_run else "remove", str(target))
            if not args.dry_run:
                remove(target)
        removed[name] = set(present) | set(missing)
    if not args.dry_run and locked and removed:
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


AGENT_HELP = (
    "which harness folders get a copy: omp (.agents/skills, default), claude (.claude/skills in a project, ~/.claude/skills at user level) or both; "
    "a copy the lock already records for a skill is refreshed whatever this says"
)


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
    u.add_argument("--claude-target", metavar="DIR", help="Claude Code skills folder for --agent claude|both (default ~/.claude/skills)")
    u.add_argument("--agent", choices=("omp", "claude", "both"), help=AGENT_HELP)
    u.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    u.add_argument("--allow-uncommitted", action="store_true", help=argparse.SUPPRESS)
    u.set_defaults(func=lambda a: cmd_install(a, "user"))

    pr = sub.add_parser("project", help="pin a copy into <project>/.agents/skills/ and write skills.lock.json")
    pr.add_argument("path", help="project root")
    common(pr)
    pr.add_argument("--agent", choices=("omp", "claude", "both"), help=AGENT_HELP)
    pr.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    pr.add_argument("--allow-uncommitted", action="store_true", help="pin even if this repository has no commit or uncommitted skill changes (lock is then not reproducible)")
    pr.add_argument("--vendor-dest", action="append", metavar="SKILL=FOLDER", help="folder (relative to the project, no `..`) that receives the files the skill lists in vendor.json; repeatable; kept in the lock, so an update needs it only the first time")
    pr.add_argument("--adopt", action="store_true", help="take over files already in a vendor folder that the lock does not list, when their names match vendor.json; they are replaced by the pinned version and the output says which differed")
    pr.add_argument("--scaffold-adapters", action="store_true", help="create missing .agents/adapters/<skill>/adapter.md from each skill's template and print AGENTS.md lines")
    pr.set_defaults(func=lambda a: cmd_install(a, "project"))

    v = sub.add_parser("verify", help="list installed skills; check name == folder and lock hashes")
    v.add_argument("--project", metavar="PATH", help="verify PATH/.agents/skills instead of the user level")
    v.add_argument("--target", metavar="DIR", help="skills folder to verify (default ~/.agents/skills)")
    v.add_argument("--claude-target", metavar="DIR", help="Claude Code skills folder the user-level skills were installed to (default ~/.claude/skills)")
    v.add_argument("--select", nargs="+", metavar="SEL", default=None, help="skills that must be installed (default: no presence requirement beyond the lock)")
    v.add_argument("--against-source", action="store_true", help="warn when an installed skill differs from this repository's current copy")
    v.set_defaults(func=cmd_verify)

    x = sub.add_parser("uninstall", help="remove installed skills")
    x.add_argument("--project", metavar="PATH", help="uninstall from PATH/.agents/skills instead of the user level")
    x.add_argument("--target", metavar="DIR", help="skills folder to remove from (default ~/.agents/skills)")
    x.add_argument("--claude-target", metavar="DIR", help="Claude Code skills folder, for a user-level skill the lock does not record (default ~/.claude/skills)")
    x.add_argument("--agent", choices=("omp", "claude", "both"), help="remove only this agent's copies (default: every copy the lock records, or the omp copy of a skill it does not list)")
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
