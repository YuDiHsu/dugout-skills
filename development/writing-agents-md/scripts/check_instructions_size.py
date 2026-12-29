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
(default: the current folder). Caps: --max-lines and --max-bytes per file, --chain-max-lines and --chain-max-bytes for
the whole chain (default off).

--max-lines defaults to 200, the house default for an instruction file (the figure Claude Code's memory documentation
gives per CLAUDE.md file), whatever the project pins for. The project's lock, `<root>/.agents/skills.lock.json`, section
`harnesses` (the facts `install.py` copied from its registry), can only tighten it: a recorded harness whose instruction
file only imports AGENTS.md (`generate: import-only`) loads AGENTS.md with that file, so its `always_loaded` cap applies
when it is smaller, and its `max_bytes` becomes the default of --max-bytes. The import syntax and the hop limit are the
recorded harnesses' too (the deepest limit). A lock with no `harnesses` section (a pin older than v0.6.0) and no lock at
all use the built-in figures (200 lines per file, `@path` imports, four hops), and the output says so. A lock whose
facts are malformed (a `registry` without `harnesses`, a cap that is not a whole number, an import syntax that is not
one word followed by `{path}`) is a usage error. An explicit option always wins.

Exit status: 0 every file and chain is within the caps, 1 a cap is exceeded, 2 usage error (no file found, a path
outside --root, a cap below 1).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

INSTRUCTION_NAME = "AGENTS.md"  # the hand-written source (PRINCIPLES §2.5), not a harness fact
LOCK_REL = ".agents/skills.lock.json"  # where a project's lock lives; found before any harness fact is known
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox"}
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
CODE_SPAN_RE = re.compile(r"`[^`\n]*`")
TRAILING_PUNCT = ".,;:!?)]}\"'"


class UsageError(Exception):
    """Bad arguments or paths (exit 2)."""


def import_pattern(syntax: str) -> "re.Pattern[str]":
    """The regex for an import written `prefix{path}`: the prefix not glued to a word, a backtick or itself."""
    prefix = syntax[: -len("{path}")]
    return re.compile(r"(?<![\w`" + re.escape(prefix[-1]) + r"])" + re.escape(prefix) + r"(\S+)")


class Rules(NamedTuple):
    """What a loaded chain follows and where a file is capped, from the lock or the built-in Claude Code figures."""

    patterns: Tuple["re.Pattern[str]", ...]
    max_depth: int
    max_lines: Optional[int]
    max_bytes: Optional[int]
    note: str


HOUSE_MAX_LINES = 200  # the default cap of one instruction file whatever the harness; a lock can only lower it
SYNTAX_RE = re.compile(r"[^\s{}\x00-\x1f\x7f]+\{path\}")  # an import syntax: one word, then {path}
# Built-in figures (Claude Code's memory documentation: imports four hops deep, written `@path`): used only when the
# project has no lock or a lock with no `harnesses` section (a pin older than v0.6.0).
FALLBACK = Rules((import_pattern("@{path}"),), 4, HOUSE_MAX_LINES, None, f"note: no harness facts in the lock (no lock, or a pin older than v0.6.0); using the built-in figures: {HOUSE_MAX_LINES} lines per file, @path imports, four hops")


def whole(value: object) -> bool:
    return type(value) is int and value >= 1


