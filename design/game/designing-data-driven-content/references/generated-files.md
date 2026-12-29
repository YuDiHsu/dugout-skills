# Generated catalogues, tables and reports

## What gets generated
- Catalogues: human-readable lists of content derived from data (every item with its text and resolved numbers).
- Tables: machine formats derived from formulas (index-based lookups, CSV).
- Reports: engine or simulator output (balance results).
- Blocks inside hand-written documents: avoid; prefer a separate generated file and a link. When unavoidable, mark the block with start and end markers and a banner, and let a test compare it with the generator's output.

## Rules
- Generated files live in the generated folder, or inside the data tree if they are runtime assets (say so in the adapter).
- First lines: banner naming the command, a one-line description, the data hash they were built from.
- Never edit by hand; fix the source and regenerate.
- A freshness check fails when the hash is not the current one.
- Generation is deterministic: same inputs, same bytes, line endings fixed. Otherwise diffs are noise.
- When the generator needs the engine (reference setups, bosses), it lives with the engine; the adapter names the command.

## Workflow after a data change
- Run generators in the adapter's order (tables before catalogues that read them).
- Commit sources and generated files together.

## Retiring content descriptions
Content listings that used to be hand-written documents are candidates for retirement: once the content is complete as data, the generated catalogue replaces the document and the document is deleted (history stays in version control).

## Stale or conflicting output
- Hash mismatch: regenerate.
- Generated output differs from what a document quotes: the document is a mirror; update it from the generated file or replace the quote with a link.
- Generator output looks wrong: the bug is in the source or the generator, never in the output file.
