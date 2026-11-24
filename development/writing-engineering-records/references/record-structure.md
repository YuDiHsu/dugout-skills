# Record structure and evidence

## Sections (rename to the project's language in the adapter)
1. Purpose and scope: one to three sentences; in scope and out of scope.
2. Basis: table mapping requirement sections to what the step does, including deviations.
3. Architecture and flow: one paragraph, then diagrams.
4. Components and versions: every version has a source column.
5. Data: tables, columns, content.
6. Implementation: repository files and every object created on a shared service.
7. Verification method: preconditions, runnable commands, acceptance table (V1, V2, ...).
8. Results: one row per acceptance item with the measured value and the evidence source.
9. Limits and unverified items: limits (L1, ...) and unverified items (U1, ...), each with a follow-up action and a status.
10. Revision log.

A section that does not apply keeps its heading and says why. Extra material goes into appendices after the last section.

## Evidence rules
- Only facts that were run, read or measured. Each value in versions and results traces to a command output, a log line, a repository file, a service response or a commit.
- Copy numbers exactly; compare every number with its source before finishing.
- State time zones.
- Planned but not run, run but not checked, or inferred: an unverified item with the reason. Never describe it as done.
- A failed or partial result is reported as failed with the measured value.
- No secrets, tokens or keys, even masked; names of secrets are fine.
- Cite repository files, commands, logs and requirement documents; not chats, sessions or the tools used to write code. State the basis of a decision and its date, not who made it.

## Status vocabulary
One fixed set of words, mapped to the project language in the adapter: resolved, verified, kept by design, merged into <item>, open, unverified. Each status names its evidence or what it waits on. Never delete a limit or unverified row; change its status.

## Why records keep history
Requirements documents and current-state docs describe what is true now. An engineering record is a delivered snapshot of one step: it keeps a version and a revision log and is an explicitly named history log (PRINCIPLES §1.3). Corrections bump the version and add a revision row; they do not create a second record.
