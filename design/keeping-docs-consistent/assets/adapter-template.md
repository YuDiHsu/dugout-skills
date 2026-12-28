# Adapter: keeping-docs-consistent

Copy to `.agents/adapters/keeping-docs-consistent/adapter.md` in the project and fill every line. Keep it under 60 lines; a long routing table goes into a companion file in the same folder.

## Paths
- Lint rules file: `<path>` (see `assets/lint-rules.example.json` in the skill). Docs root(s) it scans: `<paths>`.
- Authority order, highest first: `<owner decisions, rule documents, data and code, derived documents, generated files>` with their paths.
- Generated files and folders: `<paths>`; regenerate with `<commands>`.
- Record folders the docs-impact map leaves out (`documents.records`): `<decisions, development records, handoffs, generated, archives, or none>`; when `docs_impact.py audit` is run: `<before a release, monthly, on request>`.
- Docs-impact map: `<path, e.g. .agents/docs-impact.json>`; gate: `<commit-msg hook entry, range check in pre-push or CI>`; reminder: `<.omp/extensions/docs-impact.ts installed or not; the Claude Code SessionStart and Stop hooks in .claude/settings.json or not; the Codex SessionStart and Stop hooks in .codex/hooks.json (trusted in /hooks) or not>`. Optional.

## Commands
- Lint: `<python <skill>/scripts/lint_docs.py --rules <rules file>>`.
- Folder of the vendored `docs_impact.py` and `lint_docs.py` (never edited by hand): `<folder given as --vendor-dest keeping-docs-consistent=<folder>, or none>`.
- Checks that guard mirrors: `<test or generator commands>`.

## Routing table
| Topic | Owner | Must follow | Check |
| :--- | :--- | :--- | :--- |
| `<topic>` | `<document>` | `<files>` | `<command>` |

## Rules
- Mirrors allowed and what holds each equal: `<list>`.
- Documents or folders that must never contain history narration: `<list>`.
- Where a retired term may still appear (allow-list policy): `<policy>`.

## See also
- `<nested AGENTS.md of the docs folders>`.
