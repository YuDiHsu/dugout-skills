---
name: writing-agents-md
description: "Writes, rewrites or reviews a project's AGENTS.md and nested instruction files by hand: what to include, what to cut, wording, structure, completion evidence and how to check the file works. Use when creating or changing an AGENTS.md, when an instruction file grows or contradicts itself, or when deciding what belongs in the instruction file versus a skill, a hook or a document."
---

# Writing an AGENTS.md

An instruction file is loaded into every task, so each line costs context every time. It guides the agent; tools enforce.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.6, §2.1, §2.2, §2.3, §2.4, §2.5, §2.6, §2.7, §3.1, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-agents-md/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the repository (manifests, scripts, hooks, docs); if it is still unknown, ask the user once. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The tools that read the file and the smallest combined size cap among them.
- The owner of the file and whose agreement a new nested file needs.
- The project's check commands and hooks, so the file names them instead of restating them; the one task entry command (such as `just check`) that runs them.
- The size caps for `scripts/check_instructions_size.py`: lines per file (default 200), and bytes or lines for the whole loaded chain.
- For omp: the path of the generated rules file (default `.omp/RULES.md`) and its size cap in bytes (default 4000), or that the project does not use omp subagents.

## Include only what the agent cannot find
- Keep: environment traps, exact commands, boundaries on shared or external systems, decisions not visible in code (as pointers to decision records), git and commit rules.
- Cut: overviews, folder indexes, file lists, values that live in config files (URLs, ports, versions: point to the file), status logs and test results (they go stale), anything stated elsewhere. Point to the owning file instead.
- Where a rule goes (tool, skill, path-scoped rule, hard rule, AGENTS.md or nowhere): apply the ordered questions in [where-a-rule-goes](references/where-a-rule-goes.md); ask the owner only when you cannot tell whether a mistake is reversible.
- Procedures go into skills; AGENTS.md names the skill and when to use it.
- A rule that a lint, test or hook can enforce gets that check; the file keeps one line with the reason.
- Connected code-index or library-docs tools: one line each on when to use them; for tools that send queries to an outside service, say to send only library names and generic questions, never project data or secrets.
- Rules for the human or an orchestrating bot (launch flags, credential handling by the human) do not belong in the coding agent's file.
- Size: aim well under 200 lines; tens of lines is typical. When the project grows, add nested files per subproject instead of growing the root. A check holds the cap (next section).

## Shape
1. Environment traps and the one entry command that runs the mandatory checks (the task file defines their order; the file does not list them again).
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

## Hard rules for omp subagents
omp's task subagents drop every context file named `AGENTS.md` but still receive `.omp/RULES.md`, which omp carries on every request. AGENTS.md stays the only hand-written source; the rules file is generated from it.
- Mark a line only when it is a hard boundary a subagent must obey without reading anything else: a forbidden action, a shared or external system to leave alone, a commit or push rule. Background, commands and procedures stay unmarked; the file rides on every request, so keep it to a few lines.
- Syntax: wrap the lines, one or more blocks, in the marker pair below (HTML comments do not render, and a harness that strips them from context loses nothing):
  `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->`
  Markers inside a fenced code block are ignored, so the syntax can be documented.
- `scripts/compile_rules.py build AGENTS.md` writes `.omp/RULES.md` next to the root AGENTS.md: a first line `<!-- generated by compile_rules.py from AGENTS.md; do not edit; sha256:<hash> -->`, then the marked lines verbatim. It refuses (exit 2) when there are no markers or a block is unterminated, and warns above `--max-bytes` (default 4000).
- `check` exits 1 when the file is missing, stale (AGENTS.md changed) or hand-edited, 0 when current. Run it in a pre-commit hook and commit the generated file:
  ```yaml
  - repo: local
    hooks:
      - id: omp-rules-current
        name: .omp/RULES.md matches AGENTS.md
        entry: <project python> .agents/skills/writing-agents-md/scripts/compile_rules.py check AGENTS.md
        language: unsupported  # pre-commit 4.4.0 or later; older versions: system
        files: ^(AGENTS\.md|\.omp/RULES\.md)$
        pass_filenames: false
  ```
- omp reads only the nearest non-empty `.omp/` folder from the working directory up: a nested `.omp/` without its own RULES.md hides the root one, so compile for each such folder (`--output`) or avoid nested `.omp/` folders. The file is re-read at session start, `/new` and `/clear`. Tests: `scripts/test_compile_rules.py`.

## Growing the file
Start short: the entry command, the red lines, the skills list. Then let the file grow only from evidence.
- AGENTS.md names one entry command (`just check`, `make check`, a script). A new lint, test or generator changes that command's definition, not AGENTS.md. Name no individual tool the entry already runs.
- Add a line when the agent makes the same mistake a second time or the user repeats a correction (the trigger Claude Code's memory documentation gives, <https://code.claude.com/docs/en/memory>, "When to add to CLAUDE.md"). Run the ordered questions of `where-a-rule-goes` first: most repeated mistakes belong to a tool or a skill.
- When adding, remove at the same time what a tool now enforces or the code now shows. Net growth needs a reason.
- Size is held by a check, not by intention: `scripts/check_instructions_size.py [PATH ...] [--root DIR] [--max-lines N] [--max-bytes N] [--chain-max-lines N] [--chain-max-bytes N]` reports lines and bytes of every AGENTS.md found and of the loaded chain (root down to the file's folder, plus `@path` imports), and exits 1 over a cap (default 200 lines per file; chain caps off until set from the adapter), 2 on a usage error. Put it in the entry command and in pre-commit; tests: `scripts/test_check_instructions_size.py`:
  ```yaml
  - repo: local
    hooks:
      - id: instructions-size
        name: instruction files within the size cap
        entry: <project python> .agents/skills/writing-agents-md/scripts/check_instructions_size.py --chain-max-bytes <cap>
        language: unsupported  # pre-commit 4.4.0 or later; older versions: system
        files: (^|/)AGENTS\.md$
  ```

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
