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

Not this form: a generated file checked for freshness (`assert generate() in committed_text`, with the regeneration command in the failure message) and output looked up in a golden file. There the needle is what the code produced, so a wrong generator fails the test: that is behaviour, the checker does not flag it, and it needs no baseline entry. The weak form is a literal typed in the test and searched in the text.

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

Finding them: two tests with similar names or the same call of the code are candidates, not proof. Break the code they check, one break at a time (negate the condition, drop the write, return the old value), run both and note which fails. Tests that fail for the same breaks check the same thing; a test with one break of its own stays. Put the code back after each break.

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

A test without an assert is acceptable as the accepting half of a refuse/accept pair (`with pytest.raises(...)` for the invalid input, a bare call for the valid one): it passes by not raising, and the neighbour proves the refusal. Say so in the name, the docstring or a comment (`..._does_not_raise`, `..._is_accepted`, "should not crash"); the audit then leaves it alone, as it does when a `raises` block in the same file calls the same function. Also check for an assert that is always weaker than its name: `assert len(items) > 0` after a filter that should keep exactly three.

## A test with an end
A test that compares a new program with the one it replaces proves the move once. After the old program is gone it checks nothing, or keeps dead code alive. Write the end into the file when you write the test: what it compares, and the event after which it is deleted ("delete when the release that removes the old importer is accepted"). Delete it, the old program and its fixtures in the same change, after moving any expected result that still matters into an ordinary test.

## Keeping a change detector knowingly
A change detector (a test that fails when the code is edited, not when behaviour breaks) stays only when all of these hold: the property matters to a consumer or an operator, no behavioural handle exists at a cost you accept (no database in the test environment, the engine runs only in a cluster), and the failure message tells the next person what to do. Typical reasons: a security setting must stay set and only the manifest can show it; a decision record fixes a number and an intended change edits both on purpose.

Record it, never leave it implicit: one entry in the baseline file (`{"test": "path/test_x.py::test_name", "reason": "the pod can only be inspected through its manifest; no cluster in tests"}`) with the reason in one sentence and what would remove the need. `check_test_value.py` then lets the test pass, fails when the entry has no reason, and fails when the test is deleted or fixed and the entry is still there (the baseline only shrinks). A reason such as "legacy" or "faster" is not a reason.

## Finding them: `scripts/check_test_value.py`
Python 3.9+, standard library only; vendor it into the project's tools folder (`vendor.json`; the installer copies it, never edit the copy). It parses test files (default `tests/**/test_*.py`, or the paths and globs given; `--exclude GLOB` leaves files out, for example test files that are data for other tests) and prints `path::function: kind: fix hint`.

The rules come in two groups, because a check that blocks a commit must never block a correct change.

**Blocking rules** (the default; a finding outside the baseline is exit 1). Each is decided from the files alone, with no guess about what a call does:

| Kind | Flagged when | Left alone |
| :--- | :--- | :--- |
| `constant-assert` | a mistake, anywhere in the test: `assert (cond, "message")`, `assert "text", detail` (a text with a message: a comparison was meant); or a marker (`assert True`, `assert 1`, `assert 1, "note"`, `assert "reached"`) that is all the test has | a marker beside another assert, a raise, `pytest.fail` or anything that may check (`if ok: assert True` / `else: assert False` can fail); a marker in a function the test defines |
| `echo` | the test calls nothing and every assert compares `MODULE.UPPER_NAME` with a literal (`==`, `!=`, `in`, `<=`, `is` ...), where the module's file is in the repository, the name is assigned there once, at top level, from a literal, and the comparison is already true when the two literals are read (`assert mod.LIMIT == 5` beside `LIMIT = 5`) | attributes of imported objects and classes (`settings.DEBUG`, `Color.RED`), values computed at import, `str()`, `int()` or `len()` around the value (they run the object's own methods), an empty list, dict or set (something may fill it), a list, dict or set the module calls a method on, assigns into or hands to a function (a registry filled at import), a literal that differs from the module's, a name the test file assigns or patches |
| `source-text` | a test that only reads, with an `assert` that searches a literal needle (or a name that resolves to literals: a loop over a tuple, a parametrize value) in the text of a git-tracked code or config file (`.py .sql .yaml .json ...`) whose path is built from `__file__`: `"x" in text`, `"x" not in text`, `text.index("x") < text.index("y")`, `text.count("x") == 2`, `re.search("x", text)`, `any("x" in line for line in lines)`. "Only reads": every call is a builtin, a function of a module that runs no project code (`re`, `json`, `yaml`, `pathlib`, `os.path` ...), a same-file helper of that kind, or a string, path, regex or container method on such a value; no fixture but pytest's plain ones; no setup in the class | a test that calls anything else: it may have produced or rewritten the file, or the assert guards the input of the call that follows; a needle the code produced (freshness of a generated file, output looked up in a golden file); a search outside an `assert` (a filter, a skip marker, an offset or count fed to the code); a path relative to the working folder (a fixture, a plugin or the code may have moved it); an untracked file, a file kept for the tests (under `tests/`, `fixtures/`, `golden/` ...), a temporary or fixture folder; a test that also parses the same file |

