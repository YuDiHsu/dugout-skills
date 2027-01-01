---
name: writing-engineering-records
description: "Writes and maintains evidence-based engineering records, one per milestone step, with acceptance results, limits and unverified items that carry follow-up actions and statuses, a revision log, and a generated list of every open item. Use when a step finishes and its record must be written, when an existing record is corrected, when limits or unverified items change status, or when the open-items list must be regenerated."
---

# Writing engineering records

An engineering record lets a reader trust every sentence without asking how it was obtained. It reports what was run and measured, what failed, and what is still open with what it waits on.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §1.3, §1.6, §3.2, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-engineering-records/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (existing records, templates); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Records folder, file naming, template and id scheme.
- The requirement document and how its sections are cited.
- Record language, section headings, status words and item table headers.
- Terminology and banned phrasing, if the project keeps a list.
- The generated open-items path and the generator command.

## Structure and evidence
Ten numbered sections, evidence rules and the status vocabulary: [references/record-structure.md](references/record-structure.md). The adapter gives the headings and words in the project language.

## Steps
1. Copy the template for a new step, or open the existing record and bump its version with a revision row.
2. Fill each section from command outputs, logs, files and commits; copy numbers exactly.
3. Every limit and unverified item gets a follow-up action and a status naming its evidence or blocker.
4. Sweep the limits and unverified items of earlier records: recheck open items against the repository and read-only queries; update status and bump those records.
5. Regenerate the open-items list with `scripts/generate_open_items.py` (flags from the adapter); never edit the generated file.
6. Validate diagrams with the adapter's command; run the freshness check.
7. Add the changelog entry in the same commit.

## Script
`scripts/generate_open_items.py` (Python 3.9+, standard library only; `--help`; tests in `scripts/test_generate_open_items.py`) reads the item tables of the records, lists every row whose status is open, links each to its record, and writes a banner with the regenerate command and a sha256 of the rows. `--check` exits 1 when the file is stale, for use in tests or hooks.

## Rules
- Records are explicitly named history logs: they keep versions and revision rows; current-state documents do not.
- One record per step; corrections bump the version.
- Open work belongs in the open-items list and the roadmap, not in prose that claims completion.

## Report back
Records written or updated with their new versions, items whose status changed, the open and closed counts, and the generator check exit status.
