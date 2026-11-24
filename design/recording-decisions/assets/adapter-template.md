# Adapter: recording-decisions

Copy to `.agents/adapters/recording-decisions/adapter.md` in the project and fill every line. Keep it under 60 lines.

## Scope
- Decisions that get a record: `<for example architecture, data, interfaces, security, deployment>`; not recorded (kept in AGENTS.md, adapters, changelog): `<tooling and documentation-process choices>`.

## Paths
- Records folder: `<path>`; template: `<path or "assets/decision-template.md of the skill">`.
- Open-questions file: `<path>`; question ids look like `<Q + number>` and are never reused.
- Index file (generated): `<path>`.

## Language and formats
- Id: prefix `<P>`, `<N>` digits (text may omit leading zeros). Slugs in `<language>`; record text in `<language>`.
- Front-matter fields in use: `<list>`; status words: `<list>`; date field: `<name>`.
- Section names, if different from Decision / Consequences / Confirmation: `<names>`.
- The owner is `<who>`; how the owner's answer arrives: `<chat, issue, meeting notes>`.

## Rules
- Markers in documents: proposed value `<marker>`; open question `<marker>`; decided value `<marker with id>`.
- Documents that cite decisions and must be updated with a record: `<list, e.g. consistency notes, glossary>`.
- Who must confirm changing an accepted decision: `<owner>`.

## Checks
In order: `<python <skill>/scripts/check_decisions.py --dir ... --prefix ... --width ... --immutable --write>`, then `<docs lint>`, then `<project checks when data or rules changed>`.

## See also
- `<nested AGENTS.md or project docs that explain the decision process>`.
