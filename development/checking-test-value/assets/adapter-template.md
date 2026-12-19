# Adapter: checking-test-value

Copy to `.agents/adapters/checking-test-value/adapter.md` in the project and fill every line. Keep it under 30 lines.

## Paths
- Script folder (where `check_test_value.py` is vendored, one folder, never edited by hand): `<folder, for example tools/testvalue>`; the installer was given `--vendor-dest checking-test-value=<folder>`.
- Baseline file: `<path, for example tests/low_value_baseline.json>`; every entry has a reason.
- Test globs if not `tests/**/test_*.py`: `<globs>`; left out (`--exclude`): `<globs, for example test files that are data for other tests, or none>`.

## Commands
- Blocking run: `<python <folder>/check_test_value.py --baseline <baseline>>`, run in `<pre-commit on test files and the baseline | CI | the project's check command>`. Never with `--audit` there.
- Audit run (`--audit --list`) read at: `<review of new tests | never>`; it is not gated.

## What the scan cannot see
- Tests that run the code and also search source text, a name that over-promises, duplicates, pinned prose, paths relative to the working folder, constants reached through a fixture: `<where the project reviews these>`.
