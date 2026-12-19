# Holding the size: the check and its hook

Read this when wiring or running the size check. The rule that size is held by a check, not by intention, stays in SKILL.md.

- Add a line when the agent makes the same mistake a second time or the user repeats a correction (the trigger Claude Code's memory documentation gives, <https://code.claude.com/docs/en/memory>, "When to add to CLAUDE.md"). Run the ordered questions of [where-a-rule-goes](where-a-rule-goes.md) first: most repeated mistakes belong to a tool or a skill.
- `scripts/check_instructions_size.py [PATH ...] [--root DIR] [--max-lines N] [--max-bytes N] [--chain-max-lines N] [--chain-max-bytes N]` reports lines and bytes of every AGENTS.md found and of the loaded chain (root down to the file's folder, plus `@path` imports), and exits 1 over a cap, 2 on a usage error. The per-file line cap defaults to 200 whatever the project pins for. The facts the project's lock records for its harnesses (`.agents/skills.lock.json`, section `harnesses`) can only lower it: a harness whose instruction file only imports AGENTS.md loads AGENTS.md with that file, so its `always_loaded` cap applies when it is smaller (its byte cap becomes the default of `--max-bytes`); a harness that reads AGENTS.md itself changes nothing. The import syntax and depth are the recorded harnesses'. Without harness facts (no lock, or a pin before v0.6.0) the built-in figures apply (200 lines, `@path`, four hops) and the output says so; facts that cannot be used as written (a cap that is not a whole number, a `registry` record without `harnesses`) are a usage error, never a silent default. Chain caps are off until set from the adapter; an explicit option always wins. Put it in the entry command and in pre-commit; tests: `scripts/test_check_instructions_size.py`:
  ```yaml
  - repo: local
    hooks:
      - id: instructions-size
        name: instruction files within the size cap
        entry: <project python> .agents/skills/writing-agents-md/scripts/check_instructions_size.py --chain-max-bytes <cap>
        language: unsupported  # pre-commit 4.4.0 or later; older versions: system
        files: (^|/)AGENTS\.md$
  ```
