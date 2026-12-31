---
name: checking-test-value
description: "Finds and judges tests that cannot fail for a consumer-visible reason. A stdlib scan (check_test_value.py) blocks an assert on a constant, a module constant echoed back, and a literal searched in source text by a test that only reads, with a baseline that only shrinks; an audit adds no-assert and only-is-not-None; a guide judges a test by one question: would a consumer-visible break make it fail? Use when reviewing or writing tests, when a test only checks a constant or greps source code, when a test name promises more than its body checks, or when adding a check against worthless tests to a project that already has some. Not for picking the tests a change affects or recording what each test touches (writing-selectable-tests), and not for installing commit hooks (guarding-repository)."
---

# Checking test value

A test is worth keeping when a consumer-visible break would make it fail. A test that passes for correct and for broken code alike, or fails only when someone edits the text of the code, costs time on every run and protects nothing. A scan finds the shapes that can be recognised from the files alone; the rest needs a reader.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §2.7, §3.5, §4.3, §4.5.

## Project adapter
First read the adapter (default `.agents/adapters/checking-test-value/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository (test folders, an existing baseline, the hook config); if it is still unknown, ask the user once and offer to record the answer. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`): where `check_test_value.py` is vendored in the project; the baseline path; the test globs if not `tests/**/test_*.py` and what is left out (`--exclude`); where the blocking run happens (pre-commit hook, CI step, the project's check command); when the audit rules are read.

## How it works
1. Judge a test by the three questions in [references/test-value.md](references/test-value.md): what breaks for a consumer if the code is wrong; would the test still pass after that break; would it fail after a harmless change. The reference has a bad and a good pair for each weak form (source text, a constant compared with itself, a name that over-promises, duplicates, pinned prose, weak asserts).
2. The scan (`scripts/check_test_value.py`, Python 3.9+, standard library) parses test files and prints `path::function: kind: fix hint`. Blocking rules (`constant-assert`, `echo`, `source-text`) decide from the files alone and fail the run (exit 1) unless the baseline lists the finding. Audit rules (`--audit`: `no-assert`, `weak-assert`) are heuristics for a reader and never change the exit status.
3. A deliberate exception goes in the baseline (`--baseline FILE`): one entry per test with a reason and what would remove the need. The baseline only shrinks: a finding outside it, an entry without a reason, and an entry whose test is gone or no longer flagged all fail.

## Scripts
- `scripts/check_test_value.py`: the scan; vendor it into the project (the installer copies it into the folder the project names, see `vendor.json`; never edit the copy). `--list` prints every finding and exits 0, `--audit` adds the heuristic rules, `--exclude GLOB` leaves files out, `--no-git` skips the tracked-file check.
- `scripts/test_check_test_value.py`: its tests (standard library `unittest`); every rule has near-misses that must not be flagged.

## Steps
1. Read the adapter. Vendor the script (`install.py project <project> --vendor-dest checking-test-value=<folder>`, or copy it by hand where the project keeps tools).
2. Adopt on an existing suite: `check_test_value.py --list --audit`, fix the clear cases (delete the tautology, parse the YAML instead of searching it), put each knowing exception in the baseline with a reason.
3. Wire the blocking run, without `--audit`, in pre-commit on test files and the baseline (a hook entry is in [references/test-value.md](references/test-value.md)) and in the project's check command. Show once that it fires: add a test that asserts a constant; the run must exit 1.
4. Reviewing or writing a test: apply the three questions; read the audit list for new tests; replace a weak test with one that runs the code and asserts its result or side effect.
5. Success: the blocking run exits 0 on the whole suite, a crafted constant-assert test makes it exit 1, and every baseline entry has a reason.

## Rules
- Never add to the baseline to silence a new finding; fix the test. A knowing exception needs a consumer or operator who cares, no behavioural handle at a cost you accept, and a reason in one sentence.
- Never remove a test to shorten a run: remove one for being worthless only by the three questions.
- Do not gate on `--audit`: measured on public suites most of its first findings did check something the scan cannot see.

## Report back
The command and baseline path, findings fixed, deleted or baselined (with reasons), the exit status of the blocking run, and what the scan cannot see in this project.
