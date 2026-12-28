#!/usr/bin/env python3
"""Decide whether a CI job has to run the checks (Python 3.9+, standard library only).

  push          only the ubuntu-latest Python 3.13 job runs (the merged pull request was checked already)
  pull_request  every job runs, except that the Windows job does nothing when only *.md files changed
  other events  every job runs

The changed files are those between HEAD^1 and HEAD, the merge commit a pull request run checks out
(`actions/checkout` needs `fetch-depth: 2`). When they cannot be listed, or none are, the job runs.

Writes `run=true` or `run=false` to the file GITHUB_OUTPUT names, and the reason to stdout.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from typing import List, Optional, Tuple


def git(*args: str, cwd: Optional[str] = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="surrogateescape").stdout


def changed_files(cwd: Optional[str] = None) -> Optional[List[str]]:
    """Paths the checked-out pull request merge commit changes against its base, or None when git cannot tell."""
    try:
        git("rev-parse", "--verify", "--quiet", "HEAD^2", cwd=cwd)  # not a merge commit: HEAD^1 is not the base
        # --no-renames: a .py renamed to .md lists the .py too
        out = git("diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", cwd=cwd)
    except (OSError, subprocess.CalledProcessError):
        return None
    return [name for name in out.split("\0") if name]


def decide(event: str, runner: str, python: str, changed: Optional[List[str]]) -> Tuple[bool, str]:
    if event == "push":
        run = runner == "ubuntu-latest" and python == "3.13"
        return run, "push to main: only ubuntu-latest Python 3.13 runs"
    if event == "pull_request" and runner.startswith("windows"):
        if not changed:
            return True, "the changed files are unknown or none: run everything"
        if all(name.endswith(".md") for name in changed):
            return False, f"only Markdown changed ({len(changed)} file(s)): the Linux jobs run the checks"
        return True, "a file that is not Markdown changed"
    return True, f"{event}: run everything"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--event", required=True, help="github.event_name")
    p.add_argument("--runner", required=True, help="the job's runner label, such as windows-latest")
    p.add_argument("--python", required=True, help="the job's Python version, such as 3.13")
    args = p.parse_args(argv)
    changed = changed_files() if args.event == "pull_request" else None
    run, reason = decide(args.event, args.runner, args.python, changed)
    line = f"run={'true' if run else 'false'}"
    print(f"{line} ({reason})")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as out:
            out.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
