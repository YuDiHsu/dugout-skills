---
name: structuring-docs
description: Decides where a document lives and how a documentation tree is organised, split, named, moved or retired, and when a folder deserves its own nested AGENTS.md. Use when a file mixes readers or change units and needs splitting, a new topic needs a home, folders or file names change, a generated folder is added, a tutorial, how-to, reference or explanation is being mixed in one file, someone proposes a new AGENTS.md, or a README or CONTRIBUTING.md needs its content organised.
---

# Structuring documentation

Structure follows what a reader needs: one type per file, one folder per type, stable addresses. Split by who reads and edits a file and when, not by chapter count.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.1, §1.4, §1.5, §1.6, §1.7, §2.2, §2.6, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/structuring-docs/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing docs); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The folder-to-type table and where it is documented.
- Naming rules (case, separators, numeric prefixes, banned patterns such as version numbers).
- The optional `doc_split_threshold` (a line count), if the project wants a size trigger at all; and which files are documented exceptions.
- The stable-address schemes in use: chapter and section numbers, record ids, registry or entity ids, and the section map from old to new locations.
- The generated folder and its banner.
- The existing nested instruction files and the size budget for the whole chain.
- The lint command and tests that find text by anchor.

## Types (Diataxis, adapted)
Four reader needs: tutorial (learning, doing), how-to (working, doing), reference (working, knowing), explanation (learning, knowing). Mixing them is the root of unreadable documents ([diataxis.fr](https://diataxis.fr/start-here)). Add the project types a design tree also needs: records (append-only), plans, logs, copy, generated output. One file has one type; if a section needs another type, move it. In agent projects a how-to is usually a skill, so the docs tree needs none. Mapping and examples: [references/folders-and-types.md](references/folders-and-types.md).

## Rules
- Folder decides the type; add front matter to a file only when a tool needs fields (for example decision records).
- Address stability: ids, chapter numbers and section numbers are references. Never renumber or reuse; retire visibly (leave the number, say it is retired).
- Size: split by who reads and changes things together, not by a fixed line count. When a split is needed, split along existing section boundaries and keep the section number in the new file name or heading. A threshold exists only if the adapter declares `doc_split_threshold`; then treat it as a prompt to consider a split, not a rule.
- Names: no version numbers in names or titles; versions live in the changelog and version control. Use the adapter's naming rules for new files.
- Generated files live only in the generated folder, with a fixed banner naming the command. Never mix generated and hand-written content in one file.
- Entry points: one short README per docs root that states the type table and the order of authority; no file index (agents list folders; indexes go stale).
- Do not add a folder for one file unless the type is new.
- README (reader: someone opening the repo) and CONTRIBUTING.md (reader: whoever changes the code) are short front doors: one line of prose plus a command block per step, details linked to docs/. Content split and skeletons: [references/readme-and-contributing.md](references/readme-and-contributing.md).

## Split or move
Detailed procedure and verification: [references/split-and-move.md](references/split-and-move.md).
1. Move the whole file first with the version-control move; commit.
2. Split along headings into the new files; the concatenation must equal the old file apart from deliberate deletions.
3. Update the section map (old section to new file) and sweep references: links, anchor-based tests, roadmap, instruction files.
4. Update the folder-to-type table only when a folder is added.
5. Run the lint and the project checks; report old to new paths.

## Folder-level AGENTS.md
Add one only when all hold: the rule depends on the path; an agent cannot infer it from the folder's files, tests or tool messages; no lint, test or hook can enforce it (if one can, enforce it there). Typical valid content: a generated folder (never hand-edit, which command regenerates), a precedence between sources, a rule no test can see. A folder index, an overview or a summary never qualifies.
- Evidence: a study of repository context files found that overviews and structure descriptions do not help agents find files, generated context files did not improve success and raised cost, and only non-standard conventions and requirements not stated elsewhere helped ([Gloaguen et al.](https://arxiv.org/html/2602.11988)).
- Keep each nested file to tens of lines; it adds to its parents, never repeats or contradicts them. The whole chain from root to folder stays under the smallest tool cap in use.
- Writing or trimming the file itself is the job of the `writing-agents-md` skill; this skill only decides whether a folder needs one. Do not generate instruction files here. Details: [references/nested-agents-md.md](references/nested-agents-md.md).

## Report back
Old to new paths, files created or retired, address changes (none expected), lint and check commands with exit status, and anything the owner must decide.
