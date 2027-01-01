# Audit mode (existing project)

Use when the project already has code, history, instruction files or hooks. Same exploration as step 1 of SKILL.md; the output is a list of mismatches, and no file, hook, setting or installed skill changes.

## What to compare
For each row, the expectation comes from the owning skill and the project's own AGENTS.md and adapters, not from this list.

| Area | Mismatch to look for | Owning skill |
| :--- | :--- | :--- |
| Entry command | none exists, several compete, AGENTS.md names a command the task file lacks, or CI runs different checks | `setting-up-project-env` |
| Runtime | local version differs from the deployment target; two package managers; no lock file | `setting-up-project-env` |
| Hooks | hook config not installed, a hook never tested, a rule written in prose that a hook could enforce, no protection against a shared tree | `guarding-repository` |
| Tests | the whole suite runs before every commit or every push, or a test selection with no recorded store, no map or no `check_test_map`, or no full run anywhere (see the options in `writing-selectable-tests`); tests that start undescribed programs growing unchecked; tests that cannot fail (an assert on a constant, a constant echoed, a literal searched in source text) with no `check_test_value.py` blocking run or baseline | `writing-selectable-tests`, `checking-test-value` |
| Instruction files | over the size cap, restates code or docs, contradicts another file, commands that no longer exist, hard rules not marked or generated file stale, harness files that are copies instead of imports | `writing-agents-md` |
| Rule placement | a rule in AGENTS.md that belongs to a tool, skill or path rule; a hard boundary in no always-loaded file | `writing-agents-md` (where-a-rule-goes) |
| Lines that go stale | agent names, versions, run times, current rights or status written into AGENTS.md | `writing-agents-md` (Include only what the agent cannot find) |
| Command review | external systems owned by others with no protected list | `reviewing-dangerous-commands` |
| Test speed | a full run of about 5 minutes or more that does not run in parallel. Use a recorded time (CI log, earlier run) or a measured one; never start a run that long without first saying so and how long it may take. On Windows also the steps of `working-on-windows` (slow-tests) | `writing-selectable-tests` (Parallel runs) |
| Sandbox | a harness in use has a sandbox on this system, and neither the project file nor the user has it on. Report it as an offer with what it does not cover ([sandbox.md](sandbox.md)), not as a defect of a light setup | this skill, question 10 |
| Docs | a fact in two places with no check; a document with no rule in the docs-impact map; the AGENTS.md rule triggered by every tool config | `keeping-docs-consistent` |
| Records | no changelog or roadmap; open owner questions kept in chat or comments; decisions with no record | `maintaining-changelog-roadmap`, `recording-decisions` |
| Structure | README, CONTRIBUTING and docs mixed in one file; folder names that break the project's convention | `structuring-docs` |
| Skills | not pinned, pinned copy edited in place, lock file out of date, adapter missing | `writing-skills`, the skills repository INSTALL.md |

## Adopting skills mid-project
- Existing violations. A check that is new to the project often finds many violations that were already there (lint rules, tests that make selection wide in the test map, docs lint, instruction size). Do not fix them all in the adoption change, and do not switch the check off. Record a baseline the check reads, so it fails only on a new violation, and shrink the baseline as separate work. `check_test_map.py --opaque-baseline` already does this for tests (`--update-baseline` writes it; shrinking is always allowed, growing needs the flag and shows in review). For another check, follow the owning skill; where it has no baseline, use the tool's own (a linter's per-file ignore list or baseline file) and list the count as an open item in the roadmap, with the owner decision on when to shrink it.
- Existing conventions win. The project's own tool choices, folder names and commit style win over the skills' defaults: the adapter records what the project already does, and nothing is renamed or switched to match a skill.

## Output
One table, ordered by risk (a missing guard for something irreversible first):

| # | Area | Found (file and line) | Expected | Fix by | Effort | Decision needed |
| :-- | :--- | :--- | :--- | :--- | :--- | :--- |

- "Found" cites a file or a command result; an inference is marked `[INFERENCE]`.
- "Decision needed" lists the questionnaire question the owner must answer before the fix (for example, which resources belong to others); the questionnaire is asked only for those, never as a whole.
- End with the number of gaps per area and the proposed first three fixes. The owner chooses; each chosen gap is closed by the owning skill with its own approval step, and the report says which were closed.
