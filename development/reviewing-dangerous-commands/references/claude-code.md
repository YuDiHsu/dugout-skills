# Claude Code: the hook

Read this when setting up, changing or debugging the review in Claude Code, or when a call is not decided as expected. The classifier, the rules and the adapter are the same as for omp; only the harness layer differs. The omp side is in [judge-wiring.md](judge-wiring.md) and [queue.md](queue.md).

## What runs
Claude Code starts `scripts/claude_hook.py` (a PreToolUse, PostToolUse and PostToolUseFailure command hook in exec form, `onFailure: "block"` on PreToolUse) and sends the event on stdin. The hook classifies the command in its own process, so there is one Python start per call, and a call that names none of the words the rules read is not classified (the prefilter of the omp extension). `danger_classify.py claude-settings` prints the settings that register it (SKILL.md, Steps for Claude Code).

| Verdict | Hook answer | What the owner and Claude see |
| :--- | :--- | :--- |
| `allow` | none (exit 0, no decision) | Claude Code's own permission settings decide; the hook only makes things stricter. Nothing is skipped: an allow rule, a mode or Claude Code's own checks still apply |
| `block` | `deny` | Claude reads `danger-review: refused. <reasons>`; no prompt |
| `judge` | the judge backend decides | a refusal becomes `ask` (below); an answer under the threshold is no opinion; a judge error is no opinion plus a `systemMessage` line (fail open) |
| `ask` | `ask` | Claude Code's own owner prompt, labelled `[settings]`; an allow rule cannot skip it and the agent cannot answer it |

The reason of an `ask` says the call is pending, not refused, and forbids routing around it: Claude reads it in a `-p` run, where Claude Code denies a prompt nobody can answer, and after a No if Claude Code passes it on. Never lower an `ask` in the adapter to silence a prompt (SKILL.md, Rules).

