"""The clone the skills come from: where its files are, the skills in it and what git says about it.

REPO, PRINCIPLES, REGISTRY and git_info are read as `source.<name>` at call time by every other module, never imported by
name, so a test that replaces one here reaches all code."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .core import SKIP_NAMES, fail
from .files import tree_hash

REPO = Path(__file__).resolve().parent.parent.parent
PRINCIPLES = REPO / "PRINCIPLES.md"
REGISTRY = Path(__file__).resolve().parent.parent / "harnesses.json"  # the one home of per-harness facts (PRINCIPLES §2.5)
NON_CATEGORY = {"scripts"}
DEFAULT_SOURCE = "https://github.com/YuDiHsu/dugout-skills.git"


def categories() -> list[Path]:
    """Top-level folders that hold skills (every visible folder except scripts/)."""
    return sorted(p for p in REPO.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in NON_CATEGORY)


class Skill:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.group = path.parent.relative_to(REPO).as_posix()  # e.g. "design" or "design/game"
        self.rel = path.relative_to(REPO).as_posix()


def discover() -> list[Skill]:
    if not PRINCIPLES.is_file():
        fail(f"{PRINCIPLES} is missing; {REPO} is not a complete clone of the skills repository")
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


def source_hash(skill: "Skill") -> str:
    """Hash of what an install of this skill produces."""
    return tree_hash(skill.path)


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
    dirty = bool(git("status", "--porcelain", "--", str(REGISTRY), *[c.name for c in categories()]))
    return {"source": source, "commit": commit, "dirty": dirty}


def front_matter_name(skill_md: Path) -> str | None:
    text = skill_md.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None
    head = text.split("\n---", 1)[0]
    m = re.search(r"^name:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", head, re.M)
    return m.group(1) if m else None


def copy_skill(skill: "Skill", dst: Path) -> None:
    shutil.copytree(skill.path, dst, ignore=shutil.ignore_patterns(*SKIP_NAMES, "*.pyc"))
