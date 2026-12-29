"""Files and folders, whatever they belong to: content hashes, checks and comparisons of paths, removal."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

from .core import SKIP_NAMES

WINDOWS_ABS = re.compile(r"^[A-Za-z]:")


def tree_hash(folder: Path) -> str:
    """Content hash of a skill folder; CRLF is normalised so Windows and POSIX checkouts hash the same."""
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file() and not (set(p.relative_to(folder).parts) & SKIP_NAMES) and p.suffix != ".pyc"}
    h = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel].read_bytes()
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def file_hash(path: Path) -> str:
    data = path.read_bytes()
    if b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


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


def same_path(a: str, b: str) -> bool:
    """Two project-relative paths name the same place: compared without case where the system ignores it (Windows)."""
    return os.path.normcase(a) == os.path.normcase(b)


def lexical(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def folder_key(folder: Path) -> str:
    return os.path.normcase(str(folder.resolve()))


def remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    else:
        shutil.rmtree(path)


def remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass
