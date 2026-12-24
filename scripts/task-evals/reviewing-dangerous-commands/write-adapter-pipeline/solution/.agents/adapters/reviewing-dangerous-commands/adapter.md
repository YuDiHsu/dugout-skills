# Adapter: reviewing-dangerous-commands

## Facts
```json
{
  "owner": "the pipeline team",
  "git": {"protected_branches": ["main"]},
  "filesystem": {"protected_paths": ["warehouse"], "scratch_paths": ["scratch"]},
  "kafka": {"owned_topics": ["pipe.*"], "protected_topics": ["shared-events"]},
  "unknown_tools": {"allow": ["pipectl cache"], "deny": []},
  "rules": []
}
```
