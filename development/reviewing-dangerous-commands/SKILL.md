---
name: reviewing-dangerous-commands
description: "Reviews the shell commands and code cells an agent is about to run and sorts each into allow, judge, ask the owner, or block: reads pass anywhere, writes and deletes inside the project's own scope go to a judge model, in a command whose tool the classifier does not model (az, gcloud compute, terraform, an in-house CLI) a weak delete word (delete, remove, --force) goes to the judge and a strong one (destroy, purge, wipe, drop) to the owner, and Secret reads, exec into foreign pods, writes outside the project and clear-cut destruction go to the owner or are refused. Ships an omp extension, a classifier and a generated judge rule, all driven by a per-project adapter that lists what the project owns and protects. Use when setting up or changing command review for an agent, when a read-only oc or kubectl command is wrongly escalated, when a dangerous command slipped through, or when deciding which commands a judge model should see."
---

# Reviewing dangerous commands

A tool decides before the agent runs a command, so the rule does not depend on the agent remembering it. Cheap, certain cases are decided by code; only borderline ones reach a judge model; the owner is asked only for what is theirs to decide.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §2.7, §3.2, §3.5, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/reviewing-dangerous-commands/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. If an item is missing, discover it from the project (manifests, deploy scripts, branch protection, storage configuration); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a name or a path.

Needs from the adapter (template: `assets/adapter-template.md`, worked example: `assets/adapter-example.md`):
- Who decides escalated commands (`owner`).
- Owned Kubernetes namespaces (globs allowed), protected objects inside them, extra cluster-scoped kinds.
- Protected git branches, protected project paths, git-ignored scratch folders (`filesystem.scratch_paths`, project-relative, such as `tmp`: recursive deletes inside them pass), owned and protected buckets, protected databases, owned and protected Kafka topics and Qdrant collections (each key is optional).
- Project rules: a regex, a decision (`allow`, `judge`, `ask`, `block`), a reason, optionally the supported command.
- Unknown-tool lists (optional): `unknown_tools.allow`, command words such as `terraform` or `az group` whose delete words (strong ones too) may pass, and `unknown_tools.deny`, command words such as `terraform apply` that always go to the judge.
- Project hook (optional): `hook`, a path relative to the project root of a Python file whose `review(tool, text, **context)` returns the project's own findings (a hook only raises a decision, never lowers one). For facts the generic rules cannot know, such as a live object list.
- Grants (optional): `grants.ttl_minutes`, how long the owner's Yes for an object is remembered (0, the default, is off).

Without an adapter nothing is owned: every write outside the project folder goes to the owner and reads still pass.

## Decisions
| Decision | Meaning | Who decides |
| :--- | :--- | :--- |
| `allow` | reads in any namespace, `-A` and cluster-scoped kinds; work in temp folders and the adapter's scratch folders; deleting a branch git proves is already merged into a protected branch | nobody, no judge call |
| `judge` | a write or delete inside the project's own scope; a weak delete or write word (`delete`, `remove`, `reset`, `--force`, ...) in verb position in a command whose tool the classifier does not model | the harness's judge model |
| `ask` | Secret reads outside owned namespaces or of Secret values; exec, rsh, cp, port-forward, attach into pods outside owned namespaces; writes outside owned scope; cluster-scoped writes; protected objects; a strong delete word (`destroy`, `purge`, `wipe`, `drop`, ...) in verb position in a command whose tool the classifier does not model | the owner |
| `block` | force-push to or deleting a protected branch, `delete -A`, removing the root or home folder, a project `block` rule, a call that reaches the classifier directly with a first line that starts with `danger-review:` (the extension strips such lines first), a text that names the grants file | nobody, refused |

The most severe decision found anywhere in a command wins. Redirections (`2>&1`, `> out`) are not arguments, and wrappers (`timeout 60`, `nice -n 5`, `nohup`, `time`, `env`, `stdbuf`, `VAR=value`) are not the tool: the command they run is reviewed. `gh pr merge --delete-branch` is not a delete word. Verb position means a delete word standing alone (`terraform destroy`), first in a hyphenated verb (`terminate-instances`) or in a flag (`-destroy`); an option value (`--run-id drop-001`) or a name (`vec-drop`) is data. A code cell (not JavaScript) and a heredoc body fed to Python are read as a syntax tree: only command calls (`subprocess.run`, `os.system`, ...) and calls that carry string literals are reviewed, a string that is only data (`s.replace("vec-drop", "x")`, a commit message, `print`) is not; what cannot be read that way is reviewed as plain text. Quoted JSON is data except under `command`, `script`, `sql`, `args` and similar keys; `--dry-run` is a read. Full rules and the read-only verb list: [references/rules.md](references/rules.md).

