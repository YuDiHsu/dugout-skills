# Adapter: writing-engineering-records

Copy to `.agents/adapters/writing-engineering-records/adapter.md` in the project and fill every line. Keep it under 60 lines.

## Paths
- Records folder and file naming: `<folder>/<pattern>`; template: `<path>`; record id scheme: `<scheme>`.
- Requirement document cited by the records: `<path or name>`; how sections are cited: `<format>`.
- Generated open-items list: `<path in the generated folder>`.

## Language and formats
- Record language: `<language>`. Section headings in that language: `<10 headings>`.
- Status words for the six statuses: `<resolved, verified, kept by design, merged into, open, unverified in the project language>`.
- Item table headers: id `<ID column>`, status `<column>`, follow-up `<column>`.
- Terminology and banned phrasing: `<link to the project's list>`.

## Commands
- Generate: `<python <skill>/scripts/generate_open_items.py --records ... --output ... --command ... --id-column ... --status-column ... --action-column ... --open-pattern ...>`.
- Freshness check in the test suite or hook: `<command with --check>`.
- Diagram check: `<command>`.
