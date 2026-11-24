# AGENTS.md

This repository holds portable agent skills for design work: `design/<skill>/` (general) and `design/game/<skill>/` (game design). `design/PRINCIPLES.md` states the shared principles every skill cites. Installing them: [INSTALL.md](INSTALL.md). Folder listings are not repeated here; list `design/`.

## Authoring rules
- Skills are generic. No project names, paths, commands, numbers or languages hard-coded. Project facts come from the using project's AGENTS.md and its adapter `.agents/adapters/<skill>/adapter.md`; each skill lists what the adapter must declare ("Needs from the adapter") and ships `assets/adapter-template.md`. The forbidden project tokens are in `scripts/denylist.txt`.
- `name` in SKILL.md front matter equals the folder name (lowercase, hyphens, at most 64 characters); folder names are unique across `design/` and `design/game/` because installs flatten them.
- `description` is at most 1024 characters, says what the skill does and when to activate it, and is quoted or free of `: ` (strict YAML).
- SKILL.md body at most 150 lines; details go to `references/` (one level deep), tools to `scripts/`, templates to `assets/`.
- Each SKILL.md links `references/PRINCIPLES.md` and cites the sections it relies on (`§1.2`). That file does not exist in the source tree: the installer copies `design/PRINCIPLES.md` there. Do not duplicate it by hand and do not edit `design/PRINCIPLES.md` without the owner.
- Scripts: Python 3.9+, standard library only, `--help`, mentioned in the owning SKILL.md, actionable errors. Only portable scripts belong here; project-bound ones stay in the project.
- No fixed documentation size limit is stated in skill content; a size threshold is an optional project value in the adapter.
- Do not add a CLAUDE.md here; AGENTS.md is the single instruction file.

## Validate before committing
- `python scripts/validate.py` must exit 0 (front matter, name equals folder, description and body size, denylist, references and principles citations, scripts answer `--help`).
- `python scripts/install.py user --dry-run --target <temp folder>` and `python scripts/install.py project <temp project> --dry-run --allow-uncommitted` must exit 0. Never install into the real `~/.agents/skills` while testing; use a temporary `--target`.
- After changing INSTALL.md or `scripts/install.py`, run INSTALL.md's steps against a temporary folder.
- Adding a skill: create the folder, front matter, adapter template, principles citation; add it to the tables in INSTALL.md and README.md.

## Git
- Commit messages: short imperative subject. Do not push or tag without the user's say.
