# Owner dialog, deferral and the pending queue

Read this when an `ask` is not answered, when setting `owner_dialog` or `queue` in the adapter, or when a report must list what waits.

## No answer is pending, never a refusal
- The owner's dialog has three answers, the first preselected: `Defer, wait for me`, `Yes, run it this once`, `No, refuse it`. Only an explicit No refuses.
- Defer, Esc, a dialog that fails, no dialog at all (print mode, a subagent) and no answer within `owner_dialog.timeout_minutes` (default 60, 1 to 1440) block the call as **pending**. The reason says so, forbids routing around it with another command or a changed call, and tells the agent to continue independent work and, when none is left, to end its turn and list the call as waiting for approval with the steps behind it. The generic rule: `writing-agents-md`, [agent-rules.md](../../writing-agents-md/references/agent-rules.md).
- The timeout is a race: omp's `ctx.ui.select(title, options, { signal })` has no timeout the extension can tell apart from a No (a timed-out dialog resolves like a cancelled one), so the extension races the dialog against its own timer and aborts the `signal` it passed, which closes the dialog; a late answer is ignored. The handler's own 30-second budget does not run while a dialog is open (omp, extensions: pre-events).
- Log, decision `pending` each time: `owner-decision` with `decided_by: user` (Defer), `nobody` (dismissed), `dialog-error` (the dialog failed) or `no-dialog`; `owner-timeout` for the timeout.

## Where an approval lives
An approval exists only in the memory of the extension, in the session that queued the call and showed it to the owner. Nothing on disk is approval state, so nothing an agent can write approves a call.
- The extension keeps its own copy of every call its session queued (the exact text, the reasons, what the approval is bound to). The batch dialog shows that copy, never the file.
- The queue file (`queue.file`, default `.omp/state/danger-review-queue.json`, in the project's git-ignored state folder) is a report written next to it, for `queue list` and handoffs: id, time, session, tool, the call text (secret-looking values redacted), line count, reasons, rules, objects, a hash of the call, expiry (`queue.expiry_hours`, default 24, 1 to 720). It has no approved state and no queue command approves. Changing it can add or drop a line of the report; it cannot run a call.
- Each session has its own memory: child sessions reuse the extension's factory but bind fresh registrations (omp docs, extensions), and a worker-hosted subagent loads the extension again. When the session ends, its approvals are gone and the calls ask again.

## The flow
1. A pending call whose verdict is `ask` is written to the report and the agent is told "queued as #N". The same call keeps its number. A judge finding raised to `ask` after a refusal, and a classifier that failed, are not queued.
2. When the owner is there (they submit a prompt, or the session starts), the extension offers the calls **this session** queued and the owner has not answered, in ONE batch dialog: `Defer, wait for me` (preselected), `Approve all (N)`, `Choose one by one`. The dialog has a short timeout (60 seconds; 5 minutes per call when choosing); unanswered, it comes again at the next prompt. It is never opened before a tool call, so the agent's independent work does not wait.
3. `Approve all` is offered only when every call is shown whole: one line of at most 300 characters, one finding, one object. The listing gives each call's line count and every reason. Otherwise only `Choose one by one` is offered, which shows each call in full (up to 4000 characters, with its length).
4. A call the owner deferred (in its own dialog or in the batch) is not offered again by itself in that session; running the identical call again asks.
5. An approval is used once, when the identical call (tool, language, text) comes again in that session, and only if the classifier still answers `ask` with the same rules and objects and the files the call names are unchanged (the classifier hashes every existing file the text names: the file of `%load`, a script, a manifest). Otherwise the approval is dropped, the reason says why, and the owner is asked again. A `block` never passes. Log: `owner-decision`, `approved in the batch dialog (queued #N), used once`; `approval-void` when it did not apply.
6. An explicit Yes or No to a call, in any dialog, takes it out of the report and out of memory.

## Lines from another session
A line that another session wrote (an earlier one, a subagent's, a print-mode run) cannot be approved from the file. The extension tells the owner once ("N call(s) wait from an earlier session or a subagent ... you are asked when the agent runs the identical call again in this session"). So a subagent's queued call is approved only after the main agent runs the identical call in the interactive session; the approval then belongs to that session, which runs it. A session without a dialog says so in its reason: nothing can be approved in it.

## Reading the report
`danger_classify.py queue list [--json]` is read-only: use it for reports and handoffs (what waits, since when, until when). Reading the file with `cat`, `grep`, `jq` or a read tool passes too. Rule `queue-file` refuses only what may write the report: a `danger_classify.py queue` command other than `list` (`add`, `remove` and `sweep` are the extension's), a code cell that names the file, and a shell command that names it and is not a plain reader. File tools other than readers are refused by the extension, also through an NTFS stream suffix, trailing dots or a short name. Expired lines are dropped at the next sweep (logged `queue-expired`; the owner gets a notice).

## Limits
- The write guard on the report is text review: a command that builds the file name at run time is not seen. That costs a line of the report, nothing more.
- The log is written through the classifier's `log` command, which an agent could also run: a log line is a record, not proof of an approval.
- A file a call names by a path relative to a folder it `cd`s into, or builds at run time, is not bound; the call text, rules and objects still are.
- Concurrent sessions write the report without a lock; a lost update drops a line of the report.
- The dialogs at `input` and `session_start` follow omp's documented events; they were tested with a fake host, not in a live omp session.
