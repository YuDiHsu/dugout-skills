---
name: writing-selectable-tests
description: "Runs only the tests a change can affect, found by recording what each test actually did (files executed, imported, opened or listed, programs started, in the test and in Python subprocesses) and selecting from that record, with a full run as the safety net. Ships a pytest recorder (coverage.py), a stdlib selector that returns test files for the current files, the index or a commit, and a map check. Use when test runs are too slow, when setting up test selection, when selection missed a test or ran needlessly, when writing tests that start programs or read files, or when the full suite has no CI to run it. Not for judging whether a test is worth keeping (checking-test-value), not for a suite that already runs in a few minutes, not for installing git hooks, and not for a hook that only skips tests for documentation-only pushes."
---

# Writing selectable tests

Select the tests a change can affect from what the tests did the last time they ran, not from reading code. Reading code cannot be made sound (dynamic imports, subprocesses, generated scripts); watching a run can. A selected set is the floor: a full run stays the safety net.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.7, §3.2, §3.5, §4.3, §4.5.

## When not to adopt it
- The whole suite already runs in a few minutes (the DORA target is feedback in under ten minutes): run it all, in parallel when it is not tiny (Parallel runs, below). Recording adds coverage tracing to every test, about 2.2 times the plain run in the worst case measured ([references/model.md](references/model.md)); selection pays back only when a selected run is a small part of the suite.
- The suite is not Python with pytest: the recorder covers Python and pytest only. Other languages can use the selector's contract and a map by hand ([references/pytest-and-other-tools.md](references/pytest-and-other-tools.md)), without recording.
- A tiny project, or a suite that rarely changes: the map and the store are upkeep without a saving.
Say so to the user and keep the full run before the push instead.

## Project adapter
First read the adapter (default `.agents/adapters/writing-selectable-tests/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (pytest config, CI files, an existing map); if it is still unknown, ask the user once and offer to record the answer. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`): the map and store paths and the pytest command that loads the recorder; which set runs at commit, at push and merge; where the full run happens (the table below); the `external_reads` and `untraced` declarations and why; where the scripts are vendored (one folder, never edited by hand) and how hooks call them.

## How it works
1. The recorder (`assets/select_tests_recorder.py`, a pytest plugin that needs `coverage`) records for every test, in the test process and in each Python process the test starts, the repository files that ran, were imported, opened for reading or listed, and every program started with its arguments. Run it on every test run; a full run rewrites the store, a selected run updates the tests it ran.
2. The selector (`scripts/select_tests.py`, standard library) compares the recorded content hashes with the files now (disk, `--staged` index or `--rev` commit) and prints the test files whose record no longer matches, plus failed, new and unrecorded ones. It prints `ALL` with no store, a changed environment fingerprint (Python version, operating system, files the map lists in `always_all`, the map) or a stale stamp when the change touches a file outside `docs_only`.
3. What the recorder cannot see (a non-Python program reading files without naming them, a JVM, a container, existence checks, network) is declared in the map: `external_reads` per program, `untraced` rules per test. Details, limits and costs: [references/model.md](references/model.md); map and CLI: [references/map-and-selector.md](references/map-and-selector.md).

## The layers
- By cost: a commit runs only the fast checks (hooks: lint, format, types, secrets, syntax, the map check; seconds); a push runs the tests the selector picks; the full suite runs where the project chose, below. The selector is never the only gate; a failure it found that selection skipped is a recorder, map or test defect to fix, not a reason to run more once.
- Slow tests are named: with the map key `slow_test_seconds`, a recorded run ends by naming its tests over the limit, new ones first (a notice, never a failure).
  Give them smaller data, fewer seeds per run or one shared prepared table; a busy machine inflates the numbers.
