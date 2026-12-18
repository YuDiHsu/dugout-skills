# Running the selected set with pytest, and the same idea elsewhere

## pytest
- Put the recorder in the pytest options so every run records: `addopts = -p select_tests_recorder --select-map tests/test-map.json` and `pythonpath = tools` in the pytest config (a `pytest.ini` or `pyproject.toml` change then runs everything: list it in `always_all`). `pythonpath` needs pytest 8.4 or later: earlier versions load `-p` plugins before it applies, so put the folder on `PYTHONPATH` instead. Keep the map path relative to the root; an absolute one is written as one word (`--select-map=PATH`) or set in `SELECT_TESTS_MAP`, because a separate existing path moves pytest's rootdir ([map-and-selector.md](map-and-selector.md), The recorder).
- Pass the printed paths as arguments, after testing for nothing and for `ALL` (one path per line, so a path with a space survives):
  ```sh
  out=$(python tools/select_tests.py --map tests/test-map.json --staged)
  case "$out" in "") ;; ALL) python -m pytest ;; *) printf '%s\n' "$out" | tr '\n' '\0' | xargs -0 python -m pytest ;; esac
  ```
  PowerShell: `$out = @(python tools/select_tests.py --map tests/test-map.json --staged); if ($out -contains 'ALL') { python -m pytest } elseif ($out.Count) { python -m pytest @out }`. `--pytest-args` prints the same paths on one quoted line for a caller that parses it itself; for `ALL` it prints the map's `all_args`.
- A whole-suite run that also records the stamp: `python tools/select_tests.py --map tests/test-map.json --stamp git:full-run.json --full-run -- python -m pytest`.
- Markers combine with the selection (`-m "not slow"` applies to the selected files); `--group NAME` and `--skip-group NAME` filter the selected files by the map's groups. Use markers for what a test needs to run and groups when the file is the unit of cost.
- Parallel runs: `-n auto` (pytest-xdist) distributes the tests, and the recorder works with it (workers record, the controller writes the store); `--dist loadfile` keeps a file on one worker. Tests must be order-free and independent.
- A run with `-k`, `-m`, explicit test ids, `-x`, `--lf` or a deselected test records only the tests that ran; the others keep their entries (one leaves the store only when its file was collected whole by a run without `--lf` and the test is gone).
- A test that passes alone and fails in the full run exposes a hidden dependency between tests; fix the test.

## Other ecosystems
The recorder is for pytest. Other runners need their own recorder; the selector reads any store of the same shape (`version`, `fingerprint`, `tests` with `file`, `outcome`, `deps`, `dirs`, `watches`), so one could be written for another runner. These tools solve the same job in their own ways (facts from their documentation):

| Tool | What it does for the same job |
| :--- | :--- |
| Bazel | Tests are targets with declared dependencies; `bazel query` `rdeps(universe, targets)` gives the reverse dependencies of changed targets within a universe, and the query result can over-approximate. |
| Pants | `--changed-since=<ref>` finds changed files from git; `--changed-dependents=transitive` adds every target that depends on them. A change in a lock file counts as a change to all users of any dependency in it. |
| Nx | `nx affected -t test` selects tasks whose declared inputs include a changed file; inputs must be declared or the task is missed; a lock-file change affects every task by default. |
| Jest | `jest --findRelatedTests <files>` runs tests related to given source files; `--changedSince` and `--onlyChanged` run tests related to changes. |
| Go | `go list -deps` lists the dependencies of packages; `go test` replays a cached successful package result for the same test binary and cacheable flags. |
| pytest-testmon | Records Python dependencies per test; does not track static files or network services ([model.md](model.md)). |
