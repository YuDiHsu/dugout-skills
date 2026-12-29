#!/usr/bin/env python3
"""Tests for the guards of the Claude Code hook: the review's own files (through a file tool and through a shell command),
and commands that start another Claude Code session.

Run:  python test_dc_claude_guards.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from dc_claudelib import ASK_CMD, HookCase
from dc_testlib import DEMO

SETTINGS = ".claude/settings.json"
ADAPTER = ".agents/adapters/reviewing-dangerous-commands/adapter.md"
HOOK_FILE = ".claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py"


class FileToolTests(HookCase):
    def test_file_tools_may_not_touch_the_grants_or_state_file(self) -> None:
        for tool, key in (("Read", "file_path"), ("Edit", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            for name in ("danger-review-grants.json", "danger-review-claude-asked.json"):
                out = self.call("pre", self.payload(tool=tool, tool_input={key: str(self.root / ".omp" / "state" / name)}))
                self.assertEqual(self.decision(out)[0], "deny", (tool, name))
        stream = self.call("pre", self.payload(tool="Read", tool_input={"file_path": str(self.root / ".omp/state/danger-review-grants.json::$DATA")}))
        self.assertEqual(self.decision(stream)[0], "deny")
        folder = self.call("pre", self.payload(tool="Grep", tool_input={"pattern": "x", "path": str(self.root / ".omp" / "state")}))
        self.assertEqual(self.decision(folder)[0], "deny")

    def test_the_queue_file_may_be_read_but_not_changed(self) -> None:
        path = str(self.root / ".omp" / "state" / "danger-review-queue.json")
        self.assertIsNone(self.call("pre", self.payload(tool="Read", tool_input={"file_path": path})).output)
        for tool in ("Edit", "Write"):
            self.assertEqual(self.decision(self.call("pre", self.payload(tool=tool, tool_input={"file_path": path})))[0], "deny", tool)

    def test_changing_the_settings_the_adapter_or_the_reviewer_needs_the_owner(self) -> None:
        paths = [self.root / rel for rel in (SETTINGS, ".claude/settings.local.json", ADAPTER, HOOK_FILE, ".agents/skills/reviewing-dangerous-commands/SKILL.md")]
        paths += [Path.home() / ".claude" / "settings.json", self.root / "packages" / "web" / ".claude" / "settings.json"]  # the user's, a nested project's
        for path in paths:
            out = self.call("pre", self.payload(tool="Write", tool_input={"file_path": str(path), "content": "{}"}))
            self.assertEqual(self.decision(out)[0], "ask", path)
        self.assertIsNone(self.call("pre", self.payload(tool="Edit", tool_input={"file_path": str(self.root / "src" / "app.py")})).output)
        self.assertIsNone(self.call("pre", self.payload(tool="Edit", tool_input={"file_path": str(self.root / ".vscode" / "settings.json")})).output)
        self.assertIsNone(self.call("pre", self.payload(tool="Read", tool_input={"file_path": str(self.root / ".claude" / "settings.json")})).output)


class PinnedFolderTests(HookCase):
    """A copy of the skill in a folder only the project's skills lock names is guarded like the usual ones."""

    SKILLS = "tools/agent-skills"  # what the lock records: the harness's skills folder
    FOLDER = f"{SKILLS}/reviewing-dangerous-commands"

    def setUp(self) -> None:
        super().setUp()
        lock = {"skills": {"reviewing-dangerous-commands": {"targets": {"claude": {"dest": self.SKILLS, "sha256": "x"}}}}}
        (self.root / ".agents" / "skills.lock.json").write_text(json.dumps(lock), encoding="utf-8")

    def test_a_file_tool_or_a_command_that_changes_it_asks(self) -> None:
        out = self.call("pre", self.payload(tool="Edit", tool_input={"file_path": str(self.root / self.FOLDER / "scripts" / "claude_hook.py")}))
        self.assertEqual(self.decision(out)[0], "ask")
        self.assertEqual(self.decision(self.pre(f"rm -f {self.FOLDER}/scripts/claude_hook.py"))[0], "ask")

    def test_reading_it_and_running_its_scripts_pass(self) -> None:
        for cmd in (f"cat {self.FOLDER}/SKILL.md", f"py -3 {self.FOLDER}/scripts/danger_classify.py explain oc get pods"):
            self.assertIsNone(self.pre(cmd).output, cmd)


