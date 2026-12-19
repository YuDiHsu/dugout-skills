# Adapter: writing-skills (this repository)

## Facts
- Skill repository path and remote: this repository, `https://github.com/YuDiHsu/package-skills.git`.
- Category folders and where a new skill goes: `design/` (general design work), `design/game/` (game design), `development/` (software development); any visible top-level folder except `scripts/` is a category.
- Body-length limit and forbidden-token list: 150 lines; local `scripts/denylist.txt` (template `scripts/denylist.example.txt`).

## Commands
- Validator: `python scripts/validate.py`.
- Task evals (by hand, before a release, never in CI): `python scripts/run_task_evals.py` (`--self-test` needs no model); see CONTRIBUTING.md, Releasing.
- Test installs into temporary folders: `python scripts/install.py user --dry-run --target <temp>`, `python scripts/install.py project <temp project> --dry-run --allow-uncommitted --scaffold-adapters`.

## On adding a skill
- Files to update in the same commit: the group table in `INSTALL.md`, both lists in `README.md`, `CHANGELOG.md` `[Unreleased]`.
