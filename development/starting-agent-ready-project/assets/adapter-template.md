# Adapter: starting-agent-ready-project

Copy to `.agents/adapters/starting-agent-ready-project/adapter.md` in the project (or keep one organisation-wide copy) and fill every line. Keep it short.

## Facts
- Form tool and syntax for the questionnaire: `<omp ask, one HTML form | other tool | none (numbered list)>`.
- Where the proposal is shown: `<the reply | a file path outside the tracked tree>`.
- Skills source and install command: `<repository URL, commit, install command>`; folder the harnesses scan: `<.agents/skills>`.

## Defaults the organisation sets
- Owner and approver: `<name or role, default: the session user>`.
- Commit language and format: `<for example Conventional Commits, English>`.
- Harnesses: `<list>`; instruction-size cap: `<lines, bytes>`.
- Pre-push budget: `<for example selected tests within 1 minute>`.
- Agent sandbox: `<turn on in the project file | each developer decides | organisation settings already require it>`.
- Preferred task entry command and the file that defines it: `<just check in justfile | make check in Makefile | a script path>`.
- Always protected resources and always irreversible actions: `<lists, or none>`.
