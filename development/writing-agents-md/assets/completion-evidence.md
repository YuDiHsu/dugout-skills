# Completion evidence section (template)

Agents tend to report a bare "all tests pass". Paste this section into the instruction file and adjust the commands to the project:

```markdown
## Completion evidence
Verify in proportion to the change: run the narrowest check that covers it. When you finish, report observed evidence, not a bare pass/fail claim:
- Exact commands run, exit status, and the key output lines (max ~15 lines).
- git diff --stat.
- For API, CLI, or data changes: the actual output or state (query result, API response).
- For UI changes: a screenshot path or DOM/accessibility snapshot, if browser tooling is available.
- Anything not run or not verified, and why.
A syntax-only check, a command that failed to start, or a planned but unrun test is not passing evidence.
```

- Keep the proportional-check line and the log cap: without them, agents run whole suites for a one-line change and paste long logs.
- The evidence is still the agent's report. The reviewer reads the real diff and reruns the key check.
