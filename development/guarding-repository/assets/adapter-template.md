# Adapter: guarding-repository

Copy to `.agents/adapters/guarding-repository/adapter.md` in the project and fill every line. Keep it under 60 lines.

## Paths
- Hook scripts in the project: `<folder>`; pre-commit config: `<path>`.
- Licence exceptions file: `<path>` (JSON `{"exceptions": {"<package>": "<reason>"}}`); requirement files checked: `<paths>`.
- Agent rules (for example omp rules): `<folder>`.

## Rules
- Commit message: types `<list>`, summary language `<none|cjk|latin>`, maximum `<N>` characters.
- Test folder protected against removals: `<path>`. Allowed absolute paths (container paths): `<regex>`.
- Licences permitted: `<allow regex>`; who approves an exception: `<owner>`.
- Server-side protection in place (branch protection, no force-push): `<yes/no and where>`.
- Pre-push tests (optional): test command `<command>`; documentation globs `<globs, default *.md and docs/**>`; slow paths (a change there always runs the full suite) `<globs>`; quick-run arguments `<args, for example -m "not slow">`; passed-trees file name `<name, default full-suite-passed>`.

## Checks
- `<pre-commit run --all-files>`; hook tests: `<test command>`.
