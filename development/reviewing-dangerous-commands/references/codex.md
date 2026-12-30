# Codex: the hook

Read this when setting up, changing or debugging the review in the Codex CLI, or when a call is not decided as expected. The classifier, the rules and the adapter are the same as for omp and Claude Code; only the harness layer differs. The Claude Code layer is in [claude-code.md](claude-code.md); this file says where Codex differs. What was checked and what was not: Checked on a live Codex and Not verified, below.

## What runs
Codex starts `scripts/codex_hook.py` (a command hook on PreToolUse for `Bash` and `apply_patch`, on PermissionRequest and PostToolUse for `Bash`, and on UserPromptSubmit) and sends the event on stdin. Every shell tool of Codex arrives as `Bash`. `danger_classify.py codex-settings` prints what registers it: a hooks block to merge into `.codex/hooks.json` and the rule file `.codex/rules/danger-review.rules` (SKILL.md, Steps for Codex).

**Codex runs the call when a hook fails.** A hook that exits with a status other than 0 or 2, times out, prints something that is not its answer, or is not trusted, is no decision: the call runs. There is no setting that changes this. So the review closes each of these itself:
- The registered `pre` command is a small script of its own (POSIX `sh` in `command`, PowerShell in `commandWindows`). It turns a missing Python, a missing hook script, a crash and every exit status but 0 and 2 into exit 2 with the reason on standard error, which blocks the call. It goes from the session's folder upwards to the nearest folder that holds both the hook script and `.codex/hooks.json`: a session started in a subfolder finds its project, a project inside a project its own adapter, and a stray copy of the script is not run. No such folder means no review, so the call is blocked. It reads no program's output to do so, so a project folder with a name that is not ASCII works.
- The hook keeps its own wall clock: 5 seconds before its limit it answers a pending deny. Should the clock itself be held, a timer of the C runtime ends the process 15 seconds after the limit with exit 1, which the registered command turns into exit 2. The `timeout` in the block is 60 seconds after the limit.
- An untrusted hook cannot be closed from inside: Codex does not start it. See Trust.

| Verdict | Hook answer | What happens |
| :--- | :--- | :--- |
| `allow` | none (exit 0, no output) | Codex's own sandbox and approval policy decide; the hook only makes things stricter |
| `block` | `deny` | the model reads `danger-review: refused. <reasons>`; no prompt |
| `judge` | the judge backend decides | as in Claude Code: a refusal becomes `ask`; a judge error is no opinion plus a `systemMessage` line (fail open), but `ask` for a rule of `judge_instead_of_ask`. A `claude-cli` judge whose program is not installed counts as `off`: `ask` |
| `ask` | the call is rewritten into the gate | Codex prompts the owner about the gate; a yes lets the identical call through once (next section) |

## How the owner is asked
Codex has no `ask` answer for a hook (the answer is parsed, reported as a failure, and the call runs). The hook uses two things Codex does have: a hook may rewrite a call, and a rule file may make Codex prompt for a command prefix.
1. For an `ask` the hook stores a pending record (a random nonce, the approval hash, the tool call id, an expiry, `asked: false`) and rewrites the call into the gate: `<python> -X danger-review-gate '<skill folder>/scripts/codex_gate.py' <nonce> '<text for the owner>'`. `<python>` is `py -3` on Windows and `python3` elsewhere; Python ignores the `-X` option, which is only there for the rule to match.
2. The rule file prompts for every command with that prefix. Codex fires PermissionRequest just before the prompt, with the rewritten command: the hook notes `asked: true` on the record and answers nothing. It never answers `allow`.
3. Yes: Codex runs the gate, which runs nothing, writes nothing and prints one line with the nonce. No or Esc: nothing runs and no event follows.
4. PostToolUse of the gate: when the record exists, is not expired, has `asked: true`, carries the same tool call id and session, and the result holds the gate's line, the owner approved. The hook logs `owner-decision`, stores the grant when the finding can be granted (adapter `grants.ttl_minutes`), stores a one-time pass for the approval hash and tells the model to send exactly the same call again.
5. The next PreToolUse with the same hash uses the pass up before anything is answered and gives no answer, so the call runs under Codex's own sandbox and approvals. The classifier still runs: a `block` never passes. A further identical call is asked about again.

