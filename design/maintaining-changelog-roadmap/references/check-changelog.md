# check_changelog.py

`python scripts/check_changelog.py [flags]`: Python 3.9+, standard library only, prints problems as `file:line: message` on stderr.

Exit status: 0 clean, 1 problems found, 2 usage error or missing file.

## What it checks
Changelog
- First line is a `# ` title; the intro links Keep a Changelog 1.1.0 and Semantic Versioning 2.0.0 (skip with `--no-intro-links`).
- Exactly one `## [Unreleased]`, first among the release headings.
- Other headings match `## [x.y.z] - YYYY-MM-DD` (optional ` [YANKED]`), valid dates, strictly descending versions and non-increasing dates, no duplicates.
- Change types are among the six standard ones, once each, in standard order, never empty; entries are one-line `- ` bullets, optionally at most `--max-entry-chars` long.
- Every release heading has an https link reference (skip with `--no-link-refs`); link references sit together at the bottom.

Roadmap
- Sections in order, then the optional owner-decision section.
- Each `###` item carries every required field; status word is allowed; the docs field links or names a `file`; item titles are unique; relative links resolve.

## Flags
| Flag | Default | Use |
| :--- | :--- | :--- |
| `--changelog PATH`, `--roadmap PATH` | `./CHANGELOG.md`, `./ROADMAP.md` when neither is given | Lint only the file(s) named when at least one is given. |
| `--entry-script none\|cjk\|latin` | `none` | Require entries to contain that script, to keep entries in the project's language. |
| `--group-prefixes A,B` | off | Each entry starts with one of the prefixes and a colon (ASCII or full-width). |
| `--max-entry-chars N` | off | An entry (the text after `- `) has at most N characters, so a long account goes to the docs the entry links; 0 is off. |
| `--no-intro-links` | links required | Skip the specification links check. |
| `--no-link-refs` | references required | Skip the link-reference requirement, for a repository with no remote to link to. References that exist must still be https. |
| `--roadmap-sections` | `Now,Next,Later` | Section headings in order. |
| `--owner-section NAME` | off | Heading that must exist after the last section. |
| `--roadmap-fields` | `Status,Goal,Deliverables,Done when,Depends on,Docs` | Required bullet names. |
| `--status-field`, `--statuses` | first field; `In progress,Not started,Blocked` | Field holding the status and its allowed words; empty `--statuses` disables. |
| `--docs-field` | `Docs` | Field that must link or name a file; empty disables. |

## Wiring it in
Run it from a pre-commit hook or the project's check command; the adapter records the exact command line with its flags so every agent runs the same one.
