---
name: designing-data-driven-content
description: Changes game content that is defined by rules in documents, content and numbers in data files, formulas in a registry and results produced by an engine or simulator, keeping all layers, the schema and the generated catalogues in agreement. Use for any edit to game data files, schemas, validators, formulas, generators or catalogues, or to the rule documents they implement; when adding, renaming or retiring a content item; or when a generated file is stale.
---

# Designing data-driven content

Rules live in documents, content lives in data, numbers come from an engine. A change is done only when all layers agree, the schema accepts it, and every generated file is regenerated.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §1.6, §1.9, §4.3, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/designing-data-driven-content/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing docs); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The order of authority between decisions, rule documents, data, code, derived and generated files.
- Where each layer lives (rule documents, data folders, schema and validator, formula registry and implementation) and how each is edited.
- The generated files, their commands, and the freshness checks.
- The checks in order, narrow first and full set; which changes need the full set.
- Which documents must follow which kind of change (routing).
- When to switch to the balance skill; environment quirks of the commands.

## Authority
Higher wins on conflict; the adapter has the real order. When a document and the code or data disagree, ask the owner which is right; do not pick a side. Generated files are never an authority. Changing a value the owner set is a decision: ask first and record the answer.

## Decide the layer first
Full routing, with examples: [references/layers.md](references/layers.md).
- Rule (counts, structure, limits, targets): edit the rule document first, then derived documents, then the schema and the validator.
- Content (names, text, nodes, effects, links between items): edit the data file only. Check every file that references what you rename.
- Numbers (coefficients, costs, budgets): edit the data on the number grid, then let the engine judge (balance skill if there is one).
- Formula: the registry entry first (id, expression, parameters, rounding, source section), then the single implementation. Never keep a second copy of a formula.

## Workflow
1. Read the rule sections and the data the change touches. Use a code-index or search tool before opening files.
2. Make the change in the layer above; keep generated files out of your hands.
3. Run the adapter's checks, narrow first. A change to data or the engine needs the full set, because derived outputs depend on all data.
4. If numbers moved, follow the balance skill before accepting them.
5. Regenerate catalogues and tables; confirm the freshness check passes.
6. Update every document that quotes the changed rule; search for terms the change made obsolete and remove them. Deleted content belongs in version control, not in "formerly" notes.
7. Add the changelog entry if the project keeps one.

## Schema and validation
Data is only as good as its schema. Every field has a type, a range and a meaning in a rule document; the validator enforces counts, references between files, number grids, budgets and text rules so reviewers do not have to. Add a rule to the validator when a mistake has happened twice. Detail: [references/schema-and-validation.md](references/schema-and-validation.md).

## Generated catalogues
Lists of content (a catalogue of items, a table of values) are generated from data, carry a banner and a data hash, and are checked for freshness. Edit the data and regenerate; never patch the output. See [references/generated-files.md](references/generated-files.md).

## Do not
- Hand-edit a generated file or a generated block inside a hand-written file.
- Put a number in two places without a check that keeps them equal.
- Rename an id without sweeping references (data, docs, tests, tables).
- Add a rule only in prose when the validator could enforce it.

## Report back
Commands run with exit status, files changed (by layer), generated files regenerated, failures left and why, and what the owner still has to decide.
