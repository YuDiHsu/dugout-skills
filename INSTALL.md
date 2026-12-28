# Installing the skills (for coding agents)

This file is written for an agent. Follow the steps in order; each step ends with a success check. Run commands yourself; no human step is needed except where a step says to ask the user.

What gets installed: the skills in the category folders (today `design/` for general design work, `design/game/` for game design and `development/` for software development), each with its copy of the shared `PRINCIPLES.md` as `references/PRINCIPLES.md`. Tools scan one level (`<skills folder>/<name>/SKILL.md`), so the nested repository folders are flattened: every skill becomes a folder named after the skill, and `PRINCIPLES.md` is copied into each as `references/PRINCIPLES.md`.

| Group | Folder in this repository | Skills |
| :--- | :--- | :--- |
| `design` | `design/<skill>/` | `maintaining-changelog-roadmap`, `recording-decisions`, `keeping-docs-consistent`, `structuring-docs` |
| `design/game` | `design/game/<skill>/` | `tuning-balance-with-simulation`, `designing-data-driven-content`, `writing-game-copy` |
| `development` | `development/<skill>/` | `guarding-repository`, `writing-engineering-records`, `working-on-windows`, `writing-agents-md`, `writing-skills`, `setting-up-project-env`, `posting-issues-and-prs`, `reviewing-dangerous-commands`, `writing-session-handoffs`, `starting-agent-ready-project`, `writing-weekly-reports`, `writing-selectable-tests`, `checking-test-value` |

Choices to make before you start (ask the user only if the task does not say):
- Which skills: all (default), one group, or named skills.
- Where: a project (pinned copy, the default), user level (all projects on this machine), or both. Default: pin into the project the user is working in; install at user level only when the user asks for it.
- Which harness: `--agent ID[,ID...]` or `all` on `user`, `project` and `uninstall`; the ids are the entries of `scripts/harnesses.json` (shipped: `omp`, the default, with the shared `.agents/skills` folder, `claude`, Claude Code, `.claude/skills`, and `codex`, Codex CLI, which reads `.agents/skills` too). Only when the project uses another harness; section 7.

The installer `scripts/install.py` (Python 3.9+, standard library) does every step below on Windows, macOS and Linux. Every step also has a manual form, so the script is optional.

