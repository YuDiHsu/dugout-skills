# Changelog format

Standard: [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) with [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html). The sections below add the conventions this skill relies on.

## File shape
```markdown
# Changelog
Intro that links both specifications.

## [Unreleased]
### Added
- Group: entry.

## [1.2.0] - 2000-01-31
### Changed
- Group: entry.

[Unreleased]: https://host/project/compare/v1.2.0...HEAD
[1.2.0]: https://host/project/compare/v1.1.0...v1.2.0
```
- The first release has a tag URL instead of a compare URL.
- Until a first tag exists, `[Unreleased]` points at the commit view of the working branch.

## Writing an entry
- One sentence, present tense, what is different for the people or systems that use the project.
- Good: `Tools: the linter now rejects an empty change section.` Bad: `Fixed stuff in lint.py (a1b2c3d)`.
- No hashes, no file lists, no tables of numbers: numbers belong to the document, report or log that owns them; link it if needed.
- Use the adapter's group prefix when the adapter defines groups, so related entries read together.
- Newest entry first inside its section: a new entry goes to the top of its section.
- Describe a retirement without writing the retired term when the project's lint bans it.

## One change, one section
A change that adds a capability and corrects a defect gets two entries in two sections. A change that renames something is Changed (plus Removed when the old name stops working).

## Yanked releases
A release found to be wrong keeps its entries. The heading gets ` [YANKED]` after the date. The next release says in Fixed or Changed what to use instead.

## Common mistakes
- Entries that narrate history inside current-state documents instead of here.
- A second `## [Unreleased]` after a merge; keep one, merge the sections.
- A section left empty after moving its entries; delete it.
- Wrapped or nested bullets; keep each entry on one line.
- Copying open work into the changelog ("not finished yet"); it belongs to the roadmap.
