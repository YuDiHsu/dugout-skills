# Contributing to dugout-skills

For people changing the skills or the scripts here. Rules for coding agents that go beyond this are in [AGENTS.md](AGENTS.md); what a skill must look like is in its "Authoring rules".

## Set up
Python 3.9 or newer (3.13 is what CI uses on Windows and Linux), git, and [uv](https://docs.astral.sh/uv/) on Windows, where `python` may be the Microsoft Store stub. Optional: pytest, coverage and pytest-xdist (the recorder tests of `writing-selectable-tests` run only with them) and Node 22.18 or newer (the tests of the `reviewing-dangerous-commands` extension skip without a Node that strips TypeScript types).
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git && cd dugout-skills
cp scripts/denylist.example.txt scripts/denylist.txt   # then list your own project names in it; the file is git-ignored
```
The denylist keeps project names out of the skills (`scripts/validate.py` fails on a match); CI takes the same list from a repository secret.

## Checks
One command runs what CI runs: every `*.py` compiles, `scripts/validate.py`, the trigger, sources, changelog, roadmap and docs lints, ruff and pyright, the install dry runs, and every skill's tests.
```sh
python scripts/run_checks.py --jobs 4          # on Windows: uv run --no-project python scripts/run_checks.py --jobs 4
```
- On Windows, run the checks in WSL: the full run took 2 min 3 s there with `--jobs 6` against 6 to 9 min on Windows (starting processes is what is slow). `wsl bash scripts/wsl_checks.sh` copies the working tree (without `.git`) into the WSL file system and runs the full checks; `wsl bash scripts/wsl_checks.sh <command>` runs one command at that copy's root. The distribution needs `git`, `rsync`, `uv` and Node 22.18 or newer on the script's `PATH`; the script's default command brings the pinned test packages, ruff and pyright. What behaves differently on Windows (paths and drive letters, the omp extension, process trees and wall-clock limits: `test_dc_rules.py`, `test_dc_extension*.py`, `test_dc_wallclock.py`) still needs a native run when you change it.
- ruff (`ruff.toml`: names that do not exist, unused imports) and pyright (`pyrightconfig.json`) must report nothing. Without them installed the run skips both and says so; `uv run --no-project --python 3.13 --with-requirements .github/requirements/lint.txt python scripts/run_checks.py --only lint --require-lint` runs just them. Fix what they report; do not add `noqa` or `type: ignore`. After changing a version in a `.github/requirements/*.in` file, remake its `.txt` with the command in that file's head; to take newer versions, add `--upgrade`. Before each release is a good time: nothing updates these files by itself.
- Before a commit only the fast checks run: `uvx pre-commit run --all-files` (seconds).
- Before a push, the tests the change can affect: `run_checks.py --selected` (the pre-push hook runs it). The whole suite runs in CI on every pull request, and you run it before you open a pull request.
- CI reports three checks on a pull request. A pull request that changes only `*.md` files runs the suite in the two Linux jobs and none in the Windows job, which passes at once. A push to `main` runs only the ubuntu-latest Python 3.13 job, for the README badge. `scripts/ci_scope.py` decides, and runs everything when it cannot list the changed files.
- `--list` shows the steps, `--only compile|checks|lint|installs|tests` runs a part. The checks and their flags are described in [AGENTS.md](AGENTS.md), "Validate".
- After you change a skill description or a `evals/triggers.json`, also run the model mode of `scripts/check_triggers.py` (never part of CI); its command is in "Validate" too.
- The three task evals (`python scripts/run_task_evals.py`) call a model, so they are run by hand before a release (see Releasing); their `--self-test` is part of `run_checks.py`.
- Online source checks run weekly in their own workflow (`.github/workflows/sources-online.yml`, `check_sources.py --online --strict`), not on pull requests; GitHub emails a failed scheduled run to whoever last changed its cron line. Run `python scripts/check_sources.py --online` yourself after changing sources.

## Hooks
`uvx pre-commit install` adds a commit hook (fast checks), a commit-message hook (Conventional Commits and the documents a change must update) and a push hook. Do not bypass them: fix what they report. In a worktree that several people or agents share, install hooks only where each of them has their own clone or worktree.

## Commits, branches and pull requests
- Commit subject: `type(scope): imperative summary`, in English, scope is the skill (or `install`, `validate`). Pull request titles follow the same convention.
- Branch names: `feat/...`, `fix/...`, `docs/...`, `chore/...`; branch from `origin/main`, one concern per branch.
- A change that alters behaviour, a rule, a script or a document users read adds an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) in the same commit, one or two sentences (the changelog lint caps an entry's length).
- Open a pull request, wait for CI (`gh pr checks <n> --watch --fail-fast`), merge when every check passed, then delete the branch. A red check is fixed in the branch, never merged over.
- Tags and releases belong to the owner.

## Releasing
Tags and releases belong to the owner; the steps, in order, with the changelog cut described in `maintaining-changelog-roadmap` (Cutting a release):
1. Everything for the release is merged to `main` and CI is green. Cut the changelog (`[Unreleased]` becomes the new version) and merge that.
2. By hand, with a model: `python scripts/run_task_evals.py --out .task-evals/<version>.json` (`make-test-selectable` of `writing-selectable-tests`, `write-adapter` and `write-adapter-pipeline` of `reviewing-dangerous-commands`; one agent session per task and mode, `--agent-cmd` names another agent such as Claude Code). It is needed when the release changes one of those two skills. It compares with `.task-evals/latest.json` (git-ignored) and then merges this run into it per task and mode, so a rerun of the tasks concerned (`--task`, `--mode`) keeps the rest; keep that file between releases. Fix every task that fails with the skill and every regression, or say in the release notes why one stays. The runner is not a sandbox: the agent approves its own tool calls, and the runner only removes cloud and cluster credentials from the agent's environment (its docstring, Safety), so run it on a workstation where a stray command costs nothing.
3. Push the tag `vX.Y.Z` on the merge commit. The workflow `release-triggers.yml` runs the model trigger evaluation (`claude-haiku-5-5`, recall at least 0.97, precision at least 0.92, justified in the workflow) and fails when a variable is missing or a floor is missed. Watch it: `gh run watch` on the run for the tag. The floors were measured through omp, so the first run of this job is the first measurement on its own path.
4. Only when that run passed: `gh release create vX.Y.Z --verify-tag --title vX.Y.Z --notes-file <that version's changelog section>`. A run that failed for configuration or sampling (a missing variable, a refused exchange, an outage, a miss that a second sample does not repeat) is run again on the same tag: open the run and choose "Re-run failed jobs", or `gh run rerun <run-id> --failed`; do not re-tag. A run that fails again because a description stopped being found is fixed in a new commit and a new tag (a published tag is never moved); no release is created for the red tag.

Set-up the workflow needs once (owner): the four repository variables `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`, `ANTHROPIC_SERVICE_ACCOUNT_ID` and `ANTHROPIC_WORKSPACE_ID` (Settings, Secrets and variables, Actions, Variables; IDs, not secrets) and the Anthropic federation rule: `subject_prefix` exactly `repo:YuDiHsu@46337820/dugout-skills@1469611366:ref:refs/tags/v*` (the trailing `*` makes it a prefix match; GitHub's `sub` carries the owner and repository ids after `@`, so the name-only form never matches), audience `https://api.anthropic.com`, and the claims `repository_owner=YuDiHsu`, `repository=YuDiHsu/dugout-skills`, `event_name=push`, `repository_owner_id=46337820`, `repository_id=1469611366`. There is no API key secret and no manual trigger: the rule accepts only a run started by the push of a `v*` tag, and a re-run of that run. For a run on a workstation set `ANTHROPIC_API_KEY` in your own shell and install the `anthropic` package and use `scripts/anthropic_ask.py` as the `--model-cmd` (see its docstring; its tests skip without the package: `uv run --no-project --with anthropic python scripts/test_anthropic_ask.py`).

### Task evaluations: first measured run (2026-12-21)

Default command (omp print mode, model `anthropic/claude-haiku-5-5`), Windows, one run per task and mode.

| Skill | With skill | Without skill |
|---|---|---|
| checking-test-value | 3/3 | 3/3 |
| reviewing-dangerous-commands | 3/3 | 0/3 |
| writing-selectable-tests | `make-test-selectable` pass; `skip-selection-for-a-fast-suite` pass; `set-up-selection` 3 of 5 runs passed | `make-test-selectable` fail; `skip-selection-for-a-fast-suite` pass; `set-up-selection` fail |

One run per task is noise (`set-up-selection` passed 3 of 5), so these numbers do not prove a benefit.

Three of the nine tasks were kept (owner, 2026-12-24):
- `make-test-selectable`: the only task where the skill's guidance, not its tools, changed the result.
- `write-adapter`, `write-adapter-pipeline`: the agent writes the adapter, so no unit test covers that step, and a protected resource it leaves out is not reviewed and gives no error. The baseline cannot pass them (it has no adapter format): run them with `--mode with`, as a smoke test after a change to the skill.

Dropped: the three of checking-test-value and `skip-selection-for-a-fast-suite` (the baseline passes them too), `classify-without-running` (the classifier's own tests cover it) and `set-up-selection` (its checks refused a working setup in another folder). Add a task only when it covers a step an agent does, that no unit test can check.

### Task evaluations: after the skills were shortened (2026-12-29)

Same command and model (`anthropic/claude-haiku-5-5`), Windows.

| Question | Result |
|---|---|
| Did the shortening for 0.11.0 make a kept task worse? | `write-adapter`, `write-adapter-pipeline`: pass (one run each). `make-test-selectable`: 4 of 6 passed after, 3 of 3 before; its guidance in SKILL.md did not change, and the runs are too few to tell the two apart. |
| Can the six weak forms in checking-test-value's `references/test-value.md` go from 70 lines to 12? (a new task: a suite that mixes worthless tests with tests that only look worthless) | full text 5 of 5, short text 3 of 5, no skill 4 of 5. Every failure was the same: a refusal test that accepts any reason. |

So the full text stays: nothing shows that the short one is as good. The new task was not kept, because the baseline mostly passes it too.

## Adding a skill
Create `<category>/<skill>/` with `SKILL.md` (then `python scripts/validate.py --sync-principles` adds its copy of the principles) (front matter, the `## Project adapter` section, the principles citation), `assets/adapter-template.md`, `references/sources.md` (a dated source row for every recommendation, read before it is written), `evals/triggers.json`, and tests under `scripts/` for any script. A script the using project must keep as its own copy is listed in the skill's `vendor.json`. Then add the skill to the tables in [INSTALL.md](INSTALL.md) and [README.md](README.md) and run the checks above. The skill [`writing-skills`](development/writing-skills/SKILL.md) holds the procedure; the rules are in [AGENTS.md](AGENTS.md), "Authoring rules".
