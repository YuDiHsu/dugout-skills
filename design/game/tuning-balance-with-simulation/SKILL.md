---
name: tuning-balance-with-simulation
description: Checks and tunes game balance with a simulator instead of hand calculation, using guard rails, a smallest-lever-first ladder, a hypothesis-run-diff-log loop and a fixed report format. Use when changing any balance number, formula, target, reference setup or threshold, when running or reading a balance report, when a variant, build, class or item fails a check or is too strong or weak, or when asked to justify a number.
---

# Tuning balance with a simulator

Balance numbers come from the simulator, never from hand calculation and never from hand edits to a generated report. The simulator judges; you choose the smallest lever and prove it.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.6, §4.3, §4.4, §4.5, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/tuning-balance-with-simulation/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing docs); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- Commands: fast run on selected variants, full run, diff against the committed result, log check, regenerate derived documents, the full check; plus environment quirks for running them.
- The balance philosophy and who owns thresholds; where thresholds and targets are documented and which code constants mirror them.
- The lever ladder (ordered, smallest first) and the symptom-to-lever table (`references/lever-ladder.md` explains how to build it).
- The check-to-report-section map, the number grid (allowed values and step sizes) and where it is enforced.
- The tuning-log location and entry format (hash chain, neutral-change marker), the noise level for diffs.
- Generated files and how they are marked; model facts the simulator encodes that decide which lever works.

## Philosophy
Read the adapter's philosophy first and judge against it, not against your sense of fairness. The default stance is guard rails, not equalisation: variants keep strengths and weaknesses; only extremes are fixed. See [references/guard-rails.md](references/guard-rails.md). Observations (listed, never failing) are not targets: do not tune toward them.

## Before touching a number
1. Read the philosophy and the threshold table the adapter points to.
2. Changing a threshold, target, reference setup, search rule or model assumption is a rule change: stop, show the numbers, ask the owner, then change the document and the code constant together. If the owner's requested change fails the report, report the failures and ask; do not retune other content to absorb it.
3. Read the last report's summary and the failing checks before choosing a lever.

## Choosing a lever
Take the smallest lever that fixes a failing check without creating another; stop at the first that works. Use the adapter's ladder and symptom table. Rules:
- One lever at a time, one grid step at a time. Several numbers only when they are one and the same retune.
- Do not retune variants that pass; every edit answers a failing check. A passing value near a band edge is not a failure.
- Do not change shared model parameters to hide one failing variant.
- Prefer buffing the weak members of a group over nerfing the strong one when both would fix the check, and stay within the guard rails; nerf only when buffing would break another check or the group is uniformly too strong.
- Stay on the number grid; the validator rejects off-grid values.

## Loop
Full detail and the log format: [references/tuning-loop.md](references/tuning-loop.md).
1. Hypothesis: failing check, variant, lever, expected direction and size. Write it down before editing.
2. Edit one lever.
3. Fast run on the affected variants. Read every metric with its band and its previous value.
4. Full run once the fast run is clean (role-wide and cross-variant checks only show here).
5. Diff against the committed result: new failures, fixed failures, selection swaps, deltas beyond the noise level. Unexpected moves on content you did not touch mean a shared lever.
6. Append one tuning-log entry: hash before and after, lever, old and new values, reason, what was rejected. A result-neutral change gets an entry marked as such. History is append-only.
7. Regenerate derived documents, update documents that quote numbers, run the full check.

## Caveats
Most simulators share these; see [references/simulator-caveats.md](references/simulator-caveats.md). Search results are discrete (a small edit can swap the chosen build), reference opponents derived from the content shift when it changes, values near a band edge flip on unrelated changes, and a fast run cannot show cross-variant checks.

## Do not
- Hand-edit a generated report, result file or catalogue.
- Tune toward an observation band, or retune a variant only because it is outside one.
- Hide an allocation or build problem by changing a per-point value or shared hook.
- Change a rule, threshold, target, panel or search without the owner.

## Report back
Commands run with exit status; pass counts by check group; failures fixed and left (check names); levers changed with old to new values and why that lever; diff highlights (new failures, selection swaps, reference changes); the log entry (hash before to after); anything that needs an owner decision, with the numbers.
