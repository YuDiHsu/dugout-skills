# Roadmap

What is left to do, in priority order inside each section. No dates. A finished item is deleted here and recorded in the changelog in the same commit. omp is the primary harness; other harnesses are compile targets.

## Now

### Harness registry and multi-target skills lock
- Status: Not started
- Goal: one machine-readable home for per-harness facts, so a harness is added by a registry entry. The lock already records every copy (`targets`, per-target hashes) for the two shipped targets, omp and Claude Code, which `install.py` holds as constants.
- Deliverables: a registry file listing, per harness, the instruction file name, import syntax, native AGENTS.md support, skills folders, always-loaded file, size cap and minimum version; install.py, `check_skills_lock.py` and `compile_claude_md.py` reading their targets from it instead of constants.
- Done when: a harness added to the registry gets its copies from `install.py project <path> --dry-run` and its hashes checked by `verify --project`, with no change to the scripts.
- Depends on: owner decision on the registry location.
- Docs: `PRINCIPLES.md` (§2.3, §2.5, §3.4), `scripts/install.py`.

## Next

### Compile validator
- Status: Not started
- Goal: one offline check that every generated target is fresh and unedited.
- Deliverables: a validator built from `check_skills_lock.py` and install.py's hashing that regenerates targets in memory and diffs them, checks each harness's size cap, allows only banner and imports in import-only files, and warns about a same-named user-level skill with a different hash.
- Done when: the validator runs as a pre-commit hook and fails on a stale, edited or oversized target.
- Depends on: Harness registry and multi-target skills lock.
- Docs: `development/guarding-repository/scripts/check_skills_lock.py`, `scripts/install.py`.

### INSTALL.md per-target installs
- Status: Not started
- Goal: INSTALL.md matches the principles on per-target skill copies for every harness, not only the two shipped ones.
- Deliverables: the per-target steps and lock example of INSTALL.md section 7 (omp and Claude Code) generalised to every harness in the registry; the failure-table row about a tool scanning another folder rewritten as a declared target.
- Done when: following INSTALL.md against a temporary folder produces every declared target and `verify` passes.
- Depends on: Harness registry and multi-target skills lock.
- Docs: `INSTALL.md`, `PRINCIPLES.md` (§3.4).

### Gemini CLI and Codex targets
- Status: Not started
- Goal: projects that also use Gemini CLI or Codex get working instruction files from the one source.
- Deliverables: a Gemini CLI setting that reads AGENTS.md (or generated import-only GEMINI.md files); a size-cap check for Codex.
- Done when: the validator passes for a sample project targeting both harnesses.
- Depends on: Compile validator.
- Docs: `PRINCIPLES.md` (§2.3, §2.5).

## Later

### Danger review for Claude Code
- Status: Blocked
- Goal: the danger-review automation of `reviewing-dangerous-commands`, today an omp extension, also protects projects that use Claude Code.
- Deliverables: a `PreToolUse` hook for Claude Code that runs the skill's classifier and, for the middle class, the judge model, with the owner dialog and the pending queue mapped to what the hook protocol offers; its tests and an INSTALL.md entry.
- Done when: a sample Claude Code project blocks a command the classifier refuses, asks for one it escalates, and passes a read, with the same adapter as the omp extension.
- Depends on: to be discussed with the owner (whether to port it, and what Claude Code's permission system and hook protocol should carry instead).
- Docs: `development/reviewing-dangerous-commands/SKILL.md`, `INSTALL.md` (section 7).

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
- Depends on: Compile validator; a project that needs it.
- Docs: `PRINCIPLES.md` (§2.1, §2.2).

## Owner decisions

| Decision needed | Default in use | Source |
| :--- | :--- | :--- |
| Where the harness registry lives and in what format. | A JSON file next to the install scripts. | `PRINCIPLES.md` §2.5 |
| How hard rules are marked in AGENTS.md for generation into always-loaded files. | Lines wrapped in `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->` (one or more blocks); `development/writing-agents-md/scripts/compile_rules.py` generates `.omp/RULES.md`. | `PRINCIPLES.md` §2.4 |
| Whether the danger-review automation gets a Claude Code port (a `PreToolUse` hook with the judge model), and who maintains it. | omp only. | `PRINCIPLES.md` §2.7 |
