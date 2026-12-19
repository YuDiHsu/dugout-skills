# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| pre-commit runs on staged content by temporarily stashing unstaged changes, which is why a shared tree needs the snapshot hook (SKILL.md Rules; references/scripts.md) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
| A git pre-commit hook can be bypassed with `--no-verify`, so hooks are local and the limit is recorded (SKILL.md Rules, Steps 8) | [git, githooks](https://git-scm.com/docs/githooks) | 2026-12-16 |
| pre-push is called by `git push` and can stop it; the pre-push selection reads the refs (scripts/prepush_tests.py) | [git, githooks](https://git-scm.com/docs/githooks) | 2026-12-16 |
| `pre-commit run` accepts `--from-ref` and `--to-ref` for the files changed between two commits (scripts/prepush_tests.py) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
| Local hooks use `language: unsupported`, formerly `system` (assets/pre-commit-config.example.yaml) | [pre-commit](https://pre-commit.com/) | 2026-12-16 |
| A git repository can have several linked working trees, used to give each agent its own checkout (references/scripts.md, Why the snapshot hook exists) | [git, git-worktree](https://git-scm.com/docs/git-worktree) | 2026-12-16 |
| Parallel agent sessions are isolated by worktree (references/scripts.md, Why the snapshot hook exists) | [Claude Code, Run parallel sessions with worktrees](https://code.claude.com/docs/en/worktrees) | 2026-12-16 |
| Parallel agents share a project through separate git worktrees (references/scripts.md, Why the snapshot hook exists) | [IQSS, Divide work between agents](https://iqss.github.io/dss-agentic-toolkit/chapters/parallel-work.html) (secondary) | 2026-12-16 |
| A Claude Code rule in `.claude/rules/` without a `paths` field loads at launch like `.claude/CLAUDE.md`; `paths` is the only field read, and rules are context, not enforced configuration (assets/claude-rules/git-safety.md; SKILL.md step 7) | [Claude Code, How Claude remembers your project, Organize rules with .claude/rules/](https://code.claude.com/docs/en/memory.md) | 2026-12-19 |
| Blocking an action regardless of what the model decides needs a `PreToolUse` hook, not an instruction file (SKILL.md step 7) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory.md) | 2026-12-19 |
| `git write-tree` writes a tree object for the index, used to snapshot exactly the staged content (scripts/precommit_snapshot.py) | [git, git-write-tree](https://git-scm.com/docs/git-write-tree) | 2026-12-16 |
| The first line of a commit message is `type(scope): description` (scripts/check_commit_msg.py) | [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) | 2026-12-16 |
| AWS access key ids start with `AKIA` (scripts/check_secrets.py) | [AWS IAM, unique identifier prefixes](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_identifiers.html) | 2026-12-16 |
| pytest provides `pytest_sessionfinish`, used to record a passed tree (assets/conftest-record-passed.py) | [pytest, reference](https://docs.pytest.org/en/stable/reference/reference.html) | 2026-12-16 |
| The snapshot hook honours `core.hooksPath` (scripts/precommit_snapshot.py) | [git, git-config](https://git-scm.com/docs/git-config) | 2026-12-16 |
| Rules that allow no exceptions are enforced by tools, not wording; a failing test is never removed as the fix (SKILL.md Rules) | house convention (PRINCIPLES §2.7) | 2026-12-16 |
| A push never runs less than the content needs; any uncertainty runs the full suite (SKILL.md Rules) | house convention (PRINCIPLES §4.3) | 2026-12-16 |
| GitHub CODEOWNERS uses gitignore-style patterns without `!` and `[ ]`, the last matching line wins, any one owner's approval suffices, invalid lines are skipped and listed as errors (references/server-side.md) | [GitHub Docs, About code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners) | 2026-12-18 |
| Gitea reads each CODEOWNERS pattern as a regular expression; branch protection can require a code owner's approval for every applicable rule (references/server-side.md) | [Gitea Docs, Code Owners](https://docs.gitea.com/usage/repository/code-owners/) | 2026-12-18 |
| Gitea 28.4 strips a leading `/` and anchors the pattern as `^…$` before compiling it (references/server-side.md) | [Gitea v28.4.0, models/issues/pull.go](https://github.com/go-gitea/gitea/blob/v28.4.0/models/issues/pull.go) | 2026-12-18 |
| Gitea waives a code-owner rule whose only owner is the pull request's author (references/server-side.md) | [Gitea v28.4.0, services/issue/pull.go `HasAllRequiredCodeownerReviews`](https://github.com/go-gitea/gitea/blob/v28.4.0/services/issue/pull.go) | 2026-12-18 |
| Later Gitea versions accept a pattern starting with `*` or containing `/*` as a glob (references/server-side.md) | [Gitea main, models/issues/code_owner.go](https://github.com/go-gitea/gitea/blob/main/models/issues/code_owner.go) | 2026-12-18 |
| A selection command is a configured hook point, not a dependency on another skill: skills are installed separately and their scripts are copied into the project (SKILL.md Steps 4; references/scripts.md) | house convention (PRINCIPLES §3.5) | 2026-12-18 |
| `--full-refs` matches `$PRE_COMMIT_REMOTE_BRANCH`, the remote ref of the push (for example `refs/heads/main`), which pre-commit sets for pre-push hooks (scripts/prepush_tests.py) | [pre-commit, run.py](https://github.com/pre-commit/pre-commit/blob/main/pre_commit/commands/run.py) and [hook_impl.py](https://github.com/pre-commit/pre-commit/blob/main/pre_commit/commands/hook_impl.py) | 2026-12-18 |
