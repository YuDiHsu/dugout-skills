---
name: guarding-repository
description: "Installs and maintains repository guard rails that tools enforce instead of wording: pre-commit hooks for commit messages, secrets, new lint suppressions, deleted tests, workstation paths and dependency licences, plus an agent rule that blocks hook bypass and force-push. Use when setting up or changing commit checks, when a hook blocks a commit, when adding a dependency, or when an agent rule for git safety is needed."
---

# Guarding a repository

Rules that matter are enforced by tools; prose only explains why. This skill wires portable hook scripts into a project and proves that each one fails when it should.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.7, §3.2, §3.5, §4.3, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/guarding-repository/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the repository (pre-commit config, manifests, existing hooks); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Where hook scripts live in the project and the pre-commit config path.
- Commit message types, summary language and length.
- The protected test folder and allowed absolute paths.
- Requirement files, the permitted licence pattern and the exceptions file with its approver.
- Whether server-side branch protection exists.

## Scripts
All in `scripts/` (Python 3.9+, standard library only, `--help`):
- `scripts/check_commit_msg.py`: Conventional Commits first line, types, summary length and script, blank second line.
- `scripts/check_secrets.py`: staged environment files, secret-looking assignments, keys, disabled TLS verification in Python.
- `scripts/check_guardrails.py`: new `noqa`/`type: ignore`, removed test functions, deleted test files, workstation paths.
- `scripts/check_licenses.py`: licences of installed dependencies against an allow-list and a JSON exceptions file.
- `scripts/check_skills_lock.py`: offline check that skills pinned under `.agents/skills/` still match `.agents/skills.lock.json` (catches hand edits; no clone or network needed). Newer upstream versions are checked when skills are updated, not in this hook.

Copy the scripts into the project's hook folder (hooks must work on machines without this skill) and wire them as in `assets/pre-commit-config.example.yaml`. Keep project values in flags, not in edited copies.

## Steps
1. Read the adapter; list which hooks the project already has.
2. Copy the needed scripts; add the pre-commit entries with the adapter's flags.
3. Add the crafted-input tests described in [references/testing-hooks.md](references/testing-hooks.md) to the project's test suite.
4. Run `pre-commit run --all-files`; fix real findings in the code, not in the hook.
5. Optional agent rule: copy `assets/omp-rules/git-safety.md` into the agent's rules folder and test one blocked and one allowed command. For review of every kind of risky command (reads versus writes, owned scope, a judge model), use `reviewing-dangerous-commands` instead of growing this rule.
6. Record in the adapter what hooks cannot cover (they run locally and can be skipped); server-side protection is the owner's decision.

## Rules
- A hook that blocks a correct change is fixed or its exception recorded with the owner's approval; never bypassed with `--no-verify`.
- New licence exceptions need the owner's approval and a reason in the exceptions file.
- Removing a failing test is never the fix.

## Report back
Hooks added or changed, the test cases run with results, `pre-commit run --all-files` exit status, and the limits recorded.
