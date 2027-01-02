# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) once releases start.

## [Unreleased]

### Fixed
- `reviewing-dangerous-commands`: a message to a coding agent (`hc send`) is read as data also behind `timeout <duration>` and when its answer goes through `cut`, `tr`, `wc` or `nl`; before, the review asked the owner about commands that were only mentioned. Who receives it is still checked.

## [0.16.0] - 2027-01-02

### Changed
- `writing-selectable-tests`: a test no longer depends on what other tests touched. A file counts in full when code of it ran, and without its function bodies when it was only imported; state left behind in the environment, a file, a thread or a foreign module is no longer followed (the whole suite finds it). On a suite of 222 test files the median commit selects 32 files instead of 173. The recorder version is 5: the next run records everything once.

### Fixed
- `writing-selectable-tests`: a run of some tests under another fingerprint (an older branch, another recorder version) no longer replaces the record of the whole suite, and a passed test whose worker process died keeps its earlier record instead of depending on every file.

## [0.15.3] - 2027-01-02

### Fixed
- writing-agents-md: the Definition of done in the AGENTS.md template, the evidence template and the skill ask for empirical proof (PRINCIPLES §4.6), which 0.15.1 had added to the principles only.

## [0.15.2] - 2027-01-02

### Added
- checking-test-value: how to find two tests that check the same thing (break the code on purpose and compare which fail), and a written end for a test that compares a new program with the one it replaces.
- writing-selectable-tests: how to make a slow test faster and prove that it still checks the same.

### Changed
- Nine skill descriptions no longer say how the skill works inside (PRINCIPLES §3.3); the situations that activate them are unchanged, and the trigger evaluation is as good as before.

## [0.15.1] - 2027-01-02

### Added
- PRINCIPLES §4.6: prove it empirically. A claim about a cause, a fix, a speed-up or safety counts once it was observed; what was only read is labelled a hypothesis, and the proof is scaled to the risk.

## [0.15.0] - 2027-01-01

### Added
- reviewing-dangerous-commands: the adapter key `judge_unclear`. With it the judge model answers, in every harness, the questions where a call does not show that it touches what is the owner's: `kubectl`, `oc` or `helm` without a namespace, a strong delete word of an unknown tool, and deleting databases or volume claims with a declared test name. Without the key nothing changes. Copy the extension again after upgrading.
- reviewing-dangerous-commands: `references/design.md` records why the strict rules are strict, the bypasses that security reviews found and the known gaps, to be read before a rule is loosened.

### Changed
- PRINCIPLES §2.7: a rule says when it applies, "ask before" is kept to steps that are hard to undo or affect others, and routine steps that need no approval are named. The AGENTS.md template follows it: its handoff steps apply only when earlier work continues, and rollout notes only to changes that are deployed.
- PRINCIPLES §3.2: a skill reads its adapter and only those AGENTS.md files that are not in context yet, instead of all of them every time; every skill's adapter step says so. Skills hold for any capable model; tuning for one model belongs to the using project.
- PRINCIPLES §3.3: a description puts the main use first, leaves out how the skill works inside and is as short as the trigger evaluation allows. The existing descriptions are not changed yet.
- README: says that skill selection has been tested only with Claude so far.
- reviewing-dangerous-commands: three reads no longer ask the owner: `oc adm node-logs`, `oc image info`, and a `jsonpath` or `custom-columns` of a Secret that names only its type, name, times and similar facts.

### Fixed
- reviewing-dangerous-commands: fewer questions about calls that do nothing dangerous: search patterns (`grep`, `rg`, `git grep`, `ast-grep`), more reads of `oc`, the key names of a Secret, a namespace held in a variable, and tools inside a loop.
- reviewing-dangerous-commands: temp folders are recognised after `cd /tmp` and in the Git Bash form `/c/...`, and `rm` of a folder outside the project passes when no file or link is in it and nothing in the call could fill it first.
- writing-selectable-tests: when a session or module fixture set an environment variable or changed a module (a Spark session, for example), the first test of each process that used it passed its own later reads on to all tests of that process, so a change selected too many. Those reads now stay with that test; what the fixture itself was given still counts for all.

### Security
- reviewing-dangerous-commands: a recursive delete that was not the first command of `bash -c`, `wsl` or `ssh` text, or stood in a loop, was allowed or only judged; it is reviewed like any other. So is one after a `cd` that ran in a subshell or may not have run.
- reviewing-dangerous-commands: a command continued on the next line with `\` (`git push \` and then `--force`), one with a flag that stands only in a comment (`# --dry-run`), and one with `>|` could pass; the call is now also read the way bash reads it, and the stricter answer counts.
- reviewing-dangerous-commands: commands that bash runs to build a word (`x=$(rm -rf ...)`, `echo $(oc delete ...)`, backticks, `<(...)`) could pass; they are reviewed like any other.
- reviewing-dangerous-commands: a program that deletes by its own name (`shred`, `wipe`, `purge`) asks the owner, and `truncate` follows the rules for deleted paths. Regenerate the judge rule.
- reviewing-dangerous-commands: where a `cd` may not have run, failed or ran beside the line (`cd x && y & rm -rf z`), the delete behind it is read in the strictest folder it may run in.
- reviewing-dangerous-commands: the generated judge rule matches commands over continued lines, and a `--dry-run` in a comment no longer hides one from it. Regenerate it.
- reviewing-dangerous-commands: an option the reviewer does not know can no longer hide the verb of `oc` or `kubectl`.
- reviewing-dangerous-commands: kubectl, oc and helm commands that passed or went to the judge because of how they are written now ask the owner: the value of grouped short flags (`get secret db -wo yaml`, `exec -itn other`, `helm -nother`), more objects behind `--`, and `--raw` paths of Secrets or of writes.

## [0.14.0] - 2026-12-31

### Added
- writing-agents-md: a template for a project's AGENTS.md (`assets/agents-md-template.md`), used by starting-agent-ready-project.

### Changed
- writing-agents-md: write nothing into AGENTS.md that changes without the file being edited (agent names, versions, run times, current rights, status), with what to write instead; the audit of starting-agent-ready-project looks for such lines.
- writing-session-handoffs: a handoff is named after its scope of work, one current file per scope, and a missing handoff no longer reads as "no work". Projects update the file name pattern in their adapter.

## [0.13.0] - 2026-12-30

### Added
- writing-selectable-tests: with `slow_test_seconds` in the map a recorded run ends with a notice about tests over that time, new ones first. It never fails the run.

### Changed
- writing-selectable-tests: what a helper read for one test counts for the other tests that use the helper only when a result can have stayed behind (a cache, a global, a fixture value, a file, the environment), so a small change selects far fewer tests. The recorder version is 4: the first run records everything again.

### Fixed
- reviewing-dangerous-commands: a message sent with `hc send` to a terminal where omp, Claude Code or Codex works in this project is no longer reviewed as a command because of the words in it. A text to a shell, with `--force`, or one the agent would run itself (`!`, `$`, `/command`) is reviewed as before.
- reviewing-dangerous-commands: prose that only mentions Helm, `oc` or `kubectl` ("the Airflow Helm release waits") no longer asks the owner when it is given to a program that only takes text, such as `gh pr create` or the documentation lookups of Context7 and CodeGraph.
- reviewing-dangerous-commands: a command sent with `hc send` to a shell (`"cd x; rm -rf ..."`), or to an agent behind a `!`, was not seen; it is now reviewed like a command typed here. The generated judge rule reads such texts too: regenerate it.
- reviewing-dangerous-commands: `hc keys` and `hc send --force` to a terminal that waits for an answer, or whose status is not known, and `hc connect` ask the owner (rule `hc-answers-dialog`), because an agent could answer another session's question to the owner.
- reviewing-dangerous-commands: the model's explanation in the owner dialog could come in Japanese for `zh-TW`. The request now names the language in words, and an answer in the wrong language (checked for Chinese and Japanese) is not shown.
- writing-selectable-tests: a script one test module loads by its path is no longer a dependency of every test, a result cached in a `conftest.py` global counts for the tests that receive it, and recording asks the file system less.

## [0.12.0] - 2026-12-30

### Added
- reviewing-dangerous-commands: `judge_instead_of_ask` in the adapter lets a judge model answer chosen questions in the owner's place, also for subagents, which have no dialog. It is off by default and takes only a few built-in rules and the project's own; Secrets, protected and foreign objects and history rewrites always stay with the owner. When the judge refuses or cannot answer, the owner is asked, and in omp the judge is not asked about the same thing again until the owner says yes. omp needs `modelRoles.judge` set.

### Changed
- reviewing-dangerous-commands: the judge is asked six short questions instead of three. With jev-1.16 at threshold 0.7 it refused 43 of 701 real calls instead of 217 and caught 94 instead of 82 of 124 commands that must be stopped. Regenerate the judge rule (`judge-rule`) and copy the omp extension again.
- reviewing-dangerous-commands: the omp judge rule takes `judge.threshold` from the adapter (default 0.7, as before).
- reviewing-dangerous-commands: deleting a path inside another git worktree of the project's repository is judged like one inside the project instead of asking the owner, when that worktree holds the adapter. The worktree folder itself still asks.
- reviewing-dangerous-commands: `git worktree repair` asks the owner, because it can register any folder as a worktree. A delete through a link that leads out of the project, or with a glob that can match a link, asks too.
- reviewing-dangerous-commands: `judge.threshold` must be below 1; a value of 1 is now an adapter error.
- reviewing-dangerous-commands: the Claude Code and Codex judge reads up to 20000 characters of a call instead of 6000.

