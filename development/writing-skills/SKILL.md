---
name: writing-skills
description: "Writes, generalises, reviews or revises a portable agent skill (a reusable workflow packaged for any agent): deciding whether a procedure deserves a skill, naming it, writing a description that triggers correctly, the SKILL.md shape with a project adapter, references, assets and scripts, and validating and test-installing it. Use when creating a new skill, turning a project-specific skill into a generic one, when a skill triggers wrongly or is skipped, or when reviewing a skill before it is committed."
---

# Writing a skill

A skill is what an agent needs for a task and would not reliably get right by itself, loaded on demand. Its name and description are always in context; the body is read only when the skill activates, and references only when the body points to them. Write for that progressive loading.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.7, §3.1, §3.2, §3.3, §3.4, §3.5, §3.6, §3.7, §4.1, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-skills/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the skill repository (its AGENTS.md, validator, installer, existing skills); if it is still unknown, ask the user once. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The skill repository and its category folders, and where a new skill goes.
- The validator command, the forbidden-token list, the body-length limit.
- The test-install commands (user-level and project, both into temporary folders).
- Files to update when a skill is added (install and readme tables, changelog).

## Decide first
- Generic or for one project? Write it generic by default: the guidance is the same everywhere and the project's own facts go in the adapter. Write a project-only skill, kept in that project, when nothing useful is left once its names, systems and commands are taken out.
- A skill holds, for a task that recurs, what a capable model tends to miss and the form the result must have. Try the task without a skill first: what already comes out right does not go in. A single rule goes in AGENTS.md; a rule with no exceptions goes in a lint, test or hook; reference facts go in project documents.
- Check that no existing skill already covers it; extend that one instead of adding an overlapping skill.
- Turning a project skill into a generic one: every project name, path, command, number, threshold and language moves into the adapter template as a field; the checks, limits and chosen forms stay.

## Write it
1. Folder and `name`: a gerund phrase in lowercase hyphens (`writing-skills`), unique across the repository because installs flatten folders.
2. `description` (as short as the trigger evaluation allows, at most 1024 characters): what the skill does, main use first, then "Use when" with the concrete situations and words a user would say; not how it works inside. It is the only text the agent sees before activating, so missing triggers mean the skill is skipped and vague ones mean it fires on the wrong task.
3. Body, in this order (template: `assets/skill-template.md`, details: [references/skill-anatomy.md](references/skill-anatomy.md)):
   - One or two lines of purpose and the principle sections it relies on.
   - `## Project adapter`: the standard first paragraph (read the adapter and each AGENTS.md down to the folders to change that is not in context yet), then "Needs from the adapter".
   - The results the agent must reach, each with how to tell it is reached. Number them only when the order matters. Give the way to a result only for an exact command, a chosen form, or a mistake agents have made.
   - What is easy to miss, and the rules that bound the task, with scope and reason.
   - `## Report back`: the evidence the agent returns.
4. Move long tables, examples and edge cases to `references/` (one level deep), templates to `assets/`, tools to `scripts/`. Keep the body well under the repository's limit.
5. Ship `assets/adapter-template.md` listing every project fact the skill needs, with `<placeholder>` values.
6. Scripts only when they are portable: standard library, `--help`, explicit UTF-8, clear exit codes, named in the body.

## Check it
1. Run the validator; fix every finding in the skill, not in the validator.
2. Test-install into temporary folders (user level and a project); never into the real user folder.
3. Write `evals/triggers.json` (5-8 requests that must find the skill, 3-5 near-misses that belong to a sibling; format in [references/skill-anatomy.md](references/skill-anatomy.md)) and run the repository's trigger check if it has one. Change the description only for a real gap.
4. Dry-run the skill on a small real task in a scratch project: activate it from a plain request and check it found the adapter, reached the results and reported back as written. Adjust the description if it did not activate. For a skill whose result a program can check, add 3-5 task evals (format in [references/skill-anatomy.md](references/skill-anatomy.md), Task evals) and compare a run with the skill against one without it; guidance for what both runs get right is a candidate for deletion.
5. Add the skill to the repository's tables and changelog in the same commit.

## Revise it
- Change the skill upstream, never a pinned copy in a project; projects re-pin.
- A new adapter field is a breaking change for projects using the skill: say so in the changelog entry.
- For every line ask what goes wrong without it. Delete a line with no answer, and ask again after a model change.

## Report back
The skill path, its description, the adapter fields, validator and test-install exit status, the trigger-eval result, the dry-run result, and what was not tested.
