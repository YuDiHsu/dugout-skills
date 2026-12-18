---
name: setting-up-project-env
description: "Sets up a reproducible local development environment that matches where the code runs: runtime versions taken from the deployment target, one package manager and lock file, lint and format, pre-commit hooks tested for real, repository hygiene files and a changelog. Use when starting a new project or workstation setup, when choosing or upgrading a runtime version, or when adding lint, format or commit checks."
---

# Setting up a project environment

Goal: a local environment that matches where the code actually runs, with checks that work on every developer system, set up only once the user agrees.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.7, §3.2, §4.1, §4.3, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/setting-up-project-env/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the repository and the running deployment target; if it is still unknown, ask the user once. Never invent a version, a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Every runtime the code runs on and how its version was verified.
- The package manager, the lock file and how tools are run through it.
- Folders that run on an older runtime, with their target version.
- The changelog language.

## 1. Versions from the deployment target
1. List every runtime the code runs on (containers, schedulers, job images, serverless) and read the real version from the running image or service.
2. Check each library's supported range on its package index.
3. Match the local version to the main runtime; record older runtimes as constraints for their folders instead of downgrading everything.
4. Record which versions were verified, how and when; ask the user when targets conflict.

## 2. Runtime and packages
- Pin the version in the project and use one package manager with a lock file; never mix installers.
- Run project tools through the package manager so the pinned interpreter is used.
- Development tools go into a development dependency group.

## 3. Lint and format
- One linter and formatter with the main runtime as target; per-folder targets for older runtimes. Example: Python uses Ruff for both (`ruff check`, `ruff format`); other languages: [references/lint-format-tools.md](references/lint-format-tools.md). Record the chosen tools in the adapter.
- Keep defaults plus a small set of extra rules the user wants; suppress a rule only with the reason next to it.

## 4. Commit checks
- Manage hooks with the `pre-commit` framework; write custom hooks as scripts in the project language run through the package manager (shell hooks fail on some systems). The guarding-repository skill has portable scripts.
- Commit hooks run only fast checks (lint, format, types, secrets, syntax: seconds); a test suite is not a commit hook. Tests run before a push (the ones the change needs) and the whole suite where `writing-selectable-tests` (The layers) says.
- Install hooks only inside an existing repository and only when the user asks.
- Test every hook in both directions before relying on it (one passing and one failing case each); report the cases.

## 5. Hygiene files
- `.gitignore` for environments, caches, editor files and the environment file.
- The environment file holds real secrets and is never committed or printed; an example file lists every variable with empty secret values.
- A changelog in Keep a Changelog format in the user's language; an entry with each change.

## Windows
See the working-on-windows skill for shell, encoding and interpreter traps.

## Report back
Versions chosen and why, files added or changed, hook test cases with results, and what is still pending.
