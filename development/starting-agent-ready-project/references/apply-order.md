# Apply order and verification

Each row is one skill activated in turn after the owner approved the proposal. The skill's own SKILL.md is the procedure; this table says only what to hand it from the answers, and what must be true before the next row. Skip a row the plan does not need and say so in the report.

| # | Skill | Hand it | Done when |
| :-- | :--- | :--- | :--- |
| 0 | the skills repository's INSTALL.md | the list of skills in this plan | The skills are pinned in the project's skills folder and recorded in the lock file; none also installed at user level at another version (PRINCIPLES §3.4). Adapters scaffolded from the templates. |
| 1 | `setting-up-project-env` | languages and targets from exploration | Runtime pinned, one package manager and lock file, lint and format, hygiene files, and one task entry command (for example `just check`, `make check`, `uv run python scripts/check.py`) that runs every check the project relies on: lint, tests, generated-file freshness, instruction-size and docs checks as they are added. It exits 0 on the clean tree. |
| 2 | `guarding-repository` | answers 3, 5, 6, 7 | Commit-message, secret and guardrail hooks; pre-push test selection within the budget; snapshot pre-commit when several agents share one tree; the agent git-safety rule. Each hook is tested in both directions. Hooks call the same checks the entry command runs, so there is one definition. |
| 3 | `writing-agents-md` | answers 1-4, the entry command, the proposal's AGENTS.md rows | A short AGENTS.md: the entry command (one line), red lines with an ask-before and a without-asking list, the skills with their adapter paths, git rules. Hard rules wrapped in the markers; the generated rules file built and a freshness hook added; the size check added to the entry command (cap from answer 4). Harness files for other tools only import AGENTS.md. |
| 4 | `reviewing-dangerous-commands` | answers 2 and 3 | An adapter listing owned scopes and protected objects; `check-adapter` passes; one allowed, one judged and one blocked command behave as written. Skipped when the project owns no external system and no harness runs the reviewer. |
| 5 | `keeping-docs-consistent` | the docs and code paths the project will have | A docs-impact map (`check-map` exits 0) with the AGENTS.md rule triggered only by the file that defines the task entry command, and lint rules for terms and numbers quoted twice. Gates installed as the skill describes. |
| 6 | `maintaining-changelog-roadmap` | the "Not decided yet" list, answer 5 (changelog language) | CHANGELOG and ROADMAP created, the check wired into the entry command, one owner-decision line per undecided answer with the default in use. |
| 7 | `structuring-docs` | the exploration facts | README (what it is, how to start), CONTRIBUTING (only what AGENTS.md does not carry), and a docs tree only for documents that exist; no empty folders and no copy of AGENTS.md. |
| 8 | `recording-decisions` | answers that are rules about the product or system | Records for those answers only; tooling and process answers stay in AGENTS.md, adapters and the changelog. Skipped when there are none. |

Write sequence matters: the entry command exists before AGENTS.md names it, hooks exist before AGENTS.md says they enforce something, and the docs-impact map is last among the instruction files because it reads the final paths.

## Verify
Run each check, keep the command, exit status and the key line.
1. The task entry command exits 0 on the clean tree. Then break one thing it covers (a lint error, a stale generated file) and see it exit non-zero; restore.
2. Hooks: commit once with a bad message, once with a fake secret, once with a change that the docs-impact map covers and no document; each is refused and a good commit is accepted (cases in the `guarding-repository` testing reference). Remove the test commits and files afterwards; never skip a hook to finish.
3. The generated hard-rules file is current (the `check` mode of its generator exits 0), and the instruction-size check exits 0 over the whole loaded chain.
4. A new session: start one (omp: `/new`; Claude Code: a fresh `claude` session, then `/context all`, whose "Memory files" list shows what loaded, <https://code.claude.com/docs/en/memory>). Ask it to list the available skills and to restate the hard rules; a subagent started from it must be able to restate them too (omp subagents drop AGENTS.md and keep the generated rules file).
5. Give it one small real task and compare the diff with the rules; fix the instruction file or the tool, not the wording of the prompt.
Report what could not be run (for example no second harness installed) as not verified.
