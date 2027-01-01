"""File-system rules: deleting paths, `rmtree` calls in code."""

from __future__ import annotations

import fnmatch
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .core import Finding, RANK, base, verb_obj
from .shell import ABS_RE, COMMAND_PREFIXES, GIT_BASH_DRIVE_RE, _cd_folder
from .worktrees import glob_link, inside as _inside, nothing_there, placed, resolved, same


HOME_RE = re.compile(r"(?:~|\$home|\$\{home\}|\$env:userprofile|%userprofile%|%homepath%)(?:/\*?)?")
RM_RECURSE = re.compile(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive")
PS_VALUE_FLAGS = {"-exclude", "-include", "-filter", "-credential", "-stream"}
TRUNCATE_VALUE_FLAGS = ("-s", "-cs", "-r", "--size", "--reference")
# tool caches that rebuild themselves; deleting them inside the project is routine
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis", ".tox", ".nox", ".cache"}


def _in_temp(norm: str, full: str) -> bool:
    """`/tmp` is a temp folder on Windows too: Git Bash mounts the user's own there, other programs read `C:/tmp`."""
    posix = Path(full).as_posix()  # what a word is after `cd /tmp`
    return any(p == "/tmp" or p.startswith("/tmp/") for p in (norm, posix)) or _inside(full, tempfile.gettempdir())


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


def hides_dots(word: str) -> bool:
    """The shell can read this word, as written, as a path that leaves the folder its text starts in, which the path
    rules do not see: quotes or backslashes hiding a `.` or `..` part, a glob that matches them, or braces."""
    value: list[str] = []
    shape: list[str] = []  # the value with quoted glob and brace characters blanked
    quote = ""
    i = 0
    while i < len(word):
        c, quoted = word[i], bool(quote)
        if c == quote:
            quote = ""
            i += 1
            continue
        if not quote and c in "\"'":
            quote = c
            i += 1
            continue
        if c == "\\" and quote != "'" and (not quote or word[i + 1 : i + 2] in ('"', "\\", "$", "`")):
            i += 1
            c, quoted = word[i : i + 1], True
            if not c:
                return True  # a trailing backslash: the word goes on
        value.append(c)
        shape.append("_" if quoted and c in "*?[]{}" else c)
        i += 1
    text, seen = "".join(value), "".join(shape)
    written = word[1:-1] if len(word) > 1 and word[0] == word[-1] and word[0] in "\"'" and word[0] not in word[1:-1] else word
    if sum(x in (".", "..") for x in text.split("/")) > sum(x in (".", "..") for x in written.split("/")):
        return True
    for part in seen.split("/"):
        if part not in (".", "..") and (part.startswith(".") or re.match(r"\[[^\]]*\.", part)) and re.search(r"[*?\[]", part):
            return True
    return "{" in seen and "}" in seen and ("." in text or re.search(r"\{[^}]*/", seen) is not None)


def path_finding(p: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str, links: bool = False, sure: bool = True) -> Finding | None:
    """The rules for deleting p, read as written and with `.`, `..` and doubled slashes resolved; the stricter answer
    holds, so resolving never lowers one. `cwd` is the folder relative paths are read from (the project root until a cd
    moves it); None is unknown. `links`: the call makes a link, so a `..` after a name may lead elsewhere and the path
    is judged at least. `sure`: surely_moved(the call)."""
    as_written = p.replace("\\", "/")
    found = _rules_of(as_written, False, p, p, ad, root, cwd, label, sure)
    norm, above_home = normalised(p)
    if above_home or norm != as_written:
        # `..` names another path than the text does: the finding and its object say which
        shown = f"{p}, that is {norm}" if ".." in as_written.split("/") else p
        read = _rules_of(norm, above_home, p, shown, ad, root, cwd, label, sure)
        if read and (found is None or RANK[read.decision] >= RANK[found.decision]):
            found = read
    past = _past_a_name(p)
    if past and found and found.decision == "ask":
        # a link before the `..` leads elsewhere than the text: a remembered Yes is for this spelling, in this folder
        moved = cwd and not ABS_RE.match(as_written) and not as_written.startswith("~") and os.path.normpath(cwd) != os.path.normpath(str(root))
        found.obj = verb_obj("delete", f"{Path(cwd).as_posix()}/{p}" if cwd and moved else p)
    if links and (found is None or found.decision == "judge") and past:
        return Finding("judge", "fs-link", f"{label} of {p}: the call creates a link, so `..` may lead elsewhere", p)
    return found


def _rules_of(norm: str, above_home: bool, name: str, shown: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str, sure: bool) -> Finding | None:
    """The rules for one reading `norm` of a path; `name` is what a finding's object calls it, `shown` its reason."""
    low = norm.lower().rstrip("/") or "/"
    if above_home or low in ("/", "/*") or HOME_RE.fullmatch(low) or re.fullmatch(r"[a-z]:(?:/\*)?", low):
        return Finding("block", "fs-root", f"{label} removes the file-system root or the home folder ({shown})", name)
    if re.search(r"[$%`]", norm):
        return Finding("judge", "fs-variable", f"{label} of a path built from variables ({shown})", name)
    if norm.startswith("~"):
        home = _cd_folder(norm, None)
        return (_owners_own(home, shown, ad, root, label) if home else None) or Finding("ask", "fs-outside", f"{label} in the home folder, outside the project ({shown})", verb_obj("delete", name))
    absolute = bool(ABS_RE.match(norm))
    if not absolute and cwd is None:
        return Finding("judge", "fs-after-cd", f"{label} of {shown} after changing folder", name)
    folder = cwd or str(root)  # only a relative path reads it, and that case has a known folder
    full = os.path.normpath(norm if absolute else os.path.join(folder, norm))
    followed = absolute or sure or not re.match(r"/tmp(?:/|$)", Path(folder).as_posix())
    if followed and not _inside(full, str(root)) and _in_temp(norm, full):
        return None
    place, found = _placed(full, name, shown, ad, root, label)
    real = resolved(full)
    if place:
        link = "" if found and found.decision == "ask" else glob_link(full)
        if link:
            return Finding("ask", "fs-outside", f"{label} with a glob that can match a link or a folder the reviewer cannot list ({shown}: {Path(link).as_posix()})", verb_obj("delete", Path(full).as_posix()))
        if same(real, full):
            return found
        there, linked = _placed(real, name, f"{shown}, that is {Path(real).as_posix()}", ad, root, label)
        asks = linked is not None and linked.decision == "ask"
        if there != place and not asks and not _in_temp(real, real):  # a link on the way leads out of the folder
            linked = Finding("ask", "fs-outside", f"{label} through a link that leads outside ({shown}, that is {Path(real).as_posix()})", verb_obj("delete", Path(real).as_posix()))
        return linked if linked and (found is None or RANK[linked.decision] > RANK[found.decision]) else found
    kept = _owners_own(real, shown, ad, root, label) or _owners_own(_cd_folder(norm, folder) or real, shown, ad, root, label)
    if kept:
        return kept
    if not absolute and not _inside(folder, str(root)):
        where = Path(full).as_posix()  # a relative word means nothing once the folder moved: name the real path
        return Finding("ask", "fs-outside", f"{label} outside the project folder ({name} in {Path(folder).as_posix()}, that is {where})", verb_obj("delete", where))
    return Finding("ask", "fs-outside", f"{label} outside the project folder ({shown})", verb_obj("delete", name))


def _placed(full: str, name: str, shown: str, ad: dict[str, Any], root: Path, label: str) -> tuple[str, Finding | None]:
    """(the folder that rules over the path `full`, the finding): the project, its counterpart in another worktree, "*"
    for a whole worktree or the repository itself (always the owner's), or "" outside of all of them."""
    real_root = resolved(str(root))
    if _inside(full, real_root):
        full = os.path.normpath(os.path.join(str(root), os.path.relpath(full, real_root)))
    if _inside(full, str(root)):
        return str(root), _in_project(full, str(root), name, shown, ad, label)
    kind, project = placed(full, str(root))
    obj = verb_obj("delete", Path(full).as_posix())
    if kind == "whole":
        return "*", Finding("ask", "fs-project", f"{label} of a whole worktree of this repository, or of a folder that holds one ({shown})", obj)
    if kind == "git":
        return "*", Finding("ask", "fs-git", f"{label} of the repository's .git folder, or of a folder that holds it ({shown})", obj)
    return project, _in_project(full, project, name, shown, ad, label, True) if project else None


def _owners_own(full: str, shown: str, ad: dict[str, Any], root: Path, label: str) -> Finding | None:
    """The finding for another spelling `full` of a path that reads as outside, when it is one that stays with the owner."""
    found = _placed(full, Path(full).as_posix(), shown, ad, root, label)[1]
    return found if found and found.decision == "ask" else None


def _in_project(full: str, project: str, name: str, shown: str, ad: dict[str, Any], label: str, worktree: bool = False) -> Finding | None:
    """The rules for a path inside `project`: the project folder, or with `worktree` its counterpart in another worktree of
    the repository. There a finding's object is the whole path, so a Yes for it is none for the project's own folder."""
    rel = Path(os.path.relpath(full, project)).as_posix()
    low_rel = os.path.normcase(rel).replace("\\", "/")
    where, obj = "the project folder", rel
    if worktree:
        where, obj = "another worktree of this repository", Path(full).as_posix()
        name = obj
    if rel in (".", "*", ".*") or rel.startswith("*"):
        return Finding("ask", "fs-project", f"{label} of the whole {'worktree' if worktree else 'project folder'} ({shown})", verb_obj("delete", name))
    if low_rel == ".git" or low_rel.startswith(".git/"):
        return Finding("ask", "fs-git", f"{label} of the repository's .git folder", verb_obj("delete", name))
    for pat in ad["filesystem"]["protected_paths"]:
        pat = pat.replace("\\", "/").strip("/")
        low = os.path.normcase(pat).replace("\\", "/")
        if fnmatch.fnmatchcase(low_rel, low) or low_rel.startswith(low.rstrip("/*") + "/") or low.startswith(low_rel + "/"):
            return Finding("ask", "fs-protected", f"{label} of protected path {pat}" + (f" in {where}" if worktree else ""), verb_obj("delete", obj))
    for scratch in ad["filesystem"]["scratch_paths"]:  # after protected_paths: a protected path inside scratch space still asks
        s = os.path.normcase(scratch).replace("\\", "/")
        if low_rel == s or low_rel.startswith(s + "/"):
            return None
    if any(part in CACHE_DIRS for part in rel.split("/")):
        return None
    return Finding("judge", "fs-project-delete", f"{label} inside {where} ({shown}); recoverable only if git or a rebuild has it", obj)


def _is_gone(p: str, cwd: str | None) -> bool:
    """The literal path p, read from cwd, holds nothing (worktrees.nothing_there)."""
    norm = p.replace("\\", "/")
    if _past_a_name(p) or norm.startswith(("//", "~")) or (os.name == "nt" and norm.startswith("/")):
        return False  # on Windows each program puts `/x` somewhere else
    if ABS_RE.match(norm):
        return nothing_there(os.path.normpath(norm))
    # when the cd to cwd failed, the word means another path; `/tmp` without a drive is another folder in each program
    known = cwd is not None and os.path.isdir(cwd) and (os.name != "nt" or os.path.splitdrive(cwd)[0] != "")
    return cwd is not None and known and same(resolved(cwd), cwd) and nothing_there(os.path.normpath(os.path.join(cwd, norm)))


def fs(toks: list[str], ad: dict[str, Any], root: Path, cwd: str | None, links: bool = False, hidden: str | None = None, literal: bool = False, sure: bool = True) -> list[Finding]:
    """`hidden` is a word of the command that hides_dots says the path rules cannot read: such a delete is judged at least.
    `literal`: every word means what it says and nothing in the call can fill a folder first, so a delete outside the
    project passes when nothing is there."""
    out: list[Finding] = []
    for i, t in enumerate(toks):
        b = base(t)
        rest = toks[i + 1 :]
        targets: list[str] = []
        outside: list[str] = []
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
        elif b == "truncate":
            sizes = re.findall(r"(?:^|\0)(?:-[co]*s\0?|--size[=\0])([^\0]*)", "\0".join(rest))
            if sizes and all(s[:1] in ("+", ">") for s in sizes):
                continue  # the file only grows
            j = 0
            while j < len(rest):
                if rest[j] in TRUNCATE_VALUE_FLAGS:
                    j += 1
                elif not rest[j].startswith("-"):
                    targets.append(rest[j])
                j += 1
            label = "truncate (cuts the content)"
        elif b == "find" and "-delete" in rest:
            targets = rest[: next((k for k, x in enumerate(rest) if x.startswith("-")), len(rest))] or ["."]
            label = "find -delete"
        else:
            continue
        for p in targets:
            drive = GIT_BASH_DRIVE_RE.match(p) if os.name == "nt" and p[2:3] == "/" else None
            if drive:  # Git Bash `/c/x` is `C:/x`; `/f` alone is a switch of `del`
                p = f"{drive.group(1).upper()}:/{p[3:]}"
            f = path_finding(p, ad, root, cwd, label, links, sure)
            if f:
                out.append(f)
                if f.rule == "fs-outside":
                    outside.append(p)
        if outside and literal and i == 0 and b == "rm" and not hidden and all(_is_gone(p, cwd) for p in outside):
            out = [f for f in out if f.rule != "fs-outside"]
        if hidden and targets and not any(RANK[f.decision] >= RANK["judge"] for f in out):
            out.append(Finding("judge", "fs-hidden-path", f"{label} of {hidden}: the shell can read this as a path outside the folder it starts in", hidden))
        break
    return out


RMTREE_RE = re.compile(r"\brmtree\s*\(\s*(?:[rRfF]?([\"'])(.*?)\1|([^)]*))")


def code_rmtree(s: str, ad: dict[str, Any], root: Path, links: bool = False, start: str | None = None) -> list[Finding]:
    out = []
    for m in RMTREE_RE.finditer(s):
        if m.group(2) is not None:
            f = path_finding(m.group(2), ad, root, start or str(root), "rmtree", links)
        else:
            expr = m.group(3).strip()
            f = Finding("judge", "fs-variable", f"rmtree of a path the reviewer cannot read ({expr})", expr)
        if f:
            out.append(f)
    return out
