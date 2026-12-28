#!/usr/bin/env python3
"""Tests for `danger_classify.py codex-settings`: the hooks block and the rule file that register the Codex hook, and
the check of a project's `.codex` folder against them.

Run:  python test_dc_codex_settings.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dc_testlib import DEMO, SCRIPT, dc

from dc_rules import codex as cx

SKILL = "reviewing-dangerous-commands"
ADAPTER = {**DEMO, "judge": {"backend": "off"}}  # no judge program to look for on this machine
AD = dc.validate_adapter(ADAPTER)


class SettingsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-codex-set-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = self.root / "codex-home"
        self.home.mkdir()
        self.dot = self.root / ".codex"
        adapter = self.root / ".agents" / "adapters" / SKILL / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("# Adapter\n\n```json\n" + json.dumps(ADAPTER) + "\n```\n", encoding="utf-8")

    def cli(self, *args: str, **more: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "CODEX_HOME": str(self.home), **more}
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], capture_output=True, text=True, encoding="utf-8", env=env)

    def install(self, ad: dict = AD, skill_rel: str = f".agents/skills/{SKILL}", others: dict | None = None) -> None:
        """Write what `codex-settings` prints into the project, next to the hooks of another tool."""
        hooks = cx.settings_block(ad, skill_rel)["hooks"]
        for event, groups in (others or {}).items():
            hooks[event] = [*groups, *hooks.get(event, [])]
        (self.dot / "rules").mkdir(parents=True, exist_ok=True)
        (self.dot / "hooks.json").write_text(json.dumps({"hooks": hooks}, indent=2), encoding="utf-8")
        (self.dot / "rules" / "danger-review.rules").write_text(cx.rules_text(ad), encoding="utf-8")

    def problems(self, ad: dict = AD, skill_rel: str = f".agents/skills/{SKILL}") -> tuple:
        return cx.settings_problems(ad, skill_rel, self.dot, self.home)


class BlockTests(SettingsCase):
    def test_one_block_serves_both_platforms_and_reviews_the_shell_and_patches(self) -> None:
        hooks = cx.settings_block(AD)["hooks"]
        self.assertEqual(set(hooks), {"PreToolUse", "PermissionRequest", "PostToolUse", "UserPromptSubmit"})
        (pre,) = hooks["PreToolUse"]
        self.assertEqual(pre["matcher"], "^(Bash|apply_patch)$")
        (handler,) = pre["hooks"]
        self.assertTrue(handler["command"].startswith("sh -c '"))
        self.assertIn("python3 ", handler["command"])
        self.assertIn("& py -3 ", handler["commandWindows"])
        for text in (handler["command"], handler["commandWindows"]):
            self.assertIn(f".agents/skills/{SKILL}/scripts/codex_hook.py", text)
            self.assertIn(" pre --root ", text)
            self.assertIn("exit 2", text)
        self.assertEqual(handler["command"].count("'"), 2)  # the POSIX text is one single-quoted word for sh
        for event in ("PermissionRequest", "PostToolUse"):
            self.assertEqual(hooks[event][0]["matcher"], "^Bash$")
            self.assertNotIn("exit 2", hooks[event][0]["hooks"][0]["commandWindows"])  # only a call before it runs can be blocked
        self.assertNotIn("matcher", hooks["UserPromptSubmit"][0])

    def test_codexs_timeout_is_later_than_the_hooks_own_clock(self) -> None:
        for seconds in (5, 60, 300):
            ad = dc.validate_adapter({**DEMO, "judge": {"timeout_seconds": seconds}})
            timeout = cx.settings_block(ad)["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
            # past the timeout Codex runs the call: the clock answers 5 s before its limit and the hard timer 15 s after it
            self.assertGreaterEqual(timeout - cx.hook_timeout(ad), cx.HARD_AFTER + 30)
            self.assertGreater(cx.hook_timeout(ad), seconds)

    def test_the_hook_path_follows_the_folder_the_skills_lock_records_for_codex(self) -> None:
        lock = self.root / ".agents" / "skills.lock.json"
        targets = {"claude": {"dest": ".claude/skills", "sha256": "x"}, "codex": {"dest": "tools/agent-skills", "sha256": "x"}}
        lock.write_text(json.dumps({"skills": {SKILL: {"targets": targets}}}), encoding="utf-8")
        block = json.loads(self.cli("--part", "hooks", "codex-settings").stdout)
        self.assertIn(f"tools/agent-skills/{SKILL}/scripts/codex_hook.py", block["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        block = json.loads(self.cli("--part", "hooks", "--skill-path", "vendor/skill", "codex-settings").stdout)  # an explicit path wins
        self.assertIn("vendor/skill/scripts/codex_hook.py", block["hooks"]["PostToolUse"][0]["hooks"][0]["commandWindows"])
        bad = self.cli("--skill-path", "it's", "codex-settings")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("cannot be written in a hook command", bad.stderr)

    def test_the_rule_file_prompts_for_the_gate_with_either_launcher(self) -> None:
        rules = cx.rules_text(AD)
        self.assertEqual(rules.count("prefix_rule("), 2)
        self.assertIn('pattern = ["py", "-3", "-X", "danger-review-gate"]', rules)
        self.assertIn('pattern = ["python3", "-X", "danger-review-gate"]', rules)
        self.assertEqual(rules.count('decision = "prompt"'), 2)
        self.assertEqual((rules.count("match = ["), rules.count("not_match = [")), (4, 2))  # `match = [` is in `not_match = [` too
        self.assertIn("the demo owner", rules)
        self.assertNotIn("C:/Users", rules)  # no path of this machine: the file is committed
        self.assertTrue(rules.isascii())
        zh = cx.rules_text(dc.validate_adapter({**DEMO, "owner_dialog": {"language": "zh-TW"}}))
        self.assertIn("\u6838\u53ef", zh)  # the owner reads the justification in the prompt

    def test_the_command_prints_both_parts_or_one(self) -> None:
        both = self.cli("codex-settings").stdout
        hooks, rules = self.cli("--part", "hooks", "codex-settings").stdout, self.cli("--part", "rules", "codex-settings").stdout
        self.assertEqual(json.loads(hooks), cx.settings_block(AD))
        self.assertTrue(rules.startswith("# Generated by"))
        self.assertEqual(both, f"# .codex/hooks.json: merge these entries into the file's `hooks` (keep the hooks of other tools)\n{hooks}# .codex/rules/danger-review.rules: the whole file\n{rules}")


class CheckTests(SettingsCase):
    def test_a_folder_that_holds_the_block_and_the_rule_file_is_current(self) -> None:
        self.install()
        problems, notes = self.problems()
        self.assertEqual(problems, [])
        self.assertEqual(notes, [cx.TRUST_NOTE])
        res = self.cli("--check", str(self.dot), "codex-settings")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("are current", res.stdout)
        self.assertIn("Only you can see that: open /hooks in Codex", res.stdout)  # trust is never claimed
        self.assertEqual(self.cli("--check", str(self.dot / "hooks.json"), "codex-settings").returncode, 0)  # the file names its folder

    def test_hooks_of_other_tools_next_to_ours_are_fine(self) -> None:
        other = {"type": "command", "command": "python3 other.py", "timeout": 30}
        self.install(others={"PreToolUse": [{"matcher": "Bash", "hooks": [other]}], "Stop": [{"hooks": [other]}], "PostToolUse": [{"matcher": "^Bash$", "hooks": [other]}]})
        self.assertEqual(self.problems()[0], [])

    def test_a_missing_or_changed_handler_is_reported(self) -> None:
        missing = self.problems()[0]
        self.assertTrue(any("hooks.json is missing" in p for p in missing))
        self.assertTrue(any("danger-review.rules is missing" in p for p in missing))
        self.assertEqual(self.cli("--check", str(self.dot), "codex-settings").returncode, 1)
        self.install()
        path = self.dot / "hooks.json"
        have = json.loads(path.read_text(encoding="utf-8"))
        for change in (
            lambda h: h["PreToolUse"][0]["hooks"][0].update(timeout=5),
            lambda h: h["PreToolUse"][0]["hooks"][0].update(commandWindows="py -3 x.py pre"),  # no longer blocks when it fails
            lambda h: h["PreToolUse"][0].update(matcher="^Bash$"),  # patches unreviewed
            lambda h: h.pop("PermissionRequest"),
            lambda h: h["PostToolUse"][0]["hooks"].clear(),
        ):
            hooks = json.loads(json.dumps(have["hooks"]))
            change(hooks)
            path.write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
            problems = self.problems()[0]
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("is missing or differs", problems[0])
        self.install()
        self.assertEqual(len(self.problems(skill_rel="other/place")[0]), 4)  # every handler names another script
        path.write_text("not json", encoding="utf-8")
        self.assertIn("holds no `hooks` object", self.problems()[0][0])

    def test_a_changed_rule_file_is_reported(self) -> None:
        self.install()
        rules = self.dot / "rules" / "danger-review.rules"
        rules.write_text(cx.rules_text(AD).replace('decision = "prompt"', 'decision = "allow"'), encoding="utf-8")
        self.assertIn("differs from the generated rule file", self.problems()[0][0])
        rules.write_bytes(cx.rules_text(AD).replace("\n", "\r\n").encode("utf-8"))  # a checkout with other line ends is the same file
        self.assertEqual(self.problems()[0], [])
        self.assertIn("differs", self.problems(dc.validate_adapter({**DEMO, "owner": "someone else"}))[0][0])  # the adapter changed: regenerate

    def test_hooks_turned_off_and_auto_review_are_reported_from_the_project_and_the_user_config(self) -> None:
        self.install()
        for folder in (self.dot, self.home):
            config = folder / "config.toml"
            for text, word in (
                ("[features]\nhooks = false\n", "features.hooks is false"),
                ("model = \"x\"\n[features]\ncodex_hooks = false  # off\n", "features.codex_hooks is false"),
                ("features.hooks = false\n", "features.hooks is false"),
                ("approvals_reviewer = \"auto_review\"\n", "a model, not the owner"),
                ("[profiles.fast]\napprovals_reviewer = 'auto_review'\n", "profiles.fast.approvals_reviewer"),
            ):
                config.write_text(text, encoding="utf-8")
                problems = self.problems()[0]
                self.assertEqual(len(problems), 1, (text, problems))
                self.assertIn(word, problems[0])
            for text in ("[features]\nhooks = true\n", "approvals_reviewer = \"user\"\n", "# hooks = false\n[other]\nhooks = false\n"):
                config.write_text(text, encoding="utf-8")
                self.assertEqual(self.problems()[0], [], text)
            config.write_text("approval_policy = \"never\"\n", encoding="utf-8")
            problems, notes = self.problems()
            self.assertEqual(problems, [])
            self.assertIn("every `ask` is denied as pending", notes[0])
            config.unlink()

    def test_a_judge_program_that_is_not_installed_is_a_note(self) -> None:
        cli_judge = dc.validate_adapter({**DEMO, "judge": {"backend": "claude-cli"}})
        self.install(cli_judge)
        empty = self.root / "no-programs"
        empty.mkdir()
        problems, notes = cx.settings_problems(cli_judge, f".agents/skills/{SKILL}", self.dot, self.home, {"PATH": str(empty)})
        self.assertEqual(problems, [])  # the review works: the owner is asked instead of the judge
        self.assertIn("every `judge` verdict then goes to the owner", notes[0])
        self.assertEqual(cx.settings_problems(AD, f".agents/skills/{SKILL}", self.dot, self.home, {"PATH": str(empty)})[1], [cx.TRUST_NOTE])  # backend off: nothing to find
        adapter = self.root / ".agents" / "adapters" / SKILL / "adapter.md"
        adapter.write_text("# Adapter\n\n```json\n" + json.dumps({**DEMO, "judge": {"backend": "claude-cli"}}) + "\n```\n", encoding="utf-8")
        res = self.cli("--check", str(self.dot), "codex-settings", PATH=str(empty))
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("note: judge.backend is claude-cli and the `claude` program is not on PATH", res.stdout)

    def test_the_command_reads_the_users_config_from_codex_home(self) -> None:
        self.install()
        (self.home / "config.toml").write_text("approvals_reviewer = \"auto_review\"\n", encoding="utf-8")
        res = self.cli("--check", str(self.dot), "codex-settings")
        self.assertEqual(res.returncode, 1)
        self.assertIn("auto-review", res.stdout)
        self.assertIn("note: not checked here", res.stdout)


if __name__ == "__main__":
    unittest.main()
