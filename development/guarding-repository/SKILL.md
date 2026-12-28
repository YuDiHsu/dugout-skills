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
- Pre-push test selection: the test command, the documentation globs, the slow-path globs and the quick-run arguments (the last two optional), and optionally a selection command that names the tests a push needs (the project's own selector; `writing-selectable-tests` ships one and says where the whole suite runs), `--full-refs` refs and an `--after-full-pass` command.
- Snapshot hooks (only when several agents share one working tree): the environment the hooks need in the snapshot, for example `UV_PROJECT_ENVIRONMENT={root}/.venv`, because ignored files are not in it.
- Whether server-side branch protection exists.

## Scripts
All in `scripts/` (Python 3.9+, standard library only, `--help`); behaviour details of each: [references/scripts.md](references/scripts.md), read it before changing or debugging a hook.
- `scripts/check_commit_msg.py`: Conventional Commits first line, types, summary length and script, blank second line.
- `scripts/check_secrets.py`: staged environment files, secret-looking assignments, keys, disabled TLS verification in Python.
- `scripts/check_guardrails.py`: new `noqa`/`type: ignore`, removed test functions, deleted test files, workstation paths.
- `scripts/check_licenses.py`: licences of installed dependencies against an allow-list and a JSON exceptions file.
- `scripts/check_skills_lock.py`: offline check that pinned skills under `.agents/skills/` (and every other copy the lock records under `targets`, such as `.claude/skills/` for Claude Code) still match `.agents/skills.lock.json`; the folders come from the lock (its `harnesses` facts and the `dest` of each target); a skill in such a folder that no entry lists fails unless `--allow-unlocked FOLDER`, and `--list-pinned` prints the pinned folders for the scanner excludes.
- `scripts/check_targets.py`: the compile validator. Offline, from the lock's `harnesses` section (the facts `install.py` copied from its registry, never read from the skill repository), it regenerates what each target must be and diffs it: every recorded skill copy (missing, edited, stale after another target was refreshed), an import-only instruction file (Claude Code's `CLAUDE.md`) next to every AGENTS.md (the banner and the import and nothing else; a hand-written file that imports AGENTS.md is kept), each harness's always-loaded file within its size cap (an instruction file counts with its imports), `--registry PATH` the lock's facts against the registry (a clone of the skill repository: at the lock's commit; a `harnesses.json`: that file), and a warning for a same-named skill at user level with another hash. Facts in the lock are held to the registry's rules before use, so a hand-edited lock fails instead of moving the check. It imports `check_skills_lock.py`, so copy both. A lock with neither `harnesses` nor `registry` (a pin before v0.6.0) gets the copy checks and a note.
- `scripts/prepush_tests.py`: pre-push test selection, path `none`, `passed`, `selected`, `fast` or `full`; any uncertainty is `full`, and `--full-refs` makes a push to a listed ref run the whole suite and `--after-full-pass` runs a command after a passed `full` run (the selector's stamp), `--failed-command` makes a failed `full` run report the failing test files the selection would not have chosen. `--select-command` is the hook point for the project's own selector; where the whole suite runs without CI is decided in `writing-selectable-tests`, not here.
- `scripts/precommit_snapshot.py`: `install [--guard-push] [--env NAME=VALUE ...]`, `uninstall`, `run`; runs pre-commit's checks of a commit (merges and message hooks included) on a snapshot of the staged content, so a commit never stashes a shared tree; `--guard-push` refuses a push that would.
- Tests, to copy with their script: `scripts/test_check_commit_msg.py`, `scripts/test_check_secrets.py`, `scripts/test_check_guardrails.py`, `scripts/test_check_licenses.py`, `scripts/test_check_skills_lock.py`, `scripts/test_check_targets.py`, `scripts/test_prepush_tests.py`, `scripts/test_precommit_snapshot.py` (`python scripts/test_<name>.py`).

Copy the scripts into the project's hook folder (hooks must work on machines without this skill) and wire them as in `assets/pre-commit-config.example.yaml`. Keep project values in flags, not in edited copies. The installer can copy and update `precommit_snapshot.py` and `prepush_tests.py` for a project that pins this skill (`vendor.json`, `--vendor-dest guarding-repository=<hook folder>`); exclude those copies from the project's formatter and never edit them. It does not copy their tests: copy those again when a script changes.

## Steps
1. Read the adapter; list which hooks the project already has.
2. Copy the needed scripts; add the pre-commit entries with the adapter's flags.
3. Add the crafted-input tests described in [references/testing-hooks.md](references/testing-hooks.md) to the project's test suite.
4. Optional pre-push tests: copy `prepush_tests.py` and its tests, add the `prepush-tests` entry from the example config with the adapter's globs and arguments, and paste the hooks from `assets/conftest-record-passed.py` into the project's conftest (set its `HOOK` path). Test the selection as in the testing reference; success is `PREPUSH path=...` printed for each reachable path (`none`, `passed`, `fast`, `full` without a selector; `passed`, `selected`, `full` with one, which decides documentation changes too) and a full run recording a tree that a later push of the same content then skips. With a project selector (the `writing-selectable-tests` skill, copied into the project; this skill never calls another skill's files), add `--select-command "python <tools>/select_tests.py --map <map> --rev {to} --stamp git:full-run.json"`; success is `path=selected` with the tests it printed, and `path=full` when it prints `ALL`. The selector's side of the contract and the map belong to that skill (its map-and-selector reference, Hook contract); this skill only runs the command.
5. Optional, working tree shared by several agents: copy `precommit_snapshot.py` and its tests and run `precommit_snapshot.py install --env <adapter environment>` after `pre-commit install` (re-run it after every `pre-commit install -f`, which overwrites the hooks, and after updating the script). A push stashes too, for as long as the push checks run: push from a separate clean worktree, and add `--guard-push` so that a push from a tree with unstaged changes is refused (leave it out when one person works in the tree). Test as in the testing reference; success is a concurrent edit to an unstaged file surviving a commit byte for byte while the hooks saw the staged content.
6. Run `pre-commit run --all-files`; fix real findings in the code, not in the hook.
7. Optional agent rule: copy `assets/omp-rules/git-safety.md` into the agent's rules folder and test one blocked and one allowed command. For Claude Code copy `assets/claude-rules/git-safety.md` into `.claude/rules/` instead; it differs in one way: a Claude Code rule has no command condition, so it is loaded into every session as advice and does not fire when such a command is about to run (the hook that would enforce it, a `PreToolUse` hook, is not part of this skill). For review of every kind of risky command (reads versus writes, owned scope, a judge model), use `reviewing-dangerous-commands` instead of growing this rule.
8. Record in the adapter what hooks cannot cover (they run locally and can be skipped); server-side protection is the owner's decision. What to propose and how to check it, including CODEOWNERS syntax per platform: [references/server-side.md](references/server-side.md).

## Rules
- In a working tree shared by several agents, install `precommit_snapshot.py` so the hooks run on a snapshot of the index; commit through the harness as usual. Why: [references/scripts.md](references/scripts.md), Why the snapshot hook exists.
- A hook that blocks a correct change is fixed or its exception recorded with the owner's approval; never bypassed with `--no-verify`.
- A push never runs less than the content needs: docs-only and already-passed unchanged content skip, anything uncertain (git error, missing ref, new branch) runs the full suite. A selection command is trusted only for a clean answer (the contract is written once, in the Hook contract section of the map reference of `writing-selectable-tests`): anything else runs the full suite, and so does a slow-path change. With a selection command the selector decides documentation changes too, since its map can name tests that read documents; only content that already passed skips it. A shared worktree records only content unchanged from the start to the end of the run, and only after a whole-suite run with nothing skipped or deselected.
- New licence exceptions need the owner's approval and a reason in the exceptions file.
- Removing a failing test is never the fix.

## Report back
Hooks added or changed, the test cases run with results, `pre-commit run --all-files` exit status, and the limits recorded.
