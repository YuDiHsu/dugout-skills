---
name: writing-weekly-reports
description: "Writes a weekly (or any period) work report for a person's manager, colleagues or client: collects what was done from the commit history, the agent's own session history and the files produced in the period, drops the excluded categories, rewrites each item in plain words without code names, paths or internal ids, groups it by date and topic, and fills the user's format. Use when the user asks for a weekly report, 週報, 周報, 工作報告, 本週做了什麼, a status update, a summary of this week's work or a list of what was done between two dates."
---

# Writing a weekly report

A weekly report tells people outside the work what got done. They do not know the code, the tools or the internal names, so every item is a result in plain words. The work is in finding everything, not only what was committed.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §3.2, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/writing-weekly-reports/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (the changelog, the documents folder, git); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The report language and the reader (manager, colleagues, client).
- The default output format, used when the user gives none.
- The categories never reported (for example tooling, agent setup, local environment).
- The record sources to read, as literal commands or paths, and the time zone of the dates.
- A glossary from internal terms to the plain words used instead.

## Steps
1. Fix the period. Default: Monday to today in the adapter's time zone. State the dates you used in the reply. Success: a start and an end date.
2. Collect candidate items from every source, not only commits. Work without a commit is common (a document saved elsewhere, a review, a revised file, a one-off investigation):
   - the commit history of the period (each commit date, not the push date);
   - the agent's session history of the period, when the harness keeps one (user requests and what was delivered);
   - files created or changed in the period in the adapter's report and output folders;
   - the changelog's unreleased entries, to confirm what an item amounts to.
   Success: a list of items, each with a date and the source it came from.
3. Drop what is excluded: the adapter's categories, items the user named as excluded, routine merges, reverts of work done in the same period, and repeated fixes of one item (keep the result). Success: no remaining item falls in an excluded category.
4. Merge items that are one piece of work spread over several commits or days into one line, under the day it was finished.
5. Rewrite each item in the report language for the adapter's reader:
   - say the result or the effect, not the mechanism ("alerts are no longer lost", not the function that writes them);
   - replace every internal term using the glossary; drop code names, file paths, ids, branch names, commit hashes, version strings that mean nothing to the reader;
   - keep numbers the reader can use (counts, sizes, pass rates); drop the ones only the code needs;
   - one line per item, no item longer than about two lines.
   Success: a reader without access to the code understands every line.
6. Group and format: use exactly the format the user gave; else the adapter's default; else `assets/report-template.md`. Group by date when the format has dates, then by topic headings; keep 2-6 topics per date. Do not add sections, intros or summaries the format does not have.
7. Report gaps: list the days in the period with no item found, and ask the user to add work that left no record (meetings, calls, reviews). Do not invent items to fill a day.

## Rules
- Report only what a source shows was done. Planned or half-done work is written as in progress, never as finished.
- No internal names: when a term is not in the glossary and has no plain equivalent, describe what it does.
- No credentials, hosts, personal data or customer data in the report.
- The format the user gives in the request wins over the adapter's default; when the user changes the format, redo the whole report in the new one.
- The report goes in the reply unless the user asks for a file.

## Report back
The report itself in the requested format, then (outside it) the period used, the sources read, the days without items, and any item you were unsure how to describe.
