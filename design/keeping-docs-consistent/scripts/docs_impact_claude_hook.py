#!/usr/bin/env python3
"""Claude Code hook for the docs-impact reminder: before Claude Code stops, list the documents the session's changes
leave out of date (Python 3.9+, standard library only). The Claude Code counterpart of the omp extension
`assets/omp-extension/docs-impact.ts`; the list comes from `docs_impact.py` (same folder), which reads the project's map.

Register it in `.claude/settings.json` (the entry is in `assets/claude-hook/settings.json`; references/docs-impact.md
explains it) for two events, both running this script with the same arguments:

  SessionStart  remembers the repository HEAD of the session and a snapshot of the uncommitted paths with a content
                identity each (`docs_impact.py snapshot`), so a session that edits nothing gets no reminder in a tree
                that was already dirty; the project and the event's `session_id` name the state. A `resume` or
                `compact` start keeps both already remembered; `startup`, `clear` and `fork` remember the current ones.
  Stop          (main agent only; a user interrupt fires `Interrupt` instead)
                runs `docs_impact.py --map <MAP> --root <cwd> session [--base <HEAD at start>] [--snapshot -]` (the
                snapshot on stdin), so the list covers only what this session changed: a path that was uncommitted at
                the start and has the same content is left out, even if it was committed meanwhile. Known limit: a file
                that was clean at the start and that another agent edits in the same working tree during the session is
                still counted. Without a remembered snapshot (an older state file, or the snapshot failed) everything
                uncommitted counts. Exit status 1 means
                rules are unmet: the hook prints `{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext":
                <list>}}` and exits 0, so Claude Code lets Claude continue with the list as feedback (it names the skill
                for each document); it never blocks the stop with an error (`decision: "block"` and exit 2 are the
                documented way to prevent stopping; a reminder needs only the feedback). Claude Code itself ends a turn
                after 8 consecutive stop-hook continuations. A change the agent decides needs no
                document is explained in its final reply, and the same list is not sent twice in one session.
                Without a remembered HEAD (SessionStart not registered, or its state gone) the check starts at the merge
                base with the map's base branch.

Input: the hook event as JSON on stdin (`session_id`, `cwd`, `hook_event_name`, `source` for SessionStart,
`stop_hook_active` for Stop). Anything else on stdin, an event other than these two, no git, a missing script, a bad map,
a timeout or any other exit status of the check prints nothing, exits 0 and writes one line to stderr (Claude never sees
the stderr of a hook that exits 0; it is readable in the debug log): the reminder fails open. The commit-msg hook is the
gate.

State is one small JSON file per project and session, named by a hash of both. It lives in the event's own
`scratchpad_dir` (a documented common input field from Claude Code v2.1.257: the session's scratch folder, under
`docs-impact/`) when the event has one, else in a per-user folder of the system temporary folder
(`docs-impact-claude-<uid>`, created with mode 0o700 and refused unless it is a real folder owned by the user and
closed to others; files there are pruned after 14 days).
A file is written to a temporary name and renamed over the state file (`os.replace`), and a state file that is a link
is ignored, so nobody can redirect the write. When the state cannot be saved, a `Stop` that Claude Code already reports
as continuing (`stop_hook_active`) prints nothing, so the list is never sent twice in a row.

Options:
  --map PATH          the docs-impact map, relative to the project folder (default .agents/docs-impact.json)
  --project-dir DIR   the project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)
  --state-dir DIR     where the session state lives (default: as described above; for tests)

Exit status: 0 always for an event (it never blocks); 2 for a usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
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


def user_id() -> str:
    getuid = getattr(os, "getuid", None)
    if getuid is not None:
        return str(getuid())
    return re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("USERNAME") or os.environ.get("USER") or "user")


def private_dir(path: Path) -> Optional[Path]:
    """`path` as a folder only this user can use, or None. Created with mode 0o700; an existing one must be a real folder
    (not a link), owned by this user and closed to group and others where the system has such bits. Windows has neither
    owner ids nor mode bits here: its temporary folder is already per user."""
    try:
        os.mkdir(str(path), 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        note(f"cannot create the state folder {path}: {exc}")
        return None
    try:
        st = os.lstat(str(path))
    except OSError as exc:
        note(f"cannot read the state folder {path}: {exc}")
        return None
    isjunction = getattr(os.path, "isjunction", None)  # Python 3.12+; a junction is not a symbolic link to lstat
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or (isjunction is not None and isjunction(str(path))):
        note(f"{path} is not a plain folder; not used for the session state")
        return None
    getuid = getattr(os, "getuid", None)
    if getuid is not None and (st.st_uid != getuid() or st.st_mode & 0o077):
        note(f"{path} is not owned by this user or is open to others; not used for the session state")
        return None
    return path


def state_dir_for(event: Dict[str, Any], override: Optional[Path]) -> Optional[Path]:
    """Where the session state lives: the override, else the event's scratchpad_dir, else a per-user temporary folder."""
    if override is not None:
        try:
            override.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            note(f"cannot create the state folder {override}: {exc}")
            return None
        return override
    scratch = event.get("scratchpad_dir")
    if isinstance(scratch, str) and scratch.strip() and os.path.isdir(scratch) and not os.path.islink(scratch):
        return private_dir(Path(scratch) / "docs-impact")
    return private_dir(Path(tempfile.gettempdir()) / f"docs-impact-claude-{user_id()}")


