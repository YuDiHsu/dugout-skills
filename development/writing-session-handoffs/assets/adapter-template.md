# Adapter: writing-session-handoffs

Copy to `.agents/adapters/writing-session-handoffs/adapter.md` in the project and fill every line. Keep it short.

## Facts
- Handoff folder and file name pattern: `<folder>`, `<pattern, for example handoff-YYYY-MM-DD-<scope>.md>`; the scopes in use: `<list, or "free">`.
- Is the folder tracked by git: `<yes | no (ignored or untracked)>`. If yes, the old file is deleted in the same commit as the new one.
- Time zone for times written in the file: `<IANA name or UTC offset>`.

## Owning documents
- Owner decisions: `<decision records folder, roadmap owner-decision section>`.
- Todo items: `<roadmap path>`.
- Finished work: `<changelog path>`.
- Limits and unverified items: `<engineering records folder>`.
- Standing operating rules: `<AGENTS.md, skills folder>`.

## Start-of-session checks
Literal commands a new session runs first, with the folder and the expected result:
- `<command>`: `<expected>`.
