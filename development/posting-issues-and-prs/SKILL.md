---
name: posting-issues-and-prs
description: "Names and labels an issue, pull request or merge request on any git hosting platform so that titles and labels follow one convention: a Conventional Commits style title, a from:<team> label plus one kind:* label, a survey of the target repository's own conventions first, and new labels only when none fits. Use before every command or API call that opens, retitles or relabels an issue (including a bug report), pull request or merge request (for example gh pr create, glab mr create, a REST call), on any repository, including one opened as a step of another task such as publishing a skill or a contract change."
---

# Posting issues and PRs/MRs

Gives every issue and pull or merge request (PR/MR) a predictable title and label set, so readers can sort and route them without opening them. The rules do not depend on the hosting platform; the platform calls and each repository's values come from the adapter.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §3.2, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/posting-issues-and-prs/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository; if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Per hosting platform: how to list titles and labels, apply labels, create a label and change a title (API calls or the platform's CLI), and where the credentials come from.
- Per target repository: its platform and host, the summary language, your team's `from:` value, the `kind:*` labels in use, and any convention the repository already has.

## Steps
1. Survey the target repository through the platform: existing issue and PR/MR titles, existing labels at repository and organisation level, and its README, changelog, contribution guide and issue or PR templates. Success: you can state the convention the repository already follows. That convention wins over the defaults below.
2. Write the title as `type(scope): summary`. `type` is one of `feat`, `fix`, `docs`, `chore`, `refactor`, `test`, `ci`, `build`, `perf`. `scope` is the area changed, or your team's name for a to-do or question addressed to another team. The summary is in the repository's language (default English), at most 72 characters, without a trailing period or personal names. Success: the title parses as that form.
3. Write the body: what is asked, what the reader must answer, and for each item whether a notification suffices or a joint cutover must be scheduled. Link files by repository path; leave out secrets, personal names and hosts the reader does not need.
4. Label with exactly two labels: `from:<team>` (who raised it) and one `kind:*` (what it is). Common kinds: `kind:todo` (to-do or question for another team), `kind:contract` (schema, interface or contract change), `kind:bug`, `kind:docs`. If the repository has its own scheme, follow it instead.
5. Create a label only when no repository or organisation label fits: one at a time, extending the `from:` and `kind:` families, neutral colour, one-line English description.
6. Read the title and labels back through the platform. Success: they match what you set.
7. When touching an existing issue or PR/MR with a different title form or no labels, bring it to this form.

## Rules
- Credentials come from the project's environment and are used only inside code or the platform's CLI; never print them, log them or put them in a URL or git config.
- A comment on an existing thread needs no title or label change.
- Never create labels in bulk or rename labels the repository already uses; ask the owner first.

## Report back
URL, number, title and labels of each item posted or changed, every label created (name, colour, description), and anything not verified. Record any decision a reply contains with the project's decision-record process.
