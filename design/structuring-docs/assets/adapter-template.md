# Adapter: structuring-docs

Copy to `.agents/adapters/structuring-docs/adapter.md` in the project and fill every line. Keep it under 60 lines; a long section map goes into a companion file in the same folder.

## Paths
- Docs root(s): `<paths>`. Folder-to-type table: `<document>`.
- Section map (old section or file to new file): `<path>`.
- Generated folder: `<path>`; banner text: `<text>`; regenerate with `<commands>`.
- Existing nested instruction files: `<paths>`; chain size budget: `<bytes>`.

## Rules
- Naming: `<case, separators, numeric prefix scheme, banned patterns>`.
- `doc_split_threshold` (optional): `<line count that prompts a split decision; omit if the project has none>`. Files are split by who reads and changes them together; documented exceptions: `<files and why>`.
- Stable addresses: `<chapters and sections, record ids, registry ids, entity ids>`; how retirement is written: `<convention>`.
- Names of document sets (what the team calls each folder): `<mapping>`.
- A new nested AGENTS.md needs: `<who agrees>`.

## Checks
- Lint: `<command>`; tests that find text by anchor (run after any move): `<commands>`; project checks: `<commands>`.

## See also
- Delivery of the docs to another repository, if any: `<runbook path>`.

## README and CONTRIBUTING (optional)
- Language of README and CONTRIBUTING: `<language>`.
- Contacts shown in the README: `<owner or team, channel>`.
