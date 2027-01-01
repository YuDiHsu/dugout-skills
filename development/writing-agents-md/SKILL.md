---
name: writing-agents-md
description: "Writes, rewrites or reviews a project's AGENTS.md and nested instruction files by hand: what to include, what to cut, wording, structure, completion evidence and how to check the file works. Use when creating or changing an AGENTS.md, when an instruction file grows or contradicts itself, or when deciding what belongs in the instruction file versus a skill, a hook or a document."
---

# Writing an AGENTS.md

An instruction file is loaded into every task, so each line costs context every time. It guides the agent; tools enforce.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.6, §2.1, §2.2, §2.3, §2.4, §2.5, §2.6, §2.7, §3.1, §4.5, §4.6.

## Project adapter
First read the adapter (default `.agents/adapters/writing-agents-md/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (manifests, scripts, hooks, docs); if it is still unknown, ask the user once. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The tools that read the file and the smallest combined size cap among them.
- The owner of the file and whose agreement a new nested file needs.
- The project's check commands and hooks, so the file names them instead of restating them; the one task entry command (such as `just check`) that runs them.
- The size caps for `scripts/check_instructions_size.py`: lines per file (default 200; a smaller cap of a harness the project's lock records applies instead), and bytes or lines for the whole loaded chain.
- For omp: the path of the generated rules file (default `.omp/RULES.md`) and its size cap in bytes (default 4000), or that the project does not use omp subagents.
- For Claude Code: whether the project targets it, which asks for generated import-only `CLAUDE.md` files (default: not generated).

## Include only what the agent cannot find
- Keep: environment traps, exact commands, boundaries on shared or external systems, decisions not visible in code (as pointers to decision records), git and commit rules.
- Cut: overviews, folder indexes, file lists, anything stated elsewhere. Point to the owning file instead.
- Write nothing that changes without this file being edited; a line that is true today misleads later. Write the rule, or name the file or command that holds the current value:
  - names, IDs or number of agents: the scope of work (the rule holds for one agent and for five);
  - versions, URLs, ports: the settings file;
  - how long a run takes or how many tests it has: the command that shows it;
  - what an account can do now: "being able to do it is not permission", and the command that checks the rights;
  - progress, status, test results: the roadmap or the records;
  - "no such file means nothing to do": the other places where open work is listed.
- Where a rule goes (tool, skill, path-scoped rule, hard rule, AGENTS.md or nowhere): apply the ordered questions in [where-a-rule-goes](references/where-a-rule-goes.md); ask the owner only when you cannot tell whether a mistake is reversible.
- Procedures go into skills; AGENTS.md names the skill and when to use it.
- Generic agent-behaviour rules (an unanswered owner question is pending, never a refusal): take them from [agent-rules](references/agent-rules.md) as one line each.
- A rule that a lint, test or hook can enforce gets that check; the file keeps one line with the reason.
- Connected code-index or library-docs tools: one line each on when to use them; for tools that send queries to an outside service, say to send only library names and generic questions, never project data or secrets.
- Rules for the human or an orchestrating bot (launch flags, credential handling by the human) do not belong in the coding agent's file.
- Size: aim well under 200 lines; tens of lines is typical. When the project grows, add nested files per subproject instead of growing the root. A check holds the cap (Growing the file).

## Shape
Template with these sections: [assets/agents-md-template.md](assets/agents-md-template.md).
1. Environment traps and the one entry command that runs the mandatory checks (the task file defines their order; the file does not list them again) and when each layer runs: the fast checks before a commit, the tests the change needs before a push, the whole suite where CI or the stamp gate runs it; never the whole suite before every commit (`writing-selectable-tests`, The layers).
2. Red lines: hard boundaries, an "ask before" list and an explicit "without asking" list.
3. High-risk blind spots: one line per decision record an agent must read before touching an area.
4. Definition of done: proof by running the changed behaviour, not by reasoning (§4.6); evidence (commands, exit status, key lines, diff stat, what was not verified and why), changelog and decision-record duties. Template: `assets/completion-evidence.md`.
5. Git: commit format, push and history rules.
6. Skills: one line per skill with its adapter.

## Wording
- Concrete and exact commands (`<runner> scripts/x.py`, not "use the right interpreter"); a tool named in the file gets used. Give the reason when it is not obvious.
- Calm wording: no ALL-CAPS, CRITICAL or MUST, no "be concise" filler. Scope every prohibition: "do not" only for hard boundaries, "ask the user before" for steps that are hard to undo or affect others, and an explicit "without asking" list that names the routine steps, so caution does not pile up. A duty that only some tasks need says when it applies.
- Describe the conventions and behaviour existing callers rely on. Refer to the person as "the user" unless they want a name.
- Write in English unless the user says otherwise; keep quoted examples (such as commit summaries) in the project's language.
- One file readable by several agents: AGENTS.md at the root is the single hand-written source; a tool-specific file only imports it (PRINCIPLES §2.5).

## Hard rules for omp subagents
omp's task subagents drop every context file named `AGENTS.md` but still receive the generated `.omp/RULES.md`. AGENTS.md stays the only hand-written source.
- Mark a line only when it is a hard boundary a subagent must obey without reading anything else: a forbidden action, a shared or external system to leave alone, a commit or push rule. Background, commands and procedures stay unmarked; the file rides on every request, so keep it to a few lines.
- Wrap the marked lines in `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->`, build with `scripts/compile_rules.py build AGENTS.md` (tests: `scripts/test_compile_rules.py`), run `check` in a pre-commit hook and commit the generated file (`check` exits 1 when it is missing, stale or hand-edited). The installer can vendor the script into the project's hook folder (`vendor.json`, `--vendor-dest`); never edit the copy.
- Marker details, exit codes, the hook entry and the nested-`.omp/` pitfall: read [omp-hard-rules](references/omp-hard-rules.md) before building or wiring the file.

## Claude Code
Claude Code reads AGENTS.md itself (v2.1.277 or later) only while no `CLAUDE.md` exists on the path, and ignores it once one does. Do not hand-write a second file. When the adapter declares Claude Code (the project pinned skills with `install.py project --agent claude`, which records the harness's facts in the lock), generate import-only files: `scripts/compile_claude_md.py build` writes a `CLAUDE.md` containing `@AGENTS.md` under a generated banner next to every AGENTS.md, root and nested, and never overwrites a `CLAUDE.md` that has other content (it reports it, exit 1); `check` belongs in the pre-commit hook next to the other generated-file checks (tests: `scripts/test_compile_claude_md.py`). The file name, the import syntax and the folders it does not search come from the lock's `harnesses` section (`--harness ID` picks another recorded harness that needs an import-only file; a lock without `harnesses`, a pin before v0.6.0, gets the built-in Claude Code facts and a note). A project that does not declare Claude Code gets no such file. Load rules, the hook entry and `.claude/rules/`: [claude-code](references/claude-code.md).

## Growing the file
Start short: the entry command, the red lines, the skills list. Then let the file grow only from evidence.
- AGENTS.md names one entry command (`just check`, `make check`, a script). A new lint, test or generator changes that command's definition, not AGENTS.md. Name no individual tool the entry already runs.
- Add a line when the agent makes the same mistake a second time or the user repeats a correction, after running the ordered questions of `where-a-rule-goes`: most repeated mistakes belong to a tool or a skill.
- When adding, remove at the same time what a tool now enforces or the code now shows. Net growth needs a reason.
- Size is held by a check, not by intention: run `scripts/check_instructions_size.py` (tests: `scripts/test_check_instructions_size.py`) in the entry command and in pre-commit (exit 1 over a cap). Options, caps and the hook entry: [size-check](references/size-check.md).

## Nested files
Only for rules that depend on the path, cannot be inferred, cannot be enforced by a tool, and are short and stable. A nested file adds to its parent and never repeats or contradicts it. Cross-cutting hard rules also get one line in the root file.

## Before replacing a file
1. Keep the old file outside the tracked tree (or in the project's archive) and say it is superseded.
2. List what was removed and why, and every conflict between the old file, the code and other docs.
3. Ask the owner about each conflict; do not settle architecture or specification questions yourself.

## Check that it works
- Confirm the tool loaded the file and ask the agent to restate the rules.
- Give it a small real task and check the diff against the rules.
- Every command in the file was run and every path exists; no action stands in two of the lists "never", "ask before" and "without asking".
- Every rule still holds with other agent names, with one agent only, and with no handoff file.
- Measure the whole loaded chain against the size cap.

## Report back
Lines added and removed with reasons, conflicts raised, chain size, and how the file was tested.
