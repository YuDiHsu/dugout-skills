# Roadmap

What is left to do, in priority order inside each section. No dates. A finished item is deleted here and recorded in the changelog in the same commit. omp is the primary harness; other harnesses are compile targets.

## Now

## Next

### Run the danger reviewer's test files concurrently
- Status: Not started
- Goal: `test_danger_classify.py` takes about as long as its slowest test file, not the sum of all of them.
- Deliverables: the runner starts each `tests/test_dc_*.py` in its own process, keeps each file's output together and exits non-zero when any fails; standard library only.
- Done when: a run is measurably shorter on Windows and in WSL and reports the same number of tests.
- Depends on: nothing; tests already write only in their own temporary folders.
- Docs: `development/reviewing-dangerous-commands/scripts/test_danger_classify.py`.

## Later

### Claude Code: the remaining live checks
- Status: Not started
- Goal: the two points under "Not verified" in `development/reviewing-dangerous-commands/references/claude-code.md` are confirmed or corrected, and the `api` judge is tried with a real key (that `ANTHROPIC_API_KEY` reaches hook processes is verified; a `PreToolUse` hook was not observed, and a real key was not used).
- Deliverables: the results recorded in that file.
- Done when: the "Not verified" section is empty.
- Depends on: a project that uses managed settings, an administrator, and a real API key for the `api` judge backend.
- Docs: `development/reviewing-dangerous-commands/references/claude-code.md`.

### Gemini CLI and Codex targets
- Status: Not started
- Goal: a project that also uses Gemini CLI or Codex gets working instruction files from the one source. Added only when a project needs one of them (owner, 2026-12-19), not ahead of need.
- Deliverables: a registry entry (`scripts/harnesses.json`) for each, with facts read from its documentation (skills folders, instruction file, import syntax, native AGENTS.md support, size cap, minimum version) and a source with a date; a Gemini CLI setting that reads AGENTS.md (or generated import-only GEMINI.md files); a size-cap check for Codex.
- Done when: `check_targets.py` passes for a sample project targeting the harness the project uses.
- Depends on: a project that uses the harness; the facts of that harness verified against its documentation. Codex: the skills already load from `.agents/skills/` (README, How portable it is today), so its entry is small; hooks (danger review, docs-impact reminder) are a separate, larger step.
- Docs: `PRINCIPLES.md` (§2.3, §2.5).

### Tools as an installable package
- Status: Not started
- Goal: the scripts that projects vendor today (`select_tests.py`, `check_test_map.py`, the recorder, `check_test_value.py`) can also be installed as a normal dependency, once vendoring costs more than it saves.
- Deliverables: a package in this repository with its own `pyproject.toml` that shares the repository tag as its version, builds the same files from the skills (one source, no second copy), and is published where projects can install it; INSTALL.md and the skills say when to vendor and when to depend.
- Done when: a sample project installs the package, runs the selector and the test-value check from it, and `verify` has nothing to say about vendored copies.
- Depends on: any one of these conditions holding: other projects ask for the tools as a normal dependency; CI images would `pip install` them instead of copying files; the size or the upgrade frequency of vendored copies disturbs projects' pull request diffs or lint; the recorder or `check_test_value.py` needs frequent fixes for Python or pytest upgrades, so one pin per project is not enough.
- Docs: `INSTALL.md` (Vendored files), `development/writing-selectable-tests/SKILL.md`, `development/checking-test-value/SKILL.md`.

### Path-scoped rule target
- Status: Not started
- Goal: rules for one file type across folders compile into each harness's native form when a project needs them.
- Deliverables: one rule source rendered as path-scoped rules where a harness supports them and as nested AGENTS.md lines elsewhere.
- Done when: a project that declares such rules gets them in every target and the validator checks them.
- Depends on: a project that needs it.
- Docs: `PRINCIPLES.md` (§2.1, §2.2).

## Owner decisions

| Decision needed | Default in use | Source |
| :--- | :--- | :--- |
| How hard rules are marked in AGENTS.md for generation into always-loaded files. | Lines wrapped in `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->` (one or more blocks); `development/writing-agents-md/scripts/compile_rules.py` generates `.omp/RULES.md`. | `PRINCIPLES.md` §2.4 |
