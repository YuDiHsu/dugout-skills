# Where a rule goes

Apply the questions in order when writing or reviewing an instruction file. The first yes decides; stop there. Nobody needs to classify rules by hand.

| # | Question | Where it goes | Examples |
| :-- | :--- | :--- | :--- |
| 1 | Can a tool enforce it (hook, lint, test, command reviewer)? | The tool. AGENTS.md keeps one line with the reason and the command that runs the check. | A banned import: a lint rule. A commit message format: a commit-msg hook. A force-push ban: a hook the agent cannot skip. |
| 2 | Is it a multi-step procedure that only some tasks need? | A skill. AGENTS.md names the skill and when to use it. | Cutting a release; adding a database migration; writing a decision record. |
| 3 | Does it apply only to some file paths? | A path-scoped rule file (see below). Not AGENTS.md. | Test files use one fixture style; files under a migrations folder are never edited by hand. |
| 4 | Would breaking it do damage that cannot be undone, and must subagents follow it too? | A hard rule: wrap the lines in `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->` in AGENTS.md. `scripts/compile_rules.py` copies them into `.omp/RULES.md`. Keep the whole file to 5-10 lines. | Never delete data in a shared database; never push to the main branch; never print secrets. |
| 5 | Does every task need it, and can it not be inferred from the code? | AGENTS.md, unmarked. | The command that runs the tests and the order of mandatory checks; a boundary on a system the code does not show. |
| 6 | None of the above | Do not write it. | A convention the code already shows; a rule the agent follows without being told; a status note. |

## Deciding reversibility
Decide question 4 yourself: a mistake is reversible when git, a backup or a re-run restores the previous state without the owner's help. Ask the owner only when you cannot tell whether a mistake is reversible (for example a system you cannot inspect).

A rule can pass question 1 and still matter at 4: when a tool enforces it, the tool is the guard and the rule needs no hard-rule marking. Mark it only if the tool can be bypassed or does not run for subagents.

## Path-scoped rule files in omp
- A Markdown file at `<project>/.omp/rules/<name>.md` (the name is the file name). Frontmatter keys include `description` and `globs` (a list of path patterns); the body is the rule text.
- With a `description` and no `alwaysApply`, omp lists the rule by name, globs and description in the system prompt and the agent reads the body on demand through `rule://<name>`; without a `description` it is not addressable. `globs` are surfaced to the agent but do not select the rule automatically, so write the description so the agent knows when to read it.
- Sticky rules are a different thing: `RULES.md` is always carried in full (question 4).
- Source: omp's rulebook documentation, `omp://rulebook-matching-pipeline.md` (sections "Native provider", "`description`", "`globs`", "`alwaysApply`"), and `omp://context-files.md` ("Sticky rules vs normal context"). Other harnesses use other formats; check the harness before copying the file.

## Path-scoped rule files in Claude Code
- A Markdown file at `<project>/.claude/rules/<name>.md` whose YAML front matter has a `paths` list of globs (`"src/api/**/*.ts"`, brace expansion allowed); the body is the rule text. `paths` is the only field read, any other key is ignored without an error.
- The rule loads into context when Claude reads, writes or edits a matching file. Without `paths` the file loads at launch like `.claude/CLAUDE.md`, so a rule that every task needs belongs in AGENTS.md instead.
- Rules are context, not enforcement (question 1 still comes first). Details: [claude-code](claude-code.md).

## When a rule fits two rows
The earlier row wins. A procedure that also needs a hard boundary keeps the procedure in the skill and the boundary alone as a hard-rule line.
