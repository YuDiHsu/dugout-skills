# AGENTS.md

This repository holds portable agent skills, grouped in top-level category folders (`design/`, `design/game/`, `development/`). `PRINCIPLES.md` at the root states the principles every skill in every category cites. Installing: [INSTALL.md](INSTALL.md). Folder listings are not repeated here; list the category folders.

## Skills
- `writing-skills`: read `development/writing-skills/SKILL.md` before adding, generalising or revising any skill here. Adapter: `.agents/adapters/writing-skills/adapter.md`.

## Authoring rules
- Skills live at `<category>/<skill>/` or `<category>/<sub>/<skill>/` (e.g. `design/game/<skill>/`). Any visible top-level folder except `scripts/` is a category; the installer and validator discover them automatically. Folder names are unique across the repo because installs flatten them.
- Skills are generic. No project names, paths, commands, numbers or languages hard-coded. Project facts come from the using project's AGENTS.md and its adapter `.agents/adapters/<skill>/adapter.md`; each skill lists what the adapter must declare ("Needs from the adapter") and ships `assets/adapter-template.md`. Forbidden project tokens are a local, gitignored `scripts/denylist.txt` that each maintainer fills from `scripts/denylist.example.txt` with the names of their own projects (or pass `--deny TOKEN`); never commit project names here.
- `name` in SKILL.md front matter equals the folder name (lowercase, hyphens, at most 64 characters).
- `description` is at most 1024 characters, says what the skill does and when to activate it, and is quoted or free of `: ` (strict YAML).
- SKILL.md body at most 150 lines; details go to `references/` (one level deep), tools to `scripts/`, templates to `assets/`.
- Each SKILL.md links `references/PRINCIPLES.md` and cites the sections it relies on (`§1.2`). That file does not exist in the source tree: the installer copies the root `PRINCIPLES.md` there. Do not duplicate it by hand and do not edit `PRINCIPLES.md` without the owner.
- Scripts: Python 3.9+, standard library only, `--help`, mentioned in the owning SKILL.md, actionable errors. Only portable scripts belong here; project-bound ones stay in the project.
- No fixed documentation size limit is stated in skill content; a size threshold is an optional project value in the adapter.
- No hand-written CLAUDE.md or other harness file here; AGENTS.md is the single instruction source (PRINCIPLES §2.5).

## Validate before committing
- `python scripts/validate.py` must exit 0 (layout, front matter, name equals folder, description and body size, denylist, references and principles citations, scripts answer `--help`).
- `python scripts/install.py user --dry-run --target <temp folder>` and `python scripts/install.py project <temp project> --dry-run --allow-uncommitted` must exit 0. Never install into the real `~/.agents/skills` while testing; use a temporary `--target`.
- `python scripts/check_triggers.py` must exit 0: each skill's `evals/triggers.json` (5-8 requests that must find it, 3-5 near-misses from a sibling) is ranked lexically against all descriptions. It is a cheap offline proxy, not the harness's matching; fix a miss by adding the missing user word to the description, never by dropping the request. `--report` prints without failing. Add `evals/triggers.json` with every new skill and re-run after changing any description.
- After changing INSTALL.md or `scripts/install.py`, run INSTALL.md's steps against a temporary folder.
- `python scripts/test_check_triggers.py` and `python scripts/test_install.py` must pass after changing the scripts.
- A skill that ships tests (`scripts/test_*.py`) must pass them after any change to the skill: run each with `python <path>` (standard library `unittest`, exits 0 on success).
- Adding a skill: create the folder, front matter, adapter template, principles citation, `evals/triggers.json`; add it to the tables in INSTALL.md and README.md.

## Git
- Commit messages: Conventional Commits, English (`type(scope): imperative summary`, scope = the skill or `install`, `validate`), the same convention as pull request titles (`posting-issues-and-prs`).
- Push feature branches freely; open a pull request and merge your own once the skill's tests and `scripts/validate.py` pass (owner, 2026-12-15); delete the branch after the merge. Ask the user before a tag or a release. Several agents share the local clone: each one that commits works in its own worktree (`git worktree add ../<folder> -b <branch> origin/main`), never in the shared checkout.