def state_file(state_dir: Path, project: str, session_id: str) -> Path:
    """One file per project and session; the name is a hash, so no input can shape a path."""
    key = os.path.normcase(os.path.abspath(project)) + "\0" + session_id
    return state_dir / (hashlib.sha256(key.encode("utf-8")).hexdigest()[:40] + ".json")


def load_state(path: Path) -> Dict[str, Any]:
    try:
        st = os.lstat(str(path))
        if not stat.S_ISREG(st.st_mode):
            return {}
        getuid = getattr(os, "getuid", None)
        if getuid is not None and st.st_uid != getuid():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path: Path, state: Dict[str, Any]) -> bool:
    """Write the state through a new temporary file renamed over `path`; True when it was saved."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(tmp, str(path))
        return True
    except OSError as exc:
        note(f"could not save the session state: {exc}")
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def prune(state_dir: Path) -> None:
    cutoff = time.time() - KEEP_SECONDS
    try:
        for old in state_dir.glob("*.json"):
            if old.lstat().st_mtime < cutoff:
                old.unlink()
    except OSError:
        pass


def run(cmd: Sequence[str], cwd: str, stdin: Optional[str] = None) -> Optional["subprocess.CompletedProcess[str]"]:
    try:
        return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_SECONDS, check=False, input=stdin)
    except (OSError, subprocess.SubprocessError) as exc:
        note(f"could not run {cmd[0]}: {exc}")
        return None


def head_of(cwd: str) -> Optional[str]:
    res = run(["git", "rev-parse", "HEAD"], cwd)
    if res is None or res.returncode != 0 or not res.stdout.strip():
        note("could not read HEAD")
        return None
    return res.stdout.strip()


def snapshot_of(map_path: Path, cwd: str) -> Optional[Dict[str, Any]]:
    """The uncommitted paths with their content identities (`docs_impact.py snapshot`), or None when it cannot be taken."""
    res = run([sys.executable, str(SCRIPT), "--map", str(map_path), "--root", cwd, "snapshot"], cwd)
    if res is None:
        return None
    try:
        data = json.loads(res.stdout) if res.returncode == 0 else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        detail = res.stderr.strip().splitlines()[-1:] or [""]
        note(f"could not take the snapshot of the uncommitted paths: {detail[0]}; every uncommitted change will be reported")
        return None
    return data


def handle(event: Dict[str, Any], map_path: Path, state_dir: Optional[Path], project: str = "") -> Optional[Dict[str, Any]]:
    """The hook output for one event, or None for no output. `state_dir` None means no usable state folder."""
    name = event.get("hook_event_name")
    cwd = str(event.get("cwd") or os.getcwd())
    session = str(event.get("session_id") or "session")
    path = state_file(state_dir, project or cwd, session) if state_dir is not None else None
    state = load_state(path) if path is not None else {}
    if name == "SessionStart":
        if state_dir is not None:
            prune(state_dir)
        if state.get("base") and event.get("source") in KEEP_BASE_ON:
            return None
        base = head_of(cwd)
        if base and path is not None:
            fresh: Dict[str, Any] = {"base": base, "last": None}
            snapshot = snapshot_of(map_path, cwd)
            if snapshot is not None:
                fresh["snapshot"] = snapshot
            save_state(path, fresh)
        return None
    if name != "Stop":
        return None
    cmd = [sys.executable, str(SCRIPT), "--map", str(map_path), "--root", cwd, "session"]
    if state.get("base"):
        cmd += ["--base", str(state["base"])]
    snapshot = state.get("snapshot") if state.get("base") else None
    if isinstance(snapshot, dict):
        cmd += ["--snapshot", "-"]
    res = run(cmd, cwd, json.dumps(snapshot) if isinstance(snapshot, dict) else None)
    if res is None:
        return None
    listing = res.stdout.strip()
    if res.returncode == 0:
        if state.get("last") and path is not None:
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
    remembered = path is not None and save_state(path, state)
    if not remembered and event.get("stop_hook_active"):
        # Claude Code is already continuing because of a stop hook and the list cannot be remembered: stay silent, or the
        # same list would come back on every stop until the continuation cap ends the turn
        note("the list could not be remembered and a stop hook already continued this turn; not sent again")
        return None
    text = f"The changes in this session leave documents out of date (docs-impact check):\n{listing}\n{FOOTER}"
    return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": text}}


def main(argv: Optional[Sequence[str]] = None, stdin: Optional[bytes] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", default=DEFAULT_MAP, help="the docs-impact map, relative to the project folder")
    ap.add_argument("--project-dir", default=None, help="the project folder (default: $CLAUDE_PROJECT_DIR, else the event's cwd)")
    ap.add_argument("--state-dir", default=None, help="where the session state lives (default: the event's scratchpad_dir, else a per-user temporary folder)")
    args = ap.parse_args(argv)
    raw = stdin if stdin is not None else sys.stdin.buffer.read()
    try:
        event = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        event = None
    if not isinstance(event, dict):
        note("the event on stdin is not a JSON object")
        return 0
    project = str(args.project_dir or os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd())
    state_dir = state_dir_for(event, Path(args.state_dir) if args.state_dir else None)
    out = handle(event, Path(project) / args.map, state_dir, project)
    if out is not None:
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
