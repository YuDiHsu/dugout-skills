# Schema and validation

## What the schema states
- Every file kind has a schema: field names, types, allowed ranges, required versus optional, defaults.
- Ids: one naming scheme, unique within a kind, stable (an id is an address; never reuse).
- References: a field that names another item is validated to point at an existing one, in the right kind.
- Enumerations come from one place; documents link to it.

## What the validator adds beyond types
Run on every test and check; its messages should say file, path in the file and what to do.
- Counts and structure the rule documents demand (how many entries, tiers, slots).
- Graph rules: prerequisites acyclic, every item reachable, no orphan references.
- Number grid: allowed step per field type (integers, multiples of a step), range caps.
- Budgets: sum or weighted sum of effect values within the cap the rule document sets.
- Consistency: tags that promise an effect must carry it; effects that need a field must set it.
- Text rules: no digits in player-facing text, no banned phrases, uniqueness and length of names and titles (supplied by the copy adapter).
- Cross-file rules: a rename in one file breaks a reference in another; the validator catches it.

## Growing the validator
When a mistake reaches review twice, add a rule. When a rule lives only in prose, either add a check or accept that it will drift. Rules that a test cannot see (judgement, approval) stay in the adapter and nested instruction files.

## Layout
- One folder per content kind; one file per entity where entities are large, one file per group where they are small.
- Keep the schema in code next to the loader; a documented JSON Schema is fine if the project uses one.
- Keep the formula implementation importable from both engine and tests.

## Tests that read documents
Some tests read rule documents (thresholds tables, formula registries, quoted sentences) to hold mirrors equal. After any document move or rewording of a quoted sentence, run those tests: they find text by anchor.

## Freshness
Derived data carries a hash of its inputs. A freshness check recomputes the hash and fails when a generated file was built from older data. Run the generator, not an edit, to fix it.
