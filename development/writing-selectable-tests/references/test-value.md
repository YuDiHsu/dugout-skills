# Is this test worth keeping?

One question decides: **if a consumer-visible behaviour broke, would this test fail?** A consumer is whoever calls, runs or operates the code: a caller of the function, a user of the command line or the API, the database that runs the migration, the cluster that applies the manifest. A test that passes for correct and for broken code alike, or that fails only when someone edits the text of the code, costs time on every run and every refactoring and protects nothing. A selected run makes this visible: such a test is picked every time the file it reads or the constant it echoes changes, and its failure tells nobody anything.

Ask three things of every test you write or review:
1. What breaks for a consumer if the code under test is wrong? (If you cannot say, the test checks nothing.)
2. Would the test still pass after that break? (Change the code in your head: return a wrong value, drop a column, swap two steps.)
3. Would it fail after a harmless change (a rename, a reformatting, a reordered import)? (If so it pins the way the code is written.)

The forms below are the ones that fail question 2 or 3 again and again. `scripts/check_test_value.py` finds the ones that can be recognised mechanically (last section); the rest need a reader.

## 1. Text of the repository instead of behaviour (SOURCE-TEXT)
The test reads source, a manifest, a schema or a query as text and proves a property of the system by finding a substring, an index or a regular expression in it. It breaks on formatting, passes for a comment that mentions the word, and cannot see what the text means.

| Bad | Good |
| :--- | :--- |
| `assert "import service_a" not in Path("api/handler.py").read_text()` (a comment or docstring naming `service_a` fails it) | parse it: `ast.parse(text)` and walk the `Import` nodes |
| `assert "secretKeyRef: {name: db-user" in manifest_text` (a block-style manifest is silently skipped) | `doc = yaml.safe_load(text)`, then compare the env entry of the container |
| `assert re.search(r"CREATE UNIQUE INDEX.*active", schema_sql)` (restates the DDL) | run the DDL on a real database twice (idempotent), insert two active rows (must fail), select as the restricted role |
| `assert text.index("def finish") < text.index("write_note(")` (order of source lines) | call `finish()` with a fake and assert the recorded order of calls |
| `assert "timeout: 30" in config_text` | load the config through the code that reads it and assert the effective value, or the behaviour at that value |

Use the parse that already exists in the project (the YAML loader, the DDL harness, the function) before writing a regular expression. Real contracts hide here (the job env must contain every variable the module reads; the API role must be allowed to read every column the query selects): keep the contract, change the way it is checked. When no parse exists and the text really is the contract, see "Keeping a change detector knowingly".

A legitimate use of text containment is a generated file: the generator output must appear in the committed file. Compare the whole generated text with the file, name the regeneration command in the failure message, and baseline the test with that reason.

## 2. A constant compared with itself (TAUTOLOGY, ECHO)
The expected value is typed in the test from the same place the code gets it, so the assertion restates the code. It passes for any behaviour and fails on any intended change, which then edits code and test together.

| Bad | Good |
| :--- | :--- |
| `assert module.RETRIES == 3` | `assert calls_before_giving_up(failing_service) == 3` (run the retry loop with a fake that always fails) |
| `assert set(module.WRITE_ACTIONS) == {"a", "b", "c"}` | parametrize the guard test over `module.WRITE_ACTIONS`, so every action is exercised and a new one is covered |
| `assert "exported_at IS NULL" in module.EXPORT_SQL` | export twice against the test double of the database and assert the second run takes nothing |
| `assert not hasattr(module, "old_name")` (a removed name stays absent) | delete it; an import of the removed name elsewhere fails already |
| `assert package.alias is package.module` (module identity) | assert the behaviour that needs both names to be the same object, or nothing |
| `assert helper.LIMITS == {"cpu": "2"}` read back from the value the builder just wrote | assert on what a consumer sees: the object the builder returns passes the validator, or runs under that limit |

A constant inside a test that also runs the code (`assert result == 4` then `assert module.MAX == 5`) is a smaller smell: the second line pins a number nothing uses; delete it.

## 3. The name promises behaviour, the body checks a constant
`test_released_entry_that_recurs_starts_again` and a body that finds one substring in one SQL string. The test list reads as if the behaviour were covered, so nobody writes the real test. Fix it first: these hide gaps.

Bad:
```python
def test_second_export_takes_nothing_new():
    assert "exported_at IS NULL" in module.EXPORT_SQL
```
Good:
```python
def test_second_export_takes_nothing_new(fake_db):
    module.export(fake_db)
    assert module.export(fake_db) == 0
```
Also rename a test whose name says the opposite of its body ("nothing is enforced" over a body that checks the switches are on).

## 4. Duplicates (DUPLICATE)
- The same check in two files (a special case of a general test that already covers every item): delete the special case.
- One-value parametrization whose assertion is already in the test for the whole set.
- A regular-expression version of a check that another test does by parsing the same files.
- The same body in several test files over different tables: one parametrized test over the shared registry covers them and any item added later.
Check by name and by body before deleting; keep the one that fails with the clearer message.

## 5. Prose pinned as a document (DOC-TEXT)
A docs-consistency check is worth keeping when it guards a rule (every alert has a runbook; every link resolves; a number appears once). It is not when it pins words.

Bad: `assert "orphans" in runbook` (a rewrite of the sentence fails it). Good: check that the runbook link of each rule resolves to an existing anchor, and that the section is not empty.
Bad: `assert "ADR 0100" in policy["note"]` where nothing reads the note. Good: delete it, or turn the note into a field a tool reads and test the field.

## 6. Weak asserts
The test runs the code and checks almost nothing.

