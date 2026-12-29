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
- Good: `Tools: the linter now rejects an empty change section.` Bad: `Fixed stuff in lint.py (a1b2c3d)`.
- Use the adapter's group prefix when it defines groups.
- Describe a retirement without writing the retired term when the project's lint bans it.

## One change, one section
A change that adds a capability and corrects a defect gets two entries in two sections. A change that renames something is Changed (plus Removed when the old name stops working).