### Fixed
- reviewing-dangerous-commands: fewer false questions about Python that gives a file name or a search pattern to a helper through a variable; `oc|kubectl patch|set|label|annotate --local` counts as a read.
- reviewing-dangerous-commands: a dangerous string given to a function defined in the same Python source that runs it (`def q(s): cur.execute(s)`), or passed on through a default value, a returned value or `list.append`, was allowed without a question; it is reviewed now, as is what `psql`, `bash` or `ssh` gets through `input=`.
- reviewing-dangerous-commands: on Windows a yes given in Codex could be lost when another process had its file open for a moment, so the same call was asked about again.

## [0.11.0] - 2026-12-29

### Added
- SECURITY.md: how to report a security problem privately, and what counts as one.
- run_checks: ruff (undefined names, unused imports) and pyright are required checks in CI; without them installed a local run skips both and says so. CI pins its actions to commits (Dependabot proposes updates) and its packages to hashes (updated by hand).

### Changed
- README: says what Dugout is for (cover what agents miss, one way of writing, fit the project) and explains adapters, with what one changes in the command review.
- PRINCIPLES §3.7: a skill holds only what a capable model would not reliably get right by itself, or a form that must be the same everywhere; what one project knows stays in its adapter. writing-skills and its template follow: they ask for results and what is easy to miss instead of numbered steps, and first ask whether the skill is generic or for one project.
- Skills: about 170 lines removed that said a rule twice or recorded maintainers' tests, so an agent reads less for the same rules.
- install.py: its code moved into `scripts/installer/`; the commands and their output are the same. A copy of `install.py` alone no longer runs: use the clone.

### Fixed
- maintaining-changelog-roadmap: the release steps said to tag before the commit; the commit comes first.
- writing-agents-md: a reference said the danger review covers omp only; it also covers Claude Code and the Codex CLI.
- install.py: `uninstall` crashed when every copy of a skill had been deleted by hand and one of its vendored files was edited. It now says which file was edited and asks for `--force`.
- writing-agents-md: `check_instructions_size.py` and `compile_rules.py` crashed under `python -OO`, even for `--help`.

## [0.10.0] - 2026-12-28

### Added
- reviewing-dangerous-commands: a hook for the Codex CLI. Codex has no way for a hook to ask, so the hook turns a risky call into a harmless one that a Codex rule asks the owner about; after a yes the same command runs once when it is sent again. Without a proven question nothing is approved, and a hook that fails blocks the command. Set up with `danger_classify.py codex-settings`, then trust the hooks in `/hooks`; limits are in `references/codex.md`. Tested on Codex CLI 0.180.0 with a stand-in for the model, not with a real one.
- keeping-docs-consistent: the docs-impact reminder for the Codex CLI (`assets/codex-hook/hooks.json`). It lists the documents a turn leaves out of date once and never blocks work.
- CI runs the danger review against the real Codex CLI on Linux, with a local stand-in for the model and no login.

### Fixed
- reviewing-dangerous-commands: an agent could approve its own later commands, in omp and Claude Code too, by running `danger_classify.py grant` or by starting a hook script with a made-up event. Such commands are now refused. It mattered only with `grants.ttl_minutes` above 0. Install the skill again to get the fix.

## [0.9.3] - 2026-12-28

### Added
- guarding-repository: `precommit_snapshot.py install --guard-push` refuses a push from a working tree with unstaged changes and prints the commands to push from a clean worktree. pre-commit would stash the changes for as long as the push checks run. Off by default; meant for a tree several agents share.
- guarding-repository: the installer can copy and update `precommit_snapshot.py` and `prepush_tests.py` in a project (`--vendor-dest guarding-repository=<folder>`, `--adopt` for copies made by hand).
- reviewing-dangerous-commands: how to make omp refuse to start when the review extension does not load (`--trusted-extension`). By default omp prints an error and runs every command without review.

### Changed
- README: rewritten for someone new to the project: what problem it solves, how to start, which agent supports what, and the skills grouped by task. The light and full comparison is now under question 9 of GETTING-STARTED.

### Fixed
- guarding-repository: `check_secrets.py` and `check_guardrails.py` did not check every staged file. Both skipped a file with a non-ASCII name, so a password in `設定.py` was committed. Also skipped: names with a space (guardrails), lines after one that starts with `++` (secrets), files marked `-diff`, a link replaced by a file, and everything under some `diff.*` settings; a file that is not UTF-8 stopped both. Copy both scripts again and check what was committed before.
- guarding-repository: `check_guardrails.py` also reports a test file that is moved out of the tests folder.
- guarding-repository: `precommit_snapshot.py` still let pre-commit stash a shared tree during a merge, in the `prepare-commit-msg` and `pre-merge-commit` hooks, and when a textconv or external diff hid the change. The first commit and a commit with an unstaged config file are refused while there are unstaged changes. Each failed commit keeps its own fixes patch, so two agents no longer overwrite each other's. Run its `install` again.

## [0.9.2] - 2026-12-28

### Fixed
- guarding-repository: `precommit_snapshot.py` also covers the `commit-msg` hook. pre-commit stashes unstaged changes in every stage, so a commit in a shared working tree could still discard an edit another agent made while the message was checked. Copy the script again and run its `install` once more; it names the hooks that still stash (pre-push: push from a separate clean worktree).

## [0.9.1] - 2026-12-28

### Added
- install.py: `--agent codex` (Codex CLI 0.95.0 or later, also part of `all`). Codex and omp share `.agents/skills`: one copy, a lock record for each, and uninstalling one keeps the files the other uses. `check_targets.py` fails when the AGENTS.md files along one folder path exceed Codex's 32 KiB budget. No live Codex session was run for this version.
- keeping-docs-consistent: with the new optional `documents` key in the docs-impact map, a new document that names code files and has no rule raises one question (add a rule, or acknowledge it with a reason). Record folders are left out, and it never blocks a commit.
- keeping-docs-consistent: `docs_impact.py audit` (read-only) lists map entries that match nothing, documents that cite code and have no rule, any-of rules with a document that stayed unchanged, rules often waived and, as a hint, files often committed together.
- starting-agent-ready-project: question 10 offers the coding agent's own sandbox (Claude Code, Codex) as a second layer beside command review, with what it does not protect; the light setup is unchanged by default. The audit reports slow suites that do not run in parallel.
- working-on-windows: `references/slow-tests.md`, what to do about a slow suite and in which order (measure, fix the slowest file, parallel, WSL 2, Dev Drive, affected tests only, CI). The agent says once, unasked, when a suite takes more than about 5 minutes on Windows and does not run in parallel.

### Changed
- writing-selectable-tests: tests are written to be safe in parallel by default; a new project that is not tiny runs them in parallel from the start, an existing suite after repeated parallel runs in random order.
- README and INSTALL: since 0.176.0 Codex shows the model only skill names and locations by default, so a skill is less likely to be picked unless it is named; how to turn descriptions on again.
- CI: a push to `main` runs one Linux job instead of repeating the pull request's three, and a pull request that changes only Markdown skips the Windows run. The three required checks are still reported.
- run_checks: `--jobs N` starts the slow steps first. The danger reviewer's test files run at once, and a file that crashes or runs no test fails the run. The two slowest test files (the recorder's and the omp extension's) are split by topic, no test removed, because no run ends before its longest file.

## [0.9.0] - 2026-12-24

### Added
- README: light and full setup compared; what an outside user saw with Codex CLI (skills load from `.agents/skills/`, three were run) and that Codex has no danger review and no docs-impact reminder.
- reviewing-dangerous-commands: a small model can explain a stopped call to the owner in their language (omp and Claude Code): what it does, why it was stopped, whether it can be undone, what to check. On for a non-English `owner_dialog.language` or with `owner_dialog.explain`; isolated, time-limited, display only.
- reviewing-dangerous-commands: the dialog names the triggering lines and, after a judge refusal, the question answered yes; labels in English or Traditional Chinese. After upgrading, copy the omp extension again and regenerate the judge rule.

### Changed
- reviewing-dangerous-commands: the adapter template says when not to write a project rule: a pattern on the bare name of an already protected thing also stops reads of it (seen in an adapter an agent wrote on Codex).
- reviewing-dangerous-commands: the Claude Code explanation waits 15 s by default with `claude-cli` (8 s before), and the judge's refusal tells the agent to run a delete of a variable or after-`cd` path again with the literal path written out. Regenerate the judge rule.
- reviewing-dangerous-commands: the owner dialog quotes the call in up to 40 rows (was 300 characters), shows invisible and control characters, shows a rule's `use`, and counts what it leaves out. The Claude Code `ask` prompt shows the same facts before its English reason.
- reviewing-dangerous-commands: a broken review (bad adapter, failing classifier or project hook) asks the owner once per error and prompt, not once per command; the adapter's read-only repair commands stay runnable. Claude Code: regenerate `claude-settings` (new `UserPromptSubmit` hook). A project hook may mark a finding `review_error`.
- reviewing-dangerous-commands: redaction of logs, queue and model text also covers URL userinfo and `sig=`, any `Authorization:` scheme, `Cookie:`, `-u user:password`, options such as `--account-key`, `config set <secret name>` and names ending in PAT, KEY, PWD or _PASS, passphrases and `X-Amz-Signature=`, so some log lines now show `***`.

