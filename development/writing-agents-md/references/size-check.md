# Holding the size: the check and its hook

Read this when wiring or running the size check. The rule that size is held by a check, not by intention, stays in SKILL.md.

- Add a line when the agent makes the same mistake a second time or the user repeats a correction (the trigger Claude Code's memory documentation gives, <https://code.claude.com/docs/en/memory>, "When to add to CLAUDE.md"). Run the ordered questions of [where-a-rule-goes](where-a-rule-goes.md) first: most repeated mistakes belong to a tool or a skill.
- `scripts/check_instructions_size.py [PATH ...] [--root DIR] [--max-lines N] [--max-bytes N] [--chain-max-lines N] [--chain-max-bytes N]` reports lines and bytes of every AGENTS.md found and of the loaded chain (root down to the file's folder, plus `@path` imports), and exits 1 over a cap (default 200 lines per file; chain caps off until set from the adapter), 2 on a usage error. Put it in the entry command and in pre-commit; tests: `scripts/test_check_instructions_size.py`:
  ```yaml
  - repo: local
    hooks:
      - id: instructions-size
        name: instruction files within the size cap
        entry: <project python> .agents/skills/writing-agents-md/scripts/check_instructions_size.py --chain-max-bytes <cap>
        language: unsupported  # pre-commit 4.4.0 or later; older versions: system
        files: (^|/)AGENTS\.md$
  ```
