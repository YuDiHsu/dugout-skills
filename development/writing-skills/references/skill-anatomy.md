# Skill anatomy

## Loading
- Always loaded: front-matter `name` and `description` of every installed skill.
- On activation: the SKILL.md body.
- On demand: files the body points to (`references/`, `assets/`, `scripts/`). A reference that is never pointed to is never read.

## Description that triggers well
- Lead with the action and the object ("Writes and maintains a changelog and roadmap…").
- Then "Use when" with situations, not abilities: the request a user types, the file being touched, the failure being seen.
- Include the words users actually say, in the language they use for work.
- Avoid claims about quality ("expert", "best practice") and project names.
- Too broad: fires on unrelated work and crowds the context. Too narrow: never fires. Test both with plain requests.

## Body
- Imperative, concrete steps; give the reason when it is not obvious.
- One procedure per skill. If two procedures share little, make two skills.
- No project facts: each becomes an adapter field. A placeholder in the body (`<check command>`) is a sign the fact belongs in the adapter.
- Cite principle sections instead of restating them.
- Scope prohibitions: "do not" for hard boundaries, "ask the user before" for decisions the owner keeps.

## Adapter template
- One line per fact, grouped (Facts, Commands, Paths), each with a `<placeholder>`.
- Only what the skill reads. A field no step uses is removed.
- Projects fill it once; the skill says what to do when a field is empty (discover it, then ask once).

## Scripts
- Python standard library, a module docstring that doubles as `--help`, explicit `encoding="utf-8"` on every text read, write and subprocess pipe, forward slashes in paths written to files.
- Exit codes documented: 0 success, 1 a finding, 2 usage or precondition error.
- Values a project would change are flags, not edits.

## Review checklist
- Name equals folder, unique after flattening.
- Description: what plus when, under the limit, no project tokens.
- Project adapter paragraph present and standard; adapter template complete.
- Steps have success checks; report-back section present.
- References resolve and are pointed to from the body.
- Validator and test installs pass; dry run activated the skill from a plain request.
