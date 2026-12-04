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
  "git": {"protected_branches": ["<branch or glob>"]},
  "filesystem": {"protected_paths": ["<path inside the project that must not be deleted>"]},
  "storage": {"owned_buckets": ["<bucket this project owns>"], "protected_buckets": ["<bucket it must never touch>"]},
  "sql": {"protected_databases": ["<database name>"]},
  "kafka": {"owned_topics": ["<topic or glob this project owns>"], "protected_topics": ["<topic it must never touch>"]},
  "qdrant": {"owned_collections": ["<collection or glob this project owns>"], "protected_collections": ["<collection it must never touch>"]},
  "rules": []
}
```

## Rules (optional, in the json block above)
- Each rule: `{"id": "<kebab-id>", "pattern": "<portable regex, case-insensitive>", "decision": "allow|judge|ask|block", "why": "<reason shown to the agent>", "use": "<the supported command, optional>"}`.
- `allow` lowers `judge` and `ask` findings in the matching command segment; it never lifts a `block`.

## Where things live
- Extension: `.omp/extensions/danger-review.ts`; judge rule: `.omp/config.yml` (`toolInterceptor`); log: `.omp/logs/danger-review.jsonl`.
- Who answers an escalation and how: `<owner and channel>`.
