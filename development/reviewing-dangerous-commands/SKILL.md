---
name: reviewing-dangerous-commands
description: "Reviews the shell commands and code cells an agent is about to run and sorts each into allow, judge, ask the owner, or block: reads pass anywhere, writes and deletes inside the project's own scope go to a judge model, in a command whose tool the classifier does not model (az, gcloud compute, terraform, an in-house CLI) a weak delete word (delete, remove, --force) goes to the judge and a strong one (destroy, purge, wipe, drop) to the owner, and Secret reads, exec into foreign pods, writes outside the project and clear-cut destruction go to the owner or are refused. Ships an omp extension, a Claude Code hook, a classifier and a judge rule, all driven by a per-project adapter that lists what the project owns and protects. Use when setting up or changing command review for an agent, when a read-only oc or kubectl command is wrongly escalated, when a dangerous command slipped through, or when deciding which commands a judge model should see."
---

# Reviewing dangerous commands

A tool decides before the agent runs a command, so the rule does not depend on the agent remembering it. Cheap, certain cases are decided by code; only borderline ones reach a judge model; the owner is asked only for what is theirs to decide.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §2.7, §3.2, §3.5, §4.5.

## What this is not
An assistive review layer, not a sandbox or a security boundary (Claude Code's own documentation says the same of its Bash sandbox and of its permission rules).
- It reviews only the tools the harness routes through it. omp: `bash` and `eval` calls (file tools only to guard the review's own files). Claude Code: what the hook matchers cover (`Bash`, `PowerShell`, a skill's injected commands, and file tools for the guard files). Not reviewed: MCP tools, browser tools, file edits elsewhere, subagent tools not routed through the hook, and what another agent session started by a command runs (a nested `claude -p` may load no hooks; starting one asks the owner).
- A project-level install lives in files the agent can change (`.omp/`, `.claude/settings.json`, the adapter): the review asks about the changes it can read, and the agent can still switch it off by a command it cannot read. Only settings the agent's OS user cannot write (Claude Code managed settings) hold.
- The classifier is a static reader of command text; a command built at run time, a script it cannot see or an indirection it does not follow passes ([references/rules.md](references/rules.md), Limits).
- The judge fails open: an unreachable judge, a failed request or a timeout lets the call through (omp also with no judge model configured; in Claude Code a judge switched `off` sends those calls to the owner).
- It complements and never replaces least-privilege credentials, RBAC and OS permissions, managed settings and isolation (a container or VM). For anything high-risk those must exist outside the agent.

## Project adapter
First read the adapter (default `.agents/adapters/reviewing-dangerous-commands/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the project (manifests, deploy scripts, branch protection, storage configuration); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a name or a path. Without an adapter nothing is owned: every write outside the project folder goes to the owner and reads still pass.

Needs from the adapter (template `assets/adapter-template.md`, worked example `assets/adapter-example.md`): the owner, the owned and protected scopes, project rules and the optional keys; the list and what each key does: [references/rules.md](references/rules.md), Adapter keys.

## Decisions
| Decision | Meaning | Who decides |
| :--- | :--- | :--- |
| `allow` | reads (any namespace, `-A`, cluster-scoped kinds); temp and scratch folders; deleting a branch git proves is merged into a protected branch | nobody, no judge call |
| `judge` | a write or delete inside the project's own scope; a weak delete word (`delete`, `remove`, `reset`, `--force`, ...) in a tool the classifier does not model | the harness's judge model |
| `ask` | Secret reads outside owned namespaces or of Secret values; exec, rsh, cp, port-forward, attach into foreign pods; writes outside owned scope; cluster-scoped writes; protected objects; a strong delete word (`destroy`, `purge`, `wipe`, `drop`, ...) in a tool the classifier does not model | the owner |
| `block` | force-push to or deleting a protected branch, `delete -A`, removing the root or home folder, a project `block` rule, a forged `danger-review:` marker line, a text that names the grants file, a command that may write the queue file | nobody, refused |

The most severe decision found anywhere in a command wins. Redirections and wrappers (`timeout`, `nice`, `env`, ...) are not the tool: the command they run is reviewed; a delete word counts in verb position only; Python code and quoted JSON are read as code and data; `--dry-run` is a read. Full rules and word lists: [references/rules.md](references/rules.md); read it when a decision surprises you or a rule needs adding.

## Steps (omp)
Commands: `python <skill folder>/scripts/danger_classify.py` (`--help` lists them); the rules are in `scripts/dc_rules/`, copied with it. `scripts/test_danger_classify.py` runs all tests and must pass after any change under `scripts/`.
1. Read the adapter. If it is missing, copy `assets/adapter-template.md` to the adapter path and fill it from the project. Success: `danger_classify.py check-adapter` exits 0.
2. Install the pinned skill in the project, then copy `assets/omp-extension/danger-review.ts` to `.omp/extensions/danger-review.ts`. Success: omp lists the extension on the next start.
3. Run `danger_classify.py judge-rule` and merge its `toolInterceptor` block into the project's `.omp/config.yml`. This replaces omp's built-in judge rules for the project. Success: `danger_classify.py --check .omp/config.yml judge-rule` exits 0.
4. Run the tests, then `danger_classify.py explain <command>` on one case each for `allow`, `judge`, `ask`, `block` ([references/judge-wiring.md](references/judge-wiring.md), Smoke cases).
5. Prove the judge ([references/judge-wiring.md](references/judge-wiring.md), Proof to collect): a borderline command makes a recorded judge request, a safe one makes none, a dangerous one is blocked before any judge.
6. After editing the adapter or re-pinning, regenerate the judge rule and repeat step 3's check (a stale rule exits 1); after re-pinning copy the extension again too, since the rule's marker exemptions need it.

## Steps (Claude Code)
The same classifier and adapter; the harness layer is `scripts/claude_hook.py`, described in [references/claude-code.md](references/claude-code.md) (read it for what each verdict becomes, the headless and managed-settings procedures, what was checked on a live Claude Code, and what is not verified). Needs Claude Code 2.1.332 or later: on an older version a failing hook lets calls through.
1. Read the adapter (step 1 above). Add `judge` (`backend`: `claude-cli`, the default, `api` with `model` named, or `off`) and, only after the owner's check, the `claude_code` keys. Success: `check-adapter` exits 0.
2. Install the skill for Claude Code (`install.py project <project> --agent claude`, or `omp,claude`, or `all`), so the script is at `.claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py` (the folder the skills lock records for the `claude` harness).
3. Run `danger_classify.py claude-settings` (options before the command; `--platform windows` writes `py -3`; the hook path comes from the skills lock) and merge its `hooks` and `permissions.deny` into `.claude/settings.json`. For a project the agent must not be able to change, use the managed form in references/claude-code.md. Success: `danger_classify.py --check .claude/settings.json claude-settings` exits 0.
4. Run the tests and `explain` on one case per decision (step 4 above). Then feed the hook one fake event per decision (`claude_hook.py pre < event.json`, the input shape is in `tests/dc_claudelib.py`): `deny` for a block, `ask` for an ask, no output for an allow.
5. After editing the adapter or re-pinning, run the `--check` of step 3 again.

## Rules
- Reads are never escalated for being reads; escalate only Secret values or foreign Secrets, and pod access outside owned namespaces. Reason: an over-eager reviewer teaches people to approve without reading.
- Ask the user before lowering any `ask` or `block` rule in the adapter, and before adding to `unknown_tools.allow` (it also silences strong words). An `allow` rule never lifts a `block`.
- Never put credentials in the adapter or the log; the adapter is committed.
- Judge rules fail open (the Claude Code judge too). Do not rely on the judge for anything the classifier can decide.
- Never write a `danger-review:` line or copy one from an earlier call; the extension adds and strips them. The owner's Yes is final. A `%load` cell still refused after a Yes: report it to the owner. Mechanism: [references/judge-wiring.md](references/judge-wiring.md); [references/rules.md](references/rules.md), Marker lines.
- After a judge refusal, run the identical command once more unchanged when the owner authorised it or it is needed; the extension asks the owner (Yes runs it, No blocks it). Details: [references/rules.md](references/rules.md), After a judge refusal.
- An `ask` nobody answers (Esc, Defer, no dialog, or no answer within `owner_dialog.timeout_minutes`, default 60) is pending, never a refusal: the call is blocked and queued as #N, and you stop that step and everything that depends on it, never reach the same result by another command or a changed call, continue independent work, and when none is left end the turn and list what waits (`danger_classify.py queue list`). An approval exists only in the extension's memory, given by the owner in its dialog at their next prompt, in the session that queued the call: the queue file is a report that approves nothing, and a call queued by a subagent or an earlier session must be run again in the interactive session to be asked. The generic rule: `writing-agents-md`, the agent-rules reference; details: [references/queue.md](references/queue.md).
- A denial that says the review itself is broken: repair it (`check-adapter`, then edit the adapter or the hook; those commands run while the adapter is broken), do not route around it, and if you cannot, end the turn and list the call as waiting. The owner is asked once per error, not once per command ([references/queue.md](references/queue.md)).
- Claude Code: an `ask` is Claude Code's own owner prompt and a denial that says pending means the same as above. Never get a call through by setting `DANGER_REVIEW_*`, starting another `claude` session, or changing `.claude/settings.json`, the adapter, the skill folder or the grants, queue and state files, by a file tool or a command; the hook asks the owner about each of these. Approval after a deferred run is the owner's, by call hash ([references/claude-code.md](references/claude-code.md)).
- Set `grants.ttl_minutes` only when the owner asks; only the extension writes the grants file. It also lets the owner widen one Yes to a named scope (omp). What a grant covers: [references/rules.md](references/rules.md), Grants.
- Give `rm` literal paths where you can. A variable assigned once from `mktemp` in the same call, chained with `&&`, also passes; other variables go to the judge.
- A pinned copy is never edited in the project; change it upstream or put project facts in the adapter.

## Report back
Adapter path and `check-adapter` result; extension or hook and config paths; the three proofs with log lines and judgment records (omp) or the fake-event answers (Claude Code); test exit status; what was not tested (other harnesses, a live Claude Code session, a judge outage, a live cluster).
