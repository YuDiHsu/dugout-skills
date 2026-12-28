# Slow test runs on Windows

A suite that takes many minutes on Windows is not a fixed cost. Do these steps in order and stop when the time is acceptable. Commands below use pytest; other runners have their own equivalents.

## 1. Measure first
- Total time of a full run, the number of tests run and skipped, and whether it already runs in parallel. Use a time the repository already has (CI log, recorded run) before starting a long run; say how long it will take before you start one.
- The slowest files: `pytest --durations=20` lists the slowest tests; add them up per file.
- What they do: starting processes (command-line tools, subprocesses, git) or many file operations, against only computing. Windows starts processes slowly, so process-heavy and file-heavy suites gain the most from the steps below; suites that only compute gain less from WSL.

## 2. Fix the slowest file
No run ends before its longest file does when workers take whole files (`--dist loadfile`, or one process per file). If one file takes minutes by itself, split it, share its expensive set-up in a fixture, or replace processes it starts with calls in the same process. Parallel runs cannot help before this.

## 3. Run in parallel
`pytest -n auto` (pytest-xdist). Prove the existing suite safe first: `writing-selectable-tests`, Parallel runs. Measure the time again; do not promise a gain you have not measured.

## 4. Run in WSL 2
Set up:
1. `wsl --install` in an administrator PowerShell, then restart. Ask the user first: it changes the machine.
2. Clone the repository on the Linux file system (under the home folder), not under `/mnt/c`: working across the two file systems is slow.
3. Install the runtime, the package manager and every external program the tests start.
4. Make a separate virtual environment there. A virtual environment is not portable; never share the Windows one.
5. Run the same test command.

Traps:
- A missing tool usually makes tests skip, silently. Compare the number of tests run and skipped with the Windows run, and read the skip reasons (`-rs`), before comparing times.
- Line endings: keep the `.gitattributes` rule from [traps.md](traps.md), so both checkouts hold the same bytes.
- A product that is itself a Windows program (a `.exe`, a PowerShell module, Windows paths, the registry, process trees) cannot be judged by WSL alone: run those tests on Windows.

## 5. Dev Drive
Keeping the Windows checkout and the package caches on a Dev Drive (a ReFS volume where Microsoft Defender runs in performance mode) can speed up file-heavy work. It needs Windows 11 and free disk space, and it changes how antivirus scans the files, so it is the user's decision. It does not speed up WSL.

## 6. Run only the affected tests
Use `writing-selectable-tests`, so a change runs the files it can affect instead of the whole suite.

## 7. Leave the full Windows run to CI
When developers run selected tests (or the suite in WSL) locally, a CI job on Windows runs the whole suite. Without CI, keep a scheduled full run on Windows.

## Report
Time and tests run and skipped, before and after each step taken, on which system.
