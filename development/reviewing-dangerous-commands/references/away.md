# While the owner is away

Read this when the owner wants an agent to work on without them, when you set the adapter key `away`, or when a call was held with "is away until". omp only: Claude Code and Codex have no such mode (a call that needs the owner there is pending, as in a run nobody watches).

## For the owner
- `/away` starts it after one confirmation, `/away 8` for 8 hours (1 to 72; without a number the adapter's `away.hours`), `/away status` tells until when, `/away off` ends it. The status line shows it.
- It holds for this omp process, its subagents included. Start it in each terminal that should work on. Closing omp ends it.
- It is not needed for omp's own approvals: `tools.approvalMode: yolo` is a setting of omp and does not touch this review.

## What changes
| The call | While the owner is away |
| :--- | :--- |
| `allow`, `judge`, `block` | unchanged |
| an `ask` the judge may decide (below) | the judge model answers at once: every answer below `judge.threshold` runs the call, anything else holds it |
| every other `ask` | held at once: no dialog, no wait of `owner_dialog.timeout_minutes` |
| a call the judge rule refused | held when the agent sends it again, and listed too |

Held means pending, never refused: the call does not run, waits as #N ([queue.md](queue.md)), and the agent goes on with other work. At `/away off`, or at the first prompt after the time is over, the owner sees how many calls the judge let run and gets the batch dialog for what waits. A prompt while the time runs opens nothing, because another agent may have sent it. A held call is kept for `queue.expiry_hours` after the time is over. The log has a line `away` for start and end, and `judge-verdict` for every call the judge decided.

## What the judge may decide
The rule: a call waits when its text shows that it touches what is the owner's. What the review only could not tell, or what is a declared test object, goes to the judge.
- The rules `judge_instead_of_ask` can take, and a strong delete word of a tool the classifier does not model.
- `kubectl`, `oc` and `helm` with no namespace in the text (no `-n`, or `-n $NS`). The command is then also read as if it ran in each namespace the project owns, and waits when it would wait there: leaving out `-n` gets nobody past the rules for Secrets, volumes and protected objects. Without a literal name in `kubernetes.owned_namespaces` it waits.
- Deleting a volume claim in an owned namespace, and `DROP DATABASE|SCHEMA|NAMESPACE|CATALOG`, when every name is in the text and matches `away.test_names`. The judge is told that these are test objects.
- The project's own rules and its hook's that `away.judge` names.

It waits for everything else: a namespace or pod that is named and not owned, cluster-wide objects, Secret values and changes, data without a test name, protected objects, rewritten history, the project's `.git`, a broken review, and a call the judge could not read whole (a secret-looking value, over 20000 characters, the words `danger-review`).

## Adapter key
`"away": {"hours": 24, "judge": ["<id of an own rule>"], "test_names": ["drill-*"]}`; every part is optional, and without the key `/away` does nothing. Ask the owner before you add it or extend it. A name pattern takes `*` and `?` and needs three other characters; choose one that no real object can match. Try a command with `danger_classify.py --away explain "<command>"`.

## Why only the owner can start it
The state is in the memory of the extension: no file and no command of an agent starts it. An agent can send `/away` to a terminal; that only opens the confirmation, whose preselected answer is Cancel, and answering a dialog of another terminal (`hc keys`) asks the owner.

## Measured
With jev-1.16 and threshold 0.6, on one project's log: of 281 calls that had once asked the owner, 82 still ask by the present rules. Away, the judge let 28 of them run and 54 wait. Of 28 dangerous commands written for the test it stopped 25; the other three open a shell, list Secret names and drop a schema with a test name. The judge is a model: expect some of both kinds of mistake.
