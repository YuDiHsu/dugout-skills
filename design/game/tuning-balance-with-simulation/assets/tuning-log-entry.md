# Tuning log entry (example shape; the adapter fixes the real field names and file format)

```json
{
  "date": "2000-01-31",
  "hash_before": "<previous entry's hash_after>",
  "hash_after": "<data hash printed by the full run>",
  "neutral": false,
  "notes": "Hypothesis: <check> fails for <variant>. Lever <name>: <old> to <new> (one grid step). Result: <check> now passes; no new failures; selection swaps: none. Rejected: <option> because <reason>."
}
```

Rules
- Append at the end; never edit an earlier entry.
- `hash_before` equals the previous entry's `hash_after`, so the log is a chain: a gap means data changed without a round.
- A text-only or otherwise result-neutral data change gets `neutral: true` and a one-line note; the log check then verifies the results are unchanged.
- Quote levers and values, not whole tables; link the report for numbers.
