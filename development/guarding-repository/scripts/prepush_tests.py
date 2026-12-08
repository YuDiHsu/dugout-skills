#!/usr/bin/env python3
"""Pre-push test selection: run the tests the pushed content needs, no fewer, and skip only when sure.

Run by pre-commit at the pre-push stage (PRE_COMMIT_FROM_REF / PRE_COMMIT_TO_REF), or by hand with
--from / --to. The changed files are the ones between the two refs. The first path that applies wins:

  none    every changed file matches a --docs glob (default `*.md`, `docs/**`): no tests run.
  passed  the pushed head commit's tree is in the passed-trees file: the same content already passed the
          whole suite on this workstation (recorded by record_passed(), see assets/conftest-record-passed.py).
  fast    --fast-args is given and no changed file matches a --slow-paths glob: run the command with them.
  full    anything else, and every case where the range cannot be computed (git error, missing or all-zero
          ref, new branch): run the whole command.

Prints `PREPUSH path=<path>: <reason>` first, then runs --command with the chosen arguments and exits with
its status (0 when nothing runs). Globs use fnmatch on forward-slash paths: `*` also crosses `/`, so
`docs/**` is everything under docs/ and `*.md` is every Markdown file at any depth.

The passed-trees file lives in the git directory (`git rev-parse --git-path <name>`), never in the working
tree; the newest 50 trees are kept. As a module this file exposes worktree_tree(root), record_passed(tree, root)
and record_if_unchanged(start_tree, root). Python 3.9+, standard library only.
Exit status: the test command's, or 0 when no tests run; 2 on a usage error.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

ZERO = re.compile(r"^0+$")
DEFAULT_DOCS = ["*.md", "docs/**"]
DEFAULT_NAME = "full-suite-passed"
DEFAULT_COMMAND = "python -m pytest"
PASSED_KEEP = 50


def _git(root: Path, *args: str, env: Optional[dict] = None) -> str:
    """Stdout of a git command run in root; raises CalledProcessError or OSError on failure."""
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout


def _passed_path(root: Path, name: str) -> Path:
    out = _git(root, "rev-parse", "--git-path", name).strip()
    return (root / out).resolve()


def worktree_tree(root: Optional[Path] = None) -> str:
    """Tree hash of the working tree as it is: tracked and untracked files that are not ignored.

    Built in a temporary index (GIT_INDEX_FILE), so the real index is untouched. Raises on a git failure.
    """
    root = Path(root or ".").resolve()
    top = Path(_git(root, "rev-parse", "--show-toplevel").strip())
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        _git(top, "add", "-A", env=env)
        return _git(top, "write-tree", env=env).strip()


def passed_trees(root: Optional[Path] = None, name: str = DEFAULT_NAME) -> Set[str]:
    try:
        path = _passed_path(Path(root or ".").resolve(), name)
        return set(path.read_text(encoding="utf-8").split()) if path.exists() else set()
    except (subprocess.CalledProcessError, OSError):
        return set()


def record_passed(tree: str, root: Optional[Path] = None, name: str = DEFAULT_NAME, keep: int = PASSED_KEEP) -> None:
    """Remember a tree on which the whole suite passed; the newest `keep` trees are kept."""
    path = _passed_path(Path(root or ".").resolve(), name)
    old = path.read_text(encoding="utf-8").split() if path.exists() else []
    rest = [t for t in old if t != tree]
    kept = rest[max(len(rest) - (keep - 1), 0):] + [tree]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def record_if_unchanged(start_tree: str, root: Optional[Path] = None, name: str = DEFAULT_NAME) -> bool:
    """Record start_tree, the content a run started on, only when the working tree still has it.

    A worktree can be shared: a file another person or agent changed during the run was never tested.
    Returns whether the tree was recorded. Raises on a git failure.
    """
    if worktree_tree(root) != start_tree:
        return False
    record_passed(start_tree, root, name)
    return True


def changed_files(root: Path, from_ref: Optional[str], to_ref: Optional[str]) -> Optional[List[str]]:
    """Files changed in from...to, or None when the range cannot be computed."""
    if not from_ref or not to_ref or ZERO.match(from_ref) or ZERO.match(to_ref):
        return None
    try:
        out = _git(root, "diff", "--name-only", "--no-renames", f"{from_ref}...{to_ref}")
    except (subprocess.CalledProcessError, OSError):
        return None
    return [p for p in out.splitlines() if p]


def tree_of(root: Path, rev: Optional[str]) -> Optional[str]:
    if not rev or ZERO.match(rev):
        return None
    try:
        return _git(root, "rev-parse", f"{rev}^{{tree}}").strip()
    except (subprocess.CalledProcessError, OSError):
        return None


def matches(path: str, globs: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def choose(
    root: Path,
    from_ref: Optional[str],
    to_ref: Optional[str],
    docs: Sequence[str] = DEFAULT_DOCS,
    slow_paths: Sequence[str] = (),
    fast_args: Sequence[str] = (),
    name: str = DEFAULT_NAME,
) -> Tuple[str, str, Optional[List[str]]]:
    """(path, reason, changed files) for a push; `full` whenever anything is uncertain."""
    files = changed_files(root, from_ref, to_ref)
    if files is None:
        return "full", "the changed files cannot be determined (git error, missing or zero ref)", None
    if all(matches(f, docs) for f in files):
        return "none", f"{len(files)} changed file(s), all documentation", files
    tree = tree_of(root, to_ref)
    if tree is None:
        return "full", "the pushed commit's tree cannot be read", files
    if tree in passed_trees(root, name):
        return "passed", f"the whole suite already passed on this content (tree {tree[:12]}) on this workstation", files
    if fast_args and not any(matches(f, slow_paths) for f in files):
        return "fast", f"no changed file matches a slow path ({len(files)} file(s))", files
    return "full", f"{len(files)} changed file(s) need the whole suite", files


def build_command(command: str, args: Sequence[str]) -> List[str]:
    cmd = shlex.split(command)
    if cmd and cmd[0] == "python":  # the interpreter running this hook, not a `python` stub on PATH
        cmd[0] = sys.executable
    return cmd + list(args)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="See the module docstring (head of this file) for the four paths.")
    ap.add_argument("--from", dest="from_ref", default=os.environ.get("PRE_COMMIT_FROM_REF"), help="remote ref (default $PRE_COMMIT_FROM_REF)")
    ap.add_argument("--to", dest="to_ref", default=os.environ.get("PRE_COMMIT_TO_REF"), help="pushed ref (default $PRE_COMMIT_TO_REF)")
    ap.add_argument("--root", type=Path, default=Path("."), help="repository folder (default: current folder)")
    ap.add_argument("--docs", action="append", metavar="GLOB", help="documentation glob; repeatable (default `*.md` and `docs/**`)")
    ap.add_argument("--slow-paths", action="append", default=[], metavar="GLOB", help="a changed file matching this glob forces the full suite; repeatable")
    ap.add_argument("--fast-args", default="", metavar="ARGS", help='arguments of the quick run, shell-quoted, e.g. \'-m "not slow"\'; needs --slow-paths')
    ap.add_argument("--command", default=DEFAULT_COMMAND, help=f"test command (default `{DEFAULT_COMMAND}`; a leading `python` is this interpreter)")
    ap.add_argument("--passed-file", default=DEFAULT_NAME, metavar="NAME", help=f"passed-trees file name in the git directory (default {DEFAULT_NAME})")
    ap.add_argument("--dry-run", action="store_true", help="print the chosen path and command, run nothing")
    a = ap.parse_args(argv)
    if a.fast_args and not a.slow_paths:
        ap.error("--fast-args needs at least one --slow-paths glob; without it every push would run only the quick tests")
    root = a.root.resolve()
    fast = shlex.split(a.fast_args)
    path, reason, files = choose(root, a.from_ref, a.to_ref, a.docs or DEFAULT_DOCS, a.slow_paths, fast, a.passed_file)
    cmd = None if path in ("none", "passed") else build_command(a.command, fast if path == "fast" else [])
    print(f"PREPUSH path={path}: {reason}")
    print(f"PREPUSH range={a.from_ref}..{a.to_ref} files={'?' if files is None else len(files)}")
    print(f"PREPUSH command={'(none)' if cmd is None else ' '.join(cmd)}")
    sys.stdout.flush()
    if cmd is None or a.dry_run:
        return 0
    try:
        return subprocess.run(cmd, cwd=str(root), check=False).returncode
    except OSError as e:
        print(f"PREPUSH cannot start the test command: {e}; fix --command", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
