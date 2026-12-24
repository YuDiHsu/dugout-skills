---
name: maintaining-changelog-roadmap
description: Keeps a project's CHANGELOG (Keep a Changelog 1.1.0, Semantic Versioning) and ROADMAP (Now/Next/Later) in step with the work, and lints both. Use before any commit that changes behaviour, rules, data, tooling or docs; when planning, starting, finishing, splitting or reprioritising work; when asked what is left to do; and when cutting or yanking a release.
---

# Maintaining a changelog and a roadmap

The changelog records what changed; the roadmap records what is left and in what order. A change is done only when both agree with the work, in the same commit.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.3, §4.1, §4.2, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/maintaining-changelog-roadmap/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing files); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Paths of the changelog and the roadmap, and the link-reference base URL.
- Entry language, the group prefixes (if any) and where entries of each group belong.
- Roadmap item field names, the status words, the owner-decision section name.
- The public interface that versioning is judged against, and the pre-1.0 rule.
- The lint command with its flags, and the order of other checks to run after it.

## When to do what
- A commit that changes behaviour, rules, data, formulas, numbers, tooling or docs adds a changelog entry under `## [Unreleased]` in the same commit.
- A commit that starts, finishes, splits, reorders or blocks a planned item updates the roadmap in the same commit.
- A commit that only edits the changelog or the roadmap needs no entry about itself, unless it changes the format.
- Not notable: whitespace, comment rewording, regenerating a generated file with no source change.

## Changelog rules
Details and examples: [references/changelog-format.md](references/changelog-format.md).
- Keep a Changelog 1.1.0, ISO 8601 dates, Semantic Versioning once a release exists. The intro links both specifications; do not rewrite it.
- `## [Unreleased]` is the first release heading, exactly once, always present (empty after a cut). Releases follow, newest first.
- Under a release use only Added, Changed, Deprecated, Removed, Fixed, Security, in that order, each at most once, never empty. Keep the English words so tools can parse them.
- One entry per line, written for a reader who did not see the commit: what is different, in one or two sentences, in the adapter's language; the account of how and why goes to the docs and the entry points there (the adapter may cap the length, `--max-entry-chars`). No hashes, file lists or number tables. Newest first inside a section.
- Docs describe the current state; "was X, now Y" belongs here. Do not copy outstanding work into the changelog; that is the roadmap.
- Link references sit together at the bottom, one per release heading, `[Unreleased]` included.

## Choosing the section
Added: new capability or document. Changed: existing behaviour or rule differs. Deprecated: still works, will go. Removed: gone. Fixed: a defect or inconsistency corrected. Security: access, secrets, abuse. Pick by meaning, not by size.

## Cutting a release
1. Choose the version (next section). A project without releases starts at 0.1.0.
2. Insert `## [x.y.z] - YYYY-MM-DD` directly under an empty `## [Unreleased]` and move the sections under it.
3. Update the link references: `[Unreleased]` compares the new tag with the branch head; each release links its compare or tag URL.
4. Run the lint, tag the commit that holds the cut, commit.
5. When the project is hosted on a platform with releases (GitHub, Gitea, GitLab), publish a release for the tag with that version's changelog section as notes; the adapter names the command.
6. A wrong release is never deleted or rewritten: mark its heading `[YANKED]` and say what to use instead in an entry of the next release.

## What the version means
The adapter names the public interface: whatever other code, data or people depend on. Take the highest that applies; examples in [references/versioning.md](references/versioning.md).
- MAJOR: an incompatible change to that interface. Before 1.0.0 the adapter may say it bumps MINOR instead.
- MINOR: backwards-compatible additions or rule changes.
- PATCH: fixes and tuning that keep the interface.
Pre-release suffixes follow SemVer and sort below the release.

## Roadmap rules
Item template and move rules: [references/roadmap-format.md](references/roadmap-format.md).
- Sections Now, Next, Later, then the adapter's owner-decision section. Order is priority; no dates.
- Each item is a `###` heading with the adapter's required field bullets. Done-when is observable: a check passes, a section is confirmed.
- Move items when work starts or scope shifts. A finished item is deleted from the roadmap and its outcome goes to the changelog in the same commit.
- The owner-decision section lists every open proposal that blocks work, with its source. When the owner decides, remove the row, update the documents and note it in the changelog.
- Link to the document that owns a number; do not copy the number.

## Script
`scripts/check_changelog.py` (Python 3.9+, standard library only; `--help` lists everything; tests in `scripts/test_check_changelog.py`) lints both files: title and intro links, release heading shape and order, dates, change types, empty sections, one-line entries, link references, roadmap sections, item fields, status words, relative links. Flags that let the adapter fit it to the project: file paths, `--entry-script`, `--group-prefixes`, `--max-entry-chars`, `--no-link-refs` (repository without a remote), `--roadmap-sections`, `--roadmap-fields`, `--statuses`, `--owner-section`, `--docs-field`. Reference: [references/check-changelog.md](references/check-changelog.md). When a committed hook must run it on machines without the skill, let the installer vendor it into the project's hook folder (`vendor.json`, `--vendor-dest`); never edit the copy. Starting files: `assets/CHANGELOG.template.md`, `assets/ROADMAP.template.md`.

## Report back
The entry added (section and group), the roadmap items moved or removed, and the lint exit status with any remaining message.
