# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| One package manager with a lock file; the lock file captures all platforms (SKILL.md section 2) | [uv, project layout and lockfile](https://docs.astral.sh/uv/concepts/projects/layout/) | 2026-12-16 |
| Run project tools through the package manager so the project interpreter is used (SKILL.md section 2) | [uv, running commands](https://docs.astral.sh/uv/concepts/projects/run/) | 2026-12-16 |
| Development tools go into a development dependency group (SKILL.md section 2) | [PEP 735, Dependency Groups in pyproject.toml](https://peps.python.org/pep-0735/) | 2026-12-16 |
| The supported runtime range is declared with `requires-python` (SKILL.md sections 1 and 2) | [Python Packaging User Guide, pyproject.toml specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/) | 2026-12-16 |
| Python: Ruff is one tool that both lints and formats (SKILL.md section 3; references/lint-format-tools.md) | [Ruff](https://docs.astral.sh/ruff/) ("An extremely fast Python linter and code formatter") | 2026-12-18 |
| JavaScript and TypeScript: Biome formats and lints in one toolchain (references/lint-format-tools.md) | [Biome](https://biomejs.dev/) ("Format, lint, and more") | 2026-12-18 |
| With a linter plus Prettier, Prettier owns formatting and the linter's formatting rules are left to it (references/lint-format-tools.md) | [Prettier vs. Linters](https://prettier.io/docs/comparison) | 2026-12-18 |
| Go: golangci-lint runs many linters (and formatters) from one configuration (references/lint-format-tools.md) | [golangci-lint](https://golangci-lint.run/) | 2026-12-18 |
| Rust: Clippy lints, rustfmt formats (references/lint-format-tools.md) | [Clippy](https://doc.rust-lang.org/clippy/), [rustfmt](https://github.com/rust-lang/rustfmt) | 2026-12-18 |
| PowerShell: PSScriptAnalyzer checks and formats, on Windows PowerShell 5.1 and PowerShell 7 (references/lint-format-tools.md) | [PSScriptAnalyzer overview](https://learn.microsoft.com/en-us/powershell/utility-modules/psscriptanalyzer/overview) | 2026-12-18 |
| Manage hooks with the pre-commit framework (SKILL.md section 4) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
| Custom hooks are scripts in the project language run through the package manager, because shell hooks fail on some Windows systems (SKILL.md section 4) | [pre-commit v4.7.0, `pre_commit/parse_shebang.py` (`normalize_cmd`: Windows does not parse shebangs, so pre-commit resolves the interpreter on PATH and fails with "Executable `sh` not found")](https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/parse_shebang.py) | 2026-12-16 |
| The changelog follows Keep a Changelog (SKILL.md section 5) | [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) | 2026-12-16 |
| Read the real runtime version from the deployed image and record how and when it was verified (SKILL.md section 1) | house convention (PRINCIPLES §4.5) | 2026-12-16 |
| A lint rule is suppressed only with the reason next to the suppression (SKILL.md section 3) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
| `.gitignore`, an environment file that is never committed, and an example file with empty secrets (SKILL.md section 5) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
