---
name: writing-agents-md
description: "Writes, rewrites or reviews a project's AGENTS.md and nested instruction files by hand: what to include, what to cut, wording, structure, completion evidence and how to check the file works. Use when creating or changing an AGENTS.md, when an instruction file grows or contradicts itself, or when deciding what belongs in the instruction file versus a skill, a hook or a document."
---

# Writing an AGENTS.md

An instruction file is loaded into every task, so each line costs context every time. It guides the agent; tools enforce.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.1, §2.2, §2.3, §2.4, §2.5, §2.6, §2.7, §3.1, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-agents-md/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the repository (manifests, scripts, hooks, docs); if it is still unknown, ask the user once. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The tools that read the file and the smallest combined size cap among them.
- The owner of the file and whose agreement a new nested file needs.
- The project's check commands and hooks, so the file names them instead of restating them.

## Include only what the agent cannot find
- Keep: environment traps, exact commands, boundaries on shared or external systems, decisions not visible in code (as pointers to decision records), git and commit rules.
- Cut: overviews, folder indexes, file lists, values that live in config files (URLs, ports, versions: point to the file), status logs and test results (they go stale), anything stated elsewhere. Point to the owning file instead.
- Procedures go into skills; AGENTS.md names the skill and when to use it.
- A rule that a lint, test or hook can enforce gets that check; the file keeps one line with the reason.
- Connected code-index or library-docs tools: one line each on when to use them; for tools that send queries to an outside service, say to send only library names and generic questions, never project data or secrets.
- Rules for the human or an orchestrating bot (launch flags, credential handling by the human) do not belong in the coding agent's file.
- Size: aim well under 200 lines; tens of lines is typical. When the project grows, add nested files per subproject instead of growing the root.

## Shape
1. Environment and standard commands, with the mandatory checks in order.
2. Red lines: hard boundaries, an "ask before" list and an explicit "without asking" list.
3. High-risk blind spots: one line per decision record an agent must read before touching an area.
4. Definition of done: evidence (commands, exit status, key lines, diff stat, what was not verified and why), changelog and decision-record duties. Template: `assets/completion-evidence.md`.
5. Git: commit format, push and history rules.
6. Skills: one line per skill with its adapter.

## Wording
- Concrete and exact commands (`<runner> scripts/x.py`, not "use the right interpreter"); a tool named in the file gets used. Give the reason when it is not obvious.
- Calm wording: no ALL-CAPS, CRITICAL or MUST, no "be concise" filler. Scope every prohibition: "do not" only for hard boundaries, "ask the user before" for decisions the owner keeps, and an explicit "without asking" list so caution does not pile up.
- Describe the conventions and behaviour existing callers rely on. Refer to the person as "the user" unless they want a name.
- Write in English unless the user says otherwise; keep quoted examples (such as commit summaries) in the project's language.
- One file readable by several agents: AGENTS.md at the root is the single hand-written source; a tool-specific file only imports it (PRINCIPLES §2.5).

## Nested files
Only for rules that depend on the path, cannot be inferred, cannot be enforced by a tool, and are short and stable. A nested file adds to its parent and never repeats or contradicts it. Cross-cutting hard rules also get one line in the root file.

## Before replacing a file
1. Keep the old file outside the tracked tree (or in the project's archive) and say it is superseded.
2. List what was removed and why, and every conflict between the old file, the code and other docs.
3. Ask the owner about each conflict; do not settle architecture or specification questions yourself.

## Check that it works
- Confirm the tool loaded the file and ask the agent to restate the rules.
- Give it a small real task and check the diff against the rules.
- Measure the whole loaded chain against the size cap.

## Report back
Lines added and removed with reasons, conflicts raised, chain size, and how the file was tested.
