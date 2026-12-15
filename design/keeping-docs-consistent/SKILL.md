---
name: keeping-docs-consistent
description: Changes a rule, number, name, version or term that is written in more than one document without leaving contradictions, and retires old terms safely, using a routing table, single sources of truth and a lint. Use for any edit that touches more than one document, adds or changes a registry or table entry, quotes a number from elsewhere, renames or moves a file (and every link and mention to it), or retires a term; also when two documents disagree. Also ships a docs-impact check (a project map from changed paths to the documents and skills that must follow, a commit-msg gate and an omp reminder before the agent reports done), so agents update the affected documents unprompted.
---

# Keeping documents consistent

A fact has one home. Everything else links to it or is generated from it. A mirror is allowed only where a test or generator holds it equal to its source.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §1.3, §1.4, §1.6, §1.9, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/keeping-docs-consistent/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing files); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The authority order between documents, data and code.
- The routing table: topic, owning document, files that must follow, check that proves it.
- The list of allowed mirrors and what holds each one equal (test, generator).
- The lint command and the rules file it reads (retired terms, moved paths, allow-list, naming rules, generated-folder banner, an optional size threshold).
- The docs-impact map path and where the commit-msg hook and the omp extension are installed (optional; see "Docs impact").
- Generated files and the commands that regenerate them.

## Steps
1. Find the owner of the fact in the routing table. If the topic is not listed, search first, then add a routing row once you know the answer.
2. Edit the owner. Then the files that must follow. Then derived and generated files: regenerate, do not hand-edit.
3. Find every reference: search documents, data, code comments, tests, instruction files, skills and adapters for the old wording, the id, the number and the path. A search or code-index tool beats reading files one by one.
4. Retiring a term, name or path: add it to the project's lint rules with the reason in the same change, then sweep ([references/retiring-terms.md](references/retiring-terms.md)). An allow-list entry is only for the one row that maps the old name to the new one.
5. If two sources disagree and you cannot tell which is intended, stop and ask the owner. Do not pick a side.
6. Run the lint, then the checks the routing row names.
7. Add the changelog entry if the project keeps one.

## Docs impact
A map (`.agents/docs-impact.json`, owned by the project) says which changed paths make which documents due: rule id, `when` path globs and optional commit types, the documents it `require`s, why, and the `skill` whose procedure updates them. The map only routes; the procedures stay in skills (changelog entry, decision record, routing-table row), so a rule names a skill instead of repeating its steps. Two enforcement points use `scripts/docs_impact.py`:
- Gate: a `commit-msg` hook (and `range` in pre-push or CI) refuses a commit whose staged paths trigger a rule while none of the required documents changed.
- Reminder: the omp extension `assets/omp-extension/docs-impact.ts` runs `session` mode at `session_stop`, before the agent reports done, and asks it to continue with the unmet list once per distinct list. It never blocks and fails open.
When the output names a rule: load its `skill`, update the document, run the commit again. If the change really affects no reader-facing document, waive it in the commit message with a reason of at least 10 characters: `Docs-impact: none (<reason>)` for all rules or `Docs-impact: <rule-id> n/a (<reason>)` for one; in the final reply, say which rule you judged not to apply and why.
Install: copy the example map and edit it, run `check-map`, add the `commit-msg` hook entry, copy the extension and edit its two constants; the exact entries are in [references/docs-impact.md](references/docs-impact.md).
Update the map in the same change that adds a document mirroring code, moves or retires one, or retires a skill; narrow a rule that is always waived.

## Authority
Higher wins on conflict; the adapter gives the real order. A typical order: the owner's latest decision, rule documents, data and code, derived documents, generated files. Generated files are never an authority: fix the source and regenerate.

## Single source of truth
- Quote a number by linking to its owner, not by copying it. Copy only when a check keeps the copy equal (a mirror).
- A new mirror needs its check in the same change. Mirrors without a check are drift waiting to happen. See [references/sources-and-mirrors.md](references/sources-and-mirrors.md).
- Current-state documents describe what is true now. History ("was X, now Y") goes to the changelog and version control, so documents have nothing to contradict.
- Identifiers (ids, section numbers, registry keys) are addresses: never reuse or renumber; retire visibly.

## Renames, moves and deletions
1. Record old to new in the lint rules (`moved_paths` or a retired term) so a stray mention fails.
2. Move with the version-control move, then update every link and anchor-based reference.
3. Sweep documents, tests that find text by anchor, scripts that hold path constants, roadmap links, instruction files.
4. Run the lint again; fix every dead link and stale mention it reports.

## Do not
- Add a second copy of a number or rule without a check that keeps it equal.
- Write history into current-state documents.
- Fix a generated file by hand, or add a banner to a hand-written one.
- Silence a lint hit by widening the allow-list; fix the text or retire the term properly.

## Script
`scripts/lint_docs.py` (Python 3.9+, standard library only; `--help`; tests in `scripts/test_lint_docs.py`) reads a JSON rules file and fails on retired terms and patterns, mentions of moved paths, dead relative links, naming rule violations and missing or misplaced generated banners; an optional size threshold and stale allow-list rows are reported. The rules file schema and an example are in [references/lint-docs.md](references/lint-docs.md); `assets/lint-rules.example.json` is a starting point.

`scripts/docs_impact.py` (same constraints, `--help`; tests in `scripts/test_docs_impact.py`) implements the docs-impact modes `commit-msg`, `range`, `session` and `check-map`; map schema, glob rules, hook and extension details are in [references/docs-impact.md](references/docs-impact.md).

## Report back
Files changed (owner, followers, generated), references swept (search terms used), lint and check commands with exit status, and anything the owner still has to decide.
