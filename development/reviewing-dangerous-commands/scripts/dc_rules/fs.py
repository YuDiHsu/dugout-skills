"""File-system rules: deleting paths, `rmtree` calls in code."""

from __future__ import annotations

import fnmatch
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .core import Finding, base, verb_obj
from .shell import ABS_RE, COMMAND_PREFIXES


HOME_RE = re.compile(r"(?:~|\$home|\$\{home\}|\$env:userprofile|%userprofile%|%homepath%)(?:/\*?)?")
RM_RECURSE = re.compile(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive")
PS_VALUE_FLAGS = {"-exclude", "-include", "-filter", "-credential", "-stream"}
# tool caches that rebuild themselves; deleting them inside the project is routine
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis", ".tox", ".nox", ".cache"}


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(folder))
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def path_finding(p: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str) -> Finding | None:
    """`cwd` is the folder relative paths are read from (the project root until a cd moves it); None is unknown."""
    norm = p.replace("\\", "/")
    low = norm.lower().rstrip("/") or "/"
    if low in ("/", "/*") or HOME_RE.fullmatch(low) or re.fullmatch(r"[a-z]:(?:/\*)?", low):
        return Finding("block", "fs-root", f"{label} removes the file-system root or the home folder ({p})", p)
    if re.search(r"[$%`]", norm):
        return Finding("judge", "fs-variable", f"{label} of a path built from variables ({p})", p)
    if norm.startswith("~"):
        return Finding("ask", "fs-outside", f"{label} in the home folder, outside the project ({p})", verb_obj("delete", p))
    absolute = bool(ABS_RE.match(norm))
    if not absolute and cwd is None:
        return Finding("judge", "fs-after-cd", f"{label} of {p} after changing folder", p)
    folder = cwd or str(root)  # only a relative path reads it, and that case has a known folder
    full = os.path.normpath(norm if absolute else os.path.join(folder, norm))
    if not _inside(full, str(root)):
        if norm == "/tmp" or norm.startswith("/tmp/") or _inside(full, tempfile.gettempdir()):
            return None
        if not absolute and not _inside(folder, str(root)):
            where = Path(full).as_posix()  # a relative word means nothing once the folder moved: name the real path
            return Finding("ask", "fs-outside", f"{label} outside the project folder ({p} in {Path(folder).as_posix()}, that is {where})", verb_obj("delete", where))
        return Finding("ask", "fs-outside", f"{label} outside the project folder ({p})", verb_obj("delete", p))
    rel = Path(os.path.relpath(full, str(root))).as_posix()
    if rel in (".", "*", ".*") or rel.startswith("*"):
        return Finding("ask", "fs-project", f"{label} of the whole project folder ({p})", verb_obj("delete", p))
    if rel == ".git" or rel.startswith(".git/"):
        return Finding("ask", "fs-git", f"{label} of the repository's .git folder", verb_obj("delete", p))
    for pat in ad["filesystem"]["protected_paths"]:
        pat = pat.replace("\\", "/").strip("/")
        if fnmatch.fnmatchcase(rel, pat) or rel.startswith(pat.rstrip("/*") + "/") or pat.startswith(rel + "/"):
            return Finding("ask", "fs-protected", f"{label} of protected path {pat}", verb_obj("delete", rel))
    low_rel = os.path.normcase(rel).replace("\\", "/")
    for scratch in ad["filesystem"]["scratch_paths"]:  # after protected_paths: a protected path inside scratch space still asks
        s = os.path.normcase(scratch).replace("\\", "/")
        if low_rel == s or low_rel.startswith(s + "/"):
            return None
    if any(part in CACHE_DIRS for part in rel.split("/")):
        return None
    return Finding("judge", "fs-project-delete", f"{label} inside the project folder ({p}); recoverable only if git or a rebuild has it", rel)


def fs(toks: list[str], ad: dict[str, Any], root: Path, cwd: str | None) -> list[Finding]:
    out: list[Finding] = []
    for i, t in enumerate(toks):
        b = base(t)
        rest = toks[i + 1 :]
        targets: list[str] = []
        if i > 0 and base(toks[i - 1]) not in COMMAND_PREFIXES:
            continue  # an argument of another command, such as the `rm` of `aws s3 rm`
        if b in ("rm", "remove-item", "ri", "rd", "rmdir", "del", "erase"):
            flags = [x for x in rest if x.startswith("-") or x.lower() in ("/s", "/q")]
            ps_recurse = any(len(x) > 2 and "-recurse".startswith(x.lower()) for x in flags)
            recursive = (b == "rm" and any(RM_RECURSE.fullmatch(x) for x in flags)) or ps_recurse or "/s" in [x.lower() for x in flags]
            if not recursive:
                continue
            j = 0
            while j < len(rest):
                x = rest[j]
                if x.lower() in ("-path", "-literalpath") and j + 1 < len(rest):
                    targets.append(rest[j + 1])
                    j += 2
                elif x.lower() in PS_VALUE_FLAGS:
                    j += 2
                elif x.startswith("-") or x.lower() in ("/s", "/q"):
                    j += 1
                else:
                    targets.append(x)
                    j += 1
            label = f"{b} recursive delete"
        elif b == "find" and "-delete" in rest:
            targets = rest[: next((k for k, x in enumerate(rest) if x.startswith("-")), len(rest))] or ["."]
            label = "find -delete"
        else:
            continue
        for p in targets:
            f = path_finding(p, ad, root, cwd, label)
            if f:
                out.append(f)
        break
    return out


RMTREE_RE = re.compile(r"\brmtree\s*\(\s*(?:[rRfF]?([\"'])(.*?)\1|([^)]*))")


def code_rmtree(s: str, ad: dict[str, Any], root: Path) -> list[Finding]:
    out = []
    for m in RMTREE_RE.finditer(s):
        if m.group(2) is not None:
            f = path_finding(m.group(2), ad, root, str(root), "rmtree")
        else:
            expr = m.group(3).strip()
            f = Finding("judge", "fs-variable", f"rmtree of a path the reviewer cannot read ({expr})", expr)
        if f:
            out.append(f)
    return out
