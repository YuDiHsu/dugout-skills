# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| Aim under 200 lines per instruction file; longer files reduce adherence (SKILL.md Include only what the agent cannot find; Growing the file) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Add a line when the agent makes the same mistake a second time or the user repeats a correction (SKILL.md Growing the file; references/size-check.md) | [Claude Code, How Claude remembers your project, When to add to CLAUDE.md](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Concrete, verifiable instructions beat vague ones (SKILL.md Wording) | [Claude Code, How Claude remembers your project, Write effective instructions](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Contradicting instructions are applied arbitrarily, so review for conflicting rules (SKILL.md Wording; PRINCIPLES §2.6) | [Claude Code, How Claude remembers your project, Write effective instructions](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Instructions written for older models should be removed when the model changes (SKILL.md Growing the file; PRINCIPLES §2.6) | [Claude Code, How Claude remembers your project, Audit your instruction files](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Move instructions that matter for only part of the codebase into path-scoped rules (SKILL.md Include only what the agent cannot find; references/where-a-rule-goes.md) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| A tool-specific file imports AGENTS.md with `@AGENTS.md`; Claude Code reads AGENTS.md directly only when no CLAUDE.md exists (SKILL.md Wording) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| AGENTS.md is a plain-Markdown file for coding agents, kept separate from the README (SKILL.md intro) | [agents.md](https://agents.md/) | 2026-12-16 |
| Context files did not generally improve task success and raised cost by over 20 percent; overviews do not help (PRINCIPLES §2.1; SKILL.md Include only what the agent cannot find) | [Gloaguen et al., Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988) | 2026-12-16 |
| Context files are useful for non-standard coding practices, so write only what the agent cannot infer (SKILL.md Include only what the agent cannot find) | [Gloaguen et al., Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988) | 2026-12-16 |
| Task subagents drop AGENTS.md but still receive RULES.md, which rides on every request (SKILL.md Hard rules for omp subagents) | [omp, context files](https://github.com/can1357/oh-my-pi/blob/main/docs/context-files.md) | 2026-12-16 |
| RULES.md is read only from the nearest non-empty `.omp/` folder (references/omp-hard-rules.md) | [omp, context files](https://github.com/can1357/oh-my-pi/blob/main/docs/context-files.md) | 2026-12-16 |
| Path-scoped omp rules use `description` and `globs` and are read on demand (references/where-a-rule-goes.md) | [omp, rulebook matching pipeline](https://github.com/can1357/oh-my-pi/blob/main/docs/rulebook-matching-pipeline.md) | 2026-12-16 |
| The local hook examples use `language: unsupported`, formerly `system` (references/omp-hard-rules.md; references/size-check.md) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
| Calm wording: soften aggressive language such as CRITICAL and MUST, which current models over-apply (SKILL.md Wording) | [Anthropic, Claude prompting best practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices) | 2026-12-16 |
| Rules that allow no exceptions are enforced by lint, tests and hooks; AGENTS.md keeps one line with the reason (SKILL.md Include only what the agent cannot find) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
| An unanswered owner question is pending, not a refusal: the item and what depends on it stop, no alternative path is taken, independent work continues, and the agent lists what waits when none is left (references/agent-rules.md) | house convention (PRINCIPLES §2.7; owner decision 2026-12-19) | 2026-12-19 |
| Size is held by a check, not by intention (`scripts/check_instructions_size.py`) (SKILL.md Growing the file) | house convention (PRINCIPLES §2.3) | 2026-12-16 |
