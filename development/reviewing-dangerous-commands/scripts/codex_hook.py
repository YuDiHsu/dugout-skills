#!/usr/bin/env python3
"""Codex hook of the danger reviewer (Python 3.9+, standard library only).

Codex starts this script for a hook event and sends the event as JSON on stdin. Register it with
`danger_classify.py codex-settings` (it prints the `.codex/hooks.json` block and the rule file); references/codex.md
explains it. Checked on Codex CLI 0.180.0.

  codex_hook.py pre         PreToolUse on Bash and apply_patch: allow is no answer (Codex's own sandbox and approvals
                            decide), block is `deny`, a judge verdict goes to the adapter's judge and a refusal becomes
                            `ask`. Codex has no `ask` for a hook, so an `ask` is rewritten into the gate
                            (`codex_gate.py <nonce> '<text for the owner>'`), for which the rule file makes Codex prompt
                            the owner. Where nobody can be asked the call is denied as pending and queued.
  codex_hook.py permission  PermissionRequest: note that Codex is about to prompt for a pending gate. Never answers.
  codex_hook.py post        PostToolUse: a gate that ran after that prompt is the owner's yes. Log it, store its grant
                            and a one-time pass, and tell the model to send the identical call again.
  codex_hook.py prompt      UserPromptSubmit: note that the owner is there, so a failure of the review that keeps
                            repeating is asked about once per prompt. Prints nothing and never blocks.

Codex runs the call when a hook fails, times out or prints anything but its answer. So: the registered `pre` command
turns every failure into exit 2; this script keeps its own wall clock, which writes a pending deny 5 seconds before
its limit; and should the clock itself be held (a regular expression that never returns), a timer that needs no
interpreter ends the process 15 seconds later with exit 1, which the registered command turns into exit 2. The
`timeout` in hooks.json is 60 seconds later than the limit.

Options:
  --root DIR       project folder (default: the event's cwd; the registered command passes the folder it found the
                   script under)
  --adapter FILE   adapter file (default: <root>/.agents/adapters/reviewing-dangerous-commands/adapter.md)
  --log FILE       log file (default: <root>/.omp/logs/danger-review.jsonl, the file the other harnesses write too)

Environment. Set these only on the command line that starts `codex`; a command the agent runs that names one asks the
owner:
  DANGER_REVIEW_HEADLESS   any value: an `ask` is denied as pending (and queued) because nobody can answer a prompt.
  DANGER_REVIEW_NESTED=1   set by the hook for the `claude -p` child of its judge (backend `claude-cli`).
  ANTHROPIC_API_KEY        the judge backend `api` reads it (never logged).

Exit status: 0 (an answer, or none), 2 (a `pre` call is blocked: unreadable input, or the review failed), 2 also for a
usage error."""

from __future__ import annotations

import argparse
import faulthandler
import json
import os
import sys
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from dc_rules.claude_judge import MODEL_THREAD  # noqa: E402
from dc_rules.codex import HARD_AFTER, run  # noqa: E402
from dc_rules.harness import Watch, answer_writer, project_adapter  # noqa: E402


class HardWatch(Watch):
    """The wall clock, plus a timer of the C runtime that ends the process when the clock's own thread cannot run."""

    def limit(self, timeout: float) -> None:
        super().limit(timeout)
        faulthandler.dump_traceback_later(max(1.0, timeout + HARD_AFTER), exit=True)  # arming again replaces the timer


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("event", choices=("pre", "permission", "post", "prompt"))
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
    try:
        root = (a.root or Path(payload.get("cwd") or Path.cwd())).resolve()
        write = answer_writer()  # Codex reads stdout as the answer: nothing else may be printed there
        watch = HardWatch(write)  # one answer, from here or from the clock
        watch.start()
        outcome = run(a.event, payload, dict(os.environ), root, (a.adapter or project_adapter(root)).resolve(), _HERE.parent, a.log, watch)
        try:
            sys.stdout.flush()  # what a project hook printed; losing it must not lose the answer
        except (OSError, ValueError):
            pass
        watch.answer(outcome)
    except Exception as exc:  # noqa: BLE001 - Codex runs the call when a hook fails: a failure here must block instead
        if a.event != "pre":
            return 0
        os.write(2, f"danger-review: the review hook failed ({type(exc).__name__}: {exc}), so the call is blocked\n".encode("utf-8", "replace"))
        return 2
    if any(t.name == MODEL_THREAD and t.is_alive() for t in threading.enumerate()):
        os._exit(outcome.code)  # an abandoned model call may hold a pipe: do not wait for it on the way out
    return outcome.code


if __name__ == "__main__":
    raise SystemExit(main())
