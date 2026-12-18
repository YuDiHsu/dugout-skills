# Adapter: guarding-repository (this repository)

## Paths
- Hook scripts: used in place from `development/guarding-repository/scripts/` (this repository is their source, so no copy); pre-commit config: `.pre-commit-config.yaml`.
- Licence exceptions file: none; no dependency files exist (every bundled script uses the standard library only), so the licence hook is not wired.
- Agent rules: none here; the owner's agents carry their own git safety rule.

## Rules
- Commit message: types `feat,fix,docs,refactor,test,chore,ci,build,perf` (the script default), summary language `none` (English, not enforced by script), maximum 72 characters; pull request titles follow the same convention.
- Test folder protected against removals: `scripts/` (the repository's own tests); skill tests live in each skill's `scripts/` and are protected by the pre-push and CI runs, not by this hook. Allowed absolute paths: none.
- Licences permitted: not applicable; the approver for any future exception is the owner.
- Server-side protection on `main` (set 2026-12-18, owner asked for everything in the review to be done): the three CI checks `checks (ubuntu-latest, Python 3.13)`, `checks (windows-latest, Python 3.13)` and `checks (ubuntu-24.04, Python 3.9)` are required before a merge; force-push and deletion of `main` are refused; admins are not enforced. Renaming a CI job means updating the required checks (`gh api repos/YuDiHsu/package-skills/branches/main/protection`).
- Snapshot hooks: not used; each agent commits in its own worktree (`AGENTS.md`).
- Pre-push tests: `python scripts/run_checks.py --jobs 4 --selected` runs every check and, of the tests, the files the `writing-selectable-tests` selector picks from the recorded run (the first run, an `always_all` change or a stale stamp with a code change runs all of them); CI is the full run. No documentation or slow-path selection.

## Checks
- `uvx pre-commit run --all-files` (fast hooks); everything CI runs: `python scripts/run_checks.py`; hook script tests: `scripts/run_checks.py` runs `development/guarding-repository/scripts/test_*.py`.
