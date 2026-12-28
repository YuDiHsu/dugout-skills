# Testing hooks before relying on them

A hook that was never seen failing is not a guard. For every hook, prove both directions in a throwaway repository or with crafted inputs:

| Hook | Must pass | Must fail |
| :--- | :--- | :--- |
| check_commit_msg | a valid message in the project's language | wrong type, long summary, trailing period, missing blank line, wrong script |
| check_secrets | a placeholder value, an `.env.example` | a staged `.env`, a real-looking secret, `verify=False` in Python |
| check_guardrails | a renamed test that keeps its name, a container path | a new `noqa`, a removed test, a deleted test file, a workstation path |
| check_licenses | permitted licences and listed exceptions | an unlisted copyleft licence, a package without licence metadata |

`check_targets.py` is tested from a hand-built lock and project (the shipped `scripts/test_check_targets.py`): one fresh project that must pass, then one crafted target for each kind it must fail on (an edited, a missing and a stale copy, an edited, stale, missing or ignored instruction file, a file one line over its cap, a lock fact that is not the registry's); for a project that uses it, keep that test file next to the script.

Put the crafted-input checks into the project's test suite (import the script as a module and call its `check` function), so the hooks stay tested after edits. Agent-side rules (for example the omp rule in `assets/omp-rules/`) are tested with the tool's own command (`omp ttsr test --rule <file> --source tool --tool bash '<command>'`) for one command that must be blocked and one that must pass. A Claude Code rule (`assets/claude-rules/`) is only context, so there is nothing to block: start a session and check that `/context all` lists the file under Memory files.

Pinned skill copies under `.agents/skills/` (and the pinned folders of `.claude/skills/`, when the project pins for Claude Code) hold the patterns the scanners detect (secret regexes, an example workstation path in `--help` text), so the example config excludes them from `check_secrets` and `check_guardrails`; `check_skills_lock` is the guard for those copies. Test that the exclusion hides only those folders: the same crafted line must still fail in any other path, the project's own skill in `.claude/skills/` included.

Hooks run only where they are installed and can be skipped by the person committing. Protection that must also hold for people needs server-side branch protection; record that limit in the adapter.

## Testing the pre-push selection
`prepush_tests.py` decides from the files between two refs, so test it in a throwaway git repository with a base commit and a commit that changes the files under test (the shipped `scripts/test_prepush_tests.py` does this; copy it with the script). Each row needs its own commit and its own expected `PREPUSH path=` line, checked with `--dry-run`:

| Pushed change | Expected path |
| :--- | :--- |
| only files matching the docs globs | `none`, nothing runs, exit 0 |
| code, and the tree of the pushed commit is in the passed-trees file | `passed` |
| code outside the slow paths, quick arguments given | `fast`, the quick arguments are passed to the command |
| code in a slow path, or no quick arguments | `full` |
| a `--select-command` that prints test paths | `selected`, the paths are appended to the test command |
| a `--select-command` that prints `ALL`, exits non-zero, times out or cannot start | `full` |
| a `--select-command` that prints nothing and exits 0 | `selected` with no test, nothing runs |
| a `--select-command` and a passed tree, or a slow-path change | `passed`, `full`; the command is not asked |
| a `--select-command` and only documentation changed | the command decides: `selected` with its paths, or with none when the map says nothing reads the document |
| a `--select-command` that prints a warning line, an unknown path, a line starting with `-`, bytes that are not UTF-8, or `ALL` followed by lines | `full` |
| a `--select-command` that hangs with a child holding the pipes | `full` after `--select-timeout`, the child killed |
| a `--after-full-pass` command | runs only after a `full` path whose test command exited 0; a failing or missing command is reported and does not block the push |
| a push to a ref listed in `--full-refs` (`refs/heads/main`; the ref comes from `$PRE_COMMIT_REMOTE_BRANCH` or `--remote-ref`) | `full`, whatever changed, with or without a selector; `passed` when the tree already passed |
| a zero or missing ref, an unknown commit, a folder that is not a repository, git not found | `full` |

Also prove the recorder: a whole-suite run that passes with nothing skipped records the start tree and a later push of the same content is `passed`; a file edited or added while the run is in progress is not recorded (`record_if_unchanged` returns false); a run with `-m`, `-k`, `--deselect`, `--lf`, a skip, an xfail or an error records nothing; the passed-trees file stays in the git directory and the working tree stays clean.

## Testing the snapshot hook
`precommit_snapshot.py` is tested in a throwaway repository with a stub `pre-commit` on PATH that records where it ran and runs a snippet (the shipped `scripts/test_precommit_snapshot.py` does this). Prove each row, then once with the real pre-commit and a `verbose: true` local hook that prints `a.txt`:

| Situation | Expected |
| :--- | :--- |
| staged change, plus an unstaged edit and an untracked file | the hook runs in a snapshot folder, sees the staged content and no untracked file; the commit holds the staged content |
| a file in the shared tree is edited while the hook runs | the edit survives byte for byte |
| the same during a merge (`git merge`, and a conflict finished with `git commit`), with message hooks installed | the edit survives; every hook ran in the snapshot |
| `install --guard-push`, then a push with an unstaged edit; with only an untracked file | refused with the commands for a clean worktree; allowed |
| the same at the `commit-msg` stage, with a commit of named paths | the edit survives, the check sees the content of that commit and the message file; a failing check leaves the tree alone |
| the hook fails, or changes a file (even when it exits 0) | the commit fails, the shared tree, index and HEAD are unchanged, a patch and the apply command are printed, no snapshot is left |
| the commit uses a temporary `GIT_INDEX_FILE` | the hook sees that index's content |
| clean tree | the backed-up pre-commit hook (or `pre-commit run`) runs in the shared tree and its exit code decides |
| `install` twice, `uninstall`, a foreign hook, `core.hooksPath`, a linked worktree | the original hook is restored byte for byte; a foreign hook is refused; the hook lands where git looks for it |
