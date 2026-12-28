# Roadmap

What is left to do, in priority order inside each section. No dates. A finished item is deleted here and recorded in the changelog in the same commit. omp is the primary harness; other harnesses are compile targets.

## Now

## Next

## Later

### Claude Code: the remaining live checks
- Status: Not started
- Goal: the two points under "Not verified" in `development/reviewing-dangerous-commands/references/claude-code.md` are confirmed or corrected, and the `api` judge is tried with a real key (that `ANTHROPIC_API_KEY` reaches hook processes is verified; a `PreToolUse` hook was not observed, and a real key was not used).
- Deliverables: the results recorded in that file.
- Done when: the "Not verified" section is empty.
- Depends on: a project that uses managed settings, an administrator, and a real API key for the `api` judge backend.
- Docs: `development/reviewing-dangerous-commands/references/claude-code.md`.

### Gemini CLI target
- Status: Not started
- Goal: a project that also uses Gemini CLI gets working instruction files from the one source. Added only when a project needs it (owner, 2026-12-19), not ahead of need.
- Deliverables: a registry entry (`scripts/harnesses.json`) with facts read from its documentation (skills folders, instruction file, import syntax, native AGENTS.md support, size cap, minimum version) and a source with a date; a Gemini CLI setting that reads AGENTS.md (or generated import-only GEMINI.md files).
- Done when: `check_targets.py` passes for a sample project targeting it.
- Depends on: a project that uses Gemini CLI; its facts verified against its documentation.
- Docs: `PRINCIPLES.md` (§2.3, §2.5).

### Codex hooks with a real model
- Status: Not started
- Goal: know how a real model behaves with the Codex hooks. They are tested on the real Codex CLI with a stand-in for the model, which cannot show whether a model sends an approved command again as asked, or tries another way after a refusal.
- Deliverables: one interactive Codex session per hook with the steps and the result written into `reviewing-dangerous-commands/references/codex.md` and `keeping-docs-consistent/references/docs-impact.md`; the `/hooks` trust screen and the length of the prompt text checked on the way; fixes for what goes wrong.
- Done when: a real session shows a blocked command, an owner question answered yes and no, and one reminder, and the README note is gone.
- Depends on: a Codex login with a plan or an API key that may use the CLI.
- Docs: `INSTALL.md` (section 7).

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
