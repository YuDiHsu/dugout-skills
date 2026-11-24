# Roadmap

What is left to do, in priority order inside each section. No dates. A finished item is deleted here and recorded in the changelog in the same commit. omp is the primary harness; other harnesses are compile targets.

## Now

### Harness registry and multi-target skills lock
- Status: Not started
- Goal: one machine-readable home for per-harness facts, and a lock file that records every place a project's skills are copied to.
- Deliverables: a registry file listing, per harness, the instruction file name, import syntax, native AGENTS.md support, skills folders, always-loaded file, size cap and minimum version; a `targets` field and per-target hashes in the skills lock; install.py writing project copies to every declared target instead of only `.agents/skills`.
- Done when: `install.py project <path> --dry-run` lists one copy per declared target and `verify --project` checks every target's hashes.
- Depends on: owner decision on the registry location.
- Docs: `PRINCIPLES.md` (§2.3, §2.5, §3.4), `scripts/install.py`.

## Next

### omp compile output
- Status: Not started
- Goal: hard rules reach omp subagents, which drop files named AGENTS.md.
- Deliverables: generation of `.omp/RULES.md` from the hard-rule lines of the project's AGENTS.md, marked as generated and recorded with a hash.
- Done when: regenerating on a clean project gives no diff and the validator flags a hand edit.
- Depends on: Harness registry and multi-target skills lock; owner decision on how hard rules are marked.
- Docs: `PRINCIPLES.md` (§1.6, §2.4).

### Compile validator
- Status: Not started
- Goal: one offline check that every generated target is fresh and unedited.
- Deliverables: a validator built from `check_skills_lock.py` and install.py's hashing that regenerates targets in memory and diffs them, checks per-target hashes, checks each harness's size cap, allows only banner and imports in import-only files, and warns about a same-named user-level skill with a different hash.
- Done when: the validator runs as a pre-commit hook and fails on a stale, edited or oversized target.
- Depends on: Harness registry and multi-target skills lock.
- Docs: `development/guarding-repository/scripts/check_skills_lock.py`, `scripts/install.py`.

### INSTALL.md per-target installs
- Status: Not started
- Goal: INSTALL.md matches the principles on per-target skill copies.
- Deliverables: steps and lock example for one copy per skills folder a harness scans, with hashes per target; the failure-table row about a tool scanning another folder rewritten as a declared target.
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

### Claude Code target
- Status: Not started
- Goal: projects that also use Claude Code get skills and instructions from the one source.
- Deliverables: skill copies in `.claude/skills`; import-only CLAUDE.md files in every folder that has an AGENTS.md, generated only when the project declares a Claude Code version or session that cannot read AGENTS.md.
- Done when: the validator passes for a sample project targeting Claude Code.
- Depends on: Compile validator.
- Docs: `PRINCIPLES.md` (§2.5, §3.4), `INSTALL.md`.

### Path-scoped rule target
- Status: Not started
- Goal: rules for one file type across folders compile into each harness's native form when a project needs them.
- Deliverables: one rule source rendered as path-scoped rules where a harness supports them and as nested AGENTS.md lines elsewhere.
- Done when: a project that declares such rules gets them in every target and the validator checks them.
- Depends on: Compile validator; a project that needs it.
- Docs: `PRINCIPLES.md` (§2.1, §2.2).

### Encoding check in validation
- Status: Not started
- Goal: the explicit UTF-8 rule for bundled scripts is enforced by a tool, not by wording.
- Deliverables: a validate.py check that flags text reads, writes and subprocess pipes without an explicit encoding.
- Done when: validation fails on a bundled script that omits the encoding.
- Depends on: none.
- Docs: `PRINCIPLES.md` (§2.7, §3.5), `scripts/validate.py`.

## Owner decisions

| Decision needed | Default in use | Source |
| :--- | :--- | :--- |
| Where the harness registry lives and in what format. | A JSON file next to the install scripts. | `PRINCIPLES.md` §2.5 |
| How hard rules are marked in AGENTS.md for generation into always-loaded files. | None yet. | `PRINCIPLES.md` §2.4 |
| Whether the Claude Code target generates import-only CLAUDE.md files by default or only for versions that cannot read AGENTS.md. | Only when declared. | `PRINCIPLES.md` §2.5 |
