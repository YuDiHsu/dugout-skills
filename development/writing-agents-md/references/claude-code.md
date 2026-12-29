# Claude Code: AGENTS.md, CLAUDE.md and rules

Read this when the project's adapter says it uses Claude Code. The decision rules stay in SKILL.md; what Claude Code does is written here once, with the documentation it comes from in `sources.md`.

## What Claude Code reads
| The folder path has | Claude Code reads |
| :--- | :--- |
| an `AGENTS.md`, no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` in the working folder or above it | the `AGENTS.md` files (v2.1.277 or later; a subfolder's one when Claude opens a file there and that folder has no `CLAUDE.md` of its own) |
| an `AGENTS.md` and any of those `CLAUDE.md` files | the `CLAUDE.md` files only; `AGENTS.md` is ignored unless one imports it |
| a `CLAUDE.md` that contains `@AGENTS.md` | the `CLAUDE.md`, with `AGENTS.md` expanded in place |

Two consequences. A `CLAUDE.local.md` that one developer adds for private notes silently switches `AGENTS.md` off for that developer, so the shared file must not depend on the default. And versions before v2.1.277, and some sessions before v2.1.281 (Amazon Bedrock, telemetry off), read `CLAUDE.md` only.

## Import-only CLAUDE.md (only when the adapter declares Claude Code)
`scripts/compile_claude_md.py build [PATH] [--harness ID] [--root DIR]` takes the file name, the import syntax and the folders it does not search from the project's lock (`.agents/skills.lock.json`, section `harnesses`, copied from the skill repository's registry; the harness must be recorded there, that is, pinned with `install.py project --agent claude`), so another harness that needs an import-only file works with `--harness ID`; without `harnesses` in the lock (a pin before v0.6.0), and without a lock, the built-in Claude Code facts are used and the output says so. The lock is the one at `--root`, by default the nearest one at or above PATH inside the repository (never above the folder with `.git`, never the user-level lock in the home folder). A file name or import syntax in the lock that the registry would not accept (a path, `AGENTS.md` itself, more than one word before `{path}`) is a usage error and nothing is written. For Claude Code it writes, next to every `AGENTS.md` it finds (root and nested), a file of two lines: a generated-file banner as a block-level HTML comment (Claude Code strips those before the text reaches the model, so the banner costs no context) and `@AGENTS.md`. Relative imports resolve from the file that holds them, so the nested file imports its own folder's `AGENTS.md`. Why one per folder: Claude Code picks per folder which of the two files to read, and the documentation does not say that a root `CLAUDE.md` makes a nested `AGENTS.md` load.
- It never overwrites. A `CLAUDE.md` with other content and no import is reported and left alone (exit 1; the fix is one `@AGENTS.md` line at its top). A hand-written file that imports `AGENTS.md` and adds Claude-specific lines below the import is kept as it is, which is the shape the Claude Code documentation recommends for Claude-only instructions.
- `compile_claude_md.py check` exits 1 when an `AGENTS.md` has no usable `CLAUDE.md` beside it. Put it in the pre-commit hook next to the other generated-file checks and commit the generated files (they are small and never edited):
  ```yaml
  - repo: local
    hooks:
      - id: claude-md-current
        name: every AGENTS.md has an import-only CLAUDE.md
        entry: <project python> .agents/skills/writing-agents-md/scripts/compile_claude_md.py check
        language: unsupported  # pre-commit 4.4.0 or later; older versions: system
        files: (^|/)(AGENTS|CLAUDE)\.md$
        pass_filenames: false
  ```
- Links and other oddities are never written through: a symlink to the `AGENTS.md` next to it counts as usable, any other or a dangling link, a folder named `CLAUDE.md` and an unreadable file are reported (exit 1). `@./AGENTS.md` counts as an import like `@AGENTS.md`.
- A symlink `CLAUDE.md -> AGENTS.md` also works on POSIX, but Git checks it out as a one-line text file on Windows without `core.symlinks`, so the import file is the portable choice.
- Size: the Claude Code documentation targets under 200 lines per `CLAUDE.md` (the cap is in the harness facts of the lock), and an import does not reduce the context cost, because the imported file loads with the importer. The import-only file adds no content of its own, so keep holding the cap on `AGENTS.md` with `check_instructions_size.py`; a hand-written `CLAUDE.md` with Claude-specific lines is small by the same rule.

## Path-scoped rules
Claude Code's form is `.claude/rules/<name>.md` with a `paths` list of globs in YAML front matter (`"src/api/**/*.ts"`, brace expansion allowed); `paths` is the only field it reads, so `description`, `globs` or `alwaysApply` of another harness are ignored without an error. The rule loads when Claude reads, writes or edits a matching file. A rule file without `paths` loads at launch like `.claude/CLAUDE.md`. Rules do not count as a `CLAUDE.md` for the AGENTS.md check above.

## What stays outside this file's reach
Instruction files and rules are context, not enforcement. Blocking an action whatever the model decides is a `PreToolUse` hook; the danger review of `reviewing-dangerous-commands` ships one for Claude Code, and also covers omp and the Codex CLI.