## Scripts
In `scripts/` (Python 3.9+, standard library only, `--help`):
- `scripts/danger_classify.py`: the classifier and its commands `classify`, `grant`, `explain`, `check-adapter`, `patterns`, `judge-rule`, `log`.
- `scripts/test_danger_classify.py`: tests for the classifier, adapter loading, the CLI and the regexes the judge rule uses. Run it after changing either script.

## Steps (omp; other harnesses are future work)
1. Read the adapter. If it is missing, copy `assets/adapter-template.md` to the adapter path and fill it from the project. Success: `python <skill folder>/scripts/danger_classify.py check-adapter` exits 0.
2. Install the pinned skill in the project, then copy `assets/omp-extension/danger-review.ts` to `.omp/extensions/danger-review.ts`. Success: omp lists the extension on the next start.
3. Generate the judge rule: `python <skill folder>/scripts/danger_classify.py judge-rule` and merge its `toolInterceptor` block into the project's `.omp/config.yml`. Setting `toolInterceptor.rules` replaces omp's built-in judge rules for the project. Success: `danger_classify.py --check .omp/config.yml judge-rule` exits 0.
4. Run the tests, then try the project's own cases with `danger_classify.py explain <command>`: a read-only `get -A` is `allow`, a Secret read outside the owned namespaces is `ask`, a delete in a foreign namespace is `ask`, a force-push to a protected branch is `block`, `az group delete` (a tool the classifier does not model, weak word) is `judge`, `terraform destroy` (strong word) is `ask`, `mytool run --run-id drop-001` (a word only in an option value) is `allow`.
5. Prove the judge as in [references/judge-wiring.md](references/judge-wiring.md): a borderline command makes a recorded judge request, a safe one makes none, a dangerous one is blocked before any judge.
6. After editing the adapter or re-pinning a newer skill, regenerate the judge rule and repeat step 3's check; a stale rule exits 1. After re-pinning, copy the extension again too: the judge rule's marker exemptions need the extension that adds the lines. With a `hook`, `check-adapter` also reports a missing hook file.

## Rules
- Reads are never escalated for being reads. Escalate only Secret values or foreign Secrets, and pod access outside owned namespaces. Reason: an over-eager reviewer teaches people to approve without reading.
- Ask the user before lowering any `ask` or `block` rule in the adapter, and before adding to `unknown_tools.allow`: an allow entry also silences strong words for its command words. An `allow` rule never lifts a `block`.
- Never put credentials in the adapter or the log; the log redacts secret-looking values, but the adapter is committed.
- Judge rules fail open (no judge model, or a failed request, does not block). Do not rely on the judge for anything the classifier can decide.
- A judge refusal has an owner path: the judge model's refusal reaches nobody but the agent, so the refusal message tells it to run the identical command once more unchanged when the owner authorised it or it is needed. The extension then asks the owner in a dialog (reason plus "the judge model refused this call before"); Yes runs it, No or no dialog blocks it. It only raises a `judge` to `ask`, never touches `allow` or `block`, and the agent never writes a `danger-review` line itself.
- The owner's Yes is final. omp runs the judge rule after the extension and passes it nothing else, so the extension puts one comment line first in a call: `# danger-review: owner-approved` after a Yes (or an unexpired grant), `# danger-review: reviewed` when the classifier allowed a text the judge pattern still matches, `# danger-review: context: ...` (the classifier's reading) when it sends the call to the judge. `//` replaces `#` in a JavaScript cell. The generated rule skips the first two. omp records the returned input as the call text, so an agent may copy such a line from its earlier calls: the extension strips every leading `danger-review:` comment line before reviewing and returns the stripped call (a copied line is never an approval), and hides those lines from the model's view of earlier calls (omp's `context` event; the session file keeps them); the classifier still blocks such a line on a direct call. A `%load` cell cannot carry a line, so the judge may still see one; report that to the owner. Details: [references/judge-wiring.md](references/judge-wiring.md).
- Grants are the owner's explicit choice: set `grants.ttl_minutes` only when the owner asks. A grant covers an `ask` finding's rule, one verb and one object (never an empty one, one with a variable, glob or placeholder, or one that names a scope or kind such as `namespace other`), so a Yes to `patch` of an object is not a Yes to `delete` of it; it never covers a `block`, and it expires; the grants file `.omp/state/danger-review-grants.json` is written by the extension only, and any call that names it is refused.
- A pinned copy is never edited in the project; change it upstream or put project facts in the adapter.

## Report back
The adapter path and its `check-adapter` result; the extension and config paths; the three proofs (borderline, safe, dangerous) with the log lines and the session judgment records; test exit status; what was not tested (other harnesses, a judge outage, a live cluster).
