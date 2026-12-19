---
name: reviewing-dangerous-commands
description: "Reviews the shell commands and code cells an agent is about to run and sorts each into allow, judge, ask the owner, or block: reads pass anywhere, writes and deletes inside the project's own scope go to a judge model, in a command whose tool the classifier does not model (az, gcloud compute, terraform, an in-house CLI) a weak delete word (delete, remove, --force) goes to the judge and a strong one (destroy, purge, wipe, drop) to the owner, and Secret reads, exec into foreign pods, writes outside the project and clear-cut destruction go to the owner or are refused. Ships an omp extension, a classifier and a generated judge rule, all driven by a per-project adapter that lists what the project owns and protects. Use when setting up or changing command review for an agent, when a read-only oc or kubectl command is wrongly escalated, when a dangerous command slipped through, or when deciding which commands a judge model should see."
---

# Reviewing dangerous commands

A tool decides before the agent runs a command, so the rule does not depend on the agent remembering it. Cheap, certain cases are decided by code; only borderline ones reach a judge model; the owner is asked only for what is theirs to decide.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §2.7, §3.2, §3.5, §4.5.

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

## Steps (omp; other harnesses are future work)
Commands: `python <skill folder>/scripts/danger_classify.py` (`--help` lists them); the rules are in `scripts/dc_rules/`, copied with it. `scripts/test_danger_classify.py` runs all tests and must pass after any change under `scripts/`.
1. Read the adapter. If it is missing, copy `assets/adapter-template.md` to the adapter path and fill it from the project. Success: `danger_classify.py check-adapter` exits 0.
2. Install the pinned skill in the project, then copy `assets/omp-extension/danger-review.ts` to `.omp/extensions/danger-review.ts`. Success: omp lists the extension on the next start.
3. Run `danger_classify.py judge-rule` and merge its `toolInterceptor` block into the project's `.omp/config.yml`. This replaces omp's built-in judge rules for the project. Success: `danger_classify.py --check .omp/config.yml judge-rule` exits 0.
4. Run the tests, then `danger_classify.py explain <command>` on one case each for `allow`, `judge`, `ask`, `block` ([references/judge-wiring.md](references/judge-wiring.md), Smoke cases).
5. Prove the judge ([references/judge-wiring.md](references/judge-wiring.md), Proof to collect): a borderline command makes a recorded judge request, a safe one makes none, a dangerous one is blocked before any judge.
6. After editing the adapter or re-pinning, regenerate the judge rule and repeat step 3's check (a stale rule exits 1); after re-pinning copy the extension again too, since the rule's marker exemptions need it.

## Rules
- Reads are never escalated for being reads; escalate only Secret values or foreign Secrets, and pod access outside owned namespaces. Reason: an over-eager reviewer teaches people to approve without reading.
- Ask the user before lowering any `ask` or `block` rule in the adapter, and before adding to `unknown_tools.allow` (it also silences strong words). An `allow` rule never lifts a `block`.
- Never put credentials in the adapter or the log; the adapter is committed.
- Judge rules fail open. Do not rely on the judge for anything the classifier can decide.
- Never write a `danger-review:` line or copy one from an earlier call; the extension adds and strips them. The owner's Yes is final. A `%load` cell still refused after a Yes: report it to the owner. Mechanism: [references/judge-wiring.md](references/judge-wiring.md); [references/rules.md](references/rules.md), Marker lines.
- After a judge refusal, run the identical command once more unchanged when the owner authorised it or it is needed; the extension asks the owner (Yes runs it, No blocks it). Details: [references/rules.md](references/rules.md), After a judge refusal.
- An `ask` nobody answers (Esc, Defer, no dialog, or no answer within `owner_dialog.timeout_minutes`, default 60) is pending, never a refusal: the call is blocked and queued as #N, and you stop that step and everything that depends on it, never reach the same result by another command or a changed call, continue independent work, and when none is left end the turn and list what waits (`danger_classify.py queue list`). An approval exists only in the extension's memory, given by the owner in its dialog at their next prompt, in the session that queued the call: the queue file is a report that approves nothing, and a call queued by a subagent or an earlier session must be run again in the interactive session to be asked. The generic rule: `writing-agents-md`, the agent-rules reference; details: [references/queue.md](references/queue.md).
- Set `grants.ttl_minutes` only when the owner asks; only the extension writes the grants file. What a grant covers: [references/rules.md](references/rules.md), Grants.
- A pinned copy is never edited in the project; change it upstream or put project facts in the adapter.

## Report back
Adapter path and `check-adapter` result; extension and config paths; the three proofs with log lines and judgment records; test exit status; what was not tested (other harnesses, a judge outage, a live cluster).
