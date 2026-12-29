# The lever ladder

A lever is one number you can change. The ladder orders levers by blast radius: the first one that fixes a failing check without creating another wins. The adapter holds the project's ladder; this file explains how to build it.

## Building a ladder
Order levers by how much other content they move, smallest first:

| Step | Lever kind | Moves |
| :--- | :--- | :--- |
| L1 | One number of one content item (a coefficient, a cost, a cooldown) | That item only |
| L2 | A mode-specific multiplier of that item (for example a player-versus-player-only coefficient) | That item in that mode only |
| L3 | A group-level multiplier in a narrow range and fine steps | Every item in one group, one mode |
| L4 | A small factor on a content group of one tier or branch | A tier of one branch |
| L5 | A shared hook or affinity value used by several items | Every item that uses it |
| L6 | A reference setup, target, rail or search rule | The judge itself: ask the owner |

The names and numbers are the project's; the shape (one item, then its mode multiplier, then its group, then shared hooks, then the judge) is the pattern.

## Symptom to lever table
Keep one in the adapter's companion file. Rows have three columns: symptom (a failing check as the report names it), likely cause, lever. Examples of the pattern:

| Symptom | Likely cause | Lever |
| :--- | :--- | :--- |
| One variant out of band in one mode | The chosen best build is slightly strong or weak | L1 on a carried item; L4 if only one tier fails |
| A metric jumps several points after a small edit | The build search swapped an item in or out | Read the selection diff; fix the swapped item (L1), not the band |
| Several variants fail the same way | A shared hook value | L5 |
| A mode-only strength dominates (burst, duels against several) | One kit's mode-specific numbers | L2 on the dominating item; L3 if several items drive it |
| A support role's survival is out of band | The support's own numbers, or the reference opponents moved | Check whether the reference opponents changed first; then L2 on the support's mitigation |
| A target, panel or rail itself looks wrong | Rule question | L6: stop and ask |

## Number grid
The adapter lists allowed value shapes (integers, multiples of a step, ranges per field type) and the place where validation rejects violations. Work on the grid so a review can see exactly one step.