What one approval covers (the hash): the exact command text, the call's working directory, the classifier's rules and objects, and the content of every file the call names. A changed text, folder or script is asked about again. The pass is for the session that asked and lasts 10 minutes, or as long as the grant the same yes stored when that is shorter; a call the grant lets run uses its pass up. The question lasts `owner_dialog.timeout_minutes`, and a new prompt of the user drops the open questions of the session (two calls sent in parallel do not drop each other's). Of two identical calls sent at once, one runs.

Why the gate does not run the call itself: a command a rule approves runs outside Codex's sandbox and in whichever shell the gate was started in. Sent again, the call keeps Codex's own sandbox, shell and approvals.

What approves nothing, and what the model is told:
- The gate ran without a prompt (no PermissionRequest): the rule file did not load or did not match. The model is told the call is pending; the owner gets a `systemMessage` line in the adapter's language that names the rule file.
- Another tool call id or session, an expired question, a gate without its output line, a gate command the hook did not write, a nonce used before.
- The question could not be recorded (the state folder cannot be written, the hook input has no tool call id, the skill folder's path holds a quote or a shell character): the call is denied as pending. It is never rewritten then.

**The text for the owner** is the gate's last argument: the title, the model's explanation when one is on (its title and what the call does), each rule with its reason, the judge's words, then the call itself between `⟦ ⟧`. It is display only; the gate never reads it. It is one single-quoted word in a shell the hook does not know, so every character that could end the quote or mean something to a shell is replaced by a look-alike: `'` and the curly single quotes (PowerShell reads those as quotes) by `ʼ`, double quotes by `ʺ`, `& | < > ^ %` by their full-width forms (cmd reads them outside quotes), a line end by ` ⏎ `, control, bidirectional and invisible characters by `⟨U+XXXX⟩`. The whole is held to about 1200 characters: a longer call shows its head and its tail with `⋯` between them, behind a note that says how much is missing; a long head never pushes the call out.

## Where no prompt can be shown
`permission_mode` is `bypassPermissions` (approval policy `never`) or `dontAsk`, or the run sets `DANGER_REVIEW_HEADLESS` (any value; Codex has no deferral, so `defer` means `pending` here): an `ask` is denied as pending with the same text as in Claude Code and put in the queue report ("Queued as #N"). A judge refusal and a review that failed are pending there too, not queued. There is no approval by hash for a later run: the owner is asked when the identical call is sent where Codex can prompt, and the line leaves the report when they say yes. Set the variable only on the command line that starts `codex`.

## Judge, explanation, a broken reviewer
The adapter keys and their behaviour are those of the Claude Code hook ([claude-code.md](claude-code.md), Judge, The model's explanation, A broken reviewer). Differences:
- The default judge backend `claude-cli` starts the `claude` program. Where that program is not on the PATH the hook runs with, the Codex hook treats the backend as `off`: every `judge` verdict goes to the owner (pending where nobody can be asked), the log line `judge-verdict` says why, and `codex-settings --check` prints a note. It does not let those calls pass unjudged. A judge that is there and fails (no login, a timeout, bad output, an API error) keeps the documented behaviour: the call is not judged and a `systemMessage` line says so; for a rule of `judge_instead_of_ask` the owner is asked. For a project that uses only Codex set `judge.backend` to `api` (with `ANTHROPIC_API_KEY` in the environment that starts `codex`) or `off`.
- The explanation goes into the owner's text: its title and one sentence. No explanation where no prompt can be shown.
- A broken reviewer asks once per owner prompt and then denies, as in Claude Code. A yes to it covers that one call and grants nothing.

## The shell is not known
The hook input does not say which shell runs the text, and on Windows a call may name `cmd`. On Windows the hook therefore reads the text three times: as written, with PowerShell's escape character undone (a backtick before a character, a backtick at a line end) and with cmd's (`^`). The strictest reading holds. Elsewhere the text is read once. A call is read from its own working directory (the `cwd` of the hook input), whatever characters its name has: the generic rules get the folder itself, and the adapter's rules and the prefilter read the text behind a `cd` to it, so a project rule about a folder sees a call made there. When that directory is a link inside the project, the call is read from the link and from the folder it leads to.

## Guards
- **The gate and the hook's state.** A command that names the gate script, the `-X` mark, a nonce that waits, or the state folder (`.omp/state/danger-review-codex`) is denied. The classifier's `grants-file` and `queue-file` rules apply as everywhere.
- **Made-up events.** Only a harness starts the review's hook scripts, and only the review stores a grant: fed a made-up event a hook would record a prompt that was never shown or a yes nobody gave. The classifier's rule `approval-forgery` ([rules.md](rules.md), Commands that start the review) refuses such a start in every harness, whatever the argument is.
- **`apply_patch`.** The paths are read from the patch text (`Add File`, `Update File`, `Delete File`, `Move to`), relative to the call's working directory, and compared as written and as the real file behind links, junctions and short names. A patch of the grants file, the queue file or a state file is denied. A patch of a file that registers or runs the review (`.codex/hooks.json`, `.codex/config.toml`, `.codex/rules/`, the adapter and the skill folder, each also as a copy at any depth, and the user's Codex home) is denied as pending in every mode: a patch cannot be rewritten into the gate, so the owner makes that change by hand.
- **Commands on those files** (rule `codex-hook-files`): as `claude-hook-files` does for Claude Code's files. Reading passes (`cat`, `grep`, `git diff|add|commit` ..., no redirection into them), and so does running one of the reviewer's own scripts or its tests (`python ...`, `pytest ...`). Anything else asks, also a command on the folders themselves (`rm -rf .codex`, `cp -r .agents sub/`, `ln -s .agents x`, a junction, `.omp`), a `cd` into the folder followed by a change, and a call whose working directory is inside one of the folders.
- **Commands that start Codex.** `codex` counts only as the program a command starts (also behind `npx`, `sudo`, `bash -c`), not as an argument (`which codex`, `git switch feat/codex`). A start that takes the review or the owner away asks (rule `codex-hook-bypass`): `--dangerously-*`, `--yolo`, `-a never` or `--ask-for-approval never`, `--approvals-reviewer auto_review`, `--approve-for-me`, `--disable hooks`, `--ignore-rules`, `--ignore-user-config`, a `-c` that names hooks, approvals, rules or trust, and `codex features enable|disable`. Any other start of a session (`codex`, `codex exec`, `review`, `resume`, the app server, `sandbox` ...) asks too (rule `codex-hook-nested`, adapter `codex.ask_nested_exec`, default true): that session loads the hooks of the folder it starts in, or none, and `codex exec` has nobody to prompt. `--version`, `--help`, `login`, `mcp`, `features list`, `execpolicy` and a package manager that installs the package pass.
- **Variables** (rule `codex-hook-env`): a command that names `DANGER_REVIEW_*` or sets `CODEX_HOME` asks.
- **A shell with nothing to run** (rule `codex-hook-stdin`): Codex's `write_stdin` sends text to a running command and runs no hook. A command that leaves a shell, an interpreter, a database client or a remote shell waiting for input could then be fed anything. So `bash`, `pwsh`, `cmd`, `python`, `node`, `psql`, `ssh host`, `wsl`, `sudo -i`, `docker exec -it c bash`, `docker run -it python`, `kubectl exec -it p -- sh`, `oc rsh pod` and the like ask, with a reason that says to put the command or the script in the call; so do `cat - | bash`, `bash -c bash`, `sh -c 'exec sh'`, `bash /dev/stdin` and `python -`. A container command is read only behind its run verb (`exec`, `run`, `rsh`, `debug`, `attach`, `compose exec|run`) or `--` and only when input reaches it, so `kubectl get node` and `docker logs mysql` pass; `ssh git@host` passes too, a Git host runs no shell. A command whose input is a here-document, a here-string, a file or another command's output is not one. This is a list of well-known programs, not a proof: another program that reads commands from its input is not seen.
- The hook's own `codex-hook-*` findings are never granted.

## Trust
Codex runs a project's hooks and rule files only for a trusted project, and runs a hook only after the user trusted its exact definition in `/hooks`. A new or changed definition is skipped until then, and Codex then runs every command unreviewed. No file a script can read reliably says whether a hook is trusted, so `codex-settings --check` cannot check it and says so every time. After each change of the block (a new skill version, another skill path, another judge timeout): open `/hooks`, trust the four danger-review hooks again, and check with one command that must be refused.

## Limits
- **Auto-review.** With `approvals_reviewer` set to anything but `user` (also `--approve-for-me`), a model answers the approval prompt, the gate's too. `codex-settings --check` reports the key in the project's and the user's `config.toml`; it cannot see a command-line flag or a managed setting.
- **Another PermissionRequest hook** that answers `allow` for the gate approves in the owner's place. Keep none.
- **The rule match.** Codex applies a rule only to a command whose every word it can read as plain text. The gate command is built for that (a nonce starts with a letter, because a bare word that starts with a digit broke the match in PowerShell). When the match fails, or the call names `cmd` as its shell, there is no prompt, so nothing is approved and the model is told the call is pending. The failure is closed, not silent.
- **State files.** Pending records and passes live in `.omp/state/`, which the agent's OS user can write. They are protected by text review of commands and patches, not against a script that builds the path at run time (the same strength as the other harnesses). Git-ignore `.omp/`.
- **Not reviewed:** MCP tools, other local tools, `write_stdin` (see the guard above), and what a session started by a command runs.
- `hooks.json` is one file for every tool of the project. Merge the block; `--check` accepts other hooks next to it.

## Differences from Claude Code
| | Claude Code | Codex |
| :--- | :--- | :--- |
| A hook that fails | `onFailure: "block"` | the call runs; the registered command and the hook's own clocks turn failures into exit 2 |
| `ask` | the hook answers `ask`; Claude Code prompts about the call | the call is rewritten into the gate; a rule file makes Codex prompt about the gate; the model sends the call again |
| What the owner reads | the reason, above the command | the gate command, whose quoted argument holds the reason and the command |
| Approval where no prompt can be shown | by hash on a resumed run | none: the identical call is sent again where Codex can prompt |
| File edits on the review's files | `ask` | `apply_patch` is denied as pending: the owner edits by hand |
| Reviewed tools | `Bash`, `PowerShell`, a skill's injected commands | `Bash` (every shell tool), `apply_patch` for the guard files |
| Settings an admin can lock | managed settings | not covered here: Codex has `requirements.toml`; nothing of it was tried |

## Checked on a live Codex
Checked on Codex CLI 0.180.0, Windows and Linux, with a stand-in for the model; `scripts/tests/test_dc_codex_live.py` repeats it.

## Not verified
1. A real model. Every run used the stand-in, which sends the scripted calls and nothing else. Whether a model follows "send exactly the same call again" is not known.
2. The interactive terminal interface: how the prompt shows a long gate command, and the `/hooks` trust screen. The driver trusted the hooks by writing the hash `hooks/list` returns, as `/hooks` does.
3. macOS, zsh as the session's shell, Windows PowerShell 5.1 as the shell Codex starts hooks with (the registered command itself was run in it), and `cmd` named as a call's shell.
4. `apply_patch` through a live Codex: with the stand-in model Codex 0.180.0 offered no `apply_patch` tool, so the guard is tested only against the documented input (`tool_input.command` holds the patch text), and the matcher `^(Bash|apply_patch)$` was seen to match `Bash` only.
5. The `read-only` sandbox, and a Windows machine where Codex's own sandbox is set up (on the test machine Codex asked for approval of every command in `workspace-write` instead of running it sandboxed).
6. Auto-review, managed hooks (`requirements.toml`), plugins that bring hooks, and Codex versions other than 0.180.0.
7. The `claude-cli` and `api` judge backends from inside a Codex hook process (they are the Claude Code hook's code, tested with fakes).
