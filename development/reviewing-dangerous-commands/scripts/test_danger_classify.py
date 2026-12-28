#!/usr/bin/env python3
"""Runs every test of the danger reviewer: the test_dc_*.py files in tests/ (Python 3.9+, standard library only).

Run:  python test_danger_classify.py            (all tests)
      python test_danger_classify.py -v         (one line per test)
      python test_danger_classify.py --jobs 2   (test files at once)
One file alone:  python tests/test_dc_git.py
Each file runs in its own interpreter, with this one's -X and -W options and environment, several at once; a file's
output is printed in one piece when it ends. The default number of files at once is TEST_JOBS from the environment,
else the CPU count. test_dc_wallclock.py measures elapsed time, so it runs alone after the others; so does
test_dc_codex_live.py, which runs the real Codex CLI when there is one (CODEX_BIN, or `codex` on PATH) and is skipped else.
The tests use an inline demo adapter and the shipped example adapter; they read and write nothing outside a
temporary folder. Exit status 0 all passed, 1 a file failed, crashed or ran no test, 2 usage error.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

TESTS = Path(__file__).resolve().parent / "tests"
# test_dc_wallclock.py asserts on elapsed time, test_dc_codex_live.py waits for the real Codex: a loaded machine would fail them
ALONE = {"test_dc_wallclock.py", "test_dc_codex_live.py"}
RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)


def interpreter_flags() -> List[str]:
    flags: List[str] = []
    for name, value in sys._xoptions.items():
        flags += ["-X", name if value is True else f"{name}={value}"]
    for option in sys.warnoptions:
        flags += ["-W", option]
    return flags


def run_file(path: Path, verbose: bool) -> Tuple[Path, int, int, str, float]:
    """(file, exit status, tests run, its stdout and stderr in the order written, seconds)."""
    argv = [sys.executable, *interpreter_flags(), str(path)] + (["-v"] if verbose else [])
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # stdio only; open() defaults stay, so EncodingWarning still fires
    began = time.monotonic()
    proc = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace")
    ran = RAN.findall(proc.stdout)
    return path, proc.returncode, int(ran[-1]) if ran else 0, proc.stdout, time.monotonic() - began


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-v", "--verbose", action="store_true", help="one line per test")
    p.add_argument("--jobs", type=int, metavar="N", help="test files at once (default: TEST_JOBS, else the CPU count)")
    p.add_argument("--dir", type=Path, default=TESTS, help="folder of the test_dc_*.py files (default: tests/)")
    args = p.parse_args(argv)
    try:
        jobs = args.jobs if args.jobs is not None else int(os.environ.get("TEST_JOBS") or os.cpu_count() or 1)
    except ValueError:
        p.error("TEST_JOBS must be a whole number")
    if jobs < 1:
        p.error("--jobs and TEST_JOBS must be at least 1")
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    files = sorted(args.dir.glob("test_dc_*.py"))
    if not files:
        print(f"test_danger_classify: no test_dc_*.py in {args.dir}", file=sys.stderr)
        return 1
    # the largest files first: they usually take longest, and the longest must not start last
    pooled = sorted((f for f in files if f.name not in ALONE), key=lambda f: -f.stat().st_size)
    total, failed = 0, []
    began = time.monotonic()

    def report(result: Tuple[Path, int, int, str, float]) -> None:
        nonlocal total
        path, status, ran, output, took = result
        total += ran
        why = f"exit status {status}" if status else "ran no test" if not ran else ""
        if why:
            failed.append(f"{path.name}: {why}")
        print(f"== {path.name}: {why or 'ok'}, {ran} test(s), {took:.1f}s\n{output.rstrip()}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for future in concurrent.futures.as_completed([pool.submit(run_file, f, args.verbose) for f in pooled]):
            report(future.result())
    for path in files:
        if path.name in ALONE:
            report(run_file(path, args.verbose))
    print(f"\nRan {total} tests in {len(files)} file(s) in {time.monotonic() - began:.1f}s")
    if failed:
        print("FAILED\n  " + "\n  ".join(failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
