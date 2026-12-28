# The questionnaire

One form, the questions below: nine, plus question 10 when a harness in use has a sandbox on this system (fewer when the repository answers some; one more only for a blocking fact that cannot be read, see below), asked after exploration. A question whose answer the repository already shows is not asked: it becomes the preselected default of its own row, or is dropped when the fact is certain (a lock file proves the package manager). Every question has the same three kinds of answer: a recommended default (preselected), another choice or free text, and "Not decided yet".

| # | Question | Recommended default | Other choices | The answer feeds |
| :-- | :--- | :--- | :--- | :--- |
| 1 | Who is the owner and who approves proposals, merges and releases? | The user in this session, name from `git config user.name` | Another person or role; several approvers | AGENTS.md "ask the user" wording, adapters' owner fields, roadmap owner decisions |
| 2 | Which resources belong to others and must not be touched (shared clusters, databases, buckets, other teams' repositories, production)? | Everything outside this repository and its local environment: ask before touching | A named list (free text); "nothing shared, all local" | hard rules, `reviewing-dangerous-commands` adapter (owned and protected scopes) |
| 3 | Which actions cannot be undone? (multi-select) | Deleting data outside git, pushing to the main branch or rewriting shared history, publishing a release or package, printing or rotating secrets, dropping database objects | Add or remove items; "none beyond git" | hard rules, `guarding-repository` hooks, the command reviewer's protected list |
| 4 | Which agent harnesses read this project? (multi-select) | What exploration found (`.omp/`, `CLAUDE.md`, `.cursor/`, ...); omp when nothing is found | omp, Claude Code, Codex, Cursor, other | instruction-size cap, whether a generated rules file is needed, harness files that only import AGENTS.md |
| 5 | Commit language and format? | The style of the last commits when it is consistent; else Conventional Commits in English | Another language or format | commit-message hook, `posting-issues-and-prs` titles, changelog language |
| 6 | Which tests run before a push, and the time you accept? (a commit runs only the fast checks) | Only the tests the changed paths need, within about 1 minute | No pre-push tests; the full suite every push; a different budget | pre-push hook (`guarding-repository`), the test map and selection command (`writing-selectable-tests`), the task entry command |
| 7 | Where does the full suite run, as the safety net behind the selected tests? (the options a to d are defined once, in `writing-selectable-tests`, The layers) | CI config found: (a) CI. No CI found: (c) the stamp gate, plus (d) a scheduled local run | (b) for a project that works on branches and merges rarely; a named CI job or schedule | the `writing-selectable-tests` adapter, the pre-push hook, the scheduler entry |
| 8 | Will several agents work in one checkout at the same time? | No: each agent in its own worktree | Yes (shared working tree) | snapshot pre-commit (`guarding-repository`), git rules in AGENTS.md |
| 9 | How much setup: light or full? Light is the entry command, fast pre-commit checks, AGENTS.md and a pre-push run of the whole suite; no test selection, no docs-impact map. Full adds both | Light when the whole suite runs in under about 5 minutes or there are no tests yet, and the repository is small (see Choosing light or full); full when it takes longer | The other one; "light now, full when the suite grows" | whether `writing-selectable-tests` and the docs-impact part of `keeping-docs-consistent` are applied; answers 6 and 7 become: the whole suite before a push, and where it runs again (CI) |
| 10 | Turn on the coding agent's own sandbox for this project, beside command review? (asked only for Claude Code on macOS, Linux or WSL 2, and for Codex; [sandbox.md](sandbox.md)) | Full setup: yes, set in the project file. Light setup: no, leave the harness as it is | The other one; on each developer's machine only | the harness's project settings file, AGENTS.md when a command needs approval because of it |

One question beyond this table is allowed only for a fact that blocks the plan and cannot be read (for example: "Which environment does the code run in?" when no deployment file exists). Do not add questions for conventions the code shows, tool choices with one obvious option, or anything a skill can discover later.

## Choosing light or full
The default for question 9 comes from facts exploration can read, without running anything expensive: the duration of the last full test run (a CI log, a recorded local run, a `--durations` report), the number of test files and the size of the source tree.
- Light: no tests yet, or the last whole-suite run took under about 5 minutes (feedback under ten minutes is the target, DORA; recording for selection costs about twice a plain run, so selection only pays when a run is much longer than that), or, with no duration known, fewer than about 300 test files and a source tree of fewer than about 50,000 lines.
- Full: a whole-suite run of 5 minutes or more, or no duration known with more test files or lines than that, or a suite that is not Python with pytest and still needs selection (the recorder covers Python and pytest only; the selector's contract can be fed by hand, see `writing-selectable-tests`).
- Either choice is reversible: a light project becomes full by applying the skipped skills later; say so in the proposal. The thresholds are defaults the adapter may change.

## When the answer is "Not decided yet"
Decide per question, in the proposal, and show the choice to the owner:

| Situation | What is written |
| :--- | :--- |
| The default only sets a tool option (commit language, pre-push budget, harness list) | The default goes into the tool's config; the roadmap's owner-decisions section lists it as an open choice with the default in use. |
| The default guards something irreversible (questions 2 and 3) | AGENTS.md carries the safe default, marked `provisional`, with a pointer to the roadmap item; it stays a hard-rule line only when the owner already confirmed it, otherwise it is an ask-before line. |
| Nothing depends on the answer yet (owner name, harness not in use) | Nothing in AGENTS.md; only the roadmap owner-decision line. |
| Question 1 undecided | The session user acts as approver for this start only; the roadmap lists the open owner decision. |

The roadmap line names the question, the default in use, what it affects, and who decides. When the owner answers later, replace the provisional marker and close the roadmap item in the same change. A tooling or process answer needs no decision record; an answer that sets a rule about the product or system the project builds does (`recording-decisions`).

## Asking in omp
omp's `ask` tool takes one HTML `<form>` and returns the submitted data (documentation: `omp://tools/ask.md`). Use one radio group per single choice (the recommended option carries `checked`), a checkbox group for multi-select, and as the last radio of every question the option "Not decided yet"; omp adds a free-text "Other" row to radio and checkbox groups of two or more options by itself. Put the discovered fact next to the question in a paragraph so the owner sees why a default was chosen. One call, all questions; the tool is interactive-only, so a headless subagent puts the open questions in its final answer instead.

```html
<form>
  <fieldset><legend>Commit language and format</legend>
    <p>Found: the last 20 subjects follow Conventional Commits in English.</p>
    <label><input type="radio" name="commits" value="cc-en" checked> Conventional Commits, English (recommended)</label>
    <label><input type="radio" name="commits" value="other"> Another format</label>
    <label><input type="radio" name="commits" value="undecided"> Not decided yet</label>
  </fieldset>
</form>
```

Other harnesses: use their own form or question tool with the same content, or the numbered list fallback in SKILL.md step 2.
