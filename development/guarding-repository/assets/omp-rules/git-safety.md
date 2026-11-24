---
description: Block hook bypass, force-push, hard reset and history rewrite
condition: 'git\s+(commit|push)\b[^\n]*--no-verify|git\s+push\b[^\n]*(--force\b|--force-with-lease|\s-f\b)|git\s+reset\s+--hard|git\s+filter-(branch|repo)'
scope: tool:bash
interruptMode: always
---
Do not bypass hooks (`--no-verify`), force-push, run `git reset --hard`, or rewrite pushed history. If a hook blocks something you think is a false positive, or history must change, stop and ask the user.
