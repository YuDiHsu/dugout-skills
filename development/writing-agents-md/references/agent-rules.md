# Recommended agent-behaviour rules

Rules about how an agent behaves that hold in any project, written once so a project's AGENTS.md can carry them as one line each (and `where-a-rule-goes` decides which of them needs a tool, a hard-rule marking or only the line). Add a rule here only when it is generic; project facts stay in the project.

## Deferral: no answer means pending, never a refusal
Decision of the owner, 2026-12-19. The rule, in the order an agent applies it:
1. A question to the owner (an approval dialog, a confirmation, a permission prompt) that times out, is dismissed or cannot be shown is **pending**, not a No. Only an explicit answer changes the plan.
2. The item that waits for the answer stops, and so does every step that depends on it. The agent takes no alternative path because of a missing answer: no other command that reaches the same result, no changed call, no smaller version of the same action.
3. Independent work continues.
4. When nothing independent is left, the agent ends its turn and lists the pending approvals and the steps that wait behind each one. It does not keep asking.
5. Questions that depend on each other are asked together, as soon as they are known (at planning, not at the end), so the owner answers once and the agent does not stop several times.
6. Every approval form offers "Defer, wait for me" and preselects it, so doing nothing is the safe answer and an accidental key press never approves or refuses.

One line for AGENTS.md: "An owner question with no answer is pending, not refused: stop that item and what depends on it, never route around it, continue independent work, and when none is left end the turn and list what waits."

Where it is enforced: `reviewing-dangerous-commands` blocks an unanswered `ask` as pending, tells the agent the rule, lists the call in a report, and asks the owner again in one dialog at their next prompt; the approval is kept in the tool's own memory, never in a file the agent can write ([queue.md](../../reviewing-dangerous-commands/references/queue.md)). A project whose own tools ask the owner should do the same; a rule in prose alone is not enforcement (PRINCIPLES §2.7).
