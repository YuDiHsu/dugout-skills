#!/usr/bin/env python3
"""The approval gate of the danger reviewer in Codex (Python 3.9+, standard library only).

It runs nothing and writes nothing. The Codex hook (codex_hook.py) rewrites a call the owner must decide into

  python -X danger-review-gate codex_gate.py <nonce> '<text for the owner>'

and the rule file `.codex/rules/danger-review.rules` makes Codex ask the owner before any command with that prefix
runs. The text is what the owner reads in that prompt; this script never reads it. When the owner says yes, Codex runs
this script, which prints one line with the nonce: the hook takes that line, after Codex's prompt, as the owner's yes
and tells the agent to send the original call again. An agent may not start this script itself; the hook denies that.

Exit status: 0."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    nonce = args[0] if args and args[0].isalnum() and args[0].isascii() else "?"
    print(f"danger-review gate {nonce}: nothing ran. This command only put the question to the owner; the review's note says what to do next.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
