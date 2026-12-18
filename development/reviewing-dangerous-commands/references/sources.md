# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| omp `toolInterceptor` rules can ask the session's judge model a yes/no question after a regex prefilter (SKILL.md Steps; references/judge-wiring.md) | [omp, settings, Tool interceptor rules](https://github.com/can1357/oh-my-pi/blob/main/docs/settings.md) | 2026-12-16 |
| Evaluation order of extension, interceptor, deny and approval rules for a bash call (references/judge-wiring.md) | [omp, bash tool, Evaluation order and interaction](https://github.com/can1357/oh-my-pi/blob/main/docs/tools/bash.md) | 2026-12-16 |
| Extensions intercept tools through `tool_call` and `tool_result` events (assets/omp-extension/danger-review.ts) | [omp, extensions](https://github.com/can1357/oh-my-pi/blob/main/docs/extensions.md) | 2026-12-16 |
| A tool decides before the command runs: PreToolUse hooks can allow, ask or deny a call (SKILL.md intro; the same mechanism in another harness) | [Claude Code, Hooks reference](https://code.claude.com/docs/en/hooks) | 2026-12-16 |
| Kubernetes resource verbs get, list, watch are reads; create, update, patch, delete, deletecollection are writes (SKILL.md Decisions) | [Kubernetes, Authorization overview](https://kubernetes.io/docs/reference/access-authn-authz/authorization/) | 2026-12-16 |
| list and watch on Secrets also reveal their contents, so Secret reads outside owned namespaces go to the owner (SKILL.md Decisions, Rules) | [Kubernetes, RBAC good practices](https://kubernetes.io/docs/concepts/security/rbac-good-practices/) | 2026-12-16 |
| `git merge-base --is-ancestor` tells whether a branch tip is merged, so removing a merged branch is allowed (SKILL.md Decisions) | [git, git-merge-base](https://git-scm.com/docs/git-merge-base) | 2026-12-16 |
| The forced branch delete option is a shortcut for delete plus force (references/rules.md) | [git, git-branch](https://git-scm.com/docs/git-branch) | 2026-12-16 |
| `git ls-remote` reads the real remote tip for remote branch delete checks (references/rules.md) | [git, git-ls-remote](https://git-scm.com/docs/git-ls-remote) | 2026-12-16 |
| `terraform destroy` removes the objects of a configuration, so a strong delete word goes to the owner (SKILL.md Decisions) | [Terraform, destroy command](https://developer.hashicorp.com/terraform/cli/commands/destroy) | 2026-12-16 |
| `expire_snapshots` and `remove_orphan_files` are destructive table-format procedures (references/rules.md) | [Apache Iceberg, Spark procedures](https://iceberg.apache.org/docs/latest/spark-procedures/) | 2026-12-16 |
| Python source can be read as a syntax tree, so only command sinks are reviewed and plain data strings are not (references/rules.md) | [Python, ast module](https://docs.python.org/3/library/ast.html) | 2026-12-16 |
| Qdrant collection deletion is the operation treated as destructive (references/rules.md) | [Qdrant, collections](https://qdrant.tech/documentation/concepts/collections/) | 2026-12-16 |
| Kafka topic deletion through the kafka-topics tool is the operation treated as destructive (references/rules.md) | [Apache Kafka 4.2, basic operations](https://kafka.apache.org/42/operations/basic-kafka-operations/) | 2026-12-16 |
| Reads are never escalated for being reads; an over-eager reviewer teaches people to approve without reading (SKILL.md Rules) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
| The unknown-tool delete and write word lists are a heuristic, not a standard (references/rules.md) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
| `gh pr merge --delete-branch` deletes the branch after the merge, so the flag alone is not a delete word (SKILL.md Decisions; references/rules.md) | [GitHub CLI, gh pr merge](https://cli.github.com/manual/gh_pr_merge) | 2026-12-18 |
| GitHub restores the head branch of a closed pull request from the pull request page, so deleting a merged head branch is reversible (references/rules.md) | [GitHub Docs, Deleting and restoring branches in a pull request](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-branches-in-your-repository/deleting-and-restoring-branches-in-a-pull-request) | 2026-12-18 |
| Process wrappers such as `timeout`, `nice` and `nohup` do not change what the wrapped command is reviewed as (references/rules.md, Wrappers) | [Claude Code, Choose a permission mode, acceptEdits](https://code.claude.com/docs/en/permission-modes) | 2026-12-18 |
| A blocked action can be approved and retried, and repeated blocks fall back to prompting the user, which the extension mirrors for a judge refusal (SKILL.md Rules; references/judge-wiring.md) | [Claude Code, Choose a permission mode, When auto mode falls back](https://code.claude.com/docs/en/permission-modes) | 2026-12-18 |
| Redirections are not arguments of the command they follow (references/rules.md, Reading a command) | [POSIX, Shell Command Language, Redirection](https://pubs.opengroup.org/onlinepubs/9699919799/utilities/V3_chap02.html#tag_18_07) | 2026-12-18 |
