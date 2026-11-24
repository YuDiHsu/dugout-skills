# Sources of truth, routing and mirrors

Principles: [Write the Docs, documentation principles](https://www.writethedocs.org/guide/writing/docs-principles): keep a source Nearby, Unique and Current; accept some repetition only knowingly (ARID, "accept some duplication"). The rule here: duplication is accepted only when a check guards it.

## Routing table
One row per topic the project edits often. The adapter holds the table; build it from what you learn:

| Topic | Owner (edit first) | Must follow | Check |
| :--- | :--- | :--- | :--- |
| `<kind of fact>` | `<document or data file>` | `<files that quote or implement it>` | `<command that fails when they differ>` |

When a task touches a topic that is not listed, search for every place the fact appears, edit the owner, and add the row so the next change is cheaper.

## Mirrors
A mirror is a deliberate second copy: a table in a document that equals a constant in code, a sentence quoting a threshold, a list generated from data. Rules:
- Each mirror is listed in the adapter with the test or generator that holds it equal.
- Prefer generation over a test: a generated block cannot drift. A test is the second choice.
- A mirror without a check is removed in favour of a link.

## Disagreement
Two sources disagree and the routing table does not say which owns the fact: ask the owner which is right. Record the answer (decision record or the routing table) so it does not come up again.

## Generated files
- Live only in the generated folder and carry a fixed banner naming the command.
- Never edited by hand; a change goes to the source, then the generator runs.
- Never an authority: when a generated file looks wrong, the source or the generator is wrong.

## Current-state documents
Remove version numbers, "formerly", "changed in", "new in" and similar narration. If the history matters, the changelog has it; if the reason matters, a decision record has it.

## Detecting drift cheaply
- Search for the number or term in documents, data and code before and after the change; the counts should match your expectation.
- Run the project's tests that read the documents; they are the mirror checks.
- Run the lint; a dead link right after a move is the usual symptom of a missed reference.
