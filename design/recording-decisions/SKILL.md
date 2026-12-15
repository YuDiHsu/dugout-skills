---
name: recording-decisions
description: Records an owner's decision about the product or system the project builds, or the answer to an open question about it, as a short immutable decision record (ADR, MADR-lite) and updates everything the decision affects. Use when the user states, changes, confirms or reverses such a rule, picks one of several options, answers a listed question, turns a proposed value into a confirmed one, or asks why something was decided; also to check or re-index the records folder.
---

# Recording decisions

A decision record exists because the owner answered. It is short, numbered, never rewritten, and linked to the files it changes. The record is the reason; the documents state the result.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.4, §1.8, §4.4, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/recording-decisions/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing files); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The record scope: which kinds of decisions get a record (default: product and system decisions only).
- The records folder, id prefix and digit width, slug language, the record template.
- Required front-matter fields, status words, the date field.
- The open-questions file and how a question id is written.
- The markers for a proposed value versus a decided value inside documents.
- Who "the owner" is, the language of the records.
- The check command (usually `scripts/check_decisions.py` with flags) and the checks that follow it.

## Rules
- Draft with status `proposed`; set `accepted` only when the owner said so in this conversation. A value you invent stays a proposal, marked as such, in the document that owns it.
- Ids are never reused, including rejected or withdrawn ones. Next id = highest + 1.
- An accepted record is not rewritten. To change it, write a new record, mark the old one `superseded` (or `amended`) and add only the back-link. Fixing a typo is fine and is the only body edit.
- A record is about one screen: the decision, its direct consequences, how it is confirmed. Link to text; do not copy it.
- Record the owner's meaning, nothing added. If the answer is ambiguous, ask before writing.
- Removing a "proposed" marker from a value is itself a decision and gets a record.

## Steps
1. Check the scope in the adapter. A tooling or documentation-process choice gets no record: update the instruction file or adapter that owns it and add a changelog entry instead. Otherwise classify: new, amendment, supersession, answer to an open question, or confirmation of a proposal.
2. Allocate the id; copy `assets/decision-template.md` (or the adapter's template); fill the front matter and the three sections.
3. In the same change: update every file the record affects, remove the proposal markers it resolves, update related consistency notes, delete the answered question, add the files to `affects`.
4. On an old record only add the new status and the back-link.
5. Regenerate the index and run the check. Then run the broader checks the affected files need.
6. Add the changelog entry (see the changelog skill if the project uses it) and remove the matching row from any owner-decision list.
7. Report: record ids added or changed, the files affected, the check exit status.

## Statuses
`proposed` (drafted, not confirmed) then `accepted`; `amended` (still in force, refined by a later record); `superseded` (replaced); `rejected` and `withdrawn` (kept for the id and the reason). Allowed moves and the link fields: [references/record-format.md](references/record-format.md).

## Reading records
Find a decision by the id cited in the documents, or by the files in `affects`. The index lists id, title, status and date. When a record is superseded, follow `superseded-by` to the one in force. Never quote a superseded record as current.

## Script
`scripts/check_decisions.py` (Python 3.9+, standard library only; `--help` lists every flag; tests in `scripts/test_check_decisions.py`) validates file names, unique ids, front matter, status words, dates, required sections, two-way links, status-versus-link consistency and existing `affects` paths, and generates the index (`--write`). With `--immutable` it compares accepted records with a git baseline and fails if more than the status, back-links and `related` changed (`--allow-edit ID` for a typo fix). Details: [references/check-decisions.md](references/check-decisions.md).

## Report back
Record ids added or changed (with their status), the affected files updated, owner-decision rows removed, and the check exit status.
