# Contributing to package-skills

For people changing the skills or the scripts here. Rules for coding agents that go beyond this are in [AGENTS.md](AGENTS.md); what a skill must look like is in its "Authoring rules".

## Set up
Python 3.9 or newer (3.13 is what CI uses on Windows and Linux), git, and [uv](https://docs.astral.sh/uv/) on Windows, where `python` may be the Microsoft Store stub. Optional: pytest, coverage and pytest-xdist (the recorder tests of `writing-selectable-tests` run only with them) and Node 22.18 or newer (the tests of the `reviewing-dangerous-commands` extension skip without a Node that strips TypeScript types).
```sh
git clone https://github.com/YuDiHsu/package-skills.git && cd package-skills
cp scripts/denylist.example.txt scripts/denylist.txt   # then list your own project names in it; the file is git-ignored
```
The denylist keeps project names out of the skills (`scripts/validate.py` fails on a match); CI takes the same list from a repository secret.

## Checks
One command runs what CI runs: every `*.py` compiles, `scripts/validate.py`, the trigger, sources, changelog, roadmap and docs lints, the install dry runs, and every skill's tests.
```sh
python scripts/run_checks.py --jobs 4          # on Windows: uv run --no-project python scripts/run_checks.py --jobs 4
```
- Before a commit only the fast checks run: `uvx pre-commit run --all-files` (seconds).
- Before a push, the tests the change can affect: `run_checks.py --selected` (the pre-push hook runs it). The whole suite runs in CI on every pull request and on `main`, and you run it before you open a pull request.
- `--list` shows the steps, `--only compile|checks|installs|tests` runs a part. The checks and their flags are described in [AGENTS.md](AGENTS.md), "Validate".
- After you change a skill description or a `evals/triggers.json`, also run the model mode of `scripts/check_triggers.py` (never part of CI); its command is in "Validate" too.

## Hooks
`uvx pre-commit install` adds a commit hook (fast checks), a commit-message hook (Conventional Commits and the documents a change must update) and a push hook. Do not bypass them: fix what they report. In a worktree that several people or agents share, install hooks only where each of them has their own clone or worktree.

## Commits, branches and pull requests
- Commit subject: `type(scope): imperative summary`, in English, scope is the skill (or `install`, `validate`). Pull request titles follow the same convention.
- Branch names: `feat/...`, `fix/...`, `docs/...`, `chore/...`; branch from `origin/main`, one concern per branch.
- A change that alters behaviour, a rule, a script or a document users read adds an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) in the same commit, one or two sentences (the changelog lint caps an entry's length).
- Open a pull request, wait for CI (`gh pr checks <n> --watch --fail-fast`), merge when every check passed, then delete the branch. A red check is fixed in the branch, never merged over.
- Tags and releases belong to the owner.

## Adding a skill
Create `<category>/<skill>/` with `SKILL.md` (front matter, the `## Project adapter` section, the principles citation), `assets/adapter-template.md`, `references/sources.md` (a dated source row for every recommendation, read before it is written), `evals/triggers.json`, and tests under `scripts/` for any script. A script the using project must keep as its own copy is listed in the skill's `vendor.json`. Then add the skill to the tables in [INSTALL.md](INSTALL.md) and [README.md](README.md) and run the checks above. The skill [`writing-skills`](development/writing-skills/SKILL.md) holds the procedure; the rules are in [AGENTS.md](AGENTS.md), "Authoring rules".