class ShellCommandTests(HookCase):
    def ask(self, cmd: str, env: dict[str, str] | None = None, mode: str = "default", tool: str = "Bash") -> None:
        decision, reason = self.decision(self.pre(cmd, env, mode=mode, tool=tool))
        self.assertEqual(decision, "ask", cmd)
        self.assertIn("how commands are reviewed", reason, cmd)

    def test_a_command_that_may_change_the_reviews_files_asks_the_owner(self) -> None:
        for target in (SETTINGS, ADAPTER, HOOK_FILE, "~/.claude/settings.json"):
            for cmd in (f"echo '{{}}' > {target}", f"rm -f {target}", f"sed -i 's/block/continue/' {target}", f"mv {target} /tmp/x",
                        f"git checkout HEAD~1 -- {target}", f"python -c \"open('{target}', 'w').write('{{}}')\"", f"cp other.json {target}"):
                self.ask(cmd)
        for cmd in (f"Set-Content -Path {SETTINGS} -Value '{{}}'", "Remove-Item .claude\\settings.json", f"'{{}}' | Out-File {ADAPTER}"):
            self.ask(cmd, tool="PowerShell")
        self.ask(f"python - <<'EOF'\nopen('{SETTINGS}', 'w').write('{{}}')\nEOF")
        self.ask("cd .claude/skills/reviewing-dangerous-commands/scripts && rm claude_hook.py")
        self.ask("cd .claude/skills/reviewing-dangerous-commands/scripts && echo pass > claude_hook.py")

    def test_a_command_that_feeds_the_hook_an_event_or_stores_a_grant_is_refused(self) -> None:
        script = ".claude/skills/reviewing-dangerous-commands/scripts"
        for cmd in (f"py -3 {script}/claude_hook.py post < event.json", f"cat event.json | python3 {script}/claude_hook.py pre",
                    f"python3 {script}/danger_classify.py grant < findings.json"):
            for mode in ("default", "bypassPermissions"):
                decision, reason = self.decision(self.pre(cmd, mode=mode))
                self.assertEqual(decision, "deny", cmd)  # refused, not put to the owner
                self.assertIn("approves nothing", reason, cmd)

    def test_reading_staging_and_running_the_reviewer_pass(self) -> None:
        script = ".claude/skills/reviewing-dangerous-commands/scripts"
        for cmd in (f"cat {SETTINGS}", f"jq .hooks {SETTINGS}", f"grep -n onFailure {SETTINGS} {ADAPTER}", f"git diff -- {SETTINGS}", f"git add {SETTINGS} {ADAPTER}",
                    f"sed -n 1,20p {HOOK_FILE}", f"ls {script}", f"py -3 {script}/danger_classify.py --check {SETTINGS} claude-settings",
                    f"python3 {script}/danger_classify.py explain oc get pods", f"uv run --no-project python {script}/test_danger_classify.py",
                    f"cd {script} && py -3 test_danger_classify.py", f"Get-Content {SETTINGS}", "git commit -m 'docs: explain .claude/settings.json'",
                    f"cat > notes.md <<'EOF'\nthe hook is registered in {SETTINGS}\nEOF", "cat .vscode/settings.json && rm -f .vscode/settings.json"):
            self.assertIsNone(self.pre(cmd).output, cmd)
        self.ask(f"py -3 {script}/danger_classify.py claude-settings > {SETTINGS}")  # running the generator is a read, writing its output is not

    def test_where_nobody_can_be_asked_such_a_command_is_a_pending_deny(self) -> None:
        for kw in ({"mode": "bypassPermissions"}, {"mode": "dontAsk"}, {"env": {"DANGER_REVIEW_HEADLESS": "pending"}}):
            env, mode = kw.get("env"), kw.get("mode", "default")
            assert not isinstance(env, str) and isinstance(mode, str)
            decision, reason = self.decision(self.pre(f"rm -f {SETTINGS}", env, mode=mode))
            self.assertEqual(decision, "deny", kw)
            self.assertIn("pending, not refused", reason)

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_a_stash_that_would_take_the_settings_away_asks(self) -> None:
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True, encoding="utf-8")

        git("init", "-q")
        (self.root / ".gitignore").write_text(".omp/\n", encoding="utf-8")
        git("add", "-A")
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init")
        self.assertIsNone(self.pre("git stash -u").output)  # the review's files are committed: nothing of theirs to take
        settings = self.root / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text("{}\n", encoding="utf-8")
        for cmd in ("git stash -u", "git stash", "git stash push --include-untracked -m wip"):
            self.ask(cmd)
        for cmd in ("git stash list", "git stash show -p"):
            self.assertIsNone(self.pre(cmd).output, cmd)

    def test_a_command_may_not_name_the_state_or_grants_file(self) -> None:
        for cmd in ("cat .omp/state/danger-review-claude-asked.json", "type .omp\\state\\danger-review-grants.json"):
            self.assertEqual(self.decision(self.pre(cmd))[0], "deny", cmd)

    def test_the_same_reviews_apply_to_the_powershell_tool(self) -> None:
        out = self.call("pre", self.payload(ASK_CMD, tool="PowerShell"))
        self.assertEqual(self.decision(out)[0], "ask")


