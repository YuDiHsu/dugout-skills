# Handoff <YYYY-MM-DD>, for a new session or another agent (replaces <previous handoff file, or "none">)

Written <YYYY-MM-DD HH:MM> <time zone>. This file stands alone; it is not a conversation summary. Facts that have an owning document are linked, not repeated.

## 0. Read first
1. `<AGENTS.md or other instruction file>`: <the sections that matter for this work>.
2. `<roadmap path>`: the todo list and the open owner decisions.
3. `<records or changelog path>`: <what to look at, if relevant>.
4. Start-of-session checks, run from `<folder>`:
   - `<command>`: expect `<result>`.
   - `<command>`: expect `<result>`.
5. `git status --short` and `git log --oneline -5`: <what a clean or expected state looks like>.

## 1. In flight
Each item: what it is, how to see its state, when to resume, how to undo.

### <name of job, scheduler, pull request or rollout>
- State now (<time> <time zone>): <running | paused on purpose | half-applied | waiting for X>.
- Show state: `<exact command>`.
- Resume when: <condition>. Resume with: `<exact command>`.
- Undo when: <condition>. Undo with: `<exact command>`.
- Do not: <what must not be done meanwhile, and why>.

### <next item>
- State now: ...
- Show state: `<exact command>`.
- Resume when: ...
- Undo: ...

## 2. Next steps, in order
1. <action>. Command: `<exact command>`. Stop and report if: <stop condition>.
2. <action>. Command: `<exact command>`. Stop and report if: <stop condition>.
3. <action>. Stop and report if: <stop condition>.

The rest of the todo list is in `<roadmap path>`.

## 3. Ownership: do not touch
- `<path or system>`: <agent or person working on it now>, until <condition>. Do not edit, stage or commit it.
- `<path or system>`: ...

## 4. Not verified
- <what was not checked>: <why not>. Follow-up recorded in `<owning record or roadmap item>`.
- <what was not checked>: <why not>.

## Where the durable facts are
- Owner decisions: `<path>`. Todo: `<path>`. Finished work: `<changelog path>`. Limits and unverified items: `<records path>`. Standing rules: `<AGENTS.md or skill>`.
