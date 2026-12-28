# Docs impact: map, modes, hooks and extension

Detail for the "Docs impact" section of SKILL.md. The script is `scripts/docs_impact.py` (`--help` prints the same schema), the starting map is `assets/docs-impact.example.json`, the omp extension is `assets/omp-extension/docs-impact.ts`, the Claude Code hook is `scripts/docs_impact_claude_hook.py` with the settings entry `assets/claude-hook/settings.json`.

## Overview
A map (`.agents/docs-impact.json`, owned by the project) says which changed paths make which documents due: rule id, `when` path globs and optional commit types, the documents it `require`s, why, and the `skill` whose procedure updates them. The map only routes; the procedures stay in skills (changelog entry, decision record, routing-table row), so a rule names a skill instead of repeating its steps. Two enforcement points use `scripts/docs_impact.py`:
- Gate: a `commit-msg` hook (and `range` in pre-push or CI) refuses a commit whose staged paths trigger a rule while none of the required documents changed.
- Reminder: the omp extension `assets/omp-extension/docs-impact.ts` runs `session` mode at `session_stop`, before the agent reports done, and asks it to continue with the unmet list once per distinct list. It never blocks and fails open. Claude Code has the same reminder as a `Stop` hook (`scripts/docs_impact_claude_hook.py`, below).

When the output names a rule: load its `skill`, update the document, run the commit again. If the change really affects no reader-facing document, waive it (next sections); in the final reply, say which rule you judged not to apply and why.

## The map
A JSON file the project owns (suggested path `.agents/docs-impact.json`, committed). Unknown keys, a missing `id` or `why`, a rule without `require`/`require_all`, a duplicate id or a bad glob make every mode exit 2 and name the problem; `check-map` validates only.

| Key | Meaning |
| :--- | :--- |
| `base_branch` | Default `main`. `session` without `--base` starts at the merge base with `origin/<it>`, then `<it>`. |
| `trailer` | Default `Docs-impact`. The commit trailer that waives rules. |
| `rules[].id` | Unique; lowercase letters, digits, `-`, `_`; not `none`. Used in messages and waivers. |
| `rules[].when.paths` | Globs; the rule applies when a changed path matches one and no `exclude` glob. |
| `rules[].when.exclude` | Optional globs of paths that never trigger the rule. |
| `rules[].when.types` | Optional Conventional Commit types. Checked in `commit-msg` and `range`; `session` has no commit type and ignores it. A commit whose subject has no type matches no typed rule. |
| `rules[].require` | Satisfied when ANY changed path matches one of these globs. |
| `rules[].require_all` | Optional; every glob must match some changed path. With both keys, both must hold. |
| `rules[].why` | One sentence the author reads when the rule fires. |
| `rules[].skill` | Optional; the skill whose procedure updates that document. It is printed so the agent loads it. |
| `documents` | Optional object; turns on the new-document question and describes documents for `audit`. Without it nothing changes. |
| `documents.include` | Globs of what counts as a document; default `["*.md"]`. |
| `documents.records` | Globs of documents that are written once and not updated (decisions, development records, handoffs, generated documents, archives). Default: none. |
| `documents.acknowledged` | `{"path": "reason"}`: documents that need no rule; exact paths from the root, reason of at least 10 characters. |

Globs are posix paths from the repository root. `*` and `?` stay inside one segment; `**` as a whole segment spans folders (`docs/**`, `src/**/test_*.py`); `[abc]` and `[!abc]` are classes. A pattern with no `/` matches the file name at any depth (`*.md`, `CHANGELOG.md` also match `pkg/CHANGELOG.md`); a leading `/` anchors at the root (`/CHANGELOG.md`); a trailing `/` means everything below (`docs/`). No backslashes, `..` or `//`.

Write rules around what a reader would miss, not around folders. Exclude the documents themselves and tests, so editing only documentation never asks for more documentation.

## Modes
| Mode | Changed paths | Commit type and trailers |
| :--- | :--- | :--- |
| `commit-msg MSGFILE` | staged (`git diff --cached`) | from the message file; git comment lines ignored |
| `range A..B` | each commit's own diff | each commit's own message |
| `session [--base SHA] [--snapshot FILE]` | `git diff SHA` (commits since SHA plus tracked edits and staged) plus untracked files that are not ignored; with `--snapshot` (a file, or `-` for stdin) a path that was uncommitted when the snapshot was taken and has the same content now is left out | trailers of the commits in `SHA..HEAD` waive for the whole session; no type filter |
| `snapshot` | prints the uncommitted paths now (tracked edits, staged, deleted, untracked and not ignored) as JSON with a content identity per path: the blob id `git hash-object` gives the working-tree file, `deleted` for a deleted path; two git calls | reads no map |

A rename counts as the old path (a delete) and the new path (an add), so moving code into an excluded folder still counts. Merge commits and `fixup!`, `squash!`, `amend!` commits are skipped. Output of unmet rules goes to stdout; exit 0 clean, 1 unmet, 2 usage, map or git error.

