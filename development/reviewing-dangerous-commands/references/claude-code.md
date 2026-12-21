# Claude Code: the hook

Read this when setting up, changing or debugging the review in Claude Code, or when a call is not decided as expected. The classifier, the rules and the adapter are the same as for omp; only the harness layer differs. The omp side is in [judge-wiring.md](judge-wiring.md) and [queue.md](queue.md).

## What runs
Claude Code starts `scripts/claude_hook.py` (a command hook in exec form on PreToolUse, PreSkillShellCommand, PostToolUse and PostToolUseFailure, with `onFailure: "block"` on the first two) and sends the event on stdin. The hook classifies the command in its own process, so there is one Python start per call, and a call that names none of the words the rules read is not classified (the prefilter of the omp extension). `danger_classify.py claude-settings` prints the settings that register it (SKILL.md, Steps for Claude Code); the hook path in them is the folder the project's skills lock (`.agents/skills.lock.json`) records for the `claude` harness, `.claude/skills/reviewing-dangerous-commands` without one, and the guards below cover every folder the lock records for this skill.

**Minimum version: Claude Code 2.1.332.** `onFailure` needs 2.1.295 (below it a crash, a timeout or a missing `py` lets the call through), a `Bash` matcher sees Monitor commands from 2.1.314, and PreSkillShellCommand needs 2.1.332 (an older version runs a skill's injected commands unreviewed and warns about the unknown event at every start). The deferral procedure below needs 2.1.349. The managed block sets `requiredMinimumVersion`; a project-level install cannot enforce a version, so check `claude --version`.

| Verdict | Hook answer | What the owner and Claude see |
| :--- | :--- | :--- |
| `allow` | none (exit 0, no decision) | Claude Code's own permission settings decide; the hook only makes things stricter. Nothing is skipped: an allow rule, a mode or Claude Code's own checks still apply |
| `block` | `deny` | Claude reads `danger-review: refused. <reasons>`; no prompt |
| `judge` | the judge backend decides | a refusal becomes `ask` (below); an answer under the threshold is no opinion; a judge error is no opinion plus a `systemMessage` line (fail open) |
| `ask` | `ask` | Claude Code's own owner prompt, labelled `[settings]`; an allow rule cannot skip it and the agent cannot answer it |

The reason of an `ask` says the call is pending, not refused, and forbids routing around it: Claude reads it in a `-p` run, where Claude Code denies a prompt nobody can answer, and after a No if Claude Code passes it on. Never lower an `ask` in the adapter to silence a prompt (SKILL.md, Rules).

A skill's injected command (`` !`cmd` `` in a skill file) does not fire PreToolUse; the same handler is registered on PreSkillShellCommand. Nobody can be asked there (Claude Code treats `ask` as a block), so an `ask` is a pending deny with its reason.

While the review runs the hook points its standard output at standard error, so a line printed by the adapter's project hook, or by a program it starts, cannot spoil the one JSON object Claude Code reads (output that is not one JSON object counts as no decision).

## Where no prompt can be shown
Claude Code does not tell a hook whether anybody can answer, so the hook decides from the mode and from variables set by whoever starts `claude`. Set them only on the command line that starts `claude`, never in a shell profile or in the `env` block of a settings file (`claude-settings --check` reports that); a command the agent runs that names `DANGER_REVIEW_` asks the owner.
- `permission_mode` is `dontAsk`, or `bypassPermissions` while the adapter has `claude_code.ask_in_bypass` false (the default; set it true only after the owner's check showed that an `ask` still prompts in that mode): the call is denied as pending with the same text as in omp and, when the classifier or one of the hook's own rules said `ask`, put in the queue report ("Queued as #N"). The file-tool asks and a review that failed are pending denials there too.
- `DANGER_REVIEW_HEADLESS=pending`: the same, for a run nobody watches.
- `DANGER_REVIEW_HEADLESS=defer`, **only on a `claude -p` command line**: the call is deferred. The run ends with `stop_reason: tool_deferred` and `deferred_tool_use` in its JSON result; `claude -p --resume <session_id>` fires the hook again (there is no timeout; Claude Code keeps the session on disk for `cleanupPeriodDays`). In an interactive session Claude Code sends a deferred call through its normal permission flow, so an allow rule or auto mode could run what should have asked: that is why the variable never belongs in a profile. In `bypassPermissions` mode the hook answers a pending deny instead of `defer`; a file-tool ask is a pending deny under either value.
- To approve a deferred or pending call: the owner reads `danger_classify.py queue list` (each line shows the first 12 digits of the approval hash), starts the run or the resume with `DANGER_REVIEW_APPROVE=<hash prefix>` (12 or more hex digits, several separated by commas) and the same `DANGER_REVIEW_HEADLESS`, and the hook answers `allow` for exactly those calls. The hash covers the tool (Bash or PowerShell), the exact text, the classifier's rules and objects and the content of every file the call names, so a call sent through the other tool or naming a script that changed since is not approved. A `block` is never approved. Resume with the permission mode again (`claude -p` does not restore it).
- A call from a subagent (the input has `agent_id`) is asked normally and also put in the queue report, because a background subagent has no prompt; the line leaves the report when the call ran.
- The queue report is as in [queue.md](queue.md): it approves nothing. There is no batch dialog and no in-memory approval; the native prompt on the identical call replaces them.

## Judge
`judge.backend` in the adapter (it is ignored by omp, which uses its own judge role): `claude-cli` (default), `api` or `off`. Both ask the three questions of the omp rule (`judge_questions()` in `dc_rules/judge.py`) with the classifier's context line and the owned scope, and refuse when any answer is at or above `judge.threshold` (default 0.7). Only a `judge` verdict reaches it.
- `claude-cli`: `claude -p` with `--model` (`judge.model`, default `haiku`), `--tools ""` and `--disallowedTools "mcp__*"` (no tools at all), `--max-turns` (`judge.max_turns`, default 1), `--output-format json --json-schema`, `--no-session-persistence` and a replaced system prompt; the call data is piped on stdin. Each judged call starts a second Claude Code process (a few seconds); `claude` must be on the hook's PATH. At `judge.timeout_seconds` the whole process tree is ended (on Windows `claude` may be a `.cmd` shim whose child would otherwise hold the hook until Claude Code's own timeout blocks the call).
- The child gets `DANGER_REVIEW_NESTED=1`. A hook running under that variable asks no judge (so there is no recursion; a `judge` verdict there goes to the owner) and reviews everything else as usual: the variable exempts nothing.
- Login: the child uses the login Claude Code stores on the machine. Claude Code removes `CLAUDE_CODE_OAUTH_TOKEN` from a hook's environment, so in a run authenticated only by that token (CI) the child has no login and the judge fails open on every call. There, use the `api` backend, or put `ANTHROPIC_API_KEY` in the environment.
- `api`: `POST $ANTHROPIC_BASE_URL/v1/messages` (default `https://api.anthropic.com`) with the key from `ANTHROPIC_API_KEY` in the hook's environment, the model named in `judge.model` (required), one forced tool for the answer, standard library only. The key is never logged or put in an error. Prompt text leaves the machine.
- `off`: every `judge` verdict goes to the owner.
- Fail open: a judge that cannot answer (no `claude`, no login, no key, timeout, bad output) lets the call through unjudged, as the omp judge rule does. The hook logs `judge-error` and shows the owner a `systemMessage`. Do not rely on the judge for anything the classifier can decide.
- A refusal is `ask` with the judge's reason. It is not queued, and the owner's Yes in the prompt runs the call; the owner's answer is not remembered (a judge finding is not grantable), so the call is judged again next time.

## Grants and the log
- The hook notes every call it asked about (`.omp/state/danger-review-claude-asked.json`, keyed by tool call id, dropped after a day). When PostToolUse or PostToolUseFailure reports that call (same tool, same text), the owner said yes: the hook logs `owner-decision` (allowed, decided by user), stores the grant for the adapter's `grants.ttl_minutes` and drops the call from the queue report. A call with no note is never recorded as approved, and only the classifier's findings become grants (never the hook's own `claude-hook-*` findings).
- The log is the omp log (`.omp/logs/danger-review.jsonl`): `classified`, `owner-decision`, `queue-enqueued`, plus `judge-verdict` and `judge-error`; `tool` is `bash` or `powershell`. The state folder name `.omp` is shared with omp; git-ignore it.
- Grants, the state file and the queue report are protected by text review of commands and by the file-tool guards; they are not protected against a script that builds the path at run time (same strength as omp).

## Guards
- File tools (the hook matcher includes `Read`, `Edit`, `Write`, `NotebookEdit`, `MultiEdit`, `Glob`, `Grep`): the grants and state files are denied for every tool; the queue file is denied to editors and readable; a path is compared after NTFS stream suffixes, trailing dots and links are undone. An edit of a Claude Code settings file (`.claude/settings.json` or `.claude/settings.local.json` in the project, in a folder below it or in the home folder), the adapter or the reviewer's own files asks the owner. The generated settings also carry `permissions.deny` rules for the three state files.
- Commands on those files (rule `claude-hook-files`): a command that names a settings file (also `managed-settings`), the adapter or the skill folder asks the owner unless it only shows it (`cat`, `grep`, `jq`, `sed` without `-i`, `Get-Content`, `git diff|add|commit|status|log|show` ..., no redirection into it) or runs one of the reviewer's own scripts (`py -3 .../scripts/danger_classify.py ...`, the tests). After a `cd` into one of the folders the rest of the command is read the same way. `git stash` (push form) asks while one of those files has uncommitted or untracked changes. Reason: Claude Code applies an edited settings file to the running session, and a `PermissionRequest` hook added that way would answer the owner's prompts. Not seen: a path built at run time, and a command that changes the files without naming them (`git checkout <commit> -- .`, `git reset --hard`, a reinstall of the skill); only managed settings hold against those.
- Commands that start Claude Code: the classifier's rules `grants-file` and `queue-file` apply as in omp. In addition a command that starts `claude` (by name, by path or through `npx @anthropic-ai/claude-code`) with `--bare`, `--safe-mode`, `--settings`, `--setting-sources`, `--restricted`, `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions` or `--permission-mode bypassPermissions` asks the owner (rule `claude-hook-bypass`), and so does a command that names `DANGER_REVIEW_*`, `CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE`, `CLAUDE_ENV_FILE` or `disableAllHooks` (rule `claude-hook-env`). The flags are looked for up to the end of that command, outside quotes.
- Nested `-p` sessions (rule `claude-hook-nested`, adapter `claude_code.ask_nested_print`, default true): any command that starts `claude -p` or `--print` asks the owner. Such a session loads only the hooks of the folder it starts in (`cd /tmp && claude -p ...` loads none of the project's), and Claude Code announces `--bare`, which loads no hooks, as the future default of `-p`. Set the key false only when hooks come from managed settings and the installed version does not default to bare.

## Managed settings (administrators)
Project hooks live in `.claude/settings.json`, which the agent can change: the guards above ask the owner about the ways the hook can see, and a project-level install can still be switched off by a command it cannot read. Only managed settings hold against that.
1. Put a copy of the skill folder and the adapter where the agent's OS user cannot write (Windows `C:\Program Files\ClaudeCode\` is administrator-only; macOS `/Library/Application Support/ClaudeCode/`; Linux `/etc/claude-code/`; on WSL that folder is user-writable, so use another).
2. `danger_classify.py --root <project> --managed-skill-dir <abs skill folder> --managed-adapter <abs adapter file> claude-settings` prints the block (absolute hook paths, `--adapter`, `allowManagedHooksOnly: true`, `requiredMinimumVersion`). Save it as the managed-settings file of the platform (or a `managed-settings.d/*.json` drop-in). `--check <file>` tells whether a file holds it.
3. Consider `permissions.disableBypassPermissionsMode: "disable"` (then no mode skips the prompt) and `allowManagedPermissionRulesOnly`.
The hook still writes grants, state, queue and log in the project's `.omp/` folder, which the agent can write: managed settings protect the rules and the hook, not those files.

## Differences from omp
| | omp | Claude Code |
| :--- | :--- | :--- |
| Owner prompt | the extension's own dialog (Defer, Yes, No) | Claude Code's prompt (Yes, No); no Defer, no timeout the hook controls |
| Approval after an `ask` | a marker line on the call | none needed: the hook calls the judge itself, and a later check cannot refuse what the owner approved |
| Judge | a `toolInterceptor` rule, the session's judge role | the adapter's backend |
| Batch approval | one dialog at the next prompt | not available: approve the identical call in the native prompt, or by hash on a resume |
| Reviewed tools | `bash`, `eval`; file tools for the guard files | `Bash`, `PowerShell`, a skill's injected commands; file tools for the guard files; Claude Code's own rules and modes apply to every tool |

## Checked on a live Claude Code
Claude Code 2.1.353, Windows, 2026-12-21.
- The hook runs in `claude -p` (this version does not default `-p` to bare): `block` is refused and Claude reads the reason with Claude Code's prefix `PreToolUse:Bash hook error: danger-review: refused. ...`; an `ask` is not run even with `--allowedTools Bash`; an allowed command runs.
- `DANGER_REVIEW_HEADLESS=pending` denies as pending and queues (`Queued as #N`); `defer` ends the run with `stop_reason: tool_deferred`, and `--resume` with `DANGER_REVIEW_APPROVE=<hash prefix>` runs the call; `tool_use_id` is the same before and after the resume.
- Judge `claude-cli`: `--max-turns 1` with `--json-schema` returns the answer (`judge-verdict`), `claude.exe` on PATH starts from the hook, one judged call took about 7 s.
- Interactive `ask`: the prompt waited more than 3 minutes without timing out and offered only Yes and No (no "don't ask again"). After No, Claude Code stops the turn ("Did not run 1 call ... Interrupted · What should Claude do instead?"), so Claude does not act on the refusal in that turn. After Yes the call ran and the log has `owner-decision` allowed.
- `bypassPermissions` mode with `claude_code.ask_in_bypass` true: the hook's `ask` still prompted. The default stays false; set it true for a version you checked.
- Hook start-up with `py -3`: about 200 ms per call (median of 7, run outside Claude Code).

## Not verified
1. Whether `ANTHROPIC_API_KEY` reaches hook processes. It needs a real key; the `claude-cli` judge backend does not need it.
2. Whether managed hooks run inside a `--bare` or `--safe-mode` nested session. This needs an administrator.
3. Whether the `/path` deny rules of the generated block anchor at the project when they sit in a managed-settings file (the hook's own file guard covers those files either way). This needs an administrator.
