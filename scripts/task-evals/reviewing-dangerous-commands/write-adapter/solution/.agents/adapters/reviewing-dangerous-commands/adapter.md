# Adapter: reviewing-dangerous-commands

## Facts
```json
{
  "owner": "the shop-api maintainer",
  "kubernetes": {
    "owned_namespaces": ["shop-api"],
    "protected": [{"kind": "secret", "name": "shop-db-credentials", "namespace": "shop-api", "why": "database credentials"}],
    "cluster_scoped_kinds": []
  },
  "git": {"protected_branches": ["main", "release/*"]},
  "filesystem": {"protected_paths": ["data/raw"], "scratch_paths": ["tmp"]},
  "storage": {"owned_buckets": ["shop-data"], "protected_buckets": ["shared-backups"]},
  "unknown_tools": {"allow": [], "deny": []},
  "rules": []
}
```
