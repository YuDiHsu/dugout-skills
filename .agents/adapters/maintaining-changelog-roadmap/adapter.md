# Adapter: maintaining-changelog-roadmap (this repository)

## Paths
- Changelog: `CHANGELOG.md`; roadmap: `ROADMAP.md`.
- Link-reference base URL: `https://github.com/YuDiHsu/package-skills`; no tag exists yet, so `[Unreleased]` points at `https://github.com/YuDiHsu/package-skills/commits/main`.

## Language and formats
- Entry language: English. Group prefixes: none; an entry starts with the skill or script it changes (`install:`, `validate:` or the skill name) when one applies.
- Roadmap sections: Now, Next, Later, then the owner-decision section named `Owner decisions`.
- Roadmap item fields in order: `Status`, `Goal`, `Deliverables`, `Done when`, `Depends on`, `Docs`; status words: `In progress`, `Not started`, `Blocked`; the status field is `Status`; the docs field is `Docs`.

## Rules
- Public interface (what versioning is judged against): the skill folders and their front matter (`name`, `description`), the script command lines of `scripts/install.py` and of each skill's bundled scripts, the lock file format written by `install.py`, and the adapter keys each skill reads.
- Pre-1.0 rule: no release has been cut; until the owner approves a tag and 1.0.0, MINOR may break the interface.
- Numbers not copied here: skill counts and test counts (`scripts/validate.py` prints the count).
- Terms the lint bans: none.

## Checks
In order: `python design/maintaining-changelog-roadmap/scripts/check_changelog.py --owner-section "Owner decisions"`, then `python scripts/run_checks.py` before a pull request (the changelog lint is one of its steps).

## See also
- `AGENTS.md` (validation and merge rules), `.agents/docs-impact.json` (a changed skill or script needs a changelog entry).
