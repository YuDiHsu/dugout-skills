# Adapter: reviewing-dangerous-commands

Copy to `.agents/adapters/reviewing-dangerous-commands/adapter.md` in the project and replace every `<placeholder>`. The first json block is read by `scripts/danger_classify.py`; prose around it is for people. Delete a key you do not need (unset keys keep the generic default: nothing is owned or protected). Check with `python <skill folder>/scripts/danger_classify.py check-adapter`. A worked example: `assets/adapter-example.md`.

## Facts
```json
{
  "owner": "<name or role that decides escalated commands>",
  "kubernetes": {
    "owned_namespaces": ["<namespace or glob this project creates and owns>"],
    "protected": [{"kind": "<kind>", "name": "<name or glob>", "namespace": "<namespace>", "why": "<why it must not change without the owner>"}],
    "cluster_scoped_kinds": []
  },
  "git": {"protected_branches": ["<branch or glob>"], "owner_emails": [], "own_branches_only": false},
  "filesystem": {"protected_paths": ["<path inside the project that must not be deleted>"], "scratch_paths": ["<git-ignored scratch folder inside the project, relative to its root, optional: delete the key if there is none>"]},
  "storage": {"owned_buckets": ["<bucket this project owns>"], "protected_buckets": ["<bucket it must never touch>"]},
  "sql": {"protected_databases": ["<database name>"]},
  "kafka": {"owned_topics": ["<topic or glob this project owns>"], "protected_topics": ["<topic it must never touch>"]},
  "qdrant": {"owned_collections": ["<collection or glob this project owns>"], "protected_collections": ["<collection it must never touch>"]},
  "unknown_tools": {"allow": [], "deny": []},
  "grants": {"ttl_minutes": 0},
  "owner_dialog": {"timeout_minutes": 60, "language": "en"},
  "queue": {"file": ".omp/state/danger-review-queue.json", "expiry_hours": 24},
  "judge": {"backend": "claude-cli", "model": "haiku", "threshold": 0.7, "timeout_seconds": 60, "max_turns": 1},
  "judge_instead_of_ask": [],
  "away": {"hours": 24, "judge": [], "test_names": []},
  "claude_code": {"ask_in_bypass": false, "ask_nested_print": true},
  "codex": {"ask_nested_exec": true},
  "hook": "<path of the project hook relative to the project root, optional: delete the key if there is none>",
  "rules": []
}
```

