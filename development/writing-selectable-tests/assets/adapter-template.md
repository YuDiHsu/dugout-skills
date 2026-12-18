# Adapter: writing-selectable-tests

Copy to `.agents/adapters/writing-selectable-tests/adapter.md` in the project and fill every line. Keep it under 40 lines.

## Paths
- Map file: `<path, for example tests/test-map.json>`; store (git-ignored) `<path, default .select-tests/store.json>`; scripts (`select_tests.py`, `select_tests_recorder.py`, `check_test_map.py`) in `<folder>`, on pytest's `pythonpath`.
- Test roots and test globs as written in the map: `<folders, globs>`.

## Commands
- Test command with the recorder: `<python -m pytest -p select_tests_recorder --select-map <map>, also in the pytest config's addopts>`; runner per marker or group: `<marker/group -> command>`.
- Map check: `<python <folder>/check_test_map.py --map <map> --opaque-baseline <baseline>>`, run in `<pre-commit on test files, the map and the baseline; CI>`; baseline file `<path, for example tests/wide-baseline.json>`.
- Test-value check: `<python <folder>/check_test_value.py --baseline <baseline>>` (scripts also in `<folder>`), run in `<pre-commit on test files and the baseline>`; baseline file `<path, for example tests/low_value_baseline.json>`; globs if not `tests/**/test_*.py`: `<globs>`; left out: `<--exclude globs, for example test files that are data for other tests, or none>`. Every baseline entry has a reason; the audit rules (`--audit`) are read at `<review of new tests | never>`, not gated.
- Selection call per layer: development `<select_tests.py --map <map>>`; what a commit would affect `<--staged>`; push `<--rev {to} --stamp git:full-run.json, via the pre-push hook's --select-command>`.

## Layers
- Set run at commit: `<none: only the fast checks>`; at push: `<selected, or a wider set>`; at merge: `<...>`.
- Where the whole suite runs (choose by the table in the skill, The layers; no CI means (b) or (c), never neither): `<(a) CI job and schedule | (b) pre-push --full-refs and the release step | (c) stamp gate: stamp path, --max-age-days, --max-commits, the --full-run command, plus (d) the scheduled local job: command, schedule, who sees a failure>`. The release step runs the full command: `<command>`.
- Files that always run everything (`always_all`): `<lock files, pytest config, **/conftest.py, the recorder and selector, hook configuration>`.

## What the recorder cannot see
- Programs the tests start and what each may read (`external_reads`, `[]` for none), with the reason: `<program -> globs, why>`.
- Code the recorder cannot trace (`untraced` rules): `<tests -> sources, why>`; tests that start Python with `-I`, `-S`, an env without PYTHONPATH or a fork: `<list or none>`.
- Other limits in this project (network, database, generated files, other languages): `<list and where each is covered>`.
