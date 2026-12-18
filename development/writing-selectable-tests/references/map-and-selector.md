# The map, the selector and the checks

## The map (JSON, UTF-8; unknown keys are an error)
| Key | Meaning |
| :--- | :--- |
| `test_roots` | Required. Folders holding tests. |
| `test_globs` | File names of tests. Default `["test_*.py", "*_test.py"]`. |
| `test_exclude` | Globs of files that match `test_globs` but are runners or helpers, not tests (a script that only starts the real test files): they are never reported as test files without a record. |
| `exclude` | Globs never recorded or hashed (besides `.git`, virtual environments, caches, the store folder). |
| `always_all` | Globs whose change runs everything: lock files, `conftest.py`, pytest config, the recorder and selector, hook configuration. The map itself always does. |
| `docs_only` | Files the default watch of a program leaves out (documents). A document a test opens is still its dependency. |
| `store` | The recorded dependencies, default `.select-tests/store.json`. Git-ignore its folder; a hash cache sits beside it. |
| `external_reads` | Per program (lower case, no `.exe`): globs it may read; `[]` reads nothing; `"*"` applies to a program with no entry. Without `"*"` an undescribed program watches the whole repository except `docs_only`. Files named in its arguments always count. |
| `untraced` | List of `{"tests": [globs], "sources": [globs], "note": "why"}`: tests that run Python the recorder cannot see depend on the sources, instead of on the whole repository. |
| `groups` | Name to test globs, for `--group` and `--skip-group` (split by cost). |
| `all_args` | What `--pytest-args` prints for `ALL`. Default: the test roots. |
Globs: `*` and `?` stay inside a folder, `**` crosses folders, a glob without `/` matches at any depth, a leading `/` anchors at the root, a trailing `/` is the whole folder. A map written for the static selector (`source_roots`, `data`, `dynamic_ok`, `check_ignore`) is rejected with a message: those keys have no meaning now, the recorder sees what they declared.

## The recorder
`python -m pytest -p select_tests_recorder --select-map tests/test-map.json ...` (the folder of the file on `pythonpath`; load it first so conftest and plugin loading is recorded). Options: `--select-root DIR` (the map's paths start here; default the pytest rootdir), `--select-record off` or `SELECT_TESTS_RECORD=off` (no recording, entries stay). It needs `coverage`; under pytest-xdist it works as is. How it records and what it cannot see: [model.md](model.md).

## The selector: `select_tests.py`
- `--map M [--root R]`: files on disk against the store. `--staged`: the git index. `--rev REV`: the tree of a commit (pre-push: the pushed commit). Output: test files one per line, `ALL`, or nothing; `--pytest-args` space-joins and quotes them (`ALL` prints `all_args`; test for an empty string before calling the runner, because a runner without arguments runs everything); `--json` gives `mode` (`all`, `tests`, `none`), `reason`, `tests`, `explain`, `warnings`, `seconds`; `--explain` writes why to stderr. `--group` and `--skip-group` filter files and never narrow `ALL`. Exit 0 for every answer, 2 for a usage error or a bad map; a git failure answers `ALL`.
- Selection: see [model.md](model.md) (The store and the selector).
- Stamp gate (the full run without CI; the choice table is in SKILL.md, The layers): `--stamp FILE` answers `ALL`, with the reason, when FILE is missing, unreadable or dated in the future, the stamped commit is not an ancestor of the head, the pass is older than `--max-age-days` (default 7), or more than `--max-commits` (default 50) commits came after it; a head whose tree equals the stamped tree needs no commit count. NaN, infinite and negative limits are refused. It applies to every answer, "nothing to run" included. `git:NAME` is NAME in the git common folder, so every worktree of a clone shares one stamp (a separate clone has its own). `--full-run -- CMD` runs CMD (the whole-suite command with the recorder) and writes the stamp (UTC time, commit, tree) only when CMD exits 0, HEAD did not move and the tracked files were clean and unchanged; any other outcome leaves the stamp alone. `--record-full-run STATUS [--stamp-rev REV]` is for a hook that ran the suite itself: it records only for status 0, and for HEAD only when tracked files are clean.
- Run the selector with the interpreter that runs the tests: the fingerprint holds the Python version.

## Hook contract
A hook that calls the selector uses this contract, which `guarding-repository`'s pre-push hook implements for `--select-command`: the command prints UTF-8, one existing test path per line; a first line `ALL` means run everything; no output with exit 0 means run nothing; anything else (a non-zero exit, a timeout, a command that cannot start, output that is not UTF-8, a line that is not an existing path) means run everything. `{from}` and `{to}` in the command are replaced by the pushed range; the selector needs only the pushed commit: `python tools/select_tests.py --map tests/test-map.json --rev {to} --stamp git:full-run.json`. The test command the hook then runs carries the recorder (`-p select_tests_recorder --select-map <map>` in the pytest options), so a selected push updates the store. A full run by the hook records the stamp through its `--after-full-pass` command.

## The check: `check_test_map.py --map M`
Validates the map (exit 2 on a schema error) and reports globs that match nothing (exit 1): `test_roots` that are not folders, and every glob of `always_all`, `external_reads`, `groups` and the `untraced` rules. With a store it lists the tests that make selection wide: a program with no `external_reads` entry, or an untraced process, each with the test file and the fix.
`--opaque-baseline FILE` is a ratchet: the baseline records the current (test file, cause) pairs and the `untraced` rules; the check fails when a pair or rule is not in it and prints the fix (describe the program in `external_reads`, run only traced Python, or declare the code in `untraced`); entries that disappeared are noted, never failed; `--update-baseline` rewrites the file (growing it takes the flag, so it shows in review). What it protects: a new test that starts an undescribed program, and a broad `untraced` rule, cannot slip in unnoticed. Without a store (a fresh clone, CI) it says so and passes; run it where the store is, in pre-commit on test files and the map.

## Limits
- The selector knows what ran when the test last ran, not what the test would do on another machine, another day or with other environment variables: the fingerprint covers the Python version and the `always_all` files, the full run covers the rest.
- A test that is flaky or depends on time selects on the same files as any other; a failure is selected again until it passes.
- Symbolic links: a file reached through a link is recorded by its path inside the repository; a link to a file outside the root is not a dependency.
- A selected run is not a whole-suite run: a hook that records "this tree passed" (as `guarding-repository` does) must record only after a whole-suite run.