def rules_from_lock(root: Path) -> Rules:
    """The caps and import rules of the project at `root` from its lock; FALLBACK when the lock has no harness facts.
    UsageError for facts that cannot be used as written (a lock can be edited by hand): never a silent default."""
    lock_path = root / LOCK_REL
    lock: dict = {}
    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise UsageError(f"cannot read {lock_path}; fix or delete it")
        if not isinstance(lock, dict):
            raise UsageError(f"{lock_path} is not a skills lock; fix or delete it")
    repin = "re-pin with install.py project --force"
    if "harnesses" not in lock:
        if "registry" in lock:  # written by v0.6.0 or later, so the facts were there: not an older pin
            raise UsageError(f"{lock_path} names a `registry` but has no `harnesses` section (removed by hand?); {repin}")
        return FALLBACK
    records = lock["harnesses"]
    if not isinstance(records, dict) or not records:
        raise UsageError(f"the `harnesses` section of {lock_path} is not a non-empty object; {repin}")
    patterns: Dict[str, "re.Pattern[str]"] = {}
    depth = 1
    lines: List[int] = [HOUSE_MAX_LINES]
    sizes: List[int] = []
    capped: List[str] = []
    for hid, record in sorted(records.items()):
        if not isinstance(record, dict):
            raise UsageError(f"harness {hid!r}: the lock's facts are not an object; {repin}")
        ins = record.get("instructions")
        if not isinstance(ins, dict):
            ins = {}
        if not (ins.get("generate") == "none" and "import" in ins and ins["import"] is None):  # null: the harness has no import syntax
            imp = ins.get("import")
            if not isinstance(imp, dict):
                imp = {}
            syntax, hops = imp.get("syntax"), imp.get("max_depth")
            if not isinstance(syntax, str) or SYNTAX_RE.fullmatch(syntax) is None or not isinstance(hops, int) or not whole(hops):
                raise UsageError(f"harness {hid!r}: instructions.import in the lock needs a `syntax` of one word followed by {{path}} and a whole `max_depth`; {repin}")
            patterns[syntax] = import_pattern(syntax)
            depth = max(depth, hops)
        loaded = record.get("always_loaded")
        if not isinstance(loaded, dict):
            loaded = {}
        for key, bucket in (("max_lines", lines), ("max_bytes", sizes)):
            value = loaded.get(key)
            if value is not None and not whole(value):
                raise UsageError(f"harness {hid!r}: always_loaded.{key} in the lock is {value!r}, not null or a whole number of at least 1; {repin}")
            if value is not None and ins.get("generate") == "import-only":  # the file that imports AGENTS.md loads it, so its cap binds AGENTS.md
                bucket.append(value)
                capped.append(f"{hid} {value} {key[4:]}")
    note = f"note: imports from the lock's harness facts; caps: {HOUSE_MAX_LINES} lines per file by default" + (f", and from the lock {', '.join(capped)} (the smallest applies)" if capped else "; no recorded harness lowers it")
    return Rules(tuple(patterns.values()), depth, min(lines), min(sizes) if sizes else None, note)


def count_lines(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def import_targets(text: str, source: Path, rules: Rules = FALLBACK) -> List[Path]:
    """Files named by imports in text (`@path` for Claude Code and omp), resolved against the importing file, existing files only."""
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
        text_line = CODE_SPAN_RE.sub("", line)
        for pattern in rules.patterns:
            for m in pattern.finditer(text_line):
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


def collect(path: Path, cache: Dict[Path, bytes], seen: set, depth: int = 0, rules: Rules = FALLBACK) -> List[Path]:
    """The file itself plus its imports, depth first, each file once."""
    path = path.resolve()
    if path in seen:
        return []
    seen.add(path)
    data = cache.setdefault(path, read_file(path))
    files = [path]
    if depth < rules.max_depth:
        text = data.decode("utf-8-sig", errors="replace")
        for target in import_targets(text, path, rules):
            files.extend(collect(target, cache, seen, depth + 1, rules))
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


def chain_of(file: Path, root: Path, cache: Dict[Path, bytes], rules: Rules = FALLBACK) -> List[Path]:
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
            members.extend(collect(candidate, cache, seen, 0, rules))
    if file not in seen:
        members.extend(collect(file, cache, seen, 0, rules))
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
    rules = rules_from_lock(root)
    max_lines = args.max_lines if args.max_lines is not None else rules.max_lines
    max_bytes = args.max_bytes if args.max_bytes is not None else rules.max_bytes
    print(rules.note)
    cache: Dict[Path, bytes] = {}
    failed = 0
    for file in files:
        data = cache.setdefault(file, read_file(file))
        lines, size = count_lines(data), len(data)
        bad = over(lines, max_lines) or over(size, max_bytes)
        failed += bad
        print(f"{'OVER' if bad else 'ok  '} {show(file, root)}: lines {fmt(lines, max_lines)}, bytes {fmt(size, max_bytes)}")
        chain = chain_of(file, root, cache, rules)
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
        description=(__doc__ or "").split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__
    )
    parser.add_argument("paths", nargs="*", help="instruction files or folders to search (default: --root)")
    parser.add_argument("--root", default=".", help="project root where the loaded chain starts (default: current folder)")
    parser.add_argument("--max-lines", type=positive_int, default=None, help=f"per-file line cap (default {HOUSE_MAX_LINES}, or the smaller cap of a harness the lock records whose instruction file imports AGENTS.md)")
    parser.add_argument("--max-bytes", type=positive_int, default=None, help="per-file byte cap (default: the lock's, else off)")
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
