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
