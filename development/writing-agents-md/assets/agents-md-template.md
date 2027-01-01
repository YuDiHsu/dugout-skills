# AGENTS.md (template)

The full shape, not a first version: a new project takes sections 1, 2, 5 and 6 and adds the rest when there is evidence for it (SKILL.md, Growing the file). Replace every `< >`, delete each line the project does not need, and fill it from the repository: run each command and open each path before you name it. Lines marked "if" stay only when the condition holds; remove the condition.

````markdown
# <Project>: agent instructions

Setup for people: README.md. Settings and variable names: <example settings file>.

## 1. Environment and standard commands
- <OS and shell, and the trap that looks right and fails>.
- <Language> through <package manager> only: `<run command>`; add packages with `<add command>`.
- Checks: `<entry command>` runs all of them; <what a commit runs>, <what a push runs>, <where the whole suite runs>.
- <What the checks need from outside, such as a VPN>; if all checks fail at once, report that instead of debugging.
- Continuing earlier work, or asked what is open (if the project writes handoffs; a new, self-contained request needs none of this):
  1. List `<handoff folder>`; the first line of each file names its scope of work. Read the one the user names, or the only one if its scope fits the request. With several and none named, ask; do not continue the work of another scope.
  2. A handoff holds only half-finished work. With or without one, open work is in `<roadmap>`, `<open items or records>` and the unreleased part of `<changelog>`.
  3. Before changing anything, say which scope you take and the next step.
- Code lookup: <tool>. Library docs: <tool>; send only library names and generic questions, never project data or secrets.

## 2. Red lines
<!-- hard-rules:start -->
- Write only to this project's resources: <list>. Everything else belongs to others: <list>. Being able to do something is not permission.
- Secrets: read `<secrets file>` only from code; never print, log or edit it. No secrets and no workstation paths in tracked files.
- <Licence or data limits of the project>.
- Subagents edit only the files their task assigns and leave commits to the lead (if subagents are used).
<!-- hard-rules:end -->
- Ask the user before: <deleting data>, <acting on objects this project did not create>, <rotating credentials>, force-pushing or rewriting pushed history, bypassing a check, deleting or weakening a failing test, <lowering security or data correctness>.
- Without asking: <reads, checks, code, tests, docs, changes to this project's own test resources>.
- <The one-line deferral rule from the skill's references/agent-rules.md>.

## 3. High-risk blind spots
Decisions the code does not show. Read the named record before changing the area.
- <Area>: <the decision in one line>; <record>.

## 4. Definition of done: prove it empirically
- Prove it empirically: before you call something done, run the changed behaviour and see its real result. Reproduce a fault before you fix it and show that the check fails without the fix and passes with it; measure a speed-up before and after. What you only read or reasoned is a hypothesis: say so. A typo needs no proof; when a proof is not possible or too costly, say what would prove it.
- <The report lines of the skill's assets/completion-evidence.md, adjusted>.
- For a change that is deployed or that users notice: its effect on users and operators, how it rolls out and how it is undone.
- In the same commit: an entry in `<changelog>`; finished items leave `<roadmap>`; a changed boundary or technology choice gets a decision record in `<folder>`.
- Work still in flight at the end: write a handoff with the `writing-session-handoffs` skill (if pinned).
- Scratch files go only to `<ignored folder>` and are deleted when the task ends.

## 5. Git
- Conventional Commits, for example `<example in the project's language>`.
- Push without asking: <what>. Ask first: <what>.
- The worktree is shared (if several agents use one checkout): leave changes you did not make alone and commit only your own lines.

## 6. Skills
One line per skill: its project-specific trigger and its adapter.
- `<skill>`: <when to use it here>. Adapter: `<path>`.
````
