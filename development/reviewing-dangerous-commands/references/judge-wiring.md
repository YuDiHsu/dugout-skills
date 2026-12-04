# Judge wiring and proof

## How the judge is reached (omp)
- omp's `judge` model role answers yes/no questions. The only documented way to ask it about a tool call is a `toolInterceptor` rule in `config.yml` (`pattern` prefilter, `question`, `threshold` default 0.7, `message`). No extension API calls the judge.
- Order for a `bash` or `eval` call: extension `tool_call` handlers first, then `toolInterceptor` rules, then the approval prompt. A handler that blocks ends the call, so the judge never sees it. The interceptor cannot read the handler's verdict.
- All matching question rules go to the judge in one request. A refusal needs P(yes) at or above the threshold. Judge rules fail open: no judge model, or a failed request, does not block.
- Therefore the skill splits the work: the classifier decides what it can (`allow`, `ask`, `block`) and the prefilter `pattern` of the generated rule matches only the borderline commands, so a read-only command makes no judge request. `PREFILTER` (extension) and `JUDGE` (rule) live in `scripts/danger_classify.py`, with their unknown-tool parts added by `prefilter_pattern()` and `judge_pattern()`; `scripts/test_danger_classify.py` fails when a `judge` decision would not match the rule, or a reviewed decision would not pass the prefilter, or a read-only command would match the rule.
- The unknown-tool part of the rule's pattern matches a delete or write word after a tool the classifier does not model, leaves out the adapter's `unknown_tools.allow` entries and adds its `unknown_tools.deny` entries. It is a little wider than the classifier (a separator inside quoted text, a delete word in a code cell's statement), which costs a judge request, never a missed one.
- The rule's questions and pattern are generated from the adapter (owned scope, unknown-tool lists), so regenerate and re-check after every adapter change and after re-pinning a newer skill.

## Known gaps
- A command the owner approved after `ask` still passes through the rule when its text matches, so the judge can refuse it (second opinion; the message tells the agent to report to the owner).
- The extension cannot see the judge's verdict. It logs `classified` with `judge_expected: true`, then `executed` when the call reaches `tool_result` (the judge let it pass or failed open). A refusal by the interceptor leaves no `executed` line; omp's session file holds the judge request.

## Proof to collect (run in a scratch project, never a live one)
1. Pin the skill, add the extension and the generated `.omp/config.yml`, set `tools.approvalMode: yolo` only in the scratch config, and use a command name whose binary is not installed, so an allowed call fails harmlessly.
2. `omp -p --session-dir <dir> "<run exactly this command>"` for each case: borderline (an owned-scope delete), safe (a read-only `get -A`), dangerous (a force-push to a protected branch).
3. Read `.omp/logs/danger-review.jsonl` for the classification and the session file in `<dir>` for judgment records: `model_usage` entries with `purpose: "tool-interceptor"` and a `judgment.answers` map (`q0`, `q1`, `q2` are the rule's questions in order, each the probability of yes). omp caches judgments by text (`~/.omp/cache/judgment-cache.db`); a command judged before is answered from the cache and writes no entry, so use a command text you have not run before.
4. Expected: borderline has `judge_expected: true` and a judgment record with answers (a refusal is any answer at or above the threshold, and leaves no `executed` line); safe has `decision: allow`, `judge_expected: false` and no judgment record; dangerous has `decision: block`, the call refused, no judgment record.
5. When the judge cannot be reached, say so: its rules fail open, so a missing record means the proof failed, not that the command was safe.
