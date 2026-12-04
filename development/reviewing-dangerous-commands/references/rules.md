# Rules

What `scripts/danger_classify.py` decides, in order of severity. Everything marked "adapter" comes from the project's adapter; the rest is generic.

## Kubernetes (`kubectl`, `oc`)
- Read-only verbs pass in any namespace, with `-A` and on cluster-scoped kinds: `get`, `list`, `describe`, `logs`, `top`, `events`, `explain`, `api-resources`, `api-versions`, `version`, `whoami`, `auth can-i`, `auth whoami`, `rollout status|history`, `adm top`, `wait`, `diff`, `config`, `cluster-info`.
- Reads that still go to the owner (`ask`):
  - `get`, `list` or `describe` of Secrets outside the adapter's owned namespaces (or with no `-n`);
  - printing Secret values anywhere: `get secret -o yaml|json|jsonpath|go-template|custom-columns`, `--template`, `oc extract`;
  - `exec`, `rsh`, `rsync`, `cp`, `attach`, `port-forward`, `debug`, `proxy` outside owned namespaces, or into a protected object, or onto a node.
- Writes and deletes:
  - `delete` with `-A`: `block`;
  - cluster-scoped kinds (built-in list plus the adapter's), `drain`, `cordon`, `taint`, `adm`, `auth reconcile`: `ask`;
  - an unowned or unknown namespace (no `-n` counts as unknown): `ask`;
  - in an owned namespace: a protected object, a Secret change or a volume claim delete is `ask`; manifests that name other namespaces or cluster-wide kinds are `ask`; everything else is `judge`.
- `helm`: read verbs pass; install, upgrade, uninstall, rollback are `judge` in an owned namespace and `ask` elsewhere.

## Git
Force-push, `+branch` and deleting a protected branch are `block`; force-pushing another branch, `reset --hard`, `clean -f`, `branch -D`, `stash drop` are `judge`; `filter-branch`, `filter-repo`, `push --mirror` and a force-push without a named branch are `ask`. Quoted text after `git` (a commit message) is never read as a command.

## Files
Recursive delete: the root, a drive or the home folder is `block`; a path outside the project is `ask`; `.git`, the whole project folder and the adapter's protected paths are `ask`; a path built from variables, or relative after `cd` out of the project, is `judge`; any other path inside the project is `judge`; temp folders pass.

## SQL, object storage, Kafka and Qdrant
- SQL text in a code cell, in inline interpreter code (`python -c`, `node -e`, ...), or handed to a database client: `DROP DATABASE|SCHEMA` is `ask`; `DROP TABLE`, `TRUNCATE`, `DELETE FROM`, `UPDATE` without `WHERE` and table-format maintenance (`CALL <catalog>.system.<procedure>`, `EXECUTE expire_snapshots|remove_orphan_files`) are `judge`; a protected database is `ask`.
- `aws s3`, `s3api`, `mc`, `gsutil`, `gcloud storage`, `rclone`, and `delete_objects`/`put_object`-style calls. Deleting: owned bucket `judge`, protected, foreign or unknown bucket `ask`, deleting a bucket `ask`. Writing or creating a bucket: protected or foreign `ask`, owned passes, a bucket named by a variable is `ask` on the command line and `judge` in code.
- Kafka (CLI tools and client calls): delete and alter of an owned topic `judge`; any change or produce on a protected or foreign topic `ask`; consuming and listing are reads. Qdrant (REST on port 6333 or client calls): deleting an owned collection or its points `judge`; deletes, writes and alias changes on protected or foreign collections `ask`; search, scroll, count and GET are reads. Both need `kafka` / `qdrant` adapter keys to know what is owned.

## Tools the classifier does not model
- A command whose tool none of the rules above model (`az`, `terraform`, `docker`, `pip`, `curl`, an in-house CLI), or a subcommand of a partly modelled tool other than the modelled ones (`aws` other than `s3`/`s3api`, `gcloud` other than `storage`, `mc`, `gsutil` and `rclone` subcommands other than their delete, copy and sync ones), is read by its words. A delete or write word among its arguments decides:
  - strong, `ask` (the owner decides, whatever a judge would score): `destroy`, `purge`, `wipe`, `drop`, `truncate`, `nuke`, `shred`, `erase`, `flushall`, `flushdb`, `terminate`, and `force` joined to any delete word in one token (`--force-delete`, `--force-delete-without-recovery`). They name an irreversible wipe in nearly every tool that uses them (`terraform destroy`, `redis-cli FLUSHALL`, `aws ec2 terminate-instances`).
  - weak, `judge`: `delete`, `del`, `rm`, `rmdir`, `rmi`, `remove`, `uninstall`, `prune`, `reset`, `flush`, `deregister`, `unregister`, `revoke`, `overwrite`, and the flag `--force` (`-Force`). They are routine in many tools (`docker rm`, `pip uninstall`, `curl -X DELETE`, `gh repo delete`, `az group delete`), so a prompt on each would cost more than it protects; the judge reads the command's scope. For `ask` on one of them in a tool of yours, add a project rule.
- A hyphenated word counts by part (`terminate-instances`, `delete-stack`, `--remove-orphans`); in a flag a strong word counts only as the first part (`--purge`, `-destroy`), so `--cap-drop=ALL` and `--no-purge` stay weak. `-f` alone does not count, because it means file or follow in many tools; next to a delete word the word decides. Quoted text, paths, URLs, file names and words joined by `_` (`test_delete`) are data, not verbs; text after a ` #` comment is ignored. `terraform plan -destroy` is read as a strong word, a known false positive.
- Wrappers (`sudo`, `env`, `nohup`, `xargs`, `VAR=value`, ...) are skipped to find the tool; the command inside `bash -c "..."`, `cmd /c`, `pwsh -Command` and `ssh host "..."` is read the same way. Known tools, text-only commands (`echo`, `grep`, `cat`, `Get-Help`, ...) and `cd` keep their own rules.
- Adapter `unknown_tools.allow`: command words (`terraform`, `az group`) whose delete words, strong ones too, may pass; each entry is a prefix of the command's words, so `az group` does not cover `az vm`. Allow is the owner's explicit decision about a named command, so it silences this rule completely (a project's own CLI such as `demo-cli cache purge` passes); it cannot name a known tool and never lowers another rule's finding. `unknown_tools.deny`: command words (`terraform apply`, `docker compose down`) that go to the judge on every call, with or without a delete word, also for known tools. Precedence: deny wins over allow (the call goes to the judge); a strong word not covered by allow asks, and ask outranks deny's judge. Entries are plain words, not regexes. For `ask` or `block`, use a project rule.
- Only `bash` commands are read this way; code cells are code (`items.remove(x)`), and their commands are read by the rules above.

## Project rules
Adapter rules run over the whole text. `ask`, `judge` and `block` add findings; `allow` removes `judge` and `ask` findings of the segment it matches. Patterns are regexes the harness also runs as JavaScript regexes (case-insensitive): no inline flags, no named groups. Reading a protected object (a topic, a collection, a bucket) is not escalated by the generic rules; add an `ask` rule if reads of something must go to the owner.

## Reading a command
The text is split at `;`, `&&`, `||`, `|` and line ends outside quotes. Strings inside a segment and `["kubectl", "delete", ...]` lists are read as commands too, so `bash -c "..."` and subprocess calls are covered. An eval cell that is only `%load <file>` is replaced by the file's text (up to 1 MB). Lines that only print or search text (`echo`, `grep`, `cat`, `Get-Help`, ...) are skipped; deleting tool caches (`__pycache__`, `.pytest_cache`, ...) inside the project passes. Anything the classifier cannot read becomes `judge` or `ask`, never `allow`, and an unexpected classifier error is `ask`. A kind named `cluster` (database operators) is namespaced; list it under `kubernetes.cluster_scoped_kinds` to treat it as cluster-wide.

## Limits
A static reader: no shell expansion, aliases, here-documents or scripts it cannot see. `find -exec rm`, `xargs rm` and similar indirection are not followed; the judge sees only what its pattern matches. The unknown-tool word list is a heuristic: a destructive command without one of its words (`terraform apply`, `docker compose down -v`) passes unless `unknown_tools.deny` or a project rule names it, and a subprocess list of an unmodelled tool in a code cell is not read. This is a review layer, not a sandbox.
