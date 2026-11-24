# Guard rails, not equalisation

## The idea
A game where every variant (class, build, item, ability) performs the same is a game with no identity. Guard rails fix only the extremes that break play and leave the rest as character:
- one player beating several opponents at once;
- a role that needs no support;
- a kill so fast the target never acts;
- a role that cannot fill its team job at all.
Inside the rails, stronger or weaker is a variant's character, not a defect.

## Three kinds of numbers
| Kind | Meaning | What you may do |
| :--- | :--- | :--- |
| Rail (hard check) | A band the reference setup must stay inside | Fix by tuning content; changing the band is a rule change for the owner |
| Observation | Listed in the report, never failing | Read it; never tune toward it or retune only because of it |
| Identity | Strength and weakness profile of a variant | Preserve it; do not tune it away |

## Reference setups
Rails are judged on a reference setup (a defined build, opponents, scenario) found by the simulator, not hand picked. The setup, its search rule and the bands are the owner's decisions: changing any is a rule change.

## Who owns what
The owner owns the philosophy, the bands, the reference setups and the search rules. You own the numbers inside content that the rails judge. When a requested content change fails a rail, report; do not make the rails fit.

## Equal value checks
When two investments are meant to be equally good (two stats, two paths), the check compares them against each other inside a narrow band. If it fails, fix the lever that makes one dominate, not the band.

## Group strength
When a rail judges a group member against the group mean (for example one ability among all abilities, or one build among builds), a failing member is usually fixed by buffing the weak members; nerfing the strong one shifts the mean and can fail the rest. Use nerfs only when buffing would break another rail.

## Writing it into the adapter
The adapter states the stance in a few lines and links the owner's document that has the bands. The skill never copies the numbers.
