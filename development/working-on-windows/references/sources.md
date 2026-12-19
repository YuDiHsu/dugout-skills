# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| `&&` needs PowerShell 7; Windows PowerShell 5.1 has no pipeline chain operators (references/traps.md) | [Microsoft Learn, about_Pipeline_Chain_Operators](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_pipeline_chain_operators) | 2026-12-16 |
| A non-ASCII script needs UTF-8 with BOM or Windows PowerShell reads it as the ANSI code page (references/traps.md; assets/omp-rules/powershell-utf8-bom.md) | [Microsoft Learn, about_Character_Encoding](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_character_encoding) | 2026-12-16 |
| A Claude Code path-scoped rule is a file in `.claude/rules/` with a `paths` list of globs in YAML front matter (the only field read); it loads when Claude reads, writes or edits a matching file (assets/claude-rules/powershell-utf8-bom.md) | [Claude Code, How Claude remembers your project, Path-specific rules](https://code.claude.com/docs/en/memory.md) | 2026-12-19 |
| `python` can open the Microsoft Store; install the Python install manager or disable the alias (references/traps.md) | [Python documentation, Using Python on Windows](https://docs.python.org/3/using/windows.html) | 2026-12-16 |
| `sys.stdout.reconfigure(encoding=...)` switches a text stream to UTF-8 (references/traps.md) | [Python documentation, io.TextIOWrapper.reconfigure](https://docs.python.org/3/library/io.html) | 2026-12-16 |
| Embedded double quotes in native command arguments are parsed differently before PowerShell 7.3 (references/traps.md) | [Microsoft Learn, about_Preference_Variables](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_preference_variables) | 2026-12-16 |
| The Windows path limit MAX_PATH is 260 characters unless long paths are enabled (references/traps.md) | [Microsoft Learn, Maximum path length limitation](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation) | 2026-12-16 |
| Git for Windows long path support is the opt-in `core.longpaths` (references/traps.md) | [Git for Windows, core configuration](https://github.com/git-for-windows/git/blob/main/Documentation/config/core.adoc) | 2026-12-16 |
| `* text=auto eol=lf` fixes line endings; without it Git on Windows checks out CRLF (references/traps.md) | [git, gitattributes](https://git-scm.com/docs/gitattributes) | 2026-12-16 |
| Hooks written as shell scripts fail where `sh` is not on PATH, so write them in Python (references/traps.md) | [pre-commit v4.7.0, `pre_commit/parse_shebang.py` (`normalize_cmd`: Windows does not parse shebangs, so pre-commit resolves the interpreter on PATH and fails with "Executable `sh` not found")](https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/parse_shebang.py) | 2026-12-16 |
| Repository paths are written with `/` so links work on other systems (references/traps.md) | house convention (PRINCIPLES §3.5) | 2026-12-16 |
| Python's default text encoding is the locale encoding until Python 3.15, so every text read and write names its encoding (SKILL.md Steps 3) | [PEP 597, Add optional EncodingWarning](https://peps.python.org/pep-0597/) | 2026-12-16 |
| UTF-8 becomes Python's default encoding in 3.15 (SKILL.md Steps 3) | [PEP 686, Make UTF-8 mode default](https://peps.python.org/pep-0686/) | 2026-12-16 |