| Weak | Why it passes for wrong code | Stronger |
| :--- | :--- | :--- |
| `assert result is not None` as the only assert | any value, also a wrong one, is not `None` | assert the value, a field, or the reason text of a refusal |
| `assert plan(x) is not None` where `None` means allowed and anything else is a refusal | any refusal text passes | assert a word of the reason (`"memory" in plan(x)`), as the sibling tests do |
| no assert at all | passes unless the code raises | assert the result or side effect; for a refusal use `with pytest.raises(ErrorType, match="reason")` |
| `assert True`, `assert 1`, `assert "message"` | a constant is never false | assert the result of the call |
| `assert (cond, "message")` | a non-empty tuple is always true, and the parenthesised form is still a tuple (PEP 679 would have changed that and was rejected) | `assert cond, "message"` |

A test without an assert is acceptable as the accepting half of a refuse/accept pair (`with pytest.raises(...)` for the invalid input, a bare call for the valid one): it passes by not raising, and the neighbour proves the refusal. The checker leaves it alone when a `raises` block in the same file calls the same function, or when the name or docstring says it passes by not failing (`..._does_not_raise`, `..._is_accepted`, "should not crash"); a test with no assert that says nothing is flagged. Also check for an assert that is always weaker than its name: `assert len(items) > 0` after a filter that should keep exactly three.

## Keeping a change detector knowingly
A change detector (a test that fails when the code is edited, not when behaviour breaks) stays only when all of these hold: the property matters to a consumer or an operator, no behavioural handle exists at a cost you accept (no database in the test environment, the engine runs only in a cluster, the file is generated), and the failure message tells the next person what to do. Typical reasons: a generated file must equal the committed one; a security setting must stay set and only the manifest can show it; a decision record fixes a number and an intended change edits both on purpose.

Record it, never leave it implicit: one entry in the baseline file (`{"test": "path/test_x.py::test_name", "reason": "the pod can only be inspected through its manifest; no cluster in tests"}`) with the reason in one sentence and what would remove the need. `check_test_value.py` then lets the test pass, fails when the entry has no reason, and fails when the test is deleted or fixed and the entry is still there (the baseline only shrinks). A reason such as "legacy" or "faster" is not a reason.

## Finding them: `scripts/check_test_value.py`
Python 3.9+, standard library only; copy it with the other scripts. It parses test files (default `tests/**/test_*.py`, or the paths and globs given) and prints `path::function: kind: fix hint`.

| Kind | Flagged when |
| :--- | :--- |
| `constant-assert` | `assert True`, `assert 1`, `assert "text"`, `assert (cond, "message")` |
| `weak-assert` | every assert of the test is `x is not None` and nothing else checks (no `raises`, no check-like call); `re.search(...) is not None`, `shutil.which(...) is not None` and `getattr(...) is not None` are the check itself and are left alone |
| `no-assert` | no assert, no `raise`, no `raises`/`warns` block, no call named like assert, check, verify, expect, fail, validate ..., no `check=True`, no helper (of the file, or of a test-side module) that asserts, no fixture called as a function, not skipped, not named or documented as a no-failure test (`..._does_not_raise`, `..._is_accepted`, "should not crash"), and not the accepting side of a refuse/accept pair |
| `source-text` | text read from a repository file with a code or config suffix (`.py .sql .yaml .json ...`) through `open().read()`, `read_text()`, a module constant or a same-file helper, then used as the right side of `in`/`not in`, or searched with `.index/.find/.count` or `re.search/match/findall`. The file must be tracked by git, so a file a test or a program wrote, and anything under a temporary folder, never counts; a test that also parses the same file (a text pre-filter before `yaml.safe_load`) is left alone |
| `echo` | the test calls nothing and every assert compares an `UPPER_CASE` attribute of an imported module with a literal (`==`, `in`, `<=`, `is`) or checks that a name is absent (`not hasattr`) |

What it does not flag, because it needs judgment: names that over-promise, duplicates, pinned prose, tests that walk the whole repository by `os.walk`, sources read by a helper in another module, constants reached through a fixture or a subscript, a test that asserts something but too little, and everything in section 6 beyond the rows above. Review for these (the three questions) when you write or change tests.

Baseline (`--baseline FILE`, relative to `--root`): a JSON list of entries `{"test": "path::function", "reason": "...", "kind": "optional"}`; a method is `path::Class::method` (the bare method name also matches). Without `kind` an entry covers every kind found in that test; `kind` is one of the kinds above or `manual`, for a test a person judged weak that no rule flags (kept for the record: it is checked for a reason and for the test still existing, never for being flagged). A finding outside the baseline, an entry without a reason, and an entry whose file or test is gone or no longer flagged each fail with exit 1; entries of files that were not scanned in this run are left alone, so a hook that passes only the changed files works. `--list` prints every finding with its reason and every baseline problem and exits 0; exit 2 is a usage error.

Adopting it on an existing suite: run `--list`, fix the clear cases (they are quick: delete the tautology, parse the YAML), baseline the knowing exceptions with a reason, and wire the check so the baseline only shrinks. In pre-commit (a local hook, run on test files and the baseline):

```yaml
- repo: local
  hooks:
    - id: test-value
      name: tests that cannot fail
      entry: python tools/check_test_value.py --baseline tests/low_value_baseline.json
      language: system
      files: ^tests/.*\.py$|^tests/low_value_baseline\.json$
      pass_filenames: false
```
`pass_filenames: false` scans the default globs, so a deleted test with a baseline entry is noticed; with filenames the check runs faster and ignores entries of other files. Use the entry command of the project's own hook runner if it does not use pre-commit.
