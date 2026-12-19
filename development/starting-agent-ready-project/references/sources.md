# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| `/init` with `CLAUDE_CODE_NEW_INIT=1` asks which artifacts to set up, explores with a subagent and fills gaps (references/exploration.md) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| `/init` presents a reviewable proposal before writing files (references/exploration.md) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| `/context all` lists the loaded files under Memory files (references/apply-order.md, Verify) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| omp's `ask` tool takes one HTML form and returns the submitted data (references/questionnaire.md) | [omp, ask tool](https://github.com/can1357/oh-my-pi/blob/main/docs/tools/ask.md) | 2026-12-16 |
| Task subagents drop AGENTS.md but still get RULES.md, so the new-session check includes a subagent (references/apply-order.md) | [omp, context files](https://github.com/can1357/oh-my-pi/blob/main/docs/context-files.md) | 2026-12-16 |
| Read-only until the owner approves the proposal; a questionnaire with defaults and "Not decided yet" (SKILL.md Steps, Rules; references/questionnaire.md) | house convention (PRINCIPLES §4.4) | 2026-12-16 |
| The order in which the owning skills are applied (references/apply-order.md) | house convention (PRINCIPLES §3.1) | 2026-12-16 |
| A light setup (entry command, fast pre-commit checks, AGENTS.md, the whole suite before a push) is the default when the whole suite runs in under about 5 minutes, since developers should get test feedback in under ten minutes and selection recording costs about twice a plain run (references/questionnaire.md, Choosing light or full) | [DORA, Test automation](https://dora.dev/capabilities/test-automation/) | 2026-12-19 |
| The thresholds that pick light or full (5 minutes of suite time, about 300 test files, about 50,000 lines) are defaults the adapter may change (references/questionnaire.md) | house convention (PRINCIPLES §4.3) | 2026-12-19 |
