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


def _folder_scope(p: str, full: str, root: Path) -> tuple[str, str, bool] | None:
    """("delete", "folder F") for a target strictly inside a folder F that is strictly inside the home folder, apart
    from the project: what the owner may approve for a while. No folder that starts with a dot (keys, settings,
    repositories) and no application data."""
    if any(c in p for c in "\"'{}$%`") or ".." in p.replace("\\", "/").split("/"):
        return None
    folder, name = os.path.split(full)
    if not name or name.startswith(".") or re.search(r"[*?\[]", folder) or os.path.islink(full):
        return None
    try:
        home, real = os.path.realpath(str(Path.home())), os.path.realpath(folder)
        project = os.path.realpath(str(root))
    except (OSError, ValueError, RuntimeError, KeyError):
        return None
    if real == home or not _inside(real, home) or _inside(real, project) or _inside(project, os.path.realpath(full)):
        return None
    parts = Path(os.path.relpath(real, home)).parts
    if any(x.startswith(".") or x.lower() in ("appdata", "library") for x in parts):
        return None
    return ("delete", f"folder {Path(real).as_posix()}", False)


# words and calls that make a link: after one, `..` may not lead where the text says
LINK_RE = re.compile(
    r"symlink|hardlink|mklink|link_to|(?<![\w.-])(?:ln|link|junction)(?![\w-])"
    r"|(?<![\w.-])cp(?:\s+-{1,2}[\w=-]+)*\s+(?:-\w*[sl]\w*|--symbolic-link|--link)(?![\w-])",
    re.I,
)
HOME_PREFIX = r"(?:~[^/]*|\$home(?!\w)|\$\{home\}|\$env:userprofile|%userprofile%|%homepath%)(?=/|$)"
PREFIX_RE = re.compile(rf"{HOME_PREFIX}|[a-z]:/?|/+", re.I)


def normalised(p: str) -> tuple[str, bool]:
    """p with `.`, `..` and doubled slashes resolved as text, and whether it climbs above the home folder it starts
    at. A path with a variable past its start is returned as written; `..` never climbs above a root, a drive or a
    network share."""
    norm = p.replace("\\", "/")
    share = re.match(r"//[^/]+/[^/]+", norm) if p.startswith("\\\\") or os.name == "nt" else None
    m = share or PREFIX_RE.match(norm)
    prefix = m.group() if m else ""
    rest = norm[len(prefix) :]
    if re.search(r"[$%`]", rest):
        return norm, False
    home = bool(prefix) and not share and prefix[0] in "~$%"
    rooted = bool(share) or (not home and prefix.endswith("/"))
    parts: list[str] = []
    for c in rest.split("/"):
        if c in ("", "."):
            continue
        if c == "..":
            if parts and parts[-1] != "..":
                parts.pop()
                continue
            if rooted:
                continue
        parts.append(c)
    joined = "/".join(parts)
    if home:
        above = bool(parts) and parts[0] == ".." and all(c in ("..", "*") for c in parts)
        return (f"{prefix}/{joined}" if joined else prefix), above
    if share:
        return (f"{prefix}/{joined}" if joined else prefix), False
    if prefix.startswith("/"):
        return "/" + joined, False
    return prefix + joined or ".", False


def _past_a_name(p: str) -> bool:
    """A `..` that follows a name."""
    named = False
    for c in p.replace("\\", "/").split("/"):
        if c == ".." and named:
            return True
        named = named or c not in ("", ".", "..")
    return False


