# Caveats that apply to most simulators

- Discrete search: the simulator picks each variant's best build from a finite set. A one-step edit can swap the chosen build and move a metric by several points. Read the selection diff before blaming the edit; fix the item that swapped, not the band.
- Derived references: opponents or medians computed from the content itself (for example the set of variants near the median win rate) change when that content changes. After any edit that moves them, re-judge everything that depends on them. The diff should say the reference changed; if your tools do not, compare the reference lists.
- Quantisation: when a boss, tick or cooldown quantises outcomes (survival time in whole hits), a small edit can jump a metric. Do not chase a jump smaller than the quantum.
- Band edges: a value near an edge flips on unrelated changes (a shared hook, a swapped build, new references). Do not spend a lever on a passing value near an edge; if it flips later, treat it as a normal failure.
- Fast versus full: a fast run equals the full run for the selected variants but cannot show checks that need the whole population (medians, shapes, equal-value checks, tier-over-tier shifts).
- Mode isolation: know which levers move which mode (for example mode-specific multipliers must never move the other mode's metrics); the adapter's model facts say so. If a lever you expected to be isolated moves another mode, stop: that is a model question for the owner.
- Neutral baselines: baselines use neutral conditions (no resistance match, no evasion). Do not read a baseline as the whole game.
- Noise: simulators can be deterministic or seeded; the adapter states the noise level for diffs. Deltas below it are not evidence.
