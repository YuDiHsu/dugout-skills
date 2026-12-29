"""File-system rules: deleting paths, `rmtree` calls in code."""

from __future__ import annotations

import fnmatch
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .core import Finding, RANK, base, verb_obj
from .shell import ABS_RE, COMMAND_PREFIXES


HOME_RE = re.compile(r"(?:~|\$home|\$\{home\}|\$env:userprofile|%userprofile%|%homepath%)(?:/\*?)?")
RM_RECURSE = re.compile(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive")
PS_VALUE_FLAGS = {"-exclude", "-include", "-filter", "-credential", "-stream"}
# tool caches that rebuild themselves; deleting them inside the project is routine
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis", ".tox", ".nox", ".cache"}


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(folder))
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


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


def path_finding(p: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str, links: bool = False) -> Finding | None:
    """The rules for deleting p, read as written and with `.`, `..` and doubled slashes resolved; the stricter answer
    holds, so resolving never lowers one. `cwd` is the folder relative paths are read from (the project root until a cd
    moves it); None is unknown. `links`: the call makes a link, so a `..` after a name may lead elsewhere and the path
    is judged at least."""
    as_written = p.replace("\\", "/")
    found = _rules_of(as_written, False, p, p, ad, root, cwd, label)
    norm, above_home = normalised(p)
    if above_home or norm != as_written:
        # `..` names another path than the text does: the finding and its object say which
        shown = f"{p}, that is {norm}" if ".." in as_written.split("/") else p
        read = _rules_of(norm, above_home, p, shown, ad, root, cwd, label)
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


def _rules_of(norm: str, above_home: bool, name: str, shown: str, ad: dict[str, Any], root: Path, cwd: str | None, label: str) -> Finding | None:
    """The rules for one reading `norm` of a path; `name` is what a finding's object calls it, `shown` its reason."""
    low = norm.lower().rstrip("/") or "/"
    if above_home or low in ("/", "/*") or HOME_RE.fullmatch(low) or re.fullmatch(r"[a-z]:(?:/\*)?", low):
        return Finding("block", "fs-root", f"{label} removes the file-system root or the home folder ({shown})", name)
    if re.search(r"[$%`]", norm):
        return Finding("judge", "fs-variable", f"{label} of a path built from variables ({shown})", name)
    if norm.startswith("~"):
        return Finding("ask", "fs-outside", f"{label} in the home folder, outside the project ({shown})", verb_obj("delete", name))
    absolute = bool(ABS_RE.match(norm))
    if not absolute and cwd is None:
        return Finding("judge", "fs-after-cd", f"{label} of {shown} after changing folder", name)
    folder = cwd or str(root)  # only a relative path reads it, and that case has a known folder
    full = os.path.normpath(norm if absolute else os.path.join(folder, norm))
    if not _inside(full, str(root)):
        if norm == "/tmp" or norm.startswith("/tmp/") or _inside(full, tempfile.gettempdir()):
            return None
        if not absolute and not _inside(folder, str(root)):
            where = Path(full).as_posix()  # a relative word means nothing once the folder moved: name the real path
            return Finding("ask", "fs-outside", f"{label} outside the project folder ({name} in {Path(folder).as_posix()}, that is {where})", verb_obj("delete", where))
        return Finding("ask", "fs-outside", f"{label} outside the project folder ({shown})", verb_obj("delete", name))
    rel = Path(os.path.relpath(full, str(root))).as_posix()
    if rel in (".", "*", ".*") or rel.startswith("*"):
        return Finding("ask", "fs-project", f"{label} of the whole project folder ({shown})", verb_obj("delete", name))
    if rel == ".git" or rel.startswith(".git/"):
        return Finding("ask", "fs-git", f"{label} of the repository's .git folder", verb_obj("delete", name))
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


def fs(toks: list[str], ad: dict[str, Any], root: Path, cwd: str | None, links: bool = False, hidden: str | None = None) -> list[Finding]:
    """`hidden` is a word of the command that hides_dots says the path rules cannot read: such a delete is judged at least."""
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
            f = path_finding(p, ad, root, cwd, label, links)
            if f:
                out.append(f)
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