def path_finding(p: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str, links: bool = False) -> Finding | None:
    """The rules for deleting p, read with `.`, `..` and doubled slashes resolved. `cwd` is the folder relative paths
    are read from (the project root until a cd moves it); None is unknown. `links`: the call creates a link, so a
    `..` after a name may lead elsewhere and the path is judged at least."""
    norm, above_home = normalised(p)
    as_written = p.replace("\\", "/")
    # what the finding says and its object name: the path as written, or what `..` makes of it
    real = norm if ".." in as_written.split("/") and norm != as_written else p
    shown = p if real is p else f"{p}, that is {norm}"
    f = _rules_of(p, norm, above_home, real, shown, ad, root, cwd, label)
    if links and (f is None or f.decision == "judge") and _past_a_name(p):
        return Finding("judge", "fs-link", f"{label} of {p}: the call creates a link, so `..` may lead elsewhere", p)
    return f


def _rules_of(p: str, norm: str, above_home: bool, real: str, shown: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str) -> Finding | None:
    low = norm.lower().rstrip("/") or "/"
    if above_home or low in ("/", "/*") or HOME_RE.fullmatch(low) or re.fullmatch(r"[a-z]:(?:/\*)?", low):
        return Finding("block", "fs-root", f"{label} removes the file-system root or the home folder ({shown})", p)
    if re.search(r"[$%`]", norm):
        return Finding("judge", "fs-variable", f"{label} of a path built from variables ({p})", p)
    if norm.startswith("~"):
        scope = _folder_scope(p, os.path.normpath(os.path.expanduser(norm)), root) if norm.startswith("~/") else None
        return Finding("ask", "fs-outside", f"{label} in the home folder, outside the project ({shown})", verb_obj("delete", real), scope=scope)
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
            return Finding("ask", "fs-outside", f"{label} outside the project folder ({p} in {Path(folder).as_posix()}, that is {where})", verb_obj("delete", where), scope=_folder_scope(p, full, root))
        return Finding("ask", "fs-outside", f"{label} outside the project folder ({shown})", verb_obj("delete", real), scope=_folder_scope(p, full, root))
    rel = Path(os.path.relpath(full, str(root))).as_posix()
    if rel in (".", "*", ".*") or rel.startswith("*"):
        return Finding("ask", "fs-project", f"{label} of the whole project folder ({shown})", verb_obj("delete", real))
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
    return Finding("judge", "fs-project-delete", f"{label} inside the project folder ({shown}); recoverable only if git or a rebuild has it", rel)


def fs(toks: list[str], ad: dict[str, Any], root: Path, cwd: str | None, words: list[str | None] | None = None, links: bool = False) -> list[Finding]:
    """`words` is target_words of the text toks came from: redirections are not targets."""
    out: list[Finding] = []
    for i, t in enumerate(toks):
        b = base(t)
        rest = toks[i + 1 :]
        args = rest if words is None else words[i + 1 :]  # aligned with rest, None for a redirection
        targets: list[str | None] = []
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
                    targets.append(args[j + 1])
                    j += 2
                elif x.lower() in PS_VALUE_FLAGS:
                    j += 2
                elif x.startswith("-") or x.lower() in ("/s", "/q"):
                    j += 1
                else:
                    targets.append(args[j])
                    j += 1
            label = f"{b} recursive delete"
        elif b == "find" and "-delete" in rest:
            targets = [a for a in args[: next((k for k, x in enumerate(rest) if x.startswith("-")), len(rest))] if a is not None] or ["."]
            label = "find -delete"
        else:
            continue
        for p in targets:
            f = None if p is None else path_finding(p, ad, root, cwd, label, links)
            if f:
                out.append(f)
        break
    return out


RMTREE_RE = re.compile(r"\brmtree\s*\(\s*(?:[rRfF]?([\"'])(.*?)\1|([^)]*))")


def code_rmtree(s: str, ad: dict[str, Any], root: Path, links: bool = False) -> list[Finding]:
    out = []
    for m in RMTREE_RE.finditer(s):
        if m.group(2) is not None:
            f = path_finding(m.group(2), ad, root, str(root), "rmtree", links)
        else:
            expr = m.group(3).strip()
            f = Finding("judge", "fs-variable", f"rmtree of a path the reviewer cannot read ({expr})", expr)
        if f:
            out.append(f)
    return out
