---
name: writing-session-handoffs
description: "Writes a short handoff file that lets a new agent session, or another agent, continue work that is still in flight: what is running or half-applied, the next steps in order with stop conditions, which files another agent owns, and what was not verified. Durable facts (decisions, todo items, finished work, limits, rules) are first moved to the documents that own them, never copied into the handoff. Use when the user restarts or opens a new session, says handoff or 交接, hands work to another agent, ends the day with jobs or rollouts still running, or the context has been compacted many times or the model or tool is switched. Not for every session end: when everything is committed, nothing is running and the durable documents are current, write no file and say so in the reply."
---

# Writing a session handoff

A handoff is the one short file a new session reads to continue work that is still moving. It holds only state that has no other home: what is running, what is paused, what comes next, who owns what. Everything durable lives in the document that owns it, so the handoff cannot go stale by copying it.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §1.3, §2.1, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-session-handoffs/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (existing handoff files, the roadmap, the changelog); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Handoff folder and file name pattern, and whether the folder is tracked by git.
- Owning documents for owner decisions, todo items, finished work, limits and unverified items, and standing rules.
- The checks a new session runs first (commands, literal).
- Time zone for every time written.

## When to write one
- Write: the user restarts the session (context compacted many times, model or tool switch), ends a working day with work still running, or hands work to another agent.
- Do not write: everything is committed, nothing is running or waiting, and the durable documents are current. Say so in the reply instead; an empty handoff is noise and a stale one misleads.
- This is not the harness's own compaction or handoff command (for example omp `/handoff`, Claude Code compaction). Those summarise the conversation for the same session. The project file is read by a new session or another agent and must stand alone, without the conversation.

## Steps
1. Collect the live state: `git status` and recent log, running jobs and schedulers, open pull requests, partial rollouts, paused items, what other agents are editing. Success: a list of things that are running, paused, half-applied or waiting.
2. Move durable facts to their owners first, using the adapter's list:
   - owner decisions: decision records or the roadmap's owner-decision section (recording-decisions skill);
   - todo items: the roadmap (maintaining-changelog-roadmap skill);
   - finished work: the changelog;
   - limits and unverified items with follow-ups: engineering records (writing-engineering-records skill);
   - standing operating rules: AGENTS.md or a skill (writing-agents-md, writing-skills skills).
   Success: every such fact in the old handoff or the conversation is found in its owner; the handoff will only point to it.
3. Read the previous handoff of the same scope, if one exists. Carry over every item still valid (check it against the live state); drop what is finished, because the changelog has it.
4. Write the new file from `assets/handoff-template.md`, 60 to 100 lines, at the adapter's path and name. Name it after the scope of work, never after an agent or a terminal: their names and number change. Sections: 0 read first; 1 in flight; 2 next steps; 3 ownership; 4 not verified. The title line says the scope and which file it replaces.
5. Delete the previous handoff of this scope so exactly one current file per scope exists; leave the files of other scopes alone. If the folder is tracked, delete it in the same commit; if untracked, delete the file.
6. Check as a new agent would, with no conversation: every path exists; every commit or ID cited exists; every command is literal and runnable from the stated folder; every time has a time zone; nothing durable lives only in the handoff. Fix and repeat until clean.

## Rules
- Point, never copy: a link or a path to the owning document, not its content (§1.2). A copied fact goes stale.
- Current state only (§1.3): no log of what was done today; that is the changelog and git.
- One current handoff per scope of work. Two files for one scope mean the next agent must guess which is true.
- No handoff does not mean no work: it holds only what is half-finished. The session-start lines of AGENTS.md name the documents that list open work, and say to ask the user when several handoffs exist and none was named.
- Times carry a time zone; commands are literal, with the folder they run from; no "the usual command".
- Never put secrets, tokens or credentials in the file, even in an untracked folder.
- Do not state a thing as running or done unless you just checked it with the command written beside it.

## Report back
The handoff path (or the statement that none was needed and why), what moved to which owning document, which previous handoff was deleted, what is in flight, and the result of the new-agent check in step 6.
