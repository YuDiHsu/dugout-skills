# Deciding on a nested AGENTS.md

This file is the decision aid. Writing or trimming the file belongs to the `writing-agents-md` skill (activate it for the writing); do not duplicate its guidance and do not generate instruction files from this skill.

## The four conditions
Add a folder-level AGENTS.md only if every one is true:
1. The rule depends on the path (it is true here and not elsewhere).
2. The agent cannot infer it from the folder's files, the tests or the tool messages.
3. No lint, test or hook can enforce it. If one can, write that check instead: enforcement beats instruction.
4. It is short and stays true for a long time.

Never qualifies: folder indexes, overviews, summaries of documents, lists of file names, status, or anything the folder's README already says.

## Why so strict
- Evidence: Gloaguen et al., [Evaluating AGENTS.md](https://arxiv.org/html/2602.11988): model-generated context files did not improve task success and raised cost by about a fifth; human-written files helped only slightly while adding steps; agents followed the instructions, but repository overviews did not help them find files; only conventions and requirements not stated elsewhere were useful. Measure before keeping a file.
- Every line is loaded on every relevant task, so each line costs context.

## How tools combine the files
Tools differ, so write for the intersection:
- AGENTS.md is plain Markdown; the nearest file is the most specific.
- Some tools concatenate files from the root to the working folder and read later text as more specific; some load a subfolder file only after the agent opens a file there; some stop adding files at a combined size cap.
- Therefore: a nested file adds to its parents and never contradicts or repeats them; a boundary that matters before the first edit (never hand-edit generated files) also gets one line in the root file.
- AGENTS.md is the single hand-written source (PRINCIPLES §2.5). A tool-specific file next to it (for example a CLAUDE.md, which Claude Code reads instead of AGENTS.md when both exist) may only be a generated file that imports AGENTS.md: some tools read only their own file and ignore every AGENTS.md.

## Typical valid content
- Generated folder: do not hand-edit; the command that regenerates; what makes a file stale.
- Source precedence inside the folder: which document wins on conflict.
- A rule no test can see: for example an approval that is needed before changing a certain kind of file.
- Copy folders: language, register, banned phrases, where doubts are recorded (when not enforced by a lint).

## Check the chain
Total bytes from the root file to the folder under the smallest cap among the tools in use; every path and command in the chain exists; no two files give conflicting instructions. Record the budget in the adapter. A new nested file needs the user's agreement when the adapter says so.

## Not an AGENTS.md
A multi-step procedure is a skill (or a runbook in the project), not a nested file.
