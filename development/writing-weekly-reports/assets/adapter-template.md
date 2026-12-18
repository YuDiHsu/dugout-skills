# Adapter: writing-weekly-reports

Copy to `.agents/adapters/writing-weekly-reports/adapter.md` in the project and fill every line. Keep it short.

## Facts
- Report language: `<language, for example Traditional Chinese (Taiwan)>`.
- Reader: `<manager | colleagues | client>`; what they know: `<for example: the product, not the code>`.
- Time zone for dates: `<IANA name or UTC offset>`; week starts on: `<Monday>`.

## Default format
Used when the user gives none (see `assets/report-template.md` for the shape):
```
<format>
```

## Never reported
- `<category, for example agent skills and instruction files>`
- `<category, for example local development environment setup>`

## Record sources
Literal commands or paths, read in this order:
- Commits: `<command, for example git log --since=<start> --until=<end+1> --date=short --pretty="%ad %s">`.
- Session history: `<how to read the agent's past sessions, or "none">`.
- Output folders: `<folders where reports and deliverables are saved>`.
- Changelog: `<path>`.

## Glossary
| Internal term | Plain words |
| :--- | :--- |
| `<term>` | `<plain words>` |
