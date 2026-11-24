#!/usr/bin/env python3
"""commit-msg hook: check a commit message against Conventional Commits and the project's summary rules (Python 3.9+, standard library only).

The first line must read `<type>(<scope>): <summary>` with a type from --types; the summary must not exceed
--max-summary characters, must not end with a period, and (with --summary-script) must contain characters of that
script, to keep summaries in the project's language. A body must be separated by a blank line. Merge, revert and
fixup messages are accepted unchanged.

Exit status: 0 accepted, 1 rejected, 2 usage error.

Example (pre-commit, stage commit-msg):
  python check_commit_msg.py --summary-script cjk --max-summary 72 .git/COMMIT_EDITMSG
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

AUTO = ("Merge ", "Revert ", "fixup! ", "squash! ", "amend! ")
SCRIPTS = {"cjk": r"[\u3400-\u9fff]", "latin": r"[A-Za-z]"}


def check(text: str, types: list[str], max_summary: int, script: str) -> str | None:
    lines = [ln.rstrip("\r") for ln in text.split("\n") if not ln.startswith("#")]
    first = lines[0] if lines else ""
    if first.startswith(AUTO):
        return None
    if not first.strip():
        return "empty message"
    m = re.match(rf"^({'|'.join(map(re.escape, types))})(\([a-z0-9][a-z0-9._-]*\))?!?: (\S.*)$", first)
    if not m:
        return "first line must read <type>(<scope>): <summary> with type in " + ",".join(types)
    summary = m[3]
    if len(summary) > max_summary:
        return f"summary has {len(summary)} characters, more than {max_summary}"
    if script != "none" and not re.search(SCRIPTS[script], summary):
        return f"summary must contain {script} characters"
    if summary.endswith((".", "\u3002")):
        return "summary must not end with a period"
    if len(lines) > 1 and lines[1].strip():
        return "second line must be blank; the body starts on line three"
    return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("message_file", help="file holding the commit message (pre-commit passes it)")
    p.add_argument("--types", default="feat,fix,docs,refactor,test,chore,ci,build,perf", help="comma-separated allowed types")
    p.add_argument("--max-summary", type=int, default=72, help="maximum summary characters (default 72)")
    p.add_argument("--summary-script", choices=["none", *SCRIPTS], default="none", help="script the summary must contain")
    a = p.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    text = Path(a.message_file).read_text(encoding="utf-8")
    error = check(text, [t.strip() for t in a.types.split(",") if t.strip()], a.max_summary, a.summary_script)
    if error is None:
        return 0
    print(f"commit message rejected: {error}. Fix the message and commit again; do not bypass the hook.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
