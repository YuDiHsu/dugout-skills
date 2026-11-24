# Retiring a term, name or path

A retired term must not creep back. The lint makes that mechanical: a rule with a reason, a sweep, and an allow-list used only for the line that explains the mapping.

## Procedure
1. Decide the replacement (or "removed with no replacement") and who confirmed it. If the owner has not decided, stop and ask.
2. Add the rule in the same change:
   - A plain term: `retired_terms` entry with `term` and `reason` ("renamed to X", "concept removed").
   - A shape (numbers, wording variants): `retired_patterns` entry with a regex and a reason.
   - A file or folder: `moved_paths` entry (old path, new path).
3. Run the lint. Every hit is a place to fix. Fix the text, not the rule.
4. Sweep outside the linted tree: data files, code comments and identifiers, tests, scripts, instruction files, skills, adapters.
5. A line that must name the old term (a mapping table, a changelog-style note in a decision record) goes in the allow-list: the file plus the text of that exact line. Never allow a whole file.
6. Re-run the lint. Unused allow-list rows are reported: delete them.

## Writing the reason
One short clause that tells the next reader what to do instead: "renamed to Q", "folded into R, do not reintroduce", "replaced by the registry entry E".

## Changelog and decisions
The retirement is a notable change: add a changelog entry that describes it without using the banned term if the lint scans the changelog. If the owner decided it, a decision record carries the reason and the allow-list row maps old to new.

## Pitfalls
- A term that is also a normal word: use a pattern with word boundaries instead of a substring.
- Retiring a number that appears in many places: prefer replacing every copy with a link to the registry, then ban the pattern.
- Renaming an id: ids are addresses. Prefer adding a new id and retiring the old one visibly over rewriting history.
