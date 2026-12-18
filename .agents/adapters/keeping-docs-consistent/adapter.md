# Adapter: keeping-docs-consistent (this repository)

## Paths
- Lint rules file: `.agents/adapters/keeping-docs-consistent/lint-rules.json`. It scans the root documents only (`README.md`, `INSTALL.md`, `AGENTS.md`, `PRINCIPLES.md`, `ROADMAP.md`) for dead relative links. Skill folders are not scanned: the skills' `references/PRINCIPLES.md` links point at a file the installer creates, so they are dead links in the source tree by design; `scripts/validate.py` checks skill content. `CHANGELOG.md` is not scanned because its entries quote link syntax as examples.
- Authority order, highest first: `PRINCIPLES.md`, `AGENTS.md`, the skills' `SKILL.md`, `INSTALL.md` and `README.md` (derived listings), `CHANGELOG.md` and `ROADMAP.md`.
- Generated files and folders: none in the source tree (the installer writes `references/PRINCIPLES.md` and the lock file into the installed copies).
- Docs-impact map: `.agents/docs-impact.json`; gate: the `docs-impact` commit-msg hook in `.pre-commit-config.yaml`; reminder extension: not installed.

## Commands
- Lint: `python design/keeping-docs-consistent/scripts/lint_docs.py --rules .agents/adapters/keeping-docs-consistent/lint-rules.json`.
- Map check: `python design/keeping-docs-consistent/scripts/docs_impact.py --map .agents/docs-impact.json check-map`.
- Checks that guard mirrors: `python scripts/run_checks.py`.

## Routing table
| Topic | Owner | Must follow | Check |
| :--- | :--- | :--- | :--- |
| Skill list (new, renamed or removed skill) | the skill folder | the group tables in `INSTALL.md`, both lists in `README.md`, `CHANGELOG.md` | `python scripts/validate.py` |
| Commands that mirror CI | `scripts/run_checks.py` | the validation section of `AGENTS.md`, `.github/workflows/ci.yml`, `.pre-commit-config.yaml` | `python scripts/run_checks.py` |
| Changed skill or script behaviour | `SKILL.md` or the script | `CHANGELOG.md` `[Unreleased]` | `docs_impact.py` (rule `changelog`) |

## Rules
- Mirrors allowed: the group tables in `INSTALL.md` and the lists in `README.md` mirror the skill folders; a new skill updates all three in one commit.
- Documents that must never contain history narration: `README.md`, `INSTALL.md`, `AGENTS.md`, every `SKILL.md`; history goes to `CHANGELOG.md`.
- Retired terms: none recorded yet; add them to the lint rules file with a reason when a term is retired.

## See also
- `.agents/adapters/writing-skills/adapter.md`.
