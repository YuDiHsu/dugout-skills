# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) once releases start.

## [Unreleased]

### Added
- writing-skills: a skill for writing, generalising, reviewing and revising portable skills, with a SKILL.md template, an adapter template and a review checklist.
- Every skill's adapter step now reads the adapter and every AGENTS.md from the project root down to the folders it will change (PRINCIPLES §3.2), and validation checks that step.
- This changelog, backfilled from the repository history, and a roadmap of open work.
- Offline check that pinned skills still match the skills lock file, with an example pre-commit entry.
- Instruction-file guidance in writing-agents-md: size, what to cut, wording, scoped prohibitions and a completion-evidence template.
- Record-scope test in principle 1.8: a choice that changes what users experience or what the system does gets a decision record.
- Development skills: guarding-repository, writing-engineering-records, working-on-windows, writing-agents-md and setting-up-project-env.
- Design skills for changelogs and roadmaps, decision records, docs consistency and docs structure, plus game-design skills for balance simulation, data-driven content and game copy.
- Shared principles, an agent-readable INSTALL.md, and scripts that install, verify, update, remove and validate skills.

### Changed
- Skill entries go in the nearest AGENTS.md covering the paths the skill acts on; only repository-wide skills sit in the root file. The installer prints entries with a project-trigger placeholder instead of the skill description.
- Principles are omp-first: AGENTS.md is the single hand-written instruction source, other harness files are generated import-only targets, and skill copies, size caps and hard rules are handled per harness.
- Principles refined: accepted decision records change only in status, back-link or a typo fix; rules state scope and reason; only notable changes go in the changelog; scripts use explicit UTF-8; checks are project-declared.
- The forbidden-token list is a local, ignored file with a committed template; validation warns when it is empty.
- Decision records cover product and system decisions; tooling choices live in instruction files, adapters and the changelog.
- Pinning a copy into the project is the default install target; user-level install happens only on request.
- PRINCIPLES.md moved to the repository root and applies to every category; scripts discover any top-level category folder.

### Fixed
- A wrong token in the forbidden-token list.

[Unreleased]: https://github.com/YuDiHsu/package-skills/commits/main