Known limit: during `git commit --amend` the staged diff holds only the new changes, not the amended commit's earlier ones; `range` in a pre-push hook or CI sees the whole commit.

## The new-document question
A rule map goes out of date silently when a new document copies facts from code and nobody adds a rule. With `documents` in the map, the check asks about a document only when all of these hold:
- the change adds it (a rename or an exact move is not new);
- it is a document, not in `records` and not acknowledged;
- it names at least one tracked file that is not a document: a path from the root or from the document's folder, a unique tail of a path, or a file name only one tracked file has, in a code span, a link or plain text. A plain word without a `.` is not read as a file name; untracked files do not count until they are staged;
- no rule's `require` or `require_all` matches it.

It names the document and up to five cited files. Answer by adding a rule, or an `acknowledged` entry with the reason. In `session` mode it is a line of the reminder (exit 1), sent once like the rest of the list. In `commit-msg` and `range` it is printed on stderr and never changes the exit status. pre-commit hides the output of a passing hook: add `verbose: true` to the hook entry to see it at commit time. A file moved without `git mv` and edited at the same time looks new to `session`.

## Audit
`docs_impact.py --map <map> audit [--commits 1000] [--min-count 5] [--min-waived 3] [--limit 10] [--json]` reads the tracked files and one `git log` and writes nothing. Exit 0 also with findings; 2 for a usage, map or git error. Without a `documents` key, `*.md` counts and nothing is a record, so the second list is long: set `records` first.

| Finding | What to do |
| :--- | :--- |
| Map entries (rule globs, acknowledged paths) that match no tracked file | Fix or delete: the target was moved or removed. An `exclude` that guards against future files may stay. |
| Documents that cite code and have no rule, most citations first | Add a rule for those that describe the current state; acknowledge the others. |
| Any-of rules where one `require` entry has not changed although the rule fired `--min-count` times since it last did (waived commits not counted) | Check that document. If it must follow every time, move it to `require_all` or its own rule. |
| Rules waived `--min-waived` times or more | Narrow `when.paths` or add `exclude`. |
| Hint only: a document and a file committed together at least `--min-count` times, in at least half of the file's commits, with no rule linking them | A candidate rule, nothing more. Commits of more than 30 paths and documents changed in more than a tenth of all commits (changelogs, roadmaps) are left out. |

History is read by current path, so a renamed file starts over. The audit sees that a file changed, not which part: a document edited for another reason counts as changed although the passage that matters is still old, so an empty any-of list is no proof that those documents are current. Where every document of a rule must follow, use `require_all`.

## Waiver trailers
```
Docs-impact: none (internal refactor, nothing a reader can see)
Docs-impact: changelog n/a (test helper only, not user-visible)
```
`none` waives every rule of that commit; `<rule-id> n/a` waives one. The reason needs at least 10 characters. A malformed trailer, a short reason or an unknown rule id waives nothing and is reported as a note next to the unmet rules. Use a waiver only when no reader-facing document is affected; say why in the reason.

