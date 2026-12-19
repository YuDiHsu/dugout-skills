#!/usr/bin/env python3
"""Claude Code hook of the danger reviewer (Python 3.9+, standard library only).

Claude Code starts this script for a tool event and sends the event as JSON on stdin. Register it with
`danger_classify.py claude-settings` (it prints the `.claude/settings.json` block); references/claude-code.md explains it.

  claude_hook.py pre    PreToolUse on Bash, PowerShell and the file tools: allow is no answer (exit 0, no decision, Claude
                        Code's own permissions decide), block is `deny`, ask is `ask` (Claude Code's owner prompt), a judge
                        verdict goes to the adapter's judge and a refusal becomes `ask`. Where no prompt can be shown the
                        call is denied as pending and queued, or deferred (see the environment variables).
  claude_hook.py post   PostToolUse and PostToolUseFailure: a call the hook asked about that ran was approved by the owner;
                        log it, store its grant, drop it from the queue report.

Options:
  --root DIR       project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)
  --adapter FILE   adapter file (default: <root>/.agents/adapters/reviewing-dangerous-commands/adapter.md); an admin
                   who deploys the hook in managed settings points it at a file the agent cannot write
  --log FILE       log file (default: <root>/.omp/logs/danger-review.jsonl, the file the omp extension writes too)

Environment (set by whoever starts `claude`; a command the agent runs cannot change it):
  DANGER_REVIEW_NESTED=1       the hook exits at once. Set for the nested `claude -p` of the judge, so the judge's session
                               does not review itself.
  DANGER_REVIEW_HEADLESS       `pending`: an `ask` is denied as pending (and queued) because nobody can answer a prompt;
                               `defer`: with `claude -p` the call is deferred, the run ends with `stop_reason tool_deferred`
                               and `claude -p --resume <session>` asks the hook again.
  DANGER_REVIEW_APPROVE        call hashes (12 or more hex digits, shown by `danger_classify.py queue list`), separated by
                               commas or spaces, that the owner approved for this run: the hook answers `allow` for those
                               calls. A `block` is never approved.
  ANTHROPIC_API_KEY            the judge backend `api` reads it (never logged).

Failure: an input the hook cannot read blocks a PreToolUse call (exit 2, the reason on stderr); any other failure of the
review answers `ask`. Register the hook with `onFailure: block`, so a crash or timeout blocks too.
Exit status: 0 (an answer, or none), 2 (blocked: unreadable input), 2 also for a usage error."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from dc_rules.claude import NESTED_ENV, project_adapter, run  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("event", choices=("pre", "post"))
    ap.add_argument("--root", type=Path)
    ap.add_argument("--adapter", type=Path)
    ap.add_argument("--log", type=Path)
    a = ap.parse_args(argv)
    if os.environ.get(NESTED_ENV) == "1":
        return 0
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("not an object")
    except (ValueError, OSError):
        if a.event == "pre":
            sys.stderr.write("danger-review: the hook input is not readable JSON, so the call is blocked\n")
            return 2
        return 0
    root = (a.root or Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or Path.cwd())).resolve()
    outcome = run(a.event, payload, dict(os.environ), root, (a.adapter or project_adapter(root)).resolve(), _HERE.parent, a.log)
    if outcome.output is not None:
        sys.stdout.write(json.dumps(outcome.output) + "\n")
    if outcome.stderr:
        sys.stderr.write(outcome.stderr + "\n")
    return outcome.code


if __name__ == "__main__":
    raise SystemExit(main())
