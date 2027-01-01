# Why the strict rules are strict

Read this before you loosen a rule so that it asks less often. What each rule does is in [rules.md](rules.md); this file holds the reasons and the ways around that security reviews found, so that a later change does not open them again.

## How to loosen a rule
- **List what is safe, never what is dangerous.** An exemption names the commands that surely only store, send or search a text. A list of programs that run text was bypassed in ten ways within one review: `ssh.exe` and `powershell.exe` (the suffix), `"$SHELL" -c` and a quoted `"bash"`, `plink`, `hyperfine`, `watchexec`, `child.sendline(...)`, `os.startfile`, `getattr(os, 'sys' + 'tem')`, and a remote shell behind an `mcp__` tool.
- **An unknown flag must not hide the verb.** In `oc --loglevel 5 scale ...` a reader that does not know `--loglevel` takes `5` for the verb. Flag tables are never complete, so a flag before the first word keeps the strict reading, and every later word is checked for a verb that writes.
- **A text is data only if nothing later in the call can run it.** `sd X '<command>' .githooks/pre-commit; git commit -m x` stores a text that the hook then runs; a redirection to a file followed by a runner does the same.
- **"Could not tell" keeps the strict result.** An exemption rests on a fact that was checked. No answer, an odd answer or a timeout is not such a fact.
- **Compare verdicts, not impressions.** Classify the logged calls with the old and the new code and read every call that became less strict. Then let a reviewer who did not write the change try to get past it: both loosenings of 2026-12-30 passed their author's own tests, and the review still found a way through each.

## Messages to other agents (`hc send`)
| Rule | Way around that it closes |
|---|---|
| The program in front of the terminal is checked, not only the reported status | hc on Windows keeps "omp" after the agent ended; the text then lands in a shell |
| Only the first message per terminal in a call is data | `hc send t exit; hc send t '<command>'`: the first ends the agent, the second runs in its shell |
| `exit`, `quit`, `:q`, and lines that start with `!`, `$` or `/command` are not data | The agent leaves, or runs the line itself; every line counts, because line breaks arrive as separate inputs without bracketed paste |
| `!` is also found behind spaces, `\r`, U+2028, U+0085 and zero-width characters | The receiver strips them before it looks at the first character |
| The receiver's folder lies in this project or a worktree of it | An agent elsewhere reviews with another adapter or none |
| `--force`, and keys other than `esc` and `ctrl+c`, to a blocked terminal ask the owner | An agent could answer the question that another session asks the owner |
| No send is data inside `bash -c`, `ssh` or a code cell, or with comments, substitutions or here-documents before it | Where the quoted text starts and ends is no longer certain |

Accepted: a message that an agent of the same project receives is not reviewed by the sender. The receiver's own review judges what it then runs. That the receiver has the review loaded is not checked.

## The judge in the owner's place
- Secrets, volumes, backups, Helm and objects of others stay with the owner: over the shipped case table a judge alone let most Secret reads and pod accesses through ([judge-wiring.md](judge-wiring.md)).
- A refusal is remembered by rule and object, not by text, so that a reworded call gets no second try.
- Questions and model belong together. The same questions at the same threshold gave 95 refusals in 985 real calls and 86 of 123 dangerous cases caught with one model version, 78 and 96 with the next. Measure both numbers again before you change the model, the questions or the threshold.

## The judge for what is unclear
- It separates "the text shows that it is someone else's" from "the review could not tell": in one project's log nearly every foreign write the owner was asked about was a command without `-n` or prose that names `helm`, and he approved all of them.
- A missing namespace is the easiest way to look unclear, so such a command is read a second time as if it ran in the project's own namespace, where the rules for Secrets, volumes and protected objects apply.
- "No namespace in the text" is a fact to check, not what is left when none was found: the first version took `-itn other`, `-nother` (helm), `-n other>/dev/null`, `-n $'other'` and `delete --raw /api/v1/namespaces/other/...` for a missing one. So the flags, kinds and forms that are understood are listed, and any other goes to the owner. The same holds for `oc project other` or `HELM_NAMESPACE=` earlier in the call. A manifest is never handed over: YAML can write a namespace in more ways than a reader of ours knows (`{namespace: x}`, `'x'`, `>-`, JSON, a kustomization), another command can rewrite the file first, and the judge refused nearly all of them anyway.
- A test name counts only when nothing can add to the statement: `drill-$X`, `"drill-" + x`, a selector, `drill-a -- data`, `orders--x_sim` (a comment), `"... x_sim" ", orders"` and a statement that goes on in the next line all name something else.
- A refusal is remembered by what the command acts on, since all commands without a namespace have the same object.
- That the owner never refused shows that too much was asked, not that everything is safe: his log holds almost no really dangerous call.
- Tried and dropped: an omp command `/away` for the hours the owner is gone. It worked in omp only, and a short `owner_dialog.timeout_minutes` does the same without a second state.

## Known gaps
Besides the limits in [rules.md](rules.md):
- A text written to a file and run from there in the same call passes when its words alone raise nothing: `echo '<plugin command>' > t.sh; sh t.sh`, `rg --pre sh`, `echo '...' | sh`, `git rebase -x`, a `git config alias`.
- In code that cannot be read as Python, `hc send --force` is not checked for a blocked terminal.
- When hc cannot identify the terminal, a text such as `"cd x; rm -rf ..."` is only read by its words and passes.
- Still asked without need: prose in JavaScript cells and in tools that are not listed (`mytool --note "..."`), and a lookup whose text holds a complete action (`helm upgrade hooks`).
