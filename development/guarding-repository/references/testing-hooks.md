# Testing hooks before relying on them

A hook that was never seen failing is not a guard. For every hook, prove both directions in a throwaway repository or with crafted inputs:

| Hook | Must pass | Must fail |
| :--- | :--- | :--- |
| check_commit_msg | a valid message in the project's language | wrong type, long summary, trailing period, missing blank line, wrong script |
| check_secrets | a placeholder value, an `.env.example` | a staged `.env`, a real-looking secret, `verify=False` in Python |
| check_guardrails | a renamed test that keeps its name, a container path | a new `noqa`, a removed test, a deleted test file, a workstation path |
| check_licenses | permitted licences and listed exceptions | an unlisted copyleft licence, a package without licence metadata |

Put the crafted-input checks into the project's test suite (import the script as a module and call its `check` function), so the hooks stay tested after edits. Agent-side rules (for example the omp rule in `assets/omp-rules/`) are tested with the tool's own command (`omp ttsr test --rule <file> --source tool --tool bash '<command>'`) for one command that must be blocked and one that must pass.

Pinned skill copies under `.agents/skills/` hold the patterns the scanners detect (secret regexes, an example workstation path in `--help` text), so the example config excludes them from `check_secrets` and `check_guardrails`; `check_skills_lock` is the guard for those copies. Test that the exclusion hides only that folder: the same crafted line must still fail in any other path.

Hooks run only where they are installed and can be skipped by the person committing. Protection that must also hold for people needs server-side branch protection; record that limit in the adapter.

## Testing the pre-push selection
`prepush_tests.py` decides from the files between two refs, so test it in a throwaway git repository with a base commit and a commit that changes the files under test (the shipped `scripts/test_prepush_tests.py` does this; copy it with the script). Each row needs its own commit and its own expected `PREPUSH path=` line, checked with `--dry-run`:

| Pushed change | Expected path |
| :--- | :--- |
| only files matching the docs globs | `none`, nothing runs, exit 0 |
| code, and the tree of the pushed commit is in the passed-trees file | `passed` |
| code outside the slow paths, quick arguments given | `fast`, the quick arguments are passed to the command |
| code in a slow path, or no quick arguments | `full` |
| a zero or missing ref, an unknown commit, a folder that is not a repository, git not found | `full` |

Also prove the recorder: a whole-suite run that passes with nothing skipped records the start tree and a later push of the same content is `passed`; a file edited or added while the run is in progress is not recorded (`record_if_unchanged` returns false); a run with `-m`, `-k`, `--deselect`, `--lf`, a skip, an xfail or an error records nothing; the passed-trees file stays in the git directory and the working tree stays clean.

## Testing the snapshot hook
`precommit_snapshot.py` is tested in a throwaway repository with a stub `pre-commit` on PATH that records where it ran and runs a snippet (the shipped `scripts/test_precommit_snapshot.py` does this). Prove each row, then once with the real pre-commit and a `verbose: true` local hook that prints `a.txt`:

| Situation | Expected |
| :--- | :--- |
| staged change, plus an unstaged edit and an untracked file | the hook runs in a snapshot folder, sees the staged content and no untracked file; the commit holds the staged content |
| a file in the shared tree is edited while the hook runs | the edit survives byte for byte |
| the hook fails, or changes a file (even when it exits 0) | the commit fails, the shared tree, index and HEAD are unchanged, a patch and the apply command are printed, no snapshot is left |
| the commit uses a temporary `GIT_INDEX_FILE` | the hook sees that index's content |
| clean tree | the backed-up pre-commit hook (or `pre-commit run`) runs in the shared tree and its exit code decides |
| `install` twice, `uninstall`, a foreign hook, `core.hooksPath`, a linked worktree | the original hook is restored byte for byte; a foreign hook is refused; the hook lands where git looks for it |
