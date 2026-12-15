#!/usr/bin/env python3
"""Check that instruction files stay under a size cap (Python 3.9+, standard library only).

Every AGENTS.md is loaded into the agent's context on each task, so its size is a cost that only a check keeps from
growing. For each file the script reports lines and bytes and fails when a cap is exceeded; for each file it also
measures the loaded chain: the AGENTS.md files from the root folder down to that file's folder, plus every file they
import with an `@path/to/file` line (resolved relative to the importing file, at most 4 hops deep, ignored inside code
fences and code spans; only paths that exist count). A harness that loads a nested file lazily still counts here,
because the chain is what it can load.

Usage:
  check_instructions_size.py [PATH ...] [--root DIR] [--max-lines N] [--max-bytes N]
                             [--chain-max-lines N] [--chain-max-bytes N]
PATH is an instruction file or a folder searched for files named AGENTS.md (default: the root folder; .git,
node_modules, .venv, venv, __pycache__ and .tox are skipped). --root is the project root where the chain starts
(default: the current folder). Caps: --max-lines per file (default 200, the figure Claude Code's memory
documentation gives per CLAUDE.md file), --max-bytes per file (default off), --chain-max-lines and --chain-max-bytes
for the whole chain (default off); set them to the smallest cap among the harnesses the project targets.

Exit status: 0 every file and chain is within the caps, 1 a cap is exceeded, 2 usage error (no file found, a path
outside --root, a cap below 1).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_MAX_LINES = 200
INSTRUCTION_NAME = "AGENTS.md"
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox"}
MAX_IMPORT_DEPTH = 4
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
CODE_SPAN_RE = re.compile(r"`[^`\n]*`")
IMPORT_RE = re.compile(r"(?<![\w@`])@(\S+)")
TRAILING_PUNCT = ".,;:!?)]}\"'"


class UsageError(Exception):
    """Bad arguments or paths (exit 2)."""


def count_lines(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def import_targets(text: str, source: Path) -> List[Path]:
    """Files named by `@path` imports in text, resolved against the importing file, existing files only."""
    found: List[Path] = []
    fence: Optional[str] = None
    for line in text.splitlines():
        fm = FENCE_RE.match(line)
        if fm:
            mark = fm.group(1)
            if fence is None:
                fence = mark[0] * len(mark)
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not line.strip().strip(mark[0]):
                fence = None
            continue
        if fence is not None:
            continue
        for m in IMPORT_RE.finditer(CODE_SPAN_RE.sub("", line)):
            raw = m.group(1).replace("\\ ", " ").rstrip(TRAILING_PUNCT)
            if not raw:
                continue
            target = Path(os.path.expanduser(raw))
            if not target.is_absolute():
                target = source.parent / target
            if target.is_file():
                found.append(target.resolve())
    return found


def read_file(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc}")


def collect(path: Path, cache: Dict[Path, bytes], seen: set, depth: int = 0) -> List[Path]:
    """The file itself plus its imports, depth first, each file once."""
    path = path.resolve()
    if path in seen:
        return []
    seen.add(path)
    data = cache.setdefault(path, read_file(path))
    files = [path]
    if depth < MAX_IMPORT_DEPTH:
        text = data.decode("utf-8-sig", errors="replace")
        for target in import_targets(text, path):
            files.extend(collect(target, cache, seen, depth + 1))
    return files


def discover(paths: Sequence[Path]) -> List[Path]:
    found: List[Path] = []
    for p in paths:
        if p.is_file():
            found.append(p.resolve())
        elif p.is_dir():
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                if INSTRUCTION_NAME in filenames:
                    found.append((Path(dirpath) / INSTRUCTION_NAME).resolve())
        else:
            raise UsageError(f"{p} does not exist")
    unique = sorted(set(found), key=lambda f: (len(f.parts), str(f)))
    if not unique:
        raise UsageError(f"no {INSTRUCTION_NAME} found under {', '.join(str(p) for p in paths)}")
    return unique


def chain_of(file: Path, root: Path, cache: Dict[Path, bytes]) -> List[Path]:
    """AGENTS.md files from root down to the folder of file (file included), with their imports."""
    try:
        rel = file.parent.relative_to(root)
    except ValueError:
        raise UsageError(f"{file} is outside --root {root}")
    folders = [root]
    for part in rel.parts:
        folders.append(folders[-1] / part)
    members: List[Path] = []
    seen: set = set()
    for folder in folders:
        candidate = folder / INSTRUCTION_NAME
        if candidate.is_file():
            members.extend(collect(candidate, cache, seen))
    if file not in seen:
        members.extend(collect(file, cache, seen))
    return members


def show(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def over(value: int, cap: Optional[int]) -> bool:
    return cap is not None and value > cap


def fmt(value: int, cap: Optional[int]) -> str:
    return f"{value}/{cap}" if cap is not None else str(value)


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise UsageError(f"--root {args.root} is not a folder")
    files = discover([Path(p) for p in (args.paths or [str(root)])])
    cache: Dict[Path, bytes] = {}
    failed = 0
    for file in files:
        data = cache.setdefault(file, read_file(file))
        lines, size = count_lines(data), len(data)
        bad = over(lines, args.max_lines) or over(size, args.max_bytes)
        failed += bad
        print(f"{'OVER' if bad else 'ok  '} {show(file, root)}: lines {fmt(lines, args.max_lines)}, bytes {fmt(size, args.max_bytes)}")
        chain = chain_of(file, root, cache)
        total_lines = sum(count_lines(cache[c]) for c in chain)
        total_bytes = sum(len(cache[c]) for c in chain)
        bad = over(total_lines, args.chain_max_lines) or over(total_bytes, args.chain_max_bytes)
        failed += bad
        if bad or len(chain) > 1:
            names = ", ".join(show(c, root) for c in chain)
            print(
                f"{'OVER' if bad else 'ok  '}   chain of {len(chain)} file(s): lines {fmt(total_lines, args.chain_max_lines)}, "
                f"bytes {fmt(total_bytes, args.chain_max_bytes)} ({names})"
            )
    if failed:
        print(
            f"{failed} measurement(s) over the cap. Cut what the code or a tool already shows, move a path-specific rule "
            "into a nested file or a rule file, or move a procedure into a skill (writing-agents-md, 'Growing the file').",
            file=sys.stderr,
        )
        return 1
    return 0


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__
    )
    parser.add_argument("paths", nargs="*", help="instruction files or folders to search (default: --root)")
    parser.add_argument("--root", default=".", help="project root where the loaded chain starts (default: current folder)")
    parser.add_argument("--max-lines", type=positive_int, default=DEFAULT_MAX_LINES, help=f"per-file line cap (default {DEFAULT_MAX_LINES})")
    parser.add_argument("--max-bytes", type=positive_int, default=None, help="per-file byte cap (default: off)")
    parser.add_argument("--chain-max-lines", type=positive_int, default=None, help="cap on the lines of a whole loaded chain (default: off)")
    parser.add_argument("--chain-max-bytes", type=positive_int, default=None, help="cap on the bytes of a whole loaded chain (default: off)")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
