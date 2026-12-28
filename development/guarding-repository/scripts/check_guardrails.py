#!/usr/bin/env python3
"""pre-commit hook: block new lint suppressions, deleted tests and workstation paths in staged changes (Python 3.9+, standard library only).

Reads the staged diff. Fails on: added `noqa` or `type: ignore` comments in Python files (the pattern is configurable),
a removed test function that is not re-added in the same file, a deleted test file, and added absolute workstation
paths (Windows user folders, /Users/<name>, /home/<name>); container paths are allowed through --allow-path.

Exit status: 0 clean, 1 findings, 2 usage error.

Example:
  python check_guardrails.py --tests-dir tests/ --allow-path "/home/app\\b" --skip tools/hooks/
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys

TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(")
LOCAL_PATH = r"(?i)\b[a-z]:[\\/]+users[\\/]|(?<![\w.-])/Users/[A-Za-z]|(?<![\w.-])/home/[a-z]"


# The staged diff in one fixed form, whatever the user's git configuration and the attributes say (diff.mnemonicPrefix,
# diff.noprefix, an external diff or `*.py -diff` all change what a parser sees).
DIFF = ("diff", "--cached", "-U0", "-M", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short",
        "--src-prefix=a/", "--dst-prefix=b/", "--diff-filter=ACMRT")
C_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def git(*args: str) -> str:
    out = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "diff.relative=false", *args], capture_output=True, check=True).stdout
    return out.decode("utf-8", "replace")  # one file in another encoding must not stop the check of the others


def header_path(line: str) -> str:
    """The path of a `+++ b/<path>` header. git ends a name with spaces with a tab and quotes one with special characters."""
    name = line[4:].split("\t", 1)[0]
    if name.startswith('"'):
        name = re.sub(r"\\([0-7]{3}|.)", lambda m: chr(int(m[1], 8)) if len(m[1]) == 3 else C_ESCAPES.get(m[1], m[1]), name[1:-1])
    return name[2:] if name.startswith("b/") else ""  # /dev/null: the old half of a changed file type


def gone(prefix: str) -> list[str]:
    """Python files deleted from the folder, or renamed to something that is not a Python file in it."""
    def inside(path: str) -> bool:
        return path.startswith(prefix) and path.endswith(".py")

    fields = iter(git("diff", "--cached", "-M", "--name-status", "-z", "--diff-filter=DR").split("\0"))
    out = []
    for status in fields:
        if status:
            old = next(fields)
            new = next(fields) if status.startswith("R") else ""
            if inside(old) and not inside(new):
                out.append(old)
    return out


def files(diff: str):
    """Yield (path, added lines, removed lines) per file of a unified diff. `+++` and `---` are headers only between
    `diff --git` and the first `@@`; after that they are changed lines that start with `++` or `--`."""
    path, added, removed, header = None, [], [], False
    for line in diff.split("\n"):  # not splitlines: a form feed inside a line does not end it
        if line.startswith("diff --git "):
            if path is not None:
                yield path, added, removed
            path, added, removed, header = None, [], [], True
        elif header:
            if line.startswith("@@"):
                header = False
            elif line.startswith("+++ "):
                path = header_path(line)
        elif line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    if path is not None:
        yield path, added, removed


def check(diff: str, deleted: list[str], opts: argparse.Namespace) -> list[str]:
    suppress = re.compile(opts.suppress_pattern)
    local = re.compile(LOCAL_PATH)
    allow = re.compile(opts.allow_path) if opts.allow_path else None
    hits = []
    for path, added, removed in files(diff):
        if any(path.startswith(s) for s in opts.skip):
            continue
        if any("\0" in text for text in added):
            continue  # a binary file
        for text in added:
            if path.endswith(".py") and suppress.search(text):
                hits.append(f"{path}: new suppression: {text.strip()}")
            if local.search(text) and not (allow and allow.search(text)):
                hits.append(f"{path}: workstation path: {text.strip()}")
        if path.startswith(opts.tests_dir) and path.endswith(".py"):
            kept = {m[1] for t in added for m in [TEST_DEF.match(t)] if m}
            for text in removed:
                m = TEST_DEF.match(text)
                if m and m[1] not in kept:
                    hits.append(f"{path}: removed test {m[1]}")
    hits += [f"{p}: deleted test file" for p in deleted]
    return hits


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tests-dir", default="tests/", help="folder whose test functions may not be removed (default tests/)")
    p.add_argument("--suppress-pattern", default=r"#\s*(noqa\b|type:\s*ignore\b)", help="regex of forbidden new suppression comments")
    p.add_argument("--allow-path", default="", help="regex of absolute paths that are allowed (for example container paths)")
    p.add_argument("--skip", action="append", default=[], metavar="PREFIX", help="path prefix not scanned (repeatable), e.g. the hook folder")
    return p


def main() -> int:
    opts = build_parser().parse_args()
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    diff = git(*DIFF)
    hits = check(diff, gone(opts.tests_dir), opts)
    for h in hits:
        print(f"blocked: {h}", file=sys.stderr)
    if hits:
        print("Do not add suppressions, remove tests or write workstation paths; ask the owner if this is a false positive.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
