---
name: guarding-repository
description: "Installs and maintains repository guard rails that tools enforce instead of wording: pre-commit hooks for commit messages, secrets, new lint suppressions, deleted tests, workstation paths and dependency licences, a pre-push hook that runs only the tests the pushed content needs, a hook layer that stops pre-commit's stash from discarding other agents' edits in a shared working tree, plus an agent rule that blocks hook bypass and force-push. Use when setting up or changing commit or push checks, when a hook blocks a commit or a push, when pushes run too many or too few tests, when adding a dependency, when several agents commit in one working tree and edits get lost, or when an agent rule for git safety is needed."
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
- Pre-push test selection: the test command, the documentation globs, the slow-path globs and the quick-run arguments (the last two optional).
- Snapshot hooks (only when several agents share one working tree): the environment the hooks need in the snapshot, for example `UV_PROJECT_ENVIRONMENT={root}/.venv`, because ignored files are not in it.
- Whether server-side branch protection exists.

## Scripts
All in `scripts/` (Python 3.9+, standard library only, `--help`):
- `scripts/check_commit_msg.py`: Conventional Commits first line, types, summary length and script, blank second line.
- `scripts/check_secrets.py`: staged environment files, secret-looking assignments, keys, disabled TLS verification in Python.
- `scripts/check_guardrails.py`: new `noqa`/`type: ignore`, removed test functions, deleted test files, workstation paths.
- `scripts/check_licenses.py`: licences of installed dependencies against an allow-list and a JSON exceptions file.
- `scripts/check_skills_lock.py`: offline check that skills pinned under `.agents/skills/` still match `.agents/skills.lock.json` (catches hand edits; no clone or network needed). Newer upstream versions are checked when skills are updated, not in this hook.
- `scripts/prepush_tests.py`: pre-push test selection from the files between `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`. Path `none` (only documentation changed), `passed` (the pushed commit's tree already passed the whole suite here), `fast` (no slow path changed and quick arguments are given) or `full`; any uncertainty is `full`. As a module it also gives `worktree_tree`, `record_passed` and `record_if_unchanged` for the recorder.
- `scripts/test_check_commit_msg.py`, `scripts/test_check_secrets.py`, `scripts/test_check_guardrails.py`, `scripts/test_check_licenses.py`, `scripts/test_check_skills_lock.py`: tests for the five checks above (`python scripts/test_<name>.py`; temporary repositories or folders, fabricated package metadata; the git ones skip when git is missing).
- `scripts/test_prepush_tests.py`: its tests (`python scripts/test_prepush_tests.py`, temporary git repository); copy it with the script and keep it in the project's test run.
- `scripts/precommit_snapshot.py`: `install [--env NAME=VALUE ...]`, `uninstall`, and `run` (the hook git calls). Installed as the git `pre-commit` hook (honours `core.hooksPath` and linked worktrees; pre-commit's own hook is kept as `pre-commit.snapshot-backup`, `uninstall` restores it). With unstaged changes or untracked files in the tree it runs `pre-commit run --hook-stage pre-commit` in a throw-away worktree whose files are exactly the staged content (`git write-tree`, honours `GIT_INDEX_FILE`), so pre-commit finds nothing to stash and the shared tree is never touched; with a clean tree it runs pre-commit the normal way. A hook that changes files in the snapshot fails the commit and the changes are saved as a patch with the command to apply them; nothing is copied back. The snapshot is always removed, stale ones at the next run.
- `scripts/test_precommit_snapshot.py`: its tests (`python scripts/test_precommit_snapshot.py`, temporary repositories, a stub `pre-commit` on PATH; needs git only); copy it with the script.

Copy the scripts into the project's hook folder (hooks must work on machines without this skill) and wire them as in `assets/pre-commit-config.example.yaml`. Keep project values in flags, not in edited copies.
Assets: `assets/conftest-record-passed.py` holds the pytest hooks that record a passed tree; `assets/adapter-template.md` is the adapter.

## Steps
1. Read the adapter; list which hooks the project already has.
2. Copy the needed scripts; add the pre-commit entries with the adapter's flags.
3. Add the crafted-input tests described in [references/testing-hooks.md](references/testing-hooks.md) to the project's test suite.
4. Optional pre-push tests: copy `prepush_tests.py` and its tests, add the `prepush-tests` entry from the example config with the adapter's globs and arguments, and paste the hooks from `assets/conftest-record-passed.py` into the project's conftest (set its `HOOK` path). Test the selection as in the testing reference; success is `PREPUSH path=...` printed for each of the four paths and a full run recording a tree that a later push of the same content then skips.
5. Optional, working tree shared by several agents: copy `precommit_snapshot.py` and its tests and run `precommit_snapshot.py install --env <adapter environment>` after `pre-commit install` (re-run it after every `pre-commit install -f`, which overwrites the hook). Test as in the testing reference; success is a concurrent edit to an unstaged file surviving a commit byte for byte while the hooks saw the staged content.
6. Run `pre-commit run --all-files`; fix real findings in the code, not in the hook.
7. Optional agent rule: copy `assets/omp-rules/git-safety.md` into the agent's rules folder and test one blocked and one allowed command. For review of every kind of risky command (reads versus writes, owned scope, a judge model), use `reviewing-dangerous-commands` instead of growing this rule.
8. Record in the adapter what hooks cannot cover (they run locally and can be skipped); server-side protection is the owner's decision.

## Rules
- In a working tree shared by several agents, install `precommit_snapshot.py` so the hooks run on a snapshot of the index; commit through the harness as usual. Cause: pre-commit stashes every unstaged change while hooks run and restores it afterwards, so an edit another agent makes in that window is discarded; the snapshot has nothing unstaged, so nothing is stashed and the shared tree is not touched. Parallel agents are normally isolated by worktree ([Claude Code worktrees](https://code.claude.com/docs/en/worktrees), [IQSS parallel-work chapter](https://iqss.github.io/dss-agentic-toolkit/chapters/parallel-work.html)); this is the case where they share one tree on purpose.
- A hook that blocks a correct change is fixed or its exception recorded with the owner's approval; never bypassed with `--no-verify`.
- A push never runs less than the content needs: docs-only and already-passed unchanged content skip, anything uncertain (git error, missing ref, new branch) runs the full suite. A shared worktree records only content unchanged from the start to the end of the run, and only after a whole-suite run with nothing skipped or deselected.
- New licence exceptions need the owner's approval and a reason in the exceptions file.
- Removing a failing test is never the fix.

## Report back
Hooks added or changed, the test cases run with results, `pre-commit run --all-files` exit status, and the limits recorded.
