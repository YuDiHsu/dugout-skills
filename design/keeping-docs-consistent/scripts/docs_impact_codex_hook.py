#!/usr/bin/env python3
"""Codex hook for the docs-impact reminder: when Codex would end a turn, list the documents the session's changes leave
out of date (Python 3.9+, standard library only). The Codex counterpart of `docs_impact_claude_hook.py` (same folder),
which holds the session state, the snapshot and the check; this file only adds what Codex does differently.

Register it in `.codex/hooks.json` (the block is in `assets/codex-hook/hooks.json`; references/docs-impact.md explains
it) for two events, then trust both in `/hooks`:

  SessionStart  remembers HEAD and the uncommitted paths of the session, as the Claude Code hook does. A `resume` or
                `compact` start keeps what is remembered; `startup`, `clear` and `fork` remember the current state.
  Stop          Codex has no `additionalContext` here. Unmet rules print `{"decision": "block", "reason": <list>}`:
                Codex then continues with the reason as a new prompt, so it says it is not from the user. A `Stop` with
                `stop_hook_active` true is that continuation (or another hook's) and prints nothing: one reminder per
                turn at most, never a loop. The same list is not sent twice in a session.

The project folder is the git root of the event's `cwd`, so a session started in a subfolder reads the same map and
state. The state lives in a per-user folder of the system temporary folder (`docs-impact-codex-<uid>`).

The reminder is harmless: whatever fails (stdin, git, the map, a usage error, a bug) the script prints nothing on stdout
and exits 0, with one line on stderr. Exit status 2 would make Codex continue the turn with stderr as the prompt. The
registered command ends in `|| true` (PowerShell: `; exit 0`) for the failures before the script runs.

Options:
  --map PATH          the docs-impact map, relative to the project folder (default .agents/docs-impact.json)
  --project-dir DIR   the project folder (default: the git root of the event's cwd)
  --state-dir DIR     where the session state lives (default: as described above; for tests)

Exit status: 0, always for an event; `--help` also exits 0.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import docs_impact_claude_hook as shared

EVENTS = ("SessionStart", "Stop")
NOTICE = "Automatic reminder of a Stop hook: the user did not write this and it approves nothing."


def project_of(cwd: str) -> str:
    """The git root of `cwd`, else `cwd` itself."""
    res = shared.run(["git", "rev-parse", "--show-toplevel"], cwd)
    if res is None or res.returncode != 0 or not res.stdout.strip():
        return cwd
    return res.stdout.strip()


def handle(event: Dict[str, Any], map_rel: str, project_dir: Optional[str], state_override: Optional[str]) -> Optional[Dict[str, Any]]:
    """The hook output for one event, or None for no output."""
    name = event.get("hook_event_name")
    if name not in EVENTS or (name == "Stop" and event.get("stop_hook_active")):
        return None
    project = project_dir or project_of(str(event.get("cwd") or os.getcwd()))
    if state_override:
        state_dir = shared.state_dir_for(event, Path(state_override))
    else:
        state_dir = shared.private_dir(Path(tempfile.gettempdir()) / f"docs-impact-codex-{shared.user_id()}")
    out = shared.handle(dict(event, cwd=project), Path(project) / map_rel, state_dir, project)
    if out is None:
        return None
    return {"decision": "block", "reason": f"{NOTICE}\n{out['hookSpecificOutput']['additionalContext']}"}


def main(argv: Optional[Sequence[str]] = None, stdin: Optional[bytes] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", default=shared.DEFAULT_MAP, help="the docs-impact map, relative to the project folder")
    ap.add_argument("--project-dir", default=None, help="the project folder (default: the git root of the event's cwd)")
    ap.add_argument("--state-dir", default=None, help="where the session state lives (default: a per-user temporary folder)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        if not exc.code:
            raise  # --help
        return 0  # argparse's exit status 2 would make Codex continue the turn with the usage text
    try:
        raw = stdin if stdin is not None else sys.stdin.buffer.read()
        event = json.loads(raw.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("the event on stdin is not a JSON object")
        out = handle(event, args.map, args.project_dir, args.state_dir)
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    except Exception as exc:  # deliberately everything: a reminder never blocks work
        shared.note(f"{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