### Fixed
- reviewing-dangerous-commands: path rules also resolve `.`, `..` and `//`, keeping the stricter answer: `/tmp/../etc` now asks, `/tmp/..`, `~/x/..` and `$HOME/x/..` are blocked. Judged: a `..` after a link the call makes, and a word the shell can turn into a path outside (braces, hidden `..`, `.*`), also in temp and scratch. With a `..` after a name, a remembered Yes is for that spelling only.
- run_task_evals: a check on JSON output also matched a nested `"decision"`, so a too strict adapter passed; the new `stdout_json` compares top-level keys. Resources the task says must never be touched accept `ask` or `block`, and `make-test-selectable` looks at what the test read instead of forbidding `.exists()` (both found by an outside user on Codex).
- reviewing-dangerous-commands: a trailing `2>/dev/null`, `>/dev/null`, `1>/dev/null`, `&>/dev/null` or `2>&1` is no longer read as a delete target, so `rm -rf /tmp/x 2>/dev/null` passes like `rm -rf /tmp/x`.
- reviewing-dangerous-commands: the Claude Code hook answers within its own wall clock: a model process whose child holds its pipes, or a trickling API, no longer outlasts the limit; before the hook's timeout it writes the safest answer it has (`ask` from the start), and an answer it cannot write blocks the call.

## [0.8.7] - 2026-12-24

### Added
- README and INSTALL: try a skill without a clone, `npx skills add YuDiHsu/dugout-skills --skill <name>`; projects that pin skills keep using `install.py`.
- validate.py: `--sync-principles` writes every skill's copy of the principles; validation fails when a copy is missing or differs from the root `PRINCIPLES.md`.

### Changed
- Task evaluations moved from `<skill>/evals/tasks/` to `scripts/task-evals/<skill>/`, so no installer copies them into a project; validation refuses `evals/tasks/` inside a skill.

### Fixed
- A skill installed without `install.py` (`npx skills`, a copied folder) had a dead link to `references/PRINCIPLES.md`: the file is now part of every skill. What `install.py` installs is unchanged.

## [0.8.6] - 2026-12-24

### Changed
- The repository is now `dugout-skills` (was `package-skills`); skill names and commands stay the same. Point an existing clone at the new address and update a pinned project with `install.py project <PROJECT> --force`: the lock names the old source, so the install is refused without it (INSTALL.md, section 1).
- CONTRIBUTING.md records which task evaluations are kept, why, and when to run them.

### Removed
- Six of the nine task evaluations: those the baseline also passes, one the classifier's tests already cover and one whose checks refused a working setup. `make-test-selectable`, `write-adapter` and `write-adapter-pipeline` stay. No skill changes.
- run_task_evals: a solution's `copy-from-skill.json`, which no remaining task uses.

## [0.8.5] - 2026-12-24

### Added
- keeping-docs-consistent, maintaining-changelog-roadmap, writing-agents-md: a `vendor.json` lists the scripts a project's commit hooks call (`docs_impact.py`, `lint_docs.py`, `check_changelog.py`, `compile_rules.py`), so `install.py project --vendor-dest` can keep the project's copies identical to the pinned version and `verify` reports an edited or outdated one. Without `--vendor-dest` nothing is copied and the install works as before.

## [0.8.4] - 2026-12-21

### Changed
- keeping-docs-consistent: known limit documented: a file that was clean at session start and that another agent edits in the same working tree during the session is still counted for this session; the `commit-msg` hook stays the gate.
- reviewing-dangerous-commands: `references/claude-code.md` records that `ANTHROPIC_API_KEY` reaches hook processes (`SessionStart` and `UserPromptSubmit` seen on Claude Code 2.1.353, Windows); `PreToolUse` and the `api` judge with a real key stay unverified.

### Fixed
- keeping-docs-consistent: the docs-impact reminder (omp extension and Claude Code hook) now lists only what the session changed. Session start records the uncommitted paths with their content (new `docs_impact.py snapshot`, new `session --snapshot FILE|-`); a path unchanged since then is left out, also when it was committed meanwhile, so a session that edits nothing in a dirty tree is not reminded and `claude -p` returns its answer as the final result. A snapshot that cannot be read lists everything and says so on stderr; `session` without the option is unchanged.

## [0.8.3] - 2026-12-21

### Changed
- Claude Code target: checked on a live Claude Code 2.1.353 (Windows, 2026-12-21); `references/claude-code.md` of reviewing-dangerous-commands records what was checked and the three points still not verified, and README and INSTALL (section 7) say what is verified and what is not. INSTALL notes that the docs-impact Stop hook also reminds about uncommitted work that predates the session.
- run_task_evals: the head text of `scripts/run_task_evals.py` documents the Claude Code command that works (`--permission-mode acceptEdits --allowedTools ...`; without them Claude is denied every tool and the task fails).
- CONTRIBUTING.md records the first measured task-evaluation run (2026-12-21) and what its numbers do and do not show: use the with-skill run as a smoke test, not as proof of benefit.

