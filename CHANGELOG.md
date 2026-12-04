# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) once releases start.

## [Unreleased]

### Added
- reviewing-dangerous-commands: a skill that reviews the commands an agent is about to run and sorts them into allow, judge, ask the owner or block. Read-only `oc`/`kubectl` verbs (`get`, `list`, `describe`, `logs`, `api-resources`, `auth can-i`, `explain`, `version`, `whoami`) pass in any namespace, with `-A` and on cluster-scoped kinds; Secret reads outside owned namespaces, Secret values, and exec/rsh/cp/port-forward/attach outside owned namespaces still go to the owner; writes and deletes stay reviewed. Ships an omp extension, a classifier, a generated `toolInterceptor` judge rule that only matches borderline commands, an adapter template and a worked example adapter, and tests. Project facts (owned namespaces, buckets, protected objects, rules) live in `.agents/adapters/reviewing-dangerous-commands/adapter.md`.
- reviewing-dangerous-commands: Kafka and Qdrant review (new optional adapter keys `kafka.owned_topics`, `kafka.protected_topics`, `qdrant.owned_collections`, `qdrant.protected_collections`; existing adapters keep working), writes and bucket creation in object storage, table-format maintenance (`CALL ….system.…`, `expire_snapshots`, `remove_orphan_files`) and SQL in inline interpreter code sent to the judge, `%load <file>` reviewed by its content, tool-cache deletes inside the project pass, a database-operator kind named `cluster` is no longer taken for a cluster-wide object, and an unexpected classifier error answers `ask`.
- reviewing-dangerous-commands: a command whose tool the classifier does not model (for example `az group delete`, `gcloud compute instances delete`, `terraform destroy`, an in-house CLI with `--force`) now goes to the judge when it carries a delete or write word, instead of passing silently; known tools and read-only commands are unaffected. New optional adapter keys `unknown_tools.allow` (command words whose delete words may pass) and `unknown_tools.deny` (command words that always go to the judge); existing adapters keep working. The generated judge rule changes, so regenerate it (`judge-rule`) after re-pinning; `--check` reports the old block as stale. `help`, `Get-Help`, `Get-Command`, `tldr`, `whatis` and `apropos` count as text-only commands.
- posting-issues-and-prs: a platform-neutral skill for naming and labelling issues and pull or merge requests (Conventional Commits style title, `from:<team>` plus one `kind:*` label, survey the repository's conventions first), with an adapter template for platform calls and per-repository values.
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
- reviewing-dangerous-commands: for a tool the classifier does not model, strong delete words (`destroy`, `purge`, `wipe`, `drop`, `truncate`, `nuke`, `shred`, `erase`, `flushall`, `flushdb`, `terminate`, and `force` joined to a delete word such as `--force-delete`) now always go to the owner (`ask`, rule `unknown-tool-strong-keyword`) instead of the judge, because the judge scored `terraform destroy -auto-approve` far below its threshold; weaker words (`delete`, `remove`, `reset`, `prune`, `uninstall`, bare `--force`, ...) stay with the judge. A strong word inside a flag counts only as its first part (`--cap-drop` stays weak). `unknown_tools.allow` still silences the words of a listed command, strong ones too; `unknown_tools.deny` still sends a command to the judge, and a strong word it does not allow asks. The generated judge rule changes (the word `nuke` is added), so regenerate it (`judge-rule`) after re-pinning; `--check` reports the old block as stale.
- Skill entries go in the nearest AGENTS.md covering the paths the skill acts on; only repository-wide skills sit in the root file. The installer prints entries with a project-trigger placeholder instead of the skill description.
- Principles are omp-first: AGENTS.md is the single hand-written instruction source, other harness files are generated import-only targets, and skill copies, size caps and hard rules are handled per harness.
- Principles refined: accepted decision records change only in status, back-link or a typo fix; rules state scope and reason; only notable changes go in the changelog; scripts use explicit UTF-8; checks are project-declared.
- The forbidden-token list is a local, ignored file with a committed template; validation warns when it is empty.
- Decision records cover product and system decisions; tooling choices live in instruction files, adapters and the changelog.
- Pinning a copy into the project is the default install target; user-level install happens only on request.
- PRINCIPLES.md moved to the repository root and applies to every category; scripts discover any top-level category folder.

### Fixed
- Gaps found on Windows and in a repository without a remote: `check_changelog.py --no-link-refs` skips the link-reference requirement; `lint_docs.py` reads links only in files named by `link_extensions` (default `.md`), so `a[b](c)` in source code is no longer a dead link; the example pre-commit config excludes pinned skill copies under `.agents/skills/` from the secrets and guardrails hooks; INSTALL.md no longer hard-codes the skill count and names `uv run --no-project python` for the Microsoft Store `python` stub.
- A wrong token in the forbidden-token list.

[Unreleased]: https://github.com/YuDiHsu/package-skills/commits/main
