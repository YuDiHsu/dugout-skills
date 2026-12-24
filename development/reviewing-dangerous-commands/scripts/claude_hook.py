#!/usr/bin/env python3
"""Claude Code hook of the danger reviewer (Python 3.9+, standard library only).

Claude Code starts this script for a tool event and sends the event as JSON on stdin. Register it with
`danger_classify.py claude-settings` (it prints the `.claude/settings.json` block); references/claude-code.md explains it.
Needs Claude Code 2.1.332 or later (`onFailure`, PreSkillShellCommand).

  claude_hook.py pre    PreToolUse on Bash, PowerShell and the file tools, and PreSkillShellCommand: allow is no answer
                        (exit 0, no decision, Claude Code's own permissions decide), block is `deny`, ask is `ask` (Claude
                        Code's owner prompt), a judge verdict goes to the adapter's judge and a refusal becomes `ask`. Where
                        no prompt can be shown the call is denied as pending and queued, or deferred (see the variables).
  claude_hook.py post   PostToolUse and PostToolUseFailure: a call the hook asked about that ran was approved by the owner;
                        log it, store its grant, drop it from the queue report.
  claude_hook.py prompt UserPromptSubmit: note that the owner is there, so a failure of the review that keeps repeating is
                        asked about once per prompt, not once per command. Prints nothing and never blocks.

The hook has its own wall clock: 5 seconds before the timeout its settings give it, it writes the most severe answer it
knows by then (at least `ask` once the classifier said judge or ask) and ends.

Options:
  --root DIR       project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)
  --adapter FILE   adapter file (default: <root>/.agents/adapters/reviewing-dangerous-commands/adapter.md); an admin
                   who deploys the hook in managed settings points it at a file the agent cannot write
  --log FILE       log file (default: <root>/.omp/logs/danger-review.jsonl, the file the omp extension writes too)

Environment. Set these only on the command line that starts `claude`, never in a shell profile or in the `env` block of a
settings file (they would reach every session); a command the agent runs that names one asks the owner:
  DANGER_REVIEW_HEADLESS       `pending`: an `ask` is denied as pending (and queued) because nobody can answer a prompt.
                               `defer`: ONLY for `claude -p`. The call is deferred, the run ends with `stop_reason
                               tool_deferred` and `claude -p --resume <session>` asks the hook again. In an interactive
                               session Claude Code sends a deferred call through its normal permission flow, so an allow
                               rule or auto mode could run what should have asked; in `bypassPermissions` mode the hook
                               therefore answers a pending deny instead of `defer`.
  DANGER_REVIEW_APPROVE        approval hashes (12 or more hex digits, shown by `danger_classify.py queue list`), separated
                               by commas or spaces, that the owner approved for this run: the hook answers `allow` for those
                               calls. The hash covers the tool, the text, the classifier's reading and the files the call
                               names. A `block` is never approved.
  DANGER_REVIEW_NESTED=1       set by the hook for the `claude -p` child of its judge: a hook in that child asks no judge (no
                               recursion). Everything else is reviewed as usual, so the variable exempts nothing.
  ANTHROPIC_API_KEY            the judge backend `api` reads it (never logged).

Failure: an input the hook cannot read blocks a `pre` call (exit 2, the reason on stderr); any other failure of the review
answers `ask` (a pending deny where nobody can be asked). Register the hook with `onFailure: block`, so a crash or timeout
blocks too. While the review runs, standard output is pointed at standard error, so a line printed by the project hook or a
program it starts cannot spoil the one JSON object Claude Code reads.
Exit status: 0 (an answer, or none), 2 (blocked: unreadable input), 2 also for a usage error."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from dc_rules.claude import Outcome, Watch, project_adapter, run  # noqa: E402
from dc_rules.claude_judge import MODEL_THREAD  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("event", choices=("pre", "post", "prompt"))
    ap.add_argument("--root", type=Path)
    ap.add_argument("--adapter", type=Path)
    ap.add_argument("--log", type=Path)
    a = ap.parse_args(argv)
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
    # Claude Code reads stdout as the answer only when it is one JSON object and nothing else. Keep the real stdout aside and
    # point descriptor 1 at stderr while the review runs: what the adapter's project hook, or a program it starts, prints
    # goes to stderr.
    sys.stdout.flush()
    answer_fd = os.dup(1)
    os.dup2(2, 1)

    def write(outcome: Outcome) -> None:
        if outcome.output is not None:
            data = (json.dumps(outcome.output) + "\n").encode("utf-8")
            while data:
                data = data[os.write(answer_fd, data) :]
        if outcome.stderr:
            os.write(2, (outcome.stderr + "\n").encode("utf-8", "replace"))

    watch = Watch(write)  # one answer, from here or from the clock
    watch.start()
    outcome = run(a.event, payload, dict(os.environ), root, (a.adapter or project_adapter(root)).resolve(), _HERE.parent, a.log, watch)
    try:
        sys.stdout.flush()  # what a project hook printed; losing it must not lose the answer
    except (OSError, ValueError):
        pass
    watch.answer(outcome)
    if any(t.name == MODEL_THREAD and t.is_alive() for t in threading.enumerate()):
        os._exit(outcome.code)  # an abandoned model call may hold a pipe: do not wait for it on the way out
    return outcome.code


if __name__ == "__main__":
    raise SystemExit(main())
