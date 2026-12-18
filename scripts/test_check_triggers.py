"""Tests for scripts/check_triggers.py (standard library unittest; run: python scripts/test_check_triggers.py)."""
import contextlib
import io
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_triggers as ct  # noqa: E402

SKILLS = {
    "alpha-docs": "Moves and renames documentation folders. Use when a docs tree needs a new layout.",
    "beta-hooks": "Installs pre-commit hooks that block secrets. Use when a commit is rejected by a hook.",
    "gamma-handoff": "Writes a handoff file for the next session. Use when the user says 交接 or restarts.",
}


def make_repo(tmp: Path, evals: dict) -> Path:
    for name, desc in SKILLS.items():
        d = tmp / "cat" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f'---\nname: {name}\ndescription: "{desc}"\n---\n\nbody\n', encoding="utf-8")
        if name in evals:
            (d / "evals").mkdir()
            data = evals[name]
            (d / "evals" / "triggers.json").write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return tmp


def run_main(root: Path, *args: str):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ct.main(["--root", str(root), *args])
    return code, out.getvalue(), err.getvalue()


GOOD = {
    "alpha-docs": {"should_trigger": ["Rename the documentation folders"], "should_not_trigger": ["Block secrets in a hook"]},
    "beta-hooks": {"should_trigger": ["My commit was rejected by a hook"], "should_not_trigger": ["Rename the documentation folders"]},
    "gamma-handoff": {"should_trigger": ["幫我寫交接", "write a handoff for the next session"], "should_not_trigger": ["My commit was rejected by a hook"]},
}


class Tokens(unittest.TestCase):
    def test_inflections_meet(self):
        for group in (["rename", "renames", "renamed", "renaming"], ["commit", "commits", "committing", "committed"], ["tune", "tunes", "tuning"]):
            self.assertEqual(len({ct.tokenize(w)[0] for w in group}), 1, group)

    def test_stopwords_dropped_and_cjk_bigrams(self):
        self.assertEqual(ct.tokenize("How do I use the hook"), ["hook"])
        self.assertEqual(ct.tokenize("交接檔"), ["交接", "接檔"])
        self.assertEqual(ct.tokenize("寫"), ["寫"])


class Ranking(unittest.TestCase):
    def test_ties_count_against_and_zero_ranks_last(self):
        scores = {"a": 2.0, "b": 2.0, "c": 1.0, "d": 0.0}
        self.assertEqual(ct.rank_of(scores, "a"), 2)
        self.assertEqual(ct.rank_of(scores, "c"), 3)
        self.assertEqual(ct.rank_of(scores, "d"), 4)
        self.assertTrue(ct.is_first(scores, "b"))
        self.assertFalse(ct.is_first({"a": 0.0, "b": 0.0}, "a"))

    def test_index_prefers_the_matching_description(self):
        index = ct.Index({n: d for n, d in SKILLS.items()})
        scores = index.scores("a hook rejected my commit")
        self.assertEqual(ct.top_names(scores, 1), ["beta-hooks"])
        self.assertEqual(index.scores("zzz qqq"), {n: 0.0 for n in SKILLS})


