# Skill anatomy

## Loading
- Always loaded: front-matter `name` and `description` of every installed skill.
- On activation: the SKILL.md body.
- On demand: files the body points to (`references/`, `assets/`, `scripts/`). A reference that is never pointed to is never read.

## Description that triggers well
- Lead with the action and the object ("Writes and maintains a changelog and roadmap…").
- Then "Use when" with situations, not abilities: the request a user types, the file being touched, the failure being seen.
- Include the words users actually say, in the language they use for work.
- Avoid claims about quality ("expert", "best practice") and project names.
- Too broad: fires on unrelated work and crowds the context. Too narrow: never fires. Test both with plain requests (see Trigger evals).

## Trigger evals
- `evals/triggers.json` next to SKILL.md: `{"should_trigger": [...], "should_not_trigger": [...]}`. Write 5-8 requests as a user would type them (in the user's language where the description names one) that must find the skill, and 3-5 near-miss requests that belong to a sibling skill.
- Near-misses share words with the skill but need another procedure; a request that is plainly unrelated tests nothing.
- Revise the description only when a miss shows a real gap, such as a word users say that the description lacks. Do not copy the request into the description or drop a hard case to get a pass.
- A repository may run these offline against all its descriptions with a lexical score. That is a cheap proxy, not the harness's real matching, and only the dry run in "Check it" shows the skill activates.

## Task evals
Trigger evals show a skill is found, not that it is followed to a right result. For a skill whose result can be checked by a program, keep a few small tasks in the skills repository, outside the skill's folder:
- `task.json` with the prompt and the checks; `fixture/`, the small project the agent starts in (copied to a temporary folder, never the real project); `solution/`, the files that make every check pass, used to prove the checks fail on the bare fixture and pass on the solution.
- The prompt says the agent works in its folder only, uses no network and installs nothing; keep it to one short session. That is a promise, not a sandbox: run tasks without cloud or cluster credentials in the agent's environment, and never where a stray command could cost something.
- Installers copy a skill's whole folder, so a task inside it would be installed: an agent under evaluation must not find the checks or the solution inside the skill it was given.
- Checks are deterministic and look at the result: a file exists or has not changed, a script run on the result exits as expected, an output matches, and for a test-writing task a deliberate break of the code must make the new tests fail. Never ask a model to grade the answer, and avoid checks that only search the text of a file for a phrase.
- Run each task twice, once with the skill installed and once without it, and compare: a task the baseline passes too does not show the skill's value (make it harder or drop it), and a task that passed before and fails now is a regression. Tasks cost model calls, so they run by hand before a release, not on every change.

## Body
- Imperative, concrete steps; give the reason when it is not obvious.
- One procedure per skill. If two procedures share little, make two skills.
- No project facts: each becomes an adapter field. A placeholder in the body (`<check command>`) is a sign the fact belongs in the adapter.
- Cite principle sections instead of restating them.
- Scope prohibitions: "do not" for hard boundaries, "ask the user before" for decisions the owner keeps.

## Adapter template
- One line per fact, grouped (Facts, Commands, Paths), each with a `<placeholder>`.
- Only what the skill reads. A field no step uses is removed.
- Projects fill it once; the skill says what to do when a field is empty (discover it, then ask once).

## Sources (maintainers only)
- `references/sources.md` holds one table, `Claim | Source | Checked` (template: `assets/sources-template.md`; rules: PRINCIPLES §5). Collect it while writing: every recommendation the skill makes gets a row with a primary URL, or `house convention (PRINCIPLES §x.y)` when nothing outside the repository backs it.
- Write a date in `Checked` only after reading the source again for that claim; otherwise write `unverified`.
- Never link or mention it from the skill's own SKILL.md or references (this guide is the exception): it must not be loaded while the skill is used. The skills repository's `check_sources.py` script lists old and `unverified` rows; validation fails on a missing or malformed file.
- Revising a skill: re-read the sources of the claims you touch, then fix the claim and the date in the same change.

## Scripts
- Python standard library, a module docstring that doubles as `--help`, explicit `encoding="utf-8"` on every text read, write and subprocess pipe, forward slashes in paths written to files.
- Exit codes documented: 0 success, 1 a finding, 2 usage or precondition error.
- Values a project would change are flags, not edits.
- A script or asset the using project must keep as its own copy (hooks and test runs call it without the skill) is listed in `vendor.json` at the top of the skill folder: `{"files": ["scripts/x.py", ...]}`, paths relative to the skill, no `..`, unique file names across the repository. The front matter takes no file list (the Agent Skills specification allows only `name`, `description`, `license`, `compatibility`, `metadata` as a string-to-string map, and `allowed-tools`), so the manifest is its own file. The installer copies those files, flat, into a folder the project names, and records their hashes in the lock; the skill's SKILL.md says to vendor them and the adapter template asks for the folder. Never put a non-standard key in the front matter.

## Review checklist
- Name equals folder, unique after flattening.
- Description: what plus when, under the limit, no project tokens; `evals/triggers.json` present and its requests pass.
- Project adapter paragraph present and standard; adapter template complete.
- Steps have success checks; report-back section present.
- References resolve and are pointed to from the body (except `sources.md`).
- `references/sources.md` present; every row has a URL or `house convention` and a date or `unverified`; SKILL.md does not mention it.
- Validator and test installs pass; dry run activated the skill from a plain request.
