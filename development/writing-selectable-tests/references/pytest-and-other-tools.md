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
- Parallel runs: the recorder works with pytest-xdist (workers record, the controller writes the store).
- A run with `-k`, `-m`, explicit test ids, `-x`, `--lf` or a deselected test records only the tests that ran; the others keep their entries (one leaves the store only when its file was collected whole by a run without `--lf` and the test is gone).
- A test that passes alone and fails in the full run exposes a hidden dependency between tests; fix the test.

## Parallel runs
- `-n auto` (pytest-xdist) starts one worker per physical core; `-n <number>` sets the count and `-n 0` turns it off. `--dist loadfile` keeps a file's tests on one worker; then no run ends before its slowest file does, so split a file that takes minutes.
- Per worker: `tmp_path` folders are already separate. Name a shared resource after the `worker_id` fixture or `PYTEST_XDIST_WORKER` (`gw0`, `gw1`, ...). Listen on port 0 and read the port the system gave.
- A session fixture runs once in every worker, so one that creates a shared database or file needs a per-worker name or a lock.
- Every worker must collect the same tests in the same order: do not parametrize from a set or another unordered source. Worker output is not streamed (`-s` does not work), and `--pdb` is disabled.
- Random order, one of two plugins: `pytest-randomly` shuffles every run as soon as it is installed, prints its seed, takes `--randomly-seed=<n>` to repeat an order and `-p no:randomly` to turn it off, also resets `random.seed()` per test, and works with xdist; `pytest-random-order` shuffles only with `--random-order` and repeats with `--random-order-seed=<n>`. Check the plugin's supported Python versions against the project's.
- Proving an existing suite: record the serial run's passed and skipped counts, run at least three times with `-n auto` and shuffling, compare the counts each time, repeat a failing order with its seed, fix the test (not the order), then add `-n auto` to the pytest options. Keep the shuffle plugin only if the project wants every run shuffled.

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
