# Adapter: writing-agents-md

Copy to `.agents/adapters/writing-agents-md/adapter.md` in the project and fill every line. Keep it short.

## Facts
- Tools that read the instruction files: `<list>`; smallest combined size cap: `<bytes>`.
- Size caps for `check_instructions_size.py`: lines per file `<default 200>`; chain lines `<number or off>`; chain bytes `<number or off>`.
- Owner of AGENTS.md and who agrees to a new nested file: `<who>`.
- Task entry command AGENTS.md names, and the file that defines it: `<just check in justfile | make check in Makefile | script path>`.
- Check commands and hooks the file should name: `<commands>`.
- Archive location for superseded instruction files: `<path or none>`.
- omp subagent rules: path of the generated rules file `<.omp/RULES.md>` and its size cap `<bytes, default 4000>`; or `none` when subagents are not used.
- Claude Code: `<targeted: generate import-only CLAUDE.md files | not targeted>` (default not targeted).
