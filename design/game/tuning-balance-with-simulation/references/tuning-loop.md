# Tuning loop, log and report

## Step detail
1. Hypothesis, in the working notes or the first line of the log entry: "<check> fails for <variant> at <value, band>; lever <name> from <old> to <new> should move it <direction, size>."
2. Edit one lever, in the data file the adapter names, on the grid.
3. Fast run: affected variants only. Read each metric next to its band and its previous value. Exit status shows failing checks.
4. Full run: needed for role-wide or cross-variant checks (medians, shapes, equal-value checks, layered difficulty, loadout sections). It rewrites the generated report and the machine-readable results.
5. Diff against the committed result (or another baseline the adapter allows). Read, in order: new failures, fixed failures, selection swaps, reference changes, and deltas at or above the noise level. A delta on content you did not touch points at a shared lever.
6. Log the round (below).
7. Regenerate derived documents; update documents that quote numbers (link instead of copy where you can); run the full check, which should include the freshness and log checks.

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

## Report back
- Commands run with exit status.
- Pass counts by check group from the report summary.
- Failures fixed and failures left, by check name.
- Levers changed: old to new, and why that lever.
- Diff highlights: new failures, selection swaps, reference changes.
- The log entry added (hash before to after).
- Anything that needs an owner decision, with the numbers.
