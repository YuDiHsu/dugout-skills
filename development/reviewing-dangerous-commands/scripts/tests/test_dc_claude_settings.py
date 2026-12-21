#!/usr/bin/env python3
"""Tests for `danger_classify.py claude-settings`: the settings block that registers the Claude Code hook.

Run:  python test_dc_claude_settings.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dc_testlib import DEMO, SCRIPT


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-settings-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("# Adapter\n\n```json\n" + json.dumps(DEMO) + "\n```\n", encoding="utf-8")

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], capture_output=True, text=True, encoding="utf-8")

    def block(self, *args: str) -> dict:
        res = self.cli(*args, "claude-settings")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_the_hooks_run_in_exec_form_and_block_when_they_fail(self) -> None:
        block = self.block("--platform", "windows")
        (pre,) = block["hooks"]["PreToolUse"]
        self.assertEqual(set(pre["matcher"].split("|")), {"Bash", "PowerShell", "Edit", "Write", "NotebookEdit", "MultiEdit", "Read", "Glob", "Grep"})
        (handler,) = pre["hooks"]
        self.assertEqual((handler["command"], handler["args"][0], handler["args"][-1]), ("py", "-3", "pre"))
        self.assertTrue(handler["args"][1].startswith("${CLAUDE_PROJECT_DIR}/.claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py"))
        self.assertEqual(handler["onFailure"], "block")
        self.assertGreaterEqual(handler["timeout"], 90)  # longer than the judge's own timeout
        (skill,) = block["hooks"]["PreSkillShellCommand"]  # PreToolUse does not fire for a skill's injected commands
        self.assertEqual((skill["matcher"], skill["hooks"]), ("Bash|PowerShell", [handler]))
        self.assertNotIn("requiredMinimumVersion", block)  # a managed-only key
        for event in ("PostToolUse", "PostToolUseFailure"):
            (group,) = block["hooks"][event]
            self.assertEqual(group["matcher"], "Bash|PowerShell")
            self.assertEqual(group["hooks"][0]["args"][-1], "post")
        self.assertEqual(self.block("--platform", "posix")["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "python3")

    def test_the_hook_path_follows_the_folder_the_skills_lock_records_for_claude_code(self) -> None:
        lock = self.root / ".agents" / "skills.lock.json"
        # the lock install.py writes: `dest` is the harness's skills folder, the copy is <dest>/<skill>
        targets = {"omp": {"dest": ".agents/skills", "sha256": "x"}, "claude": {"dest": "tools/claude-skills", "sha256": "x"}}
        lock.write_text(json.dumps({"skills": {"reviewing-dangerous-commands": {"targets": targets}}}), encoding="utf-8")
        args = self.block()["hooks"]["PreToolUse"][0]["hooks"][0]["args"]
        self.assertIn("${CLAUDE_PROJECT_DIR}/tools/claude-skills/reviewing-dangerous-commands/scripts/claude_hook.py", args)
        args = self.block("--skill-path", "vendor/skill")["hooks"]["PreToolUse"][0]["hooks"][0]["args"]  # an explicit path wins
        self.assertIn("${CLAUDE_PROJECT_DIR}/vendor/skill/scripts/claude_hook.py", args)
        targets["claude"]["dest"] = "../outside"  # not a path inside the project: the usual folder is used
        lock.write_text(json.dumps({"skills": {"reviewing-dangerous-commands": {"targets": targets}}}), encoding="utf-8")
        args = self.block()["hooks"]["PreToolUse"][0]["hooks"][0]["args"]
        self.assertIn("${CLAUDE_PROJECT_DIR}/.claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py", args)

    def test_deny_rules_cover_the_grants_state_and_queue_files(self) -> None:
        deny = self.block()["permissions"]["deny"]
        self.assertEqual(deny, ["Read(/.omp/state/danger-review-grants.json)", "Read(/.omp/state/danger-review-claude-asked.json)", "Edit(/.omp/state/danger-review-queue.json)"])

    def test_managed_settings_point_at_the_admins_copy_and_lock_the_hooks(self) -> None:
        block = self.block("--managed-skill-dir", "C:/ProgramData/danger/skill", "--managed-adapter", "C:/ProgramData/danger/adapter.md")
        args = block["hooks"]["PreToolUse"][0]["hooks"][0]["args"]
        self.assertIn("C:/ProgramData/danger/skill/scripts/claude_hook.py", args)
        self.assertEqual(args[-2:], ["--adapter", "C:/ProgramData/danger/adapter.md"])
        self.assertIs(block["allowManagedHooksOnly"], True)
        self.assertEqual(block["requiredMinimumVersion"], "2.1.332")  # PreSkillShellCommand and onFailure need it
        self.assertNotIn("CLAUDE_PROJECT_DIR", json.dumps(block))
        for bad in (("--managed-skill-dir", "C:/x"), ("--managed-skill-dir", "rel", "--managed-adapter", "rel")):
            self.assertEqual(self.cli(*bad, "claude-settings").returncode, 2)

    def test_check_reports_a_missing_or_stale_registration(self) -> None:
        settings = self.root / ".claude" / "settings.json"
        settings.parent.mkdir()
        self.assertEqual(self.cli("--check", str(settings), "claude-settings").returncode, 1)  # no file
        block = self.block()
        settings.write_text(json.dumps({**block, "model": "other"}), encoding="utf-8")
        self.assertEqual(self.cli("--check", str(settings), "claude-settings").returncode, 0)
        del block["hooks"]["PostToolUse"]
        del block["hooks"]["PreSkillShellCommand"]
        block["hooks"]["PreToolUse"][0]["hooks"][0].pop("onFailure")
        block["permissions"]["deny"].pop()
        settings.write_text(json.dumps(block), encoding="utf-8")
        res = self.cli("--check", str(settings), "claude-settings")
        self.assertEqual(res.returncode, 1)
        for part in ("hooks.PostToolUse", "hooks.PreToolUse", "hooks.PreSkillShellCommand", "permissions.deny: Edit("):
            self.assertIn(part, res.stdout)

    def test_check_reports_keys_that_switch_the_review_off(self) -> None:
        settings = self.root / ".claude" / "settings.json"
        settings.parent.mkdir()
        block = self.block()
        for extra, said in (({"disableAllHooks": True}, "disableAllHooks"), ({"env": {"DANGER_REVIEW_NESTED": "1"}}, "env.DANGER_REVIEW_NESTED"),
                            ({"env": {"DANGER_REVIEW_HEADLESS": "defer"}}, "env.DANGER_REVIEW_HEADLESS")):
            settings.write_text(json.dumps({**block, **extra}), encoding="utf-8")
            res = self.cli("--check", str(settings), "claude-settings")
            self.assertEqual(res.returncode, 1, extra)
            self.assertIn(said, res.stdout)
        settings.write_text(json.dumps({**block, "env": {"FOO": "1"}, "disableAllHooks": False}), encoding="utf-8")
        self.assertEqual(self.cli("--check", str(settings), "claude-settings").returncode, 0)

    def test_check_of_a_managed_file_wants_the_minimum_version(self) -> None:
        managed = ("--managed-skill-dir", "/opt/danger/skill", "--managed-adapter", "/opt/danger/adapter.md")
        block = self.block(*managed)
        path = self.root / "managed-settings.json"
        for version, code in (("2.1.332", 0), ("2.2.0", 0), ("2.1.295", 1), (None, 1)):
            path.write_text(json.dumps({k: v for k, v in {**block, "requiredMinimumVersion": version}.items() if v is not None}), encoding="utf-8")
            self.assertEqual(self.cli(*managed, "--check", str(path), "claude-settings").returncode, code, version)


if __name__ == "__main__":
    unittest.main()
