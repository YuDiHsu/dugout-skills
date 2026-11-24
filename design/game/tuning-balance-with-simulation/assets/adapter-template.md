# Adapter: tuning-balance-with-simulation

Copy to `.agents/adapters/tuning-balance-with-simulation/adapter.md` in the project and fill every line. Keep it under 60 lines; put the symptom table and the check map into companion files in the same folder (`levers.md`, `checks.md`) and link them here.

## Paths
- Generated report: `<path>`; machine-readable results: `<path>` (never hand-edit).
- Tuning log: `<path>` (format: `<hash chain fields, neutral marker>`).
- Thresholds: `<document and section>`, mirrored by `<code constants file>` and held equal by `<test>`.
- Content data the levers live in: `<folders>`.

## Commands
- Fast run: `<command>` (selector syntax, run time, exit status meaning).
- Full run: `<command>`. Diff: `<command>`. Log check: `<command>`. Regenerate derived documents: `<command>`. Freshness: `<command>`. Everything: `<command>`.
- Environment quirks (shell, PATH, interpreter prefix): `<notes>`.

## Rules
- Philosophy and who owns thresholds: `<link to the owner's document>`; one-sentence stance: `<for example guard rails, not equalisation>`.
- Observations that are never targets: `<list>`.
- Number grid (enforced by `<validator>`): `<value shapes and steps per field type>`.
- Lever ladder, smallest first: `<L1 ... L6 as named in this project; the last rung is "ask the owner">`.
- Noise level for diffs: `<percent or absolute>`.
- Model facts that decide which lever works: `<for example which levers move only one mode, what counts as mitigation>`.
- Files never hand-edited: `<list>`.

## Checks
In order: `<fast run>` then `<full run>` then `<diff>` then `<regenerate>` then `<full check>`.

## See also
- `levers.md` (symptom, cause, lever), `checks.md` (check, report section, code, document section), nested AGENTS.md of the generated and data folders.
