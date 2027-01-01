"""The other worktrees of the project's git repository: a delete inside one is read like a delete inside the project."""

from __future__ import annotations

import fnmatch
import os
import re
import stat
from functools import lru_cache
from typing import NamedTuple

from .core import ADAPTER_REL
from .git import _git_run


SECONDS = 2  # one question to git; no answer in time means no worktree is known and the owner is asked
GLOB_ENTRIES = 5000  # entries a glob may match before the search for links gives up and the owner is asked
EMPTY_FOLDERS = 500  # folders an empty tree may hold before it counts as not empty


class Listed(NamedTuple):
    folders: tuple[str, ...]  # every worktree folder git knows, whatever its state
    live: tuple[str, ...]     # those that are checked out
    own: str                  # the one the project is in
    prefix: str               # the project folder inside it, "" for the worktree itself
    common: str               # the repository's .git folder


NONE = Listed((), (), "", "", "")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def inside(path: str, folder: str) -> bool:
    p, f = _norm(path), _norm(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _repository(folder: str) -> tuple[str, str, str] | None:
    """(worktree folder, path of `folder` in it, the repository's .git folder), or None when git cannot say."""
    res = _git_run(folder, ["rev-parse", "--show-toplevel", "--show-prefix", "--git-common-dir"], SECONDS)
    lines = res[1].splitlines() if res is not None and res[0] == 0 else []
    if len(lines) != 3 or not lines[0] or not lines[2]:
        return None
    return os.path.normpath(lines[0]), lines[1], os.path.realpath(os.path.join(folder, lines[2]))


@lru_cache(maxsize=8)
def _listed(root: str) -> Listed:
    if any(name in os.environ for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return NONE  # git would answer for another repository
    here = _repository(root)
    res = _git_run(root, ["worktree", "list", "--porcelain"], SECONDS) if here else None
    if here is None or res is None or res[0] != 0:
        return NONE
    folders: list[str] = []
    live: list[str] = []
    for block in res[1].replace("\r\n", "\n").split("\n\n"):
        first, *more = block.split("\n")
        if not first.startswith("worktree "):
            continue
        folder = os.path.normpath(first[len("worktree "):])
        folders.append(folder)
        if not any(line.split(" ")[0] in ("bare", "prunable") for line in more):
            live.append(folder)
    own = next((f for f in live if _norm(f) == _norm(here[0])), None)
    return Listed(tuple(folders), tuple(live), own, here[1], here[2]) if own else NONE


@lru_cache(maxsize=64)
def _still_ours(folder: str, common: str) -> bool:
    """The folder still holds a worktree of that repository: git's list also names one that another clone replaced."""
    found = _repository(folder)
    return found is not None and _norm(found[0]) == _norm(folder) and _norm(found[2]) == _norm(common)


def forget() -> None:
    """Ask git again: worktrees come and go between two calls."""
    _listed.cache_clear()
    _still_ours.cache_clear()


def same(a: str, b: str) -> bool:
    return _norm(a) == _norm(b)


def resolved(full: str) -> str:
    """`full` with links, junctions and Windows short names followed, as far as its words are no glob."""
    parts = re.split(r"(?<=[\\/])", full)
    glob = next((i for i, part in enumerate(parts) if re.search(r"[*?\[{]", part)), len(parts))
    try:
        return os.path.join(os.path.realpath("".join(parts[:glob])), *parts[glob:])
    except (OSError, ValueError):
        return full


def _is_link(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink():
        return True
    # a junction, which is_symlink does not name
    return os.name == "nt" and entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT


def nothing_there(full: str) -> bool:
    """`full` does not exist, or is a folder whose whole tree holds only folders; no link leads to it and none is in it.
    What cannot be read, or holds many folders, counts as something."""
    if not same(resolved(full), full):
        return False
    try:
        if not stat.S_ISDIR(os.lstat(full).st_mode):
            return False
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    folders, seen = [full], 0
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > EMPTY_FOLDERS or _is_link(entry) or not entry.is_dir(follow_symlinks=False):
                        return False
                    folders.append(entry.path)
        except OSError:
            return False
    return True


def glob_link(full: str) -> str:
    """The first link that a glob in `full`, or a word behind it, can match, or a folder on the way that cannot be listed;
    "" when there is neither. A folder that does not exist holds no link."""
    parts = re.split(r"(?<=[\\/])", full)
    glob = next((i for i, part in enumerate(parts) if re.search(r"[*?\[{]", part)), len(parts))
    folders, matched = ["".join(parts[:glob])], 0
    for part in parts[glob:]:
        word = os.path.normcase(part.rstrip("\\/"))
        after: list[str] = []
        for folder in folders:
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        name = os.path.normcase(entry.name)
                        if not (name == word or re.search(r"[\[{]", word) or fnmatch.fnmatchcase(name, word)):
                            continue
                        matched += 1
                        if _is_link(entry) or matched > GLOB_ENTRIES:
                            return entry.path
                        if entry.is_dir():
                            after.append(entry.path)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                return folder
        folders = after
    return ""


def in_repository(folder: str, root: str) -> bool:
    """`folder` lies in the project or in a worktree of its repository, whatever way either is written."""
    real = os.path.realpath(folder)
    if inside(real, os.path.realpath(root)):
        return True
    listed = _listed(root)
    return any(inside(real, os.path.realpath(f)) and _still_ours(f, listed.common) for f in listed.live)


def _takes(full: str, folder: str) -> bool:
    """Deleting `full`, which may be a glob, may take `folder` with it: it is that folder or holds it."""
    words, names = _norm(full).rstrip(os.sep).split(os.sep), _norm(folder).split(os.sep)
    for i, word in enumerate(words):
        if "**" in word:
            return True
        if i == len(names) or not (word == names[i] or re.search(r"[\[{]", word) or fnmatch.fnmatchcase(names[i], word)):
            return False
    return True


def placed(full: str, root: str) -> tuple[str, str]:
    """Where a path outside the project lies in the project's repository, as (kind, folder): "whole" for a worktree, or
    what holds one or the project; "git" for the repository's .git folder, what holds it and what is in it; "inside"
    with the folder that stands for the project in another worktree, which must hold the adapter file (a folder that was
    only registered as a worktree does not); ("", "") for anything else and when git cannot say."""
    listed = _listed(root)
    if any(_takes(full, folder) for folder in (root, *listed.folders)):
        return "whole", ""
    if listed.common and (_takes(full, listed.common) or inside(full, listed.common)):
        return "git", ""
    around = max((f for f in listed.live if inside(full, f)), key=len, default=None)
    if around is None or not _still_ours(around, listed.common):
        return "", ""
    if ".git" in os.path.relpath(full, around).lower().split(os.sep):
        return "git", ""
    project = os.path.normpath(os.path.join(around, listed.prefix))
    adapter = os.path.join(project, ADAPTER_REL)
    if around == listed.own or not inside(full, project) or os.path.islink(adapter) or not os.path.isfile(adapter):
        return "", ""
    return "inside", project
