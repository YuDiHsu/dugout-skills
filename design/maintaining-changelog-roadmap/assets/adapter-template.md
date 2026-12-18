# Adapter: maintaining-changelog-roadmap

Copy to `.agents/adapters/maintaining-changelog-roadmap/adapter.md` in the project and fill every line. Keep it under 60 lines; link to project documents instead of copying them.

## Paths
- Changelog: `<path>`; roadmap: `<path>`.
- Link-reference base URL for compare and tag links: `<url>`; until a tag exists, `[Unreleased]` points at `<url>`.
- Release on the hosting platform: `<command that publishes a release for a tag with the changelog section as notes, or none>`.

## Language and formats
- Entry language: `<language>`. Group prefixes (or "none"): `<prefix>:`, `<prefix>:`, ...
- Roadmap sections: Now, Next, Later, then the owner-decision section named `<name>`.
- Roadmap item fields in order: `<field>`, ...; status words: `<word>`, ...; the status field is `<field>`; the docs field is `<field>`.

## Rules
- Public interface (what versioning is judged against): `<list>`.
- Pre-1.0 rule: `<for example: MINOR may break the interface until 1.0.0>`.
- Which numbers must not be copied here and where they live instead: `<documents or logs>`.
- Terms the project's lint bans in the changelog: `<see the lint rules file, or none>`.

## Checks
In order: `<lint command with flags, e.g. python <skill>/scripts/check_changelog.py --changelog ... --roadmap ... --entry-script ...>`, then `<other checks>`.

## See also
- `<project documents or nested AGENTS.md that state related rules>`.