### Fixed
- reviewing-dangerous-commands: `danger_classify.py claude-settings` wrote a hook path without the skill's folder (`.claude/skills/scripts/claude_hook.py`) for a project pinned with `install.py --agent claude`, because it read the lock's `dest` (the harness's skills folder) as the skill's folder; with `onFailure: block` every reviewed call was then blocked. The path now adds the skill's name, and a test runs the real installer and checks that the hook file exists. Found by the first install on a real Claude Code.

## [0.8.2] - 2026-12-19

### Added
- GETTING-STARTED.md (繁體中文 and English): a walkthrough for people to start a new project or audit an existing one with `starting-agent-ready-project`: both routes, each questionnaire question explained by number, how to read the proposal, the skills that trigger in daily work and an example. README links it; `scripts/validate.py` checks it covers exactly the questionnaire's question numbers.

## [0.8.1] - 2026-12-19

### Added
- reviewing-dangerous-commands: adapter keys `git.own_branches_only` (default `false`) and `git.owner_emails` (the owner's author emails, case-insensitive; repository config is never read, an agent can write it). When `own_branches_only` is `true`, a merged branch is deleted without a question only if its tip and every commit it brought into the protected branch have an author email in `owner_emails`; another or empty author, an empty list or a failed git question keeps the judge. See `references/rules.md`, Git.

### Fixed
- reviewing-dangerous-commands: `git -C <path> branch -D b` and `git -C <path> push <remote> --delete b` are checked live in that repository (a relative path is taken from the tracked folder, repeated `-C` compose as git does), like `cd <path> && git ...`, so a merged branch is allowed instead of judged. An unknown folder, `--git-dir` and `--work-tree` keep the judge.
- reviewing-dangerous-commands: `git -C ""` no longer swallows the subcommand; `update-ref` or `fetch` writing a protected local or remote-tracking ref is judged; `GIT_DIR` or `GIT_WORK_TREE` on the line makes the repository folder unknown; `branch -m a b && branch -D b` (a rename, copy or force earlier on the line) keeps the judge.
- Release trigger eval: the documented federation rule subject was the name-only form, which GitHub's OIDC `sub` (owner and repository ids after `@`) never matches; every exchange of the first v0.8.0 run got HTTP 401 `match_subject_prefix`. The workflow header and CONTRIBUTING now give `repo:YuDiHsu@46337820/package-skills@1469611366:ref:refs/tags/v*`.

## [0.8.0] - 2026-12-19

### Added
- run_task_evals: `scripts/run_task_evals.py` runs task evaluations (a fixture project, a prompt, deterministic checks, a solution for `--self-test`) of `writing-selectable-tests`, `reviewing-dangerous-commands` and `checking-test-value` (3 tasks each) with a headless agent (`--agent-cmd`, default omp), with the skill and without it, and reports both pass rates and regressions against the previous result. By hand before a release, never in CI. See CONTRIBUTING.md, Releasing.
- release workflow: `.github/workflows/release-triggers.yml` runs the model mode of `check_triggers.py` (`claude-haiku-5-5`, recall 0.97, precision 0.92) on a `v*` tag push (a failed run is repeated with "Re-run failed jobs"), through Workload Identity Federation (`scripts/anthropic_ask.py` on the `anthropic` SDK, no API key secret), and the release is created only after it passed.
- install: a skill's `evals/tasks/` (the task-eval fixtures, checks and solutions) is never copied into a project or a user folder and does not count in the lock hash.
- sources: `.github/workflows/sources-online.yml` runs `check_sources.py --online --strict` every week; a failed run is emailed by GitHub. Pull request checks stay offline.
- writing-selectable-tests, guarding-repository: a failed whole-suite run now reports each failing test file that selection would not have chosen as a selection miss (`select_tests.py --full-run` with `--map`, `--failed`; `prepush_tests.py --failed-command`), the soundness measure of selection.
- writing-skills: references/skill-anatomy.md, Task evals, says how to build and run task evals for a skill.

### Fixed
- writing-selectable-tests: two source rows pointed to a Pants page that no longer exists; they cite the 2.33 page.

## [0.7.0] - 2026-12-19

### Added
- reviewing-dangerous-commands: a Claude Code hook, `scripts/claude_hook.py` (PreToolUse, PostToolUse, PostToolUseFailure) with `danger_classify.py claude-settings`, which prints the `.claude/settings.json` block (hook path from the skills lock) and, for managed settings, the admin form. A verdict becomes `deny`, Claude Code's own `ask` prompt, or no opinion; where no prompt can show the call is denied as pending and queued, or deferred for `claude -p --resume`. See `references/claude-code.md`.
- reviewing-dangerous-commands: a judge for the Claude Code hook with adapter keys `judge` (`claude-cli`, `api` or `off`; a refusal asks the owner, an error fails open) and `claude_code` (`ask_in_bypass`, `ask_nested_print`); grants from PostToolUse; guards on the grants, state and queue files, on settings, adapter and skill-folder changes by a file tool or a command, and on nested `claude` sessions.
- reviewing-dangerous-commands: the Claude Code hook needs Claude Code 2.1.332 or later; it is also registered on PreSkillShellCommand, so a skill's injected commands are reviewed, and the managed block sets `requiredMinimumVersion`. `claude-settings --check` reports `disableAllHooks` and a `DANGER_REVIEW_` variable in `env`.

### Changed
- reviewing-dangerous-commands: SKILL.md says what the review is not: an assistive layer, not a sandbox or security boundary, which tools each harness reviews, a static reader, a judge that fails open, and no replacement for least privilege, RBAC, managed settings or isolation. The README row says the same. ROADMAP: the Claude Code port is delivered and removed.

## [0.6.0] - 2026-12-19

### Added
- install: `scripts/harnesses.json`, the harness registry: per harness its skills folders, instruction file, import syntax and hops, native AGENTS.md support, always-loaded file and size cap, minimum version, rules folder and dated sources (omp and Claude Code). `install.py` reads `--agent` and every folder from it, adds `--<id>-target`, and writes `registry` (version, sha256) and the `harnesses` facts of every recorded target into the lock. `validate.py` checks the registry. A third harness needs only an entry; `scripts/test_harness_registry.py` shows it with a made-up one.
- guarding-repository: `check_targets.py`, the compile validator: from the lock alone it regenerates what each target must be and fails on a stale, edited or missing skill copy or import-only instruction file (only banner and import), a file over its harness's size cap, and lock facts no registry would accept. `--registry <clone>` holds the facts to the registry at the lock's commit (a hand-edited lock fails; a newer registry is a warning). Example pre-commit entry `skill-targets`; `run_checks.py` runs it on a temporary pin.

### Changed
- install: `--agent` takes registry ids, comma-separated, or `all`; `both` is gone (use `all` or `omp,claude`). A lock without `harnesses` (v0.4.0, v0.5.x) is read as before.
- guarding-repository, writing-agents-md: `check_skills_lock.py`, `compile_claude_md.py` (`--harness`, `--root`) and `check_instructions_size.py` read folders, file names, import syntax and size caps from the lock's `harnesses`; the built-in omp and Claude Code figures remain only for a lock without them, and the output says so. The 200-line default of the size check stays and a recorded cap can only lower it. INSTALL.md section 7 covers every registry harness.

### Fixed
- install, guarding-repository: a key of the lock's `skills` that is not a plain folder name (`../../x`, a drive, `:`) is refused by `verify`, `uninstall` and `check_skills_lock.py` (also `--list-pinned`); before, `uninstall --dry-run` planned a removal outside the project. A target record without a `sha256` is an error instead of a copy that always matches.

## [0.5.1] - 2026-12-19

### Fixed
- reviewing-dangerous-commands: when a subagent sent a call the main session had already queued, the `queue-enqueued` log line named the main session as the sender (found in a live omp session). The line now names the agent, session and tool call that sent it, and says `already queued as #N by <agent>`; the queue entry itself is unchanged.

## [0.5.0] - 2026-12-19

### Added
- install: `--agent omp|claude|both` on `user`, `project` and `uninstall` (default omp, existing locks and projects are unchanged). Claude Code copies go to `.claude/skills` (project) or `~/.claude/skills` (user, `--claude-target`); the one lock records each copy under `targets` with `dest` and `sha256`, `verify` checks every copy, `uninstall` removes only the recorded ones, and a recorded target is refreshed by every later install. See INSTALL.md, section 7.
- writing-agents-md: `scripts/compile_claude_md.py` (`build`, `check`) writes an import-only `CLAUDE.md` (`@AGENTS.md` under a generated banner) next to every AGENTS.md, only when the project declares Claude Code, and never overwrites a `CLAUDE.md` with other content. `references/claude-code.md` records how Claude Code loads AGENTS.md, CLAUDE.md and `.claude/rules/`.
- working-on-windows, guarding-repository: Claude Code forms of the omp rules in `assets/claude-rules/`: `powershell-utf8-bom.md` (`paths: **/*.ps1`) and `git-safety.md`, which is advice loaded every session because Claude Code rules have no command condition.
- keeping-docs-consistent: `scripts/docs_impact_claude_hook.py`, a SessionStart and Stop hook for Claude Code that lists the documents a session leaves out of date as non-blocking feedback (`additionalContext`); the settings entry is `assets/claude-hook/settings.json`, see `references/docs-impact.md`.

### Changed
- guarding-repository: `check_skills_lock.py` checks every copy a lock entry records under `targets` (a Claude Code only pin needs no `.agents/skills`), refuses a destination that is rooted, a network path or leaves the project through a link, fails on a skill in a pinned folder that the lock does not list (`--allow-unlocked FOLDER` for the project's own), and `--list-pinned` prints the folders for the scanner excludes; the example hook config excludes only the pinned folders of `.claude/skills/`, never the whole folder.
- install: a user-level lock destination is accepted only when it is the default folder or the one given with `--claude-target` (also on `verify` and `uninstall`); a Claude Code folder that leads outside the project is refused before anything is written; a recorded copy already gone is forgotten by `uninstall`; v0.4.0 pins whose `.agents/skills` is a link keep working.
- keeping-docs-consistent: the Claude Code hook keeps its state per project and session in the session's `scratchpad_dir` or a private per-user folder, writes it atomically, and stays silent on a `Stop` that is already continuing when the state cannot be saved; `settings.json` now points at `.claude/skills`, with `settings.windows.json` for `py -3`.
- writing-agents-md: `compile_claude_md.py` never writes through a link, reports a folder or an unreadable `CLAUDE.md` instead of failing, and accepts `@./AGENTS.md`.
- README: the automation targets omp and Claude Code; the danger-review extension, the RULES.md compile step and the model trigger evals stay omp. ROADMAP: the Claude Code target is delivered; the danger-review port remains, to be discussed with the owner.

## [0.4.0] - 2026-12-19

### Added
- checking-test-value: a skill split out of writing-selectable-tests (the `check_test_value.py` scan, its tests, `references/test-value.md`, an adapter template and trigger evals). This repository now runs its blocking rules over its own tests in pre-commit and `scripts/run_checks.py`.
- install: a skill may ship files the project keeps itself, listed in its `vendor.json` (`writing-selectable-tests`, `checking-test-value`). `install.py project --vendor-dest SKILL=FOLDER` copies them and records their hashes in the lock; a file it did not put there is never overwritten (`--adopt` takes it over once); `verify --project` fails on an edited, missing or extra copy. See INSTALL.md, Vendored files.
- reviewing-dangerous-commands: an `ask` nobody answers (Esc, Defer, no dialog, or no answer within `owner_dialog.timeout_minutes`, default 60) is pending, never a refusal. The dialog is now Defer (preselected), Yes, No; the call is blocked with a reason that forbids routing around it and tells the agent to continue independent work.
- reviewing-dangerous-commands: a pending queue (`queue.file`, `queue.expiry_hours`). A pending `ask` is listed as #N in a report (`danger_classify.py queue list`); at the owner's next prompt the extension offers the calls its session queued in one batch dialog. An approval lives only in the extension's memory, is used once for the exact call, and only while its rules, objects and named files are unchanged; the file approves nothing. See `references/queue.md`.
- writing-agents-md: `references/agent-rules.md`, recommended agent-behaviour rules, starting with the deferral rule (no answer means pending).
- maintaining-changelog-roadmap: `check_changelog.py --max-entry-chars N` caps the length of an entry; this repository uses 600.
- starting-agent-ready-project: a question for a light or full setup (entry command, fast checks, AGENTS.md; no test selection, no docs-impact), with a default from suite duration and repository size.
- CONTRIBUTING.md for people: setup, the one check command, hooks, branch and pull request rules, adding a skill. AGENTS.md links to it.

### Changed
- writing-selectable-tests: SKILL.md says when not to adopt selection (the suite runs in a few minutes; not Python with pytest) and no longer ships the test-value scan.
- README says the skill format is portable but the automation (danger-review extension, RULES.md compile step, model trigger evals) targets omp. CHANGELOG entries over 600 characters were reworded shorter, history included.
- CI runs Node 22 in every job, so the danger-review extension tests run instead of skipping.

### Fixed
- reviewing-dangerous-commands: the extension tests skip only when Node cannot strip TypeScript types (a probe of a one-line `.mts`, Node 22.18+ or 23.6+); a failure to load the extension itself fails the test.

## [0.3.0] - 2026-12-19

### Added
- writing-selectable-tests: `references/test-value.md`, how to judge whether a test is worth keeping (would a consumer-visible break make it fail?), with a bad and good pair for each weak form (source text, a constant compared with itself, a name that over-promises, duplicates, pinned prose, weak asserts) and how to keep a change detector knowingly.
- writing-selectable-tests: `scripts/check_test_value.py` with its tests, an AST scan for tests that cannot fail. Blocking rules decided from the files alone (`constant-assert`, `echo`, `source-text`) fail the check unless a baseline of `{test, reason}` entries lists them, and that baseline only shrinks; audit rules (`no-assert`, `weak-assert`, printed with `--audit`) guess and never fail it. Rules and baseline: `references/test-value.md`.

### Fixed
- writing-selectable-tests, recorder: a PowerShell `-Command` script (`pwsh -Command "..."`, `powershell -Command`, also through `cmd /c` or a POSIX shell) is recorded as the one program `pwsh` or `powershell`, with its words scanned for repository paths; its statements (`foreach-object`, `if`, `exit`) were recorded as programs, each making the test depend on the whole repository. A shell given by a path with a space is recognised and programs chained after it stay recorded. The recorder version is 3, so the first run after the update records every test again.
- `validate.py` and `check_sources.py` judged a `Checked` date "in the future" against the machine's local date, so a row dated in the author's time zone failed on a CI runner west of it; they now compare with the latest calendar date on Earth (UTC+14).
- writing-selectable-tests, recorder: `glob.glob` with an absolute pattern records the folder the pattern lists; it recorded a folder made by joining the pattern to the working folder, which does not exist.
- writing-selectable-tests, `check_test_map.py`: without a store (a fresh clone, CI) the check no longer skips everything behind `--opaque-baseline`. It loads the baseline (a missing or malformed one is exit 2), compares the map's `untraced` rules and empty-reads claims with it, and says in a note what it checked and what it skipped (the wide pairs and the unrecorded-test finding need a recorded run). `--update-baseline` without a store is refused instead of doing nothing, and a baseline pair whose test file is gone is a note.
- writing-selectable-tests, recorder: an absolute map path written as a separate argument (`--select-map C:/elsewhere/map.json`) made pytest choose another rootdir, so the project's configuration was not read. The map can now come from `--select-map=PATH` in one word or from the environment variable `SELECT_TESTS_MAP`; the separate form naming a path outside the start folder stops the recorder with a message that names both ways out. See `references/map-and-selector.md`.

## [0.2.0] - 2026-12-19

### Added
- README: a bilingual skill guide (`技能導覽 / Skill guide`), one row per skill with what it does and when to use it, linking each `SKILL.md`; it replaces the bare name lists. `scripts/validate.py` fails when the guide lacks a skill, links one that does not exist, or links one twice.
- maintaining-changelog-roadmap: cutting a release ends with publishing a release on the hosting platform for the tag, with the version's changelog section as notes; the adapter template names the command.
- setting-up-project-env: lint and format tool examples per language (`references/lint-format-tools.md`: Python Ruff for both, JavaScript and TypeScript Biome or ESLint with Prettier, Go, Rust, PowerShell), pointed to from section 3, with sources.
- guarding-repository: `references/server-side.md`, what server-side protection to propose and how to check it: branch protection, CODEOWNERS only when more than one party approves, the pattern syntax per platform (GitHub gitignore-style, last match wins; Gitea 28.4 anchored regular expressions, every matching line applies, an author-only line is waived), and a test pull request to confirm the requested reviewers, because invalid lines are skipped silently. Pointed to from step 8.
- writing-selectable-tests: a skill that runs only the tests a change can affect, found by recording what each test did instead of reading code, with the full suite as the safety net.
- writing-selectable-tests: `assets/select_tests_recorder.py`, a pytest plugin (needs coverage.py; also under pytest-xdist). Per test it records the repository files executed, imported, opened for reading or listed, and every program started with its arguments, in the test process and in each Python process the test starts. Collection work, session fixtures and work between tests are attributed to the tests that depend on them. Details: `references/model.md`.
- writing-selectable-tests: `scripts/select_tests.py` (standard library) compares the recorded content hashes with the files on disk, in the index (`--staged`) or in a commit (`--rev`) and prints the test files to run, or `ALL` with no store, a changed environment fingerprint or a stale stamp on a change outside `docs_only`. A store recorded at an older commit stays correct, because selection uses content, not a diff.
- writing-selectable-tests: what the recorder cannot see is declared in the map, `external_reads` per program and `untraced` rules per test; an undeclared program, an untraced Python child or a fork makes the test depend on the whole repository. `scripts/check_test_map.py` validates the map, reports unrecorded test files and ratchets what makes selection wide (`--opaque-baseline`, `--update-baseline`).
- writing-selectable-tests: where the whole suite runs does not assume CI. SKILL.md has a decision table (a CI job, b pre-push on the main branch, c a stamp gate for trunk-based projects, d a scheduled local run); `--stamp git:NAME` is shared by all worktrees and `--full-run -- CMD` records the stamp only after exit 0 on an unchanged, clean tree. The model reference explains why safety comes from the full-suite layer, citing the Google comprehensive-cycle paper and Datadog Test Impact Analysis.
- writing-selectable-tests: the tests record a synthetic project with a real pytest run, one scenario per way a test can depend on a file, xdist, an older-commit store, failed tests and partial runs (`-k`, `-m`, `--deselect`, `--lf`), on Linux and Windows. They drove several fixes: a module that collects no test has a record of its own, a read counts whoever made it, a Python child of the xdist controller is traced, a child started through `os.posix_spawn` counts as one process, and a `--lf` run writes no module records for files it skipped.
- guarding-repository: `scripts/prepush_tests.py` gains `--select-command` and `--select-timeout`, the hook point for a project's own test selection (for example the `select_tests.py` of writing-selectable-tests, copied into the project), `--full-refs` (a push to a listed ref such as the main branch runs the whole suite) and `--after-full-pass` (a command, the selector's stamp, runs after a passed full run). The selection command answers UTF-8 `ALL`, nothing, or one existing test path per line; any other answer, a failure or a timeout runs the whole suite.
- starting-agent-ready-project: `writing-selectable-tests` joins the apply order after `guarding-repository`, and a new questionnaire question asks where the full suite runs (default: CI when a CI config exists, otherwise the stamp gate plus a scheduled local run). The audit mode gains a Tests row and a section on adopting skills mid-project: existing violations go into a baseline the check reads and shrink as separate work, and the project's own conventions win over the skills' defaults.

### Changed
- PRINCIPLES §4.3: checks run by cost. Before a commit only the fast checks, before a push the tests the change can affect, and the whole suite at the layer the project chose (CI, a push rule for the main branch, or a stamp that forces it when stale) and at a release; without CI the developer's machine is the only gate. The whole suite before every commit is no longer a rule. structuring-docs, writing-agents-md, setting-up-project-env and this repository's AGENTS.md follow.
- PRINCIPLES §3.5: an asset that is a plugin for a tool (a pytest plugin) may import that tool and its documented packages; scripts stay standard library only.
- `scripts/run_checks.py --selected` runs one recorded pytest run of the test files the selector picks (all of them, with a stamp, on the first run or after a change to a file the map lists in `always_all`); CI keeps running every file. The pre-push hook of this repository uses it, and CI installs pytest and coverage so the recorder tests run.

## [0.1.0] - 2026-12-18

### Added
- LICENSE: the repository is MIT-licensed (Copyright (c) 2026 Julian Hsu); README gains a Licence section, a CI badge and a section on the layout (core `design/` and `development/` versus the `design/game/` domain pack) with the `install.py --select` forms that install one layer.
- CI: `.github/workflows/ci.yml` runs on pull requests and pushes to `main` with `contents: read` and a concurrency group that cancels superseded runs. One job runs on Ubuntu and Windows with Python 3.13, one on Ubuntu with Python 3.9, each as the single command `python scripts/run_checks.py --jobs 4`. The private forbidden-token list is written from the repository secret `DENYLIST` (masked, skipped when the secret is absent, as in forks).
- `scripts/run_checks.py`: the one command that mirrors CI locally. It byte-compiles every `*.py`, runs `validate.py`, `check_triggers.py`, `check_sources.py`, the changelog and roadmap lint, the docs lint of the root documents and both install dry runs, then every `**/scripts/test_*.py` under the repository, one interpreter per file with the EncodingWarning flags on Python 3.10+. A new test file needs no list; `--only`, `--list`, `--jobs`, `--fail-fast` and `-v` are options.
- `.pre-commit-config.yaml`: local hooks (`language: python`, no shell, verified with `uvx pre-commit run --all-files` on Windows) for validate, trigger evals, sources, changelog and roadmap lint, docs lint, secrets, guardrails, a Conventional Commits commit-msg check, a docs-impact commit-msg gate and a pre-push run of `run_checks.py`.
- `.agents/adapters/` for the skills now used on this repository: maintaining-changelog-roadmap, guarding-repository and keeping-docs-consistent (adapter, lint rules file and `.agents/docs-impact.json`).
- Model mode for trigger evals: `scripts/check_triggers.py --model-cmd "<command>"` builds one prompt per request that lists every skill as `name: description` (the metadata a harness shows before it loads a skill), runs the command, reads `{"skills": [...]}` from its answer and reports recall, precision, every miss with the skills the model chose, and unparseable answers. `--cache FILE` makes reruns free; the lexical mode stays the default and is what CI runs. The docstring has a working `omp -p` command and the generic form.
- Model mode, first full run: 164/164 recall and 0.988 precision with `anthropic/claude-haiku-5-5`; its options are `--skill`, `--limit`, `--jobs`, `--timeout`, `--min-recall` and `--min-precision`.
- Trigger evals: 42 harder requests, including near-miss negatives between sibling skills (hooks vs environment, handoff vs weekly report vs engineering record, decision vs changelog, game skill description vs writing a skill), and cases the model run showed to be legitimately shared by two skills are now listed for both; one ambiguous request names the game explicitly.
- reviewing-dangerous-commands: a judge refusal now has a way to the owner. omp gives the interceptor's refusal no channel back, so nothing the owner said in chat could unlock a refused call. The extension remembers, per session, every call it sent to the judge that never reached `tool_result`; the same text again, while the classifier still says `judge`, is raised to `ask` with "the judge model refused this call before". Yes runs it with the approval line for that one run and logs `owner-decision` with `detail: after judge refusal`; No, or no dialog, blocks it.
- reviewing-dangerous-commands: the generated judge-rule `message` now tells the agent the path: run the identical command once more unchanged and the reviewer asks the owner; never add a danger-review line. Regenerate the rule (`judge-rule`) after re-pinning and copy the extension again; `--check` reports the old block as stale. The design mirrors Claude Code's auto mode, where a blocked action can be approved and retried.
- writing-weekly-reports: a skill for a weekly (or any period) work report for a manager, colleagues or a client. It collects items from the commit history, the agent's session history and the files produced in the period, drops the adapter's excluded categories, rewrites each item in plain words using the adapter's glossary, groups by date and topic and fills the user's format; days without items are listed and the user is asked, never filled. Ships an adapter template and a report template.
- Sources for every recommendation: each skill has `references/sources.md`, a table `Claim | Source | Checked` (a primary URL or `house convention`, and the date the claim was last verified, or `unverified`), described in PRINCIPLES §5 and kept out of SKILL.md so it is never loaded while a skill is used. `scripts/validate.py` fails on a missing or malformed file or a SKILL.md that mentions it; writing-skills documents the file and ships `assets/sources-template.md`.
- `scripts/check_sources.py` lists rows older than `--stale-days` (default 365) and `unverified` rows as warnings (`--strict` fails on them), prints verified and unverified counts per skill, and with `--online` requests every URL.
- structuring-docs: README and CONTRIBUTING guidance (`references/readme-and-contributing.md`, skeletons in `assets/`): what each holds, what moves to docs/, one line plus a command block per step; the adapter template gains optional language and contacts fields.
- starting-agent-ready-project: a skill for starting a new project, or auditing an existing one, so coding agents can work in it safely from the first session. It explores the repository read-only, asks the owner one questionnaire (each question with a recommended default preselected and "Not decided yet"), and shows a proposal that classifies each rule with writing-agents-md's `where-a-rule-goes` (tool, skill, path rule, hard rule, AGENTS.md, nothing) before anything is written.
- starting-agent-ready-project: after approval the skill applies setting-up-project-env, guarding-repository, writing-agents-md, reviewing-dangerous-commands, keeping-docs-consistent, maintaining-changelog-roadmap, structuring-docs and recording-decisions in that order and verifies with crafted bad commits and a new session. An undecided answer becomes a roadmap owner decision with the default in use, and a safe default reaches AGENTS.md only as a `provisional` ask-before line. An existing project gets an audit table and no changes.
- writing-agents-md: growth rules and a size check. AGENTS.md names one task entry command, and a new tool changes that command's definition, not AGENTS.md; start short, add a line when the agent makes the same mistake twice or the user repeats a correction, and remove what a tool now enforces or the code shows. `scripts/check_instructions_size.py` reports lines and bytes of every AGENTS.md and its loaded chain and exits 1 over a cap (default 200 lines per file), with tests and a pre-commit example.
- keeping-docs-consistent: the example docs-impact map gains an `agents-entry` rule that requires AGENTS.md only when the file defining the task entry command changes, and the reference explains why a rule must not fire on every tool config change.
- writing-agents-md: hard rules reach omp subagents, which drop files named AGENTS.md. Lines wrapped in `<!-- hard-rules:start -->` ... `<!-- hard-rules:end -->` in the root AGENTS.md are copied by `scripts/compile_rules.py build` into `.omp/RULES.md`, which omp carries on every request, under a generated banner with the SHA-256 of the copied text. `check` exits 1 when the file is missing, stale or hand-edited; `build` refuses a file without markers and warns above `--max-bytes` (default 4000).
- writing-agents-md: `references/where-a-rule-goes.md`, an ordered decision table (enforce with a tool, skill, path-scoped rule file, hard rule, AGENTS.md, or do not write it) so rules need no manual classification; the owner is asked only when reversibility is unclear. The marker syntax is recorded as the default owner decision in the roadmap, and two overlapping trigger requests were replaced by two about where a rule goes.
- Encoding check in validation: `scripts/validate.py` fails on a text-mode `open()`, `Path.read_text()` / `write_text()`, `io.TextIOWrapper()` or text-mode `subprocess` call without `encoding=` in every bundled `*.py`, reporting `path:line: <call> without encoding=`; an explicit `encoding=None` counts as missing, binary modes and calls with `*args` / `**kwargs` are not judged. AGENTS.md has skill tests run with `-X warn_default_encoding -W error::EncodingWarning` (PEP 597) on Python 3.10+; several scripts' tests were fixed to pass explicit UTF-8.
- Trigger evals: every skill ships `evals/triggers.json` (5-8 requests that must find it, 3-5 near-misses that belong to a sibling), and `scripts/check_triggers.py` ranks each request against all skill descriptions with an offline BM25 score (no model calls): a should-trigger request must rank its skill in the top 3, a near-miss must not rank it first. It is a cheap proxy, not the harness's matching. Four descriptions gained words users say (`bug report`, `version`, `picks one of several options`, `reusable workflow`).
- Tests for every skill script that had none: lint_docs, check_changelog, check_decisions, generate_open_items and the five guarding-repository checks (commit message, secrets, guardrails, licences, skills lock), each in `scripts/test_<name>.py` and mentioned in its SKILL.md.
- keeping-docs-consistent: a docs-impact check so agents update the documents a change affects without being reminded. A project map (`docs-impact.json`) lists rules: path globs (with excludes and optional Conventional Commit types), the documents that must change, why, and the skill that updates them. `scripts/docs_impact.py` has modes `commit-msg`, `range A..B`, `session --base SHA` and `check-map`; the trailer `Docs-impact: none (<reason>)` waives with a reason of at least 10 characters.
- keeping-docs-consistent: the omp extension `assets/omp-extension/docs-impact.ts` runs `session` mode at `session_stop` and asks the agent to continue with the unmet list (once per distinct list, never blocking, fail open). An example map and `references/docs-impact.md` with the hook entry and install steps ship with it, tested in temporary git repositories and in node.
- writing-session-handoffs: a skill for the short file that lets a new agent session or another agent continue work in flight: running or half-applied items with the command that shows their state, next steps with stop conditions, files another agent owns, and what was not verified. Durable facts move first to the documents that own them and are only pointed to; there is one current handoff, and no file when nothing is in flight. Ships a handoff template and an adapter template.
- guarding-repository: snapshot hooks for a working tree shared by several agents. `scripts/precommit_snapshot.py install|uninstall|run` installs itself as the git `pre-commit` hook (pre-commit's own hook is kept as `pre-commit.snapshot-backup`). When the tree has unstaged changes or untracked files it runs pre-commit in a temporary worktree holding exactly the staged content, so pre-commit has nothing to stash and other agents' edits are never discarded; a clean tree runs pre-commit the normal way.
- guarding-repository: a hook that changes files in the snapshot fails the commit, saves a patch and prints how to apply it. New rule in SKILL.md, a snapshot field in the adapter template and tests in `scripts/test_precommit_snapshot.py`.
- reviewing-dangerous-commands: new optional adapter key `filesystem.scratch_paths`, a list of project-relative, git-ignored scratch folders such as `tmp`. A recursive delete of the folder or anything inside it passes without the judge, like the system temp folder; `..` is resolved first (`tmp/../src` is not scratch), a `cd` into the project is followed, `protected_paths` win over scratch, and a path built from variables stays `judge`. The key is validated (list of plain relative folder paths, no `..`, not `.`, no wildcards) and `check-adapter` reports it; existing adapters keep working.
- reviewing-dangerous-commands: deleting a branch that is already merged is `allow` instead of `judge`. `git branch -D b` passes when the tip of `b` is an ancestor of a protected branch or of a remote's `HEAD`; `git push <remote> --delete b` passes when the real tip from `git ls-remote` is an ancestor of that remote's protected tracking branch or `HEAD`. Git is asked live (5 s per question); any doubt keeps `judge`, merged into the current HEAD only does not count, protected-branch deletes stay `block`, and with several branches every one must be merged.
- guarding-repository: pre-push test selection. `scripts/prepush_tests.py` runs only the tests the pushed content needs, from the files between `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`: none when only documentation globs changed or the pushed tree already passed the whole suite on this workstation, a quick run when no slow-path glob changed, otherwise the full command; a git error or missing ref runs the full command. `assets/conftest-record-passed.py` records a tree only after a whole-suite pytest run with nothing skipped.
- guarding-repository: the `prepush-tests` entry of the example pre-commit config, optional adapter fields (test command, docs globs, slow paths, quick arguments), a testing section and `scripts/test_prepush_tests.py`. Existing adapters keep working.
- reviewing-dangerous-commands: code cells (language not `js`) and heredoc bodies fed to a Python interpreter are read as a Python syntax tree (`python_view`): only command sinks (`subprocess`, `os.system`, ...) and calls that carry string literals are reviewed, so strings that are plain data (`s.replace("vec-drop", "x")`, a commit message, `print`) no longer read as commands; source it cannot account for is reviewed as plain text as before.
- reviewing-dangerous-commands: new optional adapter keys `hook` (a project Python file whose `review(tool, text, **context)` adds findings) and `grants.ttl_minutes` (remember the owner's Yes for the same rule and object; new `grant` command). The verdict gains `findings`, `mark` and `context`, and the extension puts `# danger-review: reviewed|owner-approved|context: ...` first so the judge sees how the call was read. Existing adapters keep working.
- reviewing-dangerous-commands: a skill that reviews the commands an agent is about to run and sorts them into allow, judge, ask the owner or block. Read-only `oc`/`kubectl` verbs (`get`, `describe`, `logs`, `auth can-i`, ...) pass in any namespace; Secret reads and exec/rsh/cp/port-forward outside owned namespaces go to the owner; writes and deletes stay reviewed.
- reviewing-dangerous-commands: ships an omp extension, a classifier, a generated `toolInterceptor` judge rule that matches only borderline commands, an adapter template, a worked example adapter and tests. Project facts (owned namespaces, buckets, protected objects, rules) live in `.agents/adapters/reviewing-dangerous-commands/adapter.md`.
- reviewing-dangerous-commands: Kafka and Qdrant review (optional adapter keys `kafka.owned_topics`, `kafka.protected_topics`, `qdrant.owned_collections`, `qdrant.protected_collections`), writes and bucket creation in object storage, table-format maintenance (`CALL ….system.…`, `expire_snapshots`, `remove_orphan_files`) and SQL in inline interpreter code go to the judge, and `%load <file>` is reviewed by its content. Tool-cache deletes inside the project pass, a database-operator kind named `cluster` is no longer taken for a cluster-wide object, and a classifier error answers `ask`.
- reviewing-dangerous-commands: a command whose tool the classifier does not model (`az group delete`, `gcloud compute instances delete`, `terraform destroy`, an in-house CLI with `--force`) goes to the judge when it carries a delete or write word, instead of passing silently; known tools and read-only commands are unaffected. New optional adapter keys `unknown_tools.allow` and `unknown_tools.deny`; existing adapters keep working. The generated judge rule changes, so regenerate it (`judge-rule`) after re-pinning.
- reviewing-dangerous-commands: `help`, `Get-Help`, `Get-Command`, `tldr`, `whatis` and `apropos` count as text-only commands.
- posting-issues-and-prs: a platform-neutral skill for naming and labelling issues and pull or merge requests (Conventional Commits style title, `from:<team>` plus one `kind:*` label, survey the repository's conventions first), with an adapter template for platform calls and per-repository values.
- writing-skills: a skill for writing, generalising, reviewing and revising portable skills, with a SKILL.md template, an adapter template and a review checklist.
- Every skill's adapter step now reads the adapter and every AGENTS.md from the project root down to the folders it will change (PRINCIPLES §3.2), and validation checks that step.
- This changelog, backfilled from the repository history, and a roadmap of open work.
- Offline check that pinned skills still match the skills lock file, with an example pre-commit entry.
- Instruction-file guidance in writing-agents-md: size, what to cut, wording, scoped prohibitions and a completion-evidence template.
- Record-scope test in principle 1.8: a choice that changes what users experience or what the system does gets a decision record.
- Development skills: guarding-repository, writing-engineering-records, working-on-windows, writing-agents-md and setting-up-project-env.
- Design skills for changelogs and roadmaps, decision records, docs consistency and docs structure, plus game-design skills for balance simulation, data-driven content and game copy.
- Shared principles, an agent-readable INSTALL.md, and scripts that install, verify, update, remove and validate skills.

### Changed
- AGENTS.md: the merge rule waits for CI (`gh pr checks <n> --watch --fail-fast`) and merges only when it is green; the validation section names `python scripts/run_checks.py` as the one command that mirrors CI.
- Slimmer SKILL.md bodies, loaded on every trigger: reviewing-dangerous-commands (from about 9.9 KB to about 5.7 KB), writing-agents-md, guarding-repository, keeping-docs-consistent and starting-agent-ready-project keep only the decision model, steps with success checks, hard rules and pointers that say when to read which reference. The mechanism detail moved, rules unchanged, into references (new `omp-hard-rules.md`, `size-check.md`, `scripts.md`, `exploration.md`; "Adapter keys", "Smoke cases" and "Overview" sections). Descriptions are unchanged.
- reviewing-dangerous-commands: the classifier is split into the `scripts/dc_rules/` package (adapter, shell reading, kubernetes, git, file system, SQL and storage, unknown tools, Python view, grants, log, judge rule, orchestration) and its tests into `scripts/tests/test_dc_*.py` files that each run alone. `scripts/danger_classify.py` stays the entry point with the same commands, flags, output and exit codes, and `scripts/test_danger_classify.py` still runs every test. A project that pins the skill gets the package with it; a second copy of the package from another folder is refused.
- Local pre-commit hook examples (guarding-repository, writing-agents-md, keeping-docs-consistent) use `language: unsupported`, which pre-commit 4.4.0 introduced for the former `system` and says will lose the old name; the example notes the version needed.
- Repository rules (AGENTS.md): commit subjects follow Conventional Commits like pull request titles; agents push feature branches and merge their own pull requests once tests and validation pass, ask before a tag or release, and commit only from their own worktree.
- reviewing-dangerous-commands: command reading is stricter about what is a command. Arguments of `kubectl`, `oc`, `helm` and `git` stop at `|`, `||`, `&&`, `;`, `&`; a path or `.exe` name is a tool only at a command position; a quoted string without white space is not a command; quoted JSON is data except under `command`, `script`, `sql`, `args` and similar keys; `--dry-run` (not `=none`) and `helm template|lint|diff` are reads.
- reviewing-dangerous-commands: a first line starting with any `danger-review:` is refused (rule `approval-marker`) and a text naming the owner's grants file is refused (rule `grants-file`). The judge rule changes (marker guard, a context sentence in every question, a new message): regenerate it with `judge-rule` after re-pinning and copy the extension again. The extension timeout is 15 s and it refuses file tools aimed at the grants file.
- reviewing-dangerous-commands: for a tool the classifier does not model, strong delete words (`destroy`, `purge`, `wipe`, `drop`, `truncate`, `nuke`, `shred`, `erase`, `flushall`, `flushdb`, `terminate`, and `force` joined to a delete word) go to the owner (`ask`, rule `unknown-tool-strong-keyword`) instead of the judge, because the judge scored `terraform destroy -auto-approve` far below its threshold; weaker words (`delete`, `remove`, `reset`, `prune`, `uninstall`, bare `--force`) stay with the judge. A strong word inside a flag counts only as its first part (`--cap-drop` stays weak).
- reviewing-dangerous-commands: `unknown_tools.allow` still silences a listed command's words, strong ones too, and `unknown_tools.deny` still sends a command to the judge. The generated judge rule changes (the word `nuke` is added): regenerate it (`judge-rule`) after re-pinning.
- Skill entries go in the nearest AGENTS.md covering the paths the skill acts on; only repository-wide skills sit in the root file. The installer prints entries with a project-trigger placeholder instead of the skill description.
- Principles are omp-first: AGENTS.md is the single hand-written instruction source, other harness files are generated import-only targets, and skill copies, size caps and hard rules are handled per harness.
- Principles refined: accepted decision records change only in status, back-link or a typo fix; rules state scope and reason; only notable changes go in the changelog; scripts use explicit UTF-8; checks are project-declared.
- The forbidden-token list is a local, ignored file with a committed template; validation warns when it is empty.
- Decision records cover product and system decisions; tooling choices live in instruction files, adapters and the changelog.
- Pinning a copy into the project is the default install target; user-level install happens only on request.
- PRINCIPLES.md moved to the repository root and applies to every category; scripts discover any top-level category folder.

### Fixed
- CI: the denylist step counted and masked the comment line of the `DENYLIST` secret as a token (`10 token(s)` for 9); `#` lines are now skipped, as `validate.py` does.
- `scripts/test_check_triggers.py`: the fake model appended every call to one file from parallel processes, and on Windows a line could be lost (`2 != 3` on the Windows CI runner); each call now writes its own file.
- reviewing-dangerous-commands: after the split into `dc_rules`, a project hook that used the classifier's `_own_cli_text` failed with an AttributeError, and every call the hook saw went to the owner. The helper is public as `own_cli_text`, the names a hook may use are listed in `references/rules.md` ("Project hook") and a test keeps the entry exporting them.
- `scripts/install.py`, `check_decisions.py` and `generate_open_items.py` failed on Python 3.9 (`Path.write_text(newline=)` exists only from 3.10), although the scripts promise 3.9+; they now write bytes. The same call in six test files is replaced. Found by the new Python 3.9 CI job.
- reviewing-dangerous-commands: redirections are no longer arguments. `git push origin --delete b 2>&1 | tail -1` was read as deleting branches `b` and `2>&1`, which could never be proven merged; `2>&1`, `2>/dev/null`, `>out`, `>>log`, `&>out`, `<in` and the separated forms (`> out`, `2> err`) and their targets are now left out of the arguments of `git`, `kubectl`, `oc`, `helm` and of the unknown-tool keyword scan (`mytool sync > purge` is no longer a delete word).
- reviewing-dangerous-commands: transparent wrappers are not unknown tools. `timeout 60 git push origin --delete b` was judged for the word `timeout` and the `--delete` flag; the review now skips the wrapper with its flags and operands (`timeout [opts] DURATION`, `nice -n N`, `stdbuf -oL`, `env -i -u NAME VAR=v`, `sudo -u user`, `xargs -n N`, plus `nohup`, `time`, `command` and leading `VAR=value`) and judges the wrapped command; `timeout` and `stdbuf` join the wrapper list.
- reviewing-dangerous-commands: `gh pr merge ... --delete-branch` (or `-d`) is `allow`, not `judge`: `gh` deletes the head branch only after the merge succeeded and GitHub restores the head branch of a closed pull request. `gh api -X DELETE`, `gh pr close --delete-branch`, `gh repo delete` and every other delete word of `gh` stay reviewed.
- reviewing-dangerous-commands: a remote branch delete that is "not provably merged" now says why it may be wrong: the reason ends with "fetch the remote first if the branch was just merged" (the proof compares with the remote-tracking branches as last fetched, so a delete right after a merge cannot be proven).
- reviewing-dangerous-commands: a test used a real project collection name and job path; replaced with neutral ones (the validator finds such tokens only when a local `scripts/denylist.txt` exists).
- reviewing-dangerous-commands: a project `block` rule no longer fires on the message of a commit: the quoted value of `git commit|tag|notes|merge|revert` `-m`, `-am`, `--message` and of `gh pr|issue create|edit` `--title`, `--body` is not read by `block` rules when it is single-quoted or double-quoted without `$` or a backtick, so `git commit -m "docs: .env not printed"` passes a rule that forbids `.env`. A message the shell expands, `-F file`, heredoc messages and the rest of the line are read as before; `ask` and `judge` rules are unchanged.
- reviewing-dangerous-commands: the sample command given to the classifier's own `explain` or `classify` (`python danger_classify.py explain 'git branch -D x'`, also through `py -3`, `python3` and `uv run`, with global flags before the subcommand) is data, not a command: that segment is no longer reviewed as if the sample ran, so calling the reviewer no longer goes to the judge. Other segments of the line, other subcommands (`grant`, `log`, `judge-rule`, ...) and other scripts are read as before.
- reviewing-dangerous-commands: the agent kept writing `# danger-review: ...` lines because it saw them on its earlier calls (omp records the extension's returned input as the call text). The extension now strips those lines from the bash and eval tool calls the model is shown before each request (omp `context` event); the session file and the log keep them. Copy the extension again after re-pinning.
- reviewing-dangerous-commands: a `cd` was read only as "the folder moved", and a target such as `~/.omp/agent` counted as inside the project, so `cd ~/.omp/agent && rm -rf -- skills/x` was sent to the judge as a delete inside the project. The classifier now follows the current folder through `cd`, `pushd`, `popd`, `Set-Location`, `sl` and `chdir`: home forms (`~`, `$HOME`, `$env:USERPROFILE`, a bare `cd`) go to the home folder, absolute targets are taken as they are, relative ones are joined to the current folder, and `cd -`, `~user`, variables and `$(...)` make the folder unknown.
- reviewing-dangerous-commands: later relative deletes are judged at the real location: outside the project asks (`fs-outside`, naming the resolved path, which is also the grant object), a project subfolder stays inside so protected paths still match, the temp folder stays allowed, and an unknown folder still goes to the judge (`fs-after-cd`). Relative manifest files of `kubectl`/`oc` `-f` are read from the same folder. `cd /somewhere/else && rm -rf build` therefore changes from `judge` to `ask`.
- install: the lock's source is compared in normalised form (`.git`, trailing `/`, host case, `git@host:owner/repo`), so a re-pin with `--select` no longer drops the other skills' lock entries; when the sources truly differ, `--force` keeps the existing entries and prints a `[lock]` warning naming them and the old source.
- reviewing-dangerous-commands: an agent that copied the `# danger-review: ...` line from its earlier calls was refused by the classifier's `approval-marker` block and wasted calls. The extension now strips every leading `# danger-review:` / `// danger-review:` line before the prefilter, classifies the rest, and returns the stripped call with its own line when the verdict earns one; a `block` stays a block and the log gets `stripped forged marker`. The classifier keeps the `approval-marker` block for direct `classify` calls; copy the extension again after re-pinning.
- reviewing-dangerous-commands: a grant ignored the verb, so a Yes to `patch` of a protected object also covered `delete` of it for the grant's lifetime. The objects of the built-in Kubernetes, file, storage, Kafka and Qdrant `ask` findings now lead with the verb (`patch deployment/demo-db`, `rollout restart deployment/demo-db`, `delete data/raw`, `produce shared-events`), so grants are per verb and object; objects that name a scope or a kind stay not grantable. Grants stored before the change no longer match and the next call asks once more.
- reviewing-dangerous-commands: an owner's Yes is no longer overridden by the judge. omp runs the generated `toolInterceptor` rule after the extension and cannot see the owner's answer, so the judge could refuse a command the owner had just approved. The extension now puts `# danger-review: owner-approved` (`//` in a JavaScript cell) as the first line of an approved call, the generated judge pattern skips a text that starts with it, and the classifier refuses (`block`) a call that already carries it; a `%load` cell is not marked.
- reviewing-dangerous-commands: for a tool the classifier does not model, a delete word counts only in verb position (alone, first in a hyphenated verb such as `terminate-instances`, or in a flag): an option value (`--run-id drop-001`) or a name (`vec-drop`) no longer asks the owner or reaches the judge, while `terraform destroy`, `terraform plan -destroy`, `aws ec2 terminate-instances`, `redis-cli flushall` and SQL `DROP TABLE` are still caught. After re-pinning, copy the extension again and regenerate the judge rule.
- reviewing-dangerous-commands: SQL keywords (`DROP`, `TRUNCATE`, `DELETE FROM`, `UPDATE … SET`, `CALL`, `EXECUTE`) in the classifier and in the generated judge pattern count only as whole words, so `vec-drop`, `drop-001`, `my_drop` or `dropbox` no longer read as SQL; `DROP TABLE`, `TRUNCATE x` and SQL after `;`, a line end or a quote still match. Regenerate the judge rule after re-pinning.
- reviewing-dangerous-commands: heredoc bodies and commit messages that only `cat`, `tee`, `echo`, `printf` or `git commit` receive are data, so a document that mentions `drop` or `purge` no longer asks the owner; a body piped to a shell, fed to an interpreter or database client, or carrying `$(...)` under an unquoted delimiter is still reviewed, and SQL in `python - <<EOF` or `psql <<EOF` is now reviewed as code.
- Gaps found on Windows and in a repository without a remote: `check_changelog.py --no-link-refs` skips the link-reference requirement; `lint_docs.py` reads links only in files named by `link_extensions` (default `.md`), so `a[b](c)` in source code is no longer a dead link; the example pre-commit config excludes pinned skill copies under `.agents/skills/` from the secrets and guardrails hooks; INSTALL.md no longer hard-codes the skill count and names `uv run --no-project python` for the Microsoft Store `python` stub.
- A wrong token in the forbidden-token list.

[Unreleased]: https://github.com/YuDiHsu/dugout-skills/compare/v0.16.0...HEAD
[0.16.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.15.3...v0.16.0
[0.15.3]: https://github.com/YuDiHsu/dugout-skills/compare/v0.15.2...v0.15.3
[0.15.2]: https://github.com/YuDiHsu/dugout-skills/compare/v0.15.1...v0.15.2
[0.15.1]: https://github.com/YuDiHsu/dugout-skills/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.9.3...v0.10.0
[0.9.3]: https://github.com/YuDiHsu/dugout-skills/compare/v0.9.2...v0.9.3
[0.9.2]: https://github.com/YuDiHsu/dugout-skills/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/YuDiHsu/dugout-skills/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.7...v0.9.0
[0.8.7]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.6...v0.8.7
[0.8.6]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.5...v0.8.6
[0.8.5]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.4...v0.8.5
[0.8.4]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.3...v0.8.4
[0.8.3]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.8.3
[0.8.2]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/YuDiHsu/dugout-skills/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.8.0
[0.7.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.7.0
[0.6.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.6.0
[0.5.1]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.5.1
[0.5.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.5.0
[0.4.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.4.0
[0.3.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.3.0
[0.2.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.2.0
[0.1.0]: https://github.com/YuDiHsu/dugout-skills/releases/tag/v0.1.0
