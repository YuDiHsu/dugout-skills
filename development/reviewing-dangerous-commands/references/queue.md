# Owner dialog, deferral and the approval queue

Read this when an `ask` is not answered, when setting `owner_dialog` or `queue` in the adapter, or when a report must list what waits.

## No answer is pending, never a refusal
- The owner's dialog has three answers, the first preselected: `Defer, wait for me`, `Yes, run it this once`, `No, refuse it`. Only an explicit No refuses.
- Esc, Defer, no dialog at all (print mode, a subagent) and no answer within `owner_dialog.timeout_minutes` (default 60, 1 to 1440) block the call as **pending**. The reason says so, forbids routing around it with another command or a changed call, and tells the agent to continue independent work and, when none is left, to end its turn and list the call as waiting for approval with the steps behind it. The generic rule: `writing-agents-md`, [agent-rules.md](../../writing-agents-md/references/agent-rules.md).
- The timeout is a race: omp's `ctx.ui.select(title, options, { signal })` has no timeout the extension can tell apart from a No (a timed-out dialog resolves like a cancelled one), so the extension races the dialog against its own timer and aborts the `signal` it passed, which closes the dialog; a late answer is ignored. The handler's own 30-second budget does not run while a dialog is open (omp, extensions: pre-events). Log: `owner-timeout`, decision `pending`.

## The approval queue
- A pending call whose verdict is `ask` is added to the queue file (adapter key `queue.file`, default `.omp/state/danger-review-queue.json`, in the project's git-ignored state folder): id, time, session, tool, the stripped call text (secret-looking values redacted; the hash is of the exact text), reasons, objects, a hash of tool, language and text, and an expiry (`queue.expiry_hours`, default 24, 1 to 720). The agent is told "queued as #N, pending owner". The same call keeps its number. A judge finding raised to `ask` after a refusal is not queued.
- The owner approves in ONE batch dialog (approve all, choose one by one, defer) that the extension shows before the agent's next tool call whenever entries that this session has not shown yet are waiting (the first call of a session shows what earlier sessions and subagents left). Deferred entries are not shown again in that session. Approving is only possible there: the extension calls `queue resolve`, and a call from an agent that names the queue file, runs a `danger_classify.py queue` command other than `queue list`, or uses the `dc_rules` package together with the word queue is refused by the classifier (rule `queue-file`); file tools aimed at the queue file are refused by the extension.
- An approved entry is a one-time grant bound to the hash of the exact call and to its expiry. When the agent runs the identical call again the extension runs `queue consume`, which classifies the call again: it is allowed (with the owner-approved line, log `owner-decision`, detail `approved (queued #N)`) only if the verdict is still `ask`; a `block`, a `judge` or an `allow` never uses an approval, and the entry stays until it expires. A changed character is another call.
- Expired entries are dropped at the next sweep (logged `queue-expired`; the extension tells the owner in a notice).
- `danger_classify.py queue list [--json]` is read-only and allowed: use it for reports and handoffs (what waits, since when, until when).

## Limits
- The guard is text review: code that builds the queue file name at run time is not seen, as with the grants file. The queue holds no secret and an entry is useless for any other call text; the owner reads the call in the dialog before approving.
- Concurrent sessions write the queue file without a lock; a lost update means an entry asks again.
