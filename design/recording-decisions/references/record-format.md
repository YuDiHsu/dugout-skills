# Decision record format (MADR-lite)

Background: [Architecture Decision Records](https://martinfowler.com/bliki/ArchitectureDecisionRecord.html) (one decision per file, immutable once accepted, kept in the repository), [Nygard 2011](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions), and [MADR](https://adr.github.io/madr/decisions/adr-template.html). The lite form drops "options considered" because the decision comes from an owner's answer, not from a comparison the agent ran.

## File
- Name: `<PREFIX><digits>-<slug>.md`, for example `ADR012-short-slug.md`. The id is permanent; the slug may be any lowercase ASCII words.
- Front matter then H1 then three sections.

```markdown
---
id: ADR012
title: Short name
status: accepted
decided: 2000-01-31
source: where the owner said it
amends: []
amended-by: []
supersedes: []
superseded-by: []
related: []
affects: [path/to/file.md]
---
# ADR012: Short name
## Decision
## Consequences
## Confirmation
```
The adapter may add fields (a round number, a source reference) and rename the three sections; pass the names to the script with `--fields` and `--sections`.

## Statuses and moves
| From | Allowed next |
| :--- | :--- |
| proposed | anything (a proposal may be edited freely) |
| accepted | accepted, amended, superseded |
| amended | amended, superseded |
| superseded, rejected, withdrawn | unchanged |

## Links
- `amends` / `amended-by`: the new record refines an older one that stays in force. The old one gets status `amended` and `amended-by`.
- `supersedes` / `superseded-by`: the new record replaces the old one. The old one gets status `superseded` and `superseded-by`.
- `related`: a plain pointer; may be added to an accepted record at any time.
- Links are two-way and the script fails if one side is missing.
- `affects` lists the files or globs the decision changed or constrains; they must exist.

## Writing the three sections
- Decision: the owner's meaning in one or two sentences, in the owner's terms.
- Consequences: what changes in the documents, data and rules, and what is now ruled out. Link, do not copy.
- Confirmation: how a reader checks it holds: a test, a lint rule, a document section, or "owner confirmed in conversation".

## Open questions
Unanswered questions live in the adapter's open-questions file, one per id that is never reused. When the owner answers, write the record, update the files, delete the question, and mention the question id in the record's `source`.

## Proposed versus decided values in documents
A value the owner has not confirmed carries the adapter's proposal marker; a decided one carries the decision id. Converting one into the other is the moment a record is written.