## Install
1. Copy `assets/docs-impact.example.json` to `.agents/docs-impact.json`; replace the rules with the project's own, then run `python <skill>/scripts/docs_impact.py --map .agents/docs-impact.json check-map`.
2. Commit-msg gate. In `.pre-commit-config.yaml` (use `uv run --no-project python` or the project's Python launcher for `python`):
   ```yaml
   - repo: local
     hooks:
       - id: docs-impact
         name: docs impact
         language: unsupported  # pre-commit 4.4.0 or later; older versions: system
         entry: python .agents/skills/keeping-docs-consistent/scripts/docs_impact.py --map .agents/docs-impact.json commit-msg
         stages: [commit-msg]
         pass_filenames: false
         always_run: true
   ```
   pre-commit appends the message file path as the last argument. Install the hook type with `pre-commit install --hook-type commit-msg`. For pushes and CI add `docs_impact.py --map ... range origin/main..HEAD`.
3. omp reminder. Copy `assets/omp-extension/docs-impact.ts` to `.omp/extensions/docs-impact.ts`. Edit the constants at the top if the map or the pinned skill sit elsewhere (`MAP`, `SCRIPT`, relative to the project root). `DOCS_IMPACT_PYTHON` overrides the Python launcher (for example `uv run --no-project python`). Copy it again after re-pinning the skill.
4. Claude Code reminder. Install the skill for Claude Code (`install.py project <PROJECT> --agent claude|all`, so the script is at `.claude/skills/keeping-docs-consistent/scripts/`) and merge `assets/claude-hook/settings.json` into the project's `.claude/settings.json` (a committed file shared with the team; `.claude/settings.local.json` for one developer). It registers `scripts/docs_impact_claude_hook.py` for `SessionStart` and `Stop` in exec form, by the path under `${CLAUDE_PROJECT_DIR}`. Edits: on Windows use `assets/claude-hook/settings.windows.json` (`"command": "py"`, `"-3"` first in `args`; `python3` is not a Windows launcher and exec form needs a real executable); for a skill installed with `--agent omp` only replace `.claude/skills` by `.agents/skills` in the two paths; `"--map", "<path>"` after the script path when the map is not `.agents/docs-impact.json`. Check by feeding the hook an event by hand: `echo '{"hook_event_name":"Stop","session_id":"t","cwd":"<project>"}' | python3 <skill>/scripts/docs_impact_claude_hook.py --project-dir <project>` prints the list as JSON when a rule is unmet and nothing otherwise.
5. Add the map path and the enforcement points to the adapter ([assets/adapter-template.md](../assets/adapter-template.md)).

## The extension
- `session_start` remembers `HEAD` and a `snapshot` of the uncommitted paths; `/new` and a session switch remember both again and forget the list already sent. The snapshot is kept in memory and passed to `session` on stdin (`--snapshot -`), so no temporary file is written. When it cannot be taken (for example a pinned script that predates the `snapshot` mode) the failure is logged once and every uncommitted change counts, as before.
- `session_stop` (main session only, before the agent settles) runs `docs_impact.py --map <MAP> session --base <HEAD at start> --snapshot -`. Exit 1 returns `{ continue: true, additionalContext }`: the list, then "update these documents with the named skill, or explain in the final reply why a rule does not apply". It never blocks.
- The same list is not sent twice in a session; a changed list is. Exit 0, no git, a missing script, a bad map, any other exit status or the 20 s timeout return nothing (fail open) and are logged once through `pi.logger`.
- Only what the session changed counts: a path that was uncommitted at session start and still has the same content is left out, also when someone committed it meanwhile; a path edited further, a new path and a path deleted since are listed. Known limit: a file that was clean at session start and that another agent edits in the same working tree during the session is still attributed to this session (there is no way to tell without per-agent tracking). The reminder is advisory and the commit-msg hook is the gate.

## The Claude Code hook
- `SessionStart` remembers `HEAD` and the `snapshot` of the uncommitted paths (see `docs_impact.py snapshot`) in a small state file named by a hash of the project and the event's `session_id` (a `resume` or `compact` start keeps the ones already remembered; `startup`, `clear` and `fork` remember the current ones). A state file without a snapshot (an older hook wrote it, or the snapshot failed, with one line on stderr) makes every uncommitted change count, as before. The file lives in `docs-impact/` inside the event's `scratchpad_dir` (a documented common input field, present from Claude Code v2.1.257) or, without one, in a per-user folder `docs-impact-claude-<uid>` of the temporary folder, created with mode 0o700 and refused unless it is a real folder owned by the user and closed to others (files there older than 14 days are deleted). Writes go to a temporary file renamed over the state file, and a link at the state path is ignored, never followed.
- `Stop` (main agent only; a user interrupt fires `Interrupt`, not `Stop`) runs `docs_impact.py --map <MAP> --root <cwd> session --base <HEAD at start> --snapshot -` with the remembered snapshot on stdin, so a session that edits nothing gets no reminder in a tree that was already dirty and `claude -p` returns its answer as the final result. Exit 1 prints `{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": <list and footer>}}` and exits 0: Claude Code documents `additionalContext` of a `Stop` hook as feedback that lets the conversation continue so Claude can act on it, the same as the omp extension's `continue: true`. It does not use `decision: "block"` or exit 2, which are the documented way to prevent Claude from stopping; `additionalContext` is the documented non-error feedback, which is all a reminder needs.
- The same list is not sent twice in a session (the state file keeps it; when the state cannot be saved, a `Stop` with `stop_hook_active` true stays silent instead), and Claude Code stops continuing a turn after 8 consecutive stop-hook continuations anyway. Without a remembered `HEAD` the check starts at the merge base with the map's base branch. No git, a missing script, a bad map, a timeout of 20 s or any other exit status prints nothing, exits 0 and writes one line to stderr (Claude never sees the stderr of a hook that exits 0; it is readable in the debug log): the reminder fails open and the `commit-msg` hook stays the gate.

## The AGENTS.md rule: trigger on the entry command only
The example map has an `agents-entry` rule. AGENTS.md names one task entry command (`just check`, `make check`, a script) and nothing below it (see the writing-agents-md skill, "Growing the file"), so the only change that makes the line wrong is renaming or removing the entry. Point the rule's `paths` at the one file that defines the entry (`/justfile`, `/Makefile` or `/scripts/check.py`: keep the one the project uses) and require `/AGENTS.md`.
- Never trigger it on every tool config change (a new linter, a changed `pyproject.toml`, a hook entry): the entry's definition absorbs those, and a rule that fires on them makes AGENTS.md grow by one line per tool, which is the failure it exists to prevent.
- The map matches paths, not kinds of change, so the rule also fires when the entry file is edited without changing the entry's name. Waive that case with `Docs-impact: agents-entry n/a (entry name unchanged, only its checks changed)`. If the waiver is used often, the entry file holds too much: move the recipes into other files and keep the entry file to the one definition.

## Updating the map
Change the map in the same change as the rule it reflects: a new document that mirrors code, a renamed or moved document (also update the lint rules, see SKILL.md), a retired skill. A rule that fires on every change and is always waived is too broad: narrow `paths` or add `exclude`. A document with no rule has no reminder; add one when it went stale once.
