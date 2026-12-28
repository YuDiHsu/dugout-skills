---
name: working-on-windows
description: "Avoids the common Windows traps when an agent runs commands or writes scripts on a Windows workstation: PowerShell 5.1 command chaining, UTF-8 with BOM for non-ASCII scripts, the Microsoft Store Python stub, console encoding, shell-based hooks, argument quoting, long paths and line endings. Use when working in a Windows shell, writing PowerShell or hook scripts, or when a command fails only on Windows."
---

# Working on Windows

Windows shells differ from POSIX shells in ways that break commands silently. Check the trap list before writing commands or scripts for a Windows workstation.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.1, §2.7, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/working-on-windows/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the repository (`.gitattributes`, hook configuration, scripts); if it is still unknown, ask the user once. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The shell and its version, and how Python and tools are run.
- The line-ending policy.
- Where agent rules live, if the optional rule is used.

## Steps
1. Read the trap table: [references/traps.md](references/traps.md).
2. Write commands for the adapter's shell; prefer the project's package manager over bare interpreters.
3. Write hooks and helpers in Python, not shell, and set UTF-8 output before printing non-ASCII text.
4. Save non-ASCII PowerShell scripts as UTF-8 with BOM; optionally install `assets/omp-rules/powershell-utf8-bom.md` into the agent's rules folder, or for Claude Code `assets/claude-rules/powershell-utf8-bom.md` into `.claude/rules/` (the same text with a `paths` field; Claude Code loads it when it reads or edits a matching `.ps1`).
5. When a command fails only on Windows, match the symptom against the table before changing code.

## Slow test runs
A long suite often goes unreported because it looks normal on Windows. When you run a test suite on Windows that takes more than about 5 minutes and does not run in parallel, tell the user once, without being asked: the measured time and the first step of [references/slow-tests.md](references/slow-tests.md) that fits. Do not change the project for it unless asked. When the user asks for faster tests, follow that file in order.

## Report back
Commands or scripts adjusted, which trap applied, and how the fix was verified on Windows; for a slow suite, the time and the step proposed.
