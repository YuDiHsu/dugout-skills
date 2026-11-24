# The four layers and where a change goes

| Layer | Contains | Lives in | Edited by | Judged by |
| :--- | :--- | :--- | :--- | :--- |
| Rule | Counts, tiers, structure, limits, targets, philosophy | Rule documents | A person, with the owner's agreement | Documents, schema, validator |
| Content | Names, text, nodes, effects, references between items | Data files | Data edit only | Schema, validator, tests |
| Number | Coefficients, costs, cooldowns, budgets | Data files | Data edit on the grid | Engine or simulator |
| Formula | How numbers combine; rounding | Registry entry plus one implementation | Registry first, implementation second | Unit tests, registry-to-code mirror check |

## Routing a request
1. A request to change what the game is allowed to do (a limit, a count, a new kind of thing) is a rule change.
2. A request to add, rename or reword an item is a content change.
3. A request to make an item stronger or cheaper is a number change.
4. A request to change how damage, cost or growth is computed is a formula change.
When a request touches several layers, go top to bottom: rule, formula, content, number.

## Rule changes
- Edit the rule document; update documents that summarise it; update the schema and the validator so the data cannot violate it; update tests that read the document.
- A rule that changes what existing data means may require migrating every data file: list them first.

## Content changes
- Edit only the data file. If the item is referenced elsewhere (talents that modify a skill, loot tables that drop an item), sweep those files.
- Text follows the copy skill's rules; copy is content, not rules.
- Do not encode a number in text; text reads numbers from data at run time.

## Number changes
- Stay on the grid. Let the engine judge. If a guard rail fails, use the balance skill's lever ladder.

## Formula changes
- Registry entry: id, expression, parameter names and where their values live, rounding rule, the rule section that motivates it, whether it is table-based or continuous.
- One implementation. Other code imports it; no second copy.
- Add a history row to the registry's change log if the project keeps one.
- Run table generators and the mirror check afterwards.

## Derived documents
Documents that quote a rule or a number follow the owner (see the consistency skill). Prefer generating them.

## Quick test for "which layer"
Ask: if this were wrong, who would have to decide? The owner (rule), a designer (content or number), or an engineer (formula implementation).