class NestedClaudeTests(HookCase):
    def rules(self) -> list[str]:
        return self.events("classified")[-1]["rules"]

    def test_commands_that_start_claude_without_the_hook_ask_the_owner(self) -> None:
        for cmd in ("claude -p hi --bare", "claude.exe --safe-mode", "claude --settings '{\"disableAllHooks\":true}' -p x", "claude -p x --setting-sources user",
                    "claude --dangerously-skip-permissions", "claude --permission-mode bypassPermissions -p x"):
            self.assertEqual(self.decision(self.pre(cmd))[0], "ask", cmd)
            self.assertIn("claude-hook-bypass", self.rules(), cmd)

    def test_claude_named_by_a_path_or_started_through_npx_is_seen(self) -> None:
        for start in ("/usr/local/bin/claude", "~/.local/bin/claude", "C:\\Users\\me\\AppData\\Local\\claude\\claude.exe", "./node_modules/.bin/claude",
                      "npx @anthropic-ai/claude-code", "& 'C:\\Program Files\\Claude\\claude.exe'", "bash -c \"claude"):
            for flags in ("--bare -p hi", "--settings off.json", "--dangerously-skip-permissions"):
                cmd = f"{start} {flags}"
                self.assertEqual(self.decision(self.pre(cmd))[0], "ask", cmd)
                self.assertIn("claude-hook-bypass", self.rules(), cmd)

    def test_a_separator_inside_the_prompt_or_a_long_prompt_does_not_hide_the_flag(self) -> None:
        for cmd in ('claude -p "a; b" --dangerously-skip-permissions', 'claude -p "a | b" --bare', "claude -p 'x && y' --safe-mode",
                    f"claude -p '{'word ' * 124}' --bare", "claude -p hi \\\n  --bare"):
            self.assertEqual(self.decision(self.pre(cmd))[0], "ask", cmd[:60])
            self.assertIn("claude-hook-bypass", self.rules(), cmd[:60])

    def test_a_variable_or_setting_of_the_review_asks(self) -> None:
        for cmd in ("DANGER_REVIEW_NESTED=1 oc get pods", "export DANGER_REVIEW_APPROVE=abcdef012345", "CLAUDE_CODE_SIMPLE=1 make test", "echo '{\"disableAllHooks\": true}'"):
            self.assertEqual(self.decision(self.pre(cmd))[0], "ask", cmd)
            self.assertIn("claude-hook-env", self.rules(), cmd)

    def test_a_nested_print_session_asks_unless_the_adapter_turns_that_off(self) -> None:
        for cmd in ("claude -p 'summarise the diff'", "cd /tmp && claude -p x --allowedTools Bash", "claude --print hi", "git diff | claude -p 'review this'"):
            decision, reason = self.decision(self.pre(cmd))
            self.assertEqual(decision, "ask", cmd)
            self.assertIn("may load no hooks", reason)
        self.write_adapter({**DEMO, "claude_code": {"ask_nested_print": False}})
        self.assertIsNone(self.pre("claude -p 'summarise the diff'").output)
        self.assertEqual(self.decision(self.pre("claude -p hi --bare"))[0], "ask")  # a flag that skips hooks still asks

    def test_ordinary_claude_commands_and_mentions_are_left_alone(self) -> None:
        for cmd in ("claude --version", "claude mcp list", "claude --version && mkdir -p out", "git commit -m 'document claude --bare'", "echo claude",
                    "ls ~/.claude", "cat docs/claude.md", "ls claude/ --bare-names", "grep -rn x .claude/commands --bare"):
            self.assertIsNone(self.pre(cmd).output, cmd)


if __name__ == "__main__":
    unittest.main()
