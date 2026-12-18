# Adapter: guarding-repository (this repository)

## Paths
- Hook scripts: used in place from `development/guarding-repository/scripts/` (this repository is their source, so no copy); pre-commit config: `.pre-commit-config.yaml`.
- Licence exceptions file: none; no dependency files exist (every bundled script uses the standard library only), so the licence hook is not wired.
- Agent rules: none here; the owner's agents carry their own git safety rule.

## Rules
- Commit message: types `feat,fix,docs,refactor,test,chore,ci,build,perf` (the script default), summary language `none` (English, not enforced by script), maximum 72 characters; pull request titles follow the same convention.
- Test folder protected against removals: `scripts/` (the repository's own tests); skill tests live in each skill's `scripts/` and are protected by the pre-push and CI runs, not by this hook. Allowed absolute paths: none.
- Licences permitted: not applicable; the approver for any future exception is the owner.
- Server-side protection: none on `main` (GitHub answers "Branch not protected"; checked 2026-12-18). The merge rule in `AGENTS.md` (green CI, then merge) is the only guard; enabling a required check is the owner's decision.
- Snapshot hooks: not used; each agent commits in its own worktree (`AGENTS.md`).
- Pre-push tests: `python scripts/run_checks.py --jobs 4` always runs in full (about two minutes); no documentation or slow-path selection.

## Checks
- `uvx pre-commit run --all-files` (fast hooks); everything CI runs: `python scripts/run_checks.py`; hook script tests: `scripts/run_checks.py` runs `development/guarding-repository/scripts/test_*.py`.