- The selected set is the floor, not the ceiling: run more when a change is cross-cutting, while debugging and before reporting a risky change done. `select_tests.py --explain` says why each file was picked.
- Where the full run happens is one choice per project, never none:

  | The project | Where the full run happens |
  | :--- | :--- |
  | has CI | (a) a CI job runs the whole suite on the main branch and on a schedule |
  | works on branches, merges rarely, no CI | (b) the pre-push hook runs the whole suite on pushes to the main branch (`--full-refs` of `guarding-repository`'s hook); a server-side merge bypasses it |
  | trunk-based (pushes to main), no CI | (c) the stamp gate: `select_tests.py --stamp git:full-run.json` answers `ALL` when the last whole-suite pass is missing, or older than N days (default 7) or N commits (default 50) and the change touches a file outside `docs_only` (a docs-only change never forces a full run); `--full-run -- <command>` runs the suite and records it only after exit 0 on an unchanged, clean tree; plus (d) recommended: a scheduled local full run (cron, Task Scheduler, systemd timer) off-hours |

  The soundness measure is the selection miss: a test that fails in a whole-suite run although the selection for the same change would not have chosen it. `select_tests.py --map M --stamp S --full-run -- <command>` asks the selection before the run (the run rewrites the store) and without the stamp gate (it would answer `ALL` and hide the miss) and, when the run fails, prints `SELECTION MISS <file>` for each such failing file (details: [references/map-and-selector.md](references/map-and-selector.md)). A miss is a map or recorder defect: fix the declaration, never the report. With `guarding-repository`'s pre-push hook the same report comes from `--failed-command "<selector> --map M --failed"` next to `--select-command`; in CI, run the full command through `--full-run` so the log shows it.

  Without CI the developer's machine is the only gate: (b) or (c) is required. The release step is the guarantee for tags and releases (it runs the full command): a hook sees only the refs of a push, and a tag on an already pushed commit triggers none.

## Parallel runs
Parallel runs help with or without selection (pytest-xdist, `-n auto`; details: [references/pytest-and-other-tools.md](references/pytest-and-other-tools.md), Parallel runs).
- A new project turns them on from the start when the suite is not tiny. On a tiny suite starting the workers costs more than it saves: compare both times.
- An existing suite is proven first: run it several times in parallel and in random order, check that each run has the same number of tests passed and skipped as the serial run, fix what fails, then turn it on.

## Rules for a selectable test
1. Tests are safe to run in parallel by default: independent, order-free, deterministic and hermetic. Each uses its own temporary folder and port 0 or a port per worker, shares no file or database, and leaves no environment or process-wide change behind; no network unless marked. A selected subset runs in another order; coupling shows when its partner is dropped.
2. Start Python with `sys.executable` and the inherited environment. Do not strip the environment, add `-I` or `-S`, or fork: the recorder traces children through the environment and cannot see those; the test then depends on the whole repository, or on the `untraced` rule that declares it.
3. Every external program a test starts (git, docker, node, a shell script) has an `external_reads` entry: the globs it may read. `[]` is a claim that the program reads nothing from the repository, which nothing checks; verify it (run the program as the tests do and look at which repository files it opens) before writing it, and expect it to be reviewed (`check_test_map.py` baselines it). A program with no entry makes its tests depend on the whole repository (except `docs_only`).
4. Read a repository file with Python (`open`, `read_text`, `listdir`, `glob`, `shutil.copytree`) so it is recorded. An existence check (`os.path.exists`, `stat`), a native reader (pyarrow, a C or Rust extension that opens the file itself) and a test of line endings are not seen: list the folder or open the file from Python, or declare the test in an `untraced` rule.
5. A heavy resource (a JVM, a database, a cluster) sits behind a fixture and a marker, and the map lists the tests in a group.
6. One test module per unit, named after it. Keep `conftest.py`, `__init__.py` and shared helpers thin: a conftest change runs everything (`always_all` holds `**/conftest.py`), and a helper imported by many tests is a dependency of all of them, including what it read once and cached for the others (`lru_cache`, a module singleton). What it read without keeping anything stays with the test that asked; which caches are seen: [references/model.md](references/model.md), Attribution to code.
7. A file the project reads that no test opens (a build step, a deploy script) is not covered by any test; declare nothing for it, the full run is where it is caught.

## Scripts
Python 3.9+, standard library only except the recorder (`coverage`, `pytest`). The project vendors three files into one folder (hooks must work without this skill): `scripts/select_tests.py`, `scripts/check_test_map.py` and `assets/select_tests_recorder.py`, listed in `vendor.json`. The installer copies them (`install.py project <project> --vendor-dest writing-selectable-tests=<folder>`); they stay together because the others import the selector.
- `scripts/select_tests.py`: the selector, the stamp gate and `--full-run`; exit 0 for every answer, 2 for a usage error.
- `assets/select_tests_recorder.py`: the pytest plugin (`-p select_tests_recorder --select-map <map>`), also under pytest-xdist.
- `scripts/check_test_map.py`: validates the map and ratchets what makes selection wide (`--opaque-baseline FILE`, `--update-baseline`).
- Tests, not vendored: `scripts/test_select_tests.py`, `scripts/test_select_tests_recorder.py`, `scripts/test_select_tests_recorder_runs.py`, `scripts/test_select_tests_recorder_processes.py`, `scripts/test_select_tests_recorder_shared.py`, `scripts/test_select_tests_recorder_kept.py` (need pytest and coverage; shared fixtures in `scripts/select_tests_recorder_testlib.py`), `scripts/test_check_test_map.py`.
- Tests that cannot fail are found by `checking-test-value`, a separate skill.

## Steps
1. Read the adapter. Vendor the three files into the project's tools folder (`vendor.json`; or copy them by hand), add the folder to pytest's `pythonpath` (pytest 8.4 or later; earlier versions need the folder on `PYTHONPATH`, because `-p` loads the plugin before `pythonpath` applies), write the map from `assets/test-map.example.json`, git-ignore the store folder, and put `-p select_tests_recorder --select-map <map>` in the pytest options.
2. Run the whole suite once (`select_tests.py --stamp git:full-run.json --full-run -- <pytest command>`). Success: the store exists and `select_tests.py --map <map>` prints nothing.
3. Select: `select_tests.py --map <map> --pytest-args` (the working tree, while developing), `--staged` (what a commit would affect), `--rev <pushed commit>` (the push hook); `ALL` means run everything, nothing means no test needs to run. Run the printed files with the recorder still on. Feeding other runners: [references/pytest-and-other-tools.md](references/pytest-and-other-tools.md).
4. Wire it: the selection command in the pre-push hook (`guarding-repository`'s `--select-command`), `check_test_map.py --opaque-baseline <file>` in pre-commit on test files and the map (fast: it reads the store), and the full run chosen in the layers table. Show once that it fires: a stale stamp with a code change gives `ALL`, a failed full run leaves the stamp alone.
5. A test was missed or run needlessly: `select_tests.py --explain`, then `check_test_map.py`; describe the program, declare the untraced code, or thin the helper. Do not add to the baseline to silence a new wide test; apply the printed fix.
6. Success: three real changes (code, data, docs only) select the expected files, `ALL` for the always-all files, and the map check exits 0.

## Rules
- Do not edit the map to make a failing selection pass; fix the declaration that was wrong.
- Only the whole-suite command records a stamp (`--full-run`, or `--record-full-run` with its exit status); a partial or failed run never does. The selector cannot check that the command after `--full-run` runs the whole suite: it trusts it, so keep that command the same one CI runs.
- Never remove a test to shorten a run; split by marker or group. Whether a test is worth keeping is `checking-test-value`'s question.

## Report back
The map and store paths, selection results for the sample changes, the map check exit status, where the full run happens, the measured cost of recording, and what the recorder cannot see in this project.
