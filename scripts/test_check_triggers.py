"""Tests for scripts/check_triggers.py (standard library unittest; run: python scripts/test_check_triggers.py)."""
import contextlib
import io
import json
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


if __name__ == "__main__":
    unittest.main()
