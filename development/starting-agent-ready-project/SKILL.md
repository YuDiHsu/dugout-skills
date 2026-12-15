---
name: starting-agent-ready-project
description: "Starts a new project, or audits an existing one, so coding agents can work in it safely from the first session: explores the repository read-only, asks the owner one short questionnaire with a recommended default for every question, shows a proposal that classifies each rule (tool, skill, path rule, hard rule, AGENTS.md or nothing), and only after approval applies the other skills in order (environment and one task entry command, hooks, AGENTS.md with hard rules, command review, then the documents and records). Use when starting a new repository or project, onboarding agents to an existing one, when the user says bootstrap, scaffold, init, set this project up for agents, or agent-ready, or asks what is missing from a repository's agent setup."
---

# Starting an agent-ready project

One guided start: read the repository, ask the owner a few questions with defaults, propose, and only then write. The skill holds the order and the questions; every file is produced by the skill that owns it, so nothing is restated here.

Shape borrowed from Claude Code's interactive `/init` (`CLAUDE_CODE_NEW_INIT=1`): choose the artifacts, explore with a subagent, ask follow-up questions only for gaps, present a reviewable proposal before writing any file (<https://code.claude.com/docs/en/memory>, "Set up a project CLAUDE.md").

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §2.1, §2.3, §2.5, §2.6, §2.7, §3.1, §3.2, §4.4, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/starting-agent-ready-project/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. A new project has neither: that is the normal case, so discover what you can from the repository, use the defaults in [references/questionnaire.md](references/questionnaire.md), and never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The harness's form tool and its syntax (default: omp `ask`), or that there is none.
- Questionnaire defaults the organisation sets for every project (owner, commit language, harnesses, time budget).
- The preferred task entry command and file (`just check`, `make check`, a script).
- How the skills this plan applies are installed and pinned, and where the proposal is shown.

## Modes
- New project, or one with no agent setup: steps 1-6.
- Existing project: steps 1 and 3 only, then the audit in [references/audit-mode.md](references/audit-mode.md). It writes nothing; the owner picks which gaps to close, and each one is closed by its owning skill.

## Steps
1. Explore, read-only. In the main session or a read-only explore subagent, list with the file each fact came from: languages and versions, package manager and lock file, existing commands (task file, manifest scripts), CI, hooks (`.pre-commit-config.yaml`, `core.hooksPath`), deployment targets, existing AGENTS.md, other harness files, README, CONTRIBUTING, the skills lock, `.omp/`, remotes and worktrees, the style of the last 20 commit subjects, `git config user.name`. Name environment files, never read their values. Success: a facts list with `unknown` marked; every fact the repository shows is used as a question default or skips its question.
2. Ask once. Put the questions of [references/questionnaire.md](references/questionnaire.md) (6-7, at most 8) into one call of the harness's form tool: each question has the recommended answer preselected (the discovered fact wins over the generic default), a free-text answer, and the option "Not decided yet". Without a form tool, print the numbered list with the default per line and take "defaults" as an answer. Success: every question has an answer or "not decided". Never ask what step 1 could read, and do not ask a second round unless an answer contradicts the facts.
3. Propose. Fill [assets/proposal-template.md](assets/proposal-template.md): every rule the project will carry, classified with the `where-a-rule-goes` reference of the writing-agents-md skill (tool, skill, path-scoped rule, hard rule for RULES.md, AGENTS.md, or nothing) with a one-line reason; the files and hooks to be created; the skills to pin; open items separately. Show it where the adapter says (default: in the reply, not committed). Write nothing until the owner approves. A change request edits the proposal, not the files.
4. Apply, one skill at a time, in the order of [references/apply-order.md](references/apply-order.md): `setting-up-project-env`, `guarding-repository`, `writing-agents-md`, `reviewing-dangerous-commands`, `keeping-docs-consistent`, `maintaining-changelog-roadmap`, `structuring-docs`, `recording-decisions`. Activate each skill and follow it with the approved answers; do not copy its steps here. A skill the plan does not need is skipped and named in the report. Checkpoint after each skill passes its own check (a commit when the owner allows commits), so a failed step is one revert.
5. Handle "Not decided yet" as the proposal said, per question: a default that only sets a tool option is applied and listed in the roadmap's owner-decisions section; a default that guards something irreversible is written in AGENTS.md as an "ask the user before" line marked "provisional" with a pointer to the roadmap item (a hard-rule marker only once the owner confirmed it); a question nothing depends on writes nothing. Every undecided answer gets a roadmap owner-decision line naming the default in use (`maintaining-changelog-roadmap`); a tooling or process answer gets no decision record (`recording-decisions` scope).
6. Verify, with evidence ([references/apply-order.md](references/apply-order.md), "Verify"): the task entry command exits 0; each hook rejects one crafted bad input and accepts a good one; the generated hard-rules file is current; the size check passes; a new session lists the pinned skills and states the hard rules from the always-loaded file.

## Rules
- Read-only until the proposal is approved. Exploration and the audit never write, install or change a hook.
- Proposed values stay proposals until the owner confirms them (PRINCIPLES §4.4). A default used for "Not decided yet" is marked provisional wherever it is written.
- Do not guess a rule the owner keeps: owner, boundaries to others' resources and irreversible actions come from the answers, never from the model's idea of a good practice.
- The skills repository is the only source of the procedures; pin skills as it describes (PRINCIPLES §3.4). Do not copy a skill's text into the project's AGENTS.md; list the skill with its adapter path (§3.1).
- Start small: AGENTS.md begins with the entry command, the red lines and the skills list. It grows later by the rules in `writing-agents-md` ("Growing the file"), not now.
- Windows workstation: read `working-on-windows` before writing scripts or hooks.

## Report back
Mode, the facts list (and what stayed unknown), the questionnaire answers with the "not decided" ones and the default in use, the approved proposal, per skill: files changed, check run and exit status, the crafted-input results, open items now in the roadmap, and what was not verified.
