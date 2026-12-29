# Windows traps and fixes

| Trap | Symptom | Fix |
| :--- | :--- | :--- |
| `&&` in PowerShell 5.1 | parser error | `;` or `if ($?) { ... }`; PowerShell 7 accepts `&&` |
| Non-ASCII `.ps1` saved as UTF-8 without BOM | garbled strings, parse errors | save as UTF-8 with BOM |
| `python` is the Microsoft Store stub | opens the Store or prints nothing | run Python through the project's package manager (for example `uv run python`) or `py -3` |
| Console code page | non-ASCII output raises `UnicodeEncodeError` | `sys.stdout.reconfigure(encoding="utf-8")` (guard with `isinstance(stream, io.TextIOWrapper)`) before printing |
| Shell hooks | `sh` not found in pre-commit | write hooks and helpers in Python and run them through the package manager |
| Native argument quoting | embedded double quotes are stripped | use single quotes, or pass data through a file |
| Long paths | path too long errors, failed clones | clone close to the drive root or enable long paths with the owner's agreement |
| CRLF line endings | noisy diffs, failing hashes | a `.gitattributes` with `* text=auto eol=lf` agreed with the team |
| Path separators in docs and code | broken links on other systems | write repository paths with `/` |

Slow test runs are not a command trap: follow [slow-tests.md](slow-tests.md).