**Audit rules** (`--audit` prints them after the blocking findings; they never change the exit status and the baseline never requires them):

| Kind | Listed when |
| :--- | :--- |
| `no-assert` | no assert, no `raise`, no `raises`/`warns`/`deprecated_call` block and nothing that may check: a call or decorator named like assert, check, verify, expect, fail, validate, wait; `check=True`; a helper of the file, of a test-side module or of a base class that asserts; a method called on a fixture or on what it returned; `with <parameter>:`; a returned value; `@given`. Not listed: a skipped test, a benchmark, the accepting side of a refuse/accept pair, a test whose name, docstring or comments say it passes by not failing |
| `weak-assert` | every assert is `x is not None`, where `x` is the direct result of a call that is not a lookup (get, find, search, match, which ...) and is not used afterwards |

Why these two only audit: they guess. On public suites most of their first findings did check something, and the list still holds deliberate "does not raise" tests, test files that are data for other tests and checks the scan cannot see. Read the list when you review tests; do not gate on it.

What neither group flags, because it needs judgment: names that over-promise, duplicates, pinned prose, a test that runs the code and also searches source text (a behaviour half and a text half: split it, then the text half is found), a file read by a path relative to the working folder, a search whose result is stored and asserted later, sources read by a helper in another module, constants reached through a fixture, a `from module import NAME` or a subscript, a removed name that stays absent (`not hasattr`), and a test that asserts something but too little. Review for these (the three questions) when you write or change tests.

Baseline (`--baseline FILE`, relative to `--root`): a JSON list of entries `{"test": "path::function", "reason": "...", "kind": "optional"}`. It gates the blocking rules only.
- A method is `path::Class::method`. `path::method` without the class covers that method name in every class of the file; write the class to name one.
- Without `kind` an entry covers every blocking kind found in that test; with a blocking `kind`, that kind only.
- `kind: manual` is a record of a test a person judged weak that no blocking rule flags; an entry with an audit kind (`no-assert`, `weak-assert`) is the same. A record needs a reason and an existing test and is never required to be flagged.
- Exit 1: a blocking finding outside the baseline, an entry without a reason, an entry whose file or test is gone, an entry (not a record) whose test is no longer flagged. The message says which, and to delete the entry: the baseline only shrinks.
- Left alone: entries of files that were not scanned in this run (a hook that passes only the changed files works) and of files this interpreter cannot parse (newer syntax); a file or test that cannot be analysed is a warning, never a traceback.
- `--list` prints every finding with its reason and every baseline problem and exits 0; exit 2 is a usage error.

Adopting it on an existing suite: run `--list --audit`, fix the clear cases (they are quick: delete the tautology, parse the YAML), baseline the knowing exceptions with a reason, and wire the blocking run so the baseline only shrinks. In pre-commit (a local hook, run on test files and the baseline):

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
`pass_filenames: false` scans the default globs, so a deleted test with a baseline entry is noticed; with filenames the check runs faster and ignores entries of other files. Do not add `--audit` to the hook: its findings are for a reader. Use the entry command of the project's own hook runner if it does not use pre-commit.
