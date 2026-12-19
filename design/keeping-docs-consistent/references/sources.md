# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| A fact has one home; duplication is accepted only when a check guards it (SKILL.md Single source of truth; references/sources-and-mirrors.md) | [Write the Docs, documentation principles](https://www.writethedocs.org/guide/writing/docs-principles) | 2026-12-16 |
| Keep a source near what it documents; repetition is accepted only knowingly (ARID) (references/sources-and-mirrors.md) | [Write the Docs, ARID and Nearby](https://www.writethedocs.org/guide/writing/docs-principles) | 2026-12-16 |
| Incorrect documentation is worse than missing documentation, so current-state documents carry no history (SKILL.md Single source of truth) | [Write the Docs, Current](https://www.writethedocs.org/guide/writing/docs-principles) | 2026-12-16 |
| Identifiers are addresses: never reuse or renumber, retire visibly (SKILL.md Single source of truth) | house convention (PRINCIPLES §1.4) | 2026-12-16 |
| The authority order between documents, data and code is written down once (SKILL.md Authority) | house convention (PRINCIPLES §1.9) | 2026-12-16 |
| The omp reminder runs at `session_stop`; the docs-impact gate is a `commit-msg` hook (references/docs-impact.md) | [omp, extensions](https://github.com/can1357/oh-my-pi/blob/main/docs/extensions.md) | 2026-12-16 |
| A Claude Code `Stop` hook receives the event JSON on stdin (`session_id`, `cwd`, `hook_event_name`, `stop_hook_active`, `last_assistant_message`); exit 0 with `hookSpecificOutput.additionalContext` lets the conversation continue with that feedback, `decision: "block"` or exit 2 prevents Claude from stopping, and Claude Code stops continuing after 8 consecutive stop-hook continuations (references/docs-impact.md, The Claude Code hook; scripts/docs_impact_claude_hook.py) | [Claude Code, Hooks reference, Stop](https://code.claude.com/docs/en/hooks.md) | 2026-12-19 |
| A `SessionStart` hook receives `session_id`, `cwd` and `source` (`startup`, `resume`, `clear`, `compact`, `fork`); a hook group without a matcher fires on every occurrence (references/docs-impact.md; assets/claude-hook/settings.json) | [Claude Code, Hooks reference, SessionStart](https://code.claude.com/docs/en/hooks.md) | 2026-12-19 |
| Hooks live in `.claude/settings.json` (shared), `.claude/settings.local.json` or `~/.claude/settings.json`; a command hook with `args` runs in exec form, with `${CLAUDE_PROJECT_DIR}` substituted and no shell, and on Windows `command` must then be a real executable such as a `.exe`; Claude never sees the stderr of a hook that exits 0 (references/docs-impact.md; assets/claude-hook/settings.json) | [Claude Code, Hooks reference, Configuration](https://code.claude.com/docs/en/hooks.md) | 2026-12-19 |
| A `commit-msg` hook can refuse a commit (references/docs-impact.md) | [git, githooks](https://git-scm.com/docs/githooks) | 2026-12-16 |
| Commit types used by rule filters follow Conventional Commits (references/docs-impact.md, `types`) | [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) | 2026-12-16 |
| The example hook entries use `language: unsupported`, formerly `system` (references/docs-impact.md) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
