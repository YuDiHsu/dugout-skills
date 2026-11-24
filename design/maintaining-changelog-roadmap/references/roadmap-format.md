# Roadmap format

A Now/Next/Later roadmap orders work by priority without promising dates. Background: Janna Bastow's [Now-Next-Later](https://www.prodpad.com/blog/invented-now-next-later-roadmap).

## Sections
- Now: in progress or next up. Few items; each has an owner of the work.
- Next: after Now, ordered.
- Later: known, not ordered.
- Owner decisions (the adapter names it): open choices that block work or need the owner's confirmation.

## Item template
```markdown
### Item title
- Status: <one of the adapter's status words> (optional parenthetical note)
- Goal: the outcome, one sentence.
- Deliverables: what will exist when it is done.
- Done when: an observable condition.
- Depends on: other items or decisions, or none.
- Docs: links to the documents the item touches.
```
The adapter may rename or reorder the fields (and write them in another language); the linter takes the names from `--roadmap-fields`.

## Done-when examples
- A named check exits with status 0.
- A section of a named document is confirmed by the owner.
- A report shows no failing line for the named group.
Not observable: "feels balanced", "mostly finished".

## Moving items
| Event | Roadmap change | Changelog |
| :--- | :--- | :--- |
| Work starts | Move to Now, status In progress | none |
| Scope splits | Two items; the finished part is deleted | entry for the finished part |
| Item blocked | Status Blocked, name the blocker in Depends on | none |
| Item finished | Delete the item | entry in the same commit |
| Owner decides | Remove the row, update the documents | entry |

## Owner-decision rows
One row per open choice: what is needed, the default currently in use, the source (document section or report). Cross-check the rows against the documents they come from whenever those change. Never keep a decided row.

## Do not
- Copy numbers: link the document, report or log that owns them.
- Keep finished items "for reference": the changelog is the record.
- Add dates: order is the priority signal.
