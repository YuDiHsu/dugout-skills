# Adapter: guarding-repository

Copy to `.agents/adapters/guarding-repository/adapter.md` in the project and fill every line. Keep it under 60 lines.

## Paths
- Hook scripts in the project: `<folder>`; pre-commit config: `<path>`.
- Licence exceptions file: `<path>` (JSON `{"exceptions": {"<package>": "<reason>"}}`); requirement files checked: `<paths>`.
- Agent rules (omp rules folder, or `.claude/rules/` for Claude Code): `<folder>`.

## Rules
- Commit message: types `<list>`, summary language `<none|cjk|latin>`, maximum `<N>` characters.
- Test folder protected against removals: `<path>`. Allowed absolute paths (container paths): `<regex>`.
- Licences permitted: `<allow regex>`; who approves an exception: `<owner>`.
- Server-side protection in place (branch protection, no force-push): `<yes/no and where>`.
- Snapshot hooks (optional, several agents in one working tree): environment for the hooks in the snapshot `<NAME=VALUE list, {root} = shared tree root, for example UV_PROJECT_ENVIRONMENT={root}/.venv>`; install command `<python <hook folder>/precommit_snapshot.py install --env ...>`, with `--guard-push` when pushes must come from a clean worktree `<yes/no>`.
- Pre-push tests (optional): test command `<command>`; documentation globs `<globs, default *.md and docs/**>`; slow paths (a change there always runs the full suite) `<globs>`; quick-run arguments `<args, for example -m "not slow">`; selection command (optional) `<command with {from} and {to}, for example python <tools>/select_tests.py --map <map> --rev {to} --stamp git:full-run.json>`; full-run refs (optional, a project that merges rarely and has no CI) `<refs/heads/main>`; after-full-pass command (optional) `<for example python <tools>/select_tests.py --stamp git:full-run.json --record-full-run 0 --stamp-rev {to}>`; passed-trees file name `<name, default full-suite-passed>`.

## Checks
- `<pre-commit run --all-files>`; hook tests: `<test command>`.
