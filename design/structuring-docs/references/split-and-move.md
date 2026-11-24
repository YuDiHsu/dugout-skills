# Splitting, moving and retiring documents

## Before
- Clean working tree; the project checks pass. A structural change must not hide a content change.
- List what references the file: links, anchor-based tests, scripts with path constants, roadmap rows, instruction files, skills, adapters. Search by file name, by title and by section numbers.
- Write the mapping first (old section or heading to new path). It becomes the section map.

## Move (one commit)
1. Move with the version-control move so history follows. Rename only; no edits in the same commit.
2. Fix links and path constants. Run the lint; a dead link is the signal of a missed reference.
3. Commit.

## Split (one commit)
1. Create the new files from the mapping. Keep headings and section numbers.
2. Verify nothing was lost: the line count of the old file equals the sum of the new files minus deliberate deletions plus any added file headers; for a stricter check, concatenate the new files in order and diff against the old file.
3. Delete the old file in the same commit; do not leave a stub that says "moved".
4. Update the section map and every reference that named the old file or section; references by section number need the new file in addition.
5. Run the lint, the tests that read documents, and the project checks.

## Retire
- A retired id or section number stays reserved: say "retired" where it was, or in the registry, never reuse it.
- Content moved to another type (a record, an explanation) leaves a link at its old home only if a reader would look there; otherwise delete.

## Add a folder
A new folder needs a type that is not yet in the table, or a reader that does not yet have a home. Add the folder to the type table, to the lint rules (naming, generated banner if relevant), and decide whether it needs a nested AGENTS.md (see `nested-agents-md.md`).

## After
- Report old to new paths in the change description.
- Changelog entry in the documents group.
- If delivery to another repository copies the tree, update that procedure's path list.
