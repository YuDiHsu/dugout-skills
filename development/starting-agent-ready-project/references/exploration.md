# Exploration facts and where this shape comes from

Read this when running step 1 (explore) and when asked why the skill asks before it writes.

## What to list in step 1
In the main session or a read-only explore subagent, list with the file each fact came from: languages and versions, package manager and lock file, existing commands (task file, manifest scripts), CI, hooks (`.pre-commit-config.yaml`, `core.hooksPath`), deployment targets, existing AGENTS.md, other harness files, README, CONTRIBUTING, the skills lock, `.omp/`, sandbox settings in harness project files (`.claude/settings.json`, `.codex/config.toml`), the operating system, the time of the last full test run and whether tests run in parallel, remotes and worktrees, the style of the last 20 commit subjects, `git config user.name`. Name environment files, never read their values.

## Where the shape comes from
The shape is borrowed from Claude Code's interactive `/init` (`CLAUDE_CODE_NEW_INIT=1`): choose the artifacts, explore with a subagent, ask follow-up questions only for gaps, present a reviewable proposal before writing any file (<https://code.claude.com/docs/en/memory>, "Set up a project CLAUDE.md").
