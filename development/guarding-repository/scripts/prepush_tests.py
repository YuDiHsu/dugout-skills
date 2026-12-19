#!/usr/bin/env python3
"""Pre-push test selection: run the tests the pushed content needs, no fewer, and skip only when sure.

Run by pre-commit at the pre-push stage (PRE_COMMIT_FROM_REF / PRE_COMMIT_TO_REF), or by hand with
--from / --to. The changed files are the ones between the two refs. The first path that applies wins:

  full    (first) the pushed remote ref matches a --full-refs glob, for example `refs/heads/main` or
          `refs/heads/release` (pre-commit gives it as $PRE_COMMIT_REMOTE_BRANCH): the whole suite runs, whatever
          changed, unless the same content already passed it (`passed`). For projects that merge rarely.
  none    every changed file matches a --docs glob (default `*.md`, `docs/**`): no tests run. Not used when
          --select-command is given: the selector then decides documentation changes too, because its map
          can name tests that read documents.
  passed  the pushed head commit's tree is in the passed-trees file: the same content already passed the
          whole suite on this workstation (recorded by record_passed(), see assets/conftest-record-passed.py).
  selected --select-command is given and answers with test paths: run the command with those paths. The
          selection command is the hook point for a project's own test selection (for example the
          `select_tests.py` of the writing-selectable-tests skill, copied into the project): it is run in the
          repository folder with `{from}` and `{to}` replaced by the pushed range. Write it as a shell-like
          line (a leading `python` is this interpreter) or as a JSON list of arguments. It prints UTF-8: `ALL`,
          nothing, or one existing test path per line; any other answer (non-zero exit, --select-timeout, bad
          output) runs `full`. The contract is written once, in the writing-selectable-tests skill,
          references/map-and-selector.md, "Hook contract". It comes after `passed` and before `fast`.
  fast    --fast-args is given and no changed file matches a --slow-paths glob: run the command with them.
  full    anything else, and every case where the range cannot be computed (git error, missing or all-zero
          ref, new branch): run the whole command. After a `full` run that exits 0, --after-full-pass runs a
          command (for example the stamp of the selector: `select_tests.py --stamp git:full-run.json
          --record-full-run 0 --stamp-rev {to}`), so a project without CI keeps the record of its last whole-suite pass.
  A push to a ref listed in --full-refs (remote ref from $PRE_COMMIT_REMOTE_BRANCH) is `full` before anything else
  except `passed`; it is for a project that works on branches and merges rarely. The choice of where the whole suite
  runs (CI, this hook, a stamp gate, a scheduled run) is described once, in the writing-selectable-tests skill.

  Selection misses (the soundness measure): with --select-command and --failed-command (a command that prints the test
  files the run just recorded as failed, for the selector `select_tests.py --map M --failed`), a `full` run asks the
  selection command for the same range BEFORE the run (the run rewrites the selector's store). When the run fails, every
  failing test file the selection would not have chosen is printed as `PREPUSH selection-miss <file>`: a map or recorder
  defect, or a flaky test. It is a report only; the exit status stays the test command's. The run tests the working tree
  and the selection reads the pushed commit, so with uncommitted or untracked files in the tree nothing is compared
  (`cannot measure`); an answer the selection command already gave for this push is reused, not asked for again.

Prints `PREPUSH path=<path>: <reason>` first, then runs --command with the chosen arguments and exits with
its status (0 when nothing runs). Globs use fnmatch on forward-slash paths: `*` also crosses `/`, so
`docs/**` is everything under docs/ and `*.md` is every Markdown file at any depth.

The passed-trees file lives in the git directory (`git rev-parse --git-path <name>`), never in the working
tree; the newest 50 trees are kept. As a module this file exposes worktree_tree(root), record_passed(tree, root)
and record_if_unchanged(start_tree, root). Python 3.9+, standard library only.
Exit status: the test command's, or 0 when no tests run; 2 on a usage error.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

ZERO = re.compile(r"^0+$")
DEFAULT_DOCS = ["*.md", "docs/**"]
DEFAULT_NAME = "full-suite-passed"
DEFAULT_COMMAND = "python -m pytest"
PASSED_KEEP = 50
SELECT_TIMEOUT = 120.0


def _git(root: Path, *args: str, env: Optional[dict] = None) -> str:
    """Stdout of a git command run in root; raises CalledProcessError or OSError on failure."""
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout


def _passed_path(root: Path, name: str) -> Path:
    out = _git(root, "rev-parse", "--git-path", name).strip()
    return (root / out).resolve()


def worktree_tree(root: Optional[Path] = None) -> str:
    """Tree hash of the working tree as it is: tracked and untracked files that are not ignored.

    Built in a temporary index (GIT_INDEX_FILE), so the real index is untouched. Raises on a git failure.
    """
    root = Path(root or ".").resolve()
    top = Path(_git(root, "rev-parse", "--show-toplevel").strip())
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        _git(top, "add", "-A", env=env)
        return _git(top, "write-tree", env=env).strip()


def passed_trees(root: Optional[Path] = None, name: str = DEFAULT_NAME) -> Set[str]:
    try:
        path = _passed_path(Path(root or ".").resolve(), name)
        return set(path.read_text(encoding="utf-8").split()) if path.exists() else set()
    except (subprocess.CalledProcessError, OSError):
        return set()


def record_passed(tree: str, root: Optional[Path] = None, name: str = DEFAULT_NAME, keep: int = PASSED_KEEP) -> None:
    """Remember a tree on which the whole suite passed; the newest `keep` trees are kept."""
    path = _passed_path(Path(root or ".").resolve(), name)
    old = path.read_text(encoding="utf-8").split() if path.exists() else []
    rest = [t for t in old if t != tree]
    kept = rest[max(len(rest) - (keep - 1), 0):] + [tree]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def record_if_unchanged(start_tree: str, root: Optional[Path] = None, name: str = DEFAULT_NAME) -> bool:
    """Record start_tree, the content a run started on, only when the working tree still has it.

    A worktree can be shared: a file another person or agent changed during the run was never tested.
    Returns whether the tree was recorded. Raises on a git failure.
    """
    if worktree_tree(root) != start_tree:
        return False
    record_passed(start_tree, root, name)
    return True


def changed_files(root: Path, from_ref: Optional[str], to_ref: Optional[str]) -> Optional[List[str]]:
    """Files changed in from...to, or None when the range cannot be computed."""
    if not from_ref or not to_ref or ZERO.match(from_ref) or ZERO.match(to_ref):
        return None
    try:
        out = _git(root, "diff", "--name-only", "--no-renames", f"{from_ref}...{to_ref}")
    except (subprocess.CalledProcessError, OSError):
        return None
    return [p for p in out.splitlines() if p]


def tree_of(root: Path, rev: Optional[str]) -> Optional[str]:
    if not rev or ZERO.match(rev):
        return None
    try:
        return _git(root, "rev-parse", f"{rev}^{{tree}}").strip()
    except (subprocess.CalledProcessError, OSError):
        return None


def matches(path: str, globs: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def choose(
    root: Path,
    from_ref: Optional[str],
    to_ref: Optional[str],
    docs: Sequence[str] = DEFAULT_DOCS,
    slow_paths: Sequence[str] = (),
    fast_args: Sequence[str] = (),
    name: str = DEFAULT_NAME,
) -> Tuple[str, str, Optional[List[str]]]:
    """(path, reason, changed files) for a push; `full` whenever anything is uncertain."""
    files = changed_files(root, from_ref, to_ref)
    if files is None:
        return "full", "the changed files cannot be determined (git error, missing or zero ref)", None
    if all(matches(f, docs) for f in files):
        return "none", f"{len(files)} changed file(s), all documentation", files
    tree = tree_of(root, to_ref)
    if tree is None:
        return "full", "the pushed commit's tree cannot be read", files
    if tree in passed_trees(root, name):
        return "passed", f"the whole suite already passed on this content (tree {tree[:12]}) on this workstation", files
    if fast_args and not any(matches(f, slow_paths) for f in files):
        return "fast", f"no changed file matches a slow path ({len(files)} file(s))", files
    return "full", f"{len(files)} changed file(s) need the whole suite", files


def parse_command(command: str, from_ref: Optional[str], to_ref: Optional[str]) -> List[str]:
    """The selection command as an argument list; raises ValueError when it cannot be read.

    A JSON list is taken as it is. A line is split like a shell does, except that on Windows backslashes stay
    part of a path and quotes are removed afterwards. `{from}` and `{to}` are replaced after splitting.
    """
    text = command.strip()
    if text.startswith("["):
        argv = json.loads(text)
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError("a JSON selection command must be a non-empty list of strings")
    elif os.name == "nt":
        argv = []
        for tok in shlex.split(text, posix=False):
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
                tok = tok[1:-1]
            argv.append(tok)
    else:
        argv = shlex.split(text)
    if not argv:
        raise ValueError("the selection command is empty")
    argv = [a.replace("{from}", str(from_ref)).replace("{to}", str(to_ref)) for a in argv]
    if argv[0] == "python":
        argv[0] = sys.executable
    return argv


def _kill_tree(proc: "subprocess.Popen[bytes]") -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        proc.kill()


def run_capture(argv: Sequence[str], cwd: Path, timeout: float) -> Tuple[int, bytes]:
    """Run a command and return (status, stdout bytes); on a timeout kill the whole process tree and raise TimeoutExpired."""
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(list(argv), cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **flags)  # type: ignore[call-overload]
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    return proc.returncode, out


def run_selection(root: Path, command: str, from_ref: Optional[str], to_ref: Optional[str], timeout: float) -> Tuple[str, List[str], str]:
    """Ask the project's selection command: ("all", [], why), ("tests", paths, why) or ("tests", [], why) for none.

    Anything but a clean answer is "all": a command that cannot be read or started, a non-zero exit, a timeout,
    output that is not UTF-8, `ALL`, or a line that is not an existing test path.
    """
    try:
        argv = parse_command(command, from_ref, to_ref)
    except ValueError as e:
        return "all", [], f"the selection command cannot be read ({e})"
    try:
        status, raw = run_capture(argv, root, timeout)
    except subprocess.TimeoutExpired:
        return "all", [], f"the selection command did not answer within {timeout:g} s"
    except OSError as e:
        return "all", [], f"the selection command cannot start ({e})"
    if status != 0:
        return "all", [], f"the selection command failed with status {status}"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "all", [], "the selection command printed output that is not UTF-8"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines and lines[0] == "ALL":
        return "all", [], "the selection command answered ALL" + (" followed by more lines" if len(lines) > 1 else "")
    for ln in lines:
        if ln.startswith("-") or not (root / ln.split("::", 1)[0]).exists():
            return "all", [], f"the selection command printed a line that is not an existing test path: {ln[:80]!r}"
    return "tests", lines, f"the selection command picked {len(lines)} test(s)"


def decide(
    root: Path,
    from_ref: Optional[str],
    to_ref: Optional[str],
    docs: Sequence[str] = DEFAULT_DOCS,
    slow_paths: Sequence[str] = (),
    fast_args: Sequence[str] = (),
    name: str = DEFAULT_NAME,
    select_command: str = "",
    select_timeout: float = SELECT_TIMEOUT,
    remote_ref: str = "",
    full_refs: Sequence[str] = (),
    asked: Optional[List[Tuple[str, List[str], str]]] = None,
) -> Tuple[str, str, Optional[List[str]], List[str]]:
    """(path, reason, changed files, test arguments) for a push; `selected` only when the command answers cleanly.

    When the selection command was run, its answer is appended to `asked`, so a caller need not run it again.

    With a selection command only the `passed` shortcut comes first: the selector decides documentation
    changes too, since its map can say that a test reads a document. A push to a `full_refs` ref runs the
    whole suite unless this content already passed it.
    """
    forced = bool(remote_ref) and matches(remote_ref, full_refs)
    if not select_command:
        path, reason, files = choose(root, from_ref, to_ref, docs, slow_paths, fast_args, name)
        if forced and path != "passed":
            return "full", f"the push goes to {remote_ref}, which --full-refs lists", files, []
        return path, reason, files, list(fast_args) if path == "fast" else []
    files = changed_files(root, from_ref, to_ref)
    if files is None:
        return "full", "the changed files cannot be determined (git error, missing or zero ref)", None, []
    tree = tree_of(root, to_ref)
    if tree is not None and tree in passed_trees(root, name):
        return "passed", f"the whole suite already passed on this content (tree {tree[:12]}) on this workstation", files, []
    if forced:
        return "full", f"the push goes to {remote_ref}, which --full-refs lists", files, []
    if slow_paths and any(matches(f, slow_paths) for f in files):
        return "full", "a changed file matches a slow path, which always runs the whole suite", files, []
    kind, tests, why = run_selection(root, select_command, from_ref, to_ref, select_timeout)
    if asked is not None:
        asked.append((kind, tests, why))
    if kind == "all":
        return "full", why, files, []
    return "selected", why, files, tests


def selection_misses(root: Path, failed_command: str, from_ref: Optional[str], to_ref: Optional[str], picked: Tuple[str, List[str], str], timeout: float) -> List[str]:
    """Lines that name each failing test file the selection `picked` (asked before the run) would not have chosen."""
    kind, chosen, why = picked
    how, failed, note = run_selection(root, failed_command, from_ref, to_ref, timeout)
    if how == "all" or not failed:  # `ALL`, a failing command or output that is no list of test paths; or nothing failed
        return [f"PREPUSH selection-miss: cannot measure, the --failed-command gave no list of failing test files ({note})"]
    if kind == "all":
        return [f"PREPUSH selection-miss: none, the selection answered ALL ({why}), so it would have run all {len(failed)} failing test file(s)"]
    wanted = {c.split("::", 1)[0] for c in chosen}
    missed = [f for f in failed if f.split("::", 1)[0] not in wanted]
    if not missed:
        return [f"PREPUSH selection-miss: none, all {len(failed)} failing test file(s) were in the selection"]
    lines = [f"PREPUSH selection-miss {f}: failed in the full run, but the selection before it did not choose it" for f in missed]
    lines.append(f"PREPUSH selection-miss: {len(missed)} of {len(failed)} failing test file(s) missed by selection: a map or recorder defect, or a flaky test")
    return lines


def build_command(command: str, args: Sequence[str]) -> List[str]:
    cmd = shlex.split(command)
    if cmd and cmd[0] == "python":  # the interpreter running this hook, not a `python` stub on PATH
        cmd[0] = sys.executable
    return cmd + list(args)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="See the module docstring (head of this file) for the four paths.")
    ap.add_argument("--from", dest="from_ref", default=os.environ.get("PRE_COMMIT_FROM_REF"), help="remote ref (default $PRE_COMMIT_FROM_REF)")
    ap.add_argument("--to", dest="to_ref", default=os.environ.get("PRE_COMMIT_TO_REF"), help="pushed ref (default $PRE_COMMIT_TO_REF)")
    ap.add_argument("--root", type=Path, default=Path("."), help="repository folder (default: current folder)")
    ap.add_argument("--docs", action="append", metavar="GLOB", help="documentation glob; repeatable (default `*.md` and `docs/**`)")
    ap.add_argument("--slow-paths", action="append", default=[], metavar="GLOB", help="a changed file matching this glob forces the full suite; repeatable")
    ap.add_argument("--fast-args", default="", metavar="ARGS", help='arguments of the quick run, shell-quoted, e.g. \'-m "not slow"\'; needs --slow-paths')
    ap.add_argument("--command", default=DEFAULT_COMMAND, help=f"test command (default `{DEFAULT_COMMAND}`; a leading `python` is this interpreter)")
    ap.add_argument("--remote-ref", default=os.environ.get("PRE_COMMIT_REMOTE_BRANCH", ""), help="the ref being pushed to (default $PRE_COMMIT_REMOTE_BRANCH)")
    ap.add_argument("--full-refs", action="append", default=[], metavar="GLOB", help="a push to a ref matching this glob (refs/heads/main) runs the whole suite; repeatable")
    ap.add_argument("--select-command", default="", metavar="CMD", help="project test selection, shell-quoted, `{from}` and `{to}` replaced; prints one test path per line, `ALL` for everything (see the head of this file)")
    ap.add_argument("--failed-command", default="", metavar="CMD", help="with --select-command: prints the failing test files after a `full` run (for example `python tools/select_tests.py --map M --failed`); a failed run then reports each failing file the selection would not have chosen")
    ap.add_argument("--after-full-pass", default="", metavar="CMD", help="run after a `full` run exits 0, shell-quoted, `{from}` and `{to}` replaced (for example the selector's --record-full-run)")
    ap.add_argument("--select-timeout", type=float, default=SELECT_TIMEOUT, metavar="SECONDS", help=f"give the selection command this long, then run everything (default {SELECT_TIMEOUT:g})")
    ap.add_argument("--passed-file", default=DEFAULT_NAME, metavar="NAME", help=f"passed-trees file name in the git directory (default {DEFAULT_NAME})")
    ap.add_argument("--dry-run", action="store_true", help="print the chosen path and command, run nothing")
    a = ap.parse_args(argv)
    if a.fast_args and not a.slow_paths:
        ap.error("--fast-args needs at least one --slow-paths glob; without it every push would run only the quick tests")
    if a.failed_command and not a.select_command:
        ap.error("--failed-command needs --select-command: a selection miss compares failures with what the selection would have chosen")
    root = a.root.resolve()
    fast = shlex.split(a.fast_args)
    asked: List[Tuple[str, List[str], str]] = []
    path, reason, files, test_args = decide(
        root, a.from_ref, a.to_ref, a.docs or DEFAULT_DOCS, a.slow_paths, fast, a.passed_file, a.select_command, a.select_timeout,
        a.remote_ref, a.full_refs, asked,
    )
    nothing = path in ("none", "passed") or (path == "selected" and not test_args)
    cmd = None if nothing else build_command(a.command, test_args)
    picked = None
    unmeasurable = ""
    if cmd is not None and not a.dry_run and path == "full" and a.failed_command:
        # The run tests the working tree, the selection reads the pushed commit: a miss means something only when they are the same files.
        pushed = tree_of(root, a.to_ref)
        try:
            same = pushed is not None and worktree_tree(root) == pushed
        except (subprocess.CalledProcessError, OSError):
            same = False
        if not same:
            unmeasurable = "the working tree is not the pushed commit (uncommitted or untracked files, or a ref git cannot read)"
        else:  # before the run rewrites the store; the answer decide() already got is not asked for twice
            picked = asked[0] if asked else run_selection(root, a.select_command, a.from_ref, a.to_ref, a.select_timeout)
    print(f"PREPUSH path={path}: {reason}")
    print(f"PREPUSH range={a.from_ref}..{a.to_ref} files={'?' if files is None else len(files)}")
    print(f"PREPUSH command={'(none)' if cmd is None else ' '.join(cmd)}")
    sys.stdout.flush()
    if cmd is None or a.dry_run:
        return 0
    try:
        status = subprocess.run(cmd, cwd=str(root), check=False).returncode
    except OSError as e:
        print(f"PREPUSH cannot start the test command: {e}; fix --command", file=sys.stderr)
        return 1
    if status != 0 and picked is not None:
        for line in selection_misses(root, a.failed_command, a.from_ref, a.to_ref, picked, a.select_timeout):
            print(line, file=sys.stderr)
    elif status != 0 and unmeasurable:
        print(f"PREPUSH selection-miss: cannot measure, {unmeasurable}", file=sys.stderr)
    if status == 0 and path == "full" and a.after_full_pass:
        try:
            after = subprocess.run(parse_command(a.after_full_pass, a.from_ref, a.to_ref), cwd=str(root), check=False, timeout=SELECT_TIMEOUT).returncode
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            after = -1
            print(f"PREPUSH cannot run --after-full-pass: {e}", file=sys.stderr)
        if after != 0:  # the push is not blocked: without the record the next selection simply runs everything
            print(f"PREPUSH --after-full-pass did not succeed (status {after}): the last full run is not recorded", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main())
