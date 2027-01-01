# Adapter: reviewing-dangerous-commands (example)

A filled adapter for an invented project, `demo-app`. Every name below is made up; copy the shape, not the values. The first json block is the machine-read part.

## Facts
```json
{
  "owner": "the demo-app maintainer",
  "kubernetes": {
    "owned_namespaces": ["demo-app", "demo-app-*"],
    "protected": [
      {"kind": "secret", "name": "demo-db-credentials", "namespace": "demo-app", "why": "database root credentials"},
      {"kind": "deployment", "name": "demo-db", "namespace": "demo-app", "why": "holds the only copy of the data"}
    ],
    "cluster_scoped_kinds": ["consoleplugin"]
  },
  "git": {"protected_branches": ["main", "release/*"], "owner_emails": ["me@example.com"], "own_branches_only": false},
  "filesystem": {"protected_paths": ["data/raw", "backups"], "scratch_paths": ["tmp", "build/scratch"]},
  "storage": {"owned_buckets": ["demo-data"], "protected_buckets": ["shared-backups"]},
  "sql": {"protected_databases": ["billing"]},
  "kafka": {"owned_topics": ["demo.*"], "protected_topics": ["shared-events"]},
  "qdrant": {"owned_collections": ["demo_*"], "protected_collections": ["shared_index"]},
  "unknown_tools": {"allow": ["demo-cli cache"], "deny": ["terraform apply"]},
  "grants": {"ttl_minutes": 10},
  "owner_dialog": {"language": "zh-TW", "explain": {"model": "anthropic/claude-haiku-5-5", "timeout_seconds": 15}},
  "judge": {"backend": "claude-cli", "model": "haiku", "threshold": 0.7},
  "away": {"hours": 12, "judge": ["no-prod-deploy"], "test_names": ["demo-drill-*"]},
  "claude_code": {"ask_in_bypass": false, "ask_nested_print": true},
  "codex": {"ask_nested_exec": true},
  "hook": "scripts/hooks/demo_danger_hook.py",
  "rules": [
    {"id": "no-prod-deploy", "pattern": "deploy\\.sh\\s+--env\\s+prod", "decision": "ask", "why": "production deploys need the maintainer", "use": "scripts/deploy.sh --env staging"},
    {"id": "reindex-judge", "pattern": "\\breindex\\.sh\\b", "decision": "judge", "why": "reindexing rewrites the search index"}
  ]
}
```

## Reading the example
- Reads (`oc get`, `describe`, `logs`, `auth can-i`, `api-resources`, ...) pass anywhere without a rule here: they are generic.
- `owned_namespaces` accepts globs. Writes there go to the judge; writes elsewhere go to the owner.
- `protected` objects stay with the owner even inside an owned namespace.
- `scratch_paths` lists git-ignored scratch folders: `rm -rf tmp/x` passes without the judge, while `rm -rf tmp/../src` and `rm -rf data/raw/x` do not (an escape is not scratch, and a protected path wins).
- `rules` add project facts the generic rules cannot know. A `judge` rule is also added to the generated `toolInterceptor` pattern, so regenerate the block after editing it.
- `unknown_tools.allow` lets `demo-cli cache purge` (a local cache the tool rebuilds) pass, even though `purge` is a strong word; `demo-cli db drop` is not covered by that prefix, so it goes to the owner (`drop` is strong). `demo-cli export --name purge-old` passes without an entry: a word in an option value is not a verb. `unknown_tools.deny` sends `terraform apply`, which has no delete word, to the judge on every call.
- `hook` names a Python file of the demo-app project that adds findings the generic rules cannot know (for example a deploy outside the maintenance window); it can raise a decision, never lower one. `grants.ttl_minutes: 10` remembers the maintainer's Yes for ten minutes for the same rule and object, so a repeated `oc -n other delete pod x` does not ask again; an object with a variable, glob or placeholder is never remembered.
- `owner_dialog.language: zh-TW` gives the maintainer's dialog Traditional Chinese labels and, before the facts, a model's explanation in that language (`explain` names the model: this spelling works in omp and, without the `anthropic/` prefix, in Claude Code's judge backend). The rules' `why` stays as written, in English.
- `judge` and `claude_code` are for the Claude Code hook (omp reads only `judge.threshold`): a judge verdict goes to `claude -p --model haiku`, a refusal (an answer of 0.7 or more) asks the maintainer, `bypassPermissions` mode counts as having no prompt, and a command that starts `claude -p` asks the maintainer. The Codex hook reads `judge` too, and `codex` makes a command that starts another Codex session ask the maintainer.

- `away` lets the maintainer type `/away` in omp: for 12 hours the judge decides production deploys too (`judge`), and deleting the volume claim `demo-drill-1` is its decision, while `demo-db-data` waits.

## Where things live
- Extension `.omp/extensions/danger-review.ts`, judge rule in `.omp/config.yml`, log `.omp/logs/danger-review.jsonl`; for Claude Code the hook `.claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py` in `.claude/settings.json`.
- Escalations go to the demo-app maintainer in the team chat.
