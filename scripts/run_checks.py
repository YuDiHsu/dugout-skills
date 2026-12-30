#!/usr/bin/env python3
"""Run every check this repository's CI runs, in one command (Python 3.9+, standard library only).

Stages, in order (`--only` picks some):
  compile   byte-compile every *.py under the root in memory, so syntax newer than the running Python fails
  checks    scripts/validate.py, scripts/check_triggers.py, scripts/check_sources.py (structure only),
            the changelog/roadmap lint and the docs lint of this repository's own documents
  lint      ruff (ruff.toml) and pyright (pyrightconfig.json), each when it is installed for this Python: the pinned
            versions are in .github/requirements/lint.txt. A missing one is named and skipped; with --require-lint, as
            CI's Ubuntu Python 3.13 job runs it, a missing one fails
  installs  scripts/install.py dry runs into temporary folders (user level and project level), and one real pin of every
            skill for every harness of scripts/harnesses.json into a temporary project, followed by
            compile_claude_md.py build and check_targets.py --registry <root> (the generated targets of a project are
            fresh and the lock's harness facts are the registry's)
  tests     every `**/scripts/test_*.py` found under the root, one interpreter per file; a failing file
            fails the run and is named in the summary

On Python 3.10+ every test file runs as AGENTS.md requires: `-X warn_default_encoding -W error::EncodingWarning`
plus PYTHONWARNDEFAULTENCODING=1 and PYTHONWARNINGS=error::EncodingWarning in the environment, so interpreters the
tests start are held to the same rule. Older interpreters have no EncodingWarning and run without them.

With --jobs N, the steps known to be slow start first (output stays in step order), and a test step that runs files at
once itself is told through TEST_JOBS to take only its share of the CPUs.

Every step runs even after a failure (use --fail-fast to stop at the first). Output of a passing step is hidden
(-v shows it); a failing step prints its full output. Under GitHub Actions each step is a log group and a failure
becomes an error annotation.

`--selected` replaces the per-file test steps by one recorded pytest run of the test files a change can affect, chosen by
the writing-selectable-tests selector from what the tests did when they last ran (needs pytest and coverage; without them
every test file runs as above). The first run, a run after a change to a file the map lists in `always_all`, and a run
with a stale stamp and a change that is not documents only (limits: `select_tests.py --help`) run every test file and
record the stamp. CI never uses it.

Examples:
  python scripts/run_checks.py                  # everything CI does
  python scripts/run_checks.py --only tests     # just the test files
  python scripts/run_checks.py --selected       # the test files this change can affect
  python scripts/run_checks.py --list           # show the steps without running them

Exit status: 0 all steps passed, 1 at least one step failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

STAGES = ("compile", "checks", "lint", "installs", "tests")
LINTERS = (("ruff", ["check", "."]), ("pyright", []))  # module, arguments; both read their configuration at the root
SKIP_DIRS = {"__pycache__", "node_modules"}
OWNER_SECTION = "Owner decisions"
# checking-test-value: the blocking rules over this repository's own tests (no baseline: nothing is a deliberate exception)
TEST_GLOBS = ["scripts/test_*.py", "design/**/scripts/test_*.py", "development/**/scripts/test_*.py", "design/**/scripts/tests/test_*.py", "development/**/scripts/tests/test_*.py"]
LINT_RULES = ".agents/adapters/keeping-docs-consistent/lint-rules.json"
TEST_MAP = ".agents/adapters/writing-selectable-tests/test-map.json"
SELECT_DIR = "development/writing-selectable-tests"
STAMP = ".select-tests/full-run.json"  # per worktree (git-ignored); `git:full-run.json` would share one across the worktrees of a clone
# Parts of the labels of the slow steps, slowest first (CI step times, 2026-12). Only the start order with --jobs
# depends on it, so a stale entry costs time, never a result.
SLOW_FIRST = (
    "test_select_tests_recorder_kept.py",
    "test_select_tests_recorder_shared.py",
    "test_select_tests_recorder_runs.py",
    "test_select_tests_recorder.py",
    "test_select_tests_recorder_processes.py",
    "test_danger_classify.py",
    "test_docs_impact.py",
    "test_prepush_tests.py",
    "test_select_tests.py",
    "test_docs_impact_claude_hook.py",
)

# A step is (stage, label, action); the action returns (ok, output).
Result = Tuple[bool, str]
Step = Tuple[str, str, Callable[[], Result]]


def find_files(root: Path, suffix_ok: Callable[[Path], bool]) -> List[Path]:
    """Files under root accepted by suffix_ok, skipping hidden folders and caches, in a stable order."""
    found: List[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(folder) / name
            if suffix_ok(path):
                found.append(path)
    return found


def python_files(root: Path) -> List[Path]:
    return find_files(root, lambda p: p.suffix == ".py")


def discover_tests(root: Path) -> List[Path]:
    return find_files(root, lambda p: p.parent.name == "scripts" and p.name.startswith("test_") and p.suffix == ".py")


def discover_recorded_tests(root: Path) -> List[Path]:
    """The files the recorded run collects: the test files above, with a runner that only starts `scripts/tests/test_*.py`
    replaced by those files."""
    plain = [p for p in discover_tests(root) if not (p.parent / "tests").is_dir()]
    nested = find_files(root, lambda p: p.parent.name == "tests" and p.parent.parent.name == "scripts" and p.name.startswith("test_") and p.suffix == ".py")
    return sorted(plain + nested)


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def run_process(argv: List[str], cwd: Path, env: Optional[dict] = None) -> Result:
    env = dict(os.environ if env is None else env)
    env["PYTHONIOENCODING"] = "utf-8"  # stdio only; open() defaults stay untouched so EncodingWarning still fires
    proc = subprocess.run(
        argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace",
    )
    return proc.returncode == 0, proc.stdout


def compile_step(paths: List[Path]) -> Result:
    problems = []
    for path in paths:
        try:
            compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            problems.append(f"{path}: {exc}")
    return not problems, "\n".join(problems)


def installs_step(root: Path, kind: str) -> Result:
    script = str(root / "scripts" / "install.py")
    with tempfile.TemporaryDirectory() as tmp:
        if kind == "user":
            argv = [sys.executable, script, "user", "--dry-run", "--agent", "all", "--target", str(Path(tmp) / "skills"), "--claude-target", str(Path(tmp) / "claude-skills")]
        elif kind == "targets":
            return targets_step(root, script, Path(tmp))
        else:
            project = Path(tmp) / "project"
            project.mkdir()
            argv = [sys.executable, script, "project", str(project), "--dry-run", "--allow-uncommitted", "--agent", "all"]
        return run_process(argv, root)


def targets_step(root: Path, script: str, tmp: Path) -> Result:
    """Pin every skill for every harness into a temporary project, generate its instruction files and check every target."""
    project, home = tmp / "project", tmp / "home"
    project.mkdir()
    home.mkdir()
    (project / "AGENTS.md").write_bytes(b"# Rules\n- one rule\n")
    compile_md = str(root / "development" / "writing-agents-md" / "scripts" / "compile_claude_md.py")
    check = str(root / "development" / "guarding-repository" / "scripts" / "check_targets.py")
    registry = str(root)  # the clone: a clean checkout is held to the registry at its commit, a dirty one to the file
    output = []
    for argv in (
        [sys.executable, script, "project", str(project), "--allow-uncommitted", "--agent", "all"],
        [sys.executable, compile_md, "build", str(project)],
        [sys.executable, check, "--project", str(project), "--home", str(home), "--registry", registry],
    ):
        ok, out = run_process(argv, root)
        output.append(out)
        if not ok:
            return False, "\n".join(output)
    return True, "\n".join(output)


def start_order(steps: List[Step]) -> List[int]:
    """Indexes of the steps in the order to start them at once: the slow ones first, the rest as listed."""
    def rank(index: int) -> int:
        label = steps[index][1]
        return next((n for n, name in enumerate(SLOW_FIRST) if label.endswith("/" + name)), len(SLOW_FIRST))
    return sorted(range(len(steps)), key=rank)


def child_env(strict_encoding: bool, jobs: int = 1) -> dict:
    env = dict(os.environ)
    if jobs > 1:  # N steps must not each start a CPU count of processes
        env.setdefault("TEST_JOBS", str(max(2, (os.cpu_count() or 1) // jobs)))
    if strict_encoding:
        env["PYTHONWARNDEFAULTENCODING"] = "1"
        env["PYTHONWARNINGS"] = "error::EncodingWarning"
    else:
        env.pop("PYTHONWARNDEFAULTENCODING", None)
        env.pop("PYTHONWARNINGS", None)
    return env


def selected_tests_step(root: Path, tests: List[Path], jobs: int, strict: bool) -> Result:
    """One recorded pytest run of the test files the selector picks (all of them, and a stamp, when it answers ALL)."""
    py = sys.executable
    env = child_env(strict)
    tools = [str(root / SELECT_DIR / "assets"), str(root / SELECT_DIR / "scripts")]
    env["PYTHONPATH"] = os.pathsep.join(tools + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    selector = [py, str(root / SELECT_DIR / "scripts" / "select_tests.py"), "--root", str(root), "--map", TEST_MAP, "--stamp", STAMP]
    ok, out = run_process(selector, root, env)
    if not ok:
        return False, out
    answer = out.split()
    if not answer:
        return True, "no recorded dependency of any test changed: no test file runs"
    everything = answer == ["ALL"]
    targets = [rel(root, t) for t in tests] if everything else answer
    flags = ["-X", "warn_default_encoding", "-W", "error::EncodingWarning"] if strict else []
    pytest_cmd = [py] + flags + ["-m", "pytest", "-p", "select_tests_recorder", "--select-map", TEST_MAP, "-p", "no:cacheprovider", "-q"]
    if jobs > 1 and importlib.util.find_spec("xdist") is not None:
        pytest_cmd += ["-n", str(jobs)]
    pytest_cmd += targets
    if everything:  # a whole-suite run: record the stamp when it passes on an unchanged commit
        pytest_cmd = selector + ["--full-run", "--"] + pytest_cmd
    ok, out = run_process(pytest_cmd, root, env)
    return ok, f"{'ALL' if everything else len(targets)} test file(s) selected\n{out}"


def lint_steps(root: Path, require: bool) -> List[Step]:
    steps: List[Step] = []
    for module, args in LINTERS:
        if importlib.util.find_spec(module) is not None:
            steps.append(("lint", module, lambda m=module, a=args: run_process([sys.executable, "-m", m, *a], root)))
        elif require:
            hint = f"{module} is not installed; pip install --require-hashes --no-deps -r .github/requirements/lint.txt"
            steps.append(("lint", module, lambda h=hint: (False, h)))
        else:
            print(f"run_checks: {module} is not installed, its step is skipped (.github/requirements/lint.txt; CI runs it)", file=sys.stderr)
    return steps


def build_steps(root: Path, stages: List[str], selected: bool = False, jobs: int = 1, require_lint: bool = False) -> List[Step]:
    steps: List[Step] = []
    py = sys.executable
    strict = sys.version_info >= (3, 10)
    if "compile" in stages:
        sources = python_files(root)
        steps.append(("compile", f"compile {len(sources)} python file(s)", lambda: compile_step(sources)))
    if "checks" in stages:
        checks = [
            ("validate", ["scripts/validate.py"]),
            ("check_triggers", ["scripts/check_triggers.py"]),
            ("check_sources", ["scripts/check_sources.py"]),
            ("check_changelog", ["design/maintaining-changelog-roadmap/scripts/check_changelog.py", "--owner-section", OWNER_SECTION, "--max-entry-chars", "600"]),
            ("lint_docs", ["design/keeping-docs-consistent/scripts/lint_docs.py", "--rules", LINT_RULES]),
            ("check_test_value", ["development/checking-test-value/scripts/check_test_value.py", *TEST_GLOBS]),
        ]
        for label, args in checks:
            steps.append(("checks", label, lambda a=args: run_process([py, str(root / a[0])] + a[1:], root)))
    if "lint" in stages:
        steps += lint_steps(root, require_lint)
    if "installs" in stages:
        for kind in ("user", "project"):
            steps.append(("installs", f"install.py {kind} --dry-run", lambda k=kind: installs_step(root, k)))
        steps.append(("installs", "install.py project, compile_claude_md.py, check_targets.py", lambda: installs_step(root, "targets")))
    if "tests" in stages and selected and all(importlib.util.find_spec(m) is not None for m in ("pytest", "coverage")):
        tests = discover_recorded_tests(root)
        steps.append(("tests", "selected tests (recorded)", lambda: selected_tests_step(root, tests, jobs, strict)))
    elif "tests" in stages:
        if selected:
            print("run_checks: --selected needs pytest and coverage (pip install pytest coverage); running every test file", file=sys.stderr)
        flags = ["-X", "warn_default_encoding", "-W", "error::EncodingWarning"] if strict else []
        for path in discover_tests(root):
            argv = [py] + flags + [str(path)]
            steps.append(("tests", f"test {rel(root, path)}", lambda a=argv: run_process(a, root, child_env(strict, jobs))))
    return steps


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=None, help="repository root (default: the folder above this script)")
    p.add_argument("--only", nargs="+", choices=STAGES, metavar="STAGE", help="run only these stages: " + ", ".join(STAGES))
    p.add_argument("--list", action="store_true", help="print the steps and exit without running them")
    p.add_argument("--fail-fast", action="store_true", help="stop at the first failing step (sequential runs only)")
    p.add_argument("--jobs", type=int, default=1, metavar="N", help="run N steps at once (default 1); output stays in step order")
    p.add_argument("--selected", action="store_true", help="run only the test files a change can affect (writing-selectable-tests; needs pytest and coverage)")
    p.add_argument("--require-lint", action="store_true", help="fail when ruff or pyright is not installed, instead of skipping it")
    p.add_argument("-v", "--verbose", action="store_true", help="print the output of passing steps too")
    args = p.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    if not root.is_dir():
        print(f"run_checks: root {root} is not a folder", file=sys.stderr)
        return 2
    if args.jobs < 1 or (args.jobs > 1 and args.fail_fast):
        p.error("--jobs must be at least 1 and cannot be combined with --fail-fast")
    steps = build_steps(root, list(args.only or STAGES), args.selected, args.jobs, args.require_lint)
    if args.list:
        for stage, label, _ in steps:
            print(f"{stage:9} {label}")
        return 0
    if not steps:
        print("run_checks: nothing to run (no matching files under the root)", file=sys.stderr)
        return 2
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    failed: List[str] = []
    started = time.monotonic()
    print(f"run_checks: Python {sys.version.split()[0]}, {len(steps)} step(s), root {root}", flush=True)

    def timed(step: Step) -> Tuple[bool, str, float]:
        t0 = time.monotonic()
        ok, output = step[2]()
        return ok, output, time.monotonic() - t0

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {i: pool.submit(timed, steps[i]) for i in start_order(steps)} if args.jobs > 1 else {}
        for index, step in enumerate(steps):
            label = step[1]
            ok, output, took = futures[index].result() if futures else timed(step)
            if in_ci:
                print(f"::group::{'ok' if ok else 'FAIL'} {label}")
            print(f"{'ok  ' if ok else 'FAIL'} {label} ({took:.1f}s)", flush=True)
            if output.strip() and (not ok or args.verbose):
                print(output.rstrip(), flush=True)
            if in_ci:
                print("::endgroup::")
                if not ok:
                    print(f"::error title=run_checks failed::{label}", flush=True)
            if not ok:
                failed.append(label)
                if args.fail_fast:
                    break
    total = time.monotonic() - started
    if failed:
        print(f"\nrun_checks: {len(failed)} of {len(steps)} step(s) FAILED in {total:.0f}s:", file=sys.stderr)
        for label in failed:
            print(f"  FAIL {label}", file=sys.stderr)
        return 1
    print(f"\nrun_checks: all {len(steps)} step(s) passed in {total:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
