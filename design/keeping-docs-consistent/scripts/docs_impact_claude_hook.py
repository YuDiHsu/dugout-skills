#!/usr/bin/env python3
"""Claude Code hook for the docs-impact reminder: before Claude Code stops, list the documents the session's changes
leave out of date (Python 3.9+, standard library only). The Claude Code counterpart of the omp extension
`assets/omp-extension/docs-impact.ts`; the list comes from `docs_impact.py` (same folder), which reads the project's map.

Register it in `.claude/settings.json` (the entry is in `assets/claude-hook/settings.json`; references/docs-impact.md
explains it) for two events, both running this script with the same arguments:

  SessionStart  remembers the repository HEAD of the session (the event's `session_id` names the state). A `resume` or
                `compact` start keeps the HEAD already remembered; `startup`, `clear` and `fork` remember the current one.
  Stop          runs `docs_impact.py --map <MAP> --root <cwd> session [--base <HEAD at start>]`. Exit status 1 means
                rules are unmet: the hook prints `{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext":
                <list>}}` and exits 0, so Claude Code lets Claude continue with the list as feedback (it names the skill
                for each document); it never blocks the stop with an error. A change the agent decides needs no
                document is explained in its final reply, and the same list is not sent twice in one session.
                Without a remembered HEAD (SessionStart not registered, or its state gone) the check starts at the merge
                base with the map's base branch.

Input: the hook event as JSON on stdin (`session_id`, `cwd`, `hook_event_name`, `source` for SessionStart,
`stop_hook_active` for Stop). Anything else on stdin, an event other than these two, no git, a missing script, a bad map,
a timeout or any other exit status of the check prints nothing, exits 0 and writes one line to stderr (Claude never sees
the stderr of a hook that exits 0; it is readable in the debug log): the reminder fails open. The commit-msg hook is the
gate.

State is one small JSON file per session in the system temporary folder (`docs-impact-claude/`), pruned after 14 days.

Options:
  --map PATH          the docs-impact map, relative to the project folder (default .agents/docs-impact.json)
  --project-dir DIR   the project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)
  --state-dir DIR     where the session state lives (default: the system temporary folder)

Exit status: 0 always for an event (it never blocks); 2 for a usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

SCRIPT = Path(__file__).resolve().with_name("docs_impact.py")
DEFAULT_MAP = ".agents/docs-impact.json"
TIMEOUT_SECONDS = 20
KEEP_SECONDS = 14 * 24 * 3600
KEEP_BASE_ON = ("resume", "compact")
FOOTER = "Update these documents with the named skill, or explain in the final reply why a rule does not apply."


def note(message: str) -> None:
    print(f"docs-impact: {message}", file=sys.stderr)


def state_file(state_dir: Path, session_id: str) -> Path:
    return state_dir / ((re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:100] or "session") + ".json")


def load_state(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path: Path, state: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError as exc:
        note(f"could not save the session state: {exc}")


def prune(state_dir: Path) -> None:
    cutoff = time.time() - KEEP_SECONDS
    try:
        for old in state_dir.glob("*.json"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
    except OSError:
        pass


def run(cmd: Sequence[str], cwd: str) -> Optional["subprocess.CompletedProcess[str]"]:
    try:
        return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        note(f"could not run {cmd[0]}: {exc}")
        return None


def head_of(cwd: str) -> Optional[str]:
    res = run(["git", "rev-parse", "HEAD"], cwd)
    if res is None or res.returncode != 0 or not res.stdout.strip():
        note("could not read HEAD")
        return None
    return res.stdout.strip()


def handle(event: Dict[str, Any], map_path: Path, state_dir: Path) -> Optional[Dict[str, Any]]:
    """The hook output for one event, or None for no output."""
    name = event.get("hook_event_name")
    cwd = str(event.get("cwd") or os.getcwd())
    session = str(event.get("session_id") or "session")
    path = state_file(state_dir, session)
    state = load_state(path)
    if name == "SessionStart":
        prune(state_dir)
        if state.get("base") and event.get("source") in KEEP_BASE_ON:
            return None
        base = head_of(cwd)
        if base:
            save_state(path, {"base": base, "last": None})
        return None
    if name != "Stop":
        return None
    cmd = [sys.executable, str(SCRIPT), "--map", str(map_path), "--root", cwd, "session"]
    if state.get("base"):
        cmd += ["--base", str(state["base"])]
    res = run(cmd, cwd)
    if res is None:
        return None
    listing = res.stdout.strip()
    if res.returncode == 0:
        if state.get("last"):
            state["last"] = None
            save_state(path, state)
        return None
    if res.returncode != 1 or not listing:
        detail = res.stderr.strip().splitlines()[-1:] or [""]
        note(f"the check ended with exit status {res.returncode}: {detail[0]}")
        return None
    if listing == state.get("last"):
        return None
    state["last"] = listing
    save_state(path, state)
    text = f"The changes in this session leave documents out of date (docs-impact check):\n{listing}\n{FOOTER}"
    return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": text}}


def main(argv: Optional[Sequence[str]] = None, stdin: Optional[bytes] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", default=DEFAULT_MAP, help="the docs-impact map, relative to the project folder")
    ap.add_argument("--project-dir", default=None, help="the project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)")
    ap.add_argument("--state-dir", default=None, help="where the session state lives (default: the system temporary folder)")
    args = ap.parse_args(argv)
    raw = stdin if stdin is not None else sys.stdin.buffer.read()
    try:
        event = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        event = None
    if not isinstance(event, dict):
        note("the event on stdin is not a JSON object")
        return 0
    project = args.project_dir or os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd()
    state_dir = Path(args.state_dir) if args.state_dir else Path(tempfile.gettempdir()) / "docs-impact-claude"
    out = handle(event, Path(project) / args.map, state_dir)
    if out is not None:
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
