# Lint and format tools: examples

Examples for SKILL.md section 3, not a mandate: take what the project already uses, else the first row for its language, and record the choice in the adapter. Prefer one tool that both lints and formats when it exists; otherwise a formatter that owns layout and a linter whose formatting rules are off, so the two never fight.

| Language | Lint | Format | Notes |
| :--- | :--- | :--- | :--- |
| Python | Ruff (`ruff check`) | Ruff (`ruff format`) | One tool, configured in `pyproject.toml`; per-folder `target-version` for code that runs on an older interpreter. Types are a separate check (for example pyright or mypy). |
| JavaScript, TypeScript, JSON, CSS | Biome, or ESLint | Biome, or Prettier | Biome lints and formats in one tool; with ESLint plus Prettier, Prettier owns formatting and ESLint's formatting rules stay off. |
| Go | `go vet`, or golangci-lint | `gofmt` | golangci-lint runs many linters (and formatters) from one configuration. |
| Rust | Clippy (`cargo clippy`) | rustfmt (`cargo fmt`) | |
| PowerShell | PSScriptAnalyzer (`Invoke-ScriptAnalyzer`) | PSScriptAnalyzer (`Invoke-Formatter`) | Runs on Windows PowerShell 5.1 and PowerShell 7. |

Run the tools through the package manager or toolchain (`uv run ruff check .`, `npx biome check`, `cargo clippy`) so the pinned version is used, and wire the same commands into the pre-commit hooks (section 4) and the project's single check command.
