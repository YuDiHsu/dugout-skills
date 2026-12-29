# Exploration facts

Read this when running step 1 (explore).

## What to list in step 1
In the main session or a read-only explore subagent, list with the file each fact came from: languages and versions, package manager and lock file, existing commands (task file, manifest scripts), CI, hooks (`.pre-commit-config.yaml`, `core.hooksPath`), deployment targets, existing AGENTS.md, other harness files, README, CONTRIBUTING, the skills lock, `.omp/`, sandbox settings in harness project files (`.claude/settings.json`, `.codex/config.toml`), the operating system, the time of the last full test run and whether tests run in parallel, remotes and worktrees, the style of the last 20 commit subjects, `git config user.name`. Name environment files, never read their values.