class Cli(unittest.TestCase):
    def test_all_pass_exit_0(self):
        with tempfile.TemporaryDirectory() as t:
            code, out, _ = run_main(make_repo(Path(t), GOOD))
        self.assertEqual(code, 0, out)
        self.assertIn("0 miss(es)", out)

    def test_miss_exits_1_and_report_exits_0(self):
        bad = dict(GOOD)
        bad["alpha-docs"] = {"should_trigger": ["Rename the documentation folders", "zzz nothing matches"], "should_not_trigger": ["Rename the documentation folders"]}
        with tempfile.TemporaryDirectory() as t:
            root = make_repo(Path(t), bad)
            code, out, _ = run_main(root)
            rcode, rout, _ = run_main(root, "--report")
        self.assertEqual(code, 1)
        self.assertIn("should_trigger: 'zzz nothing matches' -> no word of the request matches this skill; top: nothing matched", out)
        self.assertIn("should_not_trigger: 'Rename the documentation folders' -> ranked first", out)
        self.assertEqual(rcode, 0)
        self.assertEqual(out, rout)

    def test_top_option_loosens_a_trigger_miss(self):
        evals = dict(GOOD)
        evals["beta-hooks"] = {"should_trigger": ["rename documentation folders in a hook"], "should_not_trigger": ["write a handoff for the next session"]}
        with tempfile.TemporaryDirectory() as t:
            root = make_repo(Path(t), evals)
            self.assertEqual(run_main(root, "--top", "1")[0], 1)
            self.assertEqual(run_main(root, "--top", "2")[0], 0)

    def test_missing_or_malformed_evals_exit_2(self):
        with tempfile.TemporaryDirectory() as t:
            missing = dict(GOOD)
            del missing["beta-hooks"]
            code, _, err = run_main(make_repo(Path(t), missing))
        self.assertEqual(code, 2)
        self.assertIn("beta-hooks: missing evals/triggers.json", err)
        for payload in ("{not json", '{"should_trigger": ["a"]}', '{"should_trigger": [], "should_not_trigger": []}', '{"should_trigger": [1], "should_not_trigger": []}'):
            with tempfile.TemporaryDirectory() as t:
                broken = dict(GOOD, **{"beta-hooks": payload})
                code, _, err = run_main(make_repo(Path(t), broken), "--report")
            self.assertEqual(code, 2, payload)
            self.assertIn("beta-hooks", err)


FAKE_MODEL = '''\
import json, os, sys, time, uuid
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
answers_file, calls_dir = sys.argv[1], sys.argv[2]
prompt = sys.argv[3] if len(sys.argv) > 3 else sys.stdin.read()
request = prompt.split("<request>\\n", 1)[1].split("\\n</request>", 1)[0]
# one file per call: parallel appends to one file can lose a line on Windows
with open(os.path.join(calls_dir, uuid.uuid4().hex + ".json"), "w", encoding="utf-8") as f:
    f.write(json.dumps(request, ensure_ascii=False))
with open(answers_file, encoding="utf-8") as f:
    answer = json.load(f)[request]
if isinstance(answer, dict):
    time.sleep(answer.get("sleep", 0))
    sys.stderr.write(answer.get("stderr", ""))
    sys.exit(answer.get("exit", 0))
print(answer)
'''

REQ_RENAME, REQ_SECRETS, REQ_COMMIT, REQ_HANDOFF_ZH, REQ_HANDOFF = (
    "Rename the documentation folders", "Block secrets in a hook", "My commit was rejected by a hook", "幫我寫交接", "write a handoff for the next session")


def say(*names: str) -> str:
    return json.dumps({"skills": list(names)})


PERFECT = {
    REQ_RENAME: say("alpha-docs"),
    REQ_SECRETS: say("beta-hooks"),
    REQ_COMMIT: say("beta-hooks"),
    REQ_HANDOFF_ZH: say("gamma-handoff"),
    REQ_HANDOFF: say("gamma-handoff"),
}


class Prompt(unittest.TestCase):
    def test_prompt_lists_every_description_verbatim_sorted_and_the_request(self):
        prompt = ct.build_prompt(dict(reversed(list(SKILLS.items()))), "the request")
        positions = [prompt.index(f"- {n}: {d}") for n, d in sorted(SKILLS.items())]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("<request>\nthe request\n</request>", prompt)
        self.assertIn('{"skills": []}', prompt)

    def test_parse_answer(self):
        self.assertEqual(ct.parse_answer('{"skills": ["a", " b "]}'), ["a", "b"])
        self.assertEqual(ct.parse_answer('Sure!\n```json\n{"skills": []}\n```'), [])
        self.assertEqual(ct.parse_answer('{"note": 1} then {"skills": ["a"]}'), ["a"])
        for bad in ("", "no json", '{"skills": "a"}', '{"skills": [1]}', '["a"]', '{"skills": ["a"]', "{{"):
            self.assertIsNone(ct.parse_answer(bad), bad)

    def test_placeholder_goes_into_the_argument_otherwise_stdin(self):
        argv, stdin = ct.command_argv(f"{shlex.quote(sys.executable)} -c 'x' --msg={{prompt}}", "P Q")
        self.assertEqual((argv[-1], stdin), ("--msg=P Q", None))
        argv, stdin = ct.command_argv(f"{shlex.quote(sys.executable)} -c 'x'", "P Q")
        self.assertEqual((argv[-1], stdin), ("x", "P Q"))


