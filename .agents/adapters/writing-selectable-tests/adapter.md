# Adapter: writing-selectable-tests

## Paths
- Map file: `.agents/adapters/writing-selectable-tests/test-map.json`; store (git-ignored) `.select-tests/store.json`; the scripts are used in place from `development/writing-selectable-tests/` (the recorder from `assets/`, the selector and map check from `scripts/`), put on `PYTHONPATH` by `scripts/run_checks.py`.
- Test roots: `design`, `development`, `scripts`; test globs `scripts/test_*.py`, `**/scripts/test_*.py` and `**/scripts/tests/test_*.py`; `test_exclude` names the danger reviewer's runner (`test_danger_classify.py`), which only starts the files under `scripts/tests/`; the recorded run collects those files directly (`run_checks.py` runs the runner in its plain mode).

## Commands
- Test command with the recorder: `python -m pytest -p select_tests_recorder --select-map .agents/adapters/writing-selectable-tests/test-map.json` (built by `scripts/run_checks.py --selected`).
- Map check: `python development/writing-selectable-tests/scripts/check_test_map.py --map .agents/adapters/writing-selectable-tests/test-map.json`; the pre-commit hook adds `--opaque-baseline .agents/adapters/writing-selectable-tests/wide-baseline.json` (the ratchet over wide tests, the untraced rules and the `[]` claims of `external_reads`).
- Selection: `python scripts/run_checks.py --selected` asks `select_tests.py --stamp .select-tests/full-run.json` (a stamp per worktree); commit: `uvx pre-commit run --all-files` does not run tests.

## Layers
- Commit: no tests. Push: the selected files (pre-push hook `run_checks.py --jobs 4 --selected`). Merge: CI.
- Where the whole suite runs: (a) CI on pull requests and pushes to `main` (Ubuntu and Windows, Python 3.13; Ubuntu, Python 3.9); locally the stamp gate (c) forces a full recorded run for a change outside `docs_only` when the last one is stale (defaults of `select_tests.py --help`). The release step is the full `python scripts/run_checks.py`.
- Files that always run everything (`always_all`): `scripts/run_checks.py`, `scripts/validate.py`, every `conftest.py`, the map, the recorder and the selector.

## What the recorder cannot see
- `git` (reads nothing of the repository: the tests use temporary repositories), `pre-commit` (same), `sh`, `cat` and `docker` (started by the synthetic projects of the recorder tests, which live in temporary folders), `node` (reads `development/reviewing-dangerous-commands/**`): `external_reads` in the map.
- Tests that start Python with `-I`, kill a process tree after a timeout or fork (`test_dc_cli.py`, `test_prepush_tests.py`, `test_check_triggers.py`, the recorder's own e2e tests): `untraced` rules name the folder each one runs, so it is not the whole repository; `wide-baseline.json` is the ratchet over them.
- Network, other languages: none in the tests.