## Where no prompt can be shown
Claude Code does not tell a hook whether anybody can answer, so the hook decides from the mode and from two variables set by whoever starts `claude` (a command the agent runs cannot change them; the classifier refuses a command that names `DANGER_REVIEW_`).
- `permission_mode` is `dontAsk`, or `bypassPermissions` while the adapter has `claude_code.ask_in_bypass` false (the default; set it true only after the owner's check showed that an `ask` still prompts in that mode): the call is denied as pending with the same text as in omp and, when the classifier itself said `ask`, put in the queue report ("Queued as #N").
- `DANGER_REVIEW_HEADLESS=pending`: the same, for a run nobody watches.
- `DANGER_REVIEW_HEADLESS=defer` with `claude -p`: the call is deferred. The run ends with `stop_reason: tool_deferred` and `deferred_tool_use` in its JSON result; `claude -p --resume <session_id>` fires the hook again (there is no timeout; Claude Code keeps the session on disk for `cleanupPeriodDays`). To approve: the owner reads `danger_classify.py queue list` (each line shows the first 12 digits of the call hash), starts the resume with `DANGER_REVIEW_APPROVE=<hash prefix>` (12 or more hex digits, several separated by commas) and the same `DANGER_REVIEW_HEADLESS=defer`, and the hook answers `allow` for exactly those calls. A `block` is never approved. Resume with the permission mode again (`claude -p` does not restore it).
- A call from a subagent (the input has `agent_id`) is asked normally and also put in the queue report, because a background subagent has no prompt; the line leaves the report when the call ran.
- The queue report is as in [queue.md](queue.md): it approves nothing. There is no batch dialog and no in-memory approval; the native prompt on the identical call replaces them.

## Judge
`judge.backend` in the adapter (it is ignored by omp, which uses its own judge role): `claude-cli` (default), `api` or `off`. Both ask the three questions of the omp rule (`judge_questions()` in `dc_rules/judge.py`) with the classifier's context line and the owned scope, and refuse when any answer is at or above `judge.threshold` (default 0.7). Only a `judge` verdict reaches it.
- `claude-cli`: `claude -p` with `--model` (`judge.model`, default `haiku`), `--tools ""`, `--max-turns` (`judge.max_turns`, default 1), `--output-format json --json-schema`, `--no-session-persistence` and a replaced system prompt; the call data is piped on stdin. The child gets `DANGER_REVIEW_NESTED=1`, so its own hook exits at once. It uses the owner's login; each judged call starts a second Claude Code process (a few seconds). `claude` must be on the hook's PATH.
- `api`: `POST $ANTHROPIC_BASE_URL/v1/messages` (default `https://api.anthropic.com`) with the key from `ANTHROPIC_API_KEY` in the hook's environment, the model named in `judge.model` (required), one forced tool for the answer, standard library only. The key is never logged or put in an error. Prompt text leaves the machine; a subscription login does not provide the key (Claude Code scrubs its token from hooks).
- `off`: every `judge` verdict goes to the owner.
- Fail open: a judge that cannot answer (no `claude`, no key, timeout, bad output) lets the call through unjudged, as the omp judge rule does. The hook logs `judge-error` and shows the owner a `systemMessage`. Do not rely on the judge for anything the classifier can decide.
- A refusal is `ask` with the judge's reason. It is not queued, and the owner's Yes in the prompt runs the call; the owner's answer is not remembered (a judge finding is not grantable), so the call is judged again next time.

## Grants and the log
- The hook notes every call it asked about (`.omp/state/danger-review-claude-asked.json`, keyed by tool call id, dropped after a day). When PostToolUse or PostToolUseFailure reports that call, the owner said yes: the hook logs `owner-decision` (allowed, decided by user), stores the grant for the adapter's `grants.ttl_minutes` and drops the call from the queue report. A call with no note is never recorded as approved.
- The log is the omp log (`.omp/logs/danger-review.jsonl`): `classified`, `owner-decision`, `queue-enqueued`, plus `judge-verdict` and `judge-error`. The state folder name `.omp` is shared with omp; git-ignore it.
- Grants, the state file and the queue report are protected by text review of commands and by the file-tool guards; they are not protected against a script that builds the path at run time (same strength as omp).

## Guards
- File tools (the hook matcher includes `Read`, `Edit`, `Write`, `NotebookEdit`, `MultiEdit`, `Glob`, `Grep`): the grants and state files are denied for every tool; the queue file is denied to editors and readable; a path is compared after NTFS stream suffixes, trailing dots and links are undone. An edit of `.claude/settings.json`, `.claude/settings.local.json`, the adapter or the reviewer's own files asks the owner. The generated settings also carry `permissions.deny` rules for the three state files.
- Commands: the classifier's rules `grants-file` and `queue-file` apply as in omp. In addition a command that starts `claude` with `--bare`, `--safe-mode`, `--settings`, `--setting-sources`, `--restricted`, `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions` or `--permission-mode bypassPermissions`, or that names `DANGER_REVIEW_*`, `CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE`, `CLAUDE_ENV_FILE` or `disableAllHooks`, asks the owner (rules `claude-hook-bypass`, `claude-hook-env`), because such a session loads no project hooks or skips the checks. A command built at run time is not seen.

## Managed settings (administrators)
Project hooks live in `.claude/settings.json`, which the agent can edit (default mode prompts on that write, `bypassPermissions` does not). Only managed settings hold against that.
1. Put a copy of the skill folder and the adapter where the agent's OS user cannot write (Windows `C:\Program Files\ClaudeCode\` is administrator-only; macOS `/Library/Application Support/ClaudeCode/`; Linux `/etc/claude-code/`; on WSL that folder is user-writable, so use another).
2. `danger_classify.py --root <project> --managed-skill-dir <abs skill folder> --managed-adapter <abs adapter file> claude-settings` prints the block (absolute hook paths, `--adapter`, `allowManagedHooksOnly: true`). Save it as the managed-settings file of the platform (or a `managed-settings.d/*.json` drop-in). `--check <file>` tells whether a file holds it.
3. Consider `permissions.disableBypassPermissionsMode: "disable"` (then no mode skips the prompt) and `allowManagedPermissionRulesOnly`.
The hook still writes grants, state, queue and log in the project's `.omp/` folder, which the agent can write: managed settings protect the rules and the hook, not those files. A managed hook runs in a nested `claude` session too; the judge's child is exempt through `DANGER_REVIEW_NESTED`.

## Differences from omp
| | omp | Claude Code |
| :--- | :--- | :--- |
| Owner prompt | the extension's own dialog (Defer, Yes, No) | Claude Code's prompt (Yes, No); no Defer, no timeout the hook controls |
| Approval after an `ask` | a marker line on the call | none needed: the hook calls the judge itself, and a later check cannot refuse what the owner approved |
| Judge | a `toolInterceptor` rule, the session's judge role | the adapter's backend |
| Batch approval | one dialog at the next prompt | not available: approve the identical call in the native prompt, or by hash on a resume |
| Reviewed tools | `bash`, `eval`; file tools for the guard files | `Bash`, `PowerShell`; file tools for the guard files; Claude Code's own rules and modes apply to every tool |

## Not verified against a live Claude Code
Facts below come from the documentation; the owner confirms them once and records the result here.
1. Whether an interactive `ask` waits without a time limit, and what Claude sees after a No.
2. Whether a hook `ask` still prompts in `bypassPermissions` mode (`claude_code.ask_in_bypass`), and whether a hook-forced prompt offers "don't ask again".
3. Whether `ANTHROPIC_API_KEY` reaches hook processes under the owner's login.
4. Whether `--max-turns 1` with `--json-schema` returns `structured_output` (else raise `judge.max_turns`), and whether `claude` found by `which` runs from a hook on Windows (`claude.exe` or an npm `.cmd` shim).
5. Whether managed hooks run inside a `--bare` or `--safe-mode` nested session.
6. The hook's start-up latency on Windows with `py -3`.
7. Whether `tool_use_id` is the same when a deferred call is resumed (the approval uses the call hash, so this only matters for the state note).