class ModelMode(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = make_repo(self.tmp / "repo", GOOD)
        (self.tmp / "fake.py").write_text(FAKE_MODEL, encoding="utf-8")
        self.calls = self.tmp / "calls"
        self.calls.mkdir()
        self.cache = self.tmp / "cache.json"

    def command(self, answers: dict, placeholder: bool = False) -> str:
        (self.tmp / "answers.json").write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        parts = [shlex.quote(Path(sys.executable).as_posix()), shlex.quote((self.tmp / "fake.py").as_posix()),
                 shlex.quote((self.tmp / "answers.json").as_posix()), shlex.quote(self.calls.as_posix())]
        return " ".join(parts + (["{prompt}"] if placeholder else []))

    def call_count(self) -> int:
        return len(list(self.calls.iterdir()))

    def run_model(self, answers: dict, *args: str, placeholder: bool = False):
        return run_main(self.root, "--model-cmd", self.command(answers, placeholder), "--jobs", "2", *args)

    def test_perfect_answers_pass_and_each_distinct_request_is_asked_once(self):
        code, out, err = self.run_model(PERFECT)
        self.assertEqual(code, 0, out + err)
        self.assertIn("recall 1.000 (4/4), precision 1.000 (4/4), unparseable 0", out)
        self.assertIn("5 distinct request(s), 5 sent to the model, 0 from the cache", out)
        self.assertEqual(self.call_count(), 5)

    def test_prompt_as_argument_works_like_stdin(self):
        code, out, err = self.run_model(PERFECT, placeholder=True)
        self.assertEqual(code, 0, out + err)
        self.assertIn("recall 1.000", out)

    def test_wrong_and_extra_choices_are_listed_with_the_chosen_skills(self):
        answers = dict(PERFECT, **{REQ_RENAME: say("beta-hooks"), REQ_COMMIT: say("beta-hooks", "alpha-docs"), REQ_HANDOFF: say()})
        code, out, _ = self.run_model(answers)
        self.assertEqual(code, 1)
        self.assertIn(f"should_trigger: {REQ_RENAME!r} -> model chose: beta-hooks", out)
        self.assertIn(f"should_not_trigger: {REQ_RENAME!r} -> model chose: beta-hooks", out)
        self.assertIn(f"should_trigger: {REQ_HANDOFF!r} -> model chose: nothing", out)
        self.assertIn("recall 0.500 (2/4)", out)
        self.assertIn("< --min-recall 0.9", out)
        self.assertIn("precision 0.500 (2/4)", out)  # right: beta+commit, gamma+zh; wrong: beta+rename (a negative), alpha+commit (another skill's request)

    def test_thresholds_decide_the_exit_code(self):
        extra = dict(PERFECT, **{REQ_COMMIT: say("beta-hooks", "alpha-docs")})
        code, out, _ = self.run_model(extra)
        self.assertEqual(code, 1)
        self.assertIn("recall 1.000 (4/4), precision 0.800 (4/5)", out)
        self.assertIn("precision 0.800 < --min-precision 0.9", out)
        self.assertEqual(self.run_model(extra, "--min-precision", "0.8")[0], 0)
        self.assertEqual(self.run_model(extra, "--report")[0], 0)
        self.assertEqual(self.run_model(PERFECT, "--min-recall", "1", "--min-precision", "1")[0], 0)
        self.assertEqual(self.run_model(PERFECT, "--min-recall", "1.5")[0], 2)

    def test_unparseable_answers_and_command_failures_are_misses_and_shown(self):
        answers = dict(PERFECT, **{
            REQ_RENAME: "I would pick alpha-docs",
            REQ_SECRETS: {"exit": 3, "stderr": "boom"},
            REQ_HANDOFF: {"sleep": 30},
        })
        code, out, _ = self.run_model(answers, "--timeout", "6", "--min-recall", "0", "--min-precision", "0")
        self.assertEqual(code, 1)
        self.assertIn(f"should_trigger: {REQ_RENAME!r} -> unparseable answer: I would pick alpha-docs", out)
        self.assertIn(f"should_not_trigger: {REQ_SECRETS!r} -> command exited 3: boom", out)
        self.assertIn(f"should_trigger: {REQ_HANDOFF!r} -> timed out after 6s", out)
        self.assertIn("unparseable 3", out)
        self.assertIn("3 request(s) got no usable answer", out)

    def test_missing_command_is_a_miss_not_a_crash(self):
        code, out, _ = run_main(self.root, "--model-cmd", "no-such-program-xyz --flag")
        self.assertEqual(code, 1)
        self.assertIn("cannot run the command", out)
        self.assertIn("recall 0.000", out)

    def test_cache_makes_reruns_free_and_keys_on_command_and_prompt(self):
        self.assertEqual(self.run_model(PERFECT, "--cache", str(self.cache))[0], 0)
        self.assertEqual(self.call_count(), 5)
        code, out, _ = self.run_model(PERFECT, "--cache", str(self.cache))
        self.assertEqual(code, 0)
        self.assertEqual(self.call_count(), 5)
        self.assertIn("0 sent to the model, 5 from the cache", out)
        # another command (here: prompt as argument) does not reuse the cached answers
        self.run_model(PERFECT, "--cache", str(self.cache), placeholder=True)
        self.assertEqual(self.call_count(), 10)
        # a changed description changes the prompt and so the key
        skill_md = next(self.root.rglob("alpha-docs/SKILL.md"))
        skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("new layout", "new structure"), encoding="utf-8")
        self.run_model(PERFECT, "--cache", str(self.cache))
        self.assertEqual(self.call_count(), 15)
        self.assertEqual(len(json.loads(self.cache.read_text(encoding="utf-8"))), 15)

    def test_failed_answers_are_not_cached(self):
        broken = dict(PERFECT, **{REQ_RENAME: {"exit": 1}})
        self.run_model(broken, "--cache", str(self.cache))
        self.assertEqual(len(json.loads(self.cache.read_text(encoding="utf-8"))), 4)
        code, out, _ = self.run_model(PERFECT, "--cache", str(self.cache))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call_count(), 6)

    def test_corrupt_cache_exits_2_and_is_left_alone(self):
        self.cache.write_text("{broken", encoding="utf-8")
        code, _, err = self.run_model(PERFECT, "--cache", str(self.cache))
        self.assertEqual(code, 2)
        self.assertIn("cache", err)
        self.assertEqual(self.cache.read_text(encoding="utf-8"), "{broken")
        self.assertEqual(self.call_count(), 0)

    def test_skill_filter_and_limit_narrow_what_is_asked(self):
        code, out, _ = self.run_model(PERFECT, "--skill", "gamma-handoff")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call_count(), 3)
        self.assertIn("gamma-handoff", out)
        self.assertNotIn("alpha-docs", out)
        self.assertIn("recall 1.000 (2/2)", out)
        for call in self.calls.iterdir():
            call.unlink()
        code, out, _ = self.run_model(PERFECT, "--limit", "1")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call_count(), 4)  # gamma's second should_trigger is dropped; the rest are distinct
        self.assertIn("recall 1.000 (3/3)", out)

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.run_model(PERFECT, "--skill", "nope")[0], 2)
        self.assertEqual(run_main(self.root, "--skill", "alpha-docs")[0], 2)
        self.assertEqual(run_main(self.root, "--cache", str(self.cache))[0], 2)
        self.assertEqual(run_main(self.root, "--model-cmd", "  ")[0], 2)
        self.assertEqual(self.run_model(PERFECT, "--jobs", "0")[0], 2)
        self.assertEqual(self.run_model(PERFECT, "--limit", "0")[0], 2)

    def test_lexical_mode_stays_the_default(self):
        code, out, _ = run_main(self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("Lexical proxy only", out)


if __name__ == "__main__":
    unittest.main()