## Rules (optional, in the json block above)
- Each rule: `{"id": "<kebab-id>", "pattern": "<portable regex, case-insensitive>", "decision": "allow|judge|ask|block", "why": "<reason shown to the agent>", "use": "<the supported command, optional>"}`.
- Do not write a rule for something already in a `protected` list (`filesystem.protected_paths`, `storage.protected_buckets`, `kubernetes.protected`, ...): those lists look at what the command changes and ask the owner, while a rule's pattern is searched in the whole text. A rule on the bare name `shared-backups` also blocks `grep -rn shared-backups docs`, and `rm.*data/raw` blocks `rm -rf tmp/x && cat data/raw/a.csv`.
- Write one only for what the lists cannot say (your own tool's subcommand, or a change that must be refused instead of asked). Match the verb and its target, stop the pattern at `;`, `&`, `|` and line ends (`[^;&|\n]*`), then run `danger_classify.py explain` on one command it must stop and on a read of the same thing, which must pass.
- `allow` lowers `judge` and `ask` findings in the matching command segment; it never lifts a `block`.
- The owner dialog shows the rule's `id`, `why` and `use` as written; with a model explanation on (`owner_dialog` below) nobody has to translate them.

## Scratch folders (optional, in the json block above)
- `filesystem.scratch_paths`: project-relative folders such as `tmp` that are git-ignored scratch space. A recursive delete of the folder or anything inside it passes without the judge, like the system temp folder. Plain folder paths only: relative, no `..`, not `.`, no wildcards or variables. `protected_paths` win over scratch (a protected path inside a scratch folder still asks), and `tmp/../src` or a path built from variables is not scratch. Ask the owner before listing a folder that holds anything not rebuildable.

## Unknown-tool lists (optional, in the json block above)
- A command whose tool the classifier does not model goes to the judge when it carries a weak delete or write word (`delete`, `remove`, `--force`, ...) in verb position and to the owner when it carries a strong one (`destroy`, `purge`, `wipe`, `drop`, ...).
- Heredoc bodies and commit messages that only `cat`, `tee`, `echo`, `printf` or `git commit` receive are data; a body fed to a shell, interpreter or database client is still reviewed. A delete word in an option value (`--run-id drop-001`) or inside a name (`vec-drop`) is not a verb, so it neither asks the owner nor reaches the judge; for a subcommand of your own tool that deletes (`tools/job.py vec-drop`), add an `ask` rule.
- `allow`: plain command words such as `"terraform"` or `"az group"` whose delete words, strong ones too, may pass in this project (a local dev tool, a test runner). Each entry is a prefix of the command's words starting at the tool, so a script run through a launcher needs the launcher words (`"uv run python tools/job.py"`). Ask the owner before adding one.
- `deny`: plain command words such as `"terraform apply"` that go to the judge on every call, with or without a delete word. Deny wins over allow; a strong word that allow does not cover still asks. For `ask` or `block` on other words, write a rule instead.

## Project hook and grants (optional, in the json block above)
- `hook`: a Python file, path relative to the project root, with `review(tool, text, **context)` returning an iterable of `{"decision": "judge|ask|block", "rule": "<kebab-id>", "why": "<reason>", "obj": "<object>"}` for project facts the generic rules cannot know (a live object list, a maintenance window). A hook can only raise a decision. `check-adapter` reports a missing file.
- `grants.ttl_minutes`: how many minutes the owner's Yes for one rule and object is remembered; 0 (the default) is off. Ask the owner before setting it above 0.

- `owner_dialog.timeout_minutes`: how long the owner's dialog waits (1 to 1440, default 60). No answer in that time blocks the call as pending, never as a refusal, and queues it.
- `owner_dialog.language`: the language the owner reads, a BCP 47 tag (default `en`). Fixed labels exist for `en` and `zh-TW` (others get English labels). Any other value than `en` turns the model explanation on. Display only; what the agent is told stays English. After upgrading the pinned skill, copy the extension again and regenerate the judge rule.
- `owner_dialog.explain`: `{"model": "<role or provider/id>", "timeout_seconds": 8}` (both optional; 1 to 30 seconds; without it 8, or 15 for Claude Code with `claude-cli`) turns the explanation on, `false` off. A model writes what the call does, why it was stopped, whether it can be undone and what to check; it gets the findings and the call (secret-looking values redacted) and nothing of the conversation, so the call text leaves the machine for that model. omp default model: the `tiny` role. Claude Code: the judge's backend and, unless `model` is a Claude model, the judge's model (none when `judge.backend` is `off`).
- `queue.file`, `queue.expiry_hours`: the report of calls nobody answered, and how long a call waits (default `.omp/state/danger-review-queue.json`, 24 hours). Git-ignore the folder of the file. The file approves nothing (approvals live in the extension's memory); a call may read it, not write it. See `references/queue.md` of the skill.

## Judge instead of the owner (optional, in the json block above)
- `judge_instead_of_ask`: rule ids whose `ask` the judge model answers in the owner's place: `fs-outside`, `kafka-unknown-topic`, `qdrant-unknown-collection`, `storage-unknown-bucket` and your own rules' ids. Leave it empty until the owner has agreed to each id. All other built-in rules stay with the owner; naming one is an error. When the judge refuses or cannot answer, the owner is asked. omp needs `modelRoles.judge` set to a judgment model.
- `judge.threshold` (above 0, below 1) counts in every harness: an answer at or above it refuses the call. Regenerate the omp judge rule after changing it.

## Away mode (optional, in the json block above; omp only)
- `away`: lets the owner start `/away`: the judge decides at once what does not plainly need the owner, and every other question waits in the list without stopping the agent. Delete the key to have no such mode. What the judge may decide, and why: `references/away.md` of the skill.
- `away.hours`: how long it lasts without `/away off` (1 to 72, default 24). `away.judge`: ids of your own `ask` rules, or your hook's, the judge may decide meanwhile. `away.test_names`: names of databases and volume claims made to be deleted (`drill-*`); pick patterns no real object matches. Ask the owner before filling either list.

## Claude Code (optional, in the json block above; omp reads only `judge.threshold`)
- `judge`: who answers a `judge` verdict in the Claude Code hook. `backend` is `claude-cli` (runs `claude -p` with the login stored on the machine; not for CI authenticated by a token only), `api` (the Anthropic Messages API, key in `ANTHROPIC_API_KEY`, `model` must be named) or `off` (every judge verdict goes to the owner). A judge that cannot answer lets the call through, except for a rule of `judge_instead_of_ask`. `threshold` is the answer at or above which the call is refused (it then asks the owner).
- `claude_code.ask_in_bypass`: leave false until the owner has checked that a hook `ask` still prompts in `bypassPermissions` mode; false treats that mode as having no prompt, so an `ask` there is denied as pending and queued.
- `claude_code.ask_nested_print`: true asks the owner before a command starts another session with `claude -p`, which may load no hooks. Ask the owner before setting it false.

## Codex (optional, in the json block above; omp and Claude Code ignore the `codex` key)
- `judge`: the Codex hook reads the same key. `claude-cli` needs the `claude` program; where it is not installed the Codex hook asks the owner about every `judge` verdict, so set `backend` to `api` (with `model`) or `off`.
- `codex.ask_nested_exec`: true asks the owner before a command starts another Codex session (`codex exec`, `codex review`, ...), which loads the hooks of the folder it starts in, or none. Ask the owner before setting it false.

## Where things live
- Extension: `.omp/extensions/danger-review.ts`; judge rule: `.omp/config.yml` (`toolInterceptor`); log: `.omp/logs/danger-review.jsonl`.
- Claude Code: hook `.claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py` registered in `.claude/settings.json` (`danger_classify.py claude-settings`); the same log and state folder (`.omp/`).
- Codex: hook `.agents/skills/reviewing-dangerous-commands/scripts/codex_hook.py` registered in `.codex/hooks.json`, with the rule file `.codex/rules/danger-review.rules` (`danger_classify.py codex-settings`); the same log and state folder (`.omp/`). The user trusts the hooks in `/hooks`, again after each change of the block.
- Who answers an escalation and how: `<owner and channel>`.