## Quick try without a clone (npx)
With Node.js, the third-party [`skills`](https://www.npmjs.com/package/skills) tool installs from GitHub:
```sh
npx skills add YuDiHsu/dugout-skills --list                                                     # show the skills
npx skills add YuDiHsu/dugout-skills --skill writing-selectable-tests --agent claude-code       # run in the project folder
```
Success: the skill's folder in the project has `SKILL.md` and `references/PRINCIPLES.md`. Use it to try a skill. It installs the skill folders only: it does not copy the scripts a skill lists in `vendor.json` into the project's hooks, and `install.py verify` does not check its copies. To pin skills in a project, follow the steps below; do not use both for one skill.

## 0. Prerequisites
1. `git --version` prints a version. Success: exit status 0.
2. For the script: `python --version` (Windows may need `py -3 --version`, or `uv run --no-project python --version` when uv is installed; macOS and Linux may need `python3 --version`) prints 3.9 or newer. Success: version at least 3.9. Without Python, use the manual commands. On Windows `python` may be the Microsoft Store stub, which opens the Store or prints nothing; use `py -3` or `uv run --no-project python` in place of `python` in every command below.
3. The target folder is writable. Success: you can create the folder in the next step.

If a check fails, see "Failure handling".

## 1. Get the repository
Choose `<REPO>`: Windows `%USERPROFILE%\src\dugout-skills`, macOS and Linux `~/src/dugout-skills`.
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git <REPO>      # first time
git -C <REPO> pull --ff-only                                         # when it already exists
```
Success: `git -C <REPO> rev-parse HEAD` prints a 40-character hash, and `<REPO>/PRINCIPLES.md` and `<REPO>/INSTALL.md` exist.

To install a released version instead of the newest `main`, check out its tag first: `git -C <REPO> checkout --detach vX.Y.Z` (releases and their notes: https://github.com/YuDiHsu/dugout-skills/releases; what changed in each: `CHANGELOG.md`). A project pin records the commit either way.

The repository was called `package-skills` before v0.8.6. GitHub redirects the old address; in a clone made before, run `git -C <REPO> remote set-url origin https://github.com/YuDiHsu/dugout-skills.git`. A project pinned under the old name is taken over with `project <PROJECT> --force`, the same command as any update.

Optional integrity check: `python <REPO>/scripts/validate.py` exits 0 and prints `validation passed: N skill(s)`, N being the number of skills in the repository.

## 2. Install at the user level
Target folder, one folder per skill:

| System | Skills folder | Example skill folder |
| :--- | :--- | :--- |
| Windows | `%USERPROFILE%\.agents\skills\` | `C:\Users\<you>\.agents\skills\recording-decisions\` |
| macOS | `~/.agents/skills/` | `/Users/<you>/.agents/skills/recording-decisions/` |
| Linux | `~/.agents/skills/` | `/home/<you>/.agents/skills/recording-decisions/` |

Rules (the script and the manual commands follow the same ones):
- Flatten: `design/game/writing-game-copy/` becomes `<skills folder>/writing-game-copy/`.
- A skill that is not there is installed. One that is there with identical content is left alone. One that is there with different content is never overwritten silently: the script reports a conflict and exits 1; pass `--force` (or `FORCE=1` / `$Force = $true` in the manual commands) to replace it. Replacing removes the old folder first, so deleted files do not linger.
- Nothing outside the skill folders is touched, except the lock file `<skills folder>/../skills.lock.json` that the script writes.

Script (preview first; `--dry-run` writes nothing):
```sh
python <REPO>/scripts/install.py user --dry-run
python <REPO>/scripts/install.py user                     # all skills
python <REPO>/scripts/install.py user --select design     # the four general skills
python <REPO>/scripts/install.py user --select design/game
python <REPO>/scripts/install.py user --select development
python <REPO>/scripts/install.py user --select writing-game-copy recording-decisions
```
`--target DIR` installs into another skills folder (for tests). Success: exit 0 and one `[install]`, `[replace]` or `[unchanged]` line per selected skill.

Manual, PowerShell (Windows):
```powershell
$Repo = "$HOME\src\dugout-skills"; $Dest = Join-Path $HOME ".agents\skills"; $Force = $false
$Groups = @("design", "design\game", "development")      # keep one entry to install only that group
New-Item -ItemType Directory -Force $Dest | Out-Null
foreach ($g in $Groups) {
  Get-ChildItem (Join-Path $Repo $g) -Directory | Where-Object { Test-Path (Join-Path $_.FullName "SKILL.md") } | ForEach-Object {
    $t = Join-Path $Dest $_.Name
    if (Test-Path $t) { if ($Force) { Remove-Item -Recurse -Force $t } else { Write-Warning "exists, skipped: $t"; return } }
    Copy-Item -Recurse $_.FullName $t
  }
}
```
Manual, POSIX shell (macOS, Linux):
```sh
REPO="$HOME/src/dugout-skills"; DEST="$HOME/.agents/skills"; FORCE=0
mkdir -p "$DEST"
for f in "$REPO"/design/*/SKILL.md "$REPO"/design/game/*/SKILL.md "$REPO"/development/*/SKILL.md; do   # drop one glob to install one group only
  [ -e "$f" ] || continue
  src=$(dirname "$f"); name=$(basename "$src"); t="$DEST/$name"
  if [ -e "$t" ]; then if [ "$FORCE" = 1 ]; then rm -rf "$t"; else echo "exists, skipped: $t"; continue; fi; fi
  cp -R "$src" "$t"
done
```
Success: each selected skill has `<skills folder>/<name>/SKILL.md` and `<skills folder>/<name>/references/PRINCIPLES.md`.

## 3. Pin a copy in a project (optional, recommended for shared projects)
The project holds an exact copy so other machines, CI and remote sessions use the same skill versions. Project hooks and docs refer to `.agents/skills/<name>/...` inside the project, never to `~/.agents`. Do not edit the copies: change a skill upstream, or put project facts in an adapter.

Preconditions: `<PROJECT>` is the project root (a folder that exists); the repository at `<REPO>` has no uncommitted changes to `PRINCIPLES.md` or the category folders and has a commit, because the lock records the commit.

Script:
```sh
python <REPO>/scripts/install.py project <PROJECT> --dry-run
python <REPO>/scripts/install.py project <PROJECT> [--select ...] [--scaffold-adapters]
```
This writes `<PROJECT>/.agents/skills/<name>/` for each selected skill and `<PROJECT>/.agents/skills.lock.json`. `--scaffold-adapters` also creates any missing `<PROJECT>/.agents/adapters/<name>/adapter.md` from the skill's template and prints the lines to add to the project's AGENTS.md. `--allow-uncommitted` pins even without a commit (the lock then records `commit: null` and is not reproducible; use only for tests).

Manual: run the commands of step 2 with `$Dest = "<PROJECT>\.agents\skills"` / `DEST="<PROJECT>/.agents/skills"`, then write `<PROJECT>/.agents/skills.lock.json`:
```json
{
  "source": "<output of: git -C <REPO> remote get-url origin>",
  "commit": "<output of: git -C <REPO> rev-parse HEAD>",
  "skills": { "<name>": { "path": "design/<name>" }, "<game-skill-name>": { "path": "design/game/<game-skill-name>" } }
}
```
List every installed skill under `skills`. (The script also records a content `sha256` per skill, which lets `verify` detect edits to the copies.)

Success: `<PROJECT>/.agents/skills.lock.json` exists, its `commit` is a 40-character hash, and every listed skill has a folder with `SKILL.md`. Commit the `.agents/` changes in the project through its normal review.

### Vendored files (skills that ship scripts the project must keep itself)
Some skills (`writing-selectable-tests`: `select_tests.py`, `check_test_map.py`, the recorder; `checking-test-value`: `check_test_value.py`; `keeping-docs-consistent`: `docs_impact.py`, `lint_docs.py`; `maintaining-changelog-roadmap`: `check_changelog.py`; `writing-agents-md`: `compile_rules.py`; `guarding-repository`: `precommit_snapshot.py`, `prepush_tests.py`) ship files that the project's hooks and test runs call without the skill: they are listed in the skill's `vendor.json` and copied, flat, into one folder per skill that the project names. The Agent Skills front matter has no field for a file list, so the manifest is a separate file. Only `project` vendors; a user-level install does not.
```sh
python <REPO>/scripts/install.py project <PROJECT> --select writing-selectable-tests checking-test-value \
    --vendor-dest writing-selectable-tests=tools/testsel --vendor-dest checking-test-value=tools/testsel
```
- `--vendor-dest SKILL=FOLDER` (repeatable) names the folder, relative to the project root, with no `..`, no absolute path and nothing that leaves the project (a symbolic link out is refused too); two skills may share a folder if their file names differ. Record the folder in the skill's adapter. It is kept in the lock (`skills.<name>.vendor`: `dest` and the sha256 of every file), so an update needs the option only the first time. A skill that ships files and gets no folder is installed without them and the output says so. Changing a folder later: `uninstall --project --select <skill>`, then install with the new one.
- An update overwrites and deletes only files the previous lock entry lists (a file the new version no longer ships is deleted). A file already in the folder that the lock does not list is never overwritten: the install fails, names the file and says what to do. If it is an older hand-made copy of the skill's file, read the difference, then repeat with `--adopt`: it takes over the files named in `vendor.json` once, replaces each with the pinned version and prints which of them differed (a file with another name is never touched). An edited copy of a listed file is refused too, unless `--force` discards the edit.
- What the using project does: mark the folder generated in `.gitattributes` (`<folder>/** linguist-generated=true`), leave it out of its linters and type checkers, never edit a copy (fix the skill upstream and re-pin), and commit the folder with the `.agents/` changes. `verify --project` then fails when a copy differs from the pinned version, is missing, or a managed file the pinned skill no longer ships remains.

### Adapters (once per project and skill)
A skill is generic; the project's facts live in `.agents/adapters/<name>/adapter.md`.
1. Copy `<skill folder>/assets/adapter-template.md` to `<PROJECT>/.agents/adapters/<name>/adapter.md` (`--scaffold-adapters` does this).
2. Fill every line from the project's repository: manifests, scripts, existing documents. Ask the user once for anything you cannot find. Never invent a path or a command. Keep each adapter short; link to project documents instead of copying them.
3. Register the skill in the nearest AGENTS.md covering the paths it acts on (PRINCIPLES §3.1; the root file only for repository-wide skills), one line per skill: `` - `<name>`: <project-specific trigger>. Adapter: `.agents/adapters/<name>/adapter.md`. ``
Success: every registered skill has an adapter file without remaining `<placeholder>` text, and AGENTS.md names it.

## 4. Verify
Script:
```sh
python <REPO>/scripts/install.py verify                       # user level
python <REPO>/scripts/install.py verify --select all          # also require every skill to be present
python <REPO>/scripts/install.py verify --project <PROJECT>   # the project pin
python <REPO>/scripts/install.py verify --against-source      # warn about skills older than <REPO>
```
It lists each installed skill and checks that the front-matter `name` equals the folder name and that content still matches the lock; for a project it also checks every vendored file against the lock and the pinned skill. Success: exit 0 and the last line starts with `verification passed`.

Manual, PowerShell:
```powershell
Get-ChildItem $Dest -Directory | ForEach-Object {
  $md = Join-Path $_.FullName "SKILL.md"
  if (Test-Path $md) {
    $n = (Select-String -Path $md -Pattern '^name:\s*(\S+)\s*$' | Select-Object -First 1).Matches.Groups[1].Value
    "{0,-40} {1}" -f $_.Name, $(if ($n -eq $_.Name) { "ok" } else { "NAME MISMATCH ($n)" })
  }
}
```
Manual, POSIX shell:
```sh
for d in "$DEST"/*/; do [ -f "$d/SKILL.md" ] || continue; b=$(basename "$d")
  n=$(sed -n 's/^name:[[:space:]]*//p' "$d/SKILL.md" | head -1 | tr -d '\r')
  [ "$n" = "$b" ] && echo "ok  $b" || echo "NAME MISMATCH $b ($n)"; done
```
Success: every selected skill is listed with `ok`, and each has `references/PRINCIPLES.md`.

## 5. Update
1. `git -C <REPO> pull --ff-only`. Success: exit 0 (a non-fast-forward means the clone has local edits; do not discard them, ask the user).
2. Preview: `python <REPO>/scripts/install.py user --dry-run` (or `project <PROJECT> --dry-run`). Lines marked `[replace]` would change; `CONFLICT` means the installed copy differs from the source.
3. Apply with `--force`: `python <REPO>/scripts/install.py user --force`. For a project, run `project <PROJECT> --force`, then read the project's `git diff` for `.agents/` and commit it through normal review; the lock records the new commit.
4. Run step 4. Success: `verification passed`, and `--against-source` prints no warning.
Manual: repeat step 2 with `FORCE=1` / `$Force = $true`, then update `commit` in the lock.

## 6. Uninstall
Script (only folders this repository installed, or unmodified copies of its skills, are removed; use `--force` for modified ones):
```sh
python <REPO>/scripts/install.py uninstall --dry-run
python <REPO>/scripts/install.py uninstall                         # user level, all skills
python <REPO>/scripts/install.py uninstall --select design/game    # a group or named skills
python <REPO>/scripts/install.py uninstall --project <PROJECT>
```
Vendored files of a removed skill are removed with it when unedited (`--force` removes edited ones too); the folder goes when it is empty.
Manual: delete `<skills folder>/<name>/` for each skill (`Remove-Item -Recurse -Force` or `rm -rf`) and remove its entry from `skills.lock.json` (delete the file when no skills remain). Adapters under `<PROJECT>/.agents/adapters/` and AGENTS.md lines belong to the project; remove them only if the user asks.
Success: the skill folders are gone and `verify` no longer lists them.

## 7. Other harnesses (optional further targets; Claude Code and Codex CLI ship)
The Claude Code parts (skills in `.claude/skills`, the `CLAUDE.md` import, `.claude/rules`, the docs-impact Stop hook, the danger review hook) were checked on a live Claude Code 2.1.353 on Windows on 2026-12-21; what is still unverified is listed in `development/reviewing-dangerous-commands/references/claude-code.md`.

`scripts/harnesses.json` in `<REPO>` is the one registry of per-harness facts: for each harness its id, skills folders (project and user level), instruction file name, import syntax and hop limit, native AGENTS.md support (with the first version), always-loaded file and size cap, minimum version, path-scoped rules folder and format, and the sources each fact comes from. A harness is added by an entry there, never by a change to a script: `install.py` reads it for `--agent` and the folders, and writes the facts of every harness a project pins for into the project's lock (`harnesses`, plus the registry's `version` and `sha256`), so the project's own scripts (`check_skills_lock.py`, `check_targets.py`, `compile_claude_md.py`, `check_instructions_size.py`) never read this repository. `python <REPO>/scripts/validate.py` checks the registry. Claude Code is the shipped second harness: it scans `.claude/skills/<name>/SKILL.md` in a project and `~/.claude/skills/<name>/SKILL.md` at user level, not `.agents/skills`. Everything below is for a project that uses a harness besides omp, and each part is optional. The danger review of `reviewing-dangerous-commands` has a Claude Code form too, a hook (below).

**Skills.** `<ID>` is a registry id (`claude` below); several are comma-separated, `all` names every one.
```sh
python <REPO>/scripts/install.py project <PROJECT> --agent all --dry-run      # preview: one line per copy
python <REPO>/scripts/install.py project <PROJECT> --agent all                # every registry harness: .agents/skills and .claude/skills
python <REPO>/scripts/install.py project <PROJECT> --agent codex              # Codex CLI: .agents/skills
python <REPO>/scripts/install.py project <PROJECT> --agent claude             # .claude/skills only
python <REPO>/scripts/install.py user --agent all [--claude-target DIR]       # ~/.claude/skills (DIR for tests); --<ID>-target for any other harness
```
- The default stays the registry's primary harness, `--agent omp`, so nothing changes for a project that does not use another one. Every copy is identical. The one lock `.agents/skills.lock.json` records each copy as `skills.<name>.targets.<ID>` with its `dest` (relative to the project; `~/...` or absolute at user level) and `sha256`; an entry installed for omp only keeps the older form without `targets`. A project that installed `--agent claude` only has no `.agents/skills` folder, and the lock stays at `.agents/skills.lock.json` (next to the omp folder at user level). `--agent both`, the v0.5 spelling, is now `--agent all` (or `omp,claude`).
- Lock shape: next to `source`, `commit` and `skills`, the lock has `registry` (`{"version", "sha256"}` of the registry file it was written from) and `harnesses` (`{ID: facts}`: the registry entry without its sources, for every harness a skill has a copy for). Removing the last copy for a harness drops its facts; the facts of the others stay as recorded until the next install refreshes them.
- A lock written before v0.6.0 (v0.4.0 omp only, or v0.5.x `targets` without `harnesses`) is read unchanged by `install.py verify` and `uninstall`, and the project-side scripts fall back to their built-in omp and Claude Code figures and say so in their output; the next `project --force` adds `registry` and `harnesses`.
- A copy the lock records is refreshed by every later install of that skill, whatever `--agent` says; `--agent` only adds a target. Vendored files (`--vendor-dest`) are unchanged: they are copied once per project and checked against the pinned skill, whichever copy it is.
- `verify` (`verify --project <PROJECT>`) checks every recorded copy: name, content hash, a missing or edited copy. Edit a file in `.claude/skills/<name>/` and it fails with that path; restore it with `project <PROJECT> --agent all --force`. In another harness's folder only the copies the lock records are checked (the project's own skills there, whose `name` is optional, are listed as `unmanaged`). `verify --against-source` also warns when the lock's facts differ from this repository's registry.
- `uninstall --project <PROJECT>` removes every copy the lock records when it is unedited, never a folder it did not put there (another skill in `.claude/skills` stays); `--agent claude` removes only the Claude Code copies and puts the lock entry back to the older form. A recorded copy that is already gone is forgotten with the entry (and the vendored files go with the last copy).
- A project that already pinned with v0.4.0 keeps working unchanged, also when `.agents/skills` is a link or junction to a shared folder: a folder whose registry entry says `link_allowed` (omp's) is taken as written. Every other harness's folder must be a real folder inside the project; the install refuses (exit 2, nothing written) when it, or a recorded destination, leads outside it.
- User level: the lock records `~/...` or an absolute path, and every command accepts only the default folder or the one named with `--target` (omp) or `--<ID>-target` (`verify` and `uninstall` take them too, so name them again when you installed with them); a relative, network or other destination in the lock is refused.
- Commit `.claude/skills/` with the `.agents/` changes, as the folder is the project's shared skills location. `.claude/settings.local.json` is a developer's private file and stays out of git.

**Codex CLI.** `install.py project <PROJECT> --agent codex` (or `user --agent codex`) installs into `.agents/skills` (`~/.agents/skills` at user level, override with `--target`), which omp uses too: `--agent omp,codex` copies each skill once and records it under both, `uninstall --agent codex` then drops only that record and keeps the files, and a project pinned for omp alone gets no Codex record until you ask for it. The facts were read on 2026-12-28 (sources in `scripts/harnesses.json`); **no live Codex session was run for this version**.

- Codex 0.95.0 or later (the first release that reads both skills folders). Since 0.176.0 Codex lists skills to the model by name and location only by default, so a skill is less likely to be picked from your request alone: name it (`$skill-name`, or `/skills`), or set `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`.
- Instructions: Codex reads `AGENTS.md` itself, so nothing is compiled. It reads one file per folder from the project root down to the folder it was started in (`AGENTS.override.md` first), not the files of other subfolders, and together at most `project_doc_max_bytes` (32 KiB by default); what is beyond is cut off. `check_targets.py` fails when a folder path is over 32768 bytes, also if you raised the setting.
- **Hooks.** The danger review and the docs-impact reminder run in Codex as hooks of `<PROJECT>/.codex/hooks.json`. A project has one such file, so merge the blocks; do not replace the file. The project must be trusted in Codex.
  1. Danger review (needs the project's adapter; options stand before the command): `python <PROJECT>/.agents/skills/reviewing-dangerous-commands/scripts/danger_classify.py --root <PROJECT> --part hooks codex-settings` prints the block to merge; with `--part rules` it prints the file `<PROJECT>/.codex/rules/danger-review.rules`, without which the owner is never asked and nothing that needs an answer runs. Then the same command with `--check <PROJECT>/.codex codex-settings` must exit 0. In a project without Claude Code every call the judge would decide goes to the owner, unless the adapter sets `judge.backend` to `api`.
  2. Docs-impact reminder (needs the project's map): merge `design/keeping-docs-consistent/assets/codex-hook/hooks.json`.
  3. Start Codex in the project and trust the hooks in `/hooks`. **Until then, and after every change of a block, Codex skips them without review.** No script can check this: ask for one command the adapter blocks and see it refused.
  Details and limits: `reviewing-dangerous-commands/references/codex.md` and `keeping-docs-consistent/references/docs-impact.md`. Tested on Codex CLI 0.180.0 with a stand-in for the model; no real model was used.
- The git hooks (`guarding-repository`, `keeping-docs-consistent`'s commit message gate) run in git and work the same with Codex.

**Adding a harness.** Add an entry to `<REPO>/scripts/harnesses.json` under `harnesses` (copy the `claude` entry, change the id and every fact, cite a source with a date for each), run `python <REPO>/scripts/validate.py`, then `install.py project <PROJECT> --agent <ID> --dry-run` shows its copies and `verify --project <PROJECT>` checks their hashes. For a harness whose `instructions.generate` is `import-only`, `compile_claude_md.py build --harness <ID>` writes its instruction file; the facts it needs are all in the lock. `scripts/test_harness_registry.py` does this with a made-up third harness.

**Compile check.** `check_targets.py` (guarding-repository) regenerates every target in memory from the lock and diffs it. Copy it with `check_skills_lock.py`, and add it to the pre-commit config (`assets/pre-commit-config.example.yaml`, entry `skill-targets`):
```sh
python <PROJECT>/.agents/skills/guarding-repository/scripts/check_targets.py --project <PROJECT> [--registry <REPO>]
```
It fails on a skill copy that is missing, edited or stale, an instruction file next to an AGENTS.md that is missing, edited or no longer imports it (`CLAUDE.md` holds only a banner and `@AGENTS.md`), an always-loaded file over its harness's size cap, and harness facts in the lock that no registry would accept (a path as a file name, a folder outside the project). With `--registry <REPO>` (a clone) it reads the registry at the lock's commit and fails when the lock's facts differ from it, so a hand-edited lock is caught; a registry that changed since is a warning to re-pin. With `--registry <file>` a difference from that file fails. It also warns about the same skill at user level with another hash.

**Instructions.** Claude Code reads `AGENTS.md` itself (v2.1.277 or later) only while no `CLAUDE.md` exists on the path; one `CLAUDE.md` (also a developer's private `CLAUDE.local.md`) makes it ignore `AGENTS.md`. When the project declares Claude Code, generate import-only files and keep `AGENTS.md` the one source:
```sh
python <PROJECT>/.agents/skills/writing-agents-md/scripts/compile_claude_md.py build <PROJECT> --dry-run   # --harness <ID> for another harness
python <PROJECT>/.agents/skills/writing-agents-md/scripts/compile_claude_md.py build <PROJECT>
python <PROJECT>/.agents/skills/writing-agents-md/scripts/compile_claude_md.py check <PROJECT>    # pre-commit hook: exit 1 when stale
```
It writes `CLAUDE.md` (a banner comment and `@AGENTS.md`) next to every `AGENTS.md` and never overwrites a `CLAUDE.md` with other content (reported, exit 1). Nothing is generated for a project that does not declare Claude Code.

**Rules.** The omp rule assets have Claude Code forms in `.claude/rules/`: copy `development/working-on-windows/assets/claude-rules/powershell-utf8-bom.md` (the `paths` front matter scopes it to `.ps1` files) and, if wanted, `development/guarding-repository/assets/claude-rules/git-safety.md`. The second is advice loaded every session: Claude Code rules have no command condition, so it cannot fire when `git push --force` is about to run.

**Stop hook for docs impact.** `keeping-docs-consistent` ships `scripts/docs_impact_claude_hook.py`, the Claude Code counterpart of its omp extension: at `Stop` it lists the documents the session's changes leave out of date and lets Claude continue with the list; it never blocks. Install the skill for Claude Code (`--agent claude` or `both`), which puts the script at `.claude/skills/keeping-docs-consistent/scripts/`, and merge this into `<PROJECT>/.claude/settings.json` (`design/keeping-docs-consistent/assets/claude-hook/settings.json`, shared with the team; `.claude/settings.local.json` for one developer):
```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3",
            "args": [
              "${CLAUDE_PROJECT_DIR}/.claude/skills/keeping-docs-consistent/scripts/docs_impact_claude_hook.py"
            ]
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3",
            "args": [
              "${CLAUDE_PROJECT_DIR}/.claude/skills/keeping-docs-consistent/scripts/docs_impact_claude_hook.py"
            ],
            "timeout": 30,
            "statusMessage": "Checking which documents the changes affect"
          }
        ]
      }
    ]
  }
}
```
Exactly what to edit, and when:
- **Windows:** `python3` does not exist there. Use `design/keeping-docs-consistent/assets/claude-hook/settings.windows.json` instead, which is the same file with `"command": "py"` and `"-3"` as the first element of each `args` (exec form needs a real executable; `py.exe` is one).
- **Skill installed with `--agent omp` only (the default):** the script is in `.agents/skills`, so replace `.claude/skills` by `.agents/skills` in both `args` paths. `--agent claude` or `all` needs no edit.
- **Map elsewhere than `.agents/docs-impact.json`:** add `"--map", "<path relative to the project>"` to `args` after the script path.
- **Uncommitted work already there at session start:** the hook records those paths with their content when the session starts and leaves them out until they change, so a session that edits nothing is not reminded and `claude -p` returns its answer as the final result. Limit: a file that was clean at the start and that another agent edits in the same working tree during the session is still counted for this session; the `commit-msg` hook stays the gate.
The hook needs the project's map (the skill's "Docs impact" section). Success: `echo '{"hook_event_name":"Stop","session_id":"t","cwd":"<PROJECT>"}' | python3 <script> --project-dir <PROJECT>` (`py -3` on Windows) prints one JSON line with `additionalContext` while a rule is unmet and nothing otherwise. The hook keeps its per-session state in the session's own scratch folder, or in a private per-user folder of the temporary folder (details in the script's `--help`).

**Danger review hook.** `reviewing-dangerous-commands` ships `scripts/claude_hook.py`, a PreToolUse and PostToolUse hook that runs the skill's classifier before Bash, PowerShell and the file tools. It is an assistive layer, not a sandbox, and needs Claude Code 2.1.332 or later (on an older version a failing hook lets calls through, and a skill's injected commands are not reviewed). Install the skill for Claude Code (`--agent claude`, above), then print and merge the settings: `python <PROJECT>/.claude/skills/reviewing-dangerous-commands/scripts/danger_classify.py --root <PROJECT> [--platform windows] claude-settings` (merge `hooks` and `permissions.deny` into `<PROJECT>/.claude/settings.json`); `--check <PROJECT>/.claude/settings.json` before `claude-settings` exits 1 when a handler or rule is missing or a key switches the review off. The adapter keys `judge` and `claude_code`, the headless and managed-settings procedures and the Claude Code limits are in the skill's `references/claude-code.md`.

## Failure handling
| Symptom | Cause | Action |
| :--- | :--- | :--- |
| `git` not found | Not installed or not on PATH | Install git, reopen the shell, repeat step 0. |
| Clone fails (network, authentication) | No access | Report the exact error to the user; do not retry blindly. A local copy of the repository can be used as `<REPO>`. |
| `pull --ff-only` fails | Local edits or diverged history | Do not reset or discard anything; report and ask. |
| Python missing or older than 3.9 | Environment | Use the manual commands. |
| Windows: `python` opens the Microsoft Store or prints nothing | `python` is the Store stub | Use `py -3` or `uv run --no-project python` instead. |
| `CONFLICT (differs ...)`, exit 1 | A folder with that name exists with other content (an older version, a local edit, or an unrelated skill with the same name) | Look at the difference; if it is an old version of this skill, repeat with `--force`; if it is unrelated or edited, ask the user. |
| `no commit yet` / `uncommitted changes`, exit 2 (project) | The pin would not describe a real version | Commit in `<REPO>` (or pull a committed version) and repeat. |
| Permission denied | Folder not writable | Choose another `--target` or fix permissions; never run with elevated rights unless the user asks. |
| `verify`: `NAME MISMATCH` | A folder was renamed or copied wrongly | Reinstall that skill with `--force`. |
| `verify`: `MODIFIED` | The copy was edited after install | Restore it (`--force`) or move the change into the skill upstream or the project's adapter. |
| `verify`: skill missing | Partial install | Repeat step 2 or 3 for it. |
| Install fails with `exists but the lock does not list it` | A file at the vendor folder that this tool did not put there | Read the difference; `--adopt` takes over the files named in `vendor.json`, or choose another folder with `--vendor-dest`. |
| `verify`: a vendored file `differs from the pinned version`, is `missing`, or is an `extra managed file` | The copy was edited or deleted, or the lock is behind the pinned skill | Restore it with `project <PROJECT> --force`; never edit a copy, fix the skill upstream. |
| Windows path too long or access denied on `.git` | Deep clone path | Clone closer to the drive root (for example `C:\src\dugout-skills`). |
| Agent does not list the skills | The tool scans another folder or needs a restart | Check the tool's skills folder setting; restart the session. The folder layout here is the common `~/.agents/skills/<name>/SKILL.md`; a tool that scans another folder is a harness of `scripts/harnesses.json` (Claude Code scans `.claude/skills` only): install with `--agent <ID>` or `all`, or add the harness to the registry (section 7). |

## Success criteria in one place
- Prerequisites: git and (for the script) Python 3.9+ answer `--version`.
- Repository: `HEAD` hash printed; `PRINCIPLES.md` present at the root.
- User install: each selected skill folder has `SKILL.md` and `references/PRINCIPLES.md`; `verify` exits 0.
- Project pin: the lock file lists every installed skill with repository URL and a 40-character commit; `verify --project` exits 0.
- Adapters: filled, registered in AGENTS.md.
- Update: `verify --against-source` has no warnings. Uninstall: `verify` lists none of the removed skills.
- Other harnesses (section 7): `--agent all` puts identical copies in the folder of every harness in `scripts/harnesses.json` (`.agents/skills` and `.claude/skills`), the lock lists each under `targets` and records the harness facts under `harnesses`, `verify` passes, `check_targets.py` passes, an edited copy makes both fail, and `uninstall` removes only the recorded copies.
