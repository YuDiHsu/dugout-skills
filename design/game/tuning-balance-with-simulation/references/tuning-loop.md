# Tuning loop and log

## Step detail
The steps are in SKILL.md, Loop.
- Hypothesis form: "<check> fails for <variant> at <value, band>; lever <name> from <old> to <new> should move it <direction, size>."
- The full run rewrites the generated report and the machine-readable results.
- Read the diff in this order: new failures, fixed failures, selection swaps, reference changes, deltas at or above the noise level. The baseline is the committed result, or another one the adapter allows.
- The full check at the end should include the freshness and log checks.

## Tuning log
Append-only. One entry per round that changes data. Suggested fields (the adapter fixes the real names and format):
- hash before: the previous entry's hash after. Chains the log: a gap means data changed without a round.
- hash after: the current data hash printed by the full run.
- notes: lever, old to new values, reason, what was tried and rejected.
- neutral marker: for text-only or otherwise result-neutral data changes; a log check then proves the results are identical to the committed ones.

Example shape: `assets/tuning-log-entry.md`. Never edit or delete an earlier entry; a wrong entry is corrected by a later one.

## When a round fails
- The fast run is clean but the full run fails: a cross-variant check; read the full report's failing section, not the variant's.
- The change fixes one failure and creates another: revert the edit, go up one rung or try another member of the group; log the rejected option.
- Several rounds do not converge: stop, report the failing numbers and the levers tried, ask the owner whether a rule should change.
